"""The accept's sweep (doc/review-design.md §2.3), which `make review-accept` runs before it takes the snapshot, so no settlement change enters the accepted snapshot unless a text in the Queue shows it.

The corpus build (`engine.review.build`) finds a letter's changes by shaping the certificates of its rules and every text that holds it with at most `diff_units.SWEEP_CONTEXT` letters of context around it, so a change that only a longer context shows can be missed. The sweep closes that gap in two steps. The window diff (`engine/review/window_diff.py`) compares the accepted snapshot's windows rows with the new build's under each configuration whose rules changed (`diff_units.changed_letters`, the letters the corpus build finds units for), one configuration a process (`run_diffs`, `diff_width`); it finds every window whose outcome changed, whatever the length of the text that reaches it, and makes witness texts for each cell change. Then, for each such configuration and each letter whose rules changed there, one task (`Task`, `diff_units.sweep_finds`) shapes the letter's corpus-build candidates and its witnesses in both fonts, and the merge keeps only what no candidate of the corpus build shows (`diff_units.merge_sweep_finds`). The tasks run in a spawn pool, one task per process, `sweep_width` of them at once. A cell change the diff found that neither a candidate nor a witness shows is unwitnessed (`unwitnessed`): the record lists it and the accept prints it with the window that makes it.

`ensure` writes what the sweep found to its record (`engine/review/sweep_record.py`), keyed by the inputs it swept, and a record whose key is the current inputs' answers for them, so no sweep runs again until an input moves. `refusal` is the accept's refusal while the record holds finds that the served corpus was not built with; the next corpus build reads the record, and the units its texts show are ordinary units of the corpus.
"""

from __future__ import annotations

import multiprocessing
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from pathlib import Path

from engine.pipeline import fingerprint
from engine.pipeline.labels import spec_alphabet
from engine.review import build, diff_units, snapshot, sweep_record, tablediff, window_diff
from engine.tools import memory_budget, peak_rss

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
# The peak footprint of one task (`run_task`), the divisor of the sweep's width (`sweep_width`): a spawn process that imports the review build, opens both fonts (`diff_units.Fonts`: a HarfBuzz shaper and a glyph set for each, and the ink comparator and junction classifiers the build's `Fonts` makes beside them), and shapes one letter's certificates, sweep texts and witnesses under one configuration, the sweep texts made one at a time from `diff_units.sweep_layers` and never held as a list, keeping only the cell changes and texts it finds, so what it holds is the fonts and does not grow with the alphabet or the edit. The accept's sweep of the ·Gay ~b~ ·Ooze edit against a snapshot taken before it, 41 tasks of 306,478 texts in all, read 0.066 GB peak footprint at most (the record's `cost.peak_task_bytes`) on the 18-core M5 Pro 48 GiB MacBook Pro (`doc/fleet.md`), in Low Power Mode, on 2026-11-30; plus a quarter, rounded up to the next tenth of a gigabyte, 0.1. No pool books anything beside it: the accept refuses while a pass holds the pass lock, and holds the lock while the pool runs, so no gate's pool runs at the same time and a pass that starts meanwhile waits for it. No job-costs row checks it, since the accept writes no pool record; each record's `cost.peak_task_bytes` is the reading to re-measure it from.
SWEEP_TASK_BYTES = 100_000_000
# The peak footprint of one window diff (`window_diff.run_config`), the divisor of the diff's width (`diff_width`): a spawn process that streams two windows outputs of one configuration a group of rows at a time and holds the witness graph, at most a few million (left, input, right1, outcome) edges packed one integer each, the deep classes of both heads, and every changed window as six label ids. The same sweep's six diffs, about 35 million rows a side each and 98,825 changed windows in 89 cell changes in all, read 0.19 GB peak footprint at most (the record's `cost.peak_diff_bytes`), on the same machine and day. A changed window costs about 0.1 KB as ids, so an edit that changes three million windows of a configuration, a tenth of it, adds about 0.3 GB; the constant is the reading plus that, rounded up to the next tenth of a gigabyte. The accept holds the pass lock while the diffs run, as it does for the tasks, so nothing is booked beside it; each record's `cost.peak_diff_bytes` is the reading to re-measure it from.
WINDOW_DIFF_BYTES = 500_000_000


class SweepError(RuntimeError):
    """A sweep that cannot run: the snapshot it compares with does not read, or a windows output the diff streams does not."""


@dataclass(frozen=True)
class Task:
    """One task of the sweep: the two fonts' paths (the snapshot's, then the new build's), the configuration, the letter's rune and spelling, the spellings of every letter whose rules changed under the configuration, the letter's certificate texts from both tables, the window diff's witnesses for the letter's cell changes, the alphabet, and the corpus build's context (`diff_units.sweep_finds`)."""

    before: str
    after: str
    config: str
    rune: str
    word: str
    words: tuple[str, ...]
    certificates: tuple[str, ...]
    witnesses: tuple[str, ...]
    alphabet: tuple[str, ...]
    ordinary_context: int

    @property
    def texts(self) -> int:
        """How many texts the task shapes at most: its certificates, its sweep texts (`diff_units.sweep_size`) and its witnesses."""
        return (
            len(self.certificates)
            + diff_units.sweep_size(len(self.alphabet), self.ordinary_context)
            + len(self.witnesses)
        )


@dataclass(frozen=True)
class Plan:
    """The sweep's work for one build against one snapshot: the tasks, and the window diff of each configuration whose rules changed, by configuration."""

    tasks: list[Task] = field(default_factory=list)
    diffs: dict[str, window_diff.ConfigDiff] = field(default_factory=dict)


def load_spec(repo_root: Path = REPO_ROOT):
    return build.load_quiet_spec(repo_root)


def diff_width(configs: int, *, total_bytes: int | None = None) -> tuple[int, str]:
    """How many window diffs run at once, and the arithmetic as a clause: the machine's memory less the reserve, divided by `WINDOW_DIFF_BYTES`, capped at the usable cores and the configuration count (`memory_budget.how_many_fit`). Nothing else is subtracted, for the reason `sweep_width` gives."""
    cap = min(memory_budget.usable_cores(), max(configs, 1))
    width = memory_budget.how_many_fit(WINDOW_DIFF_BYTES, cap=cap, total_bytes=total_bytes)
    return width, memory_budget.describe_fit(WINDOW_DIFF_BYTES, cap=cap, total_bytes=total_bytes)


def run_diffs(
    accepted: snapshot.Snapshot, tables: Path, configs: Sequence[str]
) -> dict[str, window_diff.ConfigDiff]:
    """Diff each configuration of `configs`, the snapshot's windows rows against the build's in `tables` (`window_diff.run_config`), in a spawn pool `diff_width` wide, one diff a process (`max_tasks_per_child=1`), so a diff's peak is its own. Raises `SweepError` for a windows output that does not read."""
    if not configs:
        return {}
    width, _fit = diff_width(len(configs))
    pool = ProcessPoolExecutor(
        max_workers=width, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1
    )
    try:
        futures = {
            config: pool.submit(window_diff.run_config, (str(accepted.windows), str(tables), config))
            for config in configs
        }
        try:
            return {config: future.result() for config, future in futures.items()}
        except (OSError, ValueError) as error:
            raise SweepError(f"the window diff cannot read a windows output: {error}") from None
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def plan(
    accepted: snapshot.Snapshot,
    tables: Path,
    *,
    spec=None,
    repo_root: Path = REPO_ROOT,
    ordinary_context: int = diff_units.SWEEP_CONTEXT,
    diff: Callable[
        [snapshot.Snapshot, Path, Sequence[str]], Mapping[str, window_diff.ConfigDiff]
    ] = run_diffs,
    say: Callable[[str], None] = lambda _line: None,
) -> Plan:
    """The sweep's work for the build in `tables` against `accepted`: the window diff (`diff`, `run_diffs`) of each configuration where some letter's rules changed and spell out, from the same row diff the corpus build reads (`build.config_diffs`), and then one task for each such configuration and letter, in configuration order, then by rune, each with the witnesses the diff made for the letter's cell changes, spelled over the spec (`window_diff.spell`). A plan with no task when no letter's rules changed. The spec is loaded from `repo_root` only when some configuration's rows changed; `say` hears the diff's line before it runs."""
    loaded = [spec]

    def spec_of():
        if loaded[0] is None:
            loaded[0] = load_spec(repo_root)
        return loaded[0]

    changed: dict[str, tuple[dict[str, str], dict[str, set[str]]]] = {}
    for found in build.config_diffs(accepted, Path(tables), spec_of):
        letters, _provenance = diff_units.changed_letters(found.settlement)
        words = {
            rune: "".join(map(chr, values))
            for rune in letters
            if (values := diff_units.spelling(spec_of(), rune)) is not None
        }
        if words:
            changed[found.config] = (
                words,
                diff_units.rune_certificates(words, found.old_certificates, found.new_certificates),
            )
        del found
    if not changed:
        return Plan()
    width, fit = diff_width(len(changed))
    say(
        f"accept sweep: diffing the windows rows of {len(changed)} configuration{'' if len(changed) == 1 else 's'} "
        f"against the snapshot's, {width} at once: {fit}"
    )
    diffs = dict(diff(accepted, Path(tables), list(changed)))
    font = Path(tables) / snapshot.FONT_NAME
    alphabet = tuple(spec_alphabet(spec_of()))
    tasks: list[Task] = []
    for config, (words, certificates) in changed.items():
        witnesses: dict[str, set[str]] = {}
        for cell in diffs[config].cells:
            for labels in cell.witnesses:
                text = window_diff.spell(spec_of(), labels)
                if text is not None:
                    witnesses.setdefault(diff_units.base_label(cell.input), set()).add(text)
        spelled = tuple(sorted(set(words.values())))
        for rune in sorted(words):
            tasks.append(
                Task(
                    str(accepted.font),
                    str(font),
                    config,
                    rune,
                    words[rune],
                    spelled,
                    tuple(sorted(certificates.get(rune, ()), key=lambda text: (len(text), text))),
                    tuple(sorted(witnesses.get(rune, ()), key=lambda text: (len(text), text))),
                    alphabet,
                    ordinary_context,
                )
            )
    return Plan(tasks, diffs)


def sweep_width(tasks: int, *, total_bytes: int | None = None) -> tuple[int, str]:
    """How many tasks run at once, and the arithmetic as a clause: the machine's memory less the reserve, divided by `SWEEP_TASK_BYTES`, capped at the usable cores and the task count (`memory_budget.how_many_fit`). Nothing else is subtracted: the accept refuses while a pass holds the pass lock and holds it while the sweep runs, so no gate's pool runs beside it, and the accept's own process, which holds the spec and has diffed the tables by then, sits inside the reserve."""
    cap = min(memory_budget.usable_cores(), max(tasks, 1))
    width = memory_budget.how_many_fit(SWEEP_TASK_BYTES, cap=cap, total_bytes=total_bytes)
    return width, memory_budget.describe_fit(SWEEP_TASK_BYTES, cap=cap, total_bytes=total_bytes)


def run_task(task: Task) -> diff_units.SweepFinds:
    """Run one task in this process (`diff_units.sweep_finds` over both fonts), with the process's peak footprint, which is the task's own in a pool that runs one task a process."""
    fonts = diff_units.Fonts(Path(task.before), Path(task.after))
    found = diff_units.sweep_finds(
        fonts,
        task.config,
        task.rune,
        task.word,
        task.alphabet,
        words=task.words,
        certificates=task.certificates,
        witnesses=task.witnesses,
        ordinary_context=task.ordinary_context,
    )
    return replace(found, peak_bytes=peak_rss.peak_footprint_self_bytes())


def run_pool(tasks: Sequence[Task], width: int) -> list[diff_units.SweepFinds]:
    """Run `tasks` in a spawn pool of `width` processes, one task a process (`max_tasks_per_child=1`), so a task's peak is its own and nothing it held stays for the next; the results come back in the order the tasks finish, which the merge does not depend on."""
    pool = ProcessPoolExecutor(
        max_workers=width, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1
    )
    try:
        futures = [pool.submit(run_task, task) for task in tasks]
        return [future.result() for future in as_completed(futures)]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def unwitnessed(
    diffs: Mapping[str, window_diff.ConfigDiff], finds: Sequence[diff_units.SweepFinds]
) -> list[dict[str, str]]:
    """Each cell change a window diff found that no task shows under its configuration, neither among the corpus build's candidates (`seen`) nor among the witnesses (`cells`), as its configuration, its change as a row key names it, and the cheapest window that makes it, in configuration and then change order."""
    shown: dict[str, set[diff_units.CellChange]] = {}
    for found in finds:
        shown.setdefault(found.config, set()).update(found.seen, found.cells)
    missing: list[dict[str, str]] = []
    for config, found in diffs.items():
        for cell in found.cells:
            change = diff_units.CellChange(diff_units.base_label(cell.input), cell.old, cell.new)
            if change not in shown.get(config, ()):
                missing.append(
                    {
                        "config": config,
                        "change": f"settlement {change.rune}: {change.old} -> {change.new}",
                        "window": " ".join(cell.example),
                    }
                )
    return missing


@dataclass(frozen=True)
class Outcome:
    """What `ensure` found: the record's path, the record for the current inputs (None when there is none and no sweep ran, or nothing can be swept), and whether this call ran the sweep and wrote it."""

    path: Path
    record: dict | None
    swept: bool = False


def summary(record: Mapping | None) -> str:
    """What a record found, in a clause: the changes the corpus build's candidates do not show, and the cell changes no text shows."""
    found = sweep_record.changes(record)
    missing = sweep_record.unwitnessed(record)
    if not found:
        clause = "nothing the corpus build's candidates do not show"
    else:
        configs = sorted({entry["config"] for entry in (record or {}).get("changes") or ()})
        clause = (
            f"{len(found)} change{'' if len(found) == 1 else 's'} the corpus build's candidates do not show, "
            f"under {', '.join(configs)}"
        )
    if missing:
        clause += f", and {len(missing)} cell change{'' if len(missing) == 1 else 's'} no witness shows"
    return clause


def unwitnessed_lines(record: Mapping | None) -> list[str]:
    """One line for each cell change the record says no text shows: its configuration, the change and the window that makes it."""
    return [
        f"accept sweep: no text shows {entry.get('change')} under {entry.get('config')}, which the window {entry.get('window')} makes"
        for entry in sweep_record.unwitnessed(record)
    ]


def ensure(
    *,
    store: Path,
    tables: Path,
    home: Path,
    record_path: Path | None = None,
    run: bool = True,
    spec=None,
    repo_root: Path = REPO_ROOT,
    ordinary_context: int = diff_units.SWEEP_CONTEXT,
    diff: Callable[
        [snapshot.Snapshot, Path, Sequence[str]], Mapping[str, window_diff.ConfigDiff]
    ] = run_diffs,
    execute: Callable[[Sequence[Task], int], list[diff_units.SweepFinds]] = run_pool,
    say: Callable[[str], None] = print,
) -> Outcome:
    """Find the sweep's record for the current inputs: the current snapshot under `home`, the build in `tables`, the corpus build's context and the sweep's method (`sweep_record.METHOD`), at `record_path`, by default `var/review/accept-sweep.json` beside the store (`sweep_record.RECORD_RELATIVE`). When none is there and `run` is set, run the sweep (`plan`, its window diffs through `diff`, its tasks through `execute` at `sweep_width`, `diff_units.merge_sweep_finds`), printing what each step runs, at the end what it found and what it cost, and a line for each unwitnessed cell change (`unwitnessed_lines`), and write the record; with no letter whose rules changed it writes a record that found nothing and diffs and shapes nothing. Raises `SweepError` when the snapshot or a windows output does not read."""
    path = Path(record_path) if record_path is not None else Path(store).parent / sweep_record.RECORD_RELATIVE
    directory = snapshot.current(Path(home))
    if directory is None:
        say(f"accept sweep: no snapshot is current under {home}, so there is nothing to sweep against")
        return Outcome(path, None)
    try:
        accepted = snapshot.load(directory)
    except snapshot.SnapshotError as error:
        raise SweepError(str(error)) from None
    try:
        font_sha = fingerprint.file_sha256(Path(tables) / snapshot.FONT_NAME)
    except OSError:
        font_sha = None
    key = sweep_record.key_for(
        accepted.digest, snapshot.tables_stamp(Path(tables)), font_sha, ordinary_context
    )
    if key is None:
        say(f"accept sweep: {tables} holds no font or no tables of one stamp, so there is nothing to sweep")
        return Outcome(path, None)
    found = sweep_record.applicable(path, key)
    if found is not None or not run:
        if found is not None and run:
            say(
                f"accept sweep: {path} holds the sweep of these inputs, run at {found.get('ran_at')}; it found {summary(found)}"
            )
            for line in unwitnessed_lines(found):
                say(line)
        return Outcome(path, found)
    start = time.perf_counter()
    work = plan(
        accepted,
        Path(tables),
        spec=spec,
        repo_root=repo_root,
        ordinary_context=ordinary_context,
        diff=diff,
        say=say,
    )
    diff_seconds = time.perf_counter() - start
    tasks = work.tasks
    texts = sum(task.texts for task in tasks)
    width, fit = sweep_width(len(tasks))
    if tasks:
        windows = sum(found.windows for found in work.diffs.values())
        cells = sum(len(found.cells) for found in work.diffs.values())
        witnesses = sum(len(task.witnesses) for task in tasks)
        say(
            f"accept sweep: the window diff found {windows:,} changed window{'' if windows == 1 else 's'} in {cells} cell "
            f"change{'' if cells == 1 else 's'} in {diff_seconds:.0f}s; {len(tasks)} task{'' if len(tasks) == 1 else 's'}, "
            f"one per configuration and letter whose rules changed, shaping at most {texts:,} texts in both fonts, "
            f"{witnesses:,} of them witnesses; {width} at once: {fit}"
        )
        finds = execute(tasks, width)
    else:
        say(
            "accept sweep: no letter's rules changed since the accepted snapshot, so there is nothing to sweep"
        )
        finds = []
    merged = diff_units.merge_sweep_finds(finds)
    seconds = time.perf_counter() - start
    peak = max((found.peak_bytes for found in finds), default=0)
    peak_diff = max((found.peak_bytes for found in work.diffs.values()), default=0)
    record = sweep_record.write(
        path,
        key,
        ran_at=snapshot.utc_now(),
        cost={
            "configs": len(work.diffs),
            "windows": sum(found.windows for found in work.diffs.values()),
            "diff_seconds": round(diff_seconds, 1),
            "peak_diff_bytes": peak_diff,
            "tasks": len(tasks),
            "texts": sum(found.texts for found in finds),
            "width": width if tasks else 0,
            "seconds": round(seconds, 1),
            "peak_task_bytes": peak,
        },
        configs=tablediff.SETTLED_CONFIGS,
        finds={
            config: [(entry.text, entry.change) for entry in entries] for config, entries in merged.items()
        },
        unwitnessed=unwitnessed(work.diffs, finds),
    )
    say(
        f"accept sweep: found {summary(record)}, in {seconds:.0f}s"
        + (f", at most {peak_rss.format_gb(peak_diff)} GB a window diff" if peak_diff else "")
        + (f" and {peak_rss.format_gb(peak)} GB a task" if peak else "")
        + f"; recorded in {path}"
    )
    for line in unwitnessed_lines(record):
        say(line)
    return Outcome(path, record, swept=True)


def refusal(manifest: Mapping, outcome: Outcome | None) -> str | None:
    """The accept's refusal while the record for the current inputs holds finds that the corpus was not built with (its `accept_sweep` component is not the record's, `sweep_record.component`), or None."""
    record = outcome.record if outcome is not None else None
    if outcome is None or not sweep_record.has_finds(record):
        return None
    recorded = manifest.get("inputs_fingerprint")
    if isinstance(recorded, dict) and recorded.get("accept_sweep") == sweep_record.component(record):
        return None
    count = len(sweep_record.changes(record))
    return (
        f"the accept's sweep found {count} change{'' if count == 1 else 's'} that the Queue does not show "
        f"({outcome.path}); `make artifact-cycle` adds {'it' if count == 1 else 'them'} to the corpus for verdicts"
    )
