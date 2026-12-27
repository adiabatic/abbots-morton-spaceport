"""The kern editor's check of the breaks an edit moves, and the contact allow-list.

The defect gates check the decision and join tables and the realized glyph records before a build compiles a font. `ams-build` runs them in its glyph chain, and the opening comment of `engine/build-blood/defects.blood` specifies every gate and signature. The review server answers a kern edit without running a build, so `check_kerned_breaks` makes the gates' E-CONTACT check of a kerned break here, over the breaks the edit moves, and engine/test_glyph_chain_exec.py holds what it finds to the binary's findings over the same build.

A break stands where the font draws it: at the left glyph's compiled advance, plus the kern stage's value for the pair (`kern.KernResolution.member_values`). Ink that overlaps there is reported, and so is what the kern does to the ink the glyphs do not share: makes it touch, where a pixel of one has a pixel of the other directly beside, above or below it and not only at a corner, or carries the right glyph's past the left's on a row where no kern would leave it clear (`_check_kerned_ink`). A cosmetic copy (`cosmetic_glyphs`) takes its cell's place in the font under its set and kerns as its cell does, so each break of a cell with a copy is checked with the copy in that cell's place too, on either side and on both.

The letter that joins the far side of either glyph moves with the kern too and can reach past that glyph, as ·Roe does under half ·Tea, so each is overlaid on the glyph across the break as well (`_check_beyond`, over the join table's rows, `joined_cells`).

Every defect carries a signature, which names the kern and the size of the fault (`contact:L:R:overlap:px4:kern-2`, `contact:L:R:touch:edges3:kern-1`, `contact:L:R:past:px6:kern-4`, and with three glyphs `contact:L:M:R:touch:edges1:kern-2` where the outer two meet across the middle one). A defect whose signature is in the `allow` set (the reviewed entries of `engine/contact-allow.yaml`, which `read_allow` reads) is reported as blessed instead of as an error, so an entry blesses the contact at one kern and one size, and another is reported again.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from engine.pipeline import geometry
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, cosmetic_copies
from engine.pipeline.table import JoinTable


@dataclass(frozen=True)
class Defect:
    code: str
    signature: str
    message: str


@dataclass
class DefectReport:
    errors: list[Defect] = field(default_factory=list)
    blessed: list[Defect] = field(default_factory=list)


def _report(report: DefectReport, allow: frozenset[str], signature: str, message: str) -> None:
    found = report.blessed if signature in allow else report.errors
    found.append(Defect("E-CONTACT", signature, message))


def cosmetic_glyphs(spec: ResolvedSpec, glyphs: Mapping[CellId, GlyphRecord]) -> dict[CellId, GlyphRecord]:
    """Return the cosmetic copy of each settled cell of `glyphs` that has one (`model.cosmetic_copies`), keyed by the cell it redraws: the cell's record under the copy's name with the cosmetic record's drawing."""
    names = {cell: record.name for cell, record in glyphs.items()}
    return {
        cell: replace(glyphs[cell], name=copy, bitmap=drawn.bitmap.rows, y_offset=drawn.bitmap.y_offset)
        for copy, (cell, drawn) in cosmetic_copies(spec, names).items()
    }


def _check_cosmetic_breaks(
    report: DefectReport,
    allow: frozenset[str],
    records: Mapping[CellId, GlyphRecord],
    kern: Mapping[tuple[CellId, CellId], int],
    copies: Mapping[CellId, GlyphRecord],
) -> None:
    """Check each kerned break of a cell with a cosmetic copy with the copy in the cell's place: the left copy with the right glyph, the left glyph with the right copy, and the two copies."""
    redrawn = [
        (left, right, value) for (left, right), value in kern.items() if left in copies or right in copies
    ]
    for left, right, value in sorted(redrawn, key=lambda item: (repr(item[0]), repr(item[1]))):
        for left_record, right_record in (
            (copies.get(left), records.get(right)),
            (records.get(left), copies.get(right)),
            (copies.get(left), copies.get(right)),
        ):
            if left_record is not None and right_record is not None:
                _check_break(report, allow, left_record, right_record, value)


def _advance(record: GlyphRecord) -> int:
    """The advance the compile gives a record: its own when it has one, and otherwise its width plus one, since the compile (`engine/build-blood/assembly.blood`) advances a Senior Quikscript letter one pixel narrower than width + 2."""
    if record.advance_width is not None:
        return record.advance_width
    return len(max(record.bitmap, key=len, default="")) + 2 - 1


def _check_break(
    report: DefectReport, allow: frozenset[str], left: GlyphRecord, right: GlyphRecord, kern: int
) -> None:
    """Overlay the two records at their offset in the font, the left's compiled advance plus `kern`, the kern stage's value for the pair, and report ink they share. At a nonzero kern, ink that the kern makes touch or carries past is reported too (`_check_kerned_ink`). A record with an explicit advance, as a kern glyph's is (`model.KernGlyph`), is compiled at exactly that advance. An unkerned break's signature names no kern."""
    advance = _advance(left)
    left_ink = geometry.ink_cells(left)
    right_ink = geometry.ink_cells(right, x_origin=advance + kern)
    overlap = left_ink & right_ink
    if overlap:
        _report(
            report,
            allow,
            f"contact:{left.name}:{right.name}:overlap:px{len(overlap)}{f':kern{kern:+d}' if kern else ''}",
            f"{left.name} + {right.name}: ink overlap at {sorted(overlap)[:4]}",
        )
    if kern:
        _check_kerned_ink(report, allow, left, right, kern, left_ink, right_ink)


def _check_kerned_ink(
    report: DefectReport,
    allow: frozenset[str],
    left: GlyphRecord,
    right: GlyphRecord,
    kern: int,
    left_ink: frozenset[tuple[int, int]],
    right_ink: frozenset[tuple[int, int]],
) -> None:
    """Report what `kern` does to the ink the two glyphs do not share, placed as the kerned break places it. A pixel of one with a pixel of the other directly beside, above or below it touches it, and a meeting of corners does not: one finding, sized by the pixel edges where the glyphs touch. A row where the right glyph's first ink stands left of the left glyph's last, and where the break would not place it so with no kern, is passed: one finding, sized by the pixels from the one to the other added over those rows."""
    left_only, right_only = left_ink - right_ink, right_ink - left_ink
    edges = [
        (y, beside[1])
        for x, y in left_only
        for beside in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
        if beside in right_only
    ]
    if edges:
        _report(
            report,
            allow,
            f"contact:{left.name}:{right.name}:touch:edges{len(edges)}:kern{kern:+d}",
            f"{left.name} + {right.name}: a kern of {kern:+d} makes the ink touch at rows {sorted({y for edge in edges for y in edge})}, pixel edges shared: {len(edges)}",
        )

    def distance(left_side, right_side, row: int) -> int:
        return max(x for x, y in left_side if y == row) - min(x for x, y in right_side if y == row)

    past = {
        row: distance(left_only, right_only, row)
        for row in sorted({y for _x, y in left_only} & {y for _x, y in right_only})
        if distance(left_only, right_only, row) > 0 and distance(left_ink, right_ink, row) + kern <= 0
    }
    if past:
        _report(
            report,
            allow,
            f"contact:{left.name}:{right.name}:past:px{sum(past.values())}:kern{kern:+d}",
            f"{left.name} + {right.name}: a kern of {kern:+d} carries the right glyph's ink past the left's at rows {list(past)}, pixels past: {sum(past.values())}",
        )


@dataclass(frozen=True)
class Joined:
    """The join table's rows by cell: for each cell, the cells that join its exit (`after`) and the ones that join its entry (`before`), each with the combinations of the stylistic sets that reach the join, and the combinations that reach each break (`breaks`)."""

    after: Mapping[CellId, Sequence[tuple[CellId, int]]]
    before: Mapping[CellId, Sequence[tuple[CellId, int]]]
    breaks: Mapping[tuple[CellId, CellId], int]


def joined_cells(joins: JoinTable, glyphs: Mapping[CellId, GlyphRecord]) -> Joined:
    """Return the rows of `joins` whose two cells `glyphs` holds, by cell. A row names a cell by its glyph record's name."""
    cells = {record.name: cell for cell, record in glyphs.items()}
    after: dict[CellId, list[tuple[CellId, int]]] = {}
    before: dict[CellId, list[tuple[CellId, int]]] = {}
    breaks: dict[tuple[CellId, CellId], int] = {}
    for row in joins.rows:
        left, right = cells.get(row.left), cells.get(row.right)
        if left is None or right is None:
            continue
        if row.junction == "break":
            breaks[left, right] = breaks.get((left, right), 0) | row.under
        else:
            after.setdefault(left, []).append((right, row.under))
            before.setdefault(right, []).append((left, row.under))
    return Joined(after, before, breaks)


def _check_through(
    report: DefectReport,
    allow: frozenset[str],
    glyphs: tuple[GlyphRecord, GlyphRecord, GlyphRecord],
    left: GlyphRecord,
    right: GlyphRecord,
    shift: int,
    kern: int,
) -> None:
    """Overlay the outer two of three glyphs, `left` and `right`, at `shift`, where the kerned break beside the middle one places them, and report the ink they share and the pixel edges they touch along when either is more than with no kern."""
    left_ink = _ink(left)
    right_ink = _ink(right)
    if (
        not left_ink
        or not right_ink
        or min(x for x, _y in right_ink) + shift > max(x for x, _y in left_ink) + 1
    ):
        return

    def placed(by: int) -> tuple[frozenset[tuple[int, int]], list[tuple[int, int]]]:
        moved = frozenset((x + by, y) for x, y in right_ink)
        shared = left_ink & moved
        right_only = moved - shared
        return shared, [
            (y, beside[1])
            for x, y in left_ink - shared
            for beside in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
            if beside in right_only
        ]

    shared, edges = placed(shift)
    if not shared and not edges:
        return
    shared_open, edges_open = placed(shift - kern)
    names = ":".join(glyph.name for glyph in glyphs)
    told = " + ".join(glyph.name for glyph in glyphs)
    if len(shared) > len(shared_open):
        _report(
            report,
            allow,
            f"contact:{names}:overlap:px{len(shared)}:kern{kern:+d}",
            f"{told}: a kern of {kern:+d} makes the outer two overlap at {sorted(shared)[:4]}",
        )
    if len(edges) > len(edges_open):
        _report(
            report,
            allow,
            f"contact:{names}:touch:edges{len(edges)}:kern{kern:+d}",
            f"{told}: a kern of {kern:+d} makes the outer two touch at rows {sorted({y for edge in edges for y in edge})}, pixel edges shared: {len(edges)}",
        )


@functools.lru_cache(maxsize=4096)
def _ink_of(bitmap: tuple[str, ...], y_offset: int) -> frozenset[tuple[int, int]]:
    height = len(bitmap)
    return frozenset(
        (x, y_offset + height - 1 - row)
        for row, line in enumerate(bitmap)
        for x, pixel in enumerate(line)
        if pixel == "#"
    )


def _ink(record: GlyphRecord) -> frozenset[tuple[int, int]]:
    """The record's ink pixels as `geometry.ink_cells` gives them, kept by drawing, since an edit overlays one glyph many times."""
    return _ink_of(tuple(record.bitmap), record.y_offset)


def _check_beyond(
    report: DefectReport,
    allow: frozenset[str],
    records: Mapping[CellId, GlyphRecord],
    values: Mapping[tuple[CellId, CellId], int],
    joined: Joined,
) -> None:
    """Check each kerned break of `values` for the letters it brings together from two places apart: each that joins the right cell's exit with the left cell, and each that joins the left cell's entry with the right one, where some combination of the stylistic sets reaches both the join and the break. A break no join row has, such as one across a ZWNJ, is met under any."""
    for (left, right), kern in values.items():
        if not kern:
            continue
        under = joined.breaks.get((left, right), -1)
        one, two = records[left], records[right]
        apart = _advance(one) + kern
        for cell, reached in joined.after.get(right, ()):
            beyond = records[cell]
            if reached & under and two.exit is not None and beyond.entry is not None:
                shift = apart + two.exit[0] - beyond.entry[0]
                _check_through(report, allow, (one, two, beyond), one, beyond, shift, kern)
        for cell, reached in joined.before.get(left, ()):
            beyond = records[cell]
            if reached & under and beyond.exit is not None and one.entry is not None:
                shift = apart + beyond.exit[0] - one.entry[0]
                _check_through(report, allow, (beyond, one, two), beyond, two, shift, kern)


def read_allow(path: Path) -> frozenset[str]:
    """Return the signatures a contact allow-list file (`engine/contact-allow.yaml`) blesses."""
    return frozenset(entry["signature"] for entry in yaml.safe_load(Path(path).read_text()) or ())


def check_kerned_breaks(
    allow: frozenset[str],
    records: Mapping[CellId, GlyphRecord],
    values: Mapping[tuple[CellId, CellId], int],
    copies: Mapping[CellId, GlyphRecord] | None = None,
    joined: Joined | None = None,
) -> DefectReport:
    """Check each break of `values` at its value, in pixels: the check the build's gates make of every kerned break, for the breaks a kern edit moves, which the review server's kern editor runs before it writes (`engine/review/kern_routes.py`). `copies` holds the cosmetic copies by the cell each redraws (`cosmetic_glyphs`), each checked in its cell's place. `joined` holds the letters that join each cell (`joined_cells`), and without it only the two cells of each break are checked."""
    report = DefectReport()
    for (left, right), value in values.items():
        _check_break(report, allow, records[left], records[right], value)
    if joined is not None:
        _check_beyond(report, allow, records, values, joined)
    _check_cosmetic_breaks(report, allow, records, values, copies or {})
    return report
