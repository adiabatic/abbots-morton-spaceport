"""Tests for `engine/pipeline/kernel_exec.py`, the kernel's commands that something beside a build starts: how a run is waited for, killed and reaped, the resolution of the kern records (`resolve_kern`), the string replay (`replay_strings`) and the thread widths, with the builds and the lock of the program (`engine/tools/ams_program.py`). Every table is built on the mini fixture, which is enough to check the shape of the results; enumerating the live alphabet is the build's job.

No test skips. On a machine where the program does not build, these tests fail with the remedy `ams_program.BuildError` carries, because the build cannot run there either.
"""

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import replace

import pytest

from engine.fixtures import table_runs
from engine.pipeline import conform, fixtures, kernel_exec, kernel_io
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, KernBlock, KernFollower, KernRecord
from engine.tools import ams_program, build_record

SPEC = fixtures.mini_spec()
# The combinations the fixture's table reports, which are the ones a replay over it may name.
REPLAYED = conform.reported_configs(conform.table_sets(SPEC))


_INTERRUPTED_RUN = """
import signal

from engine.pipeline import kernel_exec

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
spawn = kernel_exec._spawn_kernel


def spawned(arguments, **rest):
    process = spawn(arguments, **rest)
    print(process.pid, flush=True)
    return process


kernel_exec._spawn_kernel = spawned
try:
    with kernel_exec._stop_signals_interrupt():
        kernel_exec._run_kernel_reaped(["/bin/sleep", "120"], "replay-strings", timeout=600)
except KeyboardInterrupt:
    print("interrupted", flush=True)
"""


class TestTheInvocationInterface:
    def test_a_replay_waits_by_what_it_walks(self, monkeypatch, tmp_path):
        """`replay_strings` hands its call `replay_timeout` over the spec's alphabet, the maximum length, the configurations, the width, and whether one last symbol narrows the walk. A call past its limit fails naming the limit and the verb."""
        waited = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None):
            waited.append((verb, timeout))
            raise kernel_exec._no_answer(arguments, verb, timeout)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
        symbols, configs = len(conform.spec_alphabet(SPEC)), conform.SETTLEMENT_CONFIGS
        for walk in (
            {"configs": configs, "families": None, "threads": len(configs)},
            {"configs": ["ss03"], "families": ["qsPea"], "threads": 1, "last": "\ue650"},
        ):
            with pytest.raises(
                kernel_exec.KernelRunError, match="gave no answer within .* on replay-strings"
            ):
                kernel_exec.replay_strings(SPEC, tmp_path, walk.pop("configs"), max_length=5, **walk)
        assert waited == [
            (
                "replay-strings",
                kernel_exec.replay_timeout(
                    symbols=symbols, max_length=5, configs=len(configs), threads=len(configs), last=False
                ),
            ),
            (
                "replay-strings",
                kernel_exec.replay_timeout(symbols=symbols, max_length=5, configs=1, threads=1, last=True),
            ),
        ]

    def test_on_macos_a_replay_runs_with_the_allocators_large_cache_off(self, monkeypatch, tmp_path):
        """On macOS, `replay_strings` spawns `replay-strings` with this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT` (`MallocLargeCache=0`), so the tables a memo outgrows go back to the system as they are freed. Elsewhere it passes no environment, which leaves the child this process's own."""
        environments = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None):
            environments.append(env)
            raise kernel_exec._no_answer(arguments, verb, timeout)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
        monkeypatch.setenv("AMS_SOME_SETTING", "kept")
        for platform in ("darwin", "linux"):
            monkeypatch.setattr(kernel_exec.sys, "platform", platform)
            with pytest.raises(kernel_exec.KernelRunError):
                kernel_exec.replay_strings(
                    SPEC, tmp_path, ["default"], max_length=4, families=None, threads=1
                )
        assert environments == [{**os.environ, "MallocLargeCache": "0"}, None]
        assert environments[0]["AMS_SOME_SETTING"] == "kept"

    def test_a_replays_limit_grows_with_the_alphabet_and_never_falls_below_the_fixed_one(self):
        """Over the 37 symbols its measurement was taken over, a deep replay unit waits `TIMEOUT`, the floor. Over the full alphabet's 47 a whole replay at maximum length 5 in one call, five walks at once, waits longer. A narrower width, which walks configurations one after another, waits longer still; a walk narrowed to one last symbol waits less."""

        def replay(symbols, *, configs=5, threads=5, last=False):
            return kernel_exec.replay_timeout(
                symbols=symbols, max_length=5, configs=configs, threads=threads, last=last
            )

        assert replay(37, configs=1, threads=1, last=True) == kernel_exec.TIMEOUT
        assert replay(47) > kernel_exec.TIMEOUT
        assert replay(47, threads=1) > replay(47) > replay(47, last=True)

    def test_a_call_past_its_limit_is_killed_after_waiting_that_long(self, monkeypatch):
        """`_run_kernel_reaped` waits for the limit the caller passes and no other: it stops waiting on the child's pipes at that deadline and kills it, which closes them."""
        killed = []

        class Hung:
            def __init__(self):
                out, self._out = os.pipe()
                err, self._err = os.pipe()
                self.stdout = os.fdopen(out, "rb")
                self.stderr = os.fdopen(err, "rb")

            def kill(self):
                killed.append("killed")
                os.close(self._out)
                os.close(self._err)

            def wait(self):
                return -9

        monkeypatch.setattr(
            kernel_exec, "_spawn_kernel", lambda arguments, *, stdin, env=None, pass_fds=(): Hung()
        )
        started = time.monotonic()
        with pytest.raises(kernel_exec.KernelRunError, match="on replay-strings"):
            kernel_exec._run_kernel_reaped(["ams kernel"], "replay-strings", timeout=0.2)
        assert time.monotonic() - started >= 0.2
        assert killed == ["killed"]

    @pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
    def test_an_interrupt_kills_and_reaps_the_child_before_it_propagates(self, stop):
        """A real stop signal sent to the waiting process alone, as `kill -INT`, `kill -TERM` or `kill -HUP` sends one, reaches its caller as `KeyboardInterrupt` only once `_run_kernel_reaped` has killed and reaped the child, so no kernel outlives the caller's cleanup. A SIGTERM or SIGHUP would otherwise end the process with no cleanup at all (`kernel_exec._stop_signals_interrupt`). A `sleep` stands in for the kernel. The waiting process starts from the dispositions a run started from a terminal inherits, so the test does not depend on whether the suite was started under `nohup` or in the background."""
        waiter = subprocess.Popen(
            [sys.executable, "-c", _INTERRUPTED_RUN],
            cwd=ams_program.REPO_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert waiter.stdout is not None
            child = int(waiter.stdout.readline())
            time.sleep(0.5)
            waiter.send_signal(stop)
            out, err = waiter.communicate(timeout=60)
        finally:
            if waiter.poll() is None:
                waiter.kill()
                waiter.wait()
        assert out.split() == ["interrupted"], err
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        os.kill(child, signal.SIGKILL)
        pytest.fail("the child outlived the interrupt")

    def test_a_kernel_that_exits_before_it_reads_its_inputs_leaves_no_writer_behind(self):
        """A usage error is answered before the kernel reads anything, so the kernel exits without reading the pipe its spec comes through. The spec is padded past what a pipe holds, so its writer is still writing when the kernel exits and must end on the broken pipe instead of blocking. No thread the call started outlives it."""
        ams_program.ensure_built()
        before = set(threading.enumerate())
        padded = kernel_io.spec_bytes(SPEC).ljust(1 << 20)
        with kernel_exec._InheritedPipes({"spec": kernel_exec._feed_bytes(padded)}) as pipes:
            finished, _peaks = kernel_exec._run_kernel_reaped(
                [*kernel_exec.COMMAND, "resolve-kern", pipes.path("spec")],
                "resolve-kern",
                timeout=60,
                pipes=pipes,
            )
        assert finished.returncode == 2
        assert [thread for thread in threading.enumerate() if thread not in before] == []

    def test_a_missing_binary_names_the_recipe_that_builds_one(self, monkeypatch, tmp_path):
        monkeypatch.setattr(kernel_exec, "COMMAND", (str(tmp_path / "ams kernel"),))
        with pytest.raises(kernel_exec.KernelRunError) as raised:
            kernel_exec._run_kernel_reaped([*kernel_exec.COMMAND], "replay-strings", timeout=60)
        assert "make ams" in str(raised.value)

    def test_a_build_keeps_the_relink_lock_through_the_new_binarys_first_run(self, monkeypatch, tmp_path):
        """macOS kills a new binary's first run if the file disappears during its scan, so `build_binary` runs the binary to its exit before another build may replace it, and a first run that ends in anything but the usage exit fails the build."""
        monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "ams")
        ran = []
        first_run_exit = 2

        def held() -> None:
            with ams_program.LOCK_PATH.open() as second_open, pytest.raises(BlockingIOError):
                fcntl.flock(second_open, fcntl.LOCK_SH | fcntl.LOCK_NB)

        def build(*, binary, first_run, **rest):
            held()
            ran.append("build")
            binary.write_bytes(b"built")
            first_run()
            return subprocess.CompletedProcess(["blood", "build"], 0, b"", b"")

        def run(arguments, **rest):
            held()
            ran.append(arguments)
            return subprocess.CompletedProcess(arguments, first_run_exit, b"", b"")

        monkeypatch.setattr(ams_program.blood_build, "build", build)
        monkeypatch.setattr(ams_program.subprocess, "run", run)
        ams_program.build_binary()
        assert ran == ["build", [str(ams_program.BINARY)]]

        first_run_exit = -9
        with pytest.raises(ams_program.RunError, match="exited -9 on its first run"):
            ams_program.build_binary()

    def test_a_caller_that_never_builds_waits_for_a_relink_before_it_looks_for_the_binary(
        self, monkeypatch, tmp_path
    ):
        """A build holds the relink lock exclusively while it replaces the binary, and the check a caller that builds nothing makes for the binary takes the lock shared, so it answers once the build has let go and finds the binary the build left. A binary that no build recorded as built from the sources on disk is refused as a missing one is, naming the recipe that builds it."""
        monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")
        binary = tmp_path / "ams"
        monkeypatch.setattr(ams_program, "BINARY", binary)
        answers: list[None] = []
        with ams_program.RelinkLock(fcntl.LOCK_EX):
            checker = threading.Thread(target=lambda: answers.append(ams_program.require_same_code()))
            checker.start()
            checker.join(0.2)
            assert checker.is_alive() and answers == []
            binary.write_bytes(b"built")
            record = build_record.record_path(binary)
            record.write_text(
                build_record.record_text(binary, ams_program.sources_digest(), code=ams_program.code_digest())
            )
        checker.join(10)
        assert answers == [None]
        binary.write_bytes(b"built from other sources")
        with pytest.raises(ams_program.StaleError, match="not the one its sources build.*make ams"):
            ams_program.require_same_code()
        binary.unlink()
        with pytest.raises(ams_program.StaleError, match="no program at"):
            ams_program.require_same_code()

    def test_make_ams_takes_the_relink_lock_and_leaves_the_compiler_on_the_terminal(
        self, monkeypatch, tmp_path
    ):
        """A `make ams` by hand beside a running suite replaces the binary like any other build, so its recipe runs `ams_program` and not the compiler. An author still sees all of the compiler's output, not the first run's usage text, and a failed build ends in one line."""
        recipe = subprocess.run(
            ["make", "-n", "ams"],
            cwd=ams_program.REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "python -m engine.tools.ams_program" in recipe.stdout
        monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "ams")
        captured = {}
        compiler_exit = 0

        def build(*, binary, first_run, capture, **rest):
            with ams_program.LOCK_PATH.open() as second_open, pytest.raises(BlockingIOError):
                fcntl.flock(second_open, fcntl.LOCK_SH | fcntl.LOCK_NB)
            captured["blood"] = capture
            if compiler_exit == 0:
                first_run()
            return subprocess.CompletedProcess(["blood", "build"], compiler_exit, None, None)

        def run(arguments, **rest):
            captured[arguments[0]] = rest["capture_output"]
            return subprocess.CompletedProcess(arguments, 2, b"", b"")

        monkeypatch.setattr(ams_program.blood_build, "build", build)
        monkeypatch.setattr(ams_program.subprocess, "run", run)
        ams_program.main()
        assert captured == {"blood": False, str(ams_program.BINARY): True}

        compiler_exit = 1
        with pytest.raises(SystemExit, match=r"^the program did not build \(blood exited 1\)$"):
            ams_program.main()

    def test_the_program_is_built_once_per_process(self, monkeypatch):
        """`ensure_built` runs `build_binary` once per process. `_BUILT` is a module attribute so a test can reset it."""
        builds = []
        monkeypatch.setattr(ams_program, "_BUILT", False)
        monkeypatch.setattr(ams_program, "build_binary", lambda: builds.append(1))
        ams_program.ensure_built()
        ams_program.ensure_built()
        ams_program.ensure_built()
        assert builds == [1]

    def test_one_spec_is_dumped_once_however_many_calls_read_it(self, monkeypatch):
        """Every run over one spec reads one `spec.json`, written once per process and removed with its entry."""
        monkeypatch.setattr(kernel_exec, "_SPEC_DUMPS", OrderedDict())
        dump = kernel_exec._spec_dump(SPEC)
        assert kernel_exec._spec_dump(SPEC) == dump and dump.read_bytes() == kernel_io.spec_bytes(SPEC)
        held = [fixtures.mini_spec() for _ in range(kernel_exec._SPEC_DUMPS_CAP)]
        for spec in held:
            kernel_exec._spec_dump(spec)
        assert id(SPEC) not in kernel_exec._SPEC_DUMPS and not dump.exists()


class TestResolveKern:
    """`resolve_kern`, the kernel's kern resolution, as plain data; engine/test_kern.py and engine/test_kern_glyphs.py hold what `kern.resolve` decodes it to through the real binary."""

    PEA = CellId("qsPea", "half", None, None, ())
    TEA = CellId("qsTea", "full", None, None, ())
    # The mini spec with one kern record, so an answer can name a decider.
    KERNED = replace(
        SPEC,
        runes={
            **SPEC.runes,
            "qsPea": replace(
                SPEC.runes["qsPea"],
                kern=KernBlock(
                    records=(KernRecord(rune="qsPea", right=KernFollower(family=("qsTea",)), by=-1),)
                ),
            ),
        },
    )
    BREAKS = b'"configs":["default","ss03"],"sets":[[],[0],[1,0]],"breaks":[[0,1,2],[1,1,1]]'
    RESOLVED = (
        b"{"
        + BREAKS
        + b',"sides":[["qsPea","leading",null,null,null,false],["qsTea","leading","full","none",null,true],["qsTea","following",null,null,null,false]]'
        + b',"leading":[[0,0],[1,1]],"following":[[1,2]]'
        + b',"pairs":[[0,2,-1,[[0,false]],1,[0]],[1,2,0,[],2,[1]]]}\n'
    )

    @classmethod
    def _answered(
        cls, monkeypatch, stdout: bytes, returncode: int = 0, head_sets: tuple[str, ...] = ("ss03",)
    ):
        """Run `resolve_kern` over two mini cells and the table, with the sets `ss03` (in its head, `head_sets`), one break row reached under `default` and a head that lists two cells before a ZWNJ, one under `default` alone and one under both combinations, reporting `default` and `ss03`, against a stubbed `resolve-kern` that exits `returncode` with `stdout`. Return what it returns beside the arguments the stub ran with and every input the stub read, by label."""
        from engine.pipeline.model import GlyphRecord
        from engine.tools.peak_rss import ReapedPeaks

        calls = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None):
            assert pipes is not None and pipes.stdin is not None
            descriptors = dict(pipes._read)
            pipes.start()
            read = {}
            for label, descriptor in descriptors.items():
                with os.fdopen(descriptor, "rb", closefd=False) as handle:
                    read[label] = handle.read()
            calls.append((arguments, read))
            pipes.close_read_ends()
            pipes.finish(verb, returncode)
            stderr = b"" if returncode == 0 else b"the stub's failure"
            return subprocess.CompletedProcess(arguments, returncode, stdout, stderr), ReapedPeaks(1, 1, 0.1)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
        decision = table_module.DecisionTable(
            config=table_module.TABLE,
            zwnj_before=frozenset({"qsTea.full", "qsPea.half"}),
            combinations=table_module.Combinations(head_sets, {"zwnj_before": (1, 3)}),
        )
        joins = table_module.JoinTable(
            table_module.TABLE, ("ss03",), (table_module.JoinRow("qsPea.half", "qsTea.full", "break", 0, 1),)
        )
        answer = kernel_exec.resolve_kern(
            cls.KERNED,
            [(cls.PEA, GlyphRecord("qsPea.half", ("#",)))],
            [(cls.TEA, GlyphRecord("qsTea.full", ("##",)))],
            ["default", "ss03"],
            (decision, joins),
            [("qsTea.ss10", 1)],
        )
        return answer, calls

    def test_the_inputs_go_in_on_pipes(self, monkeypatch):
        """The spec dump, the kern request on standard input and the table's join rows each reach the kernel on a pipe of its own, the request naming the reported configurations, the join rows' pipe, the head's label lists sorted, empty where the head lists none, and beside them the sets and the masks parallel to the lists."""
        _answer, calls = self._answered(monkeypatch, self.RESOLVED)
        ((arguments, read),) = calls
        assert arguments[2:4] == ["resolve-kern", arguments[3]] and arguments[3].startswith("/dev/fd/")
        assert arguments[4:] == ["-"]
        assert read["spec"] == kernel_io.spec_bytes(self.KERNED)
        assert read["joins"] == (
            b"# join table, config every-set, sets ss03\nleft\tright\tjunction\textension\tunder\n"
            b"qsPea.half\tqsTea.full\tbreak\t0\t1\n"
        )
        request = json.loads(read["request"])
        assert list(request) == [
            "format",
            "kern",
            "cells",
            "realized",
            "configs",
            "table",
            "ss10",
            "inventory",
        ]
        assert request["format"] == kernel_io.KERN_REQUEST_FORMAT and request["inventory"] is None
        assert request["kern"]["runes"]["qsPea"]["records"][0]["by"] == -1
        assert [entry["cell"] for entry in request["cells"] + request["realized"]] == [
            ["qsPea", "half", None, None, []],
            ["qsTea", "full", None, None, []],
        ]
        assert request["configs"] == ["default", "ss03"]
        listed = request["table"]
        assert list(listed) == ["joins", "beside", "combinations"] and listed["joins"].startswith("/dev/fd/")
        assert list(listed["beside"]) == list(table_module.BESIDE_KEYS)
        assert listed["beside"]["zwnj_before"] == ["qsPea.half", "qsTea.full"]
        assert listed["beside"]["edge_after"] == []
        assert listed["combinations"]["sets"] == ["ss03"]
        assert listed["combinations"]["beside"]["zwnj_before"] == [1, 3]
        assert listed["combinations"]["beside"]["edge_after"] == []
        assert request["ss10"] == [["qsTea.ss10", 1]]

    def test_the_request_names_the_heads_sets_and_the_join_pipe_the_join_tables(self, monkeypatch):
        """The request's sets are the windows head's and the join pipe's first line the join table's, so a head and a join table of two builds reach the kernel as they are, for it to refuse (`test_kernel_cli`'s refusal of a join table of other sets)."""
        _answer, calls = self._answered(monkeypatch, self.RESOLVED, head_sets=("ss03", "ss05"))
        ((_arguments, read),) = calls
        assert json.loads(read["request"])["table"]["combinations"]["sets"] == ["ss03", "ss05"]
        assert read["joins"].splitlines()[0] == b"# join table, config every-set, sets ss03"

    def test_the_answer_decodes_into_breaks_sides_cells_and_pairs(self, monkeypatch):
        """The answer's cell indexes count through the minted cells and then the realized ones, and each break's configuration list decodes to its configurations in the merged map; every side comes back as a plain row, each cell's sides in answer order, and each pair with its sides as indexes, its deciders as record positions, its configurations by name and its members as cell pairs."""
        answer, _calls = self._answered(monkeypatch, self.RESOLVED)
        assert answer.internal is None and answer.issues is None
        assert answer.breaks.configs == ("default", "ss03")
        assert answer.breaks.merged == {
            (self.PEA, self.TEA): ("ss03", "default"),
            (self.TEA, self.TEA): ("default",),
        }
        assert answer.sides == (
            ("qsPea", "leading", None, None, None, False),
            ("qsTea", "leading", "full", "none", None, True),
            ("qsTea", "following", None, None, None, False),
        )
        assert answer.leading == ((self.PEA, 0), (self.TEA, 1)) and answer.following == ((self.TEA, 2),)
        assert answer.pairs == (
            kernel_exec.ResolvedKernPair(0, 2, -1, ((0, False),), ("default",), ((self.PEA, self.TEA),)),
            kernel_exec.ResolvedKernPair(1, 2, 0, (), ("ss03", "default"), ((self.TEA, self.TEA),)),
        )

    def test_the_two_error_answers_are_their_messages(self, monkeypatch):
        """An invariant that fails answers `{"internal": message}`, and authoring errors `{"configs": […], "issues": [[code, message], …]}`, each with exit 0; both come back as data, the issues in order and the configurations beside them, for `kern.resolve` to raise."""
        answer, _calls = self._answered(monkeypatch, b'{"internal":"default join row a\\tb\\tbreak: no"}\n')
        assert (
            answer.internal == "default join row a\tb\tbreak: no"
            and answer.pairs == ()
            and answer.issues is None
        )
        answer, _calls = self._answered(
            monkeypatch,
            b'{"configs":["default","ss03"],"issues":[["E-KERN-INCOMPARABLE","one"],["E-KERN-UNMATCHED","two"]]}\n',
        )
        assert answer.issues == (("E-KERN-INCOMPARABLE", "one"), ("E-KERN-UNMATCHED", "two"))
        assert (
            answer.breaks.configs == ("default", "ss03") and answer.breaks.merged == {} and answer.sides == ()
        )

    @pytest.mark.parametrize(
        "stdout",
        [
            b"not json\n",
            b'{"configs":["default"],"issues":[]}\n',
            b'{"configs":["default"],"issues":[["E-KERN-UNMATCHED"]]}\n',
            b'{"configs":["default","default"],"issues":[["E-KERN-UNMATCHED","x"]]}\n',
            b"{" + BREAKS + b',"sides":[],"leading":[],"following":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","above",null,null,null,false]],"leading":[],"following":[],"pairs":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","leading",null,null,null,0]],"leading":[],"following":[],"pairs":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","leading",null,null,null,false]],"leading":[[0,1]],"following":[],"pairs":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","leading",null,null,null,false]],"leading":[[2,0]],"following":[],"pairs":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","leading",null,null,null,false]],"leading":[],"following":[[0,0]],"pairs":[]}\n',
            b"{"
            + BREAKS
            + b',"sides":[["qsPea","leading",null,null,null,false]],"leading":[[0,0],[0,0]],"following":[],"pairs":[]}\n',
            RESOLVED.replace(b"[[0,2,-1,", b"[[2,0,-1,"),
            RESOLVED.replace(b"[[0,false]]", b"[[1,false]]"),
            RESOLVED.replace(b"[[0,false]]", b"[[0,0]]"),
            RESOLVED.replace(b"-1,[[0,false]],1,", b"-1,[[0,false]],3,"),
            RESOLVED.replace(b"1,[0]],[1,2", b"1,[]],[1,2"),
            RESOLVED.replace(b"1,[0]],[1,2", b"1,[2]],[1,2"),
            RESOLVED.replace(b"[[0,2,-1,", b"[[0,2,true,"),
            *(
                b"{" + breaks + b',"sides":[],"leading":[],"following":[],"pairs":[]}\n'
                for breaks in (
                    b'"configs":["default"],"sets":[[]],"breaks":[],"extra":1',
                    b'"configs":["default","default"],"sets":[[]],"breaks":[]',
                    b'"configs":["default"],"sets":[[0]],"breaks":[]',
                    b'"configs":["default"],"sets":[[],[1]],"breaks":[]',
                    b'"configs":["default"],"sets":[[],[-1]],"breaks":[]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,1]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,1,1,0,0,0]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,2,1]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,-1,1]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,1,0]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,1,2]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[[0,1,1],[0,1,1]]',
                    b'"configs":["default"],"sets":[[],[0]],"breaks":[["0",1,1]]',
                )
            ),
        ],
        ids=[
            "not JSON",
            "no issue",
            "an issue without its message",
            "issues with a configuration twice",
            "no pairs",
            "a side of no face",
            "a mixed flag that is no boolean",
            "a cell's side past the sides",
            "a side's cell past the cells",
            "a following cell on a leading side",
            "a cell's leading side twice",
            "a pair led by a following side",
            "a decider past the records",
            "an inherited flag that is no boolean",
            "configurations past the lists",
            "a pair with no member",
            "a member past the breaks",
            "a value that is no integer",
            "an extra key",
            "a configuration twice",
            "no empty list first",
            "a list past the configurations",
            "a negative configuration",
            "a break of two entries",
            "a break of six entries",
            "a cell past the cells",
            "a negative cell",
            "no configurations",
            "configurations past the lists of a break",
            "a break twice",
            "a cell that is no integer",
        ],
    )
    def test_an_answer_that_is_not_a_resolution_of_these_cells_is_refused(self, monkeypatch, stdout):
        """An answer that does not parse, issues that are not nonempty `[code, message]` pairs beside distinct configurations, a resolution missing a key or holding one more, breaks that name their configurations twice, list configurations by indexes they do not have or without the empty list first, hold a break that is not two of the cells and a nonempty one of the lists, or hold one break twice, or a side, a cell's side or a pair that does not name its own sides, cells, records, configuration lists and breaks, raises `KernelRunError`, so `kern.resolve` decodes nothing the kernel did not answer."""
        with pytest.raises(kernel_exec.KernelRunError, match="resolve-kern"):
            self._answered(monkeypatch, stdout)

    def test_a_usage_error_and_a_failed_run_raise_naming_the_verb(self, monkeypatch):
        """Exit 2 is a usage error and any other nonzero exit the kernel's own refusal of its inputs; each raises `KernelRunError` naming `resolve-kern` and reads no answer."""
        with pytest.raises(
            kernel_exec.KernelRunError, match="support resolve-kern yet, or rejected the invocation"
        ):
            self._answered(monkeypatch, b"", returncode=2)
        with pytest.raises(kernel_exec.KernelRunError, match="exited 1 on resolve-kern"):
            self._answered(monkeypatch, b"", returncode=1)

    def test_without_a_build_a_missing_binary_raises_and_nothing_is_built(self, monkeypatch, tmp_path):
        """With `build` false the call runs the binary already built and builds none, the review server's kern routes' mode: with no binary it raises `ams_program.StaleError` naming the path, and neither `ensure_built` nor `build_binary` runs."""

        def refuse(*_args, **_kwargs):
            raise AssertionError("resolve_kern built the kernel")

        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "ams")
        monkeypatch.setattr(ams_program, "ensure_built", refuse)
        monkeypatch.setattr(ams_program, "build_binary", refuse)
        with pytest.raises(ams_program.StaleError, match="no program at .*ams.*never builds one"):
            kernel_exec.resolve_kern(SPEC, [], [], ["default"], one_break_table(), [], build=False)

    def test_the_real_binary_answers_a_resolution_of_the_mini_spec(self):
        """The built binary resolves the kerned mini spec's one record over one break, so the answer the stubs above stand in for is the binary's. The pair's configurations are the kernel's own, the table `every-set` whole among them, which `kern.resolve` leaves out."""
        from engine.pipeline.model import GlyphRecord

        answer = kernel_exec.resolve_kern(
            self.KERNED,
            [(self.PEA, GlyphRecord("qsPea.half", ("#",))), (self.TEA, GlyphRecord("qsTea.full", ("##",)))],
            [],
            ["default"],
            one_break_table(),
            [],
        )
        assert answer.internal is None and answer.issues is None
        assert answer.breaks.configs == ("default", table_module.TABLE, "ss10")
        (pair,) = answer.pairs
        assert (pair.by, pair.deciders, pair.configs, pair.members) == (
            -1,
            ((0, False),),
            ("default", table_module.TABLE),
            ((self.PEA, self.TEA),),
        )
        assert answer.sides[pair.leading][:2] == ("qsPea", "leading") and answer.sides[pair.following][
            :2
        ] == ("qsTea", "following")


def one_break_table(left: str = "qsPea.half") -> tuple[table_module.DecisionTable, table_module.JoinTable]:
    """The table with no sets, one break row between `left` and `qsTea.full`, and a head that lists the first before a ZWNJ and the second after one, which the mini spec, whose registry has the ZWNJ token, needs a cell on each side of; the product across the ZWNJ is the same break, so the table has the one."""
    beside = {"zwnj_before": frozenset({left}), "zwnj_after": frozenset({"qsTea.full"})}
    decision = replace(
        table_module.DecisionTable(
            config=table_module.TABLE,
            combinations=table_module.Combinations((), {key: (1,) for key in beside}),
        ),
        **beside,
    )
    joins = table_module.JoinTable(
        table_module.TABLE, (), (table_module.JoinRow(left, "qsTea.full", "break", 0, 1),)
    )
    return decision, joins


class TestTheThreadDefaults:
    """Tests for the widths a caller that states none gets: `kernel_exec.kernel_threads_default` and `kernel_exec.replay_threads_default`."""

    @pytest.fixture(autouse=True)
    def _no_inherited_override(self, monkeypatch):
        """Clear `AMS_KERNEL_THREADS` and `AMS_REPLAY_THREADS` so a value exported in the shell cannot change these results."""
        monkeypatch.delenv("AMS_KERNEL_THREADS", raising=False)
        monkeypatch.delenv("AMS_REPLAY_THREADS", raising=False)

    def test_a_width_unstated_is_the_usable_cores(self, monkeypatch):
        monkeypatch.setattr(kernel_exec, "usable_cores", lambda: 5)
        assert kernel_exec.kernel_threads_default() == 5
        assert kernel_exec.replay_threads_default() == 5
        monkeypatch.setenv("AMS_KERNEL_THREADS", "4")
        assert kernel_exec.kernel_threads_default() == 4

    @pytest.mark.parametrize("stated, wanted", [("1", 1), ("3", 3), ("12", 12), ("0", 1), ("-3", 1)])
    def test_a_stated_width_is_floored_at_one_and_not_capped(self, monkeypatch, stated, wanted):
        """The artifact cycle applies the core cap (`artifact_cycle.kernel_threads_budget`)."""
        monkeypatch.setenv("AMS_KERNEL_THREADS", stated)
        assert kernel_exec.kernel_threads_default() == wanted

    @pytest.mark.parametrize("junk", ["", "   ", "banana", "9GB", "2.5"])
    def test_a_value_that_is_not_a_width_says_so_rather_than_being_quietly_ignored(self, monkeypatch, junk):
        """An unreadable `AMS_KERNEL_THREADS` or `AMS_REPLAY_THREADS`, an empty or blank one included, raises an error naming the variable instead of falling back to the default."""
        monkeypatch.setenv("AMS_KERNEL_THREADS", junk)
        monkeypatch.setenv("AMS_REPLAY_THREADS", junk)
        with pytest.raises(RuntimeError, match="AMS_KERNEL_THREADS"):
            kernel_exec.kernel_threads_default()
        with pytest.raises(RuntimeError, match="AMS_REPLAY_THREADS"):
            kernel_exec.replay_threads_default()


class TestTheStringReplay:
    """Tests for `kernel_exec.replay_strings` over the table built from the fixture. The kernel replays the rules in its settlement TSV over the texts of each named combination and compares each window's result with its own settlement. These tests check the per-combination counts, that a family list narrows the texts, the memo options, and that an edited table raises an error naming the text."""

    @pytest.fixture(scope="class")
    def tables_dir(self, tmp_path_factory):
        out_dir = tmp_path_factory.mktemp("tables")
        table_runs.build_tables(SPEC, out_dir)
        return out_dir

    def test_a_clean_walk_answers_every_combination_and_default_over_every_text(self, tables_dir):
        """`default` walks every text, and every other combination the texts in which each of its sets changes a letter, skipping the rest, so each one's walked and skipped texts add up to every text."""
        answered = kernel_exec.replay_strings(
            SPEC,
            tables_dir,
            REPLAYED,
            max_length=3,
            families=None,
            threads=2,
        )
        assert list(answered) == list(REPLAYED)
        alphabet = len(conform.spec_alphabet(SPEC))
        every = alphabet + alphabet**2 + alphabet**3
        assert answered["default"]["texts"] == every and answered["default"]["skipped"] == 0
        assert all(counts["texts"] + counts["skipped"] == every for counts in answered.values())
        assert all(counts["texts"] > 0 and counts["windows"] > 0 for counts in answered.values())

    def test_a_family_list_walks_only_the_texts_naming_it(self, tables_dir):
        whole = kernel_exec.replay_strings(
            SPEC, tables_dir, ["default"], max_length=3, families=None, threads=1
        )["default"]
        narrowed = kernel_exec.replay_strings(
            SPEC, tables_dir, ["default"], max_length=3, families=["qsPea"], threads=1
        )["default"]
        assert 0 < narrowed["texts"] < whole["texts"]
        assert narrowed["texts"] + narrowed["skipped"] == whole["texts"]
        with pytest.raises(ValueError):
            kernel_exec.replay_strings(SPEC, tables_dir, ["default"], max_length=3, families=[], threads=1)

    def test_a_last_symbol_walks_only_the_texts_ending_in_it(self, tables_dir, monkeypatch):
        """`last` reaches the subcommand as `--last=` and the symbol's code point. The walks over every symbol of the alphabet each walk the texts ending in it, and between them they partition a whole walk's texts, and with a family list a narrowed whole walk's texts and skipped texts. A last that is not one character raises `ValueError` before anything is spawned."""
        alphabet = conform.spec_alphabet(SPEC)

        def walk(families=None, last=None):
            return kernel_exec.replay_strings(
                SPEC, tables_dir, ["default"], max_length=3, families=families, threads=1, last=last
            )["default"]

        whole, named = walk(), walk(["qsPea"])
        units = [walk(last=symbol) for symbol in alphabet]
        assert {unit["texts"] for unit in units} == {1 + len(alphabet) + len(alphabet) ** 2}
        assert sum(unit["texts"] for unit in units) == whole["texts"]
        narrowed = [walk(["qsPea"], symbol) for symbol in alphabet]
        assert sum(unit["texts"] for unit in narrowed) == named["texts"]
        assert sum(unit["skipped"] for unit in narrowed) == named["skipped"]

        def spawned(arguments, verb, **rest):
            raise AssertionError(f"a refused walk spawned {verb}")

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", spawned)
        for refused in ("", alphabet[:2]):
            with pytest.raises(ValueError, match="one symbol"):
                walk(last=refused)

    def test_a_memo_ceiling_reaches_the_verb_and_moves_only_the_settle_count(self, tables_dir, monkeypatch):
        """`memo_windows` is passed as `--memo-windows=`. A capped walk covers the same texts and skips as the uncapped walk and settles more windows, because a window met again after the memo is released is settled again. A ceiling below one window raises `ValueError` before any process starts."""
        uncapped = kernel_exec.replay_strings(
            SPEC, tables_dir, REPLAYED, max_length=3, families=None, threads=1
        )
        capped = kernel_exec.replay_strings(
            SPEC,
            tables_dir,
            REPLAYED,
            max_length=3,
            families=None,
            threads=1,
            memo_windows=1,
        )
        assert sorted(capped) == sorted(uncapped)
        for config, counts in uncapped.items():
            assert capped[config]["texts"] == counts["texts"]
            assert capped[config]["skipped"] == counts["skipped"]
            assert capped[config]["windows"] > counts["windows"]

        def spawned(arguments, verb, **rest):
            raise AssertionError(f"a refused walk spawned {verb}")

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", spawned)
        with pytest.raises(ValueError, match="at least one window"):
            kernel_exec.replay_strings(
                SPEC, tables_dir, ["default"], max_length=3, families=None, threads=1, memo_windows=0
            )

    def test_a_table_edited_behind_the_engine_is_refused_naming_the_text(self, tables_dir, tmp_path):
        """Every rule's outcome is edited, so the walk of `default` meets one whichever rules its texts reach."""
        name = f"settlement-{table_module.TABLE}.tsv"
        head, columns, *rules = (tables_dir / name).read_text().splitlines()
        edited = []
        for rule in rules:
            fields = rule.split("\t")
            fields[6] = f"{fields[0]}.perturbed"
            edited.append("\t".join(fields))
        (tmp_path / name).write_text("\n".join([head, columns, *edited]) + "\n")
        with pytest.raises(kernel_exec.ReplayDisagreement) as caught:
            kernel_exec.replay_strings(
                SPEC,
                tmp_path,
                ["default"],
                max_length=3,
                families=None,
                threads=2,
            )
        assert "default" in str(caught.value)
        assert "replay disagreement" in str(caught.value)
        assert "at position" in str(caught.value)
        assert ".perturbed" in str(caught.value)
