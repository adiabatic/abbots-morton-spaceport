"""Write the small CFF fonts the pin checker's cargo tests read, into the directory beside this file. Each is built with fontTools' `FontBuilder` and feaLib from the FEA below, so its layout tables are what the build's compiler writes for the same statements.

- `curs-*.otf`: one font per case of `layout::JunctionClassifier`: four cursive lookups at heights 0, 5, 6 and 8, one of them an extension lookup (`curs-four.otf`); a pair-positioning lookup in the `curs` feature, plain and inside an extension lookup; anchors at two heights in one lookup, and none at all; an anchor between pixels; two lookups at one height; three lookups; a `GPOS` table with no `curs` feature; and no `GPOS` table at all.
- `isolation.otf`: the break-isolation check's three outcomes. A contextual substitution after ·A swaps the letter after it for a copy: ·B's draws the same outline at the same advance, ·C's another outline, and ·D's the same outline at another advance, so `·A | ·B` passes only by comparing outlines and `·A | ·C` and `·A | ·D` fail on the outline and on the position. A fifth letter carries the four cursive lookups' anchors, which the checker needs to read the font's joins.

Run it from the repository root, after a change to it, with `uv run python engine/sweep-rs/tests/fixtures/make_fonts.py`; it rewrites every font.
"""

from __future__ import annotations

from pathlib import Path

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen

HERE = Path(__file__).resolve().parent
UPEM = 1000
ADVANCE = 500

# Glyph name, code point and drawing: a rectangle's corners, or none.
LETTERS = (
    ("qsA", 0xE650, (50, 0, 150, 250)),
    ("qsB", 0xE651, (50, 0, 250, 250)),
    ("qsC", 0xE652, (50, 0, 300, 250)),
    ("qsD", 0xE653, (50, 0, 350, 250)),
    ("qsZ", 0xE654, (50, 0, 400, 250)),
)
# Each copy, the letter it copies, its drawing and its advance.
COPIES = (
    ("qsB.alt", (50, 0, 250, 250), ADVANCE),
    ("qsC.alt", (50, 0, 250, 300), ADVANCE),
    ("qsD.alt", (50, 0, 350, 250), ADVANCE + 50),
)


def _charstring(box, advance: int):
    pen = T2CharStringPen(advance, None)
    if box is not None:
        left, bottom, right, top = box
        pen.moveTo((left, bottom))
        pen.lineTo((right, bottom))
        pen.lineTo((right, top))
        pen.lineTo((left, top))
        pen.closePath()
    return pen.getCharString()


def _cursive(name: str, glyphs: str, y: int, extension: bool = False) -> str:
    use = " useExtension" if extension else ""
    rules = "\n".join(
        f"    pos cursive {glyph} <anchor 0 {y}> <anchor {ADVANCE} {y}>;" for glyph in glyphs.split()
    )
    return f"lookup {name}{use} {{\n{rules}\n}} {name};\n"


FOUR = (
    _cursive("y0", "qsA qsZ", 0)
    + _cursive("y5", "qsB qsZ", 250, extension=True)
    + _cursive("y6", "qsC qsZ", 300)
    + _cursive("y8", "qsZ", 400)
)
FEATURE = "feature curs {\n    lookup y0;\n    lookup y5;\n    lookup y6;\n    lookup y8;\n} curs;\n"
PAIR = "lookup pair {\n    pos qsA qsB -10;\n} pair;\n"
PAIR_EXTENSION = "lookup pair useExtension {\n    pos qsA qsB -10;\n} pair;\n"
NO_ANCHORS = "lookup none {\n    pos cursive qsA <anchor NULL> <anchor NULL>;\n} none;\n"
MIXED = "lookup mixed {\n    pos cursive qsA <anchor 0 250> <anchor 500 250>;\n    pos cursive qsB <anchor 0 300> <anchor NULL>;\n} mixed;\n"
# Every font has a GSUB table, which the checker reads the features of.
SS01 = "feature ss01 {\n    sub qsB by qsB.alt;\n} ss01;\n"
CALT = "feature calt {\n    sub qsA qsB' by qsB.alt;\n    sub qsA qsC' by qsC.alt;\n    sub qsA qsD' by qsD.alt;\n} calt;\n"

FONTS = {
    "curs-four.otf": FOUR + FEATURE,
    "curs-pair.otf": FOUR + PAIR + FEATURE.replace("lookup y8;", "lookup pair;"),
    "curs-pair-extension.otf": FOUR + PAIR_EXTENSION + FEATURE.replace("lookup y8;", "lookup pair;"),
    "curs-mixed.otf": FOUR + MIXED + FEATURE.replace("lookup y8;", "lookup mixed;"),
    "curs-no-anchors.otf": FOUR + NO_ANCHORS + FEATURE.replace("lookup y8;", "lookup none;"),
    "curs-between-pixels.otf": FOUR.replace(
        "anchor 0 400> <anchor 500 400>", "anchor 0 410> <anchor 500 410>"
    )
    + FEATURE,
    "curs-shared-height.otf": FOUR
    + _cursive("again", "qsB", 250)
    + FEATURE.replace("lookup y8;", "lookup again;"),
    "curs-three.otf": FOUR + FEATURE.replace("    lookup y8;\n", ""),
    "curs-none.otf": "feature kern {\n    pos qsA qsB -10;\n} kern;\n",
    "curs-no-gpos.otf": "",
    "isolation.otf": FOUR + FEATURE + CALT,
}


def build(name: str, fea: str) -> None:
    order = [".notdef", *(letter for letter, _, _ in LETTERS), *(copy for copy, _, _ in COPIES)]
    charstrings = {".notdef": _charstring(None, ADVANCE)}
    metrics = {".notdef": (ADVANCE, 0)}
    for letter, _, box in LETTERS:
        charstrings[letter] = _charstring(box, ADVANCE)
        metrics[letter] = (ADVANCE, box[0])
    for copy, box, advance in COPIES:
        charstrings[copy] = _charstring(box, advance)
        metrics[copy] = (advance, box[0])
    builder = FontBuilder(UPEM, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({point: letter for letter, point, _ in LETTERS})
    builder.setupCFF("PinFixture", {"FullName": "Pin Fixture"}, charstrings, {})
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Pin Fixture", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    addOpenTypeFeaturesFromString(builder.font, fea + SS01)
    builder.save(str(HERE / name))


def main() -> None:
    for name, fea in FONTS.items():
        build(name, fea)
    print(f"{len(FONTS)} fonts written under {HERE}")


if __name__ == "__main__":
    main()
