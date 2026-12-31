"""The cheap form of the deep sweep: the kernel's `replay-strings` walk at one letter past the per-edit sweep's maximum length, over the texts that name the runes whose content changed since the last recorded walk. Every per-edit gate walks at maximum length 4. At that length a text reaches a letter's third lookahead slot only behind a boundary on the left, and its fourth slot never, so a fault confined to the deep slots behind a letter on the left is invisible to all of them (the fault kit's row 04, `engine/perf/faults.yaml`). `make conform-deep` can see such a fault in a HarfBuzz sweep over every text. This tool sees it in minutes, because it settles only what an edit could have changed and shapes nothing.

It is not part of the per-edit path because of its cost. On the live alphabet, a walk over the texts that name one family costs each configuration several times what the build's own full replay at maximum length 4 costs (`make cycle-timings ARGS='--by-step'` reports every run under `replay-deep`, the check name this tool records itself under). Running it inside `run_build` would multiply every rune-edit build's replay time. The cycle instead reports whether it is due beside the deep sweep (`skip_keys.deep_replay_status`), and `make replay-deep` runs it. The window ceiling (`DEEP_REPLAY_MEMO_WINDOWS`) keeps a walk's memory flat as the corpus grows, apart from the settled records and labels, which are never released and grow with the number of distinct records.

The font's rules are the table `every-set`'s, and the replay holds that table to the engine under every combination of the stylistic sets (`walks`): no set over every text, and every other combination, the settlement configurations among them, over the texts in which each of its sets changes a letter, since any other text settles as it does under fewer sets.

The walk runs in units, as the deep sweep does (`walk_units`): each walk once per alphabet symbol, over the texts that end in that symbol, or in one unit when it takes few texts, each unit one `replay-strings` call of its own on one thread (`kernel_exec.replay_strings` with `last`). A `--families` walk narrows every unit to the texts naming those runes. Every window whose right slots reach a text's end names the unit's symbol, so a unit keeps that reuse within its memo, and only the windows a boundary cuts short before the text's end are settled again in each unit whose texts reach them. The units go to a pool of `replay_threads` at once, as many as the machine has cores, so the walk is not held to one core per combination, and each call of the kernel walks a fraction of a combination's texts, far inside its limit (`kernel_exec.replay_timeout`). Each walk's counts merge over its units, and before anything is recorded its texts and skipped texts must sum to every text of its lengths (`every_text`), and in a walk over every text its texts must be all the walk takes, so a lost or doubled unit cannot pass as a green. A disagreement in any unit stops the units not yet started; the units already running finish, and every disagreement they found is reported. The check line's peak is the largest unit's kernel process (`peak_rss.peak_rss_children_bytes`), not the sum of the units running at once, and its written figure is what the run wrote from the kernel's build check to the check line, this process and the children it reaped (`write_meter.Tally`).

The green record (`cycle_paths.DEEP_REPLAY_GREEN`), which a deep sweep refreshes too (`deep_sweep.refresh_deep_replay`), stores every rune's prose-insensitive digest, the maximum length it holds each walk at (`skip_keys.ReplayDepths`), and the deep replay's structure stamp (`skip_keys.deep_replay_structure_stamp`: the kernel, the cross-rune structure and the capability features). The walk reads the digests and the stamp between two checks that each find the table on disk built from the sources on disk (`deep_sweep.tables_stamped`), and refuses when either check fails. The checks show that match at two moments, not throughout, and after the second the walk builds the kernel from the sources on disk and reads the tables, so a source change that lands after the first check can leave the record naming other sources than the tables the walk read. Each unit reads the tables on disk, so the walk reads the table's head (`deep_sweep.table_head`) before its first check and again after its last unit, and records nothing when the two differ or either does not read, since a build that commits other tables in between hands later units those. When the head held, it records the walk at the digests it read at the start even if a rune changed on disk since, because the tables every unit read are then the ones built from the sources those digests describe and the spec it handed every unit was loaded from them; the status then reports the edited rune due. So the gap is left by a change that reaches later units without moving the head, such as one to the kernel, which each unit runs from the binary on disk, or by a rebuild followed by a revert and a rebuild before the walk ends, which leaves the head as it was. That gap errs toward due while the sources and tables on disk differ from what the record names, since the status compares the record with them and reports what moved. It errs toward current when they return to what the record names before the next status, as when the change is undone and the tables rebuilt: the status can then read current for tables no walk at that depth checked under the sources the record names. `skip_keys.record_deep_replay_green` decides the depths it holds after a walk or a deep sweep's refresh, and the green line names them when it holds a walk this run took at another depth than the run's. A deep sweep past `conform.COMBINED_MAX_LENGTH` takes the combinations other than the settlement configurations only to that length, so its refresh holds the settlement configurations at the sweep's depth and every other walk at that length. The next walk covers the runes whose digest changed since, closed under `spec_load.rune_closure` (every rune whose records read a changed rune's content), which the window locality rule permits while the whole-store half of the rule's key (`BuildStamps.replay` in `engine/build-blood/build_stamps.blood`) holds. The structure stamp hashes part of that half: the kernel, the capability features, and the cross-rune structure, which covers the rule's class-ranked exception: a rune joining or leaving a predicate class re-ranks every record that names the class, even in windows that name neither rune. It leaves out the rest of the program's code and the non-rune data files, so an edit there leaves the record current unless it moves a rune digest or something the stamp hashes; the build's own replay, keyed by all of it, checks such an edit at its own maximum length. So a walk without `--families` walks every text when the record's structure stamp differs from the current one, and says so before it starts. With no record at all a walk without `--families` or `--all` walks every text, since there is no last walk to cut a delta against. Otherwise it takes every text of each combination the record holds shallower than the walk's length or at no depth, whether or not a rune moved, because only a walk over every text of a combination raises the depth the record holds it at, takes the other combinations over the moved runes' texts, and takes none of them when nothing moved; it says so before it starts. A walk that finds a disagreement withdraws what the record claims for what it walked (`withdraw_walked`): the digests of the runes it took any combination over, so the status reports them due and the next bare walk covers them again, and the claim for each combination it took over every text, so the next bare walk takes that combination over every text again. After a walk over every text of every combination, however it was chosen, the record is gone and the status reports `never-run`.

Run as: uv run python -m engine.tools.deep_replay, or through `make replay-deep`. `--families` names the runes to walk instead of reading them from the record, at any depth; the walk adds the runes whose records read them, as the record's own delta does (`with_readers`). `--all` walks every text at any depth, which on the live alphabet takes minutes on the 18-core M5 Pro. `--threads` sets how many units walk at once.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import conform, fingerprint, kernel_exec, run_build, spec_load
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import load_default_spec
from engine.tools import ams_program, console, cycle_paths, peak_rss, write_meter
from engine.tools.cores import usable_cores
from engine.tools.cycle_timings import CheckResult, record_check
from engine.tools.deep_sweep import table_head, tables_stamped, targeted_configs
from engine.tools.green_record import read_green_record
from engine.tools.skip_keys import (
    CONFORM_MAX_LENGTH_DEFAULT,
    DEEP_REPLAY_MAX_LENGTH_DEFAULT,
    ReplayDepths,
    capped_labels,
    deep_replay_moved,
    deep_replay_status,
    deep_replay_structure_stamp,
    record_deep_replay_green,
    write_deep_replay_record,
)
from engine.tools.sweep_run_exec import texts_holding

# The most windows one walk holds memoized (the kernel's `--memo-windows`; `AMS_DEEP_REPLAY_MEMO_WINDOWS` overrides it), which bounds what one unit's kernel process holds. Before any text that could take the walk memo past it, the walk releases that memo and its engine's memos and continues. What a walk never releases, the settled records and their labels, grows with distinct records and not with windows settled. It is counted in windows, not bytes, so a release happens at the same point on every machine and the printed window count depends only on the rune set. The value is 7/8 of 2^22, the most entries a hash table of 2^22 buckets holds before it doubles, so a walk at the ceiling fills that table and never allocates the next, which a release's `clear()` would keep. The next table size would let a unit hold up to twice as much and save little: on the 18-core M5 Pro 48 GiB MacBook Pro, over a rune set at which one unit of a walk passes this ceiling, a walk at 7/8 of 2^23 settles 0.37% fewer windows and takes about 1% less time.
DEEP_REPLAY_MEMO_WINDOWS = 3_670_016

# The check name each walk records itself under in the cycle-timings journal (`engine.tools.cycle_timings.record_check`), where `make cycle-timings ARGS='--by-step'` reports it. No cycle runs this tool, so it records its own line.
CHECK = "replay-deep"

STALE_TABLES = "the table is stale relative to the runes, data and code on disk — run `make artifact-cycle` (or a bare build) first, so the walk never holds a table the sources have outgrown"


def replay_threads() -> int:
    """Return how many units walk at once: `AMS_DEEP_REPLAY_THREADS` when it is set, else the usable cores, since each unit is one kernel process walking on one thread. A stated width is floored at one and not capped here, as in `kernel_exec.kernel_threads_default`, and a value that is not a bare count raises; `main` caps either at the unit count. A unit holds more under a higher ceiling set through `AMS_DEEP_REPLAY_MEMO_WINDOWS`, which does not narrow the width; set `AMS_DEEP_REPLAY_THREADS` with it."""
    stated = os.environ.get("AMS_DEEP_REPLAY_THREADS")
    if stated is not None:
        try:
            return max(1, int(stated))
        except ValueError:
            raise RuntimeError(
                f"AMS_DEEP_REPLAY_THREADS={stated!r} is not a width: it takes a bare decimal count of units to walk at once"
            ) from None
    return usable_cores()


@dataclass(frozen=True)
class Walk:
    """One combination of the stylistic sets the table is held to (`walks`), and how many texts a walk over every text takes."""

    config: str
    texts: int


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
    """Return the combinations the replay holds the table to: every combination of the sets (`deep_sweep.targeted_configs`), no set and the settlement configurations among them, each over the texts that hold a letter of each of its sets' groups (`conform.combined_groups`), since any other text settles as it does under fewer sets, so `default`, with no set, walks every text. A combination with a set that renames no rune of the spec, as a narrowed alphabet can have, is left out: the kernel refuses to walk it, and the combination without that set covers its texts. The ss10 overlay and the cosmetic configurations settle nothing of their own to replay."""
    alphabet = conform.spec_alphabet(spec)
    found = []
    for config in targeted_configs(spec):
        if not all(conform.renamed_runes(spec, feature) for feature in conform.features_for_config(config)):
            continue
        groups = [conform.trigger_letters(spec, runes) for runes in conform.combined_groups(spec, config)]
        texts = sum(texts_holding(alphabet, groups, length) for length in range(1, max_length + 1))
        found.append(Walk(config, texts))
    return tuple(found)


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
) -> tuple[dict[str, dict[str, int]], list[tuple[Walk, str]]]:
    """Walk every unit, `width` at a time, each in a `replay-strings` call of its own over its walk's combination and the texts ending in its symbol, narrowed to its families when it has some, and return, by each walk's combination, its counts summed over its units, and each disagreeing unit's walk with the disagreement it reported, in unit order. The calls are subprocesses, so the pool's threads only wait on them. Units are started as slots free up, only after every unit that finished in the same wait has been read and only while no unit has disagreed, so the first disagreement starts nothing after it, and the units already running finish. Any other failure is raised once the running units have finished."""
    answered = {unit.walk.config: {"texts": 0, "windows": 0, "skipped": 0} for unit in units}
    found: dict[int, str] = {}
    queue = iter(enumerate(units))
    running: dict[Future, int] = {}
    walked = 0

    def walk(unit: WalkUnit) -> dict[str, dict[str, int]]:
        return kernel_exec.replay_strings(
            spec,
            run_build.OUT_DIR,
            [unit.walk.config],
            max_length=max_length,
            families=None if unit.families is None else list(unit.families),
            threads=1,
            memo_windows=memo_windows,
            last=unit.last,
        )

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
                        counts = future.result()
                    except kernel_exec.ReplayDisagreement as error:
                        found[slot] = str(error)
                        continue
                    config = units[slot].walk.config
                    for key, value in counts[config].items():
                        answered[config][key] += value
                    walked += 1
                    console.progress(walked, len(units), "units")
                if not found:
                    for _ in finished:
                        submit_next()
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
    return answered, [(units[slot].walk, found[slot]) for slot in sorted(found)]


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


# What a run of the replay covers in each walk, by the walk's combination: None for every text, the families it is narrowed to, or an empty list for a walk it does not take.
Plan = Mapping[str, list[str] | None]


def withdraw_walked(record: dict | None, plan: Plan, path: Path) -> None:
    """Withdraw what the green record at `path` claims for the texts a red walk covered, by `plan`: delete the record after a walk over every text of every walk, and otherwise rewrite it with no claim for each walk it took over every text and without the digests of the runes it took any walk over. The record's structure stamp, and its claims for the other walks and the runes no walk covered, stay."""
    if record is None:
        return
    depths = ReplayDepths.of_record(record)
    if (
        all(families is None for families in plan.values())
        or not isinstance(record.get("files"), dict)
        or not depths.claims()
    ):
        path.unlink(missing_ok=True)
        return
    every = [config for config, families in plan.items() if families is None]
    walked = {name for families in plan.values() if families for name in families}
    kept = {name: digest for name, digest in record["files"].items() if name not in walked}
    if kept != record["files"] or every:
        write_deep_replay_record(path, kept, depths.without(every), record.get("structure"))


def families_due(
    spec: ResolvedSpec,
    record: dict | None,
    *,
    max_length: int,
    runes: dict[str, str],
    structure: str,
    configs: Sequence[str],
) -> tuple[dict[str, list[str] | None], str]:
    """Return what a walk without `--families` or `--all` covers in each walk of `configs` when the green record is `record`, and the sentence that says why: every text of every walk when there is no record or the structure stamp moved, every text of each walk the record holds shallower than `max_length` or at no depth (`ReplayDepths`), and in the others the moved runes' families and their readers', or an empty list when nothing moved."""
    every: dict[str, list[str] | None] = dict.fromkeys(configs)
    if record is None:
        return every, "there is no record to cut a delta against, so this walk covers every text"
    depths = ReplayDepths.of_record(record)
    held = depths.describe()
    shallow = depths.short_of(configs, max_length)
    if len(shallow) == len(configs):
        return every, f"the record holds {held}, so raising it to {max_length} walks every text"
    if record.get("structure") != structure:
        return (
            every,
            "the kernel, the cross-rune structure or the capability features moved since the last walk, so this walk covers every text",
        )
    families = families_to_walk(spec, record, runes)
    plan = {config: None if config in shallow else families for config in configs}
    if shallow:
        return (
            plan,
            f"the record holds {held}, so raising {capped_labels(shallow)} to {max_length} walks every text of those",
        )
    return plan, "" if families else f"nothing moved since the last walk at {held}"


def covered_line(plan: Plan, taken: Sequence[Walk]) -> str:
    """Return what the walks of `taken` cover by `plan`, for the walk's opening line: every text, the families of each narrowed walk, or every text of the walks that take it, beside the families the others take."""
    every = [walk.config for walk in taken if plan[walk.config] is None]
    narrowed = {tuple(families) for walk in taken if (families := plan[walk.config])}
    named = ", ".join(f"{len(families)} families ({', '.join(families)})" for families in sorted(narrowed))
    if len(every) == len(plan):
        return "every text"
    if not every:
        return named
    if not narrowed:
        return f"every text of {capped_labels(every)}"
    return f"every text of {capped_labels(every)} and {named} in the others"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Walk the texts naming the runes that moved to one letter past the per-edit sweep's maximum length, holding the table to the engine, and record the walk."
    )
    parser.add_argument(
        "--max-length",
        type=int,
        default=DEEP_REPLAY_MAX_LENGTH_DEFAULT,
        help=f"walk length (default {DEEP_REPLAY_MAX_LENGTH_DEFAULT}); anything at or below the build's own {CONFORM_MAX_LENGTH_DEFAULT} is refused, since every build already walks that depth. Without --families or --all, a walk covers every text when there is no record, since there is no last walk to cut a delta against, and every text of each combination the record holds at a shorter maximum length or at none, since only that raises the depth the record holds it at",
    )
    parser.add_argument(
        "--families",
        help="comma-separated rune names to walk, with the runes whose records read them, instead of the ones the record says moved",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="walk every text rather than the moved runes' texts, at any --max-length (a walk without it does so only when there is no record or the structure stamp moved since the last walk, and takes every text of a combination only when the record holds it at no maximum length or a shorter one than this walk's); a run of minutes on the live alphabet",
    )
    parser.add_argument(
        "--threads",
        type=int,
        default=None,
        help="how many units, each one combination over the texts ending in one symbol, walk at once (default: this machine's cores; AMS_DEEP_REPLAY_THREADS to state one)",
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
    head = table_head()
    if not tables_stamped():
        raise SystemExit(STALE_TABLES)
    spec = load_default_spec()
    runes = fingerprint.rune_digests(ROOT)
    structure = deep_replay_structure_stamp(ROOT, spec)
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
    green = cycle_paths.DEEP_REPLAY_GREEN
    record = read_green_record(green)
    combinations = walks(spec, args.max_length)
    plan: dict[str, list[str] | None] = {walk.config: stated for walk in combinations}
    why = ""
    if not args.all and not args.families:
        plan, why = families_due(
            spec,
            record,
            max_length=args.max_length,
            runes=runes,
            structure=structure,
            configs=[walk.config for walk in combinations],
        )
    if why:
        print(f"deep replay: {why}", flush=True)
    taken = [walk for walk in combinations if plan[walk.config] != []]
    if not taken:
        return 0
    units = tuple(
        unit for walk in taken for unit in walk_units(spec, [walk], args.max_length, plan[walk.config])
    )
    width = min(max(1, args.threads) if args.threads is not None else replay_threads(), len(units))
    memo_windows = replay_memo_windows()
    print(
        f"deep replay: maximum length {args.max_length} over {covered_line(plan, taken)}, in {len(units)} units of one combination and one last symbol, {width} at a time, at most {memo_windows} windows memoized per walk",
        flush=True,
    )
    started = time.perf_counter()
    tally = write_meter.Tally()
    ams_program.ensure_current()
    answered, disagreements = run_units(
        spec,
        units,
        max_length=args.max_length,
        width=width,
        memo_windows=memo_windows,
    )
    if disagreements:
        failures = [
            f"the table disagrees with the engine at maximum length {args.max_length}: {error}"
            for _walk, error in disagreements
        ]
        for failure in failures:
            print(f"deep replay: {failure}", file=sys.stderr)
        record_check(
            CheckResult(check=CHECK, outcome="red", status="FAILED", failures=failures, failed_ids=[]),
            argv=list(argv) if argv is not None else sys.argv[1:],
            elapsed_s=time.perf_counter() - started,
            peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
            written=tally.figure(),
        )
        withdraw_walked(record, plan, green)
        return 1
    elapsed = time.perf_counter() - started
    print(f"[t] {CHECK} {elapsed:.1f}s", flush=True)
    every = every_text(spec, args.max_length)
    for walk in taken:
        counts = answered[walk.config]
        if counts["texts"] + counts["skipped"] != every or (
            plan[walk.config] is None and counts["texts"] != walk.texts
        ):
            raise RuntimeError(
                f"deep replay[{walk.config}]: its units walked {counts['texts']} texts and skipped {counts['skipped']}, not every one of the {walk.texts} texts it takes of the {every} texts of its lengths"
            )
    record_check(
        CheckResult(check=CHECK, outcome="green", status="green", failures=[], failed_ids=[]),
        argv=list(argv) if argv is not None else sys.argv[1:],
        elapsed_s=elapsed,
        peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
        written=tally.figure(),
    )
    for walk in taken:
        counts = answered[walk.config]
        print(
            f"deep replay[{walk.config}]: {counts['texts']} texts, {counts['windows']} window settles, {counts['skipped']} skipped"
        )
    if head is None or table_head() != head:
        print(
            f"deep replay: green, but the table under {run_build.OUT_DIR} changed or did not read while it ran — green not recorded",
            flush=True,
        )
        return 0
    narrowed = {name for walk in taken for name in plan[walk.config] or ()}
    walked = (
        dict(runes)
        if any(plan[walk.config] is None for walk in taken)
        else {name: runes[name] for name in sorted(narrowed) if name in runes}
    )
    covered = {config: families for config, families in plan.items() if families is not None}
    recorded = record_deep_replay_green(
        walked, args.max_length, structure, carry=runes, path=green, covered=covered
    )
    reached = [recorded.of(walk.config) for walk in taken]
    if any(depth is None or depth < args.max_length for depth in reached):
        note = f"{green.name} stays at {recorded.describe()}, the depth the runes this walk did not cover were walked to"
    elif any(depth is not None and depth > args.max_length for depth in reached):
        note = f"{green.name} keeps {recorded.describe()} from an earlier walk over the same runes"
    else:
        note = f"recorded in {green.name}"
    print(f"deep replay: green at maximum length {args.max_length} — {note}", flush=True)
    return 0


if __name__ == "__main__":
    from engine.tools.command_line import end_with

    end_with(main)
