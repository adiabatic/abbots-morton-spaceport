"""Check where each character's ink lies in Senior's and Junior's glyphs, Regular and Bold: from the glyph's origin on, with one blank pixel after it. In Bold that is a blank pixel after the own ink of a Quikscript glyph and of the namer dot, and after any other's as Regular draws it.

A browser draws an underline, a strikeout or a highlight from the origin of a run's first glyph to the end of its last one's advance, so a glyph whose ink starts to the right of its origin has a line that sticks out to its left.
"""

import unicodedata
from pathlib import Path

import pytest
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

SITE_DIR = Path(__file__).resolve().parent.parent / "site"
PIXEL_SIZE = 50
# How far Bold's strokes reach past Regular's on their right.
BOLD_REACH = 25

# The characters whose drawings have a blank column of their own, each with the blank pixels before its ink and after it.
PADDED = {"^": (1, 1), "¸": (1, 1), "√": (1, 1), "◀": (1, 1), "°": (0, 2)}


@pytest.mark.parametrize("style, reach", [("Regular", 0), ("Bold", BOLD_REACH)])
@pytest.mark.parametrize("family", ["Junior", "Senior"])
def test_ink_starts_at_the_origin_and_ends_a_pixel_before_the_advance(family, style, reach):
    font = TTFont(SITE_DIR / f"AbbotsMortonSpaceportSans{family}-{style}.otf")
    cmap = font.getBestCmap()
    assert cmap is not None
    glyphs = font.getGlyphSet()
    sides = {}
    for codepoint, name in cmap.items():
        pen = BoundsPen(glyphs)
        glyphs[name].draw(pen)
        if pen.bounds is None or unicodedata.category(chr(codepoint)) == "Mn":
            continue
        left, _, right, _ = pen.bounds
        drawn = right if name.startswith("qs") or name == "periodcentered" else right - reach
        sides[chr(codepoint)] = (left / PIXEL_SIZE, (font["hmtx"][name][0] - drawn) / PIXEL_SIZE)
    assert len(sides) > 500
    assert {character: found for character, found in sides.items() if found != (0, 1)} == PADDED
