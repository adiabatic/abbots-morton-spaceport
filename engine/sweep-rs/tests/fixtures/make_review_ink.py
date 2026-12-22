"""Write the fonts the ink comparison's cargo tests (`engine/sweep-rs/src/review_ink.rs`) read, into `review-ink/` beside this file. Each is a small CFF font of `.notdef` and a few glyphs, each glyph one or more grid rectangles at the advance given here, its left side bearing its own leftmost x, its code points in the Private Use Area from U+E001.

- `marker.otf`: two inked rectangles, ·A (`qsA`) and ·B (`qsB`), the second inset 50 units in its own frame so its origin x is 50; ·C (`qsC`), ·A's outline and advance under another name; and a `space` that draws nothing, mapped from U+0020, standing in for the corpus's inkless markers.
- `overlap-before.otf` and `overlap-after.otf`: before, ·A's second column is drawn again by ·B's first; after, ·A keeps the column and ·B drops its overlapping half, so both fonts paint the same three columns in runs as wide. `overlap-wider.otf` is the after font with ·B a column wider. `overlap-slid.otf` moves ·B a half pixel (an advance off the grid), and `overlap-torn.otf` gives ·B a half-pixel edge (an outline off the grid).
- `tuck-before.otf`, `tuck-after.otf` and `tuck-hole.otf`: ·At's third column (`qsAt`) is drawn again by ·J'ai's first (`qsJai`) before; after, ·At gives that column up and ·J'ai paints it alone. ·Fee (`qsFee`) is a column shorter after, which is the real change, and a plain ·At (`qsAt.plain`) keeps its old drawing on both sides. In the hole font ·J'ai is inset a column, so it no longer reaches the column ·At gives up.
- `lookups.otf` and `lookups-renumbered.otf`: ·A's entry anchor sits in one cursive lookup and its exit anchor in the next; the renumbered font adds a lookup of ·B's anchors in front of them, so ·A's anchors sit in other lookups and do not move.
- `anchors.otf` and `anchors-raised.otf`: one `curs` lookup joins ·A's exit, a pixel left of its advance, to ·B's entry at y5 (250 units); the raised font has both anchors 50 units higher, so ·A·B places its glyphs as before.

Run it from the repository root, after a change to it, with `uv run python engine/sweep-rs/tests/fixtures/make_review_ink.py`; it rewrites every font.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen

HERE = Path(__file__).resolve().parent
OUT = HERE / "review-ink"
UPEM = 1000
# The fonts' `head` creation and modification times, in seconds since 1904: the start of 2026.
EPOCH = 3_849_984_000

Contour = tuple[tuple[int, int], ...]
# A glyph: its contours and its advance.
Glyph = tuple[tuple[Contour, ...], int]

QS_A_OUTLINE: tuple[Contour, ...] = (((0, 0), (100, 0), (100, 150), (0, 150)),)
MARKER_GLYPHS: dict[str, Glyph] = {
    "qsA": (QS_A_OUTLINE, 100),
    "qsB": ((((50, 0), (150, 0), (150, 150), (50, 150)),), 200),
    "qsC": (QS_A_OUTLINE, 100),
    "space": ((), 100),
}
MARKER_CMAP = {0xE001: "qsA", 0xE002: "qsB", 0xE003: "qsC", 0x20: "space"}

COLUMN: tuple[Contour, ...] = (((0, 0), (100, 0), (100, 150), (0, 150)),)
HALF_COLUMN: tuple[Contour, ...] = (((0, 0), (50, 0), (50, 150), (0, 150)),)
RAGGED: tuple[Contour, ...] = (((0, 0), (25, 0), (25, 150), (0, 150)),)
OVERLAP_CMAP = {0xE001: "qsA", 0xE002: "qsB"}
OVERLAP_BEFORE: dict[str, Glyph] = {"qsA": (COLUMN, 50), "qsB": (COLUMN, 100)}
OVERLAP_AFTER: dict[str, Glyph] = {"qsA": (COLUMN, 100), "qsB": (HALF_COLUMN, 50)}
OVERLAP_WIDER: dict[str, Glyph] = {"qsA": (COLUMN, 100), "qsB": (HALF_COLUMN, 100)}
OVERLAP_SLID: dict[str, Glyph] = {"qsA": (COLUMN, 75), "qsB": (HALF_COLUMN, 75)}
OVERLAP_TORN: dict[str, Glyph] = {"qsA": (COLUMN, 100), "qsB": (RAGGED, 50)}

THREE_COLUMNS: tuple[Contour, ...] = (((0, 0), (150, 0), (150, 150), (0, 150)),)
INSET_TWO_COLUMNS: tuple[Contour, ...] = (((50, 0), (150, 0), (150, 150), (50, 150)),)
TUCK_CMAP = {0xE001: "qsFee", 0xE002: "qsAt", 0xE003: "qsJai", 0xE004: "qsAt.plain"}
TUCK_BEFORE: dict[str, Glyph] = {
    "qsFee": (THREE_COLUMNS, 150),
    "qsAt": (THREE_COLUMNS, 100),
    "qsJai": (COLUMN, 100),
    "qsAt.plain": (THREE_COLUMNS, 100),
}
TUCK_AFTER: dict[str, Glyph] = {**TUCK_BEFORE, "qsFee": (COLUMN, 100), "qsAt": (COLUMN, 100)}
TUCK_HOLE: dict[str, Glyph] = {**TUCK_AFTER, "qsJai": (INSET_TWO_COLUMNS, 100)}

TWO_GLYPHS: dict[str, Glyph] = {"qsA": (COLUMN, 100), "qsB": (COLUMN, 100)}
TWO_CMAP = {0xE001: "qsA", 0xE002: "qsB"}
ENTRY_AND_EXIT = (
    "lookup entry {\n    pos cursive qsA <anchor 50 100> <anchor NULL>;\n} entry;\n"
    "lookup exit {\n    pos cursive qsA <anchor NULL> <anchor 200 250>;\n} exit;\n"
)
ADDED = "lookup added {\n    pos cursive qsB <anchor 0 0> <anchor 100 0>;\n} added;\n"
LOOKUPS = ENTRY_AND_EXIT + "feature curs {\n    lookup entry;\n    lookup exit;\n} curs;\n"
LOOKUPS_RENUMBERED = (
    ADDED
    + ENTRY_AND_EXIT
    + "feature curs {\n    lookup added;\n    lookup entry;\n    lookup exit;\n} curs;\n"
)


def _join(y: int) -> str:
    """The `curs` lookup that joins ·A's exit at (50, `y`) to ·B's entry at (0, `y`)."""
    return (
        "lookup join {\n"
        f"    pos cursive qsA <anchor NULL> <anchor 50 {y}>;\n"
        f"    pos cursive qsB <anchor 0 {y}> <anchor NULL>;\n"
        "} join;\n"
        "feature curs {\n    lookup join;\n} curs;\n"
    )


def _charstring(contours: tuple[Contour, ...], advance: int):
    pen = T2CharStringPen(advance, None)
    for contour in contours:
        pen.moveTo(contour[0])
        for point in contour[1:]:
            pen.lineTo(point)
        pen.closePath()
    return pen.getCharString()


def _font(path: Path, glyphs: dict[str, Glyph], cmap: dict[int, str], fea: str = "") -> None:
    """Write a CFF font of `.notdef` (no outline, 500 units wide) and `glyphs`, mapped by `cmap`, with the layout `fea` compiles to, its `head` times fixed so it is the same bytes each time it is written."""
    order = [".notdef", *glyphs]
    charstrings = {}
    metrics = {}
    for name in order:
        contours, advance = glyphs.get(name, ((), 500))
        charstrings[name] = _charstring(contours, advance)
        columns = [x for contour in contours for x, _y in contour]
        metrics[name] = (advance, min(columns) if columns else 0)
    builder = FontBuilder(UPEM, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(cmap)
    builder.setupCFF("InkFixture", {"FullName": "Ink Fixture"}, charstrings, {})
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Ink Fixture", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    if fea:
        addOpenTypeFeaturesFromString(builder.font, fea)
    head = builder.font["head"]
    head.created = head.modified = EPOCH  # pyright: ignore[reportAttributeAccessIssue]
    builder.font.recalcTimestamp = False
    builder.save(str(path))


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    _font(OUT / "marker.otf", MARKER_GLYPHS, MARKER_CMAP)
    _font(OUT / "overlap-before.otf", OVERLAP_BEFORE, OVERLAP_CMAP)
    _font(OUT / "overlap-after.otf", OVERLAP_AFTER, OVERLAP_CMAP)
    _font(OUT / "overlap-wider.otf", OVERLAP_WIDER, OVERLAP_CMAP)
    _font(OUT / "overlap-slid.otf", OVERLAP_SLID, OVERLAP_CMAP)
    _font(OUT / "overlap-torn.otf", OVERLAP_TORN, OVERLAP_CMAP)
    _font(OUT / "tuck-before.otf", TUCK_BEFORE, TUCK_CMAP)
    _font(OUT / "tuck-after.otf", TUCK_AFTER, TUCK_CMAP)
    _font(OUT / "tuck-hole.otf", TUCK_HOLE, TUCK_CMAP)
    _font(OUT / "lookups.otf", TWO_GLYPHS, TWO_CMAP, LOOKUPS)
    _font(OUT / "lookups-renumbered.otf", TWO_GLYPHS, TWO_CMAP, LOOKUPS_RENUMBERED)
    _font(OUT / "anchors.otf", TWO_GLYPHS, TWO_CMAP, _join(250))
    _font(OUT / "anchors-raised.otf", TWO_GLYPHS, TWO_CMAP, _join(300))
    print(f"wrote the ink comparison's fonts under {OUT}")


if __name__ == "__main__":
    main()
