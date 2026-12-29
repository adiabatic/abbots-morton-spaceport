"""How far apart Latin letters stand in Senior and Junior, and Shavian ones: where their ink comes nearest, a pixel in Regular and two in Bold, before its strokes widen.

Ink is near on level rows of pixels and on rows next to each other, so letters a pixel apart touch at no side and no corner. No letter goes more than a column into the box around another, so some stand farther apart than that. A letter typed with an accent that the font has no single glyph for is spaced by the boxes around the plain letters.

The letters are the ones the fonts map that are neither Quikscript nor Shavian, µ, π, Ω, ℓ, ª and º among them, so a letter that is added to a font and to no kern rule of glyph_data/opentype-features.yaml fails here. Kerning is all that differs between the weights, whose advances are the same.
"""

import unicodedata
from functools import cached_property
from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont

SITE = Path(__file__).resolve().parent.parent / "site"
PIXEL = 50

# The dotless letters and the letters they kern as.
DOTLESS = {"\u0131": "i", "\u0237": "j"}
# The letters that no j comes closer to: their tails are where the j's is.
CLEAR_OF_J = "gq"
# The letters whose ogonek or cedilla the tail of a j would touch if it came a pixel closer.
UNDERHUNG = "\u0104\u0105\u0118\u0119\u012f\u013c"
# The letters whose left edge is as high as an accent on a dotless j, which some accent would touch if they came a pixel closer.
TALL = "BDEFGHIJKLMNPRSTUVWXYZbhijklt\u00d0\u00de\u00df\u00fe\u00aa\u00ba"
# The plain letters, each with an accent that is wider than it, that touch a neighbor in Regular where they would not as far apart as Bold's: the font has no glyph for the two together, and kerning passes over the accent. The accent of an i sits on an ı, which Turkish has as a letter.
WIDE_ACCENTS = {"C\u030b", "S\u030b", "c\u030b", "s\u030b", "r\u030b"}
WIDE_ACCENTS |= {"t\u0303", "t\u030b", "i\u030a", "i\u030b"}
WIDE_ACCENTS |= {letter + mark for letter in "jl" for mark in "\u0302\u0303\u0304\u0308\u030a\u030b"} | {
    "j\u0301"
}
WIDE_ACCENTS |= {"K\u030b", "k\u030b", "l\u0300"} | {"L" + mark for mark in "\u0303\u0304\u0308\u030a\u030b"}
# The letters that are written without accents: ª, º and ℓ.
UNACCENTED = "\u00aa\u00ba\u2113"
# The letters that Bold's f leans over.
SHORT = "acegimnopqrsuvwxyz\u00b5\u00e6\u00f8"


def plain(letter: str) -> str:
    """The letter without its accents and with its dot."""
    return DOTLESS.get(letter) or unicodedata.normalize("NFD", letter)[0]


def bold_kern(first: str, second: str) -> int:
    """How many pixels Bold kerns two Latin letters where an accent typed separately is between them or after them."""
    if plain(second) == "j":
        return 0 if plain(first) in CLEAR_OF_J else -1
    return -1 if plain(first) == "f" and plain(second) in SHORT else 0


def regular_kern(first: str, second: str) -> int:
    """How many pixels Regular kerns two Latin letters where an accent typed separately is between them or after them. An accented j is a ȷ with an accent on it."""
    if first == "\u0237" and plain(second) in TALL:
        return -1 if plain(second) == "j" else 0
    return -2 if plain(second) == "j" and plain(first) not in CLEAR_OF_J and first not in UNDERHUNG else -1


class Font:
    """A font, its characters in three parts and its glyphs' ink."""

    def __init__(self, family: str, weight: str):
        path = SITE / f"AbbotsMortonSpaceportSans{family}-{weight}.otf"
        file = TTFont(path)
        self.shaper = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
        self.names = file.getGlyphOrder()
        self.drawn = file.getGlyphSet()
        self.cmap = file.getBestCmap() or {}
        characters = [chr(code) for code in sorted(self.cmap)]
        self.letters = [
            one
            for one in characters
            if unicodedata.category(one)[0] == "L" and not unicodedata.name(one).startswith("SHAVIAN ")
        ]
        # The characters with a place of their own beside a letter: no mark, and nothing invisible that a shaper passes over.
        self.others = [
            one
            for one in characters
            if one not in self.letters and unicodedata.category(one) not in ("Mn", "Mc", "Me", "Cf", "Cc")
        ]

    def shape(self, text: str, kern: bool = True) -> list[tuple[str, int, int, int]]:
        """Each glyph of a text: its name, its advance, and its offset across and up."""
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(self.shaper, buffer, {"kern": kern})
        return [
            (self.names[info.codepoint], place.x_advance, place.x_offset, place.y_offset)
            for info, place in zip(buffer.glyph_infos, buffer.glyph_positions)
        ]

    def kern(self, text: str) -> float:
        """How many pixels kerning moves the end of a text."""
        ends = [sum(glyph[1] for glyph in self.shape(text, kern)) for kern in (True, False)]
        return (ends[0] - ends[1]) / PIXEL

    def beside(self, letter: str, others: list[str]) -> dict[str, float]:
        """How many pixels kerning moves each pair of a letter and another character, in both orders."""
        text = letter + "".join(other + letter for other in others)
        glyphs, loose = self.shape(text), self.shape(text, kern=False)
        assert len(glyphs) == len(text) == len(loose) and glyphs[-1] == loose[-1]
        return {text[at : at + 2]: (glyphs[at][1] - loose[at][1]) / PIXEL for at in range(len(text) - 1)}

    @cached_property
    def kerns(self) -> dict[str, float]:
        """How many pixels kerning moves each ordered pair of Latin letters."""
        out: dict[str, float] = {}
        for letter in self.letters:
            out |= self.beside(letter, self.letters)
        assert len(out) == len(self.letters) ** 2
        return out

    @cached_property
    def advances(self) -> dict[str, float]:
        """Each Latin letter's advance without kerning, in pixels."""
        return {letter: self.shape(letter, kern=False)[0][1] / PIXEL for letter in self.letters}

    @cached_property
    def rows(self) -> dict[str, dict[int, tuple[int, int]]]:
        """Each Latin letter's ink: for each row of pixels with some, the first inked column and the one past the last. Every outline is made of level and upright lines on whole pixels."""
        return {letter: self.inked(self.cmap[ord(letter)]) for letter in self.letters}

    def inked(self, name: str) -> dict[int, tuple[int, int]]:
        pen = RecordingPen()
        self.drawn[name].draw(pen)
        contours: list[list[tuple[int, int]]] = []
        for operator, points in pen.value:
            if operator == "moveTo":
                contours.append([points[0]])
            elif operator == "lineTo":
                contours[-1].append(points[0])
            else:
                assert operator == "closePath", f"{name} is drawn with {operator}"
        columns: dict[int, list[int]] = {}
        for contour in contours:
            for (x, y), (_, to) in zip(contour, contour[1:] + contour[:1]):
                assert x % PIXEL == y % PIXEL == 0, f"{name} is off the pixels"
                for row in range(min(y, to) // PIXEL, max(y, to) // PIXEL):
                    columns.setdefault(row, []).append(x // PIXEL)
        return {row: (min(held), max(held)) for row, held in columns.items()}

    def text_rows(self, text: str) -> list[dict[int, tuple[int, int]]]:
        """The ink of each letter of a shaped text, with its marks, as `rows` has it and where the text has it."""
        out: list[dict[int, tuple[int, int]]] = []
        pen = 0
        for name, advance, across, up in self.shape(text):
            assert across % PIXEL == up % PIXEL == 0
            if not (name.startswith("uni03") and out):
                out.append({})
            for row, (left, right) in self.inked(name).items():
                left, right = left + (pen + across) // PIXEL, right + (pen + across) // PIXEL
                held = out[-1].get(row + up // PIXEL, (left, right))
                out[-1][row + up // PIXEL] = (min(held[0], left), max(held[1], right))
            pen += advance
        return out


def clearance(first: dict[int, tuple[int, int]], second: dict[int, tuple[int, int]], advance: float) -> float:
    """The fewest blank pixels between the ink of one letter and that of the next, over the rows that are level and those next to each other. None means that they touch, at a side or a corner."""
    return min(
        (
            advance + second[row + step][0] - first[row][1]
            for row in first
            for step in (-1, 0, 1)
            if row + step in second
        ),
        default=float("inf"),
    )


def gap(first: dict[int, tuple[int, int]], second: dict[int, tuple[int, int]], advance: float) -> float:
    """How many pixels stand between the boxes around two letters' ink."""
    return advance + min(left for left, _ in second.values()) - max(right for _, right in first.values())


def crossings(letters: list[str], apart: dict[str, float], origins: dict[str, float]) -> set[str]:
    """The texts of three letters whose outer two touch across the middle one. `apart` gives how far each pair's ink is apart with no kerning, and `origins` how far kerning moves it."""
    after = {letter: [origins[letter + other] for other in letters] for letter in letters}
    beside = {letter: [apart[letter + other] for other in letters] for letter in letters}
    nearest = {letter: min(beside[letter]) for letter in letters}
    return {
        first + middle + last
        for middle in letters
        for first in letters
        if nearest[first] + origins[first + middle] + min(after[middle]) <= 0
        for last, moved, room in zip(letters, after[middle], beside[first])
        if room + origins[first + middle] + moved <= 0
    }


@pytest.fixture(scope="module", params=["Senior", "Junior"])
def family(request: pytest.FixtureRequest) -> dict[str, Font]:
    return {weight: Font(request.param, weight) for weight in ("Regular", "Bold")}


def test_the_letters_are_all_but_quikscript_and_shavian(family):
    letters = family["Regular"].letters
    assert letters == family["Bold"].letters and len(letters) > 150
    assert set(
        "AZaz\u00c6\u00df\u00f0\u00fe\u0129\u0131\u0237\u1e9e\u00aa\u00ba\u00b5\u03c0\u2113\u2126"
    ) <= set(letters)
    assert set(" 1.-$\u00a0\ue650\U00010450") <= set(family["Regular"].others)


def spaced_by_their_ink(
    font: Font, ink: dict[str, dict[int, tuple[int, int]]], apart: int
) -> dict[str, float]:
    """How far each two letters of `ink` are from where they belong in a font, less the pairs that are there. They belong where their ink is `apart` pixels apart, but the boxes around them share no more than a column, or none where one of the two is a pixel or two wide: such a pair stands as close as that lets it, with its ink farther apart. Bold's boxes are measured as Regular draws them, a pixel farther apart."""
    wide = {letter: gap(rows, rows, 0) for letter, rows in ink.items()}
    astray = {}
    for letter in ink:
        advance = font.shape(letter, kern=False)[0][1] / PIXEL
        for pair, kern in font.beside(letter, list(ink)).items():
            if pair[0] != letter:
                continue
            first, second = ink[letter], ink[pair[1]]
            shared = 0 if max(wide[letter], wide[pair[1]]) > -3 else 1
            placed = max(apart - clearance(first, second, 0), apart - 1 - shared - gap(first, second, 0))
            if advance + kern != placed:
                astray[pair] = advance + kern - placed
    return astray


@pytest.mark.parametrize("weight, apart", [("Regular", 1), ("Bold", 2)])
def test_any_two_letters_stand_where_their_ink_and_their_boxes_let_them(family, weight, apart):
    font, ink = family[weight], family["Regular"].rows
    assert len(font.kerns) > 30000 and not spaced_by_their_ink(font, ink, apart)


def test_a_letter_goes_under_or_over_its_neighbor_where_there_is_room(family):
    """A pair of boxes a pixel apart is kerned by -1 in Regular and by 0 in Bold. An accent keeps its letter from going where the letter without it goes, and an accent wider than its letter lets the letters beside it under it."""
    pairs = {
        "nn": -1,
        "at": -2,
        "a\u00ef": -2,
        "\u00efv": -2,
        "\u00ef\u00ef": -1,
        "To": -3,
        "T\u00f6": -2,
        "LY": -3,
        "rJ": -3,
        "L\u00aa": -3,
        "T\u0131": -2,
        "fi": -1,
        "aj": -2,
        "gj": -1,
        "\u0237i": -1,
    }
    assert {pair: family["Regular"].kerns[pair] for pair in pairs} == pairs
    assert {pair: family["Bold"].kerns[pair] for pair in pairs} == {
        pair: kern + 1 for pair, kern in pairs.items()
    }


def test_no_two_letters_touch_across_a_third(family):
    """However far the two reach over and under it."""
    font = family["Regular"]
    room = {
        first + second: clearance(font.rows[first], font.rows[second], 0)
        for first in font.letters
        for second in font.letters
    }
    origins = {pair: font.advances[pair[0]] + kern for pair, kern in font.kerns.items()}
    assert not crossings(font.letters, room, origins)


def test_the_weights_differ_in_kerning_alone(family):
    assert family["Regular"].advances == family["Bold"].advances


def test_a_letter_keeps_its_distance_from_all_that_is_no_letter(family):
    """From a space, a digit, a mark, a symbol and a Quikscript letter, in both orders and both weights."""
    regular, bold = family["Regular"], family["Bold"]
    assert regular.others == bold.others and len(regular.others) > 150
    astray = []
    for letter in regular.letters:
        light, heavy = regular.beside(letter, regular.others), bold.beside(letter, bold.others)
        for pair, kern in heavy.items():
            wanted = -1 if pair[1] == letter and plain(letter) == "j" else 0
            if not kern == light[pair] == wanted:
                astray.append(pair)
    assert not astray, f"{len(astray)} pairs: {astray[:40]}"


def test_an_accent_typed_over_a_letter_touches_no_neighbor_that_bold_s_spacing_clears(family):
    """Every plain letter that takes accents with one above, beside every letter, but for `WIDE_ACCENTS`. Regular's ink is compared at both weights' kerning. No accent of a j is on the list for a letter without an accent after it."""
    font = family["Regular"]
    letter_of = {name: chr(code) for code, name in font.cmap.items()}
    accents = [chr(code) for code in font.cmap if 0x300 <= code < 0x323]
    assert len(accents) > 8
    touching: set[tuple[str, str]] = set()
    for letter in font.letters:
        for accent in accents if plain(letter) == letter and letter not in UNACCENTED else []:
            typed = letter + accent
            (ink,), held = font.text_rows(typed), letter_of[font.shape(typed)[0][0]]
            for other in font.letters:
                for first, second, pair, texts in (
                    (ink, font.rows[other], held + other, (typed, other)),
                    (font.rows[other], ink, other + held, (other, typed)),
                ):
                    room = clearance(first, second, font.advances[pair[0]])
                    if room + regular_kern(*pair) <= 0 < room + bold_kern(*pair):
                        touching.add(texts)
    assert {text for texts in touching for text in texts if len(text) > 1} == WIDE_ACCENTS
    assert not {texts for texts in touching if texts[0][0] == "j" and plain(texts[1]) == texts[1]}


def test_a_letter_typed_with_marks_is_spaced_as_its_plain_letter(family):
    """By number, over the marks between the two letters, which are also what the letters substituted before a mark are."""
    for text, light, heavy in [
        ("x\u0303j", -2, -1),
        ("aj\u0303", -2, -1),
        ("a\u0304\u0301n", -1, 0),
        ("f\u0301i", -1, -1),
        ("i\u0301n", -2, -1),
        ("di\u0303", -1, 0),
        ("i\u0303t", -2, -1),
        ("\u012f\u0301n", -1, 0),
        ("\u012f\u0301j", -1, -1),
        ("\u0105\u0301j", -1, -1),
        ("\u0105\u0301\u0237", -1, -1),
        ("\u0135i", 0, 0),
        ("j\u0301b", 0, 0),
        ("j\u0302\u0301L", 0, 0),
        ("\u0135o", -1, 0),
        ("\u0135j", -1, -1),
        ("a\u0135", -2, -1),
        ("a\u03281", 0, 0),
        ("a\u0301 ", 0, 0),
    ]:
        assert (family["Regular"].kern(text), family["Bold"].kern(text)) == (light, heavy), text
    for text in (
        "a\u0301n",
        "f\u0301i",
        "\u012f\u0301j",
        "\u0105\u0301j",
        "x\u0304j",
        "x\u0304\u0301n",
        "\u0135i",
        "\u0135o",
        "di\u0303",
        "i\u0303t",
    ):
        first, second = family["Regular"].text_rows(text)
        assert clearance(first, second, 0) >= 1, text


def test_two_letters_with_an_accent_typed_between_or_after_them_are_spaced_by_their_boxes(family):
    """Whatever the accent, since the font measures single glyphs. Each pair has one here that the font has no single glyph for with either letter, so that a shaper leaves it on its own. A j loses its dot before the accent, and kerns as a ȷ there."""
    shavian = [chr(code) for code in range(0x10450, 0x10480)]
    for font, letters, kerned in (
        (family["Regular"], family["Regular"].letters, regular_kern),
        (family["Bold"], family["Bold"].letters, bold_kern),
        (family["Regular"], shavian, lambda first, second: -1),
        (family["Bold"], shavian, lambda first, second: 0),
    ):
        accents = [chr(code) for code in font.cmap if 0x300 <= code < 0x370]
        lone = {
            letter: {
                mark
                for mark in accents
                if len(whole := unicodedata.normalize("NFC", letter + mark)) > 1
                or ord(whole) not in font.cmap
            }
            for letter in letters
        }
        for letter in letters:
            marks = [min(lone[letter] & lone[other]) for other in letters]
            between = "".join(letter + mark + other + mark for mark, other in zip(marks, letters))
            after = "".join(letter + other + mark for mark, other in zip(marks, letters))
            for text, whole, first in ((between, 4, letter.replace("j", "\u0237")), (after, 3, letter)):
                wanted = [kerned(first, other) for other in letters]
                light, loose = font.shape(text), font.shape(text, kern=False)
                assert len(light) == len(text) == len(loose), letter
                moved = [(light[at][1] - loose[at][1]) / PIXEL for at in range(0, len(text), whole)]
                assert moved == wanted, (letter, whole)


def test_shavian_letters_are_spaced_as_latin_ones(family):
    """And no two touch across a third. Each is as far as Bold's from a letter of another script, a space, a digit and a mark."""
    shavian = [chr(code) for code in range(0x10450, 0x10480)]
    regular = family["Regular"]
    ink = {letter: regular.inked(regular.cmap[ord(letter)]) for letter in shavian}
    for weight, apart in (("Regular", 1), ("Bold", 2)):
        assert not spaced_by_their_ink(family[weight], ink, apart), weight
    room, origins = {}, {}
    for letter in shavian:
        advance = regular.shape(letter, kern=False)[0][1] / PIXEL
        for pair, kern in regular.beside(letter, shavian).items():
            if pair[0] == letter:
                room[pair], origins[pair] = clearance(ink[letter], ink[pair[1]], 0), advance + kern
    assert not crossings(shavian, room, origins)
    others = [one for one in family["Regular"].letters + family["Regular"].others if one not in shavian]
    for letter in shavian:
        light, heavy = (family[weight].beside(letter, others) for weight in ("Regular", "Bold"))
        assert light == heavy, letter
