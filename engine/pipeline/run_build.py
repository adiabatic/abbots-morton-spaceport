"""Run the font's build: `ams build` (`engine/build-blood/build_command.blood`), which reads the checkout, makes the tables and the font and checks them, and what surrounds it here.

`python -m engine.pipeline.run_build` builds the tables and the Senior, Regular and Bold, under `engine/out/build`. `--kern-only` makes the font again over the tables on disk, and `--conform-only` sweeps the font on disk against settlement. Each is one process of the program. This module compiles the program when its sources have moved (`ams_program.ensure_current`, once the run has its key, so an edit saved before the key is in the program and one saved after it moves the key), holds the build directory's lock (`engine/pipeline/build_lock.py`), keeps the green records the artifact cycle skips on, and writes the entry in the timings journal, or, under the cycle, the `[check]` line the cycle reads.

**The green record** (`cycle_paths.BUILD_GREEN`) vouches for the inputs and for the files on disk. So it is marked before the program starts (`green_record.mark_artifacts_replaced`), in a cycle's child too: a run killed outright once it has begun to replace files leaves nothing else that says so. A run that answers that it changed nothing has the mark taken back. A green is recorded once the program has passed, and only while the key taken before it read anything still stands. A gate that goes red over inputs that differ from an unmarked green's only in the reviewed ledgers (`skip_keys.only_gate_side_moved`) has the mark taken back too: every stage of the run passed and a build is deterministic, so the files are that green's again.

The Stage A record and the table-reuse record are the program's own, and say what the files in the directory were made from.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from engine.pipeline import build_exec, build_lock, fingerprint, kernel_exec, spec_load
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable
from engine.tools import ams_program, console, cycle_paths, green_record, skip_keys
from engine.tools.cores import usable_cores
from engine.tools.cycle_timings import (
    CYCLE_RUN_ENV,
    OVERTAKEN_STATUS,
    REFUSED_STATUS,
    CheckResult,
    parse_inner_timings,
    record_check,
)
from engine.tools.peak_rss import process_peak_rss_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "engine" / "out" / "build"
BUILD_FORMAT = "ams-build/1"
CONFORM_FORMAT = "ams-conform/1"
# How long the program is given to end after a stop before it is killed. It ends its own kernels and withdraws the files it was replacing.
STOP_SECONDS = 30.0
# How long a kern-only pass may take before it is stopped. It takes seconds, and holds the build directory's lock.
KERN_ONLY_SECONDS = 900.0
# How the program's kinds of red read in the journal (`build_command.blood`, **The answer**).
STATUS_OF_KIND = {
    "found": "FAILED",
    "failed": "FAILED",
    "refused": REFUSED_STATUS,
    "overtaken": OVERTAKEN_STATUS,
}
# The stages of a red that are gates over a run whose own stages all passed.
GATE_STAGES = frozenset({"defects", "pins", "inventory"})


def tables_inputs() -> str:
    """Return the stamp the tables carry when they are the sources' on disk (`fingerprint.tables_value`), with the alphabet's token while the alphabet switch is set. `BuildStamps.of` in `engine/build-blood/build_stamps.blood` stamps a build with the same text."""
    inputs = fingerprint.tables_value(REPO_ROOT)
    alphabet = spec_load.alphabet_token()
    return inputs if alphabet is None else f"{inputs}+{spec_load.ALPHABET_LABEL}={alphabet}"


def serialized_tables(out_dir: Path, inputs: str) -> DecisionTable | None:
    """Return the decision table as the build left it under `out_dir`, without the window rows, read from its head file through its windows head (`table.read_windows_head`), or None when it is missing, does not read, or carries another stamp than `inputs`."""
    try:
        stamp, decision = table_module.read_windows_head(out_dir)
    except OSError, ValueError:
        return None
    return decision if stamp == inputs else None


def head_commit(root: Path = REPO_ROOT) -> str | None:
    """Return HEAD's short commit id, or None when git cannot name one. It names the commit the working tree was at, not the tree itself."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        )
    except OSError, subprocess.CalledProcessError:
        return None
    return result.stdout.strip() or None


@dataclass(frozen=True)
class Red:
    """Why a build is red: its kind (`STATUS_OF_KIND`), the stage, and what the run exits with."""

    kind: str
    stage: str
    message: str


@dataclass(frozen=True)
class Answer:
    """What a build came to, as `build_command.blood` specifies its answer."""

    red: Red | None
    replaced: bool
    settled: bool
    lines: tuple[str, ...]
    summary: dict[str, Any] | None
    peaks: dict[str, int | None] | None


def _answered(ran: build_exec.Followed, command: str, form: str) -> dict[str, Any]:
    """The JSON object a command of the program answered. Raises `ams_program.RunError` for a run that gave none."""
    if ran.status != 0:
        raise ams_program.RunError(ran.message or f"the program exited {ran.status} on {command}")
    try:
        answer = json.loads(ran.stdout)
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or answer.get("format") != form:
        raise ams_program.RunError(f"the program's answer to {command} is not one of the form {form}")
    return answer


def build(
    options: Sequence[str], *, lock: int | None = None, root: Path = REPO_ROOT, timeout: float | None = None
) -> Answer:
    """Run `ams build` over the checkout `root` with `options`, printing its lines, and return what it came to, red or not. The process and its kernels inherit the descriptor `lock`, so the build directory's lock lasts as long as anything that may write there. The stages of a whole build end themselves when they take too long, so only a kern-only pass needs a `timeout`. Raises `ams_program.RunError` for a run that gave no answer."""
    ran = build_exec.follow(
        ["build", f"--root={root}", *options],
        say=console.say,
        timeout=timeout,
        grace=STOP_SECONDS,
        env=kernel_exec._allocator_environment(),
        pass_fds=() if lock is None else (lock,),
    )
    answer = _answered(ran, "build", BUILD_FORMAT)
    red = answer["red"]
    return Answer(
        None if red is None else Red(red["kind"], red["stage"], red["message"]),
        answer["replaced"],
        answer["settled"],
        tuple(answer["lines"]),
        answer["summary"],
        answer["peaks"],
    )


def build_candidates(rune_files: Path, directory: Path) -> Answer:
    """Build the font from the rune files in `rune_files` into `directory`, over the rest of this checkout, with every stage and gate of a build and none of what vouches for one: its files carry a stamp that is no checkout's, and the same one whatever built them."""
    directory.mkdir(parents=True, exist_ok=True)
    options = [f"--rune-files={rune_files}", f"--directory={directory}"]
    alphabet = spec_load.alphabet_token()
    if alphabet is not None:
        options.append(f"--runes={alphabet}")
    return build(options)


def build_options(
    *,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    fresh_tables: bool = False,
    kern_only: bool = False,
) -> list[str]:
    """The options of an `ams build` of this checkout: the commit it is at, the alphabet switch, and what the flags ask for."""
    options = [f"--directory={OUT_DIR}"]
    commit = head_commit()
    if commit is not None:
        options.append(f"--commit={commit}")
    alphabet = spec_load.alphabet_token()
    if alphabet is not None:
        options.append(f"--runes={alphabet}")
    if kernel_threads is not None:
        options.append(f"--kernel-threads={max(1, kernel_threads)}")
    if replay_threads is not None:
        options.append(f"--replay-threads={max(1, replay_threads)}")
    if fresh_tables:
        options.append("--fresh-tables")
    if kern_only:
        options.append("--kern-only")
    return options


def _key() -> str:
    return skip_keys.run_build_skip_fingerprint(REPO_ROOT)


def key_that_stands() -> str | None:
    """The key a build's green is settled under, or None while the Stage A record is not the sources' (`skip_keys.stage_a_current`): the program writes none when an input it read has moved, and one that names other code than the sources on disk is of an edit that was compiled after the key was taken and has been undone since, with the key as it was."""
    return _key() if skip_keys.stage_a_current(REPO_ROOT) else None


def _files() -> dict[str, str]:
    return skip_keys.run_build_skip_files(REPO_ROOT)


def in_cycle() -> bool:
    """Whether the artifact cycle started this process. The cycle settles the greens and records the checks of its children itself."""
    return CYCLE_RUN_ENV in os.environ


def failed_check(check: str, message: str, status: str = "FAILED") -> CheckResult:
    """The check result of a run that ended before its gate was evaluated."""
    return CheckResult(check=check, outcome="red", status=status, failures=[message], failed_ids=[])


def _record_check(result: CheckResult, started: float, lines: Sequence[str] = ()) -> None:
    """Record this run's result in the timings journal, or, under the cycle, print it for the cycle to record."""
    if in_cycle():
        reported = {
            "check": result.check,
            "outcome": result.outcome,
            "status": result.status,
            "failures": list(result.failures),
        }
        console.say(console.CHECK + json.dumps(reported))
        return
    record_check(
        result,
        argv=sys.argv,
        elapsed_s=time.perf_counter() - started,
        peak_rss_bytes=process_peak_rss_bytes(),
        inner=parse_inner_timings("\n".join(lines)) or None,
    )


def _settle_green(
    path: Path,
    key: str | None,
    recompute: Callable[[], str | None],
    label: str,
    files_of: Callable[[], dict[str, str] | None],
    fonts: Sequence[Path] = (),
) -> None:
    """Record a run's green, unless the cycle does or an input moved under it, and say which."""
    if in_cycle():
        return
    if green_record.settle_green(path, key, True, recompute, files_of=files_of, fonts=fonts):
        where = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
        print(f"{label}: green — fingerprint recorded in {where}", flush=True)
        return
    why = (
        "the build left nothing to key it on (behavior_classes.json is missing or does not read)"
        if key is None
        else "its inputs changed while it ran"
    )
    console.warn(f"{label}: green, but {why} — green not recorded")


def _settle_red(key: str | None) -> None:
    """Take back a green over `key` that a red contradicts, unless the cycle does. A run that ended before it had its key, as over a program that does not compile, says nothing against any."""
    if key is not None and not in_cycle():
        green_record.settle_build_red(cycle_paths.BUILD_GREEN, key, _key)


@contextmanager
def _recording_failure(check: str, started: float, settle: Callable[[], None]) -> Iterator[None]:
    """Record a run that ends by an exception as a red of `check`, and let the exception go on: a failure of the program's (`ams_program.RunError`) as its message, which is all a reader needs, and any other with its traceback."""
    try:
        yield
    except (ams_program.RunError, ams_program.BuildError) as error:
        settle()
        _record_check(failed_check(check, str(error)), started)
        raise SystemExit(str(error)) from None
    except Exception as error:
        settle()
        _record_check(failed_check(check, f"{type(error).__name__}: {error}"), started)
        raise


def _take_mark_back() -> None:
    """Take the mark back from the green record. One that cannot be written, as on a full disk, stays marked, so the next pass builds, and the run still ends with what the program answered."""
    try:
        green_record.restore_artifacts(cycle_paths.BUILD_GREEN)
    except OSError as error:
        console.warn(f"run_build: the green record stays marked, so the next pass builds: {error}")


def _run_marked(options: Sequence[str], lock: int, timeout: float | None = None) -> Answer:
    """Run the program with the green record marked, and take the mark back when it changed nothing. A mark an earlier run left stays."""
    record = green_record.read_green_record(cycle_paths.BUILD_GREEN)
    marks = record is not None and green_record.REPLACED_KEY not in record
    green_record.mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    answer = build(options, lock=lock, timeout=timeout)
    if marks and not answer.replaced:
        _take_mark_back()
    return answer


def _say_summary(answer: Answer) -> None:
    """Print a build's summary, less the list of allow-list signatures nothing matched, which its notes count."""
    if answer.summary is not None:
        shown = {key: value for key, value in answer.summary.items() if key != "unmatched_allows"}
        console.say(json.dumps(shown, indent=2))


def _withdraw_vouchers(answer: Answer) -> bool:
    """After a build that may have changed files and vouches for none, take back what still vouches for them, and return whether anything did. The program leaves no Stage A record then and the green record is marked, so what is there is another run's, whose lock was on a file someone deleted (`build_lock`) and whose files this one has written over."""
    record = OUT_DIR / fingerprint.STAGE_A_FILENAME
    if not answer.replaced or answer.settled or not record.exists():
        return False
    green_record.mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    record.unlink(missing_ok=True)
    return True


def _go_red(red: Red, answer: Answer, key: str, started: float) -> NoReturn:
    if red.kind != "overtaken":
        _settle_red(key)
    _record_check(failed_check("build", red.message, STATUS_OF_KIND[red.kind]), started, answer.lines)
    raise SystemExit(red.message)


GREEN = CheckResult(check="build", outcome="green", status="green", failures=[], failed_ids=[])


def full_run(options: Sequence[str], started: float, lock: build_lock.Held) -> None:
    """Build everything, under the build directory's lock."""
    key: str | None = None
    with _recording_failure("build", started, lambda: _settle_red(key)):
        key = _key()
        rebuilds_green = skip_keys.only_gate_side_moved(
            green_record.read_green_record(cycle_paths.BUILD_GREEN), _files()
        )
        ams_program.ensure_current()
        answer = _run_marked(options, lock.descriptor)
        _say_summary(answer)
        withdrawn = _withdraw_vouchers(answer)
        if answer.red is not None:
            if not withdrawn and answer.red.stage in GATE_STAGES and rebuilds_green and _key() == key:
                _take_mark_back()
            _go_red(answer.red, answer, key, started)
        _settle_green(cycle_paths.BUILD_GREEN, key, key_that_stands, "build", _files, cycle_paths.BUILD_FONTS)
        _record_check(GREEN, started, answer.lines)


def kern_only_run(options: Sequence[str], started: float, lock: build_lock.Held) -> None:
    """Make the font again over the tables on disk, after an edit to `kern` blocks or to the font data that is not Quikscript's. The program refuses unless the build on disk passed and is these sources' but for that. The green is recorded only when nothing else moved since the last one (`skip_keys.kern_only_rebuild`), and otherwise the run says what did."""
    key: str | None = None
    with _recording_failure("build", started, lambda: _settle_red(key)):
        key, files = _key(), _files()
        ams_program.ensure_current()
        answer = _run_marked(options, lock.descriptor, KERN_ONLY_SECONDS)
        _say_summary(answer)
        if answer.red is not None:
            _go_red(answer.red, answer, key, started)
        record = green_record.read_green_record(cycle_paths.BUILD_GREEN)
        if skip_keys.kern_only_rebuild(record, files) is not None:
            _settle_green(
                cycle_paths.BUILD_GREEN, key, key_that_stands, "build", _files, cycle_paths.BUILD_FONTS
            )
        else:
            console.warn(
                f"run_build: green, but this pass recorded no green — {_why_no_green(record, files)}"
            )
        _record_check(GREEN, started, answer.lines)


def _why_no_green(record: dict | None, files: dict[str, str]) -> str:
    """What kept a `--kern-only` pass from recording a green."""
    labels = skip_keys.moved_input_labels(record, files) or []
    offenders = [label for label in labels if not skip_keys.font_only_label(label)]
    if offenders:
        return f"these inputs other than kern blocks and font data moved since the last green build, so only a full build can record a green over them: {', '.join(offenders)}"
    if record is None:
        return "there is no prior green build for this pass to stand on"
    if not isinstance(record.get("files"), dict):
        return "the last green build's record names no files to compare"
    return "nothing has moved since the last green build, so that green already stands"


def conform_run(max_length: int, jobs: int, started: float) -> None:
    """gate:conform: shape every text of up to `max_length` symbols with the font on disk and compare it with settlement, `jobs` units at once (`ams conform`, `engine/build-blood/conform_gate.blood`)."""

    def key() -> str | None:
        return skip_keys.conform_skip_fingerprint(REPO_ROOT, max_length)

    before: str | None = None

    def settle_red() -> None:
        if not in_cycle():
            green_record.settle_green(cycle_paths.CONFORM_GREEN, before, False, key)

    with _recording_failure("conform", started, settle_red):
        before = key()
        ams_program.ensure_current()
        options = [f"--root={REPO_ROOT}", f"--directory={OUT_DIR}"]
        alphabet = spec_load.alphabet_token()
        if alphabet is not None:
            options.append(f"--runes={alphabet}")
        # The program stops when the write end closes, so a caller that is killed leaves no sweep behind.
        lifeline, held = os.pipe()
        try:
            ran = build_exec.follow(
                [
                    "conform",
                    *options,
                    f"--max-length={max_length}",
                    f"--jobs={jobs}",
                    f"--lifeline=/dev/fd/{lifeline}",
                ],
                say=console.say,
                timeout=None,
                grace=STOP_SECONDS,
                env=kernel_exec._allocator_environment(),
                pass_fds=(lifeline,),
            )
        finally:
            os.close(lifeline)
            os.close(held)
        answer = _answered(ran, "conform", CONFORM_FORMAT)
        if answer["refused"] is not None:
            settle_red()
            _record_check(failed_check("conform", answer["refused"], REFUSED_STATUS), started)
            raise SystemExit(answer["refused"])
        print(json.dumps(answer["summary"], indent=2), flush=True)
        result = evaluate_conform_gate(answer["summary"])
        if result.ok:
            _settle_green(
                cycle_paths.CONFORM_GREEN,
                before,
                key,
                "gate:conform",
                lambda: skip_keys.conform_skip_files(REPO_ROOT, max_length),
            )
        else:
            settle_red()
        _record_check(result, started)
    if not result.ok:
        raise SystemExit("font conformance failed; see conform_summary.json")


def manual_pin_gate_failure(summary: Mapping) -> str | None:
    """Return why the Manual-pin gate does not count as passed, or None. `pass` alone means no disagreements, which a gate that replayed nothing also satisfies, so this also wants a pin in scope and every one replayed. `PinGate.failure` in `engine/build-blood/pin_gate.blood` decides the same over a run's own summary."""
    if not summary.get("pass"):
        return f"Manual-pin gate failed ({len(summary.get('disagreements') or [])} disagreements)"
    in_scope = summary.get("pins_in_scope") or 0
    replayed = summary.get("replayed") or 0
    if in_scope < 1:
        return "Manual-pin gate passed with no pins in scope, which proves nothing about the font"
    if replayed != in_scope:
        return f"Manual-pin gate replayed {replayed} of {in_scope} pins in scope"
    return None


def evaluate_run_build_gate(pipeline: Mapping, manual_pins: Mapping) -> CheckResult:
    """Decide whether the build whose two summaries these are passed, for the cycle, which reads them again after its child and when it skips the build."""
    failures: list[str] = []
    defects = pipeline.get("defect_errors") or []
    if defects:
        failures.append(f"{len(defects)} defect-gate error(s): {defects[0]}")
    pins = manual_pin_gate_failure(manual_pins)
    if pins is not None:
        failures.append(pins)
    return GREEN if not failures else CheckResult("build", "red", "FAILED", failures, [])


def evaluate_conform_gate(summary: Mapping | None) -> CheckResult:
    """Evaluate gate:conform from the sweep's summary, None when the run wrote none."""
    if summary is None:
        return failed_check(
            "conform",
            "conform gate: run_build --conform-only wrote no summary",
            "FAILED (no conform_summary.json)",
        )
    failures: list[str] = []
    if summary.get("divergences"):
        failures.append(f"conform gate: {summary['divergences']} font-vs-settle divergence(s)")
    elif summary.get("pass") is not True:
        failures.append("conform gate: pass is false")
    elif type(summary.get("divergences")) is not int:
        failures.append("conform gate: the summary counts no divergences")
    if failures:
        return CheckResult("conform", "red", "FAILED", failures, [])
    return CheckResult("conform", "green", "green", [], [])


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the tables and the Senior, and check them.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--conform-only",
        action="store_true",
        help="run only the font-vs-settle conformance sweep over the font on disk, and exit nonzero unless it passes",
    )
    mode.add_argument(
        "--kern-only",
        action="store_true",
        help="make the font again over the tables on disk, after an edit that moved only runes' kern blocks or the font data that is not Quikscript's",
    )
    mode.add_argument(
        "--fresh-tables",
        action="store_true",
        help="run the kernel's table build even when the table-reuse record shows that nothing it reads has moved",
    )
    parser.add_argument(
        "--kernel-threads",
        type=int,
        help="how many threads the kernel's table build re-settles on, at most the cores this process may run on, which is the default; AMS_KERNEL_THREADS states another default",
    )
    parser.add_argument(
        "--replay-threads",
        type=int,
        help="how many threads the string replay and the set-table check run on, at most the cores, which is the default; AMS_REPLAY_THREADS states another default",
    )
    parser.add_argument(
        "--jobs", type=int, help="how many units of --conform-only's sweep run at once (default: the cores)"
    )
    parser.add_argument(
        "--conform-max-length",
        type=int,
        default=4,
        help="the longest text --conform-only sweeps over the settlement configurations; `make conform-deep` runs the same sweep deeper",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    refusal = spec_load.small_alphabet_refusal("run_build")
    if refusal is not None:
        raise SystemExit(refusal)
    args = parse_arguments(argv)
    if args.conform_only:
        jobs = max(1, usable_cores() if args.jobs is None else args.jobs)
        with build_lock.reading(OUT_DIR):
            conform_run(args.conform_max_length, jobs, time.perf_counter())
        return
    what = "a --kern-only pass" if args.kern_only else "a full build"
    with build_lock.writing(OUT_DIR, what) as lock:
        started = time.perf_counter()
        options = build_options(
            kernel_threads=args.kernel_threads,
            replay_threads=args.replay_threads,
            fresh_tables=args.fresh_tables,
            kern_only=args.kern_only,
        )
        (kern_only_run if args.kern_only else full_run)(options, started, lock)


if __name__ == "__main__":
    main()
