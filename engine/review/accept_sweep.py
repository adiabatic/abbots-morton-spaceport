"""The accept's sweep, which `make review-accept` runs before it takes the snapshot, so no settlement change enters the accepted snapshot unless a text in the Queue shows it.

The corpus build (`engine.review.build`, which the sweep binary runs, `engine/sweep-rs/src/review_units.rs`) finds a letter's changes by shaping the certificates of its rules and every text that holds it with at most `sweep_record.SWEEP_CONTEXT` letters of context around it, so a change that only a longer context shows can be missed. The sweep closes that gap in two steps. The window diff (`engine/review/window_diff.py`) compares the accepted snapshot's windows rows with the new build's under each configuration whose rules changed (`changed_letters`, the letters the corpus build finds units for), one configuration a process (`run_diffs`, `diff_width`); it finds every window whose outcome changed, whatever the length of the text that reaches it, and makes witness texts for each cell change. Then one `review-scan` process of the sweep binary (`engine/review/review_scan.py`, `run_scan`) shapes, under each such configuration, the corpus build's candidates for its changed letters (`scan_letters`, the letters and certificates the corpus build scans) and, beside them, each letter's witnesses that the corpus build's input sweep does not make, and the merge keeps only what no candidate shows (`merge_finds`). A cell change the diff found that neither a candidate nor a witness shows is unwitnessed (`unwitnessed`): the record lists it and the accept prints it with the window that makes it.

`ensure` writes what the sweep found to its record (`engine/review/sweep_record.py`), keyed by the inputs it swept, and a record whose key is the current inputs' answers for them, so no sweep runs again until an input moves. `refusal` is the accept's refusal while the record holds finds that the served corpus was not built with; the next corpus build reads the record, and the units its texts show are ordinary units of the corpus.
"""

from __future__ import annotations

import hashlib
import logging
import marshal
import multiprocessing
import time
import warnings
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont

from engine.pipeline import fingerprint
from engine.pipeline.labels import spec_alphabet
from engine.pipeline.model import ResolvedSpec
from engine.review import (
    review_corpus,
    review_scan,
    snapshot,
    sweep_record,
    table_diff,
    tablediff,
    window_diff,
)
from engine.review.enrich import load_spec as load_store
from engine.tools import memory_budget, peak_rss, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
# The built font has epoch-zero head timestamps, and fontTools logs a "timestamp seems very low" warning for each one it opens.
logging.getLogger("fontTools.ttLib.tables._h_e_a_d").setLevel(logging.ERROR)
# The peak footprint of one window diff (`window_diff.run_config`), the divisor of the diff's width (`diff_width`): a spawn process that streams two windows outputs of one configuration a group of rows at a time and holds the witness graph, at most a few million (left, input, right1, outcome) edges packed one integer each, the deep classes of both heads, and every changed window as six label ids. The accept's sweep of the ·Gay ~b~ ·Ooze edit against a snapshot taken before it, on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode on 2026-11-30: its six diffs, about 35 million rows a side each and 98,825 changed windows in 89 cell changes in all, read 0.19 GB peak footprint at most (the record's `cost.peak_diff_bytes`). A changed window costs about 0.1 KB as ids, so an edit that changes three million windows of a configuration, a tenth of it, adds about 0.3 GB; the constant is the reading plus that, rounded up to the next tenth of a gigabyte. The accept holds the pass lock while the diffs run, as it does for the scan after them, so nothing is booked beside it; each record's `cost.peak_diff_bytes` is the reading to re-measure it from.
WINDOW_DIFF_BYTES = 500_000_000


class SweepError(RuntimeError):
    """A sweep that cannot run: the snapshot it compares with does not read, a windows output the diff streams does not, or the scan does not build, refuses its request or fails."""


@dataclass(frozen=True)
class Plan:
    """The sweep's work for one build against one snapshot: the two fonts' paths (the snapshot's, then the new build's), each configuration where some letter's rules changed and spell out, as its part of the scan's request (`review_scan.ScanConfig`: the corpus build's letters, `scan_letters`, each spelled one carrying its witnesses), the window diff of each such configuration, the alphabet, and the corpus build's context."""

    before: str = ""
    after: str = ""
    configs: list[review_scan.ScanConfig] = field(default_factory=list)
    diffs: dict[str, window_diff.ConfigDiff] = field(default_factory=dict)
    alphabet: tuple[str, ...] = ()
    ordinary_context: int = sweep_record.SWEEP_CONTEXT

    @property
    def letters(self) -> int:
        """How many letters carry witnesses, one a configuration and spelled letter whose rules changed there."""
        return sum(1 for config in self.configs for letter in config.letters if letter.word is not None)

    @property
    def witnesses(self) -> int:
        """How many witnesses the letters carry, a witness two letters carry counted for each."""
        return sum(len(letter.witnesses) for config in self.configs for letter in config.letters)


def load_spec(repo_root: Path = REPO_ROOT):
    """The spec of the store under `repo_root`, loaded with its warnings suppressed."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return load_store(repo_root)


def base_label(name: str) -> str:
    """A glyph or label's rune part: `qsDay_qsUtter` of `qsDay_qsUtter.full.ex-y5`, `qsTea` of `qsTea.noentry`."""
    return name.split(".", 1)[0]


def features_for(config: str) -> dict[str, bool]:
    """The HarfBuzz features a configuration turns on: none for `default`, otherwise one for each `+`-joined tag."""
    if config == "default":
        return {}
    return {tag: True for tag in config.split("+")}


def changed_letters(
    settlement: Iterable[tablediff.SettlementDiffEntry],
) -> tuple[dict[str, set[str]], set[str]]:
    """The letters one configuration's settlement row diff changed, by rune (the input's `base_label`, so a `.noentry` input is its letter), each with the buckets its rows changed in, and the letters with a row that changed only the records it credits, some of which may have other changed rows too: the letters the corpus build finds units for (`Finder::add_config` in `engine/sweep-rs/src/review_units.rs`)."""
    changed: dict[str, set[str]] = {}
    provenance: set[str] = set()
    for entry in settlement:
        rune = base_label(entry.key.input)
        if entry.bucket == "provenance-only":
            provenance.add(rune)
        else:
            changed.setdefault(rune, set()).add(entry.bucket)
    return changed, provenance


def rune_certificates(
    runes: Container[str], *tables: Iterable[tuple[str, tuple[int, ...] | None]]
) -> dict[str, set[str]]:
    """The certificate texts of every rule whose input is one of `runes`, by rune, from each table's (input label, certificate text) pairs, a rule with an empty certificate left out."""
    found: dict[str, set[str]] = {}
    for pairs in tables:
        for label, values in pairs:
            rune = base_label(label)
            if values and rune in runes:
                found.setdefault(rune, set()).add("".join(map(chr, values)))
    return found


def spelling(spec: ResolvedSpec, label: str) -> tuple[int, ...] | None:
    """The code points a settlement input or cell label spells: its rune's, a ligature's components', or None for a label naming no rune with code points."""
    base = base_label(label)
    rune = spec.runes.get(base)
    if rune is None:
        return None
    values: list[int] = []
    for part in rune.sequence or (base,):
        component = spec.runes.get(part)
        if component is None or component.codepoint is None:
            return None
        values.append(component.codepoint)
    return tuple(values)


def _text_order(text: str) -> tuple[int, str]:
    return (len(text), text)


def scan_letters(
    spec: ResolvedSpec,
    changed: Iterable[str],
    old_certificates: Iterable[tuple[str, tuple[int, ...] | None]],
    new_certificates: Iterable[tuple[str, tuple[int, ...] | None]],
) -> tuple[review_scan.ScanLetter, ...]:
    """The letters of `changed`, in the order `changed_letters` gives them, as the candidate scan reads them: each rune, the text it spells or None (`spelling`), and the certificate texts of its rules in either table (`rune_certificates`), shortest first. These are the letters and certificates the corpus build scans for the same configuration, so the accept's sweep shapes the corpus build's candidates."""
    runes = list(changed)
    certificates = rune_certificates(set(runes), old_certificates, new_certificates)
    letters: list[review_scan.ScanLetter] = []
    for rune in runes:
        values = spelling(spec, rune)
        letters.append(
            review_scan.ScanLetter(
                rune,
                None if values is None else "".join(map(chr, values)),
                tuple(sorted(certificates.get(rune, ()), key=_text_order)),
            )
        )
    return tuple(letters)


def _shape_key(glyph_set, name: str) -> tuple[bytes, int, int]:
    """A glyph's decomposed outline as `DecomposingRecordingPen` records it, split into a shape key and an origin: the sha1 of the marshal version 2 bytes of the outline translated so its least x and least y are 0, and that x and y. Two glyphs key alike exactly when they draw the same outline at the same origin."""
    pen = DecomposingRecordingPen(glyph_set)
    glyph_set[name].draw(pen)
    value = tuple((operator, tuple(points)) for operator, points in pen.value)
    if not value:
        return (b"", 0, 0)
    points = [point for _operator, points in value for point in points if point is not None]
    if not points:
        return (hashlib.sha1(marshal.dumps(value, 2)).digest(), 0, 0)
    origin_x = min(point[0] for point in points)
    origin_y = min(point[1] for point in points)
    canonical = tuple(
        (
            operator,
            tuple(point if point is None else (point[0] - origin_x, point[1] - origin_y) for point in points),
        )
        for operator, points in value
    )
    return (hashlib.sha1(marshal.dumps(canonical, 2)).digest(), origin_x, origin_y)


def unlike(before: Path, after: Path) -> list[str]:
    """Every glyph name both fonts have that does not draw the same outline at the same origin in both (`_shape_key`), sorted: the candidate scan's `unlike`, the glyphs the corpus build finds drawn differently (`Fonts::unlike` in `engine/sweep-rs/src/review_ink.rs`). A glyph whose advance, sidebearing or cursive anchors alone moved is not in it."""
    glyph_sets = [TTFont(str(path)).getGlyphSet() for path in (before, after)]
    orders = [set(review_scan.glyph_order(Path(path))) for path in (before, after)]
    return sorted(
        name
        for name in orders[0] & orders[1]
        if _shape_key(glyph_sets[0], name) != _shape_key(glyph_sets[1], name)
    )


def diff_width(configs: int, *, total_bytes: int | None = None) -> tuple[int, str]:
    """How many window diffs run at once, and the arithmetic as a clause: the machine's memory less the reserve, divided by `WINDOW_DIFF_BYTES`, capped at the usable cores and the configuration count (`memory_budget.how_many_fit`). Nothing else is subtracted: the accept refuses while a pass holds the pass lock and holds it while the diffs run, so no gate's pool runs beside them, and the accept's own process, which holds the spec and has diffed the tables by then, sits inside the reserve."""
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
    ordinary_context: int = sweep_record.SWEEP_CONTEXT,
    diff: Callable[
        [snapshot.Snapshot, Path, Sequence[str]], Mapping[str, window_diff.ConfigDiff]
    ] = run_diffs,
    say: Callable[[str], None] = lambda _line: None,
) -> Plan:
    """The sweep's work for the build in `tables` against `accepted`: the window diff (`diff`, `run_diffs`) of each configuration where some letter's rules changed and spell out, from the same row diff the corpus build reads (`table_diff.config_diffs`), and then each such configuration's part of the scan's request, in configuration order: the corpus build's letters for it (`scan_letters`), each spelled letter carrying the witnesses the diff made for its cell changes, spelled over the spec (`window_diff.spell`), shortest first, less those the corpus build's input sweep makes (`_beyond_the_sweep`). A plan with no configuration when no letter's rules changed. The spec is loaded from `repo_root` only when some configuration's rows changed; `say` hears the diff's line before it runs. Raises `SweepError` with the table diff's refusal of an input, which names the file and what mends it (`table_diff.config_diffs`), and when the table diff cannot run."""
    loaded = [spec]

    def spec_of():
        if loaded[0] is None:
            loaded[0] = load_spec(repo_root)
        return loaded[0]

    changed: dict[str, tuple[review_scan.ScanLetter, ...]] = {}
    try:
        for found in table_diff.config_diffs(accepted, Path(tables), spec_of):
            letters, _provenance = changed_letters(found.settlement)
            scanned = scan_letters(spec_of(), letters, found.old_certificates, found.new_certificates)
            if any(letter.word is not None for letter in scanned):
                changed[found.config] = scanned
            del found
    except table_diff.TableDiffRefusal as refusal:
        raise SweepError(str(refusal)) from None
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        raise SweepError(f"the table diff cannot run: {error}") from None
    if not changed:
        return Plan()
    width, fit = diff_width(len(changed))
    say(
        f"accept sweep: diffing the windows rows of {len(changed)} configuration{'' if len(changed) == 1 else 's'} "
        f"against the snapshot's, {width} at once: {fit}"
    )
    diffs = dict(diff(accepted, Path(tables), list(changed)))
    configs: list[review_scan.ScanConfig] = []
    for config, scanned in changed.items():
        witnesses: dict[str, set[str]] = {}
        for cell in diffs[config].cells:
            for labels in cell.witnesses:
                text = window_diff.spell(spec_of(), labels)
                if text:
                    witnesses.setdefault(base_label(cell.input), set()).add(text)
        configs.append(
            review_scan.ScanConfig(
                config,
                tuple(features_for(config)),
                tuple(
                    (
                        letter
                        if letter.word is None
                        else review_scan.ScanLetter(
                            letter.rune,
                            letter.word,
                            letter.certificates,
                            _beyond_the_sweep(witnesses.get(letter.rune, ()), letter.word, ordinary_context),
                        )
                    )
                    for letter in scanned
                ),
            )
        )
    return Plan(
        str(accepted.font),
        str(Path(tables) / snapshot.FONT_NAME),
        configs,
        diffs,
        tuple(spec_alphabet(spec_of())),
        ordinary_context,
    )


def _beyond_the_sweep(witnesses: Iterable[str], word: str, context: int) -> tuple[str, ...]:
    """The witnesses that the corpus build's input sweep of `word` does not make, shortest first: those that do not hold the spelling, or hold it with more than `context` symbols around it. The scan shapes every text of the sweep as a candidate, so a witness that is one would add nothing."""
    return tuple(
        sorted(
            (text for text in set(witnesses) if word not in text or len(text) - len(word) > context),
            key=lambda text: (len(text), text),
        )
    )


def run_scan(work: Plan, *, threads: int | None = None) -> review_scan.ReviewScan:
    """Run the plan's scan in one `review-scan` process (`review_scan.scan`) asked for `threads` threads, the width `review_corpus.scan_threads` derives when None, over the plan's fonts, with the glyphs whose outlines differ as the corpus build finds them (`unlike`). Nothing is booked beside it: the accept holds the pass lock while it sweeps. Raises `SweepError` when `AMS_REVIEW_SCAN_THREADS` states no width, or the binary does not build, refuses the request, or fails."""
    if threads is None:
        try:
            threads = review_corpus.scan_threads()
        except RuntimeError as error:
            raise SweepError(f"the accept sweep's scan has no width: {error}") from None
    try:
        return review_scan.scan(
            Path(work.before),
            Path(work.after),
            work.configs,
            unlike=unlike(Path(work.before), Path(work.after)),
            alphabet=work.alphabet,
            context=work.ordinary_context,
            threads=threads,
        )
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError, ValueError) as error:
        raise SweepError(f"the accept sweep's scan failed: {error}") from None


@dataclass(frozen=True, order=True)
class SweepFind:
    """One change the accept's sweep found under one configuration that no candidate of the corpus build shows there: the shortest text that shows it, and what it is, as a row key names it: `settlement <rune>: <old> -> <new>` for a cell change, `quiet <rune>` for a letter that text draws with different ink and every glyph name alike."""

    text: str
    change: str


def merge_finds(answers: Iterable[review_scan.ScanAnswer]) -> dict[str, list[SweepFind]]:
    """What the scan's answers show that the corpus build's candidates do not, by configuration, each configuration's finds shortest text first, then in code-point order, then by change. A cell change a witness shows stands, with its first witness, where no candidate shows it (`ScanAnswer.substitutions`). A letter's quiet witness stands only where no candidate's substitution names the letter, so the scan gave it a quiet record, no candidate whose ink differs with every glyph name alike holds its spelling (the record's `unattributed`), either of which the corpus build would take as the letter's evidence, and no cell change standing here names it."""
    merged: dict[str, list[SweepFind]] = {}
    for answer in answers:
        seen = {(cell.rune, cell.old, cell.new) for cell in answer.substitutions}
        recorded = {record.rune: record for record in answer.quiet}
        cells = {
            (cell.rune, cell.old, cell.new): cell.text
            for cell in answer.witness_cells
            if (cell.rune, cell.old, cell.new) not in seen
        }
        moved = {base_label(name) for _rune, old, new in cells for name in (old, new)}
        entries = {
            SweepFind(text, f"settlement {rune}: {old} -> {new}") for (rune, old, new), text in cells.items()
        }
        for rune, text in answer.witness_quiet:
            record = recorded.get(rune)
            if record is None or record.unattributed is not None or rune in moved:
                continue
            entries.add(SweepFind(text, f"quiet {rune}"))
        merged[answer.config] = sorted(entries, key=lambda entry: (len(entry.text), entry.text, entry.change))
    return merged


def unwitnessed(
    diffs: Mapping[str, window_diff.ConfigDiff], answers: Iterable[review_scan.ScanAnswer]
) -> list[dict[str, str]]:
    """Each cell change a window diff found that the scan shows nowhere under its configuration, neither among the corpus build's candidates (`ScanAnswer.substitutions`) nor among the witnesses (`ScanAnswer.witness_cells`), as its configuration, its change as a row key names it, and the cheapest window that makes it, in configuration and then change order."""
    shown: dict[str, set[tuple[str, str, str]]] = {}
    for answer in answers:
        shown.setdefault(answer.config, set()).update(
            *(
                ((cell.rune, cell.old, cell.new) for cell in cells)
                for cells in (answer.substitutions, answer.witness_cells)
            )
        )
    missing: list[dict[str, str]] = []
    for config, found in diffs.items():
        for cell in found.cells:
            rune = base_label(cell.input)
            if (rune, cell.old, cell.new) not in shown.get(config, ()):
                missing.append(
                    {
                        "config": config,
                        "change": f"settlement {rune}: {cell.old} -> {cell.new}",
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
    ordinary_context: int = sweep_record.SWEEP_CONTEXT,
    diff: Callable[
        [snapshot.Snapshot, Path, Sequence[str]], Mapping[str, window_diff.ConfigDiff]
    ] = run_diffs,
    scan: Callable[[Plan], review_scan.ReviewScan] = run_scan,
    say: Callable[[str], None] = print,
) -> Outcome:
    """Find the sweep's record for the current inputs: the current snapshot under `home`, the build in `tables`, the corpus build's context and the sweep's method (`sweep_record.METHOD`), at `record_path`, by default `var/review/accept-sweep.json` beside the store (`sweep_record.RECORD_RELATIVE`). When none is there and `run` is set, run the sweep (`plan`, its window diffs through `diff`, its scan through `scan`, `merge_finds`), printing what each step runs, at the end what it found and what it cost, and a line for each unwitnessed cell change (`unwitnessed_lines`), and write the record; with no letter whose rules changed it writes a record that found nothing and diffs and shapes nothing. Raises `SweepError` when the snapshot or a windows output does not read, when the table diff refuses an input or cannot run, or when the scan cannot run."""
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
    scanned: review_scan.ReviewScan | None = None
    if work.configs:
        windows = sum(found.windows for found in work.diffs.values())
        cells = sum(len(found.cells) for found in work.diffs.values())
        letters, witnesses = work.letters, work.witnesses
        say(
            f"accept sweep: the window diff found {windows:,} changed window{'' if windows == 1 else 's'} in {cells} cell "
            f"change{'' if cells == 1 else 's'} in {diff_seconds:.0f}s; scanning the corpus build's candidates for "
            f"{letters} letter{'' if letters == 1 else 's'} under {len(work.configs)} configuration{'' if len(work.configs) == 1 else 's'} "
            f"and {witnesses:,} witness{'' if witnesses == 1 else 'es'} beside them in one review-scan process"
        )
        scanned = scan(work)
    else:
        say(
            "accept sweep: no letter's rules changed since the accepted snapshot, so there is nothing to sweep"
        )
    answers = scanned.answers if scanned is not None else []
    merged = merge_finds(answers)
    seconds = time.perf_counter() - start
    peak = (scanned.peaks.resident or 0) if scanned is not None else 0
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
            "letters": work.letters,
            "witnesses": work.witnesses,
            "texts": sum(answer.texts for answer in answers),
            "threads_asked": scanned.threads_asked if scanned is not None else 0,
            "seconds": round(seconds, 1),
            "peak_scan_bytes": peak,
        },
        configs=tablediff.SETTLED_CONFIGS,
        finds={
            config: [(entry.text, entry.change) for entry in entries] for config, entries in merged.items()
        },
        unwitnessed=unwitnessed(work.diffs, answers),
    )
    say(
        f"accept sweep: found {summary(record)}, in {seconds:.0f}s"
        + (f", at most {peak_rss.format_gb(peak_diff)} GB a window diff" if peak_diff else "")
        + (
            f" and {peak_rss.format_gb(peak)} GB the scan asked for {scanned.threads_asked} threads"
            if scanned is not None and peak
            else ""
        )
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
