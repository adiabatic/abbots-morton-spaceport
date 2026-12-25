"""The kern editor's check of the breaks an edit moves, and the contact allow-list.

The defect gates check the decision and join tables and the realized glyph records before a build compiles a font. `ams-build` runs them in its glyph chain, and the opening comment of `engine/build-blood/defects.blood` specifies every gate and signature. The review server answers a kern edit without running a build, so `check_kerned_breaks` makes the gates' E-CONTACT check of a kerned break here, over the breaks the edit moves, and engine/test_glyph_chain_exec.py holds what it finds to the binary's findings over the same build.

A break stands where the font draws it: at the left glyph's compiled advance, plus the kern stage's value for the pair (`kern.KernResolution.member_values`). Ink that overlaps there is reported, and so is what the kern does to the ink the glyphs do not share: makes it touch, where a pixel of one has a pixel of the other directly beside, above or below it and not only at a corner, or carries the right glyph's past the left's on a row where no kern would leave it clear (`_check_kerned_ink`). A cosmetic copy (`cosmetic_glyphs`) takes its cell's place in the font under its set and kerns as its cell does, so each break of a cell with a copy is checked with the copy in that cell's place too, on either side and on both.

Every defect carries a signature, which names the kern and the size of the fault (`contact:L:R:overlap:px4:kern-2`, `contact:L:R:touch:edges3:kern-1`, `contact:L:R:past:px6:kern-4`). A defect whose signature is in the `allow` set (the reviewed entries of `engine/contact-allow.yaml`, which `read_allow` reads) is reported as blessed instead of as an error, so an entry blesses the contact at one kern and one size, and another is reported again.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Mapping

import yaml

from engine.pipeline import geometry
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, cosmetic_copies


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


def _check_break(
    report: DefectReport, allow: frozenset[str], left: GlyphRecord, right: GlyphRecord, kern: int
) -> None:
    """Overlay the two records at their offset in the font, the left's compiled advance plus `kern`, the kern stage's value for the pair, and report ink they share. At a nonzero kern, ink that the kern makes touch or carries past is reported too (`_check_kerned_ink`). A record with an explicit advance, as a kern glyph's is (`model.KernGlyph`), is compiled at exactly that advance. An unkerned break's signature names no kern."""
    advance = (
        left.advance_width
        if left.advance_width is not None
        else len(max(left.bitmap, key=len, default="")) + 2 - 1
    )  # the compile (`engine/build-blood/assembly.blood`) advances a Senior Quikscript letter with no explicit advance one pixel narrower than width + 2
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


def read_allow(path: Path) -> frozenset[str]:
    """Return the signatures a contact allow-list file (`engine/contact-allow.yaml`) blesses."""
    return frozenset(entry["signature"] for entry in yaml.safe_load(Path(path).read_text()) or ())


def check_kerned_breaks(
    allow: frozenset[str],
    records: Mapping[CellId, GlyphRecord],
    values: Mapping[tuple[CellId, CellId], int],
    copies: Mapping[CellId, GlyphRecord] | None = None,
) -> DefectReport:
    """Check each break of `values` at its value, in pixels: the check the build's gates make of every kerned break, for the breaks a kern edit moves, which the review server's kern editor runs before it writes (`engine/review/kern_routes.py`). `copies` holds the cosmetic copies by the cell each redraws (`cosmetic_glyphs`), each checked in its cell's place."""
    report = DefectReport()
    for (left, right), value in values.items():
        _check_break(report, allow, records[left], records[right], value)
    _check_cosmetic_breaks(report, allow, records, values, copies or {})
    return report
