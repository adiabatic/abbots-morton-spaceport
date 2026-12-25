"""Run `ams-build run` (`engine/build-blood/run_build.blood`, whose opening comment specifies the request, the run, the order of its reds, what a run that does not pass leaves, the lines and the answer), a whole build in one process of the build binary: the ligature outgoing check, the tables, the checks of the tables alone, and the font with its read-back. `run_build.full_run` starts it between the records it takes and the gates that stay its own.

`request_document` writes the request: the four sections the run's parts read, each naming the same kernel, dump, directory, configurations, stamp and modes. The widths are derived here for this machine and the limits of each wait taken from what the kernel's calls are waited for (`kernel_exec`); the stamps and digests come from the caller. `run` writes it to a scratch directory, starts the binary with the allocator environment of the kernel's verbs (`kernel_exec._allocator_environment`), since what one phase frees is to go back to the system before the next one needs it, hands its lines on as they come (`build_exec.follow`), and decodes the answer. A run that answers has exited 0, whether it passed or went red; any other exit is no answer (`RunBuildError`), and says nothing of what the run changed under the directory.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    conform,
    every_set,
    glyph_chain_exec,
    kernel_exec,
    spec_load,
    table_build_exec,
)
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.table_build_exec import STOP_SECONDS, limits
from engine.tools import console
from engine.tools.memory_budget import how_many_fit, usable_cores

REQUEST_FORMAT = "ams-run-build-request/1"
OUTGOING_FORMAT = "ams-ligature-outgoing-request/1"
GATES_FORMAT = "ams-table-gates-request/1"
ANSWER_FORMAT = "ams-run-build/1"
ANSWER_KEYS = (
    "format",
    "red",
    "stages",
    "replaced",
    "summary",
    "outgoing",
    "tables",
    "lines",
    "phases",
    "peaks",
    "pending",
)
RED_KEYS = ("stage", "class", "bucket", "message", "issues")
# A run asked for the table `every-set` may give one more (`every_set.peaks_keys`).
PEAKS_KEYS = ("outgoing", "tables", "replay", "witnesses", "walks", "driver")
PEAK_KEYS = ("resident", "footprint")
# What a stage came to, as an answer names it.
CAME_TO = frozenset({"passed", "refused", "failed", "not run"})
# The parts of a run, in the order its first red is chosen in.
STAGES = ("outgoing", "tables", "packing", "replay", "witnesses", "shipped_order", "glyph_chain")
# The classes of a red whose name goes before its message where a run records it, since their messages do not say what refused.
NAMED_REDS = frozenset(
    {
        "GlyphChainError",
        "FontCompileError",
        "ReadbackRunError",
        "KernInventoryRefusal",
        "KernInventoryError",
    }
)
# The conformance sweep's maximum length (`conform.SWEEP_MAX_LENGTH`), not one more. The walk's cost is its count of distinct raw windows, and every first-position window of a length-N text is distinct: the alphabet size to the Nth per configuration, each a full settlement, since the engine's trace memo is keyed on the raw slots. So each extra letter of depth multiplies the walk by the alphabet size. Over the whole alphabet, a full replay at maximum length 5 costs every configuration minutes even under the deep replay's memo ceiling (`make cycle-timings ARGS='--by-step'` reports it under `replay-deep`), and even narrowed to one family it would cost more than the conformance sweep run it lets the cycle skip. Checking past this depth is the job of the periodic deep sweep (`make conform-deep`), which settles every text it shapes.
REPLAY_MAX_LENGTH = conform.SWEEP_MAX_LENGTH
# How long the glyph chain may take once every head is committed (`seconds.chain`), before the run ends itself: the limit the process that runs the chain alone is given. The chain reads the tables, mints, emits, compiles both fonts, reads them back and writes the inventory. Over the shipped alphabet's tables the timings journal has its three timed parts at 0.5, 1.8 and 1.0 seconds on the 18-core M5 Pro 48 GiB MacBook Pro, and no build's past ten seconds. So the limit is some ninety times the slowest measured run: it stops a chain that has hung, on a slower machine or a swapping one too, where a limit that ended a healthy one would throw a whole table build away.
CHAIN_SECONDS = float(after_tables_exec.TIMEOUT)

# What one worker of the `ligature-outgoing` process holds, the divisor of `outgoing_threads`. A worker runs one mapping under one configuration at a time: an engine with its trace memo over one projection's windows, then over the other's, beside the two outcome lists it compares, and the mapping's two indexed projections (`engine/kernel-blood/ligature_outgoing.blood`). The process also holds the parsed spec, its index and the window list once. The readings, taken with the Rust programs, are the whole process's resident peak (which `[t] ligature_outgoing` reports as `rss_gb=`) over the real alphabet at 56 runes, 13 mappings under 6 configurations, on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode, three runs at each width: 19.8 MB at one worker, 26.1 to 27.9 at two, 40.1 to 41.5 at four, 57.5 to 72.1 at six, 80.2 to 89.3 at eight, 105.5 to 112.8 at twelve and 122.6 to 128.6 at eighteen. Each worker past the first adds 6 to 11 MB, so the highest share a worker has of the peak is the one-worker reading, which also carries the spec, the index and the windows; every worker is booked at that reading, 19.8 MB rounded up to 20 MB, which covers the process at every width measured. The width this gives on every fleet machine is the cores; the check runs before the table build, beside nothing this module books, so nothing is subtracted. Retake the readings with a bare `run_build` at each width (`AMS_LIGATURE_OUTGOING_THREADS`), whose `[t] ligature_outgoing` line gives the peak to the hundredth of a gigabyte. Re-measure it when the alphabet grows, since the windows grow with the square of the token count, when a mapping or a configuration is added, or when the engine's memos or the check's projections change what a worker holds.
LIGATURE_OUTGOING_WORKER_BYTES = 20_000_000
_OUTGOING_THREADS_ENV = "AMS_LIGATURE_OUTGOING_THREADS"


class RunBuildError(build_exec.RunError):
    """The run gave no answer, answered what its module docs do not specify, or answered a stage that failed without finding anything (`Red.finding`)."""


@dataclass(frozen=True)
class Red:
    """The first red of a run: its stage, one of `STAGES`; the name of the exception a finding is, or None for a stage that did not run to its end; a settlement refusal's bucket; the message; and a kern record's issues."""

    stage: str
    name: str | None
    bucket: str | None
    message: str
    issues: tuple[tuple[str, str], ...] | None

    @property
    def finding(self) -> bool:
        """Whether a check found something, or the sources were refused, rather than a stage having failed to run."""
        return self.name is not None

    @property
    def text(self) -> str:
        """What a run records on its check line and exits with for this red."""
        return f"{self.name}: {self.message}" if self.name in NAMED_REDS else self.message


@dataclass(frozen=True)
class Answer:
    """What a run came to: its first red, or None; what each of `STAGES` came to; whether it changed anything under the directory; the object `pipeline_summary.json` holds, or None on a red; the lines for the build's check line; each process's peaks, as the answer's `peaks` gives them; and the record to settle once the caller's own gates have passed."""

    red: Red | None
    stages: Mapping[str, str]
    replaced: bool
    summary: dict[str, Any] | None
    lines: tuple[str, ...]
    peaks: Mapping[str, Any]
    pending: Any


def outgoing_threads(*, total_bytes: int | None = None) -> int:
    """How many units of the outgoing check, one mapping under one configuration each, its kernel runs at once: `AMS_LIGATURE_OUTGOING_THREADS` whenever it is set, and otherwise as many workers of `LIGATURE_OUTGOING_WORKER_BYTES` as `memory_budget.how_many_fit` finds room for, capped at the cores this process may run on, and at least one. The kernel caps it at the units there are. A value that is not a bare count raises, as `AMS_KERNEL_THREADS` does. `total_bytes` is a keyword so a test can compute the width for an invented machine."""
    stated = os.environ.get(_OUTGOING_THREADS_ENV)
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"{_OUTGOING_THREADS_ENV}={stated!r} is not a width: it takes a bare decimal count of the check's units to run at once, and leaving it unset is what asks for the width this machine derives."
            ) from None
    return how_many_fit(LIGATURE_OUTGOING_WORKER_BYTES, cap=usable_cores(), total_bytes=total_bytes)


def replay_threads(stated: int | None) -> int:
    """Return the string replay's width, the number of walks its kernel runs at once: `stated`, or `kernel_exec.replay_threads_default()` (the machine's memory divided by `REPLAY_PEAK_BYTES`, one walk, with nothing co-resident subtracted), capped at the settlement configuration count and the cores this process may run on, the same three terms as `table_build_exec.table_build_threads`. The replay does not reuse the table build's width because the two stages have different memory costs. The build's width subtracts `default`'s live memo and divides by a delta's peak during enumeration, while each replay walk holds a fraction of a delta and starts after the build's kernel has exited. Where the build's width is below the configuration count, reusing it would split the replay into two rounds. `AMS_REPLAY_THREADS` and `--replay-threads` set this width; `AMS_KERNEL_THREADS` and `--kernel-threads` do not affect it. The caps only narrow a width and never widen one."""
    return max(
        1,
        min(
            stated or kernel_exec.replay_threads_default(),
            len(conform.SETTLEMENT_CONFIGS),
            usable_cores(),
        ),
    )


def core_bound_threads(count: int) -> int:
    """Return the width of a stage that takes one table a thread, a configuration's or `every-set`'s, holds nothing the memory-derived widths account for, and is bound by its CPU: `count`, capped at the cores this process may run on, and at least one. It sizes the witness stage, one kernel with a thread a table, and the shipped-order walks, each a single-threaded kernel that holds the rules and labels and streams the rows, 0.105 GB resident, a small fraction of the table build's peak. `AMS_KERNEL_THREADS` and `--kernel-threads` do not affect it: that setting exists to keep the table build out of swap."""
    return max(1, min(count, usable_cores()))


def outgoing_request(spec_path: Path, runes: Path, *, threads: int | None = None) -> dict[str, Any]:
    """The request of `ams-build ligature-outgoing` (`engine/build-blood/outgoing.blood`), the check that each ligature stance keeps its trailing component's outgoing joins, over the spec's dump at `spec_path` and the rune files under `runes`, at `threads` units at once (`outgoing_threads` when None). It is the first section of a whole build's request; a `--kern-only`, `--gates-only` or `--conform-only` pass does not run the check, and neither does a caller that builds tables alone."""
    return {
        "format": OUTGOING_FORMAT,
        "kernel": str(kernel_exec.BINARY),
        "relink_lock": str(kernel_exec.LOCK_PATH),
        "spec": str(spec_path),
        "runes": str(runes),
        "configs": list(conform.ACCEPTANCE_CONFIGS),
        "threads": outgoing_threads() if threads is None else threads,
        "modes": list(kernel_exec.settlement_flags()),
        "seconds": limits(kernel=float(kernel_exec.TIMEOUT)),
    }


def request_document(
    spec: ResolvedSpec,
    spec_path: Path,
    directory: Path,
    inputs: str,
    *,
    record: Mapping[str, Any],
    reuse: table_build_exec.Reuse,
    structure: str,
    runes: Mapping[str, str],
    allow: Collection[str],
    commit: str | None,
    kernel_threads: int | None = None,
    replay_width: int | None = None,
    scratch_beside_default: int | None = None,
) -> dict[str, Any]:
    """The request for a build of `spec`, whose dump is at `spec_path`, into `directory`, stamped `inputs`. `record` and `reuse` are the table build's (`table_build_exec.request_document`), `structure` and `runes` the replay's structure stamp and each rune's digest, by which the replay is narrowed to the texts of what moved, `allow` the reviewed contact allow-list and `commit` the commit the `[t] readback` line names. `kernel_threads`, `replay_width` and `scratch_beside_default` stand in place of this machine's widths."""
    configs = list(conform.SETTLEMENT_CONFIGS)
    tables = table_build_exec.request_document(
        spec,
        spec_path,
        directory,
        inputs,
        configs=configs,
        kernel_threads=kernel_threads,
        scratch_beside_default=scratch_beside_default,
        record=record,
        reuse=reuse,
    )
    shared = {key: tables[key] for key in ("kernel", "relink_lock", "spec")}
    modes = list(kernel_exec.settlement_flags())
    walks = replay_threads(replay_width)
    per_table = core_bound_threads(len(every_set.tables(configs)))
    after = after_tables_exec.request_document(
        spec,
        directory,
        configs,
        inputs,
        directory,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=allow,
        commit=commit,
        inventory=True,
        ship=True,
    )
    return {
        "format": REQUEST_FORMAT,
        "outgoing": outgoing_request(Path(tables["spec"]), spec_load.DEFAULT_RUNES_DIR),
        "tables": tables,
        "gates": {
            "format": GATES_FORMAT,
            **shared,
            "directory": str(directory),
            "configs": configs,
            "settlement_configs": configs,
            **every_set.field(configs),
            "inputs": inputs,
            "structure": structure,
            "runes": dict(runes),
            "max_length": REPLAY_MAX_LENGTH,
            "shipped": None,
            "threads": {"replay": walks, "witnesses": per_table, "walks": per_table},
            "modes": modes,
            "seconds": limits(
                replay=kernel_exec.replay_timeout(
                    symbols=len(conform.spec_alphabet(spec)),
                    max_length=REPLAY_MAX_LENGTH,
                    configs=len(configs),
                    threads=walks,
                    last=False,
                ),
                witnesses=float(kernel_exec.TIMEOUT),
                walk=float(kernel_exec.TIMEOUT),
            ),
        },
        "after_tables": after,
        "seconds": {"chain": CHAIN_SECONDS},
    }


def _seconds(request: Mapping[str, Any]) -> float:
    """How long a run may take before it is stopped: every limit its request states one after another, the walks' as often as there are tables, and the replay's twice when the request asks for `every-set`, whose combinations a second kernel replays. No run comes near it, since each part ends itself at its own."""
    sections = [request[name]["seconds"] for name in ("outgoing", "tables", "gates") if request[name]]
    gates = request["gates"]
    walks = gates["seconds"]["walk"] * len(every_set.tables(gates["configs"]))
    combinations = gates["seconds"]["replay"] if gates.get("every_set") else 0.0
    return (
        sum(sum(section.values()) for section in sections)
        + walks
        + combinations
        + request["seconds"]["chain"]
    )


def _refuse(answered: object) -> RunBuildError:
    return RunBuildError(
        f"the build binary answered what run_build.blood does not specify: {answered!r:.300}"
    )


def _are_issues(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(issue, list) and len(issue) == 2 and all(isinstance(part, str) for part in issue)
        for issue in value
    )


def _are_peaks(value: object, *counts: str) -> bool:
    """Whether `value` holds one process's two peaks in bytes, either null where it did not read, after the counts named."""
    return (
        isinstance(value, dict)
        and tuple(value) == (*counts, *PEAK_KEYS)
        and all(after_tables_exec.is_count(value[key]) and value[key] > 0 for key in counts)
        and all(value[key] is None or after_tables_exec.is_count(value[key]) for key in PEAK_KEYS)
    )


def _are_a_runs_peaks(peaks: object, configs: Sequence[str]) -> bool:
    return (
        isinstance(peaks, dict)
        and tuple(peaks) == every_set.peaks_keys(PEAKS_KEYS, peaks, configs)
        and all(peaks[key] is None or _are_peaks(peaks[key]) for key in ("outgoing", "tables", "witnesses"))
        and (peaks["replay"] is None or _are_peaks(peaks["replay"], "walks"))
        and (every_set.COMBINATIONS not in peaks or _are_peaks(peaks[every_set.COMBINATIONS], "walks"))
        and isinstance(peaks["walks"], dict)
        and all(_are_peaks(walk) for walk in peaks["walks"].values())
        and _are_peaks(peaks["driver"])
    )


def _decoded_red(red: Any) -> Red | None:
    if red is None:
        return None
    if (
        not isinstance(red, dict)
        or tuple(red) != RED_KEYS
        or red["stage"] not in STAGES
        or not all(red[key] is None or isinstance(red[key], str) for key in ("class", "bucket"))
        or not isinstance(red["message"], str)
        or (red["issues"] is not None) is not (red["class"] == "KernError")
        or not _are_issues(red["issues"] or [])
    ):
        raise _refuse(red)
    issues = None if red["issues"] is None else tuple((code, text) for code, text in red["issues"])
    return Red(red["stage"], red["class"], red["bucket"], red["message"], issues)


def decode_answer(stdout: bytes, directory: Path) -> Answer:
    """The answer of a run into `directory` that exited 0, held to the opening comment of `engine/build-blood/run_build.blood`: its keys in order and what each holds; for a pass, every stage passed, a summary the glyph chain's own run could have answered (`after_tables_exec.decoded_summary`), so that no gate reads a finding that is not there as none, and a directory it changed; for a red, its own stage refused for a finding and failed otherwise, no summary and nothing to settle, and a directory left alone exactly when the red is the outgoing check's. Raises `RunBuildError` for any other."""
    configs = conform.SETTLEMENT_CONFIGS
    answer = table_build_exec.one_line(
        stdout, ANSWER_FORMAT, ANSWER_KEYS, "run_build.blood", RunBuildError, shipping=configs
    )
    red = _decoded_red(answer["red"])
    stages = answer["stages"]
    if (
        not isinstance(stages, dict)
        or tuple(stages) != STAGES
        or not all(isinstance(came_to, str) and came_to in CAME_TO for came_to in stages.values())
        or answer["replaced"] is not (red is None or red.stage != "outgoing")
        or (red is None and set(stages.values()) != {"passed"})
        or (red is not None and stages[red.stage] != ("refused" if red.finding else "failed"))
        or isinstance(answer["summary"], dict) is not (red is None)
        or (red is not None and answer["pending"] is not None)
        or not isinstance(answer["lines"], list)
        or not all(isinstance(line, str) for line in answer["lines"])
        or not _are_a_runs_peaks(answer["peaks"], configs)
    ):
        raise _refuse(stdout.decode(errors="replace"))
    if red is None:
        try:
            after_tables_exec.decoded_summary(answer["summary"], configs, directory)
        except after_tables_exec.AfterTablesRunError as error:
            raise RunBuildError(f"the build's summary: {error}") from None
    return Answer(
        red,
        stages,
        answer["replaced"],
        answer["summary"],
        tuple(answer["lines"]),
        answer["peaks"],
        answer["pending"],
    )


def run(
    request: Mapping[str, Any], *, say: Callable[[str], None] = console.say, lock: int | None = None
) -> Answer:
    """Run the build `request` asks for, handing `say` each line it prints, and return its answer, red or not. The process and its kernels inherit the descriptor `lock`, which holds the lock on the build directory (engine/pipeline/build_lock.py), so the lock outlives a caller that is killed for as long as they run. Raises `RunBuildError` for a run that gives none: one that exited 1, panicked, was stopped (128 and the signal's number) or was killed. Such a run may have changed anything a build changes under the directory, so whatever vouches for those files is to be taken back before this is called."""
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request))
        ran = build_exec.follow(
            ["run", str(path)],
            say=say,
            timeout=_seconds(request),
            grace=STOP_SECONDS,
            env=kernel_exec._allocator_environment(),
            pass_fds=() if lock is None else (lock,),
        )
    return decode_answer(
        table_build_exec.ended_well(ran, "run", RunBuildError), Path(request["tables"]["directory"])
    )
