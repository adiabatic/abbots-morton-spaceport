"""Check how wide each font's spaces are.

Junior and Senior, Regular and Bold alike, set the space and the no-break space five pixels wide, and size the em space and its fractions against an em of 11 pixels, rounded to whole pixels. Their figure space is as wide as a digit and their punctuation space as wide as a period. Mono's space and no-break space are seven pixels wide, as Departure Mono's are.
"""

from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"

PIXEL_SIZE = 50
# How far Bold's strokes reach past Regular's on their right.
BOLD_REACH = 25
STYLES = ["Regular", "Bold"]
SANS_FAMILIES = ["AbbotsMortonSpaceportSansJunior", "AbbotsMortonSpaceportSansSenior"]
MONO_FAMILY = "AbbotsMortonSpaceportMono"

# Each space of the Sans fonts, with its width in pixels.
SANS_SPACES = {
    0x0020: 5,  # space
    0x00A0: 5,  # no-break space
    0x2000: 6,  # en quad
    0x2001: 11,  # em quad
    0x2002: 6,  # en space
    0x2003: 11,  # em space
    0x2004: 4,  # three-per-em space
    0x2005: 3,  # four-per-em space
    0x2006: 2,  # six-per-em space
    0x2007: 6,  # figure space
    0x2008: 2,  # punctuation space
    0x2009: 2,  # thin space
    0x200A: 1,  # hair space
    0x202F: 2,  # narrow no-break space
}
MONO_SPACES = {0x0020: 7, 0x00A0: 7}


def _cmap(font: TTFont) -> dict[int, str]:
    cmap = font.getBestCmap()
    assert cmap is not None
    return cmap


def _advances(font: TTFont, characters: str) -> set[int]:
    """The advances, in font units, of the glyphs these characters map to."""
    cmap = _cmap(font)
    return {font["hmtx"][cmap[ord(character)]][0] for character in characters}


@pytest.fixture(params=STYLES)
def style(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture(params=SANS_FAMILIES)
def sans(request: pytest.FixtureRequest, style: str) -> TTFont:
    return TTFont(SITE_DIR / f"{request.param}-{style}.otf")


@pytest.fixture
def mono(style: str) -> TTFont:
    return TTFont(SITE_DIR / f"{MONO_FAMILY}-{style}.otf")


def _assert_spaces(font: TTFont, spaces: dict[int, int]) -> None:
    """Every one of these code points has a glyph of its width in pixels, and no ink."""
    cmap = _cmap(font)
    glyphs = font.getGlyphSet()
    widths = {}
    for codepoint in spaces:
        name = cmap.get(codepoint)
        assert name is not None, f"no glyph for U+{codepoint:04X}"
        widths[codepoint] = font["hmtx"][name][0] / PIXEL_SIZE
        pen = BoundsPen(glyphs)
        glyphs[name].draw(pen)
        assert pen.bounds is None, f"U+{codepoint:04X} has ink"
    assert widths == spaces


def test_sans_spaces(sans):
    _assert_spaces(sans, SANS_SPACES)


def test_mono_spaces(mono):
    _assert_spaces(mono, MONO_SPACES)


@pytest.mark.parametrize("space", [" ", "\u00a0"])
@pytest.mark.parametrize("family", SANS_FAMILIES)
def test_words_stand_five_or_six_pixels_apart(family, style, space):
    """From the right edge of the box around one word's ink to the left edge of the next one's: five pixels after a Quikscript letter or an angle parenthesis, and six after anything else, whose ink is taken as Regular draws it. Each further space adds four."""
    path = SITE_DIR / f"{family}-{style}.otf"
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    glyphs = TTFont(path).getGlyphSet()
    found, wanted = {}, {}
    for first in "n4.\ue650\ue66f":
        quikscript = first in "\ue650\ue66f"
        gap = 5 if quikscript else 6
        # A Quikscript glyph's advance has Bold's reach in it.
        reach = BOLD_REACH if style == "Bold" and not quikscript else 0
        for second in "n.\ue652":
            gaps = []
            for count in (1, 2, 3):
                buffer = hb.Buffer()
                buffer.add_str(first + space * count + second)
                buffer.guess_segment_properties()
                hb.shape(font, buffer)
                boxes = []
                for at in (0, -1):
                    pen = BoundsPen(glyphs)
                    glyphs[font.glyph_to_string(buffer.glyph_infos[at].codepoint)].draw(pen)
                    assert pen.bounds is not None
                    boxes.append(pen.bounds)
                apart = sum(place.x_advance for place in buffer.glyph_positions[:-1])
                gaps.append((apart + boxes[1][0] - boxes[0][2] + reach) / PIXEL_SIZE)
            found[first + second], wanted[first + second] = gaps, [gap, gap + 4, gap + 8]
    assert found == wanted


def test_the_figure_space_is_as_wide_as_a_digit(sans):
    assert _advances(sans, "\u2007") == _advances(sans, "0123456789")


def test_the_punctuation_space_is_as_wide_as_a_period(sans):
    assert _advances(sans, "\u2008") == _advances(sans, ".")
