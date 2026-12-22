"""The defect gates over the alphabet.

`run_gates` checks the decision and join tables and the realized glyph records before any font exists. Errors fail the build and flags are only reported. The build runs the build crate's port of these gates (`engine/build-rs/src/defects.rs`, in its glyph chain), and this module runs them for the scratch build (`run_build._run_defect_gates`) and checks kerned breaks for the review server's kern routes (`check_kerned_breaks`). Every defect carries a signature. A defect whose signature is in the `allow` set (the reviewed entries of `engine/contact-allow.yaml`) is reported as blessed instead of as an error or flag. The dead-policy check produces lists, not defects, and takes no allow set.

A signature names its fault's size where an edit to a drawing can make the same fault worse, so an allow-list entry blesses the fault as large as it was reviewed, and a larger or a smaller one is asked about again: the pixels of a dangle (`dangle:G:exit:baseline:reach2`) and the blank between them and the rest of the letter, when there is any (`dangle:G:exit:baseline:reach2:apart1`), an anchor's distance from its ink (`anchor:G:exit:off+1`, or `no-ink`), a junction's gap (`unrealized:L:R:baseline:gap-1`, or, where a side has no ink on the junction row, the smallest gap of any row, `unrealized:L:R:baseline:unread:gap-1`), an extension (`band:L:R:baseline:3`), the pixels of an overlap (`contact:L:R:overlap:px4`), and the pixel edges a kern makes touch and the pixels it carries one letter past the other (`contact:L:R:touch:edges3:kern-1`, `contact:L:R:past:px6:kern-4`). A joined pair's contact at a row (`contact:L:R:y1`) carries none: the row either touches or does not, one more row is a finding of its own, and ink that goes on into the neighbor's is an overlap.

`tables_by_config` maps each feature configuration to a `(DecisionTable, JoinTable)` pair, as `kernel_exec.build_tables` returns, or to one object that serves as both. From the decision side this module reads `cited_provenance` and each rule's `provenance`, for the dead-policy check. From the join table it reads `rows`. Each row gives `left` and `right` (a CellId, a cell label or glyph name, or None at a boundary), the join height under `join`, `junction`, or `height` (None or "break" for a break), and `extension`, the summed connector pixels on the junction.

The extension-band check is coarse because a join row does not say which extend record applied. A junction with a positive summed extension is checked against every band that an extend record on either rune declares at the junction's side and height, whatever its `when:`. An extension below every band, or on a junction where no record declares a band, is an error. Any other extension outside every band is a flag.

E-CONTACT places a break where the font draws it: the left glyph's compiled advance less the Senior tightening's pixel, plus the kern stage's value for the pair (`kern.KernResolution.member_values`, passed as `kern`). Ink that overlaps at a break is reported, and at a kerned one so is what the kern does to the ink the glyphs do not share: makes it touch, where a pixel of one has a pixel of the other directly beside, above or below it and not only at a corner, or carries the right glyph's past the left's on a row where no kern would leave it clear (`_check_kerned_ink`). A kerned break's signature names its kern (`contact:L:R:overlap:px4:kern-2`), so an allow-list entry blesses the contact at one value and another kern of the same pair is reported again. The breaks a kern record moves that no join row records (the pairs across a ZWNJ and the ss10 overlay's pairs) are checked the same way, from the cell records `glyphs` holds and the overlay source records the stage realized (`extra_records`). A cosmetic copy (`cosmetic_glyphs`) takes its cell's place in the font under its set and kerns as its cell does, so each kerned break of a cell with a copy is checked with the copy in that cell's place too, on either side and on both.

The allow-list signatures no finding matched are listed (`DefectReport.unmatched_allows`) and counted in a note, and are never an error: a finding may have gone with an edit to a drawing, or its letters may be outside a narrowed alphabet. They are listed because a later edit that draws the finding again would be blessed unread.

E-ANCHOR is checked only here. `_check_anchors` checks the live, non-exempt sides of every realized record against the drawing that record ships. `_check_coverage_only_anchors` checks the `selectable: false` rows, which realize into no cell, against their stance's base drawing. A row's `x_off_convention` flag exempts that side alone, and a `trim` adjustment exempts the side it trimmed. An `anchor:` signature in the allow set blesses an E-ANCHOR finding like any other.

The crate runs one gate that this module does not, E-ADJUSTMENT (`check_adjustments`), which holds each glyph whose name carries `ext`, `con` or `trim` tokens to the drawing without them, changed by the tokens' pixels in the name's order and by nothing else.

The dead-policy check splits unexercised records by scope. A record is exercised when its provenance is cited. The settlement engine cites the provenance of every record that fired while tabulating a configuration (refusals that removed a candidate, including inside the lookahead closure, unlocks that granted a capability, row scopes that admitted a side, and extends, contracts, prefers, and resolves that shaped a committed cell), and the table exposes them as `DecisionTable.cited_provenance`. Rule and join-row provenance strings are added to the cited set too. An unexercised record is waiting on an absent family when one of its `when:` conditions names only families that are not modeled runes, as happens under a narrowed alphabet (the alphabet switch, `spec_load.RUNES_ENV`, or the fixture spec). A row scope is waiting on an absent family when every one of its conditions names only such families. Otherwise the record or scope is unused: it waits on no absent family and still never fires. `run_build` writes both lists to `pipeline_summary.json`, as `waiting_on_absent_family` and `unused_records`, and neither fails the build.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Iterable, Mapping

import yaml

from engine.pipeline.model import (
    CellId,
    Condition,
    GlyphRecord,
    PolicyRecord,
    ResolvedSpec,
    Unlock,
    When,
    cosmetic_copies,
)
from engine.pipeline import geometry


@dataclass(frozen=True)
class Defect:
    code: str
    signature: str
    message: str


@dataclass
class DefectReport:
    errors: list[Defect] = field(default_factory=list)
    flags: list[Defect] = field(default_factory=list)
    blessed: list[Defect] = field(default_factory=list)
    waiting_on_absent_family: list[str] = field(default_factory=list)
    unused_records: list[str] = field(default_factory=list)
    unmatched_allows: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def fail_if_broken(self) -> None:
        if self.errors:
            lines = [f"{d.code} [{d.signature}]: {d.message}" for d in self.errors]
            raise AssertionError("defect gates failed:\n" + "\n".join(lines))


def _decision_and_joins(value) -> tuple[object, object]:
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return value[0], value[1]
    return value, value


def _join_rows(joins) -> Iterable:
    return getattr(joins, "rows", ())


def _row_join(row):
    for attribute in ("join", "junction", "height"):
        if hasattr(row, attribute):
            value = getattr(row, attribute)
            return None if value in (None, "break") else value
    return None


def _cell_label(cell: CellId) -> str:
    """The cell's label with heights as names (`en-baseline`). `_endpoint_index` also indexes the `settle.cell_label` form, with heights as y values."""
    parts = [cell.rune, cell.stance]
    if cell.entry is not None:
        parts.append(f"en-{cell.entry}")
    if cell.exit is not None:
        parts.append(f"ex-{cell.exit}")
    parts.extend(cell.adjustments)
    return ".".join(parts)


def _endpoint_index(glyphs: Mapping[CellId, GlyphRecord]) -> dict[str, CellId]:
    index: dict[str, CellId] = {}
    for cell, record in glyphs.items():
        index[record.name] = cell
        index[_cell_label(cell)] = cell
        label = [cell.rune, cell.stance]
        if cell.entry is not None:
            label.append(f"en-y{geometry.HEIGHT_Y.get(cell.entry, cell.entry)}")
        if cell.exit is not None:
            label.append(f"ex-y{geometry.HEIGHT_Y.get(cell.exit, cell.exit)}")
        label.extend(cell.adjustments)
        index[".".join(label)] = cell
    return index


def _resolve_endpoint(value, glyphs: Mapping[CellId, GlyphRecord], index: dict[str, CellId]) -> CellId | None:
    if value is None:
        return None
    if isinstance(value, CellId):
        return value if value in glyphs else None
    return index.get(str(value))


def _report(
    report: DefectReport, allow: frozenset[str], code: str, signature: str, message: str, error: bool
) -> None:
    defect = Defect(code, signature, message)
    if signature in allow:
        report.blessed.append(defect)
    elif error:
        report.errors.append(defect)
    else:
        report.flags.append(defect)


def _offset(anchor: int, ink: int | None) -> str:
    """An anchor's distance from the ink it is held to, as its signature names it: `off+1` for an anchor one pixel right of the ink, `no-ink` for a row with none."""
    return "no-ink" if ink is None else f"off{anchor - ink:+d}"


def _check_dangle(report: DefectReport, allow: frozenset[str], glyphs: Mapping[CellId, GlyphRecord]) -> None:
    for cell, record in glyphs.items():
        for side, height in record.safety_checks:
            if not geometry.verify_unjoined_safe(record, side, height):
                apart = geometry.reach_apart(record, side, height)
                _report(
                    report,
                    allow,
                    "E-DANGLE",
                    f"dangle:{record.name}:{side}:{height}:reach{geometry.reaching_ink(record, side, height)}{f':apart{apart}' if apart else ''}",
                    f"{cell}: declined {side} at {height} has reaching ink and no unjoined binding",
                    error=True,
                )


def _check_anchors(report: DefectReport, allow: frozenset[str], glyphs: Mapping[CellId, GlyphRecord]) -> None:
    for cell, record in glyphs.items():
        if record.entry is not None and "entry" not in record.convention_exempt:
            span = geometry.ink_span(record.bitmap, record.y_offset, record.entry[1])
            if span is None or span[0] != record.entry[0]:
                _report(
                    report,
                    allow,
                    "E-ANCHOR",
                    f"anchor:{record.name}:entry:{_offset(record.entry[0], span[0] if span else None)}",
                    f"{cell}: entry anchor x={record.entry[0]} but leftmost ink at y={record.entry[1]} is {span[0] if span else 'absent'}",
                    error=True,
                )
        if record.exit is not None and "exit" not in record.convention_exempt:
            y = record.exit[1] if record.exit_ink_y is None else record.exit_ink_y
            span = geometry.ink_span(record.bitmap, record.y_offset, y)
            if span is None or span[1] + 1 != record.exit[0]:
                _report(
                    report,
                    allow,
                    "E-ANCHOR",
                    f"anchor:{record.name}:exit:{_offset(record.exit[0], span[1] + 1 if span else None)}",
                    f"{cell}: exit anchor x={record.exit[0]} but rightmost ink + 1 at y={y} is {span[1] + 1 if span else 'absent'}",
                    error=True,
                )


def _check_coverage_only_anchors(report: DefectReport, allow: frozenset[str], spec: ResolvedSpec) -> None:
    """Check the entry anchor of every declared `selectable: false` row against the stance's base drawing. Such a row realizes into no cell, because settlement never offers it, so `_check_anchors` never sees it; its anchor reaches GPOS only as `GlyphRecord.entry_curs_only`. Rows added by unlocks are always selectable, so only declared rows are checked."""
    for rune_name, rune in spec.runes.items():
        for stance in rune.stances.values():
            for height, row in stance.surface.entries.items():
                if row.selectable or row.x_off_convention:
                    continue
                y = spec.registry.heights[height]
                span = geometry.ink_span(stance.bitmap.rows, stance.bitmap.y_offset, y)
                if span is None or span[0] != row.x:
                    _report(
                        report,
                        allow,
                        "E-ANCHOR",
                        f"anchor:{rune_name}.{stance.name}.en-{height}:coverage-only:{_offset(row.x, span[0] if span else None)}",
                        f"{rune_name}.{stance.name} entry {height} (selectable: false) anchor x={row.x} but leftmost ink at y={y} is {span[0] if span else 'absent'}",
                        error=True,
                    )


def _check_joins(
    report: DefectReport,
    allow: frozenset[str],
    spec: ResolvedSpec,
    tables_by_config: Mapping,
    glyphs: Mapping[CellId, GlyphRecord],
    kern: Mapping[tuple[CellId, CellId], int] | None = None,
    extra_records: Mapping[CellId, GlyphRecord] | None = None,
) -> None:
    kern = kern or {}
    seen: set[tuple] = set()
    checked_breaks: set[tuple[CellId, CellId]] = set()
    index = _endpoint_index(glyphs)
    for config, value in tables_by_config.items():
        _decision, joins = _decision_and_joins(value)
        for row in _join_rows(joins):
            left = _resolve_endpoint(getattr(row, "left", None), glyphs, index)
            right = _resolve_endpoint(getattr(row, "right", None), glyphs, index)
            join = _row_join(row)
            extension = getattr(row, "extension", 0) or 0
            key = (left, right, join, extension)
            if key in seen:
                continue
            seen.add(key)
            if left is None or right is None:
                continue
            left_record = glyphs.get(left)
            right_record = glyphs.get(right)
            if join is not None and left_record is not None and right_record is not None:
                junction = f"unrealized:{left_record.name}:{right_record.name}:{join}"
                try:
                    gap = geometry.junction_gap(left_record, right_record, join)
                except geometry.GeometryError as error:
                    nearest = geometry.nearest_gap(left_record, right_record)
                    _report(
                        report,
                        allow,
                        "E-UNREALIZED",
                        f"{junction}:unread{'' if nearest is None else f':gap{nearest:+d}'}",
                        f"{left} -> {right}: {error}",
                        error=True,
                    )
                else:
                    if gap != 0:
                        _report(
                            report,
                            allow,
                            "E-UNREALIZED",
                            f"{junction}:gap{gap:+d}",
                            f"{left} -> {right} at {join}: gap {gap}, want 0",
                            error=True,
                        )
                _check_band(report, allow, spec, left, right, join, extension)
            if left_record is not None and right_record is not None:
                if join is None:
                    checked_breaks.add((left, right))
                _check_contact(
                    report,
                    allow,
                    left_record,
                    right_record,
                    join,
                    0 if join is not None else kern.get((left, right), 0),
                )
    records = {**(extra_records or {}), **glyphs}
    for (left, right), value in sorted(kern.items(), key=lambda item: (repr(item[0][0]), repr(item[0][1]))):
        if (left, right) in checked_breaks:
            continue
        left_record = records.get(left)
        right_record = records.get(right)
        if left_record is not None and right_record is not None:
            _check_contact(report, allow, left_record, right_record, None, value)
    _check_cosmetic_breaks(report, allow, records, kern, cosmetic_glyphs(spec, glyphs))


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
                _check_contact(report, allow, left_record, right_record, None, value)


def _check_band(report, allow, spec: ResolvedSpec, left: CellId, right: CellId, join, extension: int) -> None:
    if extension <= 0:
        return
    bands: list[tuple[int, int]] = []
    for rune_name, side_key, height in ((left.rune, "exit", join), (right.rune, "entry", join)):
        rune = spec.runes.get(rune_name)
        if rune is None:
            continue
        for record in rune.policy.extend:
            if getattr(record, side_key) != height:
                continue
            band = record.ok
            if band is None:
                assert record.by is not None
                band = (record.by, record.by)
            bands.append(band)
    if not bands:
        _report(
            report,
            allow,
            "E-EXTENSION-BAND",
            f"band:{left}:{right}:{join}:{extension}",
            f"{left} -> {right}: junction carries extension {extension} but neither rune declares an extend at that side and height",
            error=True,
        )
        return
    if any(lo <= extension <= hi for lo, hi in bands):
        return
    too_short = extension < min(lo for lo, _hi in bands)
    _report(
        report,
        allow,
        "E-EXTENSION-BAND",
        f"band:{left}:{right}:{join}:{extension}",
        f"{left} -> {right}: extension {extension} outside every authored band {sorted(bands)}",
        error=too_short,
    )


def _check_contact(report, allow, left: GlyphRecord, right: GlyphRecord, join, kern: int = 0) -> None:
    """Overlay the two records at their offset in the font and report ink they share as E-CONTACT. A join is placed by its anchors, and side-by-side ink at any row other than the junction row is reported too. A break is placed at the left's compiled advance plus `kern`, the kern stage's value for the pair, and at a nonzero one ink that the kern makes touch or carries past is reported too (`_check_kerned_ink`). A record with an explicit advance, as a kern glyph's is (`model.KernGlyph`), is compiled at exactly that advance. A kerned break's signature ends in its kern (`contact:L:R:overlap:px4:kern-2`), so a bless covers the contact at that kern and not at another; a join's signature and an unkerned break's carry none."""
    if join is not None:
        if left.exit is None or right.entry is None:
            return
        offset = left.exit[0] - right.entry[0]
        junction_y = left.exit[1]
    else:
        advance = (
            left.advance_width
            if left.advance_width is not None
            else len(max(left.bitmap, key=len, default="")) + 2 - 1
        )  # the compile (engine/build-rs/src/assembly.rs) advances a Senior Quikscript letter with no explicit advance one pixel narrower than width + 2
        offset = advance + kern
        junction_y = None
    left_ink = geometry.ink_cells(left)
    right_ink = geometry.ink_cells(right, x_origin=offset)
    overlap = left_ink & right_ink
    if overlap:
        kerned = f":kern{kern:+d}" if join is None and kern else ""
        _report(
            report,
            allow,
            "E-CONTACT",
            f"contact:{left.name}:{right.name}:overlap:px{len(overlap)}{kerned}",
            f"{left.name} + {right.name}: ink overlap at {sorted(overlap)[:4]}",
            error=True,
        )
    if junction_y is None:
        if kern:
            _check_kerned_ink(report, allow, left, right, kern, left_ink, right_ink)
        return
    for y in sorted({y for x, y in left_ink if y != junction_y and (x + 1, y) in right_ink}):
        _report(
            report,
            allow,
            "E-CONTACT",
            f"contact:{left.name}:{right.name}:y{y}",
            f"{left.name} + {right.name}: off-anchor ink contact at y={y} (junction is y={junction_y})",
            error=True,
        )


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
            "E-CONTACT",
            f"contact:{left.name}:{right.name}:touch:edges{len(edges)}:kern{kern:+d}",
            f"{left.name} + {right.name}: a kern of {kern:+d} makes the ink touch at rows {sorted({y for edge in edges for y in edge})}, pixel edges shared: {len(edges)}",
            error=True,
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
            "E-CONTACT",
            f"contact:{left.name}:{right.name}:past:px{sum(past.values())}:kern{kern:+d}",
            f"{left.name} + {right.name}: a kern of {kern:+d} carries the right glyph's ink past the left's at rows {list(past)}, pixels past: {sum(past.values())}",
            error=True,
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
    """Place each break of `values` at the left record's compiled advance plus its value and report ink that the two records share, or that the value makes touch or carries past, as E-CONTACT, blessed when `allow` holds its signature: the check `run_gates` makes of every kerned break, for the breaks a kern edit moves, which the review server's kern editor runs before it writes (`engine/review/kern_routes.py`). `copies` holds the cosmetic copies by the cell each redraws (`cosmetic_glyphs`), each checked in its cell's place as `run_gates` checks it."""
    report = DefectReport()
    for (left, right), value in values.items():
        _check_contact(report, allow, records[left], records[right], None, value)
    _check_cosmetic_breaks(report, allow, records, values, copies or {})
    return report


def _condition_positive_families(spec: ResolvedSpec, rune_name: str, condition: Condition) -> set[str]:
    """The families a condition requires: its family literals plus the members of the classes and groups it names. `except:` entries only narrow this set, so they are not collected."""
    families = set(condition.family)
    rune = spec.runes.get(rune_name)
    for klass in condition.klass:
        members = spec.registry.predicate_classes.get(klass)
        if members is None and rune is not None:
            members = rune.policy.groups.get(klass)
        families.update(members or ())
    return families


def _when_axes(spec: ResolvedSpec, rune_name: str, when: When | None) -> list[set[str]]:
    """One required-family set per family-constrained condition of a `when:` (left, right, and each `then:` hop). A record can fire only when every set has a modeled member, so one set with no modeled member leaves the record waiting on an absent family."""
    axes: list[set[str]] = []
    if when is None:
        return axes
    for condition in (when.left, when.right):
        while condition is not None:
            positive = _condition_positive_families(spec, rune_name, condition)
            if positive:
                axes.append(positive)
            condition = condition.then
    return axes


def _check_dead_policy(report: DefectReport, spec: ResolvedSpec, tables_by_config: Mapping) -> None:
    cited: set[str] = set()
    for value in tables_by_config.values():
        decision, joins = _decision_and_joins(value)
        cited.update(str(item) for item in getattr(decision, "cited_provenance", ()) or ())
        for rule in getattr(decision, "rules", ()):
            for item in getattr(rule, "provenance", ()) or ():
                cited.add(str(item))
        for row in _join_rows(joins):
            for item in getattr(row, "provenance", ()) or ():
                cited.add(str(item))

    modeled = set(spec.runes)

    def classify(rune_name: str, label: str, when: When | None, provenance) -> None:
        if provenance is not None and str(provenance) in cited:
            return
        axes = _when_axes(spec, rune_name, when)
        empty_axes = [axis for axis in axes if not (axis & modeled)]
        if empty_axes:
            partners = sorted(set().union(*empty_axes) - modeled)
            report.waiting_on_absent_family.append(f"{label} (partners: {', '.join(partners)})")
        else:
            report.unused_records.append(label)

    for rune_name, rune in spec.runes.items():
        for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
            for record in getattr(rune.policy, kind):
                assert isinstance(record, PolicyRecord)
                label = str(record.provenance) if record.provenance else f"{rune_name}.policy.{kind}"
                classify(rune_name, label, record.when, record.provenance)
        for stance in rune.stances.values():
            for side_name, rows in (("entries", stance.surface.entries), ("exits", stance.surface.exits)):
                for height, row in rows.items():
                    if not row.scope:
                        continue
                    label = f"{rune_name}.{stance.name}.{side_name}.{height}.scope"
                    if row.provenance is not None and str(row.provenance) in cited:
                        continue
                    # Scope conditions are an OR list: the row is admittable in-alphabet if any condition is family-unconstrained or names a modeled family.
                    positives = [
                        _condition_positive_families(spec, rune_name, condition) for condition in row.scope
                    ]
                    if all(positive and not (positive & modeled) for positive in positives):
                        partners = sorted(set().union(*positives) - modeled)
                        report.waiting_on_absent_family.append(f"{label} (partners: {', '.join(partners)})")
                    elif label not in cited:
                        report.unused_records.append(label)
            for unlock in stance.surface.unlocks:
                assert isinstance(unlock, Unlock)
                label = (
                    str(unlock.provenance)
                    if unlock.provenance
                    else f"{rune_name}.{stance.name}.unlocks.{unlock.feature}"
                )
                classify(rune_name, label, unlock.when, unlock.provenance)


def run_gates(
    spec: ResolvedSpec,
    tables_by_config: Mapping,
    glyphs: Mapping[CellId, GlyphRecord],
    allow: frozenset[str] = frozenset(),
    kern: Mapping[tuple[CellId, CellId], int] | None = None,
    extra_records: Mapping[CellId, GlyphRecord] | None = None,
) -> DefectReport:
    """Run every gate. `kern` maps each break a kern record moves to its value in pixels (`kern.KernResolution.member_values`) and `extra_records` holds the records of the cells such a break names that `glyphs` does not (the overlay's source cells the kern stage realized), so E-CONTACT places every kerned break where the font draws it."""
    report = DefectReport()
    _check_dangle(report, allow, glyphs)
    _check_anchors(report, allow, glyphs)
    _check_coverage_only_anchors(report, allow, spec)
    _check_joins(report, allow, spec, tables_by_config, glyphs, kern, extra_records)
    _check_dead_policy(report, spec, tables_by_config)
    report.notes.append(
        f"gates ran over {len(glyphs)} glyphs and {len(tables_by_config)} configurations; "
        f"{len(report.errors)} errors, {len(report.flags)} flags, {len(report.blessed)} blessed"
    )
    report.unmatched_allows = sorted(allow - {defect.signature for defect in report.blessed})
    if report.unmatched_allows:
        report.notes.append(
            f"{len(report.unmatched_allows)} of {len(allow)} allow-list signatures match no finding"
        )
    return report
