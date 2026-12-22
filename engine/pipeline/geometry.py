"""Per-cell bitmap and anchor realization.

`realize` turns a CellPlan and its adjustments into a GlyphRecord in this order. The starting drawing is the plan's bitmap binding, which `surface.resolve_cell` takes from an explicit `cells:` row first, then from a side binding, and otherwise leaves as the base bitmap. Stubs are then inked or blanked on each live side. The anchors start at the plan's override x or the stance's declared row x. The adjustment tokens (grammar in `model.parse_adjustment`) then apply, `locked` and `bind` first and then the rest, each group in token order, so an extension, a contraction or a trim on either side redraws the bound bitmap and is not lost to it: `ext` and `con` add or remove connector ink and shift the anchors to match, `trim` removes ink and leaves the anchor where it was, `bind` swaps in another bitmap and re-places both anchors by convention (`entry.x = min_ink_x_at_entry_y`, `exit.x = max_ink_x_at_exit_y + 1`), and `locked` drops the entry anchor. Binds of two different bitmaps on one cell are refused. A row's `x_off_convention` flag exempts its own side of E-ANCHOR and no other. A `trim` adjustment exempts the side it trims, because its anchor stays where the pre-trim ink put it.

`junction_gap` is the gap arithmetic of the E-UNREALIZED defect gate over two realized records. `verify_unjoined_safe` checks an `unjoined: safe` claim, `reaching_ink` counts the pixels that break one and `reach_apart` says how far they stand from the rest of the letter. `nearest_gap` measures a join whose junction gap cannot be read.
"""

from __future__ import annotations

import hashlib

from engine.pipeline.model import (
    Bitmap,
    CellId,
    CellPlan,
    GlyphRecord,
    Height,
    ResolvedSpec,
    Stance,
    parse_adjustment,
)

PIXEL = 50
INK_X_OFFSET = 1
MAX_GLYPH_NAME_BYTES = 63

# A copy of the height table in glyph_data/script.yaml, so junction_gap and verify_unjoined_safe can take height names without a registry.
HEIGHT_Y = {"baseline": 0, "x-height": 5, "y6": 6, "top": 8}


class GeometryError(Exception):
    pass


def _height_y(height: Height | int) -> int:
    if isinstance(height, int):
        return height
    try:
        return HEIGHT_Y[height]
    except KeyError:
        raise GeometryError(f"unknown height {height!r}") from None


def _grid(bitmap: Bitmap) -> list[list[str]]:
    width = bitmap.width
    return [list(row.ljust(width)) for row in bitmap.rows]


def _rows(grid: list[list[str]]) -> tuple[str, ...]:
    return tuple("".join(cells) for cells in grid)


def _row_index(grid: list[list[str]], y: int, y_offset: int) -> int | None:
    index = len(grid) - 1 - (y - y_offset)
    if 0 <= index < len(grid):
        return index
    return None


def _ink_span(grid: list[list[str]], y: int, y_offset: int) -> tuple[int, int] | None:
    index = _row_index(grid, y, y_offset)
    if index is None:
        return None
    cols = [x for x, cell in enumerate(grid[index]) if cell == "#"]
    if not cols:
        return None
    return (min(cols), max(cols))


def ink_span(bitmap_rows: tuple[str, ...], y_offset: int, y: int) -> tuple[int, int] | None:
    """(min ink x, max ink x) at glyph-space y, or None when the row has no ink or is outside the drawing."""
    bitmap = Bitmap(bitmap_rows, y_offset)
    return _ink_span(_grid(bitmap), y, y_offset)


def _base_live_exit(stance) -> Height | None:
    """The exit height whose connector ink is part of the stance's base drawing, which an unjoined binding to another bitmap marks. None when no exit, or more than one, declares such a binding."""
    live = [height for height, row in stance.surface.exits.items() if row.unjoined not in (None, "safe")]
    return live[0] if len(live) == 1 else None


def isolated_cell(spec: ResolvedSpec, rune_name: str) -> CellId:
    """The cell the raw cmap glyph renders: the default stance with no entry, and with the exit whose ink the base drawing carries."""
    rune = spec.runes[rune_name]
    default = rune.default_stance
    return CellId(rune_name, default, None, _base_live_exit(rune.stances[default]), ())


def display_name(spec: ResolvedSpec, cell: CellId) -> str:
    """The compiled glyph name for a cell. The isolated cell (the raw cmap glyph) gets the bare rune name. Any other cell joins the rune, a non-default stance, the anchor heights as y values, an `ex-wd` marker when the cell has no exit but the base drawing does, and the adjustments. A name over 63 bytes is cut and ends in a hash of the full name."""
    rune = spec.runes[cell.rune]
    if cell == isolated_cell(spec, cell.rune):
        return cell.rune
    parts = [cell.rune]
    if len(rune.stances) > 1 and cell.stance != rune.default_stance:
        parts.append(cell.stance)
    if cell.entry is not None:
        parts.append(f"en-y{spec.registry.y_of(cell.entry)}")
    if cell.exit is not None:
        parts.append(f"ex-y{spec.registry.y_of(cell.exit)}")
    elif _base_live_exit(rune.stances[cell.stance]) is not None:
        parts.append("ex-wd")
    parts.extend(cell.adjustments)
    name = ".".join(parts)
    if len(name.encode()) > MAX_GLYPH_NAME_BYTES:
        digest = hashlib.sha1(name.encode()).hexdigest()[:12]
        head = name.encode()[: MAX_GLYPH_NAME_BYTES - 13].decode(errors="ignore")
        name = f"{head}.{digest}"
    return name


def _apply_stub(grid: list[list[str]], y_offset: int, y: int, cols: tuple[int, ...], present: bool) -> None:
    index = _row_index(grid, y, y_offset)
    if index is None:
        raise GeometryError(f"stub row y={y} is outside the bitmap")
    for col in cols:
        while col >= len(grid[index]):
            for row in grid:
                row.append(" ")
        grid[index][col] = "#" if present else " "


def _extend_right(grid: list[list[str]], y_offset: int, y: int, amount: int) -> None:
    span = _ink_span(grid, y, y_offset)
    if span is None:
        raise GeometryError(f"cannot extend an exit at y={y}: no ink at that row")
    _, max_x = span
    new_width = max(len(grid[0]), max_x + 1 + amount)
    for row in grid:
        row.extend(" " * (new_width - len(row)))
    index = _row_index(grid, y, y_offset)
    assert index is not None
    for col in range(max_x + 1, max_x + 1 + amount):
        grid[index][col] = "#"


def _extend_left(grid: list[list[str]], y_offset: int, y: int, amount: int) -> None:
    span = _ink_span(grid, y, y_offset)
    if span is None:
        raise GeometryError(f"cannot extend an entry at y={y}: no ink at that row")
    min_x, _ = span
    for row in grid:
        for _ in range(amount):
            row.insert(0, " ")
    index = _row_index(grid, y, y_offset)
    assert index is not None
    for col in range(min_x, min_x + amount):
        grid[index][col] = "#"


def _blank_edge_ink(grid: list[list[str]], y_offset: int, y: int, amount: int, side: str) -> None:
    span = _ink_span(grid, y, y_offset)
    if span is None:
        raise GeometryError(f"cannot remove ink at y={y}: no ink at that row")
    index = _row_index(grid, y, y_offset)
    assert index is not None
    cols = [x for x, cell in enumerate(grid[index]) if cell == "#"]
    if len(cols) < amount:
        raise GeometryError(f"cannot remove {amount} ink pixels at y={y}: only {len(cols)} present")
    victims = cols[:amount] if side == "en" else cols[-amount:]
    for col in victims:
        grid[index][col] = " "


def _convention_anchor(grid: list[list[str]], y_offset: int, y: int, side: str) -> tuple[int, int]:
    span = _ink_span(grid, y, y_offset)
    if span is None:
        raise GeometryError(f"cannot place a {side} anchor by convention at y={y}: no ink at that row")
    return (span[0], y) if side == "en" else (span[1] + 1, y)


def _stance_of(spec: ResolvedSpec, cell: CellId) -> Stance:
    try:
        return spec.runes[cell.rune].stances[cell.stance]
    except KeyError:
        raise GeometryError(f"cell {cell} names an unknown rune or stance") from None


def realize(
    spec: ResolvedSpec,
    plan: CellPlan,
    adjustments: tuple[str, ...] = (),
    name: str | None = None,
) -> GlyphRecord:
    cell = plan.cell
    stance = _stance_of(spec, cell)
    effective = adjustments or cell.adjustments
    if plan.bitmap is not None:
        try:
            bitmap = stance.bitmaps[plan.bitmap]
        except KeyError:
            raise GeometryError(f"cell {cell} binds unknown bitmap {plan.bitmap!r}") from None
    else:
        bitmap = stance.bitmap
    grid = _grid(bitmap)
    y_offset = bitmap.y_offset

    if plan.entry_stub is not None and cell.entry is not None:
        present = plan.entry_stub.inks_when == "joined"
        _apply_stub(grid, y_offset, _height_y(cell.entry), plan.entry_stub.cols, present)
    if plan.exit_stub is not None and cell.exit is not None:
        present = plan.exit_stub.inks_when == "joined"
        _apply_stub(grid, y_offset, _height_y(cell.exit), plan.exit_stub.cols, present)

    entry_anchor: tuple[int, int] | None = None
    exit_anchor: tuple[int, int] | None = None
    if cell.entry is not None:
        entry_y = _height_y(cell.entry)
        entry_x = plan.entry_x
        if entry_x is None:
            row = stance.surface.entries.get(cell.entry)
            if row is None:
                raise GeometryError(f"cell {cell} enters at {cell.entry} but the stance declares no such row")
            entry_x = (
                row.joined_x
                if (row.joined is not None and plan.bitmap == row.joined and row.joined_x is not None)
                else row.x
            )
        entry_anchor = (entry_x, entry_y)
    if cell.exit is not None:
        exit_y = _height_y(cell.exit)
        exit_x = plan.exit_x
        if exit_x is None:
            row = stance.surface.exits.get(cell.exit)
            if row is None:
                raise GeometryError(f"cell {cell} exits at {cell.exit} but the stance declares no such row")
            exit_x = row.x
        exit_anchor = (exit_x, exit_y)

    entry_curs_only = plan.entry_curs_only
    convention_exempt: list[str] = list(plan.convention_exempt)

    parsed_tokens = [(token, parse_adjustment(token)) for token in effective]
    binding: tuple[str, object] | None = None
    for token, parsed in parsed_tokens:
        if parsed[0] != "bind":
            continue
        if binding is not None and binding[1] != parsed[2]:
            raise GeometryError(
                f"adjustments {binding[0]!r} and {token!r} on {cell} bind two drawings, and a cell draws one: narrow one of the two records' `when:`, or have both bind one bitmap, since a `cells:` row does not override a policy record's `bind:`"
            )
        binding = (token, parsed[2])
    for token, parsed in sorted(parsed_tokens, key=lambda item: item[1][0] not in ("locked", "bind")):
        if parsed[0] == "locked":
            entry_anchor = None
            continue
        op, side, argument = parsed
        if op == "bind":
            assert isinstance(argument, str)
            try:
                bound = stance.bitmaps[argument]
            except KeyError:
                raise GeometryError(
                    f"adjustment {token!r} on {cell} names unknown bitmap {argument!r}"
                ) from None
            grid = _grid(bound)
            y_offset = bound.y_offset
            if entry_anchor is not None:
                entry_anchor = _convention_anchor(grid, y_offset, entry_anchor[1], "en")
            if exit_anchor is not None:
                exit_anchor = _convention_anchor(grid, y_offset, exit_anchor[1], "ex")
            continue
        assert isinstance(argument, int)
        anchor = entry_anchor if side == "en" else exit_anchor
        if anchor is None:
            raise GeometryError(f"adjustment {token!r} on {cell} targets a side with no live anchor")
        y = anchor[1]
        if op == "ext":
            if side == "ex":
                _extend_right(grid, y_offset, y, argument)
                exit_anchor = (anchor[0] + argument, y)
            else:
                _extend_left(grid, y_offset, y, argument)
                if exit_anchor is not None:
                    exit_anchor = (exit_anchor[0] + argument, exit_anchor[1])
                if entry_curs_only is not None:
                    entry_curs_only = (entry_curs_only[0] + argument, entry_curs_only[1])
        elif op == "con":
            _blank_edge_ink(grid, y_offset, y, argument, side)
            if side == "ex":
                exit_anchor = (anchor[0] - argument, y)
            else:
                entry_anchor = (anchor[0] + argument, y)
        elif op == "trim":
            _blank_edge_ink(grid, y_offset, y, argument, side)
            convention_exempt.append("entry" if side == "en" else "exit")
        else:
            raise GeometryError(f"unrecognized adjustment {token!r}")

    return GlyphRecord(
        name=name if name is not None else display_name(spec, cell),
        bitmap=_rows(grid),
        y_offset=y_offset,
        entry=entry_anchor,
        exit=exit_anchor,
        entry_curs_only=entry_curs_only,
        exit_ink_y=plan.exit_ink_y,
        convention_exempt=tuple(dict.fromkeys(convention_exempt)),
        safety_checks=plan.safety_checks,
        provenance=str(cell),
    )


def junction_gap(left: GlyphRecord, right: GlyphRecord, height: Height | int) -> int:
    """The number of blank pixels between the left glyph's last ink and the right glyph's first ink at the junction row, with the two anchors aligned. 0 means the join closes and a negative count means overlap. When the left record has an `exit_ink_y`, its ink is read at that row, because its anchor sits off the stroke's own row (·They's hook reaches the baseline anchor from y=-1)."""
    y = _height_y(height)
    if left.exit is None or right.entry is None:
        raise GeometryError("junction_gap needs a live exit on the left and a live entry on the right")
    left_scan_y = y if left.exit_ink_y is None else left.exit_ink_y
    left_span = ink_span(left.bitmap, left.y_offset, left_scan_y)
    right_span = ink_span(right.bitmap, right.y_offset, y)
    if left_span is None or right_span is None:
        raise GeometryError(f"junction_gap at y={y}: a side has no ink at the junction row")
    return (left.exit[0] - 1 - left_span[1]) + (right_span[0] - right.entry[0])


def verify_unjoined_safe(record: GlyphRecord, side: str, height: Height | int) -> bool:
    """True when the declined side's row has no connector ink reaching toward the missing neighbor. That holds when the row is empty, or when its outermost ink pixel (rightmost for an exit, leftmost for an entry) has ink directly above or below it, which makes it part of a stroke."""
    return reaching_ink(record, side, height) == 0


def reaching_ink(record: GlyphRecord, side: str, height: Height | int) -> int:
    """How many pixels of the declined side's row reach toward the missing neighbor: from the outermost ink pixel (rightmost for an exit, leftmost for an entry) inward, the ink pixels before the first that has ink directly above or below it, or before a blank. 0 for an empty row."""
    y = _height_y(height)
    ink = ink_cells(record)
    row = [x for x, at in ink if at == y]
    if not row:
        return 0
    x, inward = (max(row), -1) if side == "exit" else (min(row), 1)
    reach = 0
    while (x, y) in ink and (x, y - 1) not in ink and (x, y + 1) not in ink:
        x += inward
        reach += 1
    return reach


def reach_apart(record: GlyphRecord, side: str, height: Height | int) -> int:
    """How far the declined side's reaching pixels (`reaching_ink`) stand from the rest of the letter: with every pixel they are joined to, side by side or corner to corner, they are one piece of the drawing, and this is the smallest number of blank columns and blank rows, added, between a pixel of that piece and one of the others. 0 when the drawing is all one piece, and when no pixel reaches out."""
    if verify_unjoined_safe(record, side, height):
        return 0
    y = _height_y(height)
    rest = set(ink_cells(record))
    row = [x for x, at in rest if at == y]
    piece = [(max(row) if side == "exit" else min(row), y)]
    rest.remove(piece[0])
    for x, y in piece:
        for beside in [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]:
            if beside in rest:
                rest.remove(beside)
                piece.append(beside)
    return min(
        (max(abs(x - u) - 1, 0) + max(abs(y - v) - 1, 0) for x, y in piece for u, v in rest),
        default=0,
    )


def nearest_gap(left: GlyphRecord, right: GlyphRecord) -> int | None:
    """The smallest number of blank pixels between the left record's last ink and the right record's first ink on any one row, anchors aligned: negative where the right's first ink is on or left of the left's last. With no row inked on both sides it is the blank columns between the two drawings' ink. None without a live exit on the left and a live entry on the right, or when a drawing has no ink."""
    if left.exit is None or right.entry is None:
        return None
    left_ink = ink_cells(left)
    right_ink = ink_cells(right, x_origin=left.exit[0] - right.entry[0])
    if not left_ink or not right_ink:
        return None
    rows = {y for _x, y in left_ink} & {y for _x, y in right_ink}
    gaps = [
        min(x for x, y in right_ink if y == row) - max(x for x, y in left_ink if y == row) for row in rows
    ]
    return min(gaps or [min(x for x, _y in right_ink) - max(x for x, _y in left_ink)]) - 1


def ink_cells(record: GlyphRecord, x_origin: int = 0) -> frozenset[tuple[int, int]]:
    """All (x, y) ink pixels in glyph space, shifted right by x_origin. The E-CONTACT gate overlays two glyphs with it."""
    cells: set[tuple[int, int]] = set()
    for row_index, row in enumerate(record.bitmap):
        y = record.y_offset + (len(record.bitmap) - 1 - row_index)
        for x, cell in enumerate(row):
            if cell == "#":
                cells.add((x + x_origin, y))
    return frozenset(cells)
