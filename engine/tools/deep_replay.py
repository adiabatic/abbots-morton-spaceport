"""The cheap form of the deep sweep: the kernel's `replay-strings` walk at one letter past the per-edit sweep's maximum length, over the texts that name the runes whose content changed since the last recorded walk. Every per-edit gate walks at maximum length 4. At that length a text reaches a letter's third lookahead slot only behind a boundary on the left, and its fourth slot never, so a fault confined to the deep slots behind a letter on the left is invisible to all of them (the fault kit's row 04, `engine/perf/faults.yaml`). `make conform-deep` can see such a fault in a HarfBuzz sweep over every text. This tool sees it in minutes, because it settles only what an edit could have changed and shapes nothing.

It is not part of the per-edit path because of its cost. On the live alphabet, a walk over the texts that name one family costs each configuration several times what the build's own full replay at maximum length 4 costs (`make cycle-timings ARGS='--by-step'` reports every run under `replay-deep`, the check name this tool records itself under). Running it inside `run_build` would multiply every rune-edit build's replay time. The cycle instead reports whether it is due beside the deep sweep (`artifact_cycle.deep_replay_status`), and `make replay-deep` runs it. The window ceiling (`DEEP_REPLAY_MEMO_WINDOWS`) keeps a walk's memory flat as the corpus grows, apart from the settled records and labels, which are never released and grow with the number of distinct records.

Where a build ships the table `every-set` (`every_set.asked`), the font's rules are that table's, so the replay holds it to the engine too, under every combination of the stylistic sets (`walks`). A combination takes only the texts in which each of its sets changes a letter, so all of them together, with no set and the settlement configurations among them, take a fraction of the texts the settlement configurations take over their own tables, which the replay holds to the engine either way.

The walk runs in units, as the deep sweep does (`walk_units`): each walk once per alphabet symbol, over the texts that end in that symbol, or in one unit when it takes few texts, each unit one `replay-strings` call of its own on one thread (`kernel_exec.replay_strings` with `last`). A `--families` walk narrows every unit to the texts naming those runes. Every window whose right slots reach a text's end names the unit's symbol, so a unit keeps that reuse within its memo, and only the windows a boundary cuts short before the text's end are settled again in each unit whose texts reach them. The units go to a pool of `replay_threads` at once: the machine's memory over `DEEP_REPLAY_PEAK_BYTES`, capped at its cores, so the walk is not held to one core per configuration, and each call of the kernel walks a fraction of a configuration's texts, far inside its limit (`kernel_exec.replay_timeout`). Each walk's counts merge over its units, and before anything is recorded its texts and skipped texts must sum to every text of its lengths (`every_text`), and in a walk over every text its texts must be all the walk takes, so a lost or doubled unit cannot pass as a green. A disagreement in any unit stops the units not yet started; the units already running finish, and every disagreement they found is reported. The check line's peak is the largest unit's kernel process (`peak_rss.peak_rss_children_bytes`), not the sum of the units running at once.

The settlement configurations' own tables have one green record and the table `every-set`, where a build ships it, another (`halves`), since a deep sweep refreshes only the record of the table the font's rules come from; each is due, walked and withdrawn by itself, and one run walks what both owe. A green record (`cycle_paths.DEEP_REPLAY_GREEN`, `cycle_paths.DEEP_REPLAY_EVERY_SET_GREEN`) stores every rune's prose-insensitive digest, one maximum length, the deep replay's structure stamp (`artifact_cycle.deep_replay_structure_stamp`: the kernel, the semantics tokens, the cross-rune structure and the capability features) and the tables' imported windows (`artifact_cycle.tables_imports_digest`). The walk reads the digests, the stamp and the windows between two checks that each find the tables on disk built from the sources on disk (`deep_sweep.tables_stamped`), and refuses when either check fails. The checks show that match at two moments, not throughout, and after the second the walk builds the kernel from the sources on disk and reads the tables, so a source change that lands after the first check can leave the record naming other sources than the tables the walk read. The walk compares the rune digests again once it ends and records nothing when they differ, so the gap is left by a change that moves no rune digest, such as one to the kernel, the semantics tokens or the cross-rune structure, or by a rune change undone before the walk ends. That gap errs toward due while the sources and tables on disk differ from what the record names, since the status compares the record with them and reports what moved. It errs toward current when they return to what the record names before the next status, as when the change is undone and the tables rebuilt: the status can then read current for tables no walk at that depth checked under the sources the record names. `artifact_cycle.record_deep_replay_green` decides the maximum length it holds after a walk or a deep sweep's refresh, and the green line names that length when it differs from the walk's. The next walk covers the runes whose digest changed since, closed under `spec_load.rune_closure` (every rune whose records read a changed rune's content), which the window locality rule permits while the whole-store half of the rule's key (`run_build.locality_lines`) holds. The structure stamp hashes part of that half: the kernel, the semantics tokens, the capability features, and the cross-rune structure, which covers the rule's class-ranked exception: a rune joining or leaving a predicate class re-ranks every record that names the class, even in windows that name neither rune. It leaves out the build-side Python and the non-rune data files, so an edit there leaves the record current unless it moves a rune digest, the imported windows or something the stamp hashes; the build's own replay, keyed by `run_build.replay_structure_stamp`, checks such an edit at its own maximum length. The rule's imported-windows exception is the other one a narrowed walk must honor: each configuration's table takes in the windows other configurations keep live, so a rune edit can reshape a configuration's rules for texts that name no edited rune. So a walk without `--families` walks every text when the record's imported windows differ from the tables on disk or its structure stamp differs from the current one, and says which before it starts. A walk without `--families` or `--all` deeper than the record's maximum length (or over a record without one, or with no record at all) walks every text instead, whether or not a rune moved, because only a walk over every text raises the record's depth, and with no record there is no last walk to cut a delta against; it says so before it starts. A walk that finds a disagreement withdraws what the record claims for the runes it walked (`withdraw_walked`). After a family walk the status reports the walked runes due and the next bare walk covers them again; after a walk over every text, however it was chosen, the record is gone and the status reports `never-run`.

Run as: uv run python -m engine.tools.deep_replay, or through `make replay-deep`. `--families` names the runes to walk instead of reading them from the record, at any depth; the walk adds the runes whose records read them, as the record's own delta does (`with_readers`). `--all` walks every text at any depth, which on the live alphabet takes minutes on the 18-core M5 Pro. `--threads` sets how many units walk at once.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import conform, every_set, fingerprint, kernel_exec, run_build, spec_load
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import load_default_spec
from engine.tools import console, cycle_paths, memory_budget, peak_rss
from engine.tools.artifact_cycle import (
    CONFORM_MAX_LENGTH_DEFAULT,
    DEEP_REPLAY_MAX_LENGTH_DEFAULT,
    deep_replay_moved,
    deep_replay_status,
    deep_replay_structure_stamp,
    read_green_record,
    record_deep_replay_green,
    recorded_max_length,
    tables_imports_digest,
)
from engine.tools.cycle_timings import CheckResult, record_check, record_pool
from engine.tools.deep_sweep import tables_stamped, targeted_configs
from engine.tools.sweep_run_exec import texts_holding

# The most windows one walk holds memoized (the kernel's `--memo-windows`; `AMS_DEEP_REPLAY_MEMO_WINDOWS` overrides it). Before any text that could take the walk memo past it, the walk releases that memo and its engine's memos and continues. A walk that takes every last symbol itself, as the solo walk under DEEP_REPLAY_PEAK_BYTES does, counts its side memo of the windows that cross units with the walk memo and releases both; a `walk_units` unit walks one last symbol and keeps no side memo. It is counted in windows, not bytes, so a release happens at the same point on every machine and the printed window count depends only on the rune set. The value is 7/8 of 2^22, the most entries a hash table of 2^22 buckets holds before it doubles. The memo never passes the ceiling, so it fills that table and never doubles into a larger one that a release's `clear()` would keep; the `--cache-stats` rows of the solo walk and of every unit of `default` read the walk memo's table at that capacity at the end of the walk, never above it. It sits one capacity step below 7/8 of 2^23 so that a unit's peak stays level as units grow past the ceiling at later letters: a unit past it keeps its walk memo in a table of 2^22 buckets and, while its trace memo holds under 4.0 entries a walk window at a release (the release ratio), its trace memo in a table of at most 2^24, where at 7/8 of 2^23 a unit past 3,670,016 windows doubles its walk memo's table to 2^23 buckets and lets its trace memo's reach 2^25. A unit whose walk memo reaches the ceiling with no side memo beside it doubles its trace memo's table from 2^23 to 2^24 buckets when its release ratio passes 2.0, since its trace memo then passes 7,340,032 entries. Those bucket counts are for a trace memo in one table; the Blood kernel holds it as sixteen (`engine/kernel-blood/trace_table.blood`), which double one at a time. Read on the 18-core M5 Pro 48 GiB MacBook Pro (the readings are under `var/keep/ram-inventory/v4/change21-readings/`, whose `after/checks.txt` prints every release): the trace memo holds 1.888 to 1.890 entries a walk window at the end of every unit of `default` at 45 runes, at either ceiling, and the release ratio reads 2.019 at the solo walk's one ceiling release in each of three runs, where the walk memo holds 3,283,540 windows and the side memo the rest of the ceiling, so its trace memo stays in 2^23 buckets, and 2.049 to 2.826 at the same walk's unit releases on alphabets of 34, 38, 41 and 45 runes, three runs at each size. What it costs at 45 runes against 7/8 of 2^23: no unit of `default` reaches either ceiling (each holds 3,533,375 to 3,628,884 windows), and three walks over every text at each ceiling settle the same windows in every configuration, so no unit of any configuration reaches either; the solo walk under DEEP_REPLAY_PEAK_BYTES, which releases its memos after every unit, passes the ceiling once, in the ·Ah unit, and settles 18,557,620 windows against 18,488,908, 0.37% more, in 47.60 to 48.21 s against 47.05 to 47.40 s, three runs at each ceiling.
DEEP_REPLAY_MEMO_WINDOWS = 3_670_016

# What one walk, one unit's kernel process (`walk_units`), holds at its peak under DEEP_REPLAY_MEMO_WINDOWS. It holds the walk memo, at most the ceiling. It holds the engine's trace, candidate and prospect memos and the lists their entries name, with no ranking (`Walk.over` turns it off); these are released together with the walk memo and hold what the walk's misses settled since the last release, so the ceiling bounds them only through the engine entries each walk window costs. The trace memo also holds the follower windows a simulated prospect settles, so it grows past the walk memo by the release ratio DEEP_REPLAY_MEMO_WINDOWS names, and a release replaces its table with an empty one (`Engine.release_memos`). Every unit runs through `kernel_exec.replay_strings`, which on macOS sets `kernel_exec.KERNEL_ALLOCATOR_ENVIRONMENT`, so the tables a release or a doubling frees go back to the system at once. It also holds what the walk never releases: the settled records, their labels and the input labels, which grow with distinct records, not with windows settled.
# A walk that takes every last symbol itself releases its walk memo and its engine's memos after each last symbol's unit, keeping only the side memo of the windows that cross units, so the solo walk below passes the ceiling only where one unit's walk memo and the side memo together reach it: twice at 56 runes, where the walk memo holds 3,170,008 and 3,433,898 windows and the trace memo 6,193,717 and 6,679,444 entries in a table of 2^23 buckets, and the resident set falls from 0.822 and 0.827 GB to 0.328 and 0.334 GB across the two releases in each of three runs. A deep replay unit walks one last symbol and keeps no side memo, and at 56 runes every unit of `default`, walked alone, settles 8,981,282 to 9,122,250 windows and passes the ceiling twice, each time with its walk memo at the ceiling and its trace memo at 6,739,424 to 6,840,546 entries in a table of 2^23 buckets, a release ratio of 1.836 to 1.864, under the 2.0 at which that table doubles (DEEP_REPLAY_MEMO_WINDOWS), and reads 0.815 to 0.865 GB maxrss and 0.728 to 0.772 GB of footprint, under the solo walk's peak. Measured at 56 runes with KERNEL_ALLOCATOR_ENVIRONMENT set on the 18-core M5 Pro 48 GiB MacBook Pro, in Low Power Mode: one `replay-strings` over `default` alone at maximum length 5, `--families=qsAh`, `--threads=1`, `--memo-windows` at the ceiling and `--cache-stats`, its maxrss and peak footprint read as `/usr/bin/time -l` reads them, peaks at 0.771 GB of footprint and 0.887 GB maxrss in three runs, walking 23,790,837 texts in 45,622,664 window settles over two ceiling releases in 110.3 to 111.4 s. The walk over every text, `make replay-deep ARGS='--all'` under `/usr/bin/time -l`, runs its 282 units at the width this constant gives the 18-core machine, eighteen at once: in three runs each configuration's highest unit reads 0.863 to 0.872 GB maxrss, the running units' footprints, sampled every half second, sum to at most 13.26 GB, and the run takes 923.6 to 944.1 s with 194.7 to 206.4 s of system time against 11,652 to 11,736 s of user time (1.67 to 1.76%), with no swapouts at its end or 60 s after: the units share memory without paging. A unit's texts grow with the alphabet (`walk_units`), and a unit whose settles pass the ceiling holds about what the solo walk above holds at its release while its trace table stays at 2^23 buckets, which is what this constant estimates.
# The constant is the higher of the solo footprint and maxrss, plus a quarter, rounded up to the tenth: the three solo walks read 0.887 GB maxrss, a quarter more is 1.109 GB, and that rounds up to 1.2 GB. The margin covers growth in the holders the walk never releases and run-to-run spread, and it errs high because a per-unit cost that is too low puts the machine into swap. It does not cover the doubling of a deep replay unit's trace table from 2^23 to 2^24 buckets that DEEP_REPLAY_MEMO_WINDOWS describes, so the constant is re-measured when a unit's release ratio passes 2.0. The solo walk cannot show that doubling, since it counts its side memo against the ceiling and so releases with less in its walk memo than a unit at the ceiling holds; the walk over every text shows it as a unit peak above the solo walk's, and a units sweep at the ceiling (`probe.py units`, below) in each unit's trace table and release ratio. The deep-replay-walk row of `make job-costs` checks the constant against each configuration's highest unit peak (`record_walk_peaks`) and proposes a raise once that peak, put through this rule, comes out above it. At this figure the memory of either 48 GiB fleet machine holds 36 walks and the 32 GiB machine's 20, so each walks as many units at once as it has cores, 18, 12 and 16, more than there are settlement configurations, which `engine/test_deep_replay.py` checks of the 48 GiB machines. Re-measure it whenever the ceiling changes, the alphabet grows, the trace memo's key or entry or the walk memo's key changes shape, or the engine's memos change what they hold or how many entries each walk window costs them; the last three change a walk's peak at a fixed ceiling. Repeat both runs above with KERNEL_ALLOCATOR_ENVIRONMENT set: the solo walk, taking the higher of its footprint and maxrss, and the walk over every text in units, which `make replay-deep ARGS='--all'` is, with the running units' footprints sampled. In the second, swaps, or a system time that rises against the user time well beyond the share the runs above take, means the width is causing paging. The logs are under `var/keep/ram-inventory/v5/deep-replay-56/`, whose `probe.py` runs each walk and says how in its docstring, and whose `run.zsh` takes the whole set.
DEEP_REPLAY_PEAK_BYTES = 1_200_000_000

# The check name each walk records itself under in the cycle-timings journal (`engine.tools.cycle_timings.record_check`), where `make cycle-timings ARGS='--by-step'` reports it. No cycle runs this tool, so it records its own line.
CHECK = "replay-deep"
# The pool unit a walk at the checked-in ceiling records its units' peaks under beside its check line (`record_walk_peaks`), which the deep-replay-walk row of `make job-costs` holds against DEEP_REPLAY_PEAK_BYTES.
POOL_UNIT = "deep-replay-walk"

STALE_TABLES = "the tables are stale relative to the runes on disk — run `make artifact-cycle` (or a bare build) first, so the walk never holds tables the sources have outgrown"


def replay_threads(total_bytes: int | None = None, ncores: int | None = None) -> int:
    """Return how many units walk at once: `AMS_DEEP_REPLAY_THREADS` when it is set, else `memory_budget.how_many_fit` over `DEEP_REPLAY_PEAK_BYTES`, capped at the usable cores, since each unit is one kernel process walking on one thread. A stated width is floored at one and not capped here, as in `kernel_exec.kernel_threads_default`, and a value that is not a bare count raises; `main` caps either at the unit count. `DEEP_REPLAY_PEAK_BYTES` is measured at `DEEP_REPLAY_MEMO_WINDOWS`, so a higher ceiling set through `AMS_DEEP_REPLAY_MEMO_WINDOWS` has no memory estimate here; set `AMS_DEEP_REPLAY_THREADS` with it. `total_bytes` and `ncores` let a test compute the width for an invented machine."""
    stated = os.environ.get("AMS_DEEP_REPLAY_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_DEEP_REPLAY_THREADS={stated!r} is not a width: it takes a bare decimal count of units to walk at once"
            ) from None
    return memory_budget.how_many_fit(
        DEEP_REPLAY_PEAK_BYTES, cap=ncores or memory_budget.usable_cores(), total_bytes=total_bytes
    )


@dataclass(frozen=True)
class Walk:
    """One combination of the stylistic sets held to one table (`walks`): a settlement configuration to its own, or, with `every_set`, any combination to the table `every-set`, and how many texts a walk over every text takes."""

    config: str
    every_set: bool
    texts: int

    @property
    def name(self) -> str:
        """The name the walk reports its counts and its peak under."""
        return f"{every_set.TABLE}, {self.config}" if self.every_set else self.config


@dataclass(frozen=True)
class WalkUnit:
    """One kernel process's share of a walk (`walk_units`): the walk, the symbol its texts end in, or None for a walk one process takes whole, and the families it is narrowed to, or None for every text."""

    walk: Walk
    last: str | None
    families: tuple[str, ...] | None


def every_text(spec: ResolvedSpec, max_length: int) -> int:
    """How many texts of one letter up to `max_length` the spec's alphabet spells. `main` holds each walk's merged texts and skipped texts to it before it records anything."""
    size = len(conform.spec_alphabet(spec))
    return sum(size**length for length in range(1, max_length + 1))


def walks(spec: ResolvedSpec, max_length: int) -> tuple[Walk, ...]:
    """Return what the replay holds to what: each settlement configuration to its own table over every text, and where a build ships the table `every-set` (`every_set.asked`), that table to every combination of the sets as well, no set and the settlement configurations among them, each over the texts that hold a letter of each of its sets' groups (`conform.combined_groups`), since any other text settles as it does under fewer sets. A combination with a set that renames no rune of the spec, as a narrowed alphabet can have, is left out: the kernel refuses to walk it, and the combination without that set covers its texts. The ss10 overlay and the cosmetic configurations have no tables to replay."""
    every = every_text(spec, max_length)
    own = tuple(Walk(config, False, every) for config in conform.SETTLEMENT_CONFIGS)
    if not every_set.asked(conform.SETTLEMENT_CONFIGS):
        return own
    alphabet = conform.spec_alphabet(spec)
    shipped = []
    for config in targeted_configs(spec):
        if not all(conform.renamed_runes(spec, feature) for feature in conform.features_for_config(config)):
            continue
        groups = [conform.trigger_letters(spec, runes) for runes in conform.combined_groups(spec, config)]
        texts = sum(texts_holding(alphabet, groups, length) for length in range(1, max_length + 1))
        shipped.append(Walk(config, True, texts))
    return (*own, *shipped)


def walk_units(
    spec: ResolvedSpec, walked: Sequence[Walk], max_length: int, families: Sequence[str] | None = None
) -> tuple[WalkUnit, ...]:
    """Return the units of `walked`, narrowed to `families` when given, in the order the pool takes them: each walk in turn, once per symbol of the spec's alphabet in its order, over the texts of length 1 to `max_length` that end in that symbol, as the deep sweep's settlement units are cut without trigger letters (`sweep_units` in `engine/sweep-blood/sweep_request.blood`). A walk that takes no more texts than one symbol ends is one unit whole, since most of what its units took would be reading the spec and the table again."""
    alphabet = conform.spec_alphabet(spec)
    one_symbol = sum(len(alphabet) ** (length - 1) for length in range(1, max_length + 1))
    return tuple(
        WalkUnit(walk, symbol, None if families is None else tuple(families))
        for walk in walked
        for symbol in ((None,) if walk.texts <= one_symbol else alphabet)
    )


def run_units(
    spec: ResolvedSpec,
    units: Sequence[WalkUnit],
    *,
    max_length: int,
    width: int,
    memo_windows: int,
) -> tuple[dict[str, dict[str, int]], dict[str, int], list[tuple[Walk, str]]]:
    """Walk every unit, `width` at a time, each in a `replay-strings` call of its own over its walk's combination and the texts ending in its symbol, narrowed to its families when it has some, and return, by each walk's name, its counts summed over its units, its highest unit peak RSS (`kernel_exec.replay_strings`'s `on_peak`; a unit whose peak cannot be read adds none), and each disagreeing unit's walk with the disagreement it reported, in unit order. The calls are subprocesses, so the pool's threads only wait on them. Units are started as slots free up, only after every unit that finished in the same wait has been read and only while no unit has disagreed, so the first disagreement starts nothing after it, and the units already running finish. Any other failure is raised once the running units have finished."""
    answered = {unit.walk.name: {"texts": 0, "windows": 0, "skipped": 0} for unit in units}
    peaks: dict[str, int] = {}
    found: dict[int, str] = {}
    queue = iter(enumerate(units))
    running: dict[Future, int] = {}
    walked = 0

    def walk(unit: WalkUnit) -> tuple[dict[str, dict[str, int]], int | None]:
        held: list[int] = []
        counts = kernel_exec.replay_strings(
            spec,
            run_build.OUT_DIR,
            [unit.walk.config],
            max_length=max_length,
            families=None if unit.families is None else list(unit.families),
            threads=1,
            memo_windows=memo_windows,
            last=unit.last,
            every_set=unit.walk.every_set,
            on_peak=held.append,
        )
        return counts, max(held, default=None)

    with ThreadPoolExecutor(max_workers=width, thread_name_prefix="deep-replay") as pool:

        def submit_next() -> None:
            following = next(queue, None)
            if following is not None:
                slot, unit = following
                running[pool.submit(walk, unit)] = slot

        try:
            for _ in range(width):
                submit_next()
            while running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    slot = running.pop(future)
                    try:
                        counts, peak = future.result()
                    except kernel_exec.ReplayDisagreement as error:
                        found[slot] = str(error)
                        continue
                    walk_of = units[slot].walk
                    for key, value in counts[walk_of.config].items():
                        answered[walk_of.name][key] += value
                    if peak is not None:
                        peaks[walk_of.name] = max(peaks.get(walk_of.name, 0), peak)
                    walked += 1
                    console.progress(walked, len(units), "units")
                if not found:
                    for _ in finished:
                        submit_next()
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    return answered, peaks, [(units[slot].walk, found[slot]) for slot in sorted(found)]


def record_walk_peaks(peaks: dict[str, int], *, width: int) -> None:
    """Record what the walks held as one record of the `deep-replay-walk` pool (`cycle_timings.record_pool`), with one observation per walk (`walks`): the highest peak RSS among its units' kernel processes. Each unit is one walk in a process of its own, so each reading is one walk's whole cost, the figure DEEP_REPLAY_PEAK_BYTES estimates. `main` asks for it only for a walk at `DEEP_REPLAY_MEMO_WINDOWS`, because the constant estimates no other ceiling."""
    record_pool(
        POOL_UNIT,
        width=width,
        worker_peaks=peaks,
        controller_peak_bytes=peak_rss.peak_rss_self_bytes(),
    )


def replay_memo_windows() -> int:
    """Return the most windows each unit's walk holds memoized before it releases its memos: `AMS_DEEP_REPLAY_MEMO_WINDOWS` when it is set, else `DEEP_REPLAY_MEMO_WINDOWS`. A set value must be a bare decimal count of at least one; anything else raises. The ceiling is in windows because a byte limit would trigger at a different point on each machine, and the window count the walk prints (which counts settles once a release happens) would then depend on the machine instead of the runes."""
    stated = os.environ.get("AMS_DEEP_REPLAY_MEMO_WINDOWS")
    if stated is None:
        return DEEP_REPLAY_MEMO_WINDOWS
    if re.fullmatch(r"[0-9]+", stated) is None or int(stated) < 1:
        raise RuntimeError(
            f"AMS_DEEP_REPLAY_MEMO_WINDOWS={stated!r} is not a memo ceiling: it takes a bare decimal count of windows, at least one"
        )
    return int(stated)


def with_readers(spec, moved: set[str]) -> list[str]:
    """Return the sorted runes whose texts a change to `moved` can settle otherwise: those runes, and every rune whose records read one of them (`spec_load.rune_closure`)."""
    readers = {name for name, reads in spec_load.rune_closure(spec).items() if reads & moved}
    return sorted(readers | (moved & spec.runes.keys()))


def families_to_walk(spec, record: dict | None, runes: dict[str, str]) -> list[str]:
    """Return the sorted runes whose texts this walk covers: every rune whose current digest differs from the record's, plus every rune whose records read one of those (`with_readers`). Empty when nothing changed."""
    moved = set(deep_replay_moved(record, runes))
    return with_readers(spec, moved) if moved else []


def withdraw_walked(record: dict | None, families: list[str] | None, path: Path) -> None:
    """Withdraw what the green record at `path` claims for the texts a red walk covered: delete the record after a full replay (`families` None), and rewrite it without the walked runes' digests after a family walk. The record's maximum length, structure stamp, imported windows and claims for runes the walk did not cover stay."""
    if record is None:
        return
    max_length = recorded_max_length(record)
    if families is None or not isinstance(record.get("files"), dict) or not isinstance(max_length, int):
        path.unlink(missing_ok=True)
        return
    kept = {name: digest for name, digest in record["files"].items() if name not in families}
    if kept != record["files"]:
        record_deep_replay_green(
            {}, max_length, record.get("structure"), carry=kept, path=path, imports=record.get("imports")
        )


@dataclass(frozen=True)
class Half:
    """The walks one green record covers: the settlement configurations' over their own tables, or every combination's over the table `every-set`."""

    name: str
    green: Path
    walks: tuple[Walk, ...]


def halves(spec: ResolvedSpec, max_length: int) -> tuple[Half, ...]:
    """Return the replay's walks (`walks`) by the record that covers them (`artifact_cycle.deep_replay_green_path`). Each half keeps a record of its own, because a deep sweep vouches only for the table the font's rules come from (`deep_sweep.refresh_deep_replay`), so one can be current while the other is due."""
    taken = walks(spec, max_length)
    own = tuple(walk for walk in taken if not walk.every_set)
    shipped = tuple(walk for walk in taken if walk.every_set)
    found = (Half("each configuration's own table", cycle_paths.DEEP_REPLAY_GREEN, own),)
    if shipped:
        name = f"the table that ships, {every_set.TABLE}, under every combination of the stylistic sets"
        found += (Half(name, cycle_paths.DEEP_REPLAY_EVERY_SET_GREEN, shipped),)
    return found


def families_due(
    spec: ResolvedSpec,
    record: dict | None,
    *,
    max_length: int,
    runes: dict[str, str],
    structure: str,
    imports: str | None,
) -> tuple[list[str] | None, str]:
    """Return what a walk without `--families` or `--all` covers of a half whose green record is `record`, and the sentence that says why: None for every text, the moved runes' families and their readers', or an empty list when nothing moved."""
    if record is None:
        return None, "there is no record to cut a delta against, so this walk covers every text"
    recorded = recorded_max_length(record)
    if not isinstance(recorded, int) or recorded < max_length:
        held = f"maximum length {recorded}" if isinstance(recorded, int) else "no maximum length"
        return None, f"the record holds {held}, so raising it to {max_length} walks every text"
    if record.get("imports") != imports:
        return (
            None,
            "the windows the tables import from one another moved since the last walk, so this walk covers every text",
        )
    if record.get("structure") != structure:
        return (
            None,
            "the kernel, the semantics tokens, the cross-rune structure or the capability features moved since the last walk, so this walk covers every text",
        )
    families = families_to_walk(spec, record, runes)
    return families, "" if families else f"nothing moved since the last walk at maximum length {recorded}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Walk the texts naming the runes that moved to one letter past the per-edit sweep's maximum length, holding the tables to the engine, and record the walk."
    )
    parser.add_argument(
        "--max-length",
        type=int,
        default=DEEP_REPLAY_MAX_LENGTH_DEFAULT,
        help=f"walk length (default {DEEP_REPLAY_MAX_LENGTH_DEFAULT}); anything at or below the build's own {CONFORM_MAX_LENGTH_DEFAULT} is refused, since every build already walks that depth. Without --families or --all, a walk covers every text when there is no record, since there is no last walk to cut a delta against, or when its length is past the record's maximum length, since only that raises the record's depth",
    )
    parser.add_argument(
        "--families",
        help="comma-separated rune names to walk, with the runes whose records read them, instead of the ones the record says moved",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="walk every text rather than the moved runes' texts, at any --max-length (a walk without it does so only when there is no record, when the record holds no maximum length or a shorter one than this walk's, or when the tables' imported windows or the structure stamp moved since the last walk); a run of minutes on the live alphabet",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=None,
        help="how many units, each one configuration over the texts ending in one symbol, walk at once (default: what this machine's memory fits, capped at its cores; AMS_DEEP_REPLAY_THREADS to state one)",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print whether the deep replay is current or due and exit, walking nothing (exit 0 when current)",
    )
    args = parser.parse_args(argv)

    if args.status:
        status, note = deep_replay_status(ROOT, args.max_length)
        print(f"deep replay: {status} — {note}")
        return 0 if status == "current" else 1

    if args.max_length <= CONFORM_MAX_LENGTH_DEFAULT:
        raise SystemExit(
            f"--max-length {args.max_length} is no deeper than the build's own replay at {CONFORM_MAX_LENGTH_DEFAULT}; every build already walks that depth"
        )
    if not tables_stamped():
        raise SystemExit(STALE_TABLES)
    spec = load_default_spec()
    runes = fingerprint.rune_digests(ROOT)
    structure = deep_replay_structure_stamp(ROOT, spec)
    imports = tables_imports_digest(ROOT)
    if not tables_stamped():
        raise SystemExit(STALE_TABLES)
    stated: list[str] | None = None
    if args.families and not args.all:
        named = {name.strip() for name in args.families.split(",") if name.strip()}
        unknown = sorted(name for name in named if name not in spec.runes)
        if unknown:
            raise SystemExit(f"--families names runes this spec does not model: {', '.join(unknown)}")
        # The record will call the named runes current, so no later walk's delta reaches the runes that read them; this walk covers those too.
        stated = with_readers(spec, named)
    found = halves(spec, args.max_length)

    def told(half: Half) -> str:
        return f"deep replay, {half.name}" if len(found) > 1 else "deep replay"

    due: list[tuple[Half, dict | None, list[str] | None]] = []
    for half in found:
        record = read_green_record(half.green)
        families, why = stated, ""
        if not args.all and not args.families:
            families, why = families_due(
                spec, record, max_length=args.max_length, runes=runes, structure=structure, imports=imports
            )
        if why:
            print(f"{told(half)}: {why}", flush=True)
        if families is None or families:
            due.append((half, record, families))
    if not due:
        return 0
    units = tuple(
        unit
        for half, _record, families in due
        for unit in walk_units(spec, half.walks, args.max_length, families)
    )
    width = min(max(1, args.threads) if args.threads is not None else replay_threads(), len(units))
    memo_windows = replay_memo_windows()
    covered_texts = [
        ("every text" if families is None else f"{len(families)} families ({', '.join(families)})")
        + (f" held to {half.name}" if len(found) > 1 else "")
        for half, _record, families in due
    ]
    print(
        f"deep replay: maximum length {args.max_length} over {" and ".join(covered_texts)}, in {len(units)} units of one configuration and one last symbol, {width} at a time, at most {memo_windows} windows memoized per walk",
        flush=True,
    )
    started = time.perf_counter()
    kernel_exec.ensure_built()
    answered, peaks, disagreements = run_units(
        spec,
        units,
        max_length=args.max_length,
        width=width,
        memo_windows=memo_windows,
    )
    if disagreements:
        failures = [
            f"the tables disagree with the engine at maximum length {args.max_length}: {error}"
            for _walk, error in disagreements
        ]
        for failure in failures:
            print(f"deep replay: {failure}", file=sys.stderr)
        record_check(
            CheckResult(check=CHECK, outcome="red", status="FAILED", failures=failures, failed_ids=[]),
            argv=list(argv) if argv is not None else sys.argv[1:],
            elapsed_s=time.perf_counter() - started,
            peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
        )
        wrong = {walk for walk, _error in disagreements}
        for half, record, families in due:
            if wrong.intersection(half.walks):
                withdraw_walked(record, families, half.green)
        return 1
    elapsed = time.perf_counter() - started
    print(f"[t] {CHECK} {elapsed:.1f}s", flush=True)
    every = every_text(spec, args.max_length)
    walked = [(walk, families) for half, _record, families in due for walk in half.walks]
    for walk, families in walked:
        counts = answered[walk.name]
        if counts["texts"] + counts["skipped"] != every or (
            families is None and counts["texts"] != walk.texts
        ):
            raise RuntimeError(
                f"deep replay[{walk.name}]: its units walked {counts['texts']} texts and skipped {counts['skipped']}, not every one of the {walk.texts} texts it takes of the {every} texts of its lengths"
            )
    record_check(
        CheckResult(check=CHECK, outcome="green", status="green", failures=[], failed_ids=[]),
        argv=list(argv) if argv is not None else sys.argv[1:],
        elapsed_s=elapsed,
        peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
    )
    if memo_windows == DEEP_REPLAY_MEMO_WINDOWS and peaks:
        record_walk_peaks(peaks, width=width)
    for walk, _families in walked:
        counts = answered[walk.name]
        print(
            f"deep replay[{walk.name}]: {counts['texts']} texts, {counts['windows']} window settles, {counts['skipped']} skipped"
        )
    if fingerprint.rune_digests(ROOT) != runes:
        print("deep replay: green, but the runes changed while it ran — green not recorded", flush=True)
        return 0
    for half, _record, families in due:
        covered = (
            dict(runes) if families is None else {name: runes[name] for name in families if name in runes}
        )
        recorded = record_deep_replay_green(
            covered, args.max_length, structure, carry=runes, path=half.green, imports=imports
        )
        store = half.green.name
        if recorded > args.max_length:
            note = f"{store} keeps maximum length {recorded} from an earlier walk over the same runes"
        elif recorded < args.max_length:
            note = f"{store} stays at maximum length {recorded}, the depth the runes this walk did not cover were walked to"
        else:
            note = f"recorded in {store}"
        print(f"{told(half)}: green at maximum length {args.max_length} — {note}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
