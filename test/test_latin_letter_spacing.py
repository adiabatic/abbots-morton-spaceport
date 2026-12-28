"""How far apart Latin letters stand in Senior and Junior, and Shavian ones: a pixel in Regular, two in Bold.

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
    """How many pixels Bold kerns two Latin letters, or a character that is none before a letter."""
    if plain(second) == "j":
        return 0 if plain(first) in CLEAR_OF_J else -1
    return -1 if plain(first) == "f" and plain(second) in SHORT else 0


def regular_kern(first: str, second: str) -> int:
    """How many pixels Regular kerns two Latin letters. An accented j is a ȷ with an accent on it."""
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


def test_regular_kerns_every_pair_of_letters_a_pixel_closer(family):
    """And one with a j second two, but where its tail would touch the letter before it. A tall letter after a ȷ is a pixel farther, clear of an accent on it."""
    font = family["Regular"]
    astray = [pair for pair, kern in font.kerns.items() if kern != regular_kern(*pair)]
    assert not astray, f"{len(astray)} pairs: {astray[:40]}"
    assert {
        pair: font.kerns[pair]
        for pair in ("fi", "aj", "gj", "\u0105j", "\u00e7j", "f\u00ec", "\u0237i", "ji")
    } == {
        "fi": -1,
        "aj": -2,
        "gj": -1,
        "\u0105j": -1,
        "\u00e7j": -2,
        "f\u00ec": -1,
        "\u0237i": 0,
        "ji": -1,
    }


def test_bold_kerns_a_letter_before_a_j_and_a_short_letter_after_an_f(family):
    font = family["Bold"]
    astray = [pair for pair, kern in font.kerns.items() if kern != bold_kern(*pair)]
    assert not astray, f"{len(astray)} pairs: {astray[:40]}"
    assert {pair: font.kerns[pair] for pair in ("fi", "aj", "gj", "fl", "an")} == {
        "fi": -1,
        "aj": -1,
        "gj": 0,
        "fl": 0,
        "an": 0,
    }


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


def test_regular_letters_stand_a_pixel_apart(family):
    """Between the boxes around their ink. A j's box is its tail's, which goes under the letter before it."""
    font = family["Regular"]
    gaps = {
        pair: gap(font.rows[pair[0]], font.rows[pair[1]], font.advances[pair[0]] + kern)
        for pair, kern in font.kerns.items()
        if plain(pair[1]) != "j"
    }
    # The advance of an î is a pixel wider than its ink asks for, and a tall letter keeps clear of an accent on a ȷ.
    wide = {pair for pair in gaps if pair[0] == "\u00ee" or pair[0] == "\u0237" and plain(pair[1]) in TALL}
    astray = [pair for pair, held in gaps.items() if held != (2 if pair in wide else 1)]
    assert not astray, f"{len(astray)} pairs: {astray[:40]}"
    assert len(gaps) > 20000 and all(
        gaps[pair] == 1 for pair in ("fi", "fl", "ff", "AV", "rn", "f\u00b5", "\u00b5m", "d\u0129", "\u0129t")
    )


def test_no_two_regular_letters_touch(family):
    """Neither at a side nor at a corner."""
    font = family["Regular"]
    touching = [
        pair
        for pair, kern in font.kerns.items()
        if clearance(font.rows[pair[0]], font.rows[pair[1]], font.advances[pair[0]] + kern) <= 0
    ]
    assert not touching, f"{len(touching)} pairs: {touching[:40]}"


def test_an_accent_typed_over_a_letter_touches_no_neighbor_that_bold_s_spacing_clears(family):
    """Every plain letter that takes accents with one above, beside every letter, but for `WIDE_ACCENTS`. Regular's ink is compared at both weights' kerning. No accent of a j is on the list for a letter without an accent after it."""
    font, looser = family["Regular"], family["Bold"]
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
                    if room + font.kerns[pair] <= 0 < room + looser.kerns[pair]:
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
        ("i\u0301n", -1, 0),
        ("di\u0303", -1, 0),
        ("i\u0303t", -1, 0),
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


def test_shavian_letters_stand_a_pixel_apart_in_regular_and_two_in_bold(family):
    """Between the boxes around their ink, so that no two touch; and each is as far as Bold's from a letter of another script, a space, a digit and a mark."""
    shavian = [chr(code) for code in range(0x10450, 0x10480)]
    for weight, apart in (("Regular", 1), ("Bold", 2)):
        font = family[weight]
        # Bold's advances are Regular's, and so is the ink that this measures.
        rows = {letter: family["Regular"].inked(font.cmap[ord(letter)]) for letter in shavian}
        for letter in shavian:
            advance = font.shape(letter, kern=False)[0][1] / PIXEL
            for pair, kern in font.beside(letter, shavian).items():
                if pair[0] == letter:
                    assert gap(rows[letter], rows[pair[1]], advance + kern) == apart, (weight, pair)
    others = [one for one in family["Regular"].letters + family["Regular"].others if one not in shavian]
    for letter in shavian:
        light, heavy = (family[weight].beside(letter, others) for weight in ("Regular", "Bold"))
        assert light == heavy, letter
