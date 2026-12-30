"""The gate of the Blood packages (`blood_build.PACKAGES`), `make blood-check`.

It runs, and stops at the first that fails: `blood pkg fetch`, `blood check`, `blood lint`, every test of the packages once, a release build of each program, and the pytest modules that run those programs over readable cases and read what they write through fontTools and HarfBuzz (`PYTEST_MODULES`). The programs are built where `blood_build` keeps them, in `engine/blood-target`, by the modules that start them (`spec_exec`, `table_build_exec` and `sweep_binary`), so the pytest step runs the binaries the build step made and a local run relinks the binaries the cycle and the review server run; a program whose binary is the one its sources build is not built again. The pytest step runs from the repository root, without `goldens.VARIABLE`, in as many workers as a compile runs (`BLOOD_JOBS`, two unless the environment states a number); a glob of `PYTEST_MODULES` that matches no file is named in a line, and the step passes when none matches. The compiler is the one that `engine/package.lock` pins (`blood_build.find_compiler`), its workers are capped as a build's are unless the environment states a number (`blood_build.build_environment`), and the HarfBuzz source and the library that two of the programs link are put in place first (`blood_harfbuzz.ensure_package_source`).

A lint warning does not fail the gate, since a new Blood release can bring new rules: the warnings are counted by rule, and only a finding of a higher severity fails it.

Every command runs in `HOME`, because the tests name their fixtures relative to a package's directory. Blood takes the whole workspace from there, so one `blood test` runs the tests of all the packages. On Darwin it runs every one of them each time; elsewhere Blood may answer a test of kernel-blood or spec-blood from a pass it remembers (`NO_VERDICT_CACHE`).

The gate first deletes the scratch that killed Blood runs left in `$TMPDIR` more than a day ago (`blood_scratch.clear_stale`). On Darwin every step then runs with `TMPDIR` on a RAM disk of the gate's own (`blood_scratch.BLOOD_CHECK`), which it ejects when it ends, and a failed pytest step's directories are copied to `blood_scratch.KEPT_PYTEST` first; `engine/tools/blood_scratch.py`'s module docstring says how. A SIGTERM or a SIGINT there ends the gate once the disk is ejected, a SIGTERM by that signal (`main`).

Each run records a kind:"check" line under `CHECK` in the cycle-timings journal (`cycle_timings.record_check`): green when every step passed and red, with the failure as its one failure, when one failed or the compiler or the HarfBuzz library is missing, with its seconds, the larger of this process's peak RSS and the largest peak among the children it reaped (`peak_rss.process_peak_rss_bytes`), and what this process and the children it reaped wrote over the run (`write_meter.Tally`), which on Darwin counts the writes to the RAM disk too. A run stopped by a signal or by any other exception records nothing.

Run as: uv run python -m engine.tools.blood_check
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from engine.pipeline import build_exec, kernel_exec, spec_exec, table_build_exec
from engine.tools import (
    blood_build,
    blood_harfbuzz,
    blood_scratch,
    goldens,
    harfbuzz_source,
    peak_rss,
    sweep_binary,
    write_meter,
)
from engine.tools.cycle_timings import CheckResult, record_check

ROOT = blood_build.REPO_ROOT
HOME = ROOT / blood_build.WORKSPACE / "build-blood"
# The name of the gate's check lines in the cycle-timings journal.
CHECK = "blood-check"
# Set to 1, it makes `blood test` run every test instead of answering some from the passes it remembers; the passes are still recorded. On Linux Blood remembers none for sweep-blood and build-blood, since it cannot tell whether the system libraries they link have changed (`engine/sweep-blood/package.blood`); on macOS it can, so the gate sets this there. Whether the gate may use remembered passes for those two packages is #715.
NO_VERDICT_CACHE = "BLOOD_NO_VERDICT_CACHE"
# The severities of a lint finding that do not fail the gate.
WARNING = "warning"
ADVICE = "advice"
# The pytest modules of the last step, as globs under the repository root: the modules that run the release programs over the readable cases of the packages' `fixtures/`, and the readings of the compiled fonts.
PYTEST_MODULES = ("engine/test_program_runs_*.py", "engine/test_compile_readings.py")
# What building a program raises when it does not build.
BUILD_ERRORS = (
    build_exec.CompileError,
    kernel_exec.KernelBuildError,
    spec_exec.SpecBuildError,
    sweep_binary.SweepBuildError,
)


class CheckError(RuntimeError):
    """A step of the gate failed. The message says which."""


def _run(command: str, *arguments: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    """Run `blood` with `arguments` in `HOME`, its output on the terminal, or its stdout in the result when `capture`. Under `goldens.VARIABLE` the tests would compare nothing with a golden, so it is taken out of the environment. On Darwin `NO_VERDICT_CACHE` is set, whatever the environment says."""
    print(f"blood {' '.join(arguments)}", flush=True)
    environment = {key: value for key, value in os.environ.items() if key != goldens.VARIABLE}
    if sys.platform == "darwin":
        environment[NO_VERDICT_CACHE] = "1"
    return subprocess.run(
        [command, *arguments],
        cwd=HOME,
        env=blood_build.build_environment(environment, blood_build.pinned_version(ROOT)),
        stdout=subprocess.PIPE if capture else None,
        encoding="utf-8",
    )


def _step(command: str, *arguments: str) -> None:
    status = _run(command, *arguments).returncode
    if status != 0:
        raise CheckError(f"blood {arguments[0]} ended with status {status}")


def lint_summary(answer: str) -> tuple[str, list[str]]:
    """What `blood --json lint` answered: one line that counts the findings, the warnings by rule, and a line for each finding that fails the gate, which is one of any severity but a warning or an advice. Raises `CheckError` when the answer is not a lint's, as when the packages do not load."""
    try:
        findings = json.loads(answer)["findings"]
        severities = Counter(finding["severity"] for finding in findings)
        rules = Counter(finding["rule"] for finding in findings if finding["severity"] == WARNING)
        failing = [
            f"{finding['severity']}: {finding['rule']} in {finding['def_name']}: {finding['message']}"
            for finding in findings
            if finding["severity"] not in (WARNING, ADVICE)
        ]
    except ValueError, KeyError, TypeError:
        raise CheckError(f"blood lint did not answer with its findings:\n{answer}") from None
    counted = ", ".join(f"{count} {rule}" for rule, count in rules.most_common())
    return (
        f"lint: {len(failing)} errors, {severities[WARNING]} warnings{f' ({counted})' if counted else ''}, {severities[ADVICE]} advices",
        failing,
    )


def _lint(command: str) -> None:
    summary, failing = lint_summary(_run(command, "--json", "lint", capture=True).stdout)
    print("\n".join([*failing, summary]), flush=True)
    if failing:
        raise CheckError("blood lint found errors")


def _build_programs() -> None:
    """Build each program in `engine/blood-target` whose binary is not the one its sources build: the spec loader, the kernel before the build binary that starts it, and the sweep binary."""
    print(f"building {', '.join(blood_build.PROGRAMS)} in {blood_build.TARGET}", flush=True)
    try:
        spec_exec.ensure_built()
        table_build_exec.ensure_built()
        sweep_binary.ensure_built()
    except BUILD_ERRORS as error:
        raise CheckError(f"a program did not build: {error}") from None


def pytest_files() -> tuple[list[str], list[str]]:
    """The files `PYTEST_MODULES` matches under `ROOT`, sorted, by their paths from it, and the globs of it that match none."""
    matched = {
        glob: sorted(path.relative_to(ROOT).as_posix() for path in ROOT.glob(glob)) for glob in PYTEST_MODULES
    }
    return sorted({file for files in matched.values() for file in files}), [
        glob for glob, files in matched.items() if not files
    ]


def pytest_command(files: list[str], environ: dict[str, str]) -> list[str]:
    """The pytest command of the last step over `files`, in the compile's workers: `BLOOD_JOBS` of `environ` when it states a number, `blood_build.BUILD_WORKERS` otherwise."""
    workers = blood_build.build_environment(environ)["BLOOD_JOBS"]
    if not workers.isdigit() or int(workers) < 1:
        workers = str(blood_build.BUILD_WORKERS)
    return [sys.executable, "-m", "pytest", "-q", "-n", workers, *files]


def _pytest() -> None:
    """Run the last step, or say that it has nothing to run. Raises `CheckError` when pytest fails."""
    files, unmatched = pytest_files()
    for glob in unmatched:
        print(f"pytest: no file matches {glob}", flush=True)
    if not files:
        print("pytest: nothing to run", flush=True)
        return
    environment = {key: value for key, value in os.environ.items() if key != goldens.VARIABLE}
    command = pytest_command(files, environment)
    print(" ".join(["pytest", *command[3:]]), flush=True)
    status = subprocess.run(command, cwd=ROOT, env=environment).returncode
    if status != 0:
        raise CheckError(f"pytest ended with status {status}")


def check() -> None:
    """Run the whole gate. Raises `CheckError` at the first step that fails, `BloodError` when the pinned compiler is not here and `HarfBuzzSourceError` when the HarfBuzz library cannot be had."""
    command = blood_build.find_compiler(ROOT)
    cleared = blood_scratch.clear_stale(Path(tempfile.gettempdir()))
    if cleared:
        print(
            f"blood-check: deleted {cleared} directories that killed Blood runs left in {tempfile.gettempdir()}",
            flush=True,
        )
    say = blood_scratch.printer(CHECK)
    with blood_scratch.ram_disk(blood_scratch.BLOOD_CHECK, say) as disk:
        with blood_build.store_lock(ROOT):
            blood_harfbuzz.ensure_package_source(ROOT)
        _step(command, "pkg", "fetch")
        _step(command, "check")
        _lint(command)
        # The flag lifts Blood's limit on how many tests one command may run.
        _step(command, "test", "--all-reaching")
        _build_programs()
        try:
            _pytest()
        except CheckError:
            kept = None if disk is None else blood_scratch.keep_pytest(disk, blood_scratch.KEPT_PYTEST, say)
            if kept is not None:
                say(f"pytest's directories are kept in {kept}")
            raise


def _record(failure: str | None, started: float, tally: write_meter.Tally) -> None:
    """Record the run's check line: green when `failure` is None, red with it otherwise."""
    record_check(
        CheckResult(
            check=CHECK,
            outcome="green" if failure is None else "red",
            status="green" if failure is None else "FAILED",
            failures=[] if failure is None else [failure],
            failed_ids=[],
        ),
        elapsed_s=time.perf_counter() - started,
        peak_rss_bytes=peak_rss.process_peak_rss_bytes(),
        written=tally.figure(),
    )


def main() -> int:
    started = time.perf_counter()
    tally = write_meter.Tally()
    try:
        check()
    except (CheckError, blood_build.BloodError, harfbuzz_source.HarfBuzzSourceError) as error:
        _record(f"blood-check: {error}", started, tally)
        raise SystemExit(f"blood-check: {error}") from None
    except blood_scratch.Terminated:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)
        raise SystemExit(128 + signal.SIGTERM) from None
    _record(None, started, tally)
    print("blood-check: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
