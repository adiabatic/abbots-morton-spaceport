import unicodedata
from pathlib import Path
from typing import TypedDict

import pytest
import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent

PROPORTIONAL_FONTS = [
    ROOT / "site" / "AbbotsMortonSpaceportSansJunior-Regular.otf",
    ROOT / "site" / "AbbotsMortonSpaceportSansSenior-Regular.otf",
]
PIXEL = 50
MONO = ROOT / "site" / "AbbotsMortonSpaceportMono-Regular.otf"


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


def test_a_letter_with_one_mark_is_one_glyph_and_with_two_is_not(font):
    """Whatever letter and mark, so that kerning measures the letter with its mark. Two marks stand apart from the letter, each in its own place, unless the letter and the first have a character of their own. An i and a j lose their dot under a mark above."""
    characters = [chr(code) for code in sorted(font.face.unicodes)]
    marks = [one for one in characters if unicodedata.combining(one)]
    letters = [
        one
        for one in characters
        if len(unicodedata.normalize("NFD", one)) == 1
        and unicodedata.category(one) in ("Lu", "Ll")
        and ord(one) not in (0x2113, 0x2126)
    ]
    assert len(letters) > 60 and len(marks) > 10
    for letter in letters:
        for mark in marks:
            (glyph,) = shape(font, letter + mark)
            assert glyph["name"].partition("_")[0] not in ("i", "j") or unicodedata.combining(mark) != 230
            for other in marks:
                names = [glyph["name"] for glyph in shape(font, letter + mark + other)]
                assert len(names) > 1 and not any("_" in name for name in names), (letter, mark, other)
    assert [glyph["name"] for glyph in shape(font, "x\u0303 j\u0301 i\u030a")] == [
        "x_uni0303",
        "space",
        "dotlessj_uni0301",
        "space",
        "dotlessi_uni030A",
    ]


@pytest.mark.parametrize(
    "mark",
    ["\u0300", "\u0301", "\u0302", "\u0303", "\u0304", "\u0306", "\u0307", "\u0308", "\u030a", "\u030b"],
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


@pytest.mark.parametrize(
    ("text", "glyph_name"),
    [
        ("ù", "ugrave"),
        ("ú", "uacute"),
        ("\u0135", "jcircumflex"),
        ("j\u0302", "jcircumflex"),
        ("o\u0304", "omacron"),
    ],
)
def test_a_letter_and_an_accent_with_a_character_of_their_own_are_one_glyph(font, text, glyph_name):
    assert [glyph["name"] for glyph in shape(font, text)] == [glyph_name]


QUIKSCRIPT = range(0xE650, 0xE680)
# The dotless letters, which stand for i and j before an accent above, each with the letter it kerns as.
DOTLESS = {"\u0131": "i", "\u0237": "j"}


class Spacing:
    """The kerning of a font's texts, and where their marks sit."""

    def __init__(self, path: Path):
        self.font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
        cmap = TTFont(path).getBestCmap()
        assert cmap is not None
        self.characters = [chr(one) for one in sorted(cmap)]
        self.marks = [one for one in self.characters if unicodedata.combining(one)]
        self.mark_glyphs = {cmap[ord(one)] for one in self.marks}
        latin = [
            one
            for one in self.characters
            if one.isalpha() and ord(one) not in QUIKSCRIPT and one not in DOTLESS
        ]
        self.plain = [one for one in latin if len(unicodedata.normalize("NFD", one)) == 1]
        self.accented = {one: unicodedata.normalize("NFD", one)[0] for one in latin if one not in self.plain}

    def shape(self, text: str, kerned: bool) -> tuple[int, list[int], bool]:
        """The advance of a text, how far right of the origin of the letter before it each mark sits, and whether every mark is attached, to a letter or to a mark that is. The font attaches none to a Quikscript letter, nor to ª: such a mark stands where the letter's advance ends."""
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.font, buf, {"kern": kerned})
        pen = letter = 0
        marks, attached = [], True
        for info, place in zip(buf.glyph_infos, buf.glyph_positions):
            if self.font.glyph_to_string(info.codepoint) in self.mark_glyphs:
                marks.append(pen + place.x_offset - letter)
                attached = attached and (place.x_offset, place.y_offset) != (0, 0)
            else:
                letter = pen
            pen += place.x_advance
        return pen, marks, attached

    def kern(self, text: str) -> int:
        """How far kerning moves the end of a text. The marks attached to letters have to sit as they do without it."""
        end, marks, _ = self.shape(text, True)
        loose, unmoved, attached = self.shape(text, False)
        assert marks == unmoved or not attached, f"{text!r}: kerning moves a mark from its letter"
        return end - loose

    def typed(self, letter: str) -> str:
        """The letter with a cedilla and an ogonek, which no single glyph of the font has both of. An l has them the other way round, since the tail of a j stays clear of ļ."""
        return letter + ("\u0328\u0327" if letter == "l" else "\u0327\u0328")

    def neighbors(self) -> tuple[list[str], list[str]]:
        """Characters that stand for all the others before a plain letter with an accent typed after it, and after one: one for each way there is to kern with every such letter."""
        before: dict[tuple[int, ...], str] = {}
        after: dict[tuple[int, ...], str] = {}
        for one in self.characters:
            if unicodedata.combining(one) or one in self.accented:
                continue
            letters = [self.typed(letter) for letter in [*self.plain, *DOTLESS]]
            before.setdefault(tuple(self.kern(one + letter) for letter in letters), one)
            after.setdefault(tuple(self.kern(letter + one) for letter in letters), one)
        return list(before.values()), list(after.values())


@pytest.fixture(scope="module", params=PROPORTIONAL_FONTS, ids=lambda path: path.stem)
def spacing(request: pytest.FixtureRequest) -> Spacing:
    return Spacing(request.param)


# The letters whose ogonek or cedilla the tail of a j would touch if Regular kerned them as it does the letters without it.
UNDERHUNG = "\u0104\u0105\u0118\u0119\u012f\u013c"
# The letters and digits that an accent above a j would touch if Regular kerned them as it does after a j without one.
TALL = "BDEFGHIJKLMNPRSTUVWXYZbhijklt\u00d0\u00de\u00df\u00fe\u0141\u0142\u02370123456789"


def test_a_letter_kerns_alike_whatever_accents_are_typed_after_it(spacing):
    """On both sides, whatever letter of the font it is and however many accents it has, where the font has no single glyph for them all and draws a mark. The dotless letters kern as the letters they stand for. A j stands a pixel farther from a letter with an ogonek or a cedilla that its tail would touch, whatever other marks that has, and so does a tall letter from a j with an accent above, or a ȷ."""
    before, after = spacing.neighbors()
    assert (
        len(before) > 1
        and len(after) > 1
        and set(after) & {"j", "\u0237"}
        and set(after) & set(TALL) - {"j", "\u0237"}
    )
    texts = [(letter + mark, letter) for letter in spacing.plain for mark in spacing.marks]
    texts += [(letter + "\u0304\u0301", letter) for letter in spacing.plain]
    texts += [(letter, base) for letter, base in spacing.accented.items()]
    texts += [(letter + mark, base) for letter, base in spacing.accented.items() for mark in spacing.marks]
    texts += [(dotless + mark, letter) for dotless, letter in DOTLESS.items() for mark in spacing.marks]
    # A letter and an accent that are one glyph are kerned by their ink (test_latin_letter_spacing.py).
    texts = [
        (accented, spacing.typed(letter)) for accented, letter in texts if spacing.shape(accented, True)[1]
    ]
    assert len(spacing.accented) > 100 and len(texts) > 2000
    pairs = [(one + accented, one + letter, 0) for accented, letter in texts for one in before]
    for accented, letter in texts:
        looser = "j\u0237" if unicodedata.normalize("NFC", accented)[0] in UNDERHUNG else ""
        if (
            accented[0] in "\u0237\u0135"
            or accented[0] == "j"
            and any(unicodedata.combining(one) == 230 for one in accented)
        ):
            looser = TALL
        pairs += [(accented + one, letter + one, PIXEL if one in looser else 0) for one in after]
    astray = [
        f"{text!r} is not kerned as {plain!r}" + (" and a pixel looser" if clear else "")
        for text, plain, clear in pairs
        if spacing.kern(text) != spacing.kern(plain) + clear
    ]
    assert not astray, "\n".join(astray)


@pytest.mark.parametrize("weight", ["Regular", "Bold"])
def test_a_pair_kerns_with_an_accent_typed_on_either_letter(weight):
    """The kerning of a few pairs by number, so that the comparison above cannot pass by finding none. The font has no single glyph for the letter and its accents in any of them, but in the last two rows, where no letter stands beside another."""
    font = PROPORTIONAL_FONTS[0]
    spacing = Spacing(font.with_name(font.name.replace("Regular", weight)))
    regular = weight == "Regular"
    for texts, pixels in [
        (["A\u0304\u0301j", "Aj\u0302\u0301", "x\u0308\u0301j"], -1 if regular else 0),
        (["\u013c\u0301j", "\u0105\u0301j", "\u0119\u0301j", "\u012f\u0301j"], 0),
        (["f\u0301\u0304e", "fe\u030b\u0301", "f\u0113\u0301"], 0),
        (["g\u0301\u0304j", "\u0121\u0301j", "\u0123\u0301j", "q\u0304\u0301j"], 0 if regular else 1),
        (["f\u0301\u0304l", "f\u013c\u0301", "x\u0304\u0301n", "\u00e9\u0304n"], 0 if regular else 1),
        (["j\u0308\u0301o", "j\u0301\u0304n"], 0 if regular else 1),
        (["j\u0308\u0301i", "j\u0301\u0304b"], 1),
        (["a\u0301\u2192", "\u00e9\u2192"], 1),
        (["a "], 0),
    ]:
        for text in texts:
            assert spacing.kern(text) == pixels * PIXEL, text


def test_quikscript_letters_kern_across_an_accent_as_across_a_break():
    """An accent on the first of two Quikscript letters keeps them from joining, as a ZWNJ between them does, and they kern as they do there. Letters that do not join without it kern as they do then."""
    spacing = Spacing(PROPORTIONAL_FONTS[1])
    letters = [one for one in spacing.characters if ord(one) in QUIKSCRIPT]
    pairs = [(first, second) for first in letters for second in letters]
    kerns = {pair: spacing.kern("\u200c".join(pair)) for pair in pairs}
    assert kerns["\ue668", "\ue650"] == spacing.kern("\ue668\ue650") == -2 * PIXEL
    astray = [
        f"{ord(first):04X} {ord(second):04X}"
        for (first, second), kern in kerns.items()
        for mark in ("\u0301", "\u0304\u0301", "\u0327")
        if spacing.kern(first + mark + second) != kern
    ]
    assert not astray, "\n".join(astray)


TOP_MARKS = "\u0300\u0301\u0302\u0303\u0304\u0306\u0307\u0308\u030a\u030b"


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
            "is beside the letter": {x for x, _ in accent if not -2 * PIXEL <= x < advance + PIXEL},
            "is off the pixels": (
                {x for x, y in accent if x % PIXEL and (x - PIXEL // 2, y) not in accent}
                if text[0] not in "\u00ec\u013c"
                else set()
            ),
        }
        astray += [f"{letter} {mark}: the accent {fault}" for fault, found in faults.items() if found]
    assert held > 1000
    assert not astray, "\n".join(astray)


def neighbors(cells: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """The half-pixels of some ink and those beside it, corners included."""
    return {(x + across, y + up) for x, y in cells for across in (-25, 0, 25) for up in (-PIXEL, 0, PIXEL)}


def pieces(cells: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    """Ink divided into the parts that do not touch, not even at a corner."""
    left, out = set(cells), []
    while left:
        part = edge = {left.pop()}
        while edge := neighbors(edge) & left:
            left -= edge
            part = part | edge
        out.append(part)
    return out


# Mono's letters whose accent above touches them as Departure Mono draws it: the caron of ď is an apostrophe beside the stem, the tonos of a Greek capital meets its corner, and ẛ is drawn without a dot.
MONO_TOUCHING = "\u010f\u0388\u0389\u038a\u038e\u1e9b"


@pytest.mark.parametrize("path", [*PROPORTIONAL_FONTS, MONO], ids=lambda path: path.stem)
def test_no_accent_above_touches_its_letter(path):
    """Neither in a letter drawn with its accent, whose ink then has a part that is all above the letter without it, nor where a combining mark, or two, follow a letter. The letterlike symbols, such as ℓ, are not letters here. Departure Mono holds a mark to the left on a Greek capital with a tonos, over the tonos, so only the proportional fonts are held to keep it over the letter."""
    file = TTFont(path)
    cmap = file.getBestCmap()
    assert cmap is not None
    drawn = file.getGlyphSet()
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    inked = {name: ink(drawn, name) for name in file.getGlyphOrder() if not name.startswith("qs")}
    allowed = MONO_TOUCHING if path == MONO else ""
    marks = [mark for mark in TOP_MARKS + "\u030c" if ord(mark) in cmap]
    letters = [
        chr(one)
        for one in sorted(cmap)
        if unicodedata.category(chr(one)) in ("Lu", "Ll") and not 0x2100 <= one < 0x2150
    ]
    astray, read = [], 0
    for letter in letters:
        parts = unicodedata.normalize("NFD", letter)
        if len(parts) > 1 and unicodedata.combining(parts[1]) == 230 and letter not in allowed:
            read += 1
            if len(pieces(inked[cmap[ord(letter)]])) == 1:
                astray.append(f"{letter} is one piece with its accent")
        for text in [letter + mark for mark in marks] + [letter + mark + "\u0301" for mark in marks]:
            buf = hb.Buffer()
            buf.add_str(text)
            buf.guess_segment_properties()
            hb.shape(font, buf)
            pen, under = 0, set()
            for info, place in zip(buf.glyph_infos, buf.glyph_positions):
                cells = inked[font.glyph_to_string(info.codepoint)]
                cells = {(x + pen + place.x_offset, y + place.y_offset) for x, y in cells}
                pen += place.x_advance
                if under:
                    read += 1
                    if neighbors(cells) & under:
                        astray.append(f"{text!r} touches")
                    if path != MONO and not all(-2 * PIXEL <= x < pen + PIXEL for x, _ in cells):
                        astray.append(f"{text!r} has its accent beside it")
                under |= cells
    assert read > 2000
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
@pytest.mark.parametrize("mark", "\u0300\u0301\u0302\u0303\u0304\u0306\u0307\u0308\u030a\u030b\u0327")
def test_an_accent_is_centered_on_an_n_of_its_own_parity(path, mark):
    """N is seven pixels wide under a circumflex, a macron, a dot, a diaeresis, a ring and a double acute, which are an odd number of pixels wide, and six with the others."""
    ((_, whole),) = placed(path, "N" + mark)
    letter = {x for x, y in whole if 0 <= y < 8 * PIXEL}
    accent = {x for x, y in whole if not 0 <= y < 8 * PIXEL}
    assert min(letter) + max(letter) == min(accent) + max(accent)
    wide = mark in "\u0302\u0304\u0307\u0308\u030a\u030b"
    assert max(letter) + PIXEL // 2 - min(letter) == (7 if wide else 6) * PIXEL + (
        PIXEL // 2 if "Bold" in path.stem else 0
    )


@pytest.mark.parametrize("path", PROPORTIONAL_FONTS, ids=lambda path: path.stem)
@pytest.mark.parametrize("letter", "DGHNZ\u00der\u03c0" + "ABEoux")
def test_a_breve_is_centered_over_a_letter_of_an_even_or_an_odd_width(path, letter):
    """It is four pixels wide over the first eight letters, which are an even number of pixels wide, and five over the others."""
    ((_, plain),) = placed(path, letter)
    ((_, whole),) = placed(path, letter + "\u0306")
    height = max(y for _, y in plain)
    letter_ink = {x for x, y in whole if y <= height}
    breve = {x for x, y in whole if y > height}
    assert min(letter_ink) + max(letter_ink) == min(breve) + max(breve)
    assert len(columns(whole, max(y for _, y in whole))) == 4
    assert max(breve) + PIXEL // 2 - min(breve) == (4 if letter in "DGHNZ\u00der\u03c0" else 5) * PIXEL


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


@pytest.mark.parametrize(
    "path",
    [
        path.with_name(path.name.replace("Regular", weight))
        for path in (*PROPORTIONAL_FONTS, MONO)
        for weight in ("Regular", "Bold")
    ],
    ids=lambda path: path.stem,
)
def test_every_accent_keeps_to_the_pixel_grid(path):
    """Over and under every character, one accent or two, the left and bottom edges of all ink stand on whole pixels. Senior and Junior attach no accent to a Quikscript letter or a middle dot, so one stands where the advance before it ends, which in Bold is half a pixel past Regular's, as the ink there is; it is held to the pixels from there."""
    font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
    drawn = TTFont(path)
    glyphs, names, characters = drawn.getGlyphSet(), drawn.getGlyphOrder(), drawn.getBestCmap() or {}
    corners: dict[str, tuple[float, float] | None] = {}
    for name in names:
        pen = BoundsPen(glyphs)
        glyphs[name].draw(pen)
        corners[name] = (pen.bounds[0], pen.bounds[1]) if pen.bounds else None
    marks = [chr(code) for code in characters if unicodedata.combining(chr(code))]
    # How much more a Quikscript glyph and the namer dot of this font advance than Regular's.
    reach = PIXEL // 2 if path.stem.endswith("Bold") and "Sans" in path.stem else 0
    astray, read = [], 0
    assert marks
    for code in characters:
        for one in marks:
            # Two accents take the same places over a symbol as one after the other over nothing.
            for text in [
                chr(code) + one,
                *(chr(code) + one + two for two in marks if chr(code).isalpha() and code < 0x2000),
            ]:
                buf = hb.Buffer()
                buf.add_str(text)
                buf.guess_segment_properties()
                hb.shape(font, buf)
                read += 1
                along = 0
                for info, place in zip(buf.glyph_infos, buf.glyph_positions):
                    corner = corners[names[info.codepoint]]
                    if corner and (
                        (along + place.x_offset + corner[0]) % PIXEL or (place.y_offset + corner[1]) % PIXEL
                    ):
                        astray.append(f"{text!r}: {names[info.codepoint]}")
                    along += place.x_advance - (
                        reach if names[info.codepoint].startswith(("qs", "periodcentered")) else 0
                    )
    assert read > 5000
    assert not astray, f"{len(astray)} off the grid: {astray[:20]}"
