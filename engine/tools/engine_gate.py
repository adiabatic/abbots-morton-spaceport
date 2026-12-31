"""`make test-engine`'s entry point: run the engine pytest suite, but only when its input closure has changed since its last green run.

The contracts suite contains every engine test. `contracts_closure.prepare_run`, `start_run`, and `finish_run` decide the skip, the selection, and the green record (engine/out/engine-contracts-green.json), which this wrapper shares with the artifact cycle's gate:engine-contracts; `contracts_closure.contracts_closure` says what the lane's key covers, and the module docstring of `engine.tools.contracts_closure` says what a test's closure holds and which tests a run selects. This wrapper prints the skip or the selection, spawns the suite (`artifact_cycle.contracts_argv`), and reports whether a green was recorded. `make test-engine FORCE=1` (`--force`) runs the whole suite regardless.

A run that spawns the suite gets its result from the cycle's failure classifier, `classify_engine_suite_output`, which parses the FAILED and ERROR summary lines so each failure is named. The result is also written as a kind:"check" line in the timings journal under the lane's name, engine-contracts (`CHECK`), with the failing test ids, so `make cycle-timings ARGS='--by-outcome'` can count which tests have caught failures across every run, not only the runs a cycle started. A run's line carries its seconds and what the suite wrote, by a write-meter tally from just before the spawn to just after the reap (`write_meter.Tally`). This wrapper always writes that line, because no cycle spawns it: `make test-engine` is only run from a terminal, so there is never a parent that writes the line instead, as the cycle does for the `make test` gate. A skip also writes a check line, with outcome skipped and no duration. An unchanged closure is still a result worth counting, but a suite that did not run has no duration, and a zero would pull the timing figures down.

A run that spawns the suite holds the machine's gate lock (`artifact_cycle.gate_lock`), so it waits for a gate any checkout on the machine is running, and it prepares the run again once it has waited, since the gate it waited for may have recorded the green it needs; a skip takes no lock.

AMS_RUN_PYRIGHT is passed to the spawned suite in its environment, and the root conftest runs pyright beside the suite (`engine.tools.pyright_gate`); a pyright failure fails this run through `classify_engine_suite_output`.

PYTEST_ADDOPTS is emptied in the suite's environment (`artifact_cycle.WHOLE_SUITE_ENV`), so the green covers every test the selection asked for.

On Darwin the suite runs with `TMPDIR` on a RAM disk of the wrapper's own (`blood_scratch.ram_disk` of `blood_scratch.ENGINE_SUITE`), which it attaches once it holds the gate lock and ejects once the suite has ended, and a red run's pytest directories are copied to `KEPT_PYTEST` first; `engine/tools/blood_scratch.py`'s module docstring says how. A SIGTERM there is passed on to the suite, and a SIGINT is not, since a Ctrl-C at the terminal reaches the suite too; the wrapper then waits up to `SETTLE_SECONDS` for the suite to end, sends it SIGTERM, and after as long again SIGKILL, and the disk ejects once it has ended (`_settle`). A SIGTERM then ends the wrapper by that signal (`main`). The engine suite switches the disk off with `cycle_paths.ENGINE_RAM_DISK_ENABLED`.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.tools import blood_scratch, contracts_closure, cycle_paths, write_meter
from engine.tools.artifact_cycle import (
    WHOLE_SUITE_ENV,
    classify_engine_suite_output,
    contracts_argv,
    gate_lock,
)
from engine.tools.cycle_timings import CheckResult, record_check
from engine.tools.pyright_gate import PYRIGHT_ENV

CHECK = "engine-contracts"
# Where a red run on the RAM disk has its pytest directories copied.
KEPT_PYTEST = ROOT / "tmp" / "test-engine-pytest"
SAY = blood_scratch.printer("make test-engine")
# How long the wrapper waits, after a stop on the RAM disk, for the suite to end before it signals the suite again (`_settle`).
SETTLE_SECONDS = 10.0


def _echo(lines: list[str], line: str) -> None:
    print(line, end="", flush=True)
    lines.append(line.rstrip("\r\n"))


def _run_suite(argv: list[str], env: dict[str, str], settle: bool = False) -> tuple[int, str]:
    """Run the suite, echoing its output, and return its status and output. With `settle`, an exception that stops the reading, as a signal's does, waits for the suite to end before it goes on (`_settle`)."""
    proc = subprocess.Popen(argv, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, bufsize=1)
    assert proc.stdout is not None
    lines: list[str] = []
    try:
        for line in proc.stdout:
            _echo(lines, line)
    except BaseException as stop:
        if settle:
            _settle(proc, stop, lines)
        raise
    proc.stdout.close()
    return proc.wait(), "\n".join(lines)


def _settle(proc: subprocess.Popen[str], stop: BaseException, lines: list[str]) -> None:
    """Wait for the suite to end after `stop` reached this process, so that the RAM disk ejects after the suite has let go of it. A `Terminated` is passed on as a SIGTERM; a `KeyboardInterrupt` is not, since a Ctrl-C reaches the suite from the terminal, and `uv run` passes on no first SIGINT. A suite still running `SETTLE_SECONDS` later is sent SIGTERM, and one running as long after that SIGKILL. The rest of its output is echoed meanwhile, so that it does not stop on a full pipe. A second signal ends the wait at once, and the disk ejects, by force when the suite still holds files on it."""
    if isinstance(stop, blood_scratch.Terminated) and proc.poll() is None:
        proc.terminate()
    assert proc.stdout is not None
    stdout = proc.stdout
    echo = threading.Thread(target=lambda: [_echo(lines, line) for line in stdout], daemon=True)
    echo.start()
    for then in (proc.terminate, proc.kill):
        try:
            proc.wait(timeout=SETTLE_SECONDS)
            break
        except subprocess.TimeoutExpired:
            then()
    proc.wait()
    echo.join(timeout=SETTLE_SECONDS)


def _suite_disk() -> contextlib.AbstractContextManager[blood_scratch.RamDisk | None]:
    """The RAM disk the suite runs on, on Darwin, or none when `cycle_paths.ENGINE_RAM_DISK_ENABLED` switches it off."""
    if not cycle_paths.ENGINE_RAM_DISK_ENABLED:
        return contextlib.nullcontext(None)
    return blood_scratch.ram_disk(blood_scratch.ENGINE_SUITE, SAY)


def _run_contracts(force: bool) -> int:
    """Run contracts through the shared lifecycle and write one timings check for either a skip or the spawned suite. The duration measures only the spawn, so digest preparation and publication remain wrapper overhead."""
    run = contracts_closure.prepare_run(ROOT, force)
    if _skipped(run):
        return 0
    with gate_lock("make test-engine") as waited:
        if waited:
            run = contracts_closure.prepare_run(ROOT, force)
            if _skipped(run):
                return 0
        return _run_selection(run)


def _skipped(run: contracts_closure.ContractsRun) -> bool:
    """Print and record the skip, and return True, when the lane's green record lets the whole lane skip."""
    if not run.skippable:
        return False
    assert run.previous is not None
    print(
        f"make test-engine: contracts lane SKIPPED — its input closure is unchanged since its last green run ({run.previous.get('finished_at')}). "
        "Run `make test-engine FORCE=1` to run it anyway."
    )
    record_check(CheckResult(check=CHECK, outcome="skipped", status="skipped", failures=[], failed_ids=[]))
    return True


def _run_selection(run: contracts_closure.ContractsRun) -> int:
    """Spawn the lane's selection under the gate lock, in this process's environment as the lock leaves it, and publish its result."""
    argv = contracts_argv()
    contracts_closure.start_run(run)
    print(f"make test-engine: contracts lane — {run.selection.describe()}")
    with _suite_disk() as disk:
        suite_env = {**os.environ, **WHOLE_SUITE_ENV}
        started = time.perf_counter()
        tally = write_meter.Tally()
        try:
            on_disk = {} if disk is None else {"settle": True}
            returncode, stdout = _run_suite(argv, suite_env, **on_disk)
        except Exception:
            contracts_closure.finish_run(ROOT, run, False)
            raise
        elapsed = time.perf_counter() - started
        written = tally.figure()
        result = classify_engine_suite_output(stdout, returncode, CHECK)
        if disk is not None and not result.ok:
            blood_scratch.keep_failed_run(disk, KEPT_PYTEST, stdout, SAY)
    record_check(result, argv=argv, elapsed_s=elapsed, written=written)
    finished = contracts_closure.finish_run(ROOT, run, result.ok)
    for test_id in result.failed_ids:
        print(f"  hard engine-suite failure (contracts): {test_id}")
    if not result.ok:
        print(f"make test-engine: contracts lane {result.status}")
        return returncode if returncode != 0 else 1
    if finished.status == "unavailable":
        print(
            f"make test-engine: contracts lane {result.status} (closure fingerprint unavailable without git — not recorded)"
        )
        return 0
    if finished.status == "drifted":
        print(
            f"make test-engine: contracts lane {result.status}, but its input closure changed while the suite ran — green not recorded"
        )
        return 0
    payload = finished.payload
    assert payload is not None
    recorded_what = "closure fingerprint and per-test closures" if payload.closures else "closure fingerprint"
    record_path = run.record_path
    where = record_path.relative_to(ROOT) if record_path.is_relative_to(ROOT) else record_path
    print(f"make test-engine: contracts lane {result.status} — {recorded_what} recorded in {where}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the engine pytest suite unless its input closure is unchanged since its last green run, taking its result from the artifact cycle's failure classifier."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="run the whole suite even when its closure fingerprint matches the recorded green, re-recording every closure",
    )
    args = parser.parse_args(argv)

    try:
        return _run_contracts(args.force)
    except blood_scratch.Terminated:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)
        raise SystemExit(128 + signal.SIGTERM) from None


if __name__ == "__main__":
    from engine.tools.command_line import end_with

    end_with(main)
