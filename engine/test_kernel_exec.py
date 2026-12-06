"""Tests for `engine/pipeline/kernel_exec.py`, the kernel interface, and for the `run_build` code that calls it: the mode flags passed to the crate, the product and tables it returns, the table build record's structure stamp, the table-reuse record that lets a build re-stamp the tables a green run left instead of running the crate, the thread widths, the CLI, and the string replay. Every table is built on the mini fixture, which is enough to check the shape of the results; enumerating the live alphabet is the build's job.

No test skips. On a machine without `cargo` these tests fail with the remedy `KernelBuildError` carries, because the build cannot run there either.
"""

import ast
import fcntl
import itertools
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import fields, replace
from pathlib import Path

import pytest

from engine.pipeline import (
    conform,
    fingerprint,
    fixtures,
    kernel_exec,
    kernel_io,
    row_delta,
    run_build,
    run_build_gates,
    settle,
    spec_load,
)
from engine.pipeline import table as table_module
from engine.pipeline.model import (
    KERNEL_FIELD,
    CellId,
    KernBlock,
    KernFollower,
    KernRecord,
    ResolvedSpec,
    Settled,
)
from engine.pipeline.settle import (
    EDGE,
    NAMER_DOT,
    SPACE,
    UNKNOWN,
    ZWNJ,
    LeftContext,
    RightToken,
    SettleError,
)
from engine.tools import cycle_timings as ct
from engine.tools import memory_budget

SPEC = fixtures.mini_spec()
STAMP = "kernel-pinned-stamp"
CONFIG_COUNT = len(conform.SETTLEMENT_CONFIGS)


_INTERRUPTED_RUN = """
import signal
import threading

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
    kernel_exec.stream_payloads(
        ["default"],
        lambda _name, source: source.read(),
        lambda pipes: kernel_exec._run_kernel_reaped(
            ["/bin/sleep", "120"], "build-tables", timeout=600, payloads=pipes
        ),
    )
except KeyboardInterrupt:
    readers = [thread for thread in threading.enumerate() if thread.name.startswith("payload ")]
    for reader in readers:
        reader.join(10)
    print("interrupted", sum(reader.is_alive() for reader in readers), flush=True)
"""


class Reached(Exception):
    """Raised from a stubbed stage to end a run the moment the arguments under test have arrived."""


class TestTheInvocationInterface:
    def test_the_mode_flags_reflect_the_python_side_defaults(self, monkeypatch):
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, True)
        assert kernel_exec.mode_flags() == []
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, False)
        assert kernel_exec.mode_flags() == [flag for flag, _module, _attribute in kernel_exec.MODE_FLAGS]

    def test_one_default_switched_off_carries_one_flag(self, monkeypatch):
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, True)
        flag, module, attribute = kernel_exec.MODE_FLAGS[1]
        monkeypatch.setattr(module, attribute, False)
        assert kernel_exec.mode_flags() == [flag]

    def test_settlement_flags_exclude_the_enumerations_deep_grain(self, monkeypatch):
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, False)
        assert kernel_exec.settlement_flags() == ["--candidacy-prospect", "--follower-prefer-slots-off"]
        assert "--deep-classes-off" not in kernel_exec.settlement_flags()

    def test_settle_cases_batches_case_lines_with_canonical_features_and_modes(self, monkeypatch, tmp_path):
        """Stdin carries only the case lines, one per line, and the cases path is `-`. The argv carries the sorted feature list and the mode flags. Each output line is its case line, a tab, and the case result, which decodes to parsed JSON by default."""
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        calls = []

        class Finished:
            returncode = 0
            stdout = (case + '\t{"settled":"trace"}\n').encode()
            stderr = b""

        def run(arguments, verb, stdin=None, *, timeout):
            calls.append((arguments, stdin))
            return Finished()

        monkeypatch.setattr(kernel_exec, "_run_kernel", run)
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, False)
        got = kernel_exec._settle_cases(
            tmp_path / "spec.json",
            [case],
            frozenset({"ss05", "ss03"}),
        )
        assert got == [{"settled": "trace"}]
        arguments, stdin = calls[0]
        assert stdin == (case + "\n").encode()
        assert arguments[1:4] == ["settle-cases", str(tmp_path / "spec.json"), "-"]
        assert "--features=ss03,ss05" in arguments
        assert "--candidacy-prospect" in arguments
        assert "--follower-prefer-slots-off" in arguments
        assert "--deep-classes-off" not in arguments
        assert "--settled-only" not in arguments

    def test_settle_cases_refuses_a_result_for_a_different_case_line(self, monkeypatch, tmp_path):
        """Each output line must begin with its case line's exact bytes followed by a tab. A result for another case line fails, and so does a result with no tab after its case line."""
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        changed = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsIt"), (EDGE,) * 4)
        for stdout in (changed + "\t{}\n", case + "{}\n", case + "\n"):

            class Finished:
                returncode = 0
                stderr = b""

                def __init__(self, stdout: bytes) -> None:
                    self.stdout = stdout

            monkeypatch.setattr(
                kernel_exec, "_run_kernel", lambda *args, out=stdout, **kwargs: Finished(out.encode())
            )
            with pytest.raises(kernel_exec.KernelRunError, match="changed"):
                kernel_exec._settle_cases(
                    tmp_path / "spec.json",
                    [case],
                    frozenset(),
                )

    def test_each_verb_waits_with_its_own_limit(self, monkeypatch, tmp_path):
        """Each verb hands the call its own limit: `TIMEOUT` for `settle-cases` and `guard-sweep`; for `build-tables`, `build_tables_timeout` over the alphabet size its caller states; for `replay-strings`, `replay_timeout` over the spec's alphabet, the maximum length, the configurations, the width, and whether one last symbol narrows the walk. A call past its limit fails naming the limit and the verb."""
        waited = []

        def run(arguments, verb, stdin=None, *, timeout):
            waited.append((verb, timeout))
            raise kernel_exec._no_answer(arguments, verb, timeout)

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
            return run(arguments, verb, timeout=timeout)

        monkeypatch.setattr(kernel_exec, "_run_kernel", run)
        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        spec_path = tmp_path / "spec.json"
        symbols = len(conform.spec_alphabet(SPEC))
        configs = conform.SETTLEMENT_CONFIGS
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        calls = [
            lambda: kernel_exec.build_table_files(
                kernel_io.spec_bytes(SPEC), tmp_path / "tables", configs, inputs=STAMP, threads=2, symbols=47
            ),
            lambda: kernel_exec._settle_cases(spec_path, [case], frozenset()),
            lambda: kernel_exec._guard_verdicts(SPEC, spec_path),
            lambda: kernel_exec.replay_strings(
                SPEC, tmp_path, configs, max_length=5, families=None, threads=len(configs)
            ),
            lambda: kernel_exec.replay_strings(
                SPEC, tmp_path, ["ss03"], max_length=5, families=["qsPea"], threads=1, last="\ue650"
            ),
        ]
        for call in calls:
            with pytest.raises(kernel_exec.KernelRunError, match="gave no answer within"):
                call()
        assert waited == [
            ("build-tables", kernel_exec.build_tables_timeout(47)),
            ("settle-cases", kernel_exec.TIMEOUT),
            ("guard-sweep", kernel_exec.TIMEOUT),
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

    def test_on_macos_the_table_build_and_the_replay_run_with_the_allocators_large_cache_off(
        self, monkeypatch, tmp_path
    ):
        """On macOS, `build_table_files` spawns `build-tables`, and `replay_strings` spawns `replay-strings` for the string replay and for each deep replay unit, with this process's environment and `KERNEL_ALLOCATOR_ENVIRONMENT` (`MallocLargeCache=0`), so the tables a memo outgrows go back to the system as they are freed. Elsewhere each passes no environment, which leaves the child this process's own."""
        environments = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
            environments.append((verb, env))
            raise kernel_exec._no_answer(arguments, verb, timeout)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        monkeypatch.setenv("AMS_SOME_SETTING", "kept")
        calls = [
            lambda: kernel_exec.build_table_files(
                kernel_io.spec_bytes(SPEC),
                tmp_path / "tables",
                ["default"],
                inputs=STAMP,
                threads=1,
                symbols=47,
            ),
            lambda: kernel_exec.replay_strings(
                SPEC, tmp_path, ["default"], max_length=4, families=None, threads=1
            ),
            lambda: kernel_exec.replay_strings(
                SPEC,
                tmp_path,
                ["default"],
                max_length=5,
                families=None,
                threads=1,
                memo_windows=8,
                last="\ue650",
            ),
        ]
        for platform in ("darwin", "linux"):
            monkeypatch.setattr(kernel_exec.sys, "platform", platform)
            for call in calls:
                with pytest.raises(kernel_exec.KernelRunError):
                    call()
        verbs = ["build-tables", "replay-strings", "replay-strings"]
        allocator = {**os.environ, "MallocLargeCache": "0"}
        assert environments == [(verb, allocator) for verb in verbs] + [(verb, None) for verb in verbs]
        assert environments[0][1]["AMS_SOME_SETTING"] == "kept"

    def test_the_two_growing_verbs_limits_grow_with_the_alphabet_and_never_fall_below_the_fixed_one(self):
        """At the measured alphabet a table build and a deep replay unit wait `TIMEOUT`, the floor. A table build's limit grows with the alphabet, and at the full alphabet's 47 symbols a whole replay at maximum length 5 in one call, five walks at once, waits longer than `TIMEOUT`. A narrower width, which walks configurations one after another, waits longer; a walk narrowed to one last symbol waits less."""
        measured = kernel_exec.MEASURED_SYMBOLS
        assert kernel_exec.build_tables_timeout(measured) == kernel_exec.TIMEOUT
        assert (
            kernel_exec.build_tables_timeout(47) > kernel_exec.build_tables_timeout(42) > kernel_exec.TIMEOUT
        )

        def replay(symbols, *, configs=5, threads=5, last=False):
            return kernel_exec.replay_timeout(
                symbols=symbols, max_length=5, configs=configs, threads=threads, last=last
            )

        assert replay(measured, configs=1, threads=1, last=True) == kernel_exec.TIMEOUT
        assert replay(47) > kernel_exec.TIMEOUT
        assert replay(47, threads=1) > replay(47) > replay(47, last=True)

    def test_a_call_past_its_limit_is_killed_after_waiting_that_long(self, monkeypatch):
        """Both runners wait for the limit the caller passes and no other. `_run_kernel` hands it to `communicate` and kills the child once it runs out. `_run_kernel_reaped` stops waiting on the child's pipes at that deadline and kills it, which closes them."""
        killed = []

        class Silent:
            def communicate(self, stdin=None, timeout=None):
                if timeout is not None:
                    killed.append(("waited", timeout))
                    raise subprocess.TimeoutExpired("ams-kernel", timeout)
                return b"", b""

            def kill(self):
                killed.append("killed")

        monkeypatch.setattr(kernel_exec, "_spawn_kernel", lambda arguments, *, stdin: Silent())
        with pytest.raises(kernel_exec.KernelRunError, match="within 7 seconds on settle-cases"):
            kernel_exec._run_kernel(["ams-kernel"], "settle-cases", b"", timeout=7)
        assert killed == [("waited", 7), "killed"]

        class Hung:
            def __init__(self):
                out, self._out = os.pipe()
                err, self._err = os.pipe()
                self.stdout = os.fdopen(out, "rb")
                self.stderr = os.fdopen(err, "rb")

            def kill(self):
                killed.append("hung killed")
                os.close(self._out)
                os.close(self._err)

            def wait(self):
                return -9

        monkeypatch.setattr(
            kernel_exec, "_spawn_kernel", lambda arguments, *, stdin, env=None, pass_fds=(): Hung()
        )
        started = time.monotonic()
        with pytest.raises(kernel_exec.KernelRunError, match="on replay-strings"):
            kernel_exec._run_kernel_reaped(["ams-kernel"], "replay-strings", timeout=0.2)
        assert time.monotonic() - started >= 0.2
        assert killed[-1] == "hung killed"

    @pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
    def test_an_interrupt_kills_and_reaps_the_child_before_it_propagates(self, stop):
        """A real stop signal sent to the waiting process alone, as `kill -INT`, `kill -TERM` or `kill -HUP` sends one, reaches its caller as `KeyboardInterrupt` only once `_run_kernel_reaped` has killed and reaped the child, whose exit closes the write end of its payload's pipe, and `kernel_exec.stream_payloads` has waited for that payload's reader, so no crate outlives the caller's cleanup and no reader is left waiting on a pipe. A SIGTERM or SIGHUP would otherwise end the process with no cleanup at all. A `sleep` that inherits the write end stands in for the crate. The waiting process starts from the dispositions a run started from a terminal inherits, so the test does not depend on whether the suite was started under `nohup` or in the background."""
        waiter = subprocess.Popen(
            [sys.executable, "-c", _INTERRUPTED_RUN],
            cwd=kernel_exec.REPO_ROOT,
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
        assert out.split() == ["interrupted", "0"], err
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        os.kill(child, signal.SIGKILL)
        pytest.fail("the child outlived the interrupt")

    def test_a_crate_that_exits_before_it_reads_its_spec_fails_and_leaves_no_writer_behind(self, tmp_path):
        """A configuration named twice is a usage error `build-tables` gives before it reads its spec, so the crate exits without reading the pipe its spec comes through. The dump is padded past what a pipe holds with the whitespace JSON allows, so its writer is still writing when the crate exits and must end on the broken pipe instead of blocking. The build fails as a usage error, and no thread the call started outlives it."""
        kernel_exec.ensure_built()
        before = set(threading.enumerate())
        with pytest.raises(kernel_exec.KernelRunError, match="usage error"):
            kernel_exec.build_table_files(
                kernel_io.spec_bytes(SPEC).ljust(1 << 20),
                tmp_path / "tables",
                ["default", "default"],
                inputs=STAMP,
                threads=1,
                symbols=len(conform.spec_alphabet(SPEC)),
            )
        assert [thread for thread in threading.enumerate() if thread not in before] == []

    @staticmethod
    def _answered(monkeypatch, stdout: bytes, payloads=None) -> tuple[kernel_exec.TableBuild, list]:
        """Run `build_table_files` for `default` against a stubbed `build-tables` process that exits 0 with `stdout`, and return what it returns beside each call's arguments and `payloads`."""
        from engine.tools.peak_rss import ReapedPeaks

        calls = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
            calls.append((arguments, payloads))
            return subprocess.CompletedProcess(arguments, 0, stdout, b""), ReapedPeaks(1, 1, 0.1)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        built = kernel_exec.build_table_files(
            kernel_io.spec_bytes(SPEC),
            Path("tables"),
            ["default"],
            inputs=STAMP,
            threads=1,
            symbols=1,
            payloads=payloads,
        )
        return built, calls

    def test_each_answer_line_carries_its_payloads_byte_count(self, monkeypatch):
        """Each `build-tables` answer line is `{config, digest, windows_bytes}`, and `TableBuild.windows_bytes` holds each configuration's count beside its digest. With `payloads`, the crate is spawned with them and told to write each configuration's payload into its pipe (`--windows=<config>=/dev/fd/<number>`), and a payload it never writes is an empty stream."""
        pipes = kernel_exec.PayloadPipes(["default"], lambda _name, source: source.read())
        try:
            path = pipes.path("default")
            built, calls = self._answered(
                monkeypatch, b'{"config":"default","digest":"d0","windows_bytes":12345}\n', pipes
            )
        finally:
            pipes.close_write_ends()
        assert pipes.finish() == ({"default": b""}, None)
        assert (built.digests, built.windows_bytes) == ({"default": "d0"}, {"default": 12345})
        ((arguments, passed),) = calls
        assert passed is pipes and f"--windows=default={path}" in arguments
        _built, calls = self._answered(monkeypatch, b'{"config":"default","digest":"d0","windows_bytes":0}\n')
        ((arguments, passed),) = calls
        assert passed is None and not [
            argument for argument in arguments if argument.startswith("--windows=")
        ]

    @pytest.mark.parametrize(
        "line",
        [
            b'{"config":"default","digest":"d0"}',
            b'{"config":"default","digest":"d0","windows_bytes":"12"}',
            b'{"config":"default","digest":"d0","windows_bytes":12.0}',
            b'{"config":"default","digest":"d0","windows_bytes":true}',
            b'{"config":"default","digest":"d0","windows_bytes":null}',
            b'{"config":"default","digest":"d0","windows_bytes":1,"extra":1}',
        ],
        ids=["no count", "a string", "a float", "a boolean", "null", "an extra key"],
    )
    def test_an_answer_line_without_an_integer_byte_count_is_refused(self, monkeypatch, line):
        """An answer line whose `windows_bytes` is missing or is not an integer, or that carries any other key, raises `KernelRunError`, so a caller never checks what it received against a count the crate did not state."""
        with pytest.raises(
            kernel_exec.KernelRunError, match=r"line 1 is not a \{config, digest, windows_bytes\}"
        ):
            self._answered(monkeypatch, line + b"\n")

    def test_a_missing_binary_names_the_recipe_that_builds_one(self, monkeypatch, tmp_path):
        monkeypatch.setattr(kernel_exec, "BINARY", tmp_path / "ams-kernel")
        with pytest.raises(kernel_exec.KernelRunError) as raised:
            kernel_exec._guard_verdicts(SPEC, tmp_path / "spec.json")
        assert "make kernel-build" in str(raised.value)

    def test_a_machine_without_cargo_names_the_remedy(self, monkeypatch):
        def absent(*arguments, **rest):
            raise FileNotFoundError("cargo")

        monkeypatch.setattr(kernel_exec.subprocess, "run", absent)
        with pytest.raises(kernel_exec.KernelBuildError) as raised:
            kernel_exec.cargo_build()
        assert "Rust toolchain" in str(raised.value)

    def test_a_build_keeps_the_relink_lock_through_the_new_binarys_first_run(self, monkeypatch, tmp_path):
        """macOS kills a new binary's first run if the file disappears during its scan, so `cargo_build` runs the binary to its exit before another build may replace it, and a first run that ends in anything but the usage exit fails the build."""
        monkeypatch.setattr(kernel_exec, "LOCK_PATH", tmp_path / "relink.lock")
        ran = []
        first_run_exit = 2

        def run(arguments, **rest):
            with kernel_exec.LOCK_PATH.open() as second_open, pytest.raises(BlockingIOError):
                fcntl.flock(second_open, fcntl.LOCK_SH | fcntl.LOCK_NB)
            ran.append(arguments[0])
            returncode = 0 if arguments[0] == "cargo" else first_run_exit
            return subprocess.CompletedProcess(arguments, returncode, b"", b"")

        monkeypatch.setattr(kernel_exec.subprocess, "run", run)
        kernel_exec.cargo_build()
        assert ran == ["cargo", str(kernel_exec.BINARY)]

        first_run_exit = -9
        with pytest.raises(kernel_exec.KernelRunError, match="exited -9 on its first run"):
            kernel_exec.cargo_build()

    def test_a_caller_that_never_runs_cargo_waits_for_a_relink_before_it_looks_for_the_binary(
        self, monkeypatch, tmp_path
    ):
        """A build holds the relink lock exclusively while cargo replaces the binary, and the check a no-cargo caller makes for the binary takes the lock shared, so it answers once the build has let go and finds the binary the build left."""
        monkeypatch.setattr(kernel_exec, "LOCK_PATH", tmp_path / "relink.lock")
        binary = tmp_path / "ams-kernel"
        monkeypatch.setattr(kernel_exec, "BINARY", binary)
        answers: list[bool] = []
        with kernel_exec._relink_lock(fcntl.LOCK_EX):
            checker = threading.Thread(target=lambda: answers.append(kernel_exec._prebuilt_binary_exists()))
            checker.start()
            checker.join(0.2)
            assert checker.is_alive() and answers == []
            binary.write_bytes(b"")
        checker.join(10)
        assert answers == [True]
        binary.unlink()
        assert kernel_exec._prebuilt_binary_exists() is False

    def test_make_kernel_build_takes_the_relink_lock_and_leaves_cargo_on_the_terminal(
        self, monkeypatch, tmp_path
    ):
        """A `make kernel-build` by hand beside a running suite replaces the binary like any other build, so its recipe is this module's build and not cargo's. An author still sees all of cargo's output, not the first run's usage text, and a failed build ends in one line."""
        recipe = subprocess.run(
            ["make", "-n", "kernel-build"],
            cwd=kernel_exec.REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "python -m engine.pipeline.kernel_exec" in recipe.stdout
        monkeypatch.setattr(kernel_exec, "LOCK_PATH", tmp_path / "relink.lock")
        captured = {}
        cargo_exit = 0

        def run(arguments, **rest):
            captured[arguments[0]] = rest["capture_output"]
            returncode = cargo_exit if arguments[0] == "cargo" else 2
            return subprocess.CompletedProcess(arguments, returncode, None, None)

        monkeypatch.setattr(kernel_exec.subprocess, "run", run)
        kernel_exec.main()
        assert captured == {"cargo": False, str(kernel_exec.BINARY): True}

        cargo_exit = 101
        with pytest.raises(SystemExit, match=r"^the kernel did not build \(cargo exited 101\)$"):
            kernel_exec.main()

    def test_the_crate_is_built_once_per_process(self, monkeypatch):
        """`ensure_built` runs `cargo_build` once per process. `_BUILT` is a module attribute so a test can reset it."""
        builds = []
        monkeypatch.setattr(kernel_exec, "_BUILT", False)
        monkeypatch.setattr(kernel_exec, "cargo_build", lambda: builds.append(1))
        kernel_exec.ensure_built()
        kernel_exec.ensure_built()
        kernel_exec.ensure_built()
        assert builds == [1]

    def test_a_named_mode_overrides_the_processs_own_mode_set(self, monkeypatch, tmp_path):
        """A `SettlementModes` passed to `_settle_cases` overrides the module defaults in both directions. With every default on, modes that turn both off add `--candidacy-prospect` and `--follower-prefer-slots-off`. With every default off, modes that turn both on add no flag."""
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        calls = []

        class Finished:
            returncode = 0
            stdout = (case + '\t{"settled":"trace"}\n').encode()
            stderr = b""

        def run(arguments, verb, stdin=None, *, timeout):
            calls.append(arguments)
            return Finished()

        monkeypatch.setattr(kernel_exec, "_run_kernel", run)
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, True)
        kernel_exec._settle_cases(
            tmp_path / "spec.json",
            [case],
            frozenset(),
            kernel_exec.SettlementModes(simulated_prospect=False, follower_prefer_slots=False),
        )
        assert calls[0][4:] == ["--candidacy-prospect", "--follower-prefer-slots-off"]
        for _flag, module, attribute in kernel_exec.MODE_FLAGS:
            monkeypatch.setattr(module, attribute, False)
        kernel_exec._settle_cases(
            tmp_path / "spec.json",
            [case],
            frozenset(),
            kernel_exec.SettlementModes(simulated_prospect=True, follower_prefer_slots=True),
        )
        assert calls[1][4:] == []

    def test_a_refused_window_carries_the_crates_bucket_and_sentence(self, monkeypatch):
        """A crate refusal is `{raise, message}`. The caller gets a `SettleError` whose bucket is the `raise` value and whose message is the crate's message verbatim. It is not a `KernelRunError`, which is reserved for a failure of the kernel interface itself."""
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        message = (
            "E-UNACCEPTED-EXIT: qsPea.half.ex-y5 committed an exit at x-height but qsTea has no acceptor cell"
        )
        refusal = json.dumps({"raise": "E-UNREACHABLE", "message": message}, separators=(",", ":"))

        class Finished:
            returncode = 0
            stdout = (case + "\t" + refusal + "\n").encode()
            stderr = b""

        monkeypatch.setattr(kernel_exec, "_run_kernel", lambda *arguments, **rest: Finished())
        with pytest.raises(SettleError) as raised:
            kernel_exec.settle_windows(SPEC, [case], frozenset())
        assert raised.value.bucket == "E-UNREACHABLE"
        assert str(raised.value) == message
        assert not isinstance(raised.value, kernel_exec.KernelRunError)
        with pytest.raises(SettleError) as traced:
            kernel_exec.settle_cases(SPEC, [case], frozenset(), decode=kernel_exec.trace_of)
        assert traced.value.bucket == "E-UNREACHABLE"
        assert str(traced.value) == message

    def test_settled_only_is_included_in_the_argv_settle_windows_builds_and_no_other(self, monkeypatch):
        """Only `settle_windows` passes `--settled-only` and gets the seven-field case result. `settle_cases` and `settle_sequences` get the full trace, because their callers need the ranking."""
        case = kernel_exec.case_line(LeftContext("edge"), RightToken("letter", "qsMay"), (EDGE,) * 4)
        record = {"cell": ["qsMay", "full", None, None, []], "junction": None, "extension": 0}
        trace = {
            "settled": record,
            "prospect": 0,
            "joint_tiebreak": False,
            "notes": [],
            "fired": [],
            "decided_stage": "only-candidate",
            "runner_up": None,
            "ranked": [],
            "eliminations": [],
        }
        calls = []

        def run(arguments, verb, stdin=None, *, timeout):
            calls.append(arguments)
            result = (
                "qsMay\tfull\t\t\t\t\t0"
                if "--settled-only" in arguments
                else json.dumps(trace, separators=(",", ":"))
            )

            class Finished:
                returncode = 0
                stdout = (case + "\t" + result + "\n").encode()
                stderr = b""

            return Finished()

        monkeypatch.setattr(kernel_exec, "_run_kernel", run)
        settled = kernel_exec.settle_windows(SPEC, [case], frozenset())[0]
        assert settled is not None and settled.cell.rune == "qsMay"
        assert kernel_exec.settle_cases(SPEC, [case], frozenset())[0] == trace
        traces = kernel_exec.settle_sequences(SPEC, [((RightToken("letter", "qsMay"),), frozenset())])[0]
        assert traces[0].settled is settled
        assert ["--settled-only" in arguments for arguments in calls] == [True, False, False]

    def test_the_settled_only_case_result_is_the_traces_own_settled_record(self):
        """Through the real binary over the mini alphabet: for every window of every text up to length three, `settle_windows` returns the same `Settled` object that `settle_sequences` reads from that window's trace. Checking identity, not equality, shows that both decoders intern into one table."""
        guard = kernel_exec.guard_sweep(SPEC)
        alphabet = sorted(ch for ch in conform.spec_alphabet(SPEC) if ord(ch) >= 0xE650)
        texts = [
            "".join(combo) for length in (1, 2, 3) for combo in itertools.product(alphabet, repeat=length)
        ]
        requests = [
            (
                settle.form_ligatures(
                    SPEC, settle.tokens_from_codepoints(SPEC, [ord(ch) for ch in text]), guard
                ),
                frozenset(),
            )
            for text in texts
        ]
        traced = kernel_exec.settle_sequences(SPEC, requests)
        cases = []
        expected = []
        for (tokens, _features), traces in zip(requests, traced):
            left = LeftContext("edge")
            for position, (token, trace) in enumerate(zip(tokens, traces)):
                rights = tuple(
                    tokens[index] if index < len(tokens) else EDGE
                    for index in range(position + 1, position + 5)
                )
                cases.append(kernel_exec.case_line(left, token, rights))
                expected.append(trace.settled)
                left = LeftContext("letter", trace.settled)
        settled = kernel_exec.settle_windows(SPEC, cases, frozenset())
        assert len(settled) == len(expected) > len(texts)
        assert all(got is want for got, want in zip(settled, expected))

    def test_a_forged_left_record_survives_the_case_line_both_ways(self):
        """The seven left-record fields pass through the case line intact. A left with adjustments, a junction, and a nonzero extension comes back as the same record under both result formats. Where the crate refuses such a left, the E-UNACCEPTED-EXIT message, the only place the left's full `cell_label` is written out with its adjustments, is identical under both formats and names every adjustment."""
        joined = LeftContext(
            "letter",
            Settled(
                CellId("qsMay", "full", None, "x-height", ("locked", "en-ext-1")),
                junction="x-height",
                extension=1,
            ),
        )
        case = kernel_exec.case_line(joined, RightToken("letter", "qsIt"), (EDGE,) * 4)
        assert case.split("\t")[: kernel_exec.CASE_INPUT_FIELD] == [
            "letter",
            "qsMay",
            "full",
            "",
            "x-height",
            "locked,en-ext-1",
            "x-height",
            "1",
        ]
        assert case.split("\t")[kernel_exec.CASE_INPUT_FIELD] == "qsIt"
        settled = kernel_exec.settle_windows(SPEC, [case], frozenset())[0]
        traced = kernel_exec.settle_cases(SPEC, [case], frozenset(), decode=kernel_exec.trace_of)[0]
        assert settled is traced.settled
        unaccepted = LeftContext(
            "letter",
            Settled(
                CellId("qsTea", "full", None, "top", ("locked", "en-ext-1")), junction="top", extension=1
            ),
        )
        case = kernel_exec.case_line(unaccepted, RightToken("letter", "qsIt"), (EDGE,) * 4)
        with pytest.raises(SettleError) as fields:
            kernel_exec.settle_windows(SPEC, [case], frozenset())
        with pytest.raises(SettleError) as trace:
            kernel_exec.settle_cases(SPEC, [case], frozenset(), decode=kernel_exec.trace_of)
        assert str(fields.value) == str(trace.value)
        assert fields.value.bucket == trace.value.bucket == "E-UNREACHABLE"
        assert "locked" in str(fields.value) and "en-ext-1" in str(fields.value)

    def test_settle_windows_returns_one_settled_per_case_in_the_order_given(self, monkeypatch):
        """`settle_windows` returns one `Settled` per case, in the order given, and splits the cases into invocations of at most `batch` windows (`SETTLE_WINDOW_BATCH` by default)."""
        sizes = []
        original = kernel_exec._settle_cases

        def recording(spec_path, cases, features, modes=None, decode=None, settled_only=False):
            sizes.append(len(cases))
            assert settled_only
            return original(spec_path, cases, features, modes, decode, settled_only)

        monkeypatch.setattr(kernel_exec, "_settle_cases", recording)
        names = ("qsMay", "qsIt", "qsTea", "qsDay", "qsOy")
        cases = [
            kernel_exec.case_line(LeftContext("edge"), RightToken("letter", name), (EDGE,) * 4)
            for name in names
        ]
        settled = kernel_exec.settle_windows(SPEC, cases, frozenset(), batch=2)
        assert [None if outcome is None else outcome.cell.rune for outcome in settled] == list(names)
        assert sizes == [2, 2, 1]

    def test_settle_windows_can_give_none_for_a_refusal_and_keep_the_batch(self, monkeypatch):
        """With `on_error="drop"`, a refused case gets `None` in its slot and every other case decodes as usual, in order. This lets a caller prefill windows it may never read without one refusal failing the batch. The stubbed case results are settled-only tab records with one JSON refusal among them, so the test also checks that a refusal is recognized by its leading brace."""
        names = ("qsMay", "qsIt", "qsTea")
        cases = [
            kernel_exec.case_line(LeftContext("edge"), RightToken("letter", name), (EDGE,) * 4)
            for name in names
        ]
        results = [f"{name}\tfull\t\t\t\t\t0" for name in names]
        results[1] = json.dumps(
            {"raise": "E-AMBIGUOUS", "message": "qsIt: two candidates tie at every stage"},
            separators=(",", ":"),
        )

        class Finished:
            returncode = 0
            stdout = ("".join(f"{case}\t{result}\n" for case, result in zip(cases, results))).encode()
            stderr = b""

        monkeypatch.setattr(kernel_exec, "_run_kernel", lambda *arguments, **rest: Finished())
        settled = kernel_exec.settle_windows(SPEC, cases, frozenset(), on_error="drop")
        assert [None if outcome is None else outcome.cell.rune for outcome in settled] == [
            "qsMay",
            None,
            "qsTea",
        ]
        with pytest.raises(SettleError):
            kernel_exec.settle_windows(SPEC, cases, frozenset())

    def test_one_spec_is_dumped_once_however_many_calls_read_it(self, monkeypatch, tmp_path):
        """The guard sweep and every settlement batch for one spec read one `spec.json`, written once per process. A pool worker handed its parent's dump (`adopt_spec_dump`) writes none, and the parent's file outlives the adopted entry's eviction, since the parent owns it."""
        dumps = []
        original = kernel_exec.kernel_io.write_spec

        def counting(spec, path):
            dumps.append(path)
            return original(spec, path)

        monkeypatch.setattr(kernel_exec, "_SPEC_DUMPS", OrderedDict())
        monkeypatch.setattr(kernel_exec, "_GUARD_SWEEPS", OrderedDict())
        monkeypatch.setattr(kernel_exec.kernel_io, "write_spec", counting)
        guard = kernel_exec.guard_sweep(SPEC)
        settled = kernel_exec.settle_codepoints(SPEC, [0xE665, 0xE670], frozenset(), guard)
        assert [outcome.cell.rune for outcome in settled] == ["qsMay", "qsIt"]
        assert len(dumps) == 1

        parent = tmp_path / "spec.json"
        original(SPEC, parent)
        worker = fixtures.mini_spec()
        kernel_exec.adopt_spec_dump(worker, parent)
        settled = kernel_exec.settle_codepoints(
            worker, [0xE665, 0xE670], frozenset(), kernel_exec.guard_sweep(worker)
        )
        assert [outcome.cell.rune for outcome in settled] == ["qsMay", "qsIt"]
        assert len(dumps) == 1
        held = [fixtures.mini_spec() for _ in range(kernel_exec._SPEC_DUMPS_CAP)]
        for spec in held:
            kernel_exec._spec_dump(spec)
        assert id(worker) not in kernel_exec._SPEC_DUMPS and parent.is_file()

    def test_a_second_sweep_of_one_spec_runs_no_second_process(self, monkeypatch):
        """`guard_sweep` memoizes on spec identity: repeated calls with one spec run one `guard-sweep` invocation, and a second spec object that is equal to the first gets its own invocation."""
        sweeps = []
        original = kernel_exec._guard_verdicts

        def counting(spec, spec_path):
            sweeps.append(spec_path)
            return original(spec, spec_path)

        monkeypatch.setattr(kernel_exec, "_GUARD_SWEEPS", OrderedDict())
        monkeypatch.setattr(kernel_exec, "_guard_verdicts", counting)
        first = kernel_exec.guard_sweep(SPEC)
        assert kernel_exec.guard_sweep(SPEC) is first
        assert len(sweeps) == 1
        assert kernel_exec.guard_sweep(fixtures.mini_spec()) == first
        assert len(sweeps) == 2

    def test_guard_sweep_returns_the_complete_guard_verdict_map(self):
        verdicts = kernel_exec.guard_sweep(SPEC)
        letters = tuple(RightToken("letter", name) for name in sorted(SPEC.runes))
        ligatures = tuple(name for name, rune in SPEC.runes.items() if rune.sequence)
        second_slots = (*letters, EDGE, SPACE, ZWNJ, NAMER_DOT, UNKNOWN)
        assert len(verdicts) == len(ligatures) * len(letters) * len(second_slots)
        assert set(verdicts.values()) <= {False, True}
        first = letters[0]
        for ligature in ligatures:
            assert (ligature, first, ZWNJ) in verdicts
            assert (ligature, first, NAMER_DOT) in verdicts

    def test_one_configuration_sweeps_the_same_keys_and_the_quantified_verdict_needs_every_one_to_block(self):
        """`guard_sweep_under` returns one configuration's guard verdict map with the same keys as the quantified map from `guard_sweep`, and runs the crate on every call. A quantified verdict blocks only where the verdict under every subset of the capability-unlock features blocks; `guard.rs` quantifies over the same powerset."""
        quantified = kernel_exec.guard_sweep(SPEC)
        features = spec_load.capability_features(SPEC)
        maps = [
            kernel_exec.guard_sweep_under(SPEC, frozenset(subset))
            for size in range(len(features) + 1)
            for subset in itertools.combinations(features, size)
        ]
        assert len(maps) == 2 ** len(features)
        assert all(verdict_map.keys() == quantified.keys() for verdict_map in maps)
        for key, blocked in quantified.items():
            assert blocked == all(verdict_map[key] for verdict_map in maps), key


class TestResolveKern:
    """`resolve_kern`, the crate's kern resolution, as plain data; engine/test_kern.py and engine/test_kern_glyphs.py hold what `kern.resolve` decodes it to through the real binary."""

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
    def _answered(cls, monkeypatch, stdout: bytes, returncode: int = 0):
        """Run `resolve_kern` over two mini cells, a `default` table with one break row and a head, and an `ss03` table handed alone, against a stubbed `resolve-kern` that exits `returncode` with `stdout`. Return what it returns beside the arguments the stub ran with and every input the stub read, by label."""
        from engine.pipeline.model import GlyphRecord
        from engine.tools.peak_rss import ReapedPeaks

        calls = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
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
        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        decision = table_module.DecisionTable(
            config="default", zwnj_before=frozenset({"qsTea.full", "qsPea.half"})
        )
        answer = kernel_exec.resolve_kern(
            cls.KERNED,
            [(cls.PEA, GlyphRecord("qsPea.half", ("#",)))],
            [(cls.TEA, GlyphRecord("qsTea.full", ("##",)))],
            [
                ("default", (table_module.JoinRow("qsPea.half", "qsTea.full", "break", 0),), decision),
                ("ss03", (), None),
            ],
            [("qsTea.ss10", 1)],
        )
        return answer, calls

    def test_the_inputs_go_in_on_pipes(self, monkeypatch):
        """The spec dump, the kern request on standard input and each configuration's join rows each reach the crate on a pipe of its own, the request naming each table's pipe, its head's label sets sorted and `null` where the head lists none, and `null` whole for a table handed alone."""
        _answer, calls = self._answered(monkeypatch, self.RESOLVED)
        ((arguments, read),) = calls
        assert arguments[1:3] == ["resolve-kern", arguments[2]] and arguments[2].startswith("/dev/fd/")
        assert arguments[3:] == ["-"]
        assert read["spec"] == kernel_io.spec_bytes(self.KERNED)
        assert (
            read["joins default"]
            == b"# join table, config default\nleft\tright\tjunction\textension\nqsPea.half\tqsTea.full\tbreak\t0\n"
        )
        assert read["joins ss03"] == b"# join table, config ss03\nleft\tright\tjunction\textension\n"
        request = json.loads(read["request"])
        assert list(request) == ["format", "kern", "cells", "realized", "tables", "ss10", "inventory"]
        assert request["format"] == kernel_io.KERN_REQUEST_FORMAT and request["inventory"] is None
        assert request["kern"]["runes"]["qsPea"]["records"][0]["by"] == -1
        assert [entry["cell"] for entry in request["cells"] + request["realized"]] == [
            ["qsPea", "half", None, None, []],
            ["qsTea", "full", None, None, []],
        ]
        default, alone = request["tables"]
        assert default["joins"].startswith("/dev/fd/") and default["beside"]["zwnj_before"] == [
            "qsPea.half",
            "qsTea.full",
        ]
        assert default["beside"]["edge_after"] is None and alone["beside"] is None
        assert request["ss10"] == [["qsTea.ss10", 1]]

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
        """An answer that does not parse, issues that are not nonempty `[code, message]` pairs beside distinct configurations, a resolution missing a key or holding one more, breaks that name their configurations twice, list configurations by indexes they do not have or without the empty list first, hold a break that is not two of the cells and a nonempty one of the lists, or hold one break twice, or a side, a cell's side or a pair that does not name its own sides, cells, records, configuration lists and breaks, raises `KernelRunError`, so `kern.resolve` decodes nothing the crate did not answer."""
        with pytest.raises(kernel_exec.KernelRunError, match="resolve-kern"):
            self._answered(monkeypatch, stdout)

    def test_a_usage_error_and_a_failed_run_raise_naming_the_verb(self, monkeypatch):
        """Exit 2 is a usage error and any other nonzero exit the crate's own refusal of its inputs; each raises `KernelRunError` naming `resolve-kern` and reads no answer."""
        with pytest.raises(
            kernel_exec.KernelRunError, match="support resolve-kern yet, or rejected the invocation"
        ):
            self._answered(monkeypatch, b"", returncode=2)
        with pytest.raises(kernel_exec.KernelRunError, match="exited 1 on resolve-kern"):
            self._answered(monkeypatch, b"", returncode=1)

    def test_without_cargo_a_missing_binary_raises_and_nothing_is_built(self, monkeypatch, tmp_path):
        """With `cargo` false the call runs the binary already built and never cargo, the review server's kern routes' mode: with no binary it raises `KernelRunError` naming the path, and neither `ensure_built` nor `cargo_build` runs."""

        def refuse(*_args, **_kwargs):
            raise AssertionError("resolve_kern ran cargo")

        monkeypatch.setattr(kernel_exec, "BINARY", tmp_path / "ams-kernel")
        monkeypatch.setattr(kernel_exec, "ensure_built", refuse)
        monkeypatch.setattr(kernel_exec, "cargo_build", refuse)
        with pytest.raises(kernel_exec.KernelRunError, match="no kernel binary at .*ams-kernel.*never cargo"):
            kernel_exec.resolve_kern(SPEC, [], [], [], [], cargo=False)

    def test_the_real_binary_answers_a_resolution_of_the_mini_spec(self):
        """The built binary resolves the kerned mini spec's one record over one break, so the answer the stubs above stand in for is the binary's."""
        from engine.pipeline.model import GlyphRecord

        answer = kernel_exec.resolve_kern(
            self.KERNED,
            [(self.PEA, GlyphRecord("qsPea.half", ("#",))), (self.TEA, GlyphRecord("qsTea.full", ("##",)))],
            [],
            [("default", (table_module.JoinRow("qsPea.half", "qsTea.full", "break", 0),), None)],
            [],
        )
        assert answer.internal is None and answer.issues is None
        assert answer.breaks.configs == ("default", "ss10")
        (pair,) = answer.pairs
        assert (pair.by, pair.deciders, pair.configs, pair.members) == (
            -1,
            ((0, False),),
            ("default",),
            ((self.PEA, self.TEA),),
        )
        assert answer.sides[pair.leading][:2] == ("qsPea", "leading") and answer.sides[pair.following][
            :2
        ] == ("qsTea", "following")


class TestKernInventory:
    """`kern_inventory`, the crate's kern inventory, as plain data; engine/test_kern_inventory.py holds the document it answers to the witness search and the layout the crate's `kern_ladder` and `kern_document` give."""

    PEA = TestResolveKern.PEA
    TEA = TestResolveKern.TEA
    SUMMARY = b'{"texts":1,"pairs":2,"settled":3,"sources":{"bare":1,"letters":1}}\n'
    DOCUMENT = '{"format":"ams-kern-inventory/1","notation":"·Pea | ·Tea"}\n'.encode()

    @classmethod
    def _answered(cls, monkeypatch, stdout: bytes, returncode: int = 0, answers=None, modes=None):
        """Run `kern_inventory` over two mini cells and a `default` table with one break row, the Manual's one word, a stamp and, given, canned `answers`, against a stubbed `kern-inventory` that exits `returncode` with `stdout`. Return what it returns beside the arguments the stub ran with and every input the stub read, by label."""
        from engine.pipeline.model import GlyphRecord
        from engine.tools.peak_rss import ReapedPeaks

        calls = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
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
        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        answer = kernel_exec.kern_inventory(
            SPEC,
            [(cls.PEA, GlyphRecord("qsPea.half", ("#",))), (cls.TEA, GlyphRecord("qsTea.full", ("##",)))],
            [],
            [("default", (table_module.JoinRow("qsPea.half", "qsTea.full", "break", 0),), None)],
            [],
            words=[(0xE650, 0xE652)],
            marks={},
            stamp={"tables": "tables-1", "manual": "manual-1"},
            answers=answers,
            unlisted="error",
            modes=modes,
        )
        return answer, calls

    def test_the_inputs_go_in_on_pipes_with_the_inventory_and_the_canned_answers(self, monkeypatch):
        """The kern request on standard input carries the inventory section, the Manual's words, the marks and the stamp; canned answers reach the crate on a pipe of their own, which `--settle-answers=` names, after the mode flags of the mode set asked for."""
        _answer, calls = self._answered(
            monkeypatch,
            self.SUMMARY + self.DOCUMENT,
            answers=[(None, (0xE650, 0xE652), [self.PEA, self.TEA]), ("default", (0xE650,), None)],
            modes=kernel_exec.SettlementModes(simulated_prospect=False, follower_prefer_slots=True),
        )
        ((arguments, read),) = calls
        assert arguments[1] == "kern-inventory" and arguments[2].startswith("/dev/fd/")
        assert arguments[3:5] == ["-", "--candidacy-prospect"]
        assert arguments[5] == f"--settle-answers=/dev/fd/{arguments[5].rsplit('/', 1)[1]}"
        request = json.loads(read["request"])
        assert request["inventory"] == {
            "words": [[0xE650, 0xE652]],
            "marks": {},
            "stamp": {"tables": "tables-1", "manual": "manual-1"},
        }
        canned = json.loads(read["answers"])
        assert canned["unlisted"] == "error"
        assert canned["answers"] == [
            [None, [0xE650, 0xE652], [["qsPea", "half", None, None, []], ["qsTea", "full", None, None, []]]],
            ["default", [0xE650], None],
        ]
        _answer, calls = self._answered(monkeypatch, self.SUMMARY + self.DOCUMENT)
        ((arguments, read),) = calls
        assert "answers" not in read and not any(word.startswith("--settle-answers") for word in arguments)

    def test_the_answer_decodes_into_the_document_s_bytes_and_its_counts(self, monkeypatch):
        """The summary line's counts come back as numbers and the rest of the answer as the document's bytes, its trailing newline included and non-ASCII as UTF-8, beside the process's resident peak."""
        answer, _calls = self._answered(monkeypatch, self.SUMMARY + self.DOCUMENT)
        assert answer.document == self.DOCUMENT
        assert (answer.texts, answer.pairs, answer.settled, answer.resident) == (1, 2, 3, 1)
        assert answer.sources == {"bare": 1, "letters": 1}
        assert answer.internal is None and answer.issues is None and answer.refused is None

    def test_the_three_error_answers_are_their_messages(self, monkeypatch):
        """An invariant that fails, the authoring errors beside the configurations, and what `KernInventoryError` carries each come back as data with no document, for `kern_inventory.build_inventory` to raise."""
        answer, _calls = self._answered(monkeypatch, b'{"internal":"default join row a\\tb\\tbreak: no"}\n')
        assert answer.internal == "default join row a\tb\tbreak: no" and answer.document == b""
        answer, _calls = self._answered(
            monkeypatch, b'{"configs":["default","ss03"],"issues":[["E-KERN-UNMATCHED","one"]]}\n'
        )
        assert answer.issues == (("E-KERN-UNMATCHED", "one"),) and answer.configs == ("default", "ss03")
        answer, _calls = self._answered(monkeypatch, b'{"inventory_error":"E650 breaks between a and b"}\n')
        assert answer.refused == "E650 breaks between a and b" and answer.document == b""

    @pytest.mark.parametrize(
        "stdout",
        [
            b"not json\n",
            b"[1]\n",
            b'{"texts":1,"pairs":2,"settled":3}\n' + DOCUMENT,
            b'{"texts":1,"pairs":2,"settled":3,"sources":{"bare":1,"letters":1},"extra":0}\n' + DOCUMENT,
            b'{"texts":-1,"pairs":2,"settled":3,"sources":{"bare":1,"letters":1}}\n' + DOCUMENT,
            b'{"texts":true,"pairs":2,"settled":3,"sources":{"bare":1,"letters":1}}\n' + DOCUMENT,
            b'{"texts":1,"pairs":2,"settled":3,"sources":{"bare":1}}\n' + DOCUMENT,
            b'{"texts":1,"pairs":2,"settled":3,"sources":{"bare":2,"letters":0}}\n' + DOCUMENT,
            SUMMARY,
            SUMMARY + b"{}",
            SUMMARY + b"{}\n{}\n",
            b'{"internal":"x"}\n' + DOCUMENT,
            b'{"inventory_error":3}\n',
            b'{"configs":["default"],"issues":[]}\n',
        ],
        ids=[
            "not JSON",
            "no object",
            "no sources",
            "an extra key",
            "a negative count",
            "a count that is no integer",
            "sources that do not add up to the pairs",
            "a step that witnessed nothing",
            "no document",
            "a document without its newline",
            "a document of two lines",
            "an error answer with a document",
            "a refusal that is no message",
            "no issue",
        ],
    )
    def test_an_answer_that_is_not_an_inventory_is_refused(self, monkeypatch, stdout):
        """An answer that does not parse, a summary line that is not the four counts with sources adding up to the pairs, a document that is not one line ending in its newline, and an error answer that is not one of the three alone raise `KernelRunError`."""
        with pytest.raises(kernel_exec.KernelRunError, match="kern-inventory"):
            self._answered(monkeypatch, stdout)

    def test_a_usage_error_and_a_failed_run_raise_naming_the_verb(self, monkeypatch):
        """Exit 2 is a usage error and any other nonzero exit the crate's own failure, a text the canned answers lack among them; each raises `KernelRunError` naming `kern-inventory`."""
        with pytest.raises(
            kernel_exec.KernelRunError, match="support kern-inventory yet, or rejected the invocation"
        ):
            self._answered(monkeypatch, b"", returncode=2)
        with pytest.raises(kernel_exec.KernelRunError, match="exited 1 on kern-inventory"):
            self._answered(monkeypatch, b"", returncode=1)

    def test_without_cargo_a_missing_binary_raises_and_nothing_is_built(self, monkeypatch, tmp_path):
        """With `cargo` false the call runs the binary already built and never cargo: with no binary it raises `KernelRunError` naming the path."""

        def refuse(*_args, **_kwargs):
            raise AssertionError("kern_inventory ran cargo")

        monkeypatch.setattr(kernel_exec, "BINARY", tmp_path / "ams-kernel")
        monkeypatch.setattr(kernel_exec, "ensure_built", refuse)
        monkeypatch.setattr(kernel_exec, "cargo_build", refuse)
        with pytest.raises(kernel_exec.KernelRunError, match="no kernel binary at .*ams-kernel.*never cargo"):
            kernel_exec.kern_inventory(
                SPEC, [], [], [], [], words=[], marks={}, stamp={"tables": "t", "manual": "m"}, cargo=False
            )

    def test_the_real_binary_builds_an_inventory_of_the_mini_spec(self):
        """The built binary builds the mini spec's inventory over one break, from canned answers and through its own walks: from the answers, ·Pea·Tea settles to the half ·Pea and witnesses the pair, written with its stance's `half` trait, and a text the answers lack fails the run when they say so; the walks settle ·Pea·Tea to the full ·Pea, which witnesses a pair of full ·Pea and refuses a table whose only break is the half ·Pea's, since no facing pair holds the break the text settles to."""
        from engine.pipeline.model import GlyphRecord

        def inputs(pea: CellId) -> tuple:
            label = f"qsPea.{pea.stance}"
            return (
                SPEC,
                [(pea, GlyphRecord(label, ("#",))), (self.TEA, GlyphRecord("qsTea.full", ("##",)))],
                [],
                [("default", (table_module.JoinRow(label, "qsTea.full", "break", 0),), None)],
                [],
            )

        rest = {"words": [], "marks": {}, "stamp": {"tables": "t", "manual": "m"}}
        canned = kernel_exec.kern_inventory(
            *inputs(self.PEA), **rest, answers=[(None, (0xE650, 0xE652), [self.PEA, self.TEA])]
        )
        assert canned.pairs == 1 and canned.sources == {"letters": 1}
        document = json.loads(canned.document)
        assert document["texts"][0]["notation"] == "·Pea.half | ·Tea"
        with pytest.raises(kernel_exec.KernelRunError, match="the canned answers hold no answer"):
            kernel_exec.kern_inventory(*inputs(self.PEA), **rest, answers=[], unlisted="error")
        full = CellId("qsPea", "full", None, None, ())
        walked = kernel_exec.kern_inventory(*inputs(full), **rest)
        assert walked.pairs == 1 and walked.sources == {"letters": 1}
        assert json.loads(walked.document)["texts"][0]["notation"] == "·Pea | ·Tea"
        refused = kernel_exec.kern_inventory(*inputs(self.PEA), **rest)
        assert refused.refused == (
            "E650:E652 breaks between qsPea.full and qsTea.full under default, which no facing pair holds"
        )


class TestLigatureOutgoing:
    """`ligature_outgoing` and `ligature_projections`, the crate's ligature outgoing check, as plain data; engine/test_ligature_outgoing_check.py and engine/test_ligature_outgoing_parity.py hold the check to the Python one."""

    MAPPINGS = [kernel_io.OutgoingMapping("AB", "joined", source="hook")]
    CLEAN = b'{"mappings":1,"windows":384}\n'
    MISMATCH = b'{"mismatch":{"ligature":"AB","stance":"joined","source":"B","source_stance":"hook","config":"default","left":"zwnj","right":["C","A","edge","edge"],"expected":"baseline","actual":null}}\n'

    @staticmethod
    def _synthetic(local_refuse=()) -> ResolvedSpec:
        """The synthetic scenario of engine/test_ligature_outgoing_check.py: the ligature AB of `fixtures.synthetic_spec`'s A and B, whose `joined` stance exits at B's baseline, with the refusals `local_refuse`."""
        from engine.pipeline.model import FamilyInfo, Policy, Rune, Stance, Surface

        spec = fixtures.synthetic_spec()
        exits = spec.runes["B"].stances["hook"].surface.exits
        ligature = Rune(
            "AB",
            sequence=("A", "B"),
            stances={"joined": Stance("joined", "joined", surface=Surface(exits=exits))},
            policy=Policy(order=("joined",), refuse=tuple(local_refuse)),
        )
        return replace(
            spec,
            runes={**spec.runes, "AB": ligature},
            registry=replace(
                spec.registry, families={**spec.registry.families, "AB": FamilyInfo(sequence=("A", "B"))}
            ),
        )

    @classmethod
    def _answered(cls, monkeypatch, stdout: bytes, returncode: int = 0, answers=None, modes=None):
        """Run `ligature_outgoing` over the synthetic spec and its one mapping under `default`, at three threads and with `answers` given, against a stubbed `ligature-outgoing` that exits `returncode` with `stdout`. Return what it returns beside the arguments the stub ran with and every input the stub read, by label."""
        from engine.tools.peak_rss import ReapedPeaks

        calls = []

        def reaped(arguments, verb, *, timeout, env=None, pipes=None, payloads=None):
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
            return subprocess.CompletedProcess(arguments, returncode, stdout, stderr), ReapedPeaks(7, 7, 0.1)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        answer = kernel_exec.ligature_outgoing(
            cls._synthetic(), cls.MAPPINGS, ["default"], threads=3, answers=answers, modes=modes
        )
        return answer, calls

    def test_the_inputs_go_in_on_pipes_with_the_width_the_modes_and_the_canned_answers(self, monkeypatch):
        """The spec and the request reach the crate on pipes, the request on standard input; the width and the mode flags of the mode set asked for follow the two positionals, and canned answers reach the crate on a pipe of their own, which `--settle-answers=` names."""
        _answer, calls = self._answered(
            monkeypatch,
            self.CLEAN,
            answers=[[(["x"], None)]],
            modes=kernel_exec.SettlementModes(simulated_prospect=False, follower_prefer_slots=True),
        )
        ((arguments, read),) = calls
        assert arguments[1] == "ligature-outgoing" and arguments[2].startswith("/dev/fd/")
        assert arguments[3:6] == ["-", "--threads=3", "--candidacy-prospect"]
        assert arguments[6] == f"--settle-answers=/dev/fd/{arguments[6].rsplit('/', 1)[1]}"
        assert read["spec"] == kernel_io.spec_bytes(self._synthetic())
        assert json.loads(read["request"]) == json.loads(
            kernel_io.outgoing_request_json(self.MAPPINGS, ["default"])
        )
        assert json.loads(read["answers"])["answers"] == [[[["x"], None]]]
        _answer, calls = self._answered(monkeypatch, self.CLEAN)
        ((arguments, read),) = calls
        assert "answers" not in read and not any(word.startswith("--settle-answers") for word in arguments)

    def test_each_answer_decodes_into_its_counts_its_mismatch_or_its_refusal(self, monkeypatch):
        """A clean check's counts, a mismatch's fields and a refusal's bucket and message each come back as data, beside the process's resident peak."""
        answer, _calls = self._answered(monkeypatch, self.CLEAN)
        assert (answer.mappings, answer.windows, answer.mismatch, answer.refusal, answer.resident) == (
            1,
            384,
            None,
            None,
            7,
        )
        answer, _calls = self._answered(monkeypatch, self.MISMATCH)
        assert answer.mismatch == kernel_exec.OutgoingMismatch(
            "AB", "joined", "B", "hook", "default", "zwnj", ("C", "A", "edge", "edge"), "baseline", None
        )
        assert answer.refusal is None and answer.resident == 7
        answer, _calls = self._answered(
            monkeypatch, b'{"refusal":{"bucket":"E-AMBIGUOUS","message":"two"}}\n'
        )
        assert answer.refusal == ("E-AMBIGUOUS", "two") and answer.mismatch is None

    @pytest.mark.parametrize(
        "stdout",
        [
            b"not json\n",
            b"[1]\n",
            b'{"mappings":1}\n',
            b'{"mappings":1,"windows":-1}\n',
            b'{"mappings":true,"windows":1}\n',
            CLEAN + CLEAN,
            CLEAN.rstrip(),
            MISMATCH.replace(b'"actual":null', b'"actual":"baseline"'),
            MISMATCH.replace(b'"edge","edge"]', b'"edge"]'),
            MISMATCH.replace(b',"left":"zwnj"', b""),
            b'{"refusal":{"bucket":"E-AMBIGUOUS"}}\n',
            b'{"refusal":"E-AMBIGUOUS"}\n',
        ],
        ids=[
            "not JSON",
            "no object",
            "no windows",
            "a negative count",
            "a count that is no integer",
            "two lines",
            "no newline",
            "a mismatch whose junctions agree",
            "a window of three slots",
            "a mismatch without its left",
            "a refusal without its message",
            "a refusal that is no object",
        ],
    )
    def test_an_answer_that_is_not_a_verdict_is_refused(self, monkeypatch, stdout):
        """An answer that does not parse, counts that are not two counts, a mismatch that is not the nine fields with four slots and two different junctions, a refusal that is not a bucket and a message, and an answer that is not one line raise `KernelRunError`."""
        with pytest.raises(kernel_exec.KernelRunError, match="ligature-outgoing"):
            self._answered(monkeypatch, stdout)

    def test_a_usage_error_and_a_failed_run_raise_naming_the_verb(self, monkeypatch):
        """Exit 2 is a usage error and any other nonzero exit the crate's own failure, a request the spec does not resolve among them; each raises `KernelRunError` naming `ligature-outgoing`."""
        with pytest.raises(
            kernel_exec.KernelRunError, match="support ligature-outgoing yet, or rejected the invocation"
        ):
            self._answered(monkeypatch, b"", returncode=2)
        with pytest.raises(kernel_exec.KernelRunError, match="exited 1 on ligature-outgoing"):
            self._answered(monkeypatch, b"", returncode=1)

    def test_the_real_binary_checks_the_synthetic_ligature_and_answers_its_projections(self):
        """The built binary checks the synthetic ligature clean, and reports the baseline junction a local refusal before C loses; without settling, it answers `_right_windows`' windows and the dumps of `_projection_pair`'s projections. A mapping the spec does not resolve fails the run."""
        from engine.pipeline.ligature_outgoing_check import _projection_pair, _right_windows
        from engine.pipeline.model import Condition, PolicyRecord, When

        spec = self._synthetic()
        clean = kernel_exec.ligature_outgoing(spec, self.MAPPINGS, ["default"], threads=2)
        assert (clean.mappings, clean.windows) == (1, (len(spec.runes) + 4) ** 2 * 4)
        assert clean.resident is None or clean.resident > 0
        refusal = PolicyRecord("refuse", exit="baseline", when=When(right=Condition(family=("C",))))
        lost = kernel_exec.ligature_outgoing(self._synthetic((refusal,)), self.MAPPINGS, ["default"])
        assert lost.mismatch is not None
        assert (lost.mismatch.expected, lost.mismatch.actual, lost.mismatch.right[0]) == (
            "baseline",
            None,
            "C",
        )
        windows, dumps = kernel_exec.ligature_projections(spec, self.MAPPINGS, ["default"])
        assert windows == [
            tuple(token.rune or token.kind for token in window) for window in _right_windows(spec)
        ]
        rune = spec.runes["AB"]
        projections = _projection_pair(spec, rune, rune.stances["joined"], {"stance": "hook"})
        assert dumps == [tuple(kernel_io.spec_json(projected) for projected in projections)]
        with pytest.raises(kernel_exec.KernelRunError, match="AB has no stance wide"):
            kernel_exec.ligature_outgoing(spec, [kernel_io.OutgoingMapping("AB", "wide")], ["default"])


@pytest.mark.parametrize(
    ("deep", "prospect", "follower_prefers", "wanted"),
    [
        (True, True, True, True),
        (True, True, False, True),
        (True, False, True, True),
        (True, False, False, False),
        (False, True, True, False),
        (False, False, False, False),
    ],
)
def test_the_class_grain_rule_needs_a_fiber_source(monkeypatch, deep, prospect, follower_prefers, wanted):
    """`AMS_DEEP_CLASSES` asks for class grain, and `class_grain` grants it only when the simulated prospect or the shifted follower prefer slots are on. With both off, the crate has no deep token to probe and enumerates at label grain whatever the flag says."""
    monkeypatch.setattr(kernel_exec, "DEEP_CLASSES_DEFAULT", deep)
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", prospect)
    monkeypatch.setattr(kernel_exec, "FOLLOWER_PREFER_SLOTS_DEFAULT", follower_prefers)
    assert kernel_exec.class_grain() is wanted


@pytest.mark.parametrize(
    ("prospect", "follower_prefers", "deep", "wanted"),
    [
        (True, True, True, ["simulated-prospect", "follower-prefer-slots", "deep-classes"]),
        (True, False, True, ["simulated-prospect", "deep-classes"]),
        (False, True, True, ["follower-prefer-slots", "deep-classes"]),
        (True, True, False, ["simulated-prospect", "follower-prefer-slots"]),
        (False, False, True, []),
        (False, False, False, []),
    ],
)
def test_the_enumeration_tokens_name_every_flag_that_is_on(
    monkeypatch, prospect, follower_prefers, deep, wanted
):
    """Each flag changes settlement or enumeration grain without changing any hashed source, so a key over the sources alone could not tell a flag-on enumeration from a flag-off one. The tokens come in the order a stamp appends them. The class-grain token follows `class_grain`, not `DEEP_CLASSES_DEFAULT` alone, because with both settlement flags off the crate enumerates at label grain."""
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", prospect)
    monkeypatch.setattr(kernel_exec, "FOLLOWER_PREFER_SLOTS_DEFAULT", follower_prefers)
    monkeypatch.setattr(kernel_exec, "DEEP_CLASSES_DEFAULT", deep)
    assert kernel_exec.enumeration_tokens() == wanted


def test_the_tables_stamp_appends_exactly_the_enumeration_tokens(monkeypatch):
    """`run_build.tables_inputs` appends exactly the tokens `kernel_exec.enumeration_tokens` returns. `run_build.memo_structure_stamp` and `run_build.locality_lines` read the same function, so a new engine flag reaches every stamp."""
    monkeypatch.setattr(run_build.fingerprint, "tables_value", lambda repo_root: "sources")
    assert run_build.tables_inputs() == "+".join(["sources", *kernel_exec.enumeration_tokens()])


def test_the_default_configuration_enumerates_at_class_grain():
    """The mini fixture's `default` table, built as `build-tables` builds it, carries deep classes, each a content-addressed `#C` id standing for more than one letter."""
    decision, _joins = kernel_exec.build_tables(SPEC, frozenset())
    assert decision.deep_classes
    for token, members in decision.deep_classes.items():
        assert token.startswith(table_module.DEEP_CLASS_PREFIX)
        assert len(members) > 1


class TestTheKernelInvocation:
    def test_every_configuration_digest_and_class_id_matches_python_hashlib(self, tmp_path):
        """The digests returned by `run_build.build_tables` and the deep-class tokens in every configuration match Python's independent `hashlib` contracts. The returned tables hold only their heads, so the digest comparison reads each synthetic build's retained windows to include every row the crate hashes."""
        tables, digests = run_build.build_tables(SPEC, tmp_path, inputs=STAMP)
        assert list(tables) == list(conform.SETTLEMENT_CONFIGS)
        assert list(digests) == list(conform.SETTLEMENT_CONFIGS)
        assert any(head.deep_classes for head, _joins in tables.values())
        for config, (_head, joins) in tables.items():
            stamp, decision = table_module.read_materialized_windows(tmp_path, config)
            assert stamp == STAMP
            assert decision.transitions
            assert digests[config] == table_module.table_digest(decision, joins), config
            for token, members in decision.deep_classes.items():
                assert token == table_module.deep_class_id(members), (config, token, members)

    def test_a_caller_with_nowhere_to_write_still_gets_its_tables(self, tmp_path, monkeypatch):
        """A caller with no `out_dir` gets the tables and leaves no files: the kernel writes into a temporary directory, and the call returns each configuration's decision head and join rows."""
        monkeypatch.chdir(tmp_path)
        tables, digests = run_build.build_tables(SPEC)
        assert list(tables) == list(conform.SETTLEMENT_CONFIGS)
        assert list(digests) == list(conform.SETTLEMENT_CONFIGS)
        assert all(decision.rules and joins.rows for decision, joins in tables.values())
        assert not sorted(tmp_path.iterdir())

    def test_a_narrowed_build_answers_for_the_configurations_it_was_asked_for(self, tmp_path):
        """With `configs=["default"]`, both returned mappings hold only `default`, with rules and join rows, and the out dir holds `default`'s TSVs and no file naming another configuration. The crate receives the narrowed list; the whole-set result is not filtered afterward."""
        out_dir = tmp_path / "one"
        tables, digests = run_build.build_tables(SPEC, out_dir, inputs=STAMP, configs=["default"])
        assert list(tables) == ["default"] and list(digests) == ["default"]
        decision, joins = tables["default"]
        assert decision.rules and joins.rows
        assert (out_dir / "settlement-default.tsv").is_file()
        assert (out_dir / "joins-default.tsv").is_file()
        others = [config for config in conform.ACCEPTANCE_CONFIGS if config != "default"]
        assert not [path.name for path in out_dir.iterdir() if any(other in path.name for other in others)]

    def test_a_narrowed_build_files_the_windows_and_joins_the_whole_set_files(self, tmp_path):
        """`default` built alone enumerates the same windows and writes the same join TSV, byte for byte, as `default` built with the whole settlement set. `engine/tools/scratch_build.py --configs default` relies on this when it reads only `default`'s rows. Its settlement table matches only while the whole set imports nothing into `default`: the whole set's fold takes in the windows the other configurations keep live where `default`'s rules would answer them wrongly ahead of theirs (`engine/kernel-rs/src/crossconfig.rs`), and a narrowed build has no other configuration to take them from. The mini fixture imports nothing into `default`, so there the settlement TSV and the digest match too."""
        one, every = tmp_path / "one", tmp_path / "every"
        alone, narrowed = run_build.build_tables(SPEC, one, inputs=STAMP, configs=["default"])
        whole_tables, whole = run_build.build_tables(SPEC, every, inputs=STAMP)
        assert (one / "joins-default.tsv").read_bytes() == (every / "joins-default.tsv").read_bytes()
        _stamp, one_rows = table_module.read_materialized_windows(one, "default")
        _stamp, every_rows = table_module.read_materialized_windows(every, "default")
        assert one_rows.transitions == every_rows.transitions
        assert alone["default"][0].imports == ()
        assert whole_tables["default"][0].imports == (), "the fixture stopped importing nothing into default"
        assert narrowed["default"] == whole["default"]
        assert (one / "settlement-default.tsv").read_bytes() == (
            every / "settlement-default.tsv"
        ).read_bytes()

    def _observe_build(self, monkeypatch, tmp_path, asked, configs=None):
        """Record the arguments `build_tables` passes to `kernel_exec.build_table_files`: the configurations, the thread width, the timings tag, the stamp, and `default_memo_sharing`. The stub raises `Reached`, so the run ends there."""
        seen = []

        def build_table_files(
            spec_bytes,
            out_dir,
            configs,
            *,
            inputs,
            threads,
            timings=False,
            timings_tag=None,
            default_memo_sharing=True,
            **memo,
        ):
            seen.append((tuple(configs), threads, timings_tag, inputs, default_memo_sharing))
            raise Reached

        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        narrowing = {} if configs is None else {"configs": configs}
        with pytest.raises(Reached):
            run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=asked, **narrowing)
        return seen

    def test_the_crate_is_asked_for_the_configurations_the_caller_named(self, monkeypatch, tmp_path):
        """A caller's `configs` reaches the crate in the order given. `test_the_thread_width_is_how_many_configurations_run_at_once` covers the unnarrowed call."""
        seen = self._observe_build(monkeypatch, tmp_path, None, configs=["ss03", "default"])
        assert [configs for configs, *_rest in seen] == [("ss03", "default")]

    @pytest.mark.parametrize(
        "asked, wanted",
        [
            (None, None),
            (2, 2),
            (99, len(conform.SETTLEMENT_CONFIGS)),
        ],
    )
    def test_the_thread_width_is_how_many_configurations_run_at_once(
        self, monkeypatch, tmp_path, asked, wanted
    ):
        """One process builds every settlement configuration, `default` first and the rest as deltas over its memo, and `threads` is how many deltas run at once; with no width asked for, it is the width this machine derives for the settlement set. The crate labels each configuration's timing lines itself, so no tag is passed, and the overlay configuration is never requested."""
        seen = self._observe_build(monkeypatch, tmp_path, asked)
        assert len(seen) == 1
        configs, threads, tag, stamp, default_memo_sharing = seen[0]
        assert configs == conform.SETTLEMENT_CONFIGS
        if wanted is None:
            wanted = kernel_exec.kernel_threads_default(configs=CONFIG_COUNT)
        assert threads == min(wanted, len(conform.SETTLEMENT_CONFIGS), run_build.usable_cores())
        assert tag is None
        assert stamp == STAMP
        assert default_memo_sharing

    def test_the_count_of_deltas_from_scratch_reaches_the_crate(self, monkeypatch, tmp_path):
        """`run_build.build_tables` passes the crate the count of deltas to start from scratch beside `default` that its caller chose. When the caller chose none, as a bare run does, it passes what `kernel_exec.deltas_from_scratch` derives at the build's width for the configurations it builds, with nothing beside it."""
        passed = []
        asked = []

        def build_table_files(*_args, scratch_beside_default=0, **_rest):
            passed.append(scratch_beside_default)
            raise Reached

        def deltas_from_scratch(width, **terms):
            asked.append((width, terms))
            return 3

        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        monkeypatch.setattr(kernel_exec, "deltas_from_scratch", deltas_from_scratch)
        for chosen in (None, 0, 2):
            with pytest.raises(Reached):
                run_build.build_tables(
                    SPEC,
                    tmp_path,
                    inputs=STAMP,
                    kernel_threads=2,
                    scratch_beside_default=chosen,
                )
        assert passed == [3, 0, 2]
        assert asked == [(min(2, run_build.usable_cores()), {"configs": CONFIG_COUNT, "from_scratch": False})]

    def test_a_narrowed_cpu_allowance_narrows_the_fan_out(self, monkeypatch, tmp_path):
        """The width is also capped at `usable_cores()`, the cores this process may run on, so a container limited to part of its host's CPUs stays within that limit whatever the memory allows. The test fixes the allowance at two and asks for every configuration, so the test passes only if the cap applies."""
        allowance = 2
        monkeypatch.setattr(run_build, "usable_cores", lambda: allowance)
        seen = self._observe_build(monkeypatch, tmp_path, len(conform.SETTLEMENT_CONFIGS))
        assert seen[0][1] == min(len(conform.SETTLEMENT_CONFIGS), allowance)

    def test_a_build_into_an_out_dir_records_what_pairs_it_with_another(self, tmp_path, capsys):
        """A build into an `out_dir` ends its `[t] kernel_build_tables` line with its `TableBuildRecord`, which `cycle_timings.parse_inner_timings` reads back: the structure stamp, the digest of the code the table build runs, the width and the rune count, then the `build-tables` process's own resident peak and, on Darwin, its peak footprint, which `build_table_files` reads before it reaps the process. A rebuild after a rune edit keeps the structure stamp and the code digest. The crate's own phase lines and that line are kept for run_build's check line."""

        def recorded():
            (entry,) = [
                phase
                for phase in ct.parse_inner_timings(capsys.readouterr().out)
                if phase["label"] == "kernel_build_tables"
            ]
            return entry

        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=2)
        first = recorded()
        assert first["structure"] == run_build.memo_structure_stamp(SPEC)
        assert first["code"] == fingerprint.hash_paths(
            run_build.REPO_ROOT, run_build.table_build_code_paths(run_build.REPO_ROOT)
        )
        assert (first["width"], first["runes"]) == (run_build._table_build_threads(2), len(SPEC.runes))
        assert "rss_gb" in first and ("footprint_gb" in first or sys.platform != "darwin")
        tea = SPEC.runes["qsTea"]
        edited = replace(
            SPEC, runes={**SPEC.runes, "qsTea": replace(tea, policy=replace(tea.policy, refuse=()))}
        )
        run_build.build_tables(edited, tmp_path, inputs=STAMP, kernel_threads=2)
        second = recorded()
        assert (second["structure"], second["code"]) == (first["structure"], first["code"])
        labels = [phase["label"] for phase in ct.parse_inner_timings("\n".join(run_build._build_phase_lines))]
        assert "enumerate[default]" in labels and labels[-1] == "kernel_build_tables"

    def test_the_records_code_digest_keeps_through_an_alphabet_change_and_moves_with_the_crate(
        self, tmp_path
    ):
        """A letter added to the alphabet adds its code point to `alphabet.ALPHABET`, and the same commit can touch a gate such as `conform`, so the record's `code` keeps through both edits, or no build before the change could pair with the first build after it. An edit to the crate's code moves it."""
        pipeline = tmp_path / "engine" / "pipeline"
        source = tmp_path / "engine" / "kernel-rs" / "src"
        pipeline.mkdir(parents=True)
        source.mkdir(parents=True)
        (pipeline / "alphabet.py").write_text("ALPHABET = frozenset({0xE650})\n", encoding="utf-8")
        (pipeline / "conform.py").write_text("UNCOVERED = frozenset({'qsAh'})\n", encoding="utf-8")
        (source / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

        def code() -> str:
            return run_build.table_build_record(SPEC, 1, root=tmp_path).code

        before = code()
        (pipeline / "alphabet.py").write_text("ALPHABET = frozenset({0xE650, 0xE661})\n", encoding="utf-8")
        (pipeline / "conform.py").write_text("UNCOVERED = frozenset({'qsAh', 'qsThaw'})\n", encoding="utf-8")
        assert code() == before
        (source / "main.rs").write_text("fn main() { std::process::exit(1) }\n", encoding="utf-8")
        assert code() != before

    def test_a_configuration_delta_files_the_bytes_a_from_scratch_build_files(self, monkeypatch, tmp_path):
        """Every configuration after `default`, enumerated as a delta over `default`'s memo, writes the same settlement TSV, join TSV, and window enumeration, byte for byte, and returns the same digest as the same configuration enumerated on its own (the window locality rule applied across configurations). The four runs build the mini fixture narrowed to ·Tea, ·Day, ·May and ·It (`spec_load.narrowed`), whose window enumerations are a small fraction of the whole fixture's. There `ss03` allows `·May ~x~ ·Tea.half` and `ss04` allows `·Day ~b~ ·It ~b~ ·May`, so those deltas have windows to share and windows to settle themselves. The memo-sharing run claims its deltas heaviest-first (`fanout::delta_worklist`), and its results must still match the from-scratch run configuration by configuration. So must those of a run three wide that starts the two heaviest deltas from scratch beside `default` and runs `ss04` and `ss05` as deltas: `ss03` and `ss03+ss05` unlock the same two runes, ·Tea and ·May, where `ss04` and `ss05` unlock one each, so the first two form the top tier the crate takes whole (`fanout::scratch_tiers`). A run that serves the deltas none of `default`'s liveness verdicts writes the sharing run's tables, byte for byte. Each run's crate is asked for its own schedule: the sharing run passes none of the schedule flags, and each other run passes only its own."""
        spec = spec_load.narrowed(SPEC, ("qsTea", "qsDay", "qsMay", "qsIt"))
        kernel_exec.ensure_built()
        run_kernel_reaped = kernel_exec._run_kernel_reaped
        schedules = {}

        def reaped(arguments, verb, **rest):
            schedules[os.path.basename(arguments[3])] = {
                argument
                for argument in arguments
                if argument.startswith(
                    ("--no-default-memo-sharing", "--no-verdict-sharing", "--scratch-beside-default")
                )
            }
            return run_kernel_reaped(arguments, verb, **rest)

        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", reaped)
        answers = {}
        for name, default_memo_sharing, threads, beside, verdict_sharing in (
            ("sharing", True, 2, 0, True),
            ("scratch", False, 2, 0, True),
            ("beside", True, 3, 2, True),
            ("unserved", True, 2, 0, False),
        ):
            answers[name] = kernel_exec.build_table_files(
                kernel_io.spec_bytes(spec),
                tmp_path / name,
                conform.SETTLEMENT_CONFIGS,
                inputs=STAMP,
                threads=threads,
                symbols=len(conform.spec_alphabet(spec)),
                default_memo_sharing=default_memo_sharing,
                scratch_beside_default=beside,
                verdict_sharing=verdict_sharing,
            ).digests
        assert schedules == {
            "sharing": set(),
            "scratch": {"--no-default-memo-sharing"},
            "beside": {"--scratch-beside-default=2"},
            "unserved": {"--no-verdict-sharing"},
        }
        assert answers["sharing"] == answers["scratch"] == answers["beside"] == answers["unserved"]
        for config in conform.SETTLEMENT_CONFIGS:
            for family in ("settlement", "joins", "windows"):
                name = f"{family}-{config}.tsv"
                for other in ("scratch", "beside", "unserved"):
                    assert (tmp_path / "sharing" / name).read_bytes() == (
                        tmp_path / other / name
                    ).read_bytes(), (other, name)

    def test_an_unstamped_build_names_a_stamp_the_kernel_will_accept(self, monkeypatch, tmp_path):
        """`build-tables` requires a stamp, so a build called without `inputs` passes `kernel_exec.UNSTAMPED_WINDOWS`. The build then keeps only the payload's head and drops the rest as it arrives, so that stamp never reaches an artifact."""
        seen = []

        def build_table_files(spec_bytes, out_dir, configs, *, inputs, **rest):
            seen.append(inputs)
            raise Reached

        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        with pytest.raises(Reached):
            run_build.build_tables(SPEC, tmp_path)
        assert set(seen) == {kernel_exec.UNSTAMPED_WINDOWS}
        assert kernel_exec.UNSTAMPED_WINDOWS

    def test_run_hands_the_width_to_the_table_build(self, monkeypatch, tmp_path):
        seen = {}

        def build_tables(spec, out_dir=None, **rest):
            seen.update(rest)
            raise Reached

        monkeypatch.setattr(run_build, "build_tables", build_tables)
        with pytest.raises(Reached):
            run_build.run(out_dir=tmp_path, spec=SPEC, inputs=STAMP, kernel_threads=5)
        assert seen["kernel_threads"] == 5
        assert "fold_jobs" not in seen

    @pytest.mark.parametrize(
        "argv, kernel, replay",
        [
            ([], None, None),
            (["--kernel-threads", "5"], 5, None),
            (["--replay-threads", "3"], None, 3),
            (["--kernel-threads", "5", "--replay-threads", "3"], 5, 3),
        ],
    )
    def test_the_cli_carries_the_thread_width_into_run(self, monkeypatch, tmp_path, argv, kernel, replay):
        """`--kernel-threads` and `--replay-threads` reach `run` as separate keywords. If one arrived as the other, every later test would still pass while the cycle sized the wrong stage."""
        from engine.tools import artifact_cycle

        seen = {}

        def run(**rest):
            seen.update(rest)
            raise Reached

        monkeypatch.setattr(artifact_cycle, "run_build_skip_fingerprint", lambda root: "pinned-key")
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
        monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda root: {})
        monkeypatch.setattr(run_build, "tables_inputs", lambda: STAMP)
        monkeypatch.setattr(run_build, "load_default_spec", lambda: SPEC)
        monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: {})
        monkeypatch.setattr(run_build, "run", run)
        with pytest.raises(Reached):
            run_build_gates.main(argv)
        assert seen["kernel_threads"] == kernel and seen["replay_threads"] == replay
        assert "fold_jobs" not in seen

    @pytest.mark.parametrize("argv, force", [([], False), (["--fresh-tables"], True)])
    def test_the_cli_carries_fresh_tables_into_the_table_build(self, monkeypatch, tmp_path, argv, force):
        """A bare run, by hand as under the cycle, hands the table build a `TableReuse` that lets it reuse the tables on disk, and `--fresh-tables`, which the cycle passes under `--fresh`, one that runs the crate whatever the record says."""
        from engine.tools import artifact_cycle

        seen = {}

        def run(**rest):
            seen.update(rest)
            raise Reached

        monkeypatch.setattr(artifact_cycle, "run_build_skip_fingerprint", lambda root: "pinned-key")
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
        monkeypatch.setattr(run_build.fingerprint, "stage_a", lambda root: {})
        monkeypatch.setattr(run_build, "tables_inputs", lambda: STAMP)
        monkeypatch.setattr(run_build, "load_default_spec", lambda: SPEC)
        monkeypatch.setattr(run_build, "run_ligature_outgoing", lambda spec: {})
        monkeypatch.setattr(run_build, "run", run)
        with pytest.raises(Reached):
            run_build_gates.main(argv)
        assert isinstance(seen["reuse"], run_build.TableReuse) and seen["reuse"].force is force


def _crate_calls(monkeypatch) -> list[str]:
    """Wrap `kernel_exec.build_table_files` so each call is recorded, by the stamp it was asked for, and then runs the real crate, and return the list of calls."""
    real = kernel_exec.build_table_files
    calls: list[str] = []

    def build_table_files(*args, **rest):
        calls.append(rest["inputs"])
        return real(*args, **rest)

    monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
    return calls


def _table_files(out_dir) -> dict[str, bytes]:
    """Every table file under `out_dir`, by name, with its bytes: the settlement and join tables and every file of the windows outputs."""
    return {
        path.name: path.read_bytes()
        for pattern in ("settlement-*", "joins-*", "windows-*")
        for path in sorted(out_dir.glob(pattern))
    }


def _materialized(out_dir) -> dict[str, bytes]:
    """Every configuration's settlement and join tables and its windows rows in their materialized form (`table.materialized_windows`), the whole payload a build from scratch writes, by name."""
    return {
        **{
            path.name: path.read_bytes()
            for pattern in ("settlement-*", "joins-*")
            for path in sorted(out_dir.glob(pattern))
        },
        **{
            table_module.windows_output(config): b"".join(table_module.materialized_windows(out_dir, config))
            for config in conform.SETTLEMENT_CONFIGS
        },
    }


def _green_build(out_dir, spec=SPEC, inputs=STAMP) -> run_build.TableReuse:
    """A build through the table-reuse path followed by the record a green run writes (`run_build.settle_table_reuse`)."""
    reuse = run_build.TableReuse()
    run_build.build_tables(spec, out_dir, inputs=inputs, kernel_threads=2, reuse=reuse)
    run_build.settle_table_reuse(out_dir, reuse, spec)
    assert (out_dir / run_build.TABLE_REUSE_FILENAME).is_file()
    return reuse


class TestTheTableReuse:
    """Tests for the table-reuse record (`run_build.TableReuse`, `run_build.table_reuse_lines`): a bare run reuses the tables a green run left when nothing the crate reads, nor the table build's driver, has moved, and they are what the crate writes, byte for byte; anything else runs the crate."""

    def test_reused_tables_are_byte_for_byte_what_a_forced_build_writes(self, monkeypatch, tmp_path, capsys):
        """After a green build, a build under another stamp with nothing else moved runs no crate. It re-stamps each configuration's head file and commits its head, and every table file, the head file, the head and every part included, is byte for byte what a build forced through the crate (`--fresh-tables`) writes from the same tree under the same stamp, and so are the returned tables and digests. Its `[t] kernel_build_tables` line says `reused=true` and carries no record, and the build deletes the record it used, which only a green run writes again."""
        reused, forced = tmp_path / "reused", tmp_path / "forced"
        _green_build(reused)
        shutil.copytree(reused, forced)
        calls = _crate_calls(monkeypatch)
        capsys.readouterr()
        reuse = run_build.TableReuse()
        reused_tables, reused_digests = run_build.build_tables(
            SPEC, reused, inputs="moved-stamp", kernel_threads=2, reuse=reuse
        )
        (entry,) = [
            phase
            for phase in ct.parse_inner_timings(capsys.readouterr().out)
            if phase["label"] == "kernel_build_tables"
        ]
        assert calls == [] and reuse.reused
        assert entry["reused"] is True and "structure" not in entry and "footprint_gb" not in entry
        assert not (reused / run_build.TABLE_REUSE_FILENAME).exists()
        forced_tables, forced_digests = run_build.build_tables(
            SPEC, forced, inputs="moved-stamp", kernel_threads=2, reuse=run_build.TableReuse(force=True)
        )
        assert calls == ["moved-stamp"]
        assert _table_files(reused) == _table_files(forced)
        assert reused_digests == forced_digests == reuse.digests
        assert reused_tables == forced_tables
        for config in conform.SETTLEMENT_CONFIGS:
            assert table_module.read_windows_head(reused, config)[0] == "moved-stamp", config

    @pytest.mark.parametrize("failure", ["a red crate", "a killed crate", "an interrupt"])
    def test_a_red_or_killed_crate_followed_by_a_revert_builds_again(self, monkeypatch, tmp_path, failure):
        """A green build, then an edit whose crate fails after writing some of its tables in place: the crate's red exit after a whole write, a crate killed partway through `default`'s settlement table, or an interrupt there. The failed build deleted the record before the crate started, so once the edit is reverted, the build at the green build's key runs the crate again instead of re-stamping a torn table set, and its tables are the green build's, byte for byte."""
        _green_build(tmp_path)
        green = _table_files(tmp_path)
        tea = SPEC.runes["qsTea"]
        edited = replace(
            SPEC, runes={**SPEC.runes, "qsTea": replace(tea, policy=replace(tea.policy, refuse=()))}
        )
        real = kernel_exec.build_table_files

        def failing(spec_bytes, out_dir, configs, **rest):
            if failure == "a red crate":
                real(spec_bytes, out_dir, configs, **rest)
            else:
                settlement = out_dir / "settlement-default.tsv"
                settlement.write_bytes(settlement.read_bytes()[: settlement.stat().st_size // 2])
                if failure == "an interrupt":
                    raise KeyboardInterrupt
            raise kernel_exec.KernelRunError("the kernel exited -9 on build-tables")

        monkeypatch.setattr(kernel_exec, "build_table_files", failing)
        with pytest.raises((kernel_exec.KernelRunError, KeyboardInterrupt)):
            run_build.build_tables(
                edited, tmp_path, inputs=STAMP, kernel_threads=2, reuse=run_build.TableReuse()
            )
        assert not (tmp_path / run_build.TABLE_REUSE_FILENAME).exists()
        assert _table_files(tmp_path) != green
        monkeypatch.setattr(kernel_exec, "build_table_files", real)
        calls = _crate_calls(monkeypatch)
        reuse = run_build.TableReuse()
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=2, reuse=reuse)
        assert calls == [STAMP] and not reuse.reused
        assert _table_files(tmp_path) == green

    def test_a_build_no_green_run_recorded_leaves_the_next_build_to_the_crate(self, monkeypatch, tmp_path):
        """A build whose run never went green, so that `settle_table_reuse` never ran, leaves no record, and the next build at the same key runs the crate."""
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=2, reuse=run_build.TableReuse())
        calls = _crate_calls(monkeypatch)
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=2, reuse=run_build.TableReuse())
        assert calls == [STAMP]

    @pytest.mark.parametrize(
        "change",
        [
            "a damaged join table",
            "a missing part",
            "a stray file",
            "another binary",
            "another driver",
            "another spec",
            "a head line that does not re-stamp",
        ],
    )
    def test_a_moved_key_or_a_table_file_the_record_does_not_hold_runs_the_crate(
        self, monkeypatch, tmp_path, capsys, change
    ):
        """The record serves only its own key over the very files it records: a table file whose bytes differ, one missing, one the record does not name, another binary, another table build driver or another spec dump each runs the crate, and so does a head line that does not re-stamp, rather than failing the build; the crate says why it runs, and a build of the same spec puts the green build's tables back, byte for byte."""
        _green_build(tmp_path)
        green, materialized = _table_files(tmp_path), _materialized(tmp_path)
        spec = SPEC
        if change == "a damaged join table":
            joins = tmp_path / "joins-ss03.tsv"
            joins.write_bytes(joins.read_bytes().replace(b"\t", b" ", 1))
        elif change == "a missing part":
            head = table_module.windows_head(tmp_path, "ss04")
            (tmp_path / head.base.name).unlink()
        elif change == "a stray file":
            stray = tmp_path / row_delta.segment_name(table_module.windows_output("default"), 0, 9)
            stray.write_bytes(b"a part a killed build left\n")
        elif change == "another binary":
            monkeypatch.setattr(kernel_exec, "binary_sha256", lambda: "another binary")
        elif change == "another driver":
            monkeypatch.setattr(
                run_build, "table_driver_digest", lambda root=run_build.REPO_ROOT: "another driver"
            )
        elif change == "a head line that does not re-stamp":

            def refuse(line, config, stamped, inputs):
                raise ValueError("a head line in another layout")

            monkeypatch.setattr(table_module, "restamped_head_line", refuse)
        else:
            tea = SPEC.runes["qsTea"]
            spec = replace(
                SPEC, runes={**SPEC.runes, "qsTea": replace(tea, policy=replace(tea.policy, refuse=()))}
            )
        calls = _crate_calls(monkeypatch)
        capsys.readouterr()
        reuse = run_build.TableReuse()
        run_build.build_tables(spec, tmp_path, inputs=STAMP, kernel_threads=2, reuse=reuse)
        assert calls == [STAMP] and not reuse.reused
        assert "kernel_build_tables: running the crate:" in capsys.readouterr().out
        if change in (
            "a damaged join table",
            "another binary",
            "another driver",
            "a head line that does not re-stamp",
        ):
            assert _table_files(tmp_path) == green
        elif change == "a missing part":
            assert _materialized(tmp_path) == materialized

    def test_a_record_whose_key_moved_while_the_run_ran_is_not_written(self, monkeypatch, tmp_path, capsys):
        """`settle_table_reuse` recomputes every line of the key but the spec dump's, and writes no record, with a warning, when one has moved since the build computed it, as an edit to the driver or the crate during the run would move it."""
        reuse = run_build.TableReuse()
        run_build.build_tables(SPEC, tmp_path, inputs=STAMP, kernel_threads=2, reuse=reuse)
        monkeypatch.setattr(
            run_build, "table_driver_digest", lambda root=run_build.REPO_ROOT: "edited while it ran"
        )
        run_build.settle_table_reuse(tmp_path, reuse, SPEC)
        assert not (tmp_path / run_build.TABLE_REUSE_FILENAME).exists()
        captured = capsys.readouterr()
        assert "table-reuse record not written" in captured.out + captured.err

    def test_a_build_that_keeps_no_windows_writes_and_reads_no_record(self, monkeypatch, tmp_path):
        """A build without a stamp keeps no windows, so it computes no key and its run writes no record; it still deletes one it finds, as every build into a directory does before it writes there."""
        _green_build(tmp_path)
        reuse = run_build.TableReuse()
        run_build.build_tables(SPEC, tmp_path, kernel_threads=2, reuse=reuse)
        assert reuse.lines is None and not reuse.reused
        assert not (tmp_path / run_build.TABLE_REUSE_FILENAME).exists()
        run_build.settle_table_reuse(tmp_path, reuse, SPEC)
        assert not (tmp_path / run_build.TABLE_REUSE_FILENAME).exists()

    def test_the_driver_digest_follows_the_table_builds_code_and_not_its_prose(self, tmp_path):
        """The driver's digest (`run_build.table_driver_digest`) hashes the code `run_build.TABLE_DRIVER_ENTRIES` reaches in run_build.py: an edit to `build_tables`, `_pack_config`, `_take_windows` or the windows route moves it, so a pass after one runs the crate, while an edit to a docstring or a comment there, or to the glyph chain, which the table build never reaches, keeps it."""
        source = (run_build.REPO_ROOT / "engine" / "pipeline" / "run_build.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        defined = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        assert set(run_build.TABLE_DRIVER_ENTRIES) <= defined
        target = tmp_path / "engine" / "pipeline" / "run_build.py"
        target.parent.mkdir(parents=True)

        def digest(text: str) -> str:
            target.write_text(text, encoding="utf-8")
            return run_build.table_driver_digest(tmp_path)

        assert digest(source) == run_build.table_driver_digest()

        def edited(old: str, new: str) -> str:
            assert source.count(old) == 1, old
            return source.replace(old, new)

        kept = [
            edited(
                '"""Finish one configuration\'s packing',
                '"""Finish, in prose edited, one configuration\'s packing',
            ),
            edited(
                "    route.staged = _stage_head_file(tables_dir, config, line)\n",
                "    # a comment\n    route.staged = _stage_head_file(tables_dir, config, line)\n",
            ),
            edited("    _collect_glyph_chain()\n    return summary, gates\n", "    return summary, gates\n"),
        ]
        moved = [
            edited(
                '    row_delta.commit(tables_dir, committed)\n    console.timing(f"pack_windows[{config}]"',
                '    console.timing(f"pack_windows[{config}]"',
            ),
            edited(
                "    head = source.readline()\n    if route is None or not head:",
                "    head = source.readline(1)\n    if route is None or not head:",
            ),
            edited('SEGMENT_ROUTE = "segment"', 'SEGMENT_ROUTE = "segments"'),
            edited(
                "    keep_windows = out_dir is not None and inputs is not None\n",
                "    keep_windows = out_dir is not None\n",
            ),
        ]
        before = run_build.table_driver_digest()
        assert [digest(text) for text in kept] == [before] * len(kept)
        assert before not in [digest(text) for text in moved]

    def test_a_head_line_is_re_stamped_only_where_the_crate_writes_its_stamp(self):
        """`table.restamped_head_line` replaces the stamp where the crate writes it, after the format's marker and the configuration, and refuses a line that does not open so, or a stamp it could not write in place as the crate would."""
        line = (
            table_module.WINDOWS_MARKER + b'{"config":"ss03","inputs":"old+simulated-prospect","rules":[]}\n'
        )
        assert (
            table_module.restamped_head_line(line, "ss03", "old+simulated-prospect", "new")
            == table_module.WINDOWS_MARKER + b'{"config":"ss03","inputs":"new","rules":[]}\n'
        )
        with pytest.raises(ValueError, match="does not open"):
            table_module.restamped_head_line(line, "ss04", "old+simulated-prospect", "new")
        with pytest.raises(ValueError, match="does not open"):
            table_module.restamped_head_line(line, "ss03", "other", "new")
        with pytest.raises(ValueError, match="in place"):
            table_module.restamped_head_line(line, "ss03", "old+simulated-prospect", 'a "quoted" stamp')


def _open_descriptors() -> int:
    """How many descriptors this process holds open, as `/dev/fd` lists them."""
    return len(os.listdir("/dev/fd"))


class TestThePayloadPath:
    """Tests for where the crate writes a window payload: at the path a caller that names no other place leaves for it (`kernel_exec.windows_payload`), which the crate opens with `File::create`, or into the anonymous pipes `kernel_exec.stream_payloads` reads payloads through (`kernel_exec.PayloadPipes`), which stand at no path. `engine/test_run_build_tail.py` tests the build's packing through them, and `engine/test_memory_series.py` the memory series' count."""

    def test_the_crate_writes_its_payload_through_what_the_caller_put_at_the_path(self, tmp_path):
        """With nothing at the path, as a test leaves it, the crate writes the payload as a file whose head reads back under the build's stamp. With a symbolic link to the null device there, as a caller that wants no file there puts, the link is left as it was and nothing is written through it, and the build answers with the same digest and settlement table. The build is `default` over the mini fixture narrowed to ·Tea, ·May and ·It."""
        spec = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
        kernel_exec.ensure_built()
        built = {}
        for put in ("nothing", "null device"):
            out_dir = tmp_path / put
            out_dir.mkdir()
            if put == "null device":
                kernel_exec.windows_payload(out_dir, "default").symlink_to(os.devnull)
            built[put] = kernel_exec.build_table_files(
                kernel_io.spec_bytes(spec),
                out_dir,
                ["default"],
                inputs=STAMP,
                threads=1,
                symbols=len(conform.spec_alphabet(spec)),
            )
        written = kernel_exec.windows_payload(tmp_path / "nothing", "default")
        assert written.is_file() and not written.is_symlink()
        with written.open("rt", encoding="utf-8") as handle:
            stamp, head = table_module.read_windows(handle, windows=False)
        assert stamp == STAMP and head.rules
        linked = kernel_exec.windows_payload(tmp_path / "null device", "default")
        assert linked.is_symlink() and os.readlink(linked) == os.devnull
        assert built["null device"].digests == built["nothing"].digests
        assert (tmp_path / "null device" / "settlement-default.tsv").read_bytes() == (
            tmp_path / "nothing" / "settlement-default.tsv"
        ).read_bytes()

    @pytest.mark.parametrize("child", [False, True], ids=["no crate", "a crate that opens nothing"])
    @pytest.mark.parametrize("late, runs", [(False, 1), (True, 1), (False, 100)])
    def test_a_payload_no_crate_opens_gives_its_reader_an_empty_stream(self, monkeypatch, late, runs, child):
        """A run that ends without spawning a crate, or whose crate exits without opening any payload, as a crate that fails before it writes does, leaves no reader waiting: each reads an empty stream, the run's answer comes back, and every descriptor the call opened is closed. That holds whether each reader is already waiting in its first read when the run ends or, `late`, reaches it only after every write end is closed, and across `runs` calls in a row. A reader left waiting would hang the call, so it runs on a thread that must finish in time."""
        if late:
            run = kernel_exec.PayloadPipes._run

            def late_run(descriptor, read, result):
                time.sleep(0.2)
                run(descriptor, read, result)

            monkeypatch.setattr(kernel_exec.PayloadPipes, "_run", staticmethod(late_run))
        names = [f"payload-{index}" for index in range(6)]

        def exits(pipes):
            finished, _peaks = kernel_exec._run_kernel_reaped(
                ["/usr/bin/true"], "build-tables", timeout=60, payloads=pipes
            )
            return finished.returncode

        before = _open_descriptors()
        for _ in range(runs):
            answer = {}
            caller = threading.Thread(
                target=lambda: answer.update(
                    zip(
                        ("ran", "read"),
                        kernel_exec.stream_payloads(
                            names,
                            lambda _name, source: source.read(),
                            exits if child else lambda _pipes: "ran",
                        ),
                    )
                ),
                daemon=True,
            )
            caller.start()
            caller.join(timeout=30)
            assert not caller.is_alive(), "a reader of a pipe no crate opened is still waiting"
            assert answer == {"ran": 0 if child else "ran", "read": dict.fromkeys(names, b"")}
        assert _open_descriptors() == before

    def test_a_run_that_fails_before_it_spawns_gives_each_reader_an_empty_stream(self):
        """A `run` that raises before it spawns anything, as a build whose spawn finds no binary does, raises as it came, with no cause, once each reader has read an empty stream, and every descriptor the call opened is closed."""
        read: dict[str, bytes] = {}

        def run(_pipes):
            raise kernel_exec.KernelRunError("no kernel binary")

        before = _open_descriptors()
        with pytest.raises(kernel_exec.KernelRunError, match="no kernel binary") as raised:
            kernel_exec.stream_payloads(
                ["default", "ss03"], lambda name, source: read.setdefault(name, source.read()), run
            )
        assert raised.value.__cause__ is None
        assert read == {"default": b"", "ss03": b""}
        assert _open_descriptors() == before

    @pytest.mark.parametrize("ending", ["a clean run", "a failing run", "an interrupt"])
    def test_a_readers_failure_is_raised_after_a_clean_run_and_is_the_cause_of_a_failing_one(self, ending):
        """A reader that raises fails the call: after a clean run with its own error, and when the run fails, as the cause of the run's error, since a reader that stops early breaks the crate's pipe; an interrupt is raised as it came, with no cause. Every other reader still reads its payload whole, and every descriptor the call opened is closed. A shell stands in for the crate, writing each payload through the path its pipe is named by (`PayloadPipes.path`) before it exits, and the run raises once it has exited."""
        names = ["default", "ss03"]
        read: dict[str, bytes] = {}

        def reader(name, source):
            read[name] = source.read()
            if name == "ss03":
                raise ValueError("ss03's reader fails")
            return read[name]

        def run(pipes):
            script = " && ".join(f"printf '{name} rows\\n' > {pipes.path(name)}" for name in names)
            finished, _peaks = kernel_exec._run_kernel_reaped(
                ["/bin/sh", "-c", f"{script} && exit {0 if ending == 'a clean run' else 3}"],
                "build-tables",
                timeout=60,
                payloads=pipes,
            )
            if ending == "an interrupt":
                raise KeyboardInterrupt
            if finished.returncode:
                raise kernel_exec.KernelRunError(f"the kernel exited {finished.returncode} on build-tables")
            return finished.returncode

        before = _open_descriptors()
        with pytest.raises((ValueError, kernel_exec.KernelRunError, KeyboardInterrupt)) as raised:
            kernel_exec.stream_payloads(names, reader, run)
        error = raised.value
        if ending == "a clean run":
            assert isinstance(error, ValueError) and str(error) == "ss03's reader fails"
        elif ending == "a failing run":
            assert isinstance(error, kernel_exec.KernelRunError) and "exited 3" in str(error)
            assert isinstance(error.__cause__, ValueError) and str(error.__cause__) == "ss03's reader fails"
        else:
            assert isinstance(error, KeyboardInterrupt) and error.__cause__ is None
        assert read == {name: f"{name} rows\n".encode() for name in names}
        assert _open_descriptors() == before

    def test_a_payload_streams_through_a_pipe_that_stands_at_no_path(self, tmp_path):
        """While a crate writes its payloads, nothing stands at any payload's path in the output directory, neither a FIFO nor a file named `windows-<config>.tsv`, so a reader in another process, here a `cat` over `windows-*.tsv` run there while the payloads stream, has nothing to open and takes no byte, and each payload's reader receives it whole (#627: a FIFO at the payload's path lets such a reader take whole reads). A shell stands in for the crate: it writes each payload's first line through the path its pipe is named by (`PayloadPipes.path`), waits until the check is done, and writes the rest."""
        names = ["default", "ss03"]
        started = {name: threading.Event() for name in names}

        def reader(name, source):
            first = source.readline()
            started[name].set()
            return first + source.read()

        def run(pipes):
            heads = "; ".join(f"printf '{name} head\\n' > {pipes.path(name)}" for name in names)
            rows = "; ".join(f"printf '{name} rows\\n' > {pipes.path(name)}" for name in names)
            child = subprocess.Popen(
                ["/bin/sh", "-c", f"{heads}; read go; {rows}"], stdin=subprocess.PIPE, pass_fds=pipes.pass_fds
            )
            pipes.close_write_ends()
            try:
                assert all(event.wait(30) for event in started.values()), "a reader never got its first line"
                streaming = child.poll() is None
                standing = [
                    entry.name
                    for entry in tmp_path.iterdir()
                    if entry.name.startswith("windows-") or stat.S_ISFIFO(entry.lstat().st_mode)
                ]
                outsider = subprocess.run(
                    ["/bin/sh", "-c", "cat windows-*.tsv"], cwd=tmp_path, capture_output=True, timeout=30
                )
            finally:
                child.communicate(b"go\n", timeout=30)
            return streaming, standing, outsider, child.returncode

        (streaming, standing, outsider, code), payloads = kernel_exec.stream_payloads(names, reader, run)
        assert streaming and standing == [] and code == 0
        assert outsider.returncode != 0 and outsider.stdout == b""
        assert payloads == {name: f"{name} head\n{name} rows\n".encode() for name in names}
        assert not any(kernel_exec.windows_payload(tmp_path, name).exists() for name in names)


class TestTheStructureStamp:
    """Tests for `run_build.memo_structure_stamp`, the structure a `run_build.TableBuildRecord` carries."""

    def test_a_class_whose_membership_moved_moves_no_structure(self):
        """When a rune joins a predicate class, the structure stamp holds still, because it leaves out class membership."""
        registry = SPEC.registry
        name, members = next(iter(registry.predicate_classes.items()))
        joined = replace(
            SPEC,
            registry=replace(
                registry,
                predicate_classes={**registry.predicate_classes, name: frozenset(members) | {"qsGone"}},
            ),
        )
        assert run_build.memo_structure_stamp(joined) == run_build.memo_structure_stamp(SPEC)

    def test_the_structure_keeps_through_an_edit_the_crate_never_reads_and_moves_with_the_code_that_runs_it(
        self, tmp_path
    ):
        """An emitter, read-back, run_build.py and the spec loader are none of the structure stamp's code lines, so an edit there moves the stamp only where it changes the dump or what run_build.py's stamp code and `spec_load.capability_features` compute from it (`run_build.memo_structure_stamp`), and these edits change neither. The same edits move the string replay's stamp, so the replay walks every text. An edit to the crate or to any module `run_build.TABLE_BUILD_CODE_MODULES` names moves the structure stamp."""
        main = tmp_path / "engine" / "kernel-rs" / "src" / "main.rs"
        roster = [tmp_path / relative for relative in sorted(run_build.TABLE_BUILD_CODE_MODULES)]
        unread = [
            tmp_path / "engine" / "pipeline" / f"{name}.py"
            for name in ("emit_gsub", "readback", "run_build", "spec_load")
        ]
        for path in (*roster, *unread):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("VALUE = 1\n", encoding="utf-8")
        main.parent.mkdir(parents=True)
        main.write_text("fn main() {}\n", encoding="utf-8")
        base = run_build.memo_structure_stamp(SPEC, tmp_path)
        replay = run_build.replay_structure_stamp(SPEC, tmp_path)
        for path in unread:
            path.write_text("VALUE = 2\n", encoding="utf-8")
        assert run_build.memo_structure_stamp(SPEC, tmp_path) == base
        assert run_build.replay_structure_stamp(SPEC, tmp_path) != replay
        for path in (*roster, main):
            before = run_build.memo_structure_stamp(SPEC, tmp_path)
            added = "fn other() {}\n" if path.suffix == ".rs" else "OTHER = 1\n"
            path.write_text(path.read_text(encoding="utf-8") + added, encoding="utf-8")
            assert run_build.memo_structure_stamp(SPEC, tmp_path) != before, path.relative_to(tmp_path)

    def test_the_structure_moves_with_the_dumped_registry_the_rune_order_and_the_semantics(self, monkeypatch):
        """The registry and the order of the runes reach the crate through the dump, and the mode set through its command line, so each moves the structure stamp."""
        assert [entry.name for entry in fields(ResolvedSpec) if entry.metadata.get(KERNEL_FIELD, True)] == [
            "runes",
            "registry",
        ], (
            "the structure stamp hashes the spec dump as its runes and its registry, so a new top-level ResolvedSpec field "
            "the dump carries reaches the crate unhashed until run_build.memo_structure_stamp hashes it"
        )
        base = run_build.memo_structure_stamp(SPEC)
        heights = SPEC.registry.heights
        height = next(iter(heights))
        raised = replace(
            SPEC, registry=replace(SPEC.registry, heights={**heights, height: heights[height] + 1})
        )
        reordered = replace(SPEC, runes=dict(reversed(list(SPEC.runes.items()))))
        for changed in (raised, reordered):
            assert run_build.memo_structure_stamp(changed) != base
        monkeypatch.setattr(kernel_exec, "enumeration_tokens", lambda: ["other-mode-set"])
        assert run_build.memo_structure_stamp(SPEC) != base


class TestTheMemoryDerivedThreadDefault:
    """The default table-build width is the widest width, up to the configuration count, whose `table_build_booking_bytes` fits the machine's memory less the OS reserve: the configuration count when the whole wave fits, and otherwise the memory less `DEFAULT_MEMO_BYTES` and one `PARKED_FOLD_BYTES` per configuration, divided by `DELTA_SLOT_BYTES` and capped at the delta count. Its value depends on the machine running the suite, so these tests pass invented totals through the `total_bytes` keyword of `kernel_threads_default` and `replay_threads_default`, with the settlement set's configuration count."""

    @pytest.fixture(autouse=True)
    def _no_inherited_override(self, monkeypatch):
        """Clear `AMS_KERNEL_THREADS` and `AMS_REPLAY_THREADS` so a value exported in the shell cannot change these results."""
        monkeypatch.delenv("AMS_KERNEL_THREADS", raising=False)
        monkeypatch.delenv("AMS_REPLAY_THREADS", raising=False)

    def test_the_shipped_default_is_a_startable_width(self):
        """The width this machine derives for the settlement set is an integer of at least one on any machine, because `how_many_fit` floors at one."""
        width = kernel_exec.kernel_threads_default(configs=len(conform.SETTLEMENT_CONFIGS))
        assert isinstance(width, int)
        assert width >= 1

    @pytest.mark.parametrize("stated, wanted", [("1", 1), ("3", 3), ("12", 12), ("0", 1), ("-3", 1)])
    def test_a_stated_width_short_circuits_ahead_of_the_arithmetic(self, monkeypatch, stated, wanted):
        """`AMS_KERNEL_THREADS` takes precedence over the memory arithmetic. Its value is floored at one and not otherwise capped here; `run_build._table_build_threads` applies the configuration and core caps. The invented total is a terabyte, so the derived width would be the configuration count, which no stated value here equals, and a pass shows the override was used."""
        monkeypatch.setenv("AMS_KERNEL_THREADS", stated)
        assert (
            kernel_exec.kernel_threads_default(configs=CONFIG_COUNT, total_bytes=1_000_000_000_000) == wanted
        )

    @pytest.mark.parametrize("junk", ["", "   ", "banana", "9GB", "2.5"])
    def test_a_value_that_is_not_a_width_says_so_rather_than_being_quietly_ignored(self, monkeypatch, junk):
        """An unreadable `AMS_KERNEL_THREADS` raises an error naming the variable instead of falling back to the derived width. `AMS_TOTAL_MEMORY_BYTES` ignores a bad value, but this variable is set to keep a build out of swap, so silently using another width would defeat it. An empty or blank value counts as unreadable."""
        monkeypatch.setenv("AMS_KERNEL_THREADS", junk)
        with pytest.raises(RuntimeError, match="AMS_KERNEL_THREADS"):
            kernel_exec.kernel_threads_default(configs=CONFIG_COUNT, total_bytes=34_359_738_368)

    @pytest.mark.parametrize("junk", ["", "   ", "banana", "9GB", "2.5"])
    def test_a_replay_value_that_is_not_a_width_is_refused_the_same_way(self, monkeypatch, junk):
        """`AMS_REPLAY_THREADS` is read the same way as `AMS_KERNEL_THREADS`: a value that is not a bare count raises an error naming the variable."""
        monkeypatch.setenv("AMS_REPLAY_THREADS", junk)
        with pytest.raises(RuntimeError, match="AMS_REPLAY_THREADS"):
            kernel_exec.replay_threads_default(total_bytes=34_359_738_368)

    @pytest.mark.parametrize(
        "total, wanted",
        [
            (4_000_000_000, 1),
            (14_000_000_000, 2),
            (16_000_000_000, 3),
            (18_500_000_000, 5),
            (64_000_000_000, CONFIG_COUNT),
        ],
    )
    def test_the_width_follows_the_machine_and_never_falls_below_one(self, total, wanted):
        """With `DEFAULT_MEMO_BYTES` (1.1 GB) and one parked product per configuration at `PARKED_FOLD_BYTES` (0.3 GB) off the machine, a 14 GB machine fits two delta slots at `DELTA_SLOT_BYTES` (1.4 GB), a 16 GB machine three and an 18.5 GB machine five, each the widest whose wave fits. A machine too small for one delta gets one, and a 64 GB machine fits the whole wave, every configuration at once, which is as wide as the width goes."""
        assert kernel_exec.kernel_threads_default(configs=CONFIG_COUNT, total_bytes=total) == wanted

    def test_the_booking_counts_every_parked_product_and_each_slot_beyond_its_own(self, monkeypatch):
        """Each configuration keeps its prepared fold product parked until every configuration has parked, so every width books one `PARKED_FOLD_BYTES` per configuration beside `DEFAULT_MEMO_BYTES`. Each delta slot books `DELTA_SLOT_BYTES` beyond its own product, up to the delta count, and only a width above the delta count books the slot that runs `default`'s fold preparation alone, at `FOLD_PREPARATION_BYTES`. Every width starts with `default`'s own enumeration, which keeps its whole trace memo for the deltas, so no width books less than `UNCAPPED_SCRATCH_PEAK_BYTES`; with the terms as they stand the narrowest wave is above it, and with the term raised above that wave the narrowest books the start. The exchange and the finishes then read every configuration's parked product in place whatever the width, so no width books less than `RENDEZVOUS_FOLD_BYTES` per configuration either: with that term set so the rendezvous lies midway between the narrowest wave and the widest, the narrow widths, a from-scratch build's among them, book the rendezvous and the wide ones their wave. Below the whole wave, the width is the division by `DELTA_SLOT_BYTES` after the memo and the parked products come off the machine."""
        fixed = kernel_exec.DEFAULT_MEMO_BYTES + CONFIG_COUNT * kernel_exec.PARKED_FOLD_BYTES
        deltas = CONFIG_COUNT - 1
        widths = range(1, CONFIG_COUNT + 2)

        def wave(width):
            return (
                fixed
                + min(width, deltas) * kernel_exec.DELTA_SLOT_BYTES
                + (kernel_exec.FOLD_PREPARATION_BYTES if width > deltas else 0)
            )

        def booked():
            return [kernel_exec.table_build_booking_bytes(width, configs=CONFIG_COUNT) for width in widths]

        start = kernel_exec.UNCAPPED_SCRATCH_PEAK_BYTES
        rendezvous = CONFIG_COUNT * kernel_exec.RENDEZVOUS_FOLD_BYTES
        assert booked() == [max(wave(width), start, rendezvous) for width in widths]
        assert booked()[0] == wave(1) > max(start, rendezvous)
        with monkeypatch.context() as raised:
            raised.setattr(kernel_exec, "UNCAPPED_SCRATCH_PEAK_BYTES", wave(1) + 100_000_000)
            assert booked()[0] == kernel_exec.UNCAPPED_SCRATCH_PEAK_BYTES < wave(2)
        every = kernel_exec.kernel_threads_default(configs=CONFIG_COUNT, total_bytes=18_000_000_000)
        budget = 18_000_000_000 - memory_budget.os_reserve_bytes(total_bytes=18_000_000_000) - fixed
        assert every == budget // kernel_exec.DELTA_SLOT_BYTES
        monkeypatch.setattr(
            kernel_exec, "RENDEZVOUS_FOLD_BYTES", -(-(wave(1) + wave(CONFIG_COUNT)) // (2 * CONFIG_COUNT))
        )
        rendezvous = CONFIG_COUNT * kernel_exec.RENDEZVOUS_FOLD_BYTES
        assert max(wave(1), start) < rendezvous < wave(CONFIG_COUNT)
        assert booked() == [max(wave(width), rendezvous) for width in widths]
        assert booked()[0] == rendezvous
        assert kernel_exec.table_build_booking_bytes(1, configs=CONFIG_COUNT, from_scratch=True) == rendezvous

    def test_deltas_are_started_from_scratch_beside_default_while_their_peaks_fit(self, monkeypatch):
        """`table_build_booking_bytes` books each delta started from scratch beside `default` at `SCRATCH_PEAK_BYTES` less its parked product in place of a delta's slot, and books such a build at no less than its start, where each of them holds a `SCRATCH_PEAK_BYTES` and `default` an `UNCAPPED_SCRATCH_PEAK_BYTES` while fewer of them start from scratch than there are deltas, since a delta then reads `default`'s whole memo, or one more `SCRATCH_PEAK_BYTES` once every delta does, and at no less than the rendezvous; the count is capped at the delta count and one less than the width, as the crate caps it. The start is checked with the uncapped term as it stands and raised far enough above the capped one to bind, so the two terms cannot stand in for each other. `deltas_from_scratch` is the largest count up to the delta count whose booking fits the memory less the reserve and what runs beside, so over a range of invented machines it never shrinks as the memory grows and covers every count whose booking is below the booking of every larger count. The terms as they stand book a slot from scratch at a delta's slot (`SCRATCH_PEAK_BYTES` less `PARKED_FOLD_BYTES` is `DELTA_SLOT_BYTES`), so every count would book the whole wave; the test sets `DELTA_SLOT_BYTES` 0.3 GB below a slot from scratch, which leaves the wave with no delta from scratch above the rendezvous, as the test checks, so the booking climbs with the count from a wave above the rendezvous, and with the uncapped term as it stands the count covers every count from none to every delta. With the uncapped term raised, a build that starts every delta from scratch books less than one that starts some but not all of them, so the count goes from none straight to every delta, which a count that stopped at the first booking that misses would never reach. A from-scratch build starts nothing beside `default`."""
        fixed = kernel_exec.DEFAULT_MEMO_BYTES + CONFIG_COUNT * kernel_exec.PARKED_FOLD_BYTES
        deltas = CONFIG_COUNT - 1
        slot = kernel_exec.SCRATCH_PEAK_BYTES - kernel_exec.PARKED_FOLD_BYTES
        monkeypatch.setattr(kernel_exec, "DELTA_SLOT_BYTES", slot - 300_000_000)
        rendezvous = CONFIG_COUNT * kernel_exec.RENDEZVOUS_FOLD_BYTES
        assert kernel_exec.table_build_booking_bytes(CONFIG_COUNT, configs=CONFIG_COUNT) > rendezvous
        for raised in (0, 20_000_000_000):
            with monkeypatch.context() as patched:
                patched.setattr(
                    kernel_exec,
                    "UNCAPPED_SCRATCH_PEAK_BYTES",
                    kernel_exec.UNCAPPED_SCRATCH_PEAK_BYTES + raised,
                )
                for count in range(CONFIG_COUNT + 1):
                    taken = min(count, deltas)
                    wave = (
                        fixed
                        + taken * slot
                        + (deltas - taken) * kernel_exec.DELTA_SLOT_BYTES
                        + kernel_exec.FOLD_PREPARATION_BYTES
                    )
                    lead = (
                        kernel_exec.SCRATCH_PEAK_BYTES
                        if taken == deltas
                        else kernel_exec.UNCAPPED_SCRATCH_PEAK_BYTES
                    )
                    assert kernel_exec.table_build_booking_bytes(
                        CONFIG_COUNT, configs=CONFIG_COUNT, scratch_beside_default=count
                    ) == max(wave, lead + taken * kernel_exec.SCRATCH_PEAK_BYTES, rendezvous), (
                        raised,
                        count,
                    )
                seen = []
                for total in range(16_000_000_000, 48_000_000_000, 100_000_000):
                    usable = total - memory_budget.os_reserve_bytes(total_bytes=total)
                    count = kernel_exec.deltas_from_scratch(
                        CONFIG_COUNT, configs=CONFIG_COUNT, total_bytes=total
                    )
                    fits = [
                        taken
                        for taken in range(CONFIG_COUNT)
                        if kernel_exec.table_build_booking_bytes(
                            CONFIG_COUNT, configs=CONFIG_COUNT, scratch_beside_default=taken
                        )
                        <= usable
                    ]
                    assert count == max(fits, default=0), (raised, total)
                    assert not seen or count >= seen[-1], (raised, total)
                    seen.append(count)
                if raised:
                    assert set(seen) == {0, deltas}
                else:
                    booked = [
                        kernel_exec.table_build_booking_bytes(
                            CONFIG_COUNT, configs=CONFIG_COUNT, scratch_beside_default=taken
                        )
                        for taken in range(CONFIG_COUNT)
                    ]
                    assert {
                        taken
                        for taken in range(CONFIG_COUNT)
                        if all(booked[taken] < later for later in booked[taken + 1 :])
                    } <= set(seen)
        assert kernel_exec.table_build_booking_bytes(
            1, configs=CONFIG_COUNT, scratch_beside_default=deltas
        ) == kernel_exec.table_build_booking_bytes(1, configs=CONFIG_COUNT)
        roomy = 1_000_000_000_000
        whole = kernel_exec.table_build_booking_bytes(CONFIG_COUNT, configs=CONFIG_COUNT)
        just_the_wave = next(
            total
            for total in range(whole, 2 * whole, 1_000_000)
            if total - memory_budget.os_reserve_bytes(total_bytes=total) >= whole
        )
        assert (
            kernel_exec.deltas_from_scratch(CONFIG_COUNT, configs=CONFIG_COUNT, total_bytes=just_the_wave)
            == 0
        )
        assert kernel_exec.deltas_from_scratch(2, configs=2, total_bytes=roomy, from_scratch=True) == 0

    def test_a_build_without_default_s_memo_books_each_slot_from_scratch(self, monkeypatch, tmp_path):
        """A set without `default` enumerates every configuration from scratch, so its slots book `SCRATCH_PEAK_BYTES` less a parked product, not a delta's slot, and its width is that division, capped at the configuration count. On an invented 12.4 GB machine, with 4.4 GB beside the reserve, such a set of two runs one wide: the memo and two parked products leave 2.7 GB, and `SCRATCH_PEAK_BYTES` (1.7 GB) less a parked product (0.3 GB) is 1.4 GB a slot. A two-configuration build that shares `default`'s memo runs two wide there, since its second slot runs only `default`'s fold preparation, which books `FOLD_PREPARATION_BYTES` (1.2 GB), and its wave of 4.3 GB is above its start at `UNCAPPED_SCRATCH_PEAK_BYTES` (4.0 GB). `run_build.build_tables` asks for that width exactly when `default` is not in the set it builds."""
        fixed = kernel_exec.DEFAULT_MEMO_BYTES + 2 * kernel_exec.PARKED_FOLD_BYTES
        slot = kernel_exec.SCRATCH_PEAK_BYTES - kernel_exec.PARKED_FOLD_BYTES
        assert kernel_exec.table_build_booking_bytes(2, configs=2, from_scratch=True) == fixed + 2 * slot
        total = 12_400_000_000
        budget = total - memory_budget.os_reserve_bytes(total_bytes=total) - fixed
        shared = fixed + kernel_exec.DELTA_SLOT_BYTES + kernel_exec.FOLD_PREPARATION_BYTES
        assert (
            kernel_exec.table_build_booking_bytes(2, configs=2)
            == shared
            > kernel_exec.UNCAPPED_SCRATCH_PEAK_BYTES
        )
        assert kernel_exec.kernel_threads_default(configs=2, total_bytes=total) == 2
        assert (
            kernel_exec.kernel_threads_default(configs=2, total_bytes=total, from_scratch=True)
            == budget // slot
            == 1
        )
        asked = []
        monkeypatch.setattr(
            kernel_exec, "kernel_threads_default", lambda **terms: asked.append(terms["from_scratch"]) or 1
        )
        for configs in (["ss03", "ss05"], ["default", "ss03"]):
            self._observe(monkeypatch, tmp_path, configs)
        assert asked == [True, False]

    @staticmethod
    def _observe(monkeypatch, tmp_path, configs):
        """Run `run_build.build_tables` over `configs` with the crate stubbed out at its first call."""

        def build_table_files(*_args, **_rest):
            raise Reached

        monkeypatch.setattr(kernel_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(kernel_exec, "build_table_files", build_table_files)
        with pytest.raises(Reached):
            run_build.build_tables(SPEC, tmp_path, inputs=STAMP, configs=configs)

    def test_a_stated_width_outranks_a_machine_too_small_for_it(self, monkeypatch):
        """A stated `AMS_KERNEL_THREADS` is used as given even on a machine whose memory derives a narrower width."""
        monkeypatch.setenv("AMS_KERNEL_THREADS", "4")
        assert kernel_exec.kernel_threads_default(configs=CONFIG_COUNT, total_bytes=4_000_000_000) == 4


class TestTheStringReplay:
    """Tests for `kernel_exec.replay_strings` over tables built from the fixture. The crate replays the rules in the settlement TSVs over every text and compares each window's result with its own settlement. These tests check the per-configuration counts, that a family list narrows the texts, the memo options, and that an edited table raises an error naming the text."""

    @pytest.fixture(scope="class")
    def tables_dir(self, tmp_path_factory):
        out_dir = tmp_path_factory.mktemp("tables")
        run_build.build_tables(SPEC, out_dir)
        return out_dir

    def test_a_clean_walk_answers_every_configuration_over_one_text_set(self, tables_dir):
        """A clean walk also hands `on_peak` the crate process's own peak RSS, once."""
        peaks: list[int] = []
        answered = kernel_exec.replay_strings(
            SPEC,
            tables_dir,
            conform.SETTLEMENT_CONFIGS,
            max_length=3,
            families=None,
            threads=2,
            on_peak=peaks.append,
        )
        assert len(peaks) == 1 and peaks[0] > 0
        assert sorted(answered) == sorted(conform.SETTLEMENT_CONFIGS)
        texts = {counts["texts"] for counts in answered.values()}
        assert len(texts) == 1
        alphabet = len(conform.spec_alphabet(SPEC))
        assert texts == {alphabet + alphabet**2 + alphabet**3}
        assert all(counts["skipped"] == 0 and counts["windows"] > 0 for counts in answered.values())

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
            SPEC, tables_dir, conform.SETTLEMENT_CONFIGS, max_length=3, families=None, threads=1
        )
        capped = kernel_exec.replay_strings(
            SPEC,
            tables_dir,
            conform.SETTLEMENT_CONFIGS,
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

        monkeypatch.setattr(kernel_exec, "_run_kernel", spawned)
        monkeypatch.setattr(kernel_exec, "_run_kernel_reaped", spawned)
        with pytest.raises(ValueError, match="at least one window"):
            kernel_exec.replay_strings(
                SPEC, tables_dir, ["default"], max_length=3, families=None, threads=1, memo_windows=0
            )

    def test_a_table_edited_behind_the_engine_is_refused_naming_the_text(self, tables_dir, tmp_path):
        """The refusal reaches `on_peak` with nothing, since only a clean walk is a reading of the replay's cost."""
        peaks: list[int] = []
        for name in ("settlement-default.tsv", "settlement-ss03.tsv"):
            (tmp_path / name).write_text((tables_dir / name).read_text())
        lines = (tmp_path / "settlement-default.tsv").read_text().splitlines()
        fields = lines[2].split("\t")
        fields[6] = f"{fields[0]}.perturbed"
        lines[2] = "\t".join(fields)
        (tmp_path / "settlement-default.tsv").write_text("\n".join(lines) + "\n")
        with pytest.raises(kernel_exec.ReplayDisagreement) as caught:
            kernel_exec.replay_strings(
                SPEC,
                tmp_path,
                ["default", "ss03"],
                max_length=3,
                families=None,
                threads=2,
                on_peak=peaks.append,
            )
        assert peaks == []
        assert "default" in str(caught.value)
        assert "replay disagreement" in str(caught.value)
        assert "at position" in str(caught.value)
        assert ".perturbed" in str(caught.value)


class TestTheReplayStage:
    """Tests for `run_build.run_replay_strings`, the stage `run_build.run` runs on the built tables beside the glyph chain: which texts it walks, what it records, and how a disagreement fails the build. The crate is stubbed; `TestTheStringReplay` exercises the real one."""

    def _record(self, structure, runes, **overrides):
        record = {
            "format": run_build.REPLAY_FORMAT,
            "max_length": run_build.REPLAY_MAX_LENGTH,
            "families": None,
            "walked": True,
            "configs": {},
            "structure": structure,
            "runes": dict(runes),
            "pass": True,
            "error": None,
        }
        record.update(overrides)
        return record

    def test_no_green_record_or_a_moved_structure_walks_every_text(self):
        runes = {name: f"d-{name}" for name in SPEC.runes}
        assert run_build.replay_families(SPEC, None, "s1", runes) is None
        assert run_build.replay_families(SPEC, self._record("s0", runes), "s1", runes) is None
        assert (
            run_build.replay_families(SPEC, self._record("s1", runes, **{"pass": False}), "s1", runes) is None
        )
        assert run_build.replay_families(SPEC, self._record("s1", runes, format="other"), "s1", runes) is None
        gone = self._record("s1", {**runes, "qsGone": "d"})
        assert run_build.replay_families(SPEC, gone, "s1", runes) is None

    def test_nothing_moved_walks_nothing(self):
        runes = {name: f"d-{name}" for name in SPEC.runes}
        assert run_build.replay_families(SPEC, self._record("s1", runes), "s1", runes) == []

    def test_moved_imported_windows_walk_every_text(self):
        """A configuration's rules depend on the windows it imports from the others, which a rune edit can move for texts that name no edited rune, so a change in `run_build.imports_digest` walks every text."""
        from engine.pipeline.table import DecisionTable

        runes = {name: f"d-{name}" for name in SPEC.runes}
        record = self._record("s1", runes, imports="i1")
        assert run_build.replay_families(SPEC, record, "s1", runes, "i1") == []
        assert run_build.replay_families(SPEC, record, "s1", runes, "i2") is None
        window = ("qsPea", "qsTea.full", "qsMay@", "#NA", "#NA", "#NA", "qsPea.half", "default")
        plain = {"ss03": (DecisionTable(config="ss03"), None)}
        importing = {"ss03": (DecisionTable(config="ss03", imports=(window,)), None)}
        assert run_build.imports_digest(plain) != run_build.imports_digest(importing)
        assert run_build.imports_digest(importing) == run_build.imports_digest(dict(importing))

    def test_a_moved_rune_walks_itself_and_every_rune_that_reads_it(self):
        from engine.pipeline import spec_load

        runes = {name: f"d-{name}" for name in SPEC.runes}
        moved = {**runes, "qsPea": "d-qsPea-2", "qsNew": "d-new"}
        closure = spec_load.rune_closure(SPEC)
        readers = {name for name, reads in closure.items() if "qsPea" in reads}
        edited = run_build.replay_families(SPEC, self._record("s1", runes), "s1", moved)
        assert edited is not None
        assert set(edited) == readers | {"qsPea"}
        assert "qsNew" not in edited
        assert edited == sorted(edited)

    def test_the_structure_stamp_moves_with_the_max_length_and_the_semantics(self, monkeypatch):
        base = run_build.replay_structure_stamp(SPEC)
        assert run_build.replay_structure_stamp(SPEC) == base
        monkeypatch.setattr(run_build, "REPLAY_MAX_LENGTH", run_build.REPLAY_MAX_LENGTH + 1)
        assert run_build.replay_structure_stamp(SPEC) != base
        monkeypatch.setattr(run_build, "REPLAY_MAX_LENGTH", run_build.REPLAY_MAX_LENGTH - 1)
        monkeypatch.setattr(kernel_exec, "enumeration_tokens", lambda: ["other-mode-set"])
        assert run_build.replay_structure_stamp(SPEC) != base

    def test_the_stage_records_what_it_walked_and_walks_the_delta_next_time(self, monkeypatch, tmp_path):
        asked: list = []

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            asked.append((tuple(configs), max_length, families, threads))
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        monkeypatch.setattr(run_build, "replay_structure_stamp", lambda spec, root=None: "s1")
        digests = {name: f"d-{name}" for name in SPEC.runes}
        monkeypatch.setattr(run_build.fingerprint, "rune_digests", lambda root: dict(digests))
        first = run_build.run_replay_strings(SPEC, tmp_path, "stamp")
        assert first["pass"] and first["families"] is None and first["walked"]
        assert asked == [
            (
                tuple(conform.SETTLEMENT_CONFIGS),
                run_build.REPLAY_MAX_LENGTH,
                None,
                run_build._replay_threads(None),
            )
        ]
        assert run_build.read_replay_record(tmp_path) == first
        assert first["runes"] == digests and first["structure"] == "s1"

        again = run_build.run_replay_strings(SPEC, tmp_path, "stamp")
        assert again["families"] == [] and not again["walked"] and again["pass"]
        assert len(asked) == 1
        assert run_build.read_replay_record(tmp_path) == again

        digests["qsPea"] = "d-qsPea-2"
        third = run_build.run_replay_strings(SPEC, tmp_path, "stamp")
        assert third["families"] is not None and "qsPea" in third["families"] and third["walked"]
        assert asked[-1][2] == third["families"]

    def test_a_walk_that_answers_records_its_share_of_the_crates_peak(self, monkeypatch, tmp_path):
        """A walk that answers records one `replay-walk` pool observation for `make job-costs`: the crate process's peak divided by the walks it ran at once."""
        from engine.tools import cycle_timings

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            if on_peak is not None:
                on_peak(9_000_000_000)
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        monkeypatch.setattr(run_build, "usable_cores", lambda: 64)
        run_build.run_replay_strings(SPEC, tmp_path, None, replay_threads=3)
        records = cycle_timings.load_pool_records(cycle_timings.JOURNAL)
        assert [(r["unit"], r["width"], r["worker_peak_rss_bytes"]) for r in records] == [
            (run_build.REPLAY_POOL_UNIT, 3, {"per walk": 3_000_000_000})
        ]

    def test_the_stage_walks_at_its_own_width_and_a_stated_one_is_only_ever_narrowed(
        self, monkeypatch, tmp_path
    ):
        """The replay's width comes from `_replay_threads`, not from the table build's width. With none stated it is `kernel_exec.replay_threads_default()` capped at the configuration count and the cores. A stated width reaches the crate unchanged unless it exceeds the configuration count, which caps it. The test clears `AMS_REPLAY_THREADS` and fixes the cores at 64 so the configuration count is the binding cap."""
        asked: list = []

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            asked.append(threads)
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        monkeypatch.delenv("AMS_REPLAY_THREADS", raising=False)
        monkeypatch.setattr(run_build, "usable_cores", lambda: 64)
        count = len(conform.SETTLEMENT_CONFIGS)
        assert run_build._replay_threads(None) == min(kernel_exec.replay_threads_default(), count)
        run_build.run_replay_strings(SPEC, tmp_path, None)
        run_build.run_replay_strings(SPEC, tmp_path, None, replay_threads=1)
        run_build.run_replay_strings(SPEC, tmp_path, None, replay_threads=count + 3)
        assert asked == [run_build._replay_threads(None), 1, count]
        monkeypatch.setattr(run_build, "usable_cores", lambda: 2)
        assert run_build._replay_threads(None) == min(kernel_exec.replay_threads_default(), count, 2)
        assert run_build._replay_threads(count) == min(count, 2)

    def test_a_narrowed_replay_walks_only_the_configurations_it_names(self, monkeypatch, tmp_path):
        """With `configs=["default"]`, the stage walks `default` alone. With no `configs` it walks every settlement configuration."""
        asked: list = []

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            asked.append(tuple(configs))
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        narrowed = run_build.run_replay_strings(SPEC, tmp_path, None, configs=["default"])
        assert asked == [("default",)]
        assert list(narrowed["configs"]) == ["default"]
        whole = run_build.run_replay_strings(SPEC, tmp_path, None)
        assert asked[-1] == tuple(conform.SETTLEMENT_CONFIGS)
        assert list(whole["configs"]) == list(conform.SETTLEMENT_CONFIGS)

    @pytest.fixture(scope="class")
    def tables_dir(self, tmp_path_factory):
        out_dir = tmp_path_factory.mktemp("replay-stage-tables")
        run_build.build_tables(SPEC, out_dir)
        return out_dir

    @staticmethod
    def _tables(tables_dir, out_dir):
        """A copy of every configuration's settlement table under `out_dir`, which the replay reads."""
        out_dir.mkdir(parents=True)
        for config in conform.SETTLEMENT_CONFIGS:
            name = f"settlement-{config}.tsv"
            (out_dir / name).write_text((tables_dir / name).read_text())
        return out_dir

    def test_a_full_replay_walks_every_configuration_in_one_crate_and_records_its_share_of_the_peak(
        self, tables_dir, tmp_path, capsys
    ):
        """A full replay runs one `replay-strings` process over every configuration, at widths 1 and 2 alike: it answers the counts a direct walk answers, writes nothing beside the tables, and records one `replay-walk` pool observation a replay, the process's peak divided by the walks it ran at once."""
        from engine.tools import cycle_timings

        for width in (1, 2):
            out_dir = self._tables(tables_dir, tmp_path / f"w{width}")
            before = sorted(path.name for path in out_dir.iterdir())
            summary = run_build.run_replay_strings(SPEC, out_dir, None, replay_threads=width)
            assert summary["pass"] and list(summary["configs"]) == list(conform.SETTLEMENT_CONFIGS)
            assert summary["configs"] == kernel_exec.replay_strings(
                SPEC,
                out_dir,
                conform.SETTLEMENT_CONFIGS,
                max_length=run_build.REPLAY_MAX_LENGTH,
                families=None,
                threads=2,
            )
            err = capsys.readouterr().err
            assert [
                config for config in conform.SETTLEMENT_CONFIGS if f"[t] replay[{config}] " in err
            ] == list(conform.SETTLEMENT_CONFIGS)
            assert sorted(path.name for path in out_dir.iterdir()) == before
        records = cycle_timings.load_pool_records(cycle_timings.JOURNAL)
        walks = [record for record in records if record["unit"] == run_build.REPLAY_POOL_UNIT]
        assert [(record["width"], sorted(record["worker_peak_rss_bytes"])) for record in walks] == [
            (width, ["per walk"]) for width in (1, 2)
        ]

    def test_a_narrowed_replay_with_a_stamp_is_refused_before_it_walks(self, monkeypatch, tmp_path):
        """A narrowed `configs` with an `inputs` stamp raises before the crate is called or any record is written. `replay_families` reads a stamped record as a passing walk of every text in every settlement configuration, which a narrowed walk is not."""

        def never(*args, **rest):
            raise AssertionError("the crate was reached")

        monkeypatch.setattr(kernel_exec, "replay_strings", never)
        with pytest.raises(ValueError, match="narrowed replay"):
            run_build.run_replay_strings(SPEC, tmp_path, STAMP, configs=["default"])
        assert not (tmp_path / run_build.REPLAY_SUMMARY).exists()

    def test_a_caller_with_no_stamp_walks_everything_and_records_nothing(self, monkeypatch, tmp_path):
        asked: list = []

        def replay_strings(
            spec,
            out_dir,
            configs,
            *,
            max_length,
            families,
            threads,
            timings=False,
            on_peak=None,
        ):
            asked.append(families)
            return {config: {"texts": 1, "windows": 1, "skipped": 0} for config in configs}

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        summary = run_build.run_replay_strings(SPEC, tmp_path, None)
        assert asked == [None]
        assert summary["structure"] is None and summary["runes"] == {}
        assert run_build.read_replay_record(tmp_path) is None

    def test_a_disagreement_is_recorded_red_and_stops_the_build(self, monkeypatch, tmp_path):
        """A disagreement writes a failing record, the next build walks every text instead of a delta, and the build exits reporting the tables incomplete, ahead of any error from the glyph chain that runs beside the replay. `engine/test_run_build_tail.py` covers that ordering for every combination."""

        def replay_strings(spec, out_dir, configs, **rest):
            raise kernel_exec.ReplayDisagreement(
                "default: 1 first-match-wins replay disagreement(s): (qsPea, …)"
            )

        def minting_fails(spec, tables):
            raise RuntimeError("the chain's own error")

        monkeypatch.setattr(kernel_exec, "replay_strings", replay_strings)
        monkeypatch.setattr(run_build, "replay_structure_stamp", lambda spec, root=None: "s1")
        monkeypatch.setattr(run_build.fingerprint, "rune_digests", lambda root: {})
        summary = run_build.run_replay_strings(SPEC, tmp_path, "stamp")
        assert not summary["pass"]
        assert "qsPea" in summary["error"]
        assert run_build.read_replay_record(tmp_path) == summary
        assert run_build.replay_families(SPEC, summary, "s1", {}) is None

        monkeypatch.setattr(run_build, "build_tables", lambda spec, out_dir, **rest: ({}, {}))
        monkeypatch.setattr(
            run_build, "run_emitted_order", lambda *args, **rest: {"pass": True, "error": None}
        )
        monkeypatch.setattr(run_build, "mint_cell_glyphs", minting_fails)
        with pytest.raises(SystemExit, match="tables incomplete"):
            run_build.run(out_dir=tmp_path, spec=SPEC, inputs="stamp")
