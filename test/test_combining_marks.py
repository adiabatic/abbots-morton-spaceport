import unicodedata
from pathlib import Path
from typing import TypedDict

import pytest
import uharfbuzz as hb
from fontTools.pens.recordingPen import RecordingPen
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


PIXEL = 50
TOP_MARKS = "\u0300\u0301\u0302\u0303\u0304\u0307\u0308\u030a\u030b"


def ink(glyphs, name: str) -> set[tuple[int, int]]:
    """The inked half-pixels of a glyph, by the left edge and the bottom of each. Every outline is made of level and upright lines."""
    pen = RecordingPen()
    glyphs[name].draw(pen)
    contours: list[list[tuple[int, int]]] = []
    for operator, points in pen.value:
        if operator == "moveTo":
            contours.append([points[0]])
        elif operator == "lineTo":
            contours[-1].append(points[0])
    uprights = [
        (x, min(y, to), max(y, to), 1 if to > y else -1)
        for contour in contours
        for (x, y), (_, to) in zip(contour, contour[1:] + contour[:1])
        if y != to
    ]
    if not uprights:
        return set()
    left, right = min(line[0] for line in uprights), max(line[0] for line in uprights)
    bottom, top = min(line[1] for line in uprights), max(line[2] for line in uprights)
    return {
        (x, y)
        for y in range(bottom, top, PIXEL)
        for x in range(left, right, PIXEL // 2)
        if sum(way for at, low, high, way in uprights if at > x and low <= y < high)
    }


@pytest.mark.parametrize("path", PROPORTIONAL_FONTS, ids=lambda path: path.stem)
def test_an_accented_letter_holds_another_accent(path):
    """The second accent is over the letter or under it, clear of the letter and its first accent, and on whole pixels. ì and ļ are an even number of pixels wide, where a mark of an odd number is half a pixel off."""
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    file = TTFont(path)
    cmap = file.getBestCmap()
    assert cmap is not None
    drawn = file.getGlyphSet()
    inked = {name: ink(drawn, name) for name in file.getGlyphOrder() if not name.startswith("qs")}
    letters = [chr(codepoint) for codepoint in sorted(cmap)]
    letters = [
        one for one in letters if len(parts := unicodedata.normalize("NFD", one)) > 1 and parts[0].isalpha()
    ]
    texts = [letter + mark for letter in letters for mark in TOP_MARKS] + [
        "\u00e1\u0327",
        "\u00e9\u0327",
        "\u00c9\u0327",
    ]
    astray, held = [], 0
    for text in texts:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(font, buf)
        if len(buf.glyph_infos) == 1:
            continue
        held += 1
        letter, mark = (font.glyph_to_string(info.codepoint) for info in buf.glyph_infos)
        advance, place = buf.glyph_positions[0].x_advance, buf.glyph_positions[1]
        accent = {(x + advance + place.x_offset, y + place.y_offset) for x, y in inked[mark]}
        faults = {
            "touches the letter": accent & inked[letter],
            "is beside the letter": {x for x, _ in accent if not -PIXEL <= x < advance + PIXEL},
            "is off the pixels": (
                {x for x, y in accent if x % PIXEL and (x - PIXEL // 2, y) not in accent}
                if text[0] not in "\u00ec\u013c"
                else set()
            ),
        }
        astray += [f"{letter} {mark}: the accent {fault}" for fault, found in faults.items() if found]
    assert held > 1000
    assert not astray, "\n".join(astray)


def placed(path: Path, text: str) -> list[tuple[str, set[tuple[int, int]]]]:
    """Each glyph of a shaped text by its name, with its inked half-pixels where the text has them."""
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    drawn = TTFont(path).getGlyphSet()
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    out, pen = [], 0
    for info, place in zip(buf.glyph_infos, buf.glyph_positions):
        name = font.glyph_to_string(info.codepoint)
        out.append((name, {(x + pen + place.x_offset, y + place.y_offset) for x, y in ink(drawn, name)}))
        pen += place.x_advance
    return out


def columns(inked: set[tuple[int, int]], row: int) -> set[int]:
    return {x for x, y in inked if y == row}


@pytest.mark.parametrize("path", PROPORTIONAL_FONTS, ids=lambda path: path.stem)
@pytest.mark.parametrize(
    "text", ["\u00ec", "\u012f\u0300", "j\u0300", "l\u0300", "\u00ed", "\u012f\u0301", "j\u0301", "\u013a"]
)
def test_the_foot_of_a_grave_or_an_acute_stands_over_a_thin_letters_stem(path, text):
    inked = set().union(*(cells for _, cells in placed(path, text)))
    rows = sorted({y for _, y in inked})
    foot = rows[-2]
    stem = max(y for y in rows if y < foot)
    assert foot - stem == 2 * PIXEL
    assert columns(inked, foot) == columns(inked, stem)


@pytest.mark.parametrize("path", PROPORTIONAL_FONTS, ids=lambda path: path.stem)
@pytest.mark.parametrize("letter", ["\u012f", "i"])
@pytest.mark.parametrize("lower", TOP_MARKS)
def test_an_accent_sits_on_the_accent_before_it(path, letter, lower):
    """Lithuanian keeps the dot of an i or į under an accent by writing a dot above before the accent. A pair that a letter of the font spells has no lower mark, and is left out."""
    for upper in TOP_MARKS:
        glyphs = placed(path, f"{letter}{lower}{upper}")
        if len(glyphs) < 3:
            continue
        (_, under), (_, over) = glyphs[-2:]
        assert min(y for _, y in over) - max(y for _, y in under) == 2 * PIXEL, (lower, upper)
        assert min(over)[0] <= max(under)[0] and min(under)[0] <= max(over)[0], (lower, upper)
        assert not [x for x, y in over if x % PIXEL and (x - PIXEL // 2, y) not in over], (lower, upper)
