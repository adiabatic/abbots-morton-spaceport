import unicodedata
from pathlib import Path
from typing import TypedDict

import pytest
import uharfbuzz as hb
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent

PROPORTIONAL_FONTS = [
    ROOT / "site" / "AbbotsMortonSpaceportSansJunior-Regular.otf",
    ROOT / "site" / "AbbotsMortonSpaceportSansSenior-Regular.otf",
]


class ShapedGlyph(TypedDict):
    name: str
    x_offset: int
    y_offset: int


@pytest.fixture(params=PROPORTIONAL_FONTS, ids=lambda path: path.stem)
def font(request: pytest.FixtureRequest) -> hb.Font:
    blob = hb.Blob.from_file_path(str(request.param))
    face = hb.Face(blob)
    return hb.Font(face)


def shape(font: hb.Font, text: str) -> list[ShapedGlyph]:
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    return [
        {
            "name": font.glyph_to_string(info.codepoint),
            "x_offset": pos.x_offset,
            "y_offset": pos.y_offset,
        }
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions)
    ]


@pytest.mark.parametrize(
    ("text", "mark_name"),
    [
        ("j\u0301", "uni0301"),
        ("j\u0308", "uni0308"),
        ("\u0135", "uni0302"),
    ],
)
def test_lowercase_j_uses_dotless_base_for_top_marks(font, text, mark_name):
    glyphs = shape(font, text)

    assert [glyph["name"] for glyph in glyphs] == ["dotlessj", mark_name]
    assert (glyphs[1]["x_offset"], glyphs[1]["y_offset"]) != (0, 0)


@pytest.mark.parametrize(
    "mark", ["\u0300", "\u0301", "\u0302", "\u0303", "\u0304", "\u0307", "\u0308", "\u030a", "\u030b"]
)
def test_i_with_an_ogonek_loses_its_dot_under_a_top_mark(font, mark):
    glyphs = shape(font, f"\u012f{mark}")

    assert [glyph["name"] for glyph in glyphs] == ["iogonek.dotless", f"uni{ord(mark):04X}"]
    assert (glyphs[1]["x_offset"], glyphs[1]["y_offset"]) != (0, 0)
    assert [glyph["name"] for glyph in shape(font, "\u012f")] == ["iogonek"]


@pytest.mark.parametrize("text", ["J\u0302", "\u0134"])
def test_uppercase_j_top_marks_are_positioned(font, text):
    glyphs = shape(font, text)

    if len(glyphs) == 1:
        assert glyphs[0]["name"] != "J"
        return

    assert [glyph["name"] for glyph in glyphs] == ["J", "uni0302"]
    assert (glyphs[1]["x_offset"], glyphs[1]["y_offset"]) != (0, 0)


@pytest.mark.parametrize(("text", "glyph_name"), [("ù", "ugrave"), ("ú", "uacute")])
def test_precomposed_u_with_accent_is_encoded(font, text, glyph_name):
    assert [glyph["name"] for glyph in shape(font, text)] == [glyph_name]


@pytest.mark.parametrize("path", PROPORTIONAL_FONTS, ids=lambda path: path.stem)
def test_an_accented_letter_kerns_after_f_and_before_j_as_its_base_does(path):
    """The rules for f and for j are lists of glyph names, so a new accented letter is spaced differently from its base until it joins them."""
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    advance_of = font.get_glyph_h_advance  # pyright: ignore[reportAttributeAccessIssue]

    def kern(text: str) -> int:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(font, buf)
        assert len(buf.glyph_infos) == 2, text
        return buf.glyph_positions[0].x_advance - advance_of(buf.glyph_infos[0].codepoint)

    cmap = TTFont(path).getBestCmap()
    assert cmap is not None
    pairs = [(chr(codepoint), unicodedata.normalize("NFD", chr(codepoint))) for codepoint in sorted(cmap)]
    accented = [(letter, parts[0]) for letter, parts in pairs if len(parts) > 1 and parts[0].isalpha()]
    assert len(accented) > 100
    astray = [
        f"{text!r} is not kerned as {plain!r}"
        for letter, base in accented
        for text, plain in ((f"f{letter}", f"f{base}"), (f"{letter}j", f"{base}j"))
        if kern(text) != kern(plain)
    ]
    assert not astray, "\n".join(astray)
