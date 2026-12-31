"""Tests for `engine/pipeline/kernel_exec.py`, the kernel's commands that something beside a build starts: how a run is waited for, killed and reaped, the resolution of the kern records (`resolve_kern`), the string replay (`replay_strings`) and the thread widths. Every table is built on the mini fixture, which is enough to check the shape of the results; enumerating the live alphabet is the build's job.

No test skips. On a machine where the program does not build, these tests fail with the remedy `ams_program.BuildError` carries, because the build cannot run there either.
"""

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

from engine.pipeline import fixtures, kernel_exec, kernel_io
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, KernBlock, KernFollower, KernRecord
from engine.tools import ams_program

SPEC = fixtures.mini_spec()


_INTERRUPTED_RUN = """
import signal

from engine.pipeline import kernel_exec
from engine.tools import cycle_stop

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
    with cycle_stop.stop_signals():
        kernel_exec._run_kernel_reaped(["/bin/sleep", "120"], "resolve-kern", timeout=600)
except KeyboardInterrupt:
    print("interrupted", flush=True)
"""


class TestTheInvocationInterface:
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
        with pytest.raises(kernel_exec.KernelRunError, match="on resolve-kern"):
            kernel_exec._run_kernel_reaped(["ams kernel"], "resolve-kern", timeout=0.2)
        assert time.monotonic() - started >= 0.2
        assert killed == ["killed"]

    @pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
    def test_an_interrupt_kills_and_reaps_the_child_before_it_propagates(self, stop):
        """A real stop signal sent to the waiting process alone, as `kill -INT`, `kill -TERM` or `kill -HUP` sends one, reaches its caller as `KeyboardInterrupt` only once `_run_kernel_reaped` has killed and reaped the child, so no kernel outlives the caller's cleanup. A SIGTERM or SIGHUP would otherwise end the process with no cleanup at all (`cycle_stop.stop_signals`). A `sleep` stands in for the kernel. The waiting process starts from the dispositions a run started from a terminal inherits, so the test does not depend on whether the suite was started under `nohup` or in the background."""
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
            kernel_exec._run_kernel_reaped([*kernel_exec.COMMAND], "resolve-kern", timeout=60)
        assert "make ams" in str(raised.value)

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
        with pytest.raises(ams_program.StaleError, match="no program at .*ams; run `make ams`"):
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
