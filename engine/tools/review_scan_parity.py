"""Hold the review corpus's candidate scan in the sweep crate (`ams-sweep review-scan`, which `engine/sweep-rs/src/review_scan.rs` specifies) equal to the Python scan it ports, `diff_units.UnitFinder.add_config`, which the corpus build runs.

`ScannedUnitFinder` is a `UnitFinder` whose `add_configs` fills every table `add_config` fills, the Python bookkeeping as `add_config` does it and the scan's part from one `review-scan` process over every configuration (`sweep_exec.review_scan`). The glyphs whose outlines differ, which the crate cannot read, come from `diff_units.Fonts.drawn_alike` over every glyph both fonts have (`unlike_glyphs`). `finder_state` reads every table a finder holds once its configurations are added, in insertion order: the counts less the seconds, the substitutions with their shortest texts, the left glyphs, the quiet and provenance records, the join rows' texts and sources, and the rows and buckets by letter and join row. `compare` adds the same configurations to a `UnitFinder` and a `ScannedUnitFinder` and returns where their states differ and where the units they fold (`UnitFinder.units`) do; `UnitFinder._holds` and `_shows`, caches that only spare shaping, are left out.

`engine/test_review_scan.py` runs the comparison over fonts and tables the tests build or the fixtures hold. The engine suite reads no live artifact (`engine/conftest.py`), so the comparison over the real corpus inputs is this module's command: `uv run python -m engine.tools.review_scan_parity [--snapshot <dir>] [--new <dir>] [--threads N ...]` diffs the accepted snapshot (the current one by default) against the build (`engine/out/build` by default) as `build.build_table_diff` does, with the accept sweep's texts that apply, runs both scans, prints each configuration's letters, join rows and texts, each width's wall time and resident peak, and one verdict over every configuration with the differences it found, and exits 1 on any difference. Each `--threads` width runs the crate once, and the answers of every width must be equal; without the flag it runs at one thread and at `sweep_exec.review_scan_threads`.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from fontTools.ttLib import TTFont

from engine.pipeline import fingerprint
from engine.review import build, diff_units, snapshot, sweep_record, tablediff
from engine.review.ink import features_for
from engine.tools import sweep_exec
from engine.tools.peak_rss import format_gb

# `add_config`'s phrase for each source `review-scan` names.
SOURCES = {
    "candidate": "a candidate text",
    "inventory": "the kerning inventory",
    "extended": "a text that settles the left cell, then the right letter",
    "search": "the bounded pair search",
}


def _text_order(text: str) -> tuple[int, str]:
    return (len(text), text)


@dataclass(frozen=True)
class ConfigInput:
    """One configuration's arguments to `UnitFinder.add_config`."""

    config: str
    settlement: Sequence[tablediff.SettlementDiffEntry]
    joins: Sequence[tablediff.JoinDiffEntry]
    old_certificates: Sequence[tuple[str, tuple[int, ...] | None]] = ()
    new_certificates: Sequence[tuple[str, tuple[int, ...] | None]] = ()
    extra_texts: Sequence[str] = ()


def unlike_glyphs(fonts: diff_units.Fonts) -> list[str]:
    """Every glyph name both fonts have whose outlines differ (`Fonts.drawn_alike` false), sorted."""
    orders = []
    for path in fonts.paths:
        font = TTFont(str(path), lazy=True)
        try:
            orders.append(set(font.getGlyphOrder()))
        finally:
            font.close()
    return sorted(name for name in orders[0] & orders[1] if not fonts.drawn_alike(name))


@dataclass(frozen=True)
class _Prepared:
    """What `ScannedUnitFinder.prepare_configs` keeps of one configuration for `apply_answers`: its input, its changed letters, the letters whose rows changed only in their provenance, and each such letter's shortest new certificate."""

    item: ConfigInput
    changed: dict[str, set[str]]
    provenance: set[str]
    new_shortest: dict[str, str]


class ScannedUnitFinder(diff_units.UnitFinder):
    """A `UnitFinder` whose configurations are scanned in the crate (`add_configs`) instead of by `add_config`."""

    def add_configs(self, inputs: Sequence[ConfigInput], *, threads: int = 1) -> sweep_exec.ReviewScan:
        """Add each configuration as `add_config` adds it, in order, with its candidates shaped and reduced and its join rows' texts searched by one `review-scan` process at `threads` threads, and return that process's answers and peaks. Each configuration's seconds are its share of the whole call by the texts it shaped."""
        start = time.perf_counter()
        prepared, requests = self.prepare_configs(inputs)
        scanned = sweep_exec.review_scan(
            self.fonts.paths[0],
            self.fonts.paths[1],
            requests,
            unlike=unlike_glyphs(self.fonts),
            alphabet=self.alphabet,
            context=self.context,
            threads=threads,
        )
        self.apply_answers(prepared, scanned.answers)
        elapsed = time.perf_counter() - start
        total = sum(answer.texts for answer in scanned.answers) or 1
        for answer in scanned.answers:
            self.counts[answer.config].seconds += elapsed * answer.texts / total
        return scanned

    def prepare_configs(
        self, inputs: Sequence[ConfigInput]
    ) -> tuple[list[_Prepared], list[sweep_exec.ScanConfig]]:
        """Fill what `add_config` fills before its candidate loop, for each configuration in order: the counts of its changed rows and letters, its rows by letter and the buckets they changed in. Return what `apply_answers` reads beside each configuration's part of the request."""
        prepared: list[_Prepared] = []
        requests: list[sweep_exec.ScanConfig] = []
        for item in inputs:
            config = item.config
            counts = self.counts.setdefault(config, diff_units.ConfigCounts())
            for entry in item.settlement:
                counts.settlement[entry.bucket] = counts.settlement.get(entry.bucket, 0) + max(
                    len(entry.paired), 1
                )
            for entry in item.joins:
                counts.joins[entry.bucket] = counts.joins.get(entry.bucket, 0) + 1
            changed, provenance = diff_units.changed_letters(item.settlement)
            for entry in item.settlement:
                self._rows.setdefault(diff_units.base_label(entry.key.input), {}).setdefault(
                    config, []
                ).append(entry)
            for rune, buckets in changed.items():
                self._bucket_kinds.setdefault(rune, {})[config] = buckets
            counts.letters = len(changed)
            certificates = diff_units.rune_certificates(changed, item.old_certificates, item.new_certificates)
            new_shortest: dict[str, str] = {}
            for label, values in item.new_certificates:
                rune = diff_units.base_label(label)
                if values and rune in provenance:
                    text = "".join(map(chr, values))
                    best = new_shortest.get(rune)
                    if best is None or _text_order(text) < _text_order(best):
                        new_shortest[rune] = text
            wanted_after = {
                (entry.key.left, entry.key.right) for entry in item.joins if entry.new is not None
            }
            inventory = self._inventory_pairs(config, wanted_after)
            requests.append(
                sweep_exec.ScanConfig(
                    config,
                    tuple(features_for(config)),
                    tuple(
                        sweep_exec.ScanLetter(
                            rune,
                            self._spelled(rune),
                            tuple(sorted(certificates.get(rune, ()), key=_text_order)),
                        )
                        for rune in changed
                    ),
                    tuple(sorted(set(item.extra_texts), key=_text_order)),
                    tuple(
                        sweep_exec.ScanJoin(
                            entry.key.left,
                            entry.key.right,
                            entry.old is not None,
                            entry.new is not None,
                            self._spelled(entry.key.left),
                            self._spelled(entry.key.right),
                            inventory.get((entry.key.left, entry.key.right)) or None,
                        )
                        for entry in item.joins
                    ),
                )
            )
            prepared.append(_Prepared(item, changed, provenance, new_shortest))
        return prepared, requests

    def apply_answers(self, prepared: Sequence[_Prepared], answers: Sequence[sweep_exec.ScanAnswer]) -> None:
        """Fill what `add_config` fills from its candidate loop on, from the crate's answers: the substitutions and their left glyphs, the quiet and provenance records, the join rows and their texts, and the count of texts shaped."""
        for ready, answer in zip(prepared, answers):
            item, changed, provenance, new_shortest = (
                ready.item,
                ready.changed,
                ready.provenance,
                ready.new_shortest,
            )
            config = item.config
            for cell in answer.substitutions:
                change = diff_units.CellChange(cell.rune, cell.old, cell.new)
                self._substitutions.setdefault(change, {})[config] = diff_units._Shortest(
                    cell.length, set(cell.texts)
                )
                self._lefts.setdefault(change, set()).update(cell.lefts)
            for record in answer.quiet:
                self._quiet.setdefault(record.rune, {})[config] = diff_units._QuietRecord(
                    record.unattributed, record.quiet_certificate, record.quiet, record.certificate
                )
            for rune in sorted(provenance - set(changed)):
                self._provenance.setdefault(rune, {})[config] = new_shortest.get(rune) or self._spelled(rune)
            for entry, found in zip(item.joins, answer.joins):
                change = diff_units.JoinChange(
                    entry.key.left,
                    entry.key.right,
                    diff_units._join_value(entry.old),
                    diff_units._join_value(entry.new),
                )
                self._join_rows.setdefault(change, {})[config] = entry
                self._joins.setdefault(change, {})[config] = (found.text, SOURCES[found.source])
            self.counts[config].texts += answer.texts


def finder_state(finder: diff_units.UnitFinder) -> dict[str, list]:
    """Every table `add_config` fills, in insertion order, with the counts less their seconds and each set as a frozenset."""
    return {
        "counts": [
            (
                config,
                list(counts.settlement.items()),
                list(counts.joins.items()),
                counts.letters,
                counts.texts,
            )
            for config, counts in finder.counts.items()
        ],
        "substitutions": [
            (
                cell,
                [(config, (shortest.length, frozenset(shortest.texts))) for config, shortest in per.items()],
            )
            for cell, per in finder._substitutions.items()
        ],
        "lefts": [(cell, frozenset(lefts)) for cell, lefts in finder._lefts.items()],
        "quiet": [(rune, list(per.items())) for rune, per in finder._quiet.items()],
        "provenance": [(rune, list(per.items())) for rune, per in finder._provenance.items()],
        "joins": [(change, list(per.items())) for change, per in finder._joins.items()],
        "rows": [
            (rune, [(config, list(entries)) for config, entries in per.items()])
            for rune, per in finder._rows.items()
        ],
        "bucket_kinds": [(rune, list(per.items())) for rune, per in finder._bucket_kinds.items()],
        "join_rows": [(change, list(per.items())) for change, per in finder._join_rows.items()],
    }


def _shown(value: object) -> str:
    text = repr(value)
    return text if len(text) <= 400 else text[:400] + "…"


def state_differences(expected: dict[str, list], got: dict[str, list]) -> list[str]:
    """Where two `finder_state`s differ: for each table, its first differing entry or its lengths."""
    found: list[str] = []
    for table, entries in expected.items():
        theirs = got.get(table)
        if theirs == entries:
            continue
        if theirs is None:
            found.append(f"{table}: missing")
            continue
        at = next((index for index, (mine, other) in enumerate(zip(entries, theirs)) if mine != other), None)
        if at is None:
            found.append(f"{table}: {len(entries)} entries where the crate's finder holds {len(theirs)}")
        else:
            found.append(
                f"{table}[{at}]: {_shown(entries[at])} where the crate's finder holds {_shown(theirs[at])}"
            )
    return found


@dataclass(frozen=True)
class Comparison:
    """What `compare` found: where the two finders' states differ and where their units do, empty where they agree; the crate's answers and peaks at each width asked for; and the Python scan's seconds."""

    differences: list[str]
    python: diff_units.UnitFinder
    scanned: dict[int, sweep_exec.ReviewScan]
    seconds: dict[int, float]
    python_seconds: float


def compare(
    spec,
    fonts: diff_units.Fonts,
    inputs: Sequence[ConfigInput],
    *,
    universe: Sequence[str] = tablediff.SETTLED_CONFIGS,
    inventory=None,
    context: int = diff_units.SWEEP_CONTEXT,
    widths: Iterable[int] = (1,),
) -> Comparison:
    """Add `inputs` to a `UnitFinder` with `add_config` and to a `ScannedUnitFinder` with `add_configs` at each of `widths`, and return where each crate finder's state (`finder_state`) differs from the Python finder's, where the answers of two widths differ, and where the units the first crate finder folds (`UnitFinder.units`) differ from the Python finder's."""
    python = diff_units.UnitFinder(spec, fonts, universe, inventory, context)
    start = time.perf_counter()
    for item in inputs:
        python.add_config(
            item.config,
            item.settlement,
            item.joins,
            item.old_certificates,
            item.new_certificates,
            item.extra_texts,
        )
    python_seconds = time.perf_counter() - start
    expected = finder_state(python)
    differences: list[str] = []
    scanned: dict[int, sweep_exec.ReviewScan] = {}
    seconds: dict[int, float] = {}
    first: ScannedUnitFinder | None = None
    for width in widths:
        finder = ScannedUnitFinder(spec, fonts, universe, inventory, context)
        start = time.perf_counter()
        scanned[width] = finder.add_configs(inputs, threads=width)
        seconds[width] = time.perf_counter() - start
        differences.extend(
            f"at {width} threads: {line}" for line in state_differences(expected, finder_state(finder))
        )
        if first is None:
            first = finder
        elif scanned[width].answers != next(iter(scanned.values())).answers:
            differences.append(f"at {width} threads: the answers differ from the first width's")
    if first is not None:
        ours, theirs = python.units(), first.units()
        if ours != theirs:
            at = next((index for index, (mine, other) in enumerate(zip(ours, theirs)) if mine != other), None)
            differences.append(
                f"units: {len(ours)} where the crate's finder folds {len(theirs)}"
                if at is None
                else f"units[{at}]: {_shown(ours[at])} where the crate's finder folds {_shown(theirs[at])}"
            )
    return Comparison(differences, python, scanned, seconds, python_seconds)


def corpus_inputs(
    accepted: snapshot.Snapshot, new_dir: Path, spec, *, context: int = diff_units.SWEEP_CONTEXT
) -> tuple[list[ConfigInput], dict]:
    """The configurations `build.table_diff_units` adds to its finder for the snapshot `accepted` against the build in `new_dir`, with the accept sweep's texts where its record applies (`sweep_record.applicable`, keyed as `build.build_table_diff` keys it), and the kerning inventory's texts by configuration (`diff_units.inventory_texts`)."""
    after_font = new_dir / "Senior-Regular.otf"
    swept = sweep_record.applicable(
        build.REPO_ROOT / sweep_record.RECORD_RELATIVE,
        sweep_record.key_for(
            accepted.digest,
            snapshot.tables_stamp(new_dir),
            fingerprint.file_sha256(after_font),
            context,
            sweep_record.METHOD,
        ),
    )
    extra = sweep_record.texts(swept)
    inputs = [
        ConfigInput(
            diff.config,
            diff.settlement,
            diff.joins,
            diff.old_certificates,
            diff.new_certificates,
            tuple(extra.get(diff.config, ())),
        )
        for diff in build.config_diffs(accepted, new_dir, lambda: spec)
    ]
    return inputs, diff_units.inventory_texts(diff_units.load_inventory(new_dir / "kern-inventory.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--snapshot", type=Path, help="the accepted snapshot; the current one by default")
    parser.add_argument(
        "--new", dest="new_dir", type=Path, default=build.BUILD_OUT, help="the build to compare"
    )
    parser.add_argument(
        "--threads", type=int, action="append", help="a width to run the crate at; give it again for more"
    )
    args = parser.parse_args(argv)
    directory = args.snapshot if args.snapshot is not None else snapshot.current()
    if directory is None:
        raise SystemExit(
            "no snapshot to compare against: pass --snapshot <dir>, or take one with `make review-snapshot-remake`"
        )
    try:
        accepted = snapshot.load(Path(directory))
    except snapshot.SnapshotError as error:
        raise SystemExit(str(error)) from None
    spec = build.load_quiet_spec()
    new_dir = Path(args.new_dir)
    fonts = diff_units.Fonts(accepted.font, new_dir / "Senior-Regular.otf")
    inputs, inventory = corpus_inputs(accepted, new_dir, spec)
    start = time.perf_counter()
    unlike = unlike_glyphs(diff_units.Fonts(accepted.font, new_dir / "Senior-Regular.otf"))
    unlike_seconds = time.perf_counter() - start
    widths = args.threads or [1, sweep_exec.review_scan_threads()]
    comparison = compare(spec, fonts, inputs, inventory=inventory, widths=dict.fromkeys(widths))
    print(
        f"the snapshot {accepted.digest[:12]} against {new_dir}: {len(inputs)} configurations; "
        f"{len(unlike)} glyphs draw differently, found in {unlike_seconds:.2f}s"
    )
    first = next(iter(comparison.scanned.values()))
    for item, answer in zip(inputs, first.answers):
        counts = comparison.python.counts[item.config]
        print(
            f"  {item.config}: {counts.letters} letters, {len(item.joins)} join rows, "
            f"{counts.texts} texts shaped by add_config, {answer.texts} by review-scan"
        )
    print(f"  add_config: {comparison.python_seconds:.2f}s")
    for width, scanned in comparison.scanned.items():
        resident = "unread" if scanned.peaks.resident is None else f"{format_gb(scanned.peaks.resident)} GB"
        print(f"  review-scan at {width} threads: {comparison.seconds[width]:.2f}s, resident peak {resident}")
    if comparison.differences:
        print("DIFFERENT:")
        for line in comparison.differences:
            print(f"  {line}")
        return 1
    print("equal: every table add_config fills, and the units folded from them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
