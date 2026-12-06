"""Build-time check that each ligature stance keeps the outgoing joins of the trailing-component stance it maps to (`outgoing.stance`). `run_build.run_ligature_outgoing` runs it at the start of every bare `run_build` run (`run_build.full_run`), before the run builds or reuses the tables: the run `make all` starts when the Senior is stale for more than kern data, and the artifact cycle's build step when that step is not a `--kern-only` or `--gates-only` rerun. A `--kern-only`, `--gates-only` or `--conform-only` pass does not run it, and neither does a caller that builds tables through `run_build.build_tables` alone (`engine/review/accept.py`, `engine/tools/scratch_build.py`).

The check runs in one crate process, `ligature-outgoing` (`kernel_exec.ligature_outgoing`), and `engine/kernel-rs/src/ligature_outgoing.rs` specifies it: the two single-stance projections of each mapped stance (the ligature as authored, and the ligature carrying the source stance's outgoing exits, unlocks and policy, with declared exceptions dropped and replacements standing in), the right-hand windows each is settled over after each boundary, which refusals are tolerated, and the order that decides which failure is reported. This module holds the Python side: it reads each mapped stance's `outgoing:` declaration from its rune file (`outgoing_mappings`), picks the configurations the check visits (`checked_configurations`), sizes the process's width (`outgoing_threads`), and turns the crate's answer into a summary or an error (`validate_ligature_outgoing`): `LigatureOutgoingError` for a lost or moved join or a lost yield (`mismatch_message`), and `settle.SettleError` for a window the engine refuses with anything but `E-UNREACHABLE`, with the engine's bucket and a message that says where the refusal fell and which settlement refused before the engine's own message (`refusal_message`). The conformance sweep checks the built font's full contextual stream; this check checks each stance's outgoing declaration before the tables are built.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from engine.pipeline import conform, kernel_exec, kernel_io
from engine.pipeline.model import ResolvedSpec, isolated_overlay_active, settlement_features
from engine.pipeline.settle import SettleError
from engine.tools import memory_budget
from engine.tools.peak_rss import rss_token

# What one worker of the `ligature-outgoing` process holds, the divisor of `outgoing_threads`. A worker runs one mapping under one configuration at a time: an engine with its trace memo over one projection's windows, then over the other's, beside the two outcome lists it compares, and its share of the mapping's two indexed projections, which the first of that mapping's units builds and the last frees (`engine/kernel-rs/src/ligature_outgoing.rs`, **Fan-out.**). The process also holds the parsed spec, its index and the window list once. The readings are the whole process's resident peak (`kernel_exec.LigatureOutgoing.resident`, which `[t] ligature_outgoing` reports as `rss_gb=`) over the real alphabet at 56 runes, 13 mappings under 6 configurations, on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode, three runs at each width: 19.8 MB at one worker, 26.1 to 27.9 at two, 40.1 to 41.5 at four, 57.5 to 72.1 at six, 80.2 to 89.3 at eight, 105.5 to 112.8 at twelve and 122.6 to 128.6 at eighteen. Each worker past the first adds 6 to 11 MB, so the highest share a worker has of the peak is the one-worker reading, which also carries the spec, the index and the windows; every worker is booked at that reading, 19.8 MB rounded up to 20 MB, which covers the process at every width measured. The width this gives on every fleet machine is the cores; the check runs before the table build, beside nothing this module or `run_build` books, so nothing is subtracted. Retake the readings by running `validate_ligature_outgoing` over `spec_load.load_default_spec` and the rune files under `spec_load.DEFAULT_RUNES_DIR` at each width (`threads=`) and reading `OutgoingSummary.resident`, which is in bytes; a bare `run_build` with `AMS_LIGATURE_OUTGOING_THREADS` set reports the same peak as the `rss_gb=` on its `[t] ligature_outgoing` line, to the hundredth of a gigabyte. Re-measure it when the alphabet grows, since the windows grow with the square of the token count, when a mapping or a configuration is added, or when the engine's memos or the check's projections change what a worker holds.
LIGATURE_OUTGOING_WORKER_BYTES = 20_000_000

_THREADS_ENV = "AMS_LIGATURE_OUTGOING_THREADS"


class LigatureOutgoingError(ValueError):
    """A formed ligature loses or moves a join, or loses a yield, from its declared outgoing source."""


@dataclass(frozen=True)
class OutgoingSummary:
    """What a clean check checked: how many mappings and how many windows it settled under each projection, which the `[t] ligature_outgoing` line reports (`tokens`), the configurations it visited and the ones it left out under the isolated overlay, and the `ligature-outgoing` process's resident peak in bytes (`resident`, None where it cannot be read)."""

    mappings: int
    windows: int
    configurations: tuple[str, ...]
    overlay_configurations: tuple[str, ...]
    resident: int | None = None

    def tokens(self) -> str:
        peak = "" if self.resident is None else f" {rss_token(self.resident)}"
        return f"mappings={self.mappings} windows={self.windows}{peak}"


def outgoing_mappings(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> list[kernel_io.OutgoingMapping]:
    """Each ligature stance whose `outgoing:` declaration in its rune file declares no blanket `exception`, in the spec's rune and stance order, with the declaration as the file states it (`kernel_io.OutgoingMapping`): the source stance it names or None, its exceptions' keys and its replacements."""
    mappings = []
    for name, rune in spec.runes.items():
        if not rune.sequence:
            continue
        for stance_name in rune.stances:
            declaration = dict(rune_raws[name]["stances"][stance_name].get("outgoing", {}))
            if "exception" in declaration:
                continue
            mappings.append(
                kernel_io.OutgoingMapping(
                    ligature=name,
                    stance=stance_name,
                    source=declaration.get("stance"),
                    exceptions=tuple(declaration.get("exceptions", {})),
                    replacements=tuple(dict(declaration.get("replacements", {})).items()),
                )
            )
    return mappings


def checked_configurations(spec: ResolvedSpec) -> tuple[list[str], list[str]]:
    """The configurations of `conform.ACCEPTANCE_CONFIGS` the check visits, in that order, and the ones it leaves out under the isolated overlay. A configuration whose features the spec does not register is in neither, and neither is one holding a cosmetic set, which settles as the configuration without it does (`model.settlement_features`). Under the isolated overlay the ss10 input substitution runs before formation, so no ligature forms there to check."""
    configs: list[str] = []
    overlays: list[str] = []
    for config in conform.ACCEPTANCE_CONFIGS:
        features = frozenset() if config == "default" else frozenset(config.split("+"))
        if not features.issubset(spec.registry.features) or settlement_features(spec, features) != features:
            continue
        (overlays if isolated_overlay_active(spec, features) else configs).append(config)
    return configs, overlays


def mismatch_message(mismatch: kernel_exec.OutgoingMismatch) -> str:
    """The `LigatureOutgoingError` message for one mismatch the crate answers: the stance, the kind of mismatch (a lost outgoing yield where the source does not join, a lost junction where the ligature does not, a moved junction where both join at different heights), the source, the configuration and the window."""
    if mismatch.expected is None:
        kind = "lost outgoing yield"
    elif mismatch.actual is None:
        kind = f"lost {mismatch.expected} junction"
    else:
        kind = f"moved {mismatch.expected} junction to {mismatch.actual}"
    return f"{mismatch.ligature}.stances.{mismatch.stance}.outgoing: {kind} from {mismatch.source}.{mismatch.source_stance} under {mismatch.config}; left={mismatch.left}, right=[{' '.join(mismatch.right)}]"


def refusal_message(refusal: kernel_exec.OutgoingRefusal) -> str:
    """The `settle.SettleError` message for one refusal the crate answers, worded as `mismatch_message` words a mismatch: the stance, the settlement that refused (the ligature as authored, or the ligature with the source stance's outgoing stroke, whose records may sit in the source's rune file), the configuration and the window, then a colon and the engine's message unchanged, which starts with the bucket and names the records that conflict."""
    if refusal.projection == "actual":
        settlement = "as authored"
    else:
        settlement = f"with {refusal.source}.{refusal.source_stance}'s outgoing stroke"
    return f"{refusal.ligature}.stances.{refusal.stance}.outgoing: refused {settlement} under {refusal.config}; left={refusal.left}, right=[{' '.join(refusal.right)}]: {refusal.message}"


def outgoing_threads(units: int, *, total_bytes: int | None = None) -> int:
    """How many of the crate's units (one mapping under one configuration) the check runs at once: `AMS_LIGATURE_OUTGOING_THREADS` whenever it is set, and otherwise as many workers of `LIGATURE_OUTGOING_WORKER_BYTES` as `memory_budget.how_many_fit` finds room for, capped at the unit count and the cores this process may run on (`memory_budget.usable_cores`), and at least one. A stated width is floored at one and not capped here, since the crate caps it at the units and the cores, and a value that is not a bare count raises, as `AMS_KERNEL_THREADS` does. `total_bytes` is a keyword so a test can compute the width for an invented machine."""
    stated = os.environ.get(_THREADS_ENV)
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"{_THREADS_ENV}={stated!r} is not a width: it takes a bare decimal count of the check's units to run at once, and leaving it unset is what asks for the width this machine derives."
            ) from None
    return memory_budget.how_many_fit(
        LIGATURE_OUTGOING_WORKER_BYTES,
        cap=min(units, memory_budget.usable_cores()),
        total_bytes=total_bytes,
    )


def validate_ligature_outgoing(
    spec: ResolvedSpec,
    rune_raws: Mapping[str, dict],
    *,
    threads: int | None = None,
    answers: kernel_io.OutgoingAnswers | None = None,
) -> OutgoingSummary:
    """Checks every mapped ligature stance (`outgoing_mappings`) in each configuration `checked_configurations` picks, in one `ligature-outgoing` process (`kernel_exec.ligature_outgoing`) at `threads` units at once (`outgoing_threads` when None). Raises `LigatureOutgoingError` naming the stance, configuration, and window of the first window in the crate's order whose junction differs from the source's, after the declared exceptions are applied, and `settle.SettleError` for the first window the engine refuses with anything but `E-UNREACHABLE`, carrying the engine's bucket, with a message that names the stance, the settlement that refused, the configuration and the window ahead of the engine's own message (`refusal_message`). Otherwise returns the summary (`OutgoingSummary`). With `answers` the crate reads each window's case result from those canned answers instead of settling it, which is how a test hands it a stand-in settler."""
    mappings = outgoing_mappings(spec, rune_raws)
    configs, overlays = checked_configurations(spec)
    answer = kernel_exec.ligature_outgoing(
        spec,
        mappings,
        configs,
        threads=outgoing_threads(len(mappings) * len(configs)) if threads is None else threads,
        answers=answers,
    )
    if answer.refusal is not None:
        raise SettleError(refusal_message(answer.refusal), answer.refusal.bucket)
    if answer.mismatch is not None:
        raise LigatureOutgoingError(mismatch_message(answer.mismatch))
    return OutgoingSummary(
        mappings=answer.mappings,
        windows=answer.windows,
        configurations=tuple(configs),
        overlay_configurations=tuple(overlays),
        resident=answer.resident,
    )
