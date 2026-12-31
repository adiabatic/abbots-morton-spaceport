"""How far apart Latin letters stand in Senior and Junior, and Shavian ones: where their ink comes nearest, a pixel in Regular and two in Bold, before its strokes widen.

Ink is near on level rows of pixels and on rows next to each other, so letters a pixel apart touch at no side and no corner. No letter goes more than a column into the box around another, so some stand farther apart than that. A C, an O, a Q, a ¢, a © or a ℗ after a C stands that far from it by the boxes around the two, not by their ink. The marks that end a sentence or a part of one stand beside a letter in the same way, but never in its box, and so do those of them that stand outside numbers beside a digit. So do symbols, brackets and quotation marks beside a letter, and two marks side by side. A digit stands beside a Latin letter as another letter does. Digits stand a pixel apart in Regular and two in Bold, by the boxes around them, and a period, a comma, a colon, the symbols set against a number, and the brackets and quotation marks stand as far from every digit. A letter with one combining mark typed after it is one glyph, whose ink is the letter's and the mark's. One with more, or with one on a letter that has an accent of its own, is spaced by the boxes around the plain letters.

The letters are the ones the fonts map that are neither Quikscript nor Shavian, µ, π, Ω, ℓ, ª and º among them, so a letter that is added to a font and to no kern rule of glyph_data/opentype-features.yaml fails here. Kerning is all that differs between the weights beside a Latin letter, whose advances are the same. Beside a Quikscript glyph Bold has half a pixel more, as much as its strokes reach past Regular's: in the glyph's own advance after it, and in the kerning before it (`BOLD_REACH`).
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
TALL = "BDEFGHIJKLMNPRSTUVWXYZbhijklt\u00d0\u00de\u00df\u00fe\u0141\u0142\u00aa\u00ba"
# The letters that Bold's f leans over.
SHORT = "acegimnopqrsuvwxyz\u00b5\u00e6\u00f8"
# The marks that end a sentence or a part of one, or open one, which are kerned beside a letter by their ink.
SENTENCE_MARKS = "!,.:;?\u2026\u00a1\u00bf"
# The ones of them that stand inside a number too.
NUMBER_MARKS = ",.:"
# The capitals and the symbols that are spaced after a C by the boxes around the two. All have the same left side.
ROUND_AFTER_C = "COQ\u00a2\u00a9\u2117"
DIGITS = "0123456789"
# The figure space and the figure dash, which hold a digit's place, and the punctuation space, which holds a period's.
FIGURES = DIGITS + "\u2007\u2012"
PUNCTUATION_SPACE = "\u2008"
# The superscripts and subscripts.
SCRIPTS = (
    "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"
    "\u2080\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088\u2089"
)
# The symbols that are set against a number, the superscripts and subscripts among them.
NUMBER_SYMBOLS = (
    "$\u00a2\u00a3\u00a5\u20ac\u20b9\u00a4%\u00b0#\u2116\u00a7\u2032\u2033\u2034"
    "+\u2212\u00b1\u00d7\u00f7*\u221a=\u2260\u2248<>\u2264\u2265~-\u2010\u2011\u2013\u2014\u2015/\u2215\u2044\\\u00b7\u2219"
    "\u00bd\u00bc\u00be\u2153\u2154\u215b\u215c\u215d\u215e"
    "&@_\u2122\u00ae\u00a9\u2117\u2020\u2021\u2022"
) + SCRIPTS
# The symbols that are kerned beside a letter by their ink.
SYMBOLS = NUMBER_SYMBOLS + "\u2012"
# The quotation marks that stand high, and all of them, which are not kerned beside each other.
HIGH_QUOTES = "'\"\u2018\u2019\u201c\u201d"
QUOTES = HIGH_QUOTES + "\u201a\u201e\u00ab\u00bb\u2039\u203a"
# The brackets and quotation marks, which are kerned beside a letter by their ink.
BRACKETS_AND_QUOTES = "()[]{}" + QUOTES
SHAVIAN = [chr(code) for code in range(0x10450, 0x10480)]
ANGLE_PARENTHESES = "\ue66e\ue66f"
# The Quikscript letters. Of the code points among them, U+E66D is unassigned, and two are the angle parentheses.
QUIKSCRIPT = [chr(code) for code in range(0xE650, 0xE67F) if code not in (0xE66D, 0xE66E, 0xE66F)]
# How many pixels farther Bold kerns a glyph that is not Quikscript from a Quikscript one after it.
BOLD_REACH = 0.5
# The middle dot, which is the namer dot too, and its lowered form. Bold's advance has `BOLD_REACH` in it, and the kerning before a glyph that is not Quikscript takes it back.
DOT_GLYPHS = ("periodcentered", "periodcentered.lowered")
# The marks that glyph_data/punctuation.yaml kerns before Quikscript letters, most of them closer to some letters than to others.
KERNED_BY_QUIKSCRIPT_LETTER = "!,.:;?\u2026()[]'\"\u2018\u2019\u201c\u201d\u00ab\u00bb\u2039\u203a-\u2010\u2011\u2012\u2013\u2014/\u2215\u00b7"


def plain(letter: str) -> str:
    """The letter without its accents and with its dot."""
    base = unicodedata.normalize("NFD", letter)[0]
    return DOTLESS.get(base, base)


def bold_kern(first: str, second: str) -> int:
    """How many pixels Bold kerns two Latin letters where an accent typed separately is between them or after them."""
    if plain(second) == "j":
        return 1 if plain(first) in CLEAR_OF_J else 0
    return 0 if plain(first) == "f" and plain(second) in SHORT else 1


def regular_kern(first: str, second: str) -> int:
    """How many pixels Regular kerns two Latin letters where an accent typed separately is between them or after them. An accented j is a ȷ with an accent on it."""
    if first in ("\u0237", "\u0135") and plain(second) in TALL:
        return 0 if plain(second) == "j" else 1
    return -1 if plain(second) == "j" and plain(first) not in CLEAR_OF_J and first not in UNDERHUNG else 0


def bold_reach(pair: str) -> float:
    """How many pixels farther than Regular Bold kerns a pair whose first character is not Quikscript. A space has no strokes."""
    quikscript = pair[-1] in ANGLE_PARENTHESES or pair[-1] in QUIKSCRIPT
    return BOLD_REACH if quikscript and unicodedata.category(pair[0])[0] != "Z" else 0


def unclosed_kern(pair: str) -> int:
    """How many pixels Regular kerns a pair that is not closed up, and Bold too but for `bold_reach`. The boxes around two glyphs' ink stand two pixels apart, of which one is the blank pixel on the first one's right. A space has its room in its own width, but for the figure space and the punctuation space, which are kerned as a digit and a period. What follows an angle parenthesis is a pixel from it."""
    room = unicodedata.category(pair[0])[0] == "Z" and pair[0] not in FIGURES + PUNCTUATION_SPACE
    return 0 if room or pair[0] in ANGLE_PARENTHESES or pair[-1] in " \u00a0" else 1


class Font:
    """A font, its characters in three parts and its glyphs' ink."""

    def __init__(self, family: str, weight: str):
        path = SITE / f"AbbotsMortonSpaceportSans{family}-{weight}.otf"
        file = TTFont(path)
        self.weight = weight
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

    def shape(self, text: str, kern: bool = True, **features: bool) -> list[tuple[str, int, int, int]]:
        """Each glyph of a text under these features: its name, its advance, and its offset across and up."""
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(self.shaper, buffer, {"kern": kern, **features})
        return [
            (self.names[info.codepoint], place.x_advance, place.x_offset, place.y_offset)
            for info, place in zip(buffer.glyph_infos, buffer.glyph_positions)
        ]

    def room(self, name: str) -> float:
        """How many pixels of a glyph's advance are room for the reach of Bold's strokes, a Quikscript glyph aside. It counts as kerning here, so that a pair with a middle dot reads as any other."""
        return BOLD_REACH if self.weight == "Bold" and name in DOT_GLYPHS else 0

    def advance(self, text: str) -> float:
        """How many pixels the first glyph of a text advances without kerning."""
        name, advance = self.shape(text, kern=False)[0][:2]
        return advance / PIXEL - self.room(name)

    def kern(self, text: str) -> float:
        """How many pixels kerning moves the end of a text."""
        kerned, loose = self.shape(text), self.shape(text, kern=False)
        ends = [sum(glyph[1] for glyph in glyphs) for glyphs in (kerned, loose)]
        return (ends[0] - ends[1]) / PIXEL + sum(self.room(glyph[0]) for glyph in kerned[:-1])

    def beside(self, letter: str, others: list[str]) -> dict[str, float]:
        """How many pixels kerning moves each pair of a letter and another character, in both orders. Either may be a letter and its mark, which are one glyph."""
        texts = [letter] + [text for other in others for text in (other, letter)]
        glyphs, loose = self.shape("".join(texts)), self.shape("".join(texts), kern=False)
        assert len(glyphs) == len(texts) == len(loose) and glyphs[-1] == loose[-1]
        return {
            first + second: (kerned[1] - unkerned[1]) / PIXEL + self.room(kerned[0])
            for first, second, kerned, unkerned in zip(texts, texts[1:], glyphs, loose)
        }

    def after(self, letter: str, others: list[str]) -> dict[str, float]:
        """How many pixels from the start of a letter each other character starts after it, kerning included, in a run where the letter stands before and after each of them. Either may be a letter and its mark, which are one glyph. No glyph of the run is offset, and the letter that ends it is as it is alone and unkerned."""
        texts = [letter] + [text for other in others for text in (other, letter)]
        glyphs = self.shape("".join(texts))
        assert len(glyphs) == len(texts) and glyphs[-1] == self.shape(letter, kern=False)[0]
        assert all(glyph[2:] == (0, 0) for glyph in glyphs)
        return {letter + other: glyph[1] / PIXEL for other, glyph in zip(others, glyphs[::2])}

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
        return {letter: self.advance(letter) for letter in self.letters}

    @cached_property
    def rows(self) -> dict[str, dict[int, tuple[int, int]]]:
        """Each Latin letter's ink: for each row of pixels with some, the first inked column and the one past the last. Every outline is made of level and upright lines on whole pixels."""
        return {letter: self.inked(self.cmap[ord(letter)]) for letter in self.letters}

    @cached_property
    def typed(self) -> dict[str, dict[int, tuple[int, int]]]:
        """The ink of each Latin letter with one combining mark after it that is one glyph and no character of its own, as `rows` has the letters'."""
        marks = [chr(code) for code in self.cmap if unicodedata.combining(chr(code))]
        shaped = {letter + mark: self.shape(letter + mark) for letter in self.letters for mark in marks}
        names = {text: glyphs[0][0] for text, glyphs in shaped.items() if len(glyphs) == 1}
        return {text: self.inked(name) for text, name in names.items() if name not in self.cmap.values()}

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


def placement(near: float, boxes: float, apart: int, shared: int) -> float:
    """How far from the start of one glyph the next one starts where their ink is `apart` pixels apart, or as close to that as it comes with the boxes around the two sharing `shared` columns, given their `clearance` and `gap` with no advance. Where no two rows are level or next to each other, as with a period and ª, the boxes are `apart` pixels apart."""
    return max(apart - (boxes if near == float("inf") else near), apart - 1 - shared - boxes)


def placed(
    first: dict[int, tuple[int, int]], second: dict[int, tuple[int, int]], apart: int, shared: int
) -> float:
    """The `placement` of two glyphs by their ink."""
    return placement(clearance(first, second, 0), gap(first, second, 0), apart, shared)


class Edges:
    """The edges of a glyph's ink as `clearance` and `gap` read them: the left and right sides of the box around it, the column past the last inked one of each row, and for each row level with some ink or next to it, the first inked column over that row and the rows beside it."""

    def __init__(self, rows: dict[int, tuple[int, int]]):
        self.left = min(left for left, _ in rows.values())
        self.right = max(right for _, right in rows.values())
        self.rights = [(row, right) for row, (_, right) in rows.items()]
        self.near: dict[int, int] = {}
        for row, (left, _) in rows.items():
            for beside in (row - 1, row, row + 1):
                self.near[beside] = min(self.near.get(beside, left), left)


def placed_by_edges(first: Edges, second: Edges, apart: int, shared: int) -> float:
    """What `placed` gives for the ink these edges are of."""
    near = min(second.near.get(row, float("inf")) - right for row, right in first.rights)
    return placement(near, second.left - first.right, apart, shared)


def spaced_by_their_ink(
    font: Font, ink: dict[str, dict[int, tuple[int, int]]], apart: int
) -> dict[str, float]:
    """How far each two letters of `ink`, or a letter and a digit, are from where they belong in a font, less the pairs that are there. They belong where their ink is `apart` pixels apart, but the boxes around them share no more than a column, or none where one of the two is a pixel or two wide: such a pair stands as close as that lets it, with its ink farther apart. The boxes themselves are `apart` pixels apart where one of `ROUND_AFTER_C` follows a C. Bold's boxes are measured as Regular draws them, a pixel farther apart. Where a pair stands is where the first one's kerned advance in a run of such pairs puts the second."""
    edges = {letter: Edges(rows) for letter, rows in ink.items()}
    narrow = {letter: one.right - one.left < 3 for letter, one in edges.items()}
    astray = {}
    for letter, first in edges.items():
        starts = font.after(letter, list(ink))
        for other, second in edges.items():
            if letter in DIGITS and other in DIGITS:
                continue
            pair = letter + other
            shared = 0 if narrow[letter] or narrow[other] else 1
            if plain(letter) == "C" and plain(other) in ROUND_AFTER_C:
                shared = -1
            wanted = placed_by_edges(first, second, apart, shared)
            if starts[pair] != wanted:
                astray[pair] = starts[pair] - wanted
    return astray


@pytest.mark.parametrize("weight, apart", [("Regular", 1), ("Bold", 2)])
def test_any_two_letters_stand_where_their_ink_and_their_boxes_let_them(family, weight, apart):
    """Each with one combining mark or without, and so do a letter and a digit."""
    regular = family["Regular"]
    digits = {digit: regular.inked(regular.cmap[ord(digit)]) for digit in DIGITS}
    assert len(regular.rows) > 150 and len(regular.typed) > 400
    assert not spaced_by_their_ink(family[weight], regular.rows | regular.typed | digits, apart)


def test_edges_place_two_glyphs_as_their_ink_does(family):
    """`placed_by_edges` gives what `placed` gives, for marks, digits and letters, two of which have no rows level or next to each other."""
    regular = family["Regular"]
    ink = {one: regular.inked(regular.cmap[ord(one)]) for one in SENTENCE_MARKS + DIGITS + "il\u00aaxmT"}
    assert clearance(ink["."], ink["\u00aa"], 0) == float("inf")
    edges = {one: Edges(rows) for one, rows in ink.items()}
    unlike = {
        (first, second, apart, shared): (by_edges, by_ink)
        for first in ink
        for second in ink
        for apart in (1, 2)
        for shared in (0, 1)
        for by_edges, by_ink in [
            (
                placed_by_edges(edges[first], edges[second], apart, shared),
                placed(ink[first], ink[second], apart, shared),
            )
        ]
        if by_edges != by_ink
    }
    assert not unlike


@pytest.mark.parametrize("weight, apart", [("Regular", 1), ("Bold", 2)])
def test_a_mark_stands_where_its_ink_and_its_box_let_it(family, weight, apart):
    """Each of `SENTENCE_MARKS`, `SYMBOLS` and `BRACKETS_AND_QUOTES` does before and after each Latin letter, with one combining mark or without, and each Shavian one, and is never over or under it. So does each of `SENTENCE_MARKS` but `NUMBER_MARKS` beside each digit. The boxes are `apart` pixels apart where one of `ROUND_AFTER_C` follows a C."""
    font, regular = family[weight], family["Regular"]
    marks = {
        mark: regular.inked(regular.cmap[ord(mark)])
        for mark in SENTENCE_MARKS + SYMBOLS + BRACKETS_AND_QUOTES
    }
    others = {one: regular.inked(regular.cmap[ord(one)]) for one in [*SHAVIAN, *DIGITS]}
    advances = {mark: font.advance(mark) for mark in marks}
    astray = {}
    for letter, ink in (regular.rows | regular.typed | others).items():
        advance = font.advance(letter)
        kerns = font.beside(letter, list(marks))
        for mark, drawn in marks.items():
            if letter in DIGITS and (mark in NUMBER_MARKS or mark not in SENTENCE_MARKS):
                continue
            boxed = plain(letter) == "C" and mark in ROUND_AFTER_C
            for pair, start, wanted in (
                (letter + mark, advance, placed(ink, drawn, apart, -1 if boxed else 0)),
                (mark + letter, advances[mark], placed(drawn, ink, apart, 0)),
            ):
                if start + kerns[pair] != wanted:
                    astray[pair] = start + kerns[pair] - wanted
    assert not astray


@pytest.mark.parametrize("weight, apart", [("Regular", 1), ("Bold", 2)])
def test_two_marks_or_symbols_stand_where_their_ink_and_their_boxes_let_them(family, weight, apart):
    """Side by side, two of `SENTENCE_MARKS`, `BRACKETS_AND_QUOTES` and `NUMBER_SYMBOLS`, neither over nor under the other. Two of `QUOTES` and two of the periods and ellipses are not closed up, and neither is a middle dot beside anything but one of `SCRIPTS`. One of `HIGH_QUOTES` is as close to a period, a comma or an ellipsis after it in Bold as in Regular."""
    font, regular = family[weight], family["Regular"]
    marks, dots = SENTENCE_MARKS + BRACKETS_AND_QUOTES, "\u00b7\u2219"
    ink = {one: regular.inked(regular.cmap[ord(one)]) for one in marks + NUMBER_SYMBOLS}
    astray = {}
    for first, rows in ink.items():
        advance = font.advance(first)
        kerns = font.beside(first, list(ink))
        for second, others in ink.items():
            pair = first + second
            wanted = placed(rows, others, apart, 0) - advance
            if (
                {first, second} <= set(QUOTES)
                or {first, second} <= {".", "\u2026"}
                or ({first, second} & set(dots) and not {first, second} & set(SCRIPTS))
            ):
                wanted = unclosed_kern(pair)
            elif first in HIGH_QUOTES and second in ",.\u2026":
                wanted = 0
            if kerns[pair] != wanted:
                astray[pair] = kerns[pair] - wanted
    assert not astray


def test_numbers_line_up_in_a_column(family):
    """Each digit is as wide as the others, and is kerned alike beside each digit, each of `NUMBER_MARKS`, each of `NUMBER_SYMBOLS` and each of `BRACKETS_AND_QUOTES`: not at all in Regular and by a pixel in Bold. The characters that hold a digit's or a period's place are kerned as those are."""
    beside = [*FIGURES, *NUMBER_MARKS, PUNCTUATION_SPACE, *NUMBER_SYMBOLS, *BRACKETS_AND_QUOTES]
    for weight, kern in (("Regular", 0), ("Bold", 1)):
        font = family[weight]
        assert len({font.shape(figure, kern=False)[0][1] for figure in FIGURES}) == 1
        for figure in FIGURES:
            assert set(font.beside(figure, beside).values()) == {kern}, figure
        columns = ("12.50", "\u20078.47", "\u2007\u2012.\u2012\u2012", "11\u2008\u2007\u2007")
        assert len({sum(glyph[1] for glyph in font.shape(text)) for text in columns}) == 1


@pytest.mark.parametrize("weight, apart", [("Regular", 1), ("Bold", 2)])
def test_a_shavian_letter_stands_beside_a_latin_one_or_a_digit_where_their_ink_lets_it(family, weight, apart):
    """In either order, neither over nor under the other."""
    font, regular = family[weight], family["Regular"]
    ink = {one: regular.inked(regular.cmap[ord(one)]) for one in [*regular.letters, *DIGITS, *SHAVIAN]}
    advances = {one: font.advance(one) for one in ink}
    astray = {}
    for letter in SHAVIAN:
        for pair, kern in font.beside(letter, [*regular.letters, *DIGITS]).items():
            first, second = pair
            wanted = placed(ink[first], ink[second], apart, 0)
            if advances[first] + kern != wanted:
                astray[pair] = advances[first] + kern - wanted
    assert not astray


@pytest.mark.parametrize("variant", ["Senior", "Junior"])
def test_a_quikscript_letter_is_a_pixel_from_what_is_before_it_and_what_is_after_it(variant):
    """From a Latin or Shavian letter, a digit, and each of `SENTENCE_MARKS`, `SYMBOLS` and `BRACKETS_AND_QUOTES` that is none of `KERNED_BY_QUIKSCRIPT_LETTER`, by the boxes around their ink. Bold's ink is measured as Regular draws it, which leaves it half a pixel more. A j before or after one is kerned for its tail. A \u221a is drawn with a blank column on its left, which stays. A \u00b0 is drawn with one on its right, which the kerning takes away."""
    regular = Font(variant, "Regular")
    marks = [
        one
        for one in SENTENCE_MARKS + SYMBOLS + BRACKETS_AND_QUOTES
        if one not in KERNED_BY_QUIKSCRIPT_LETTER
    ]
    others = [one for one in [*regular.letters, *SHAVIAN, *DIGITS, *marks] if plain(one) != "j"]
    ink: dict[str, dict[int, tuple[int, int]]] = {}
    for font, reach in ((regular, 0), (Font(variant, "Bold"), BOLD_REACH)):
        astray = {}
        for letter in QUIKSCRIPT:
            for other in others:
                for text in (letter + other, other + letter):
                    (first, advance, _, _), (second, _, across, _) = font.shape(text)
                    for name in (first, second):
                        if name not in ink:
                            ink[name] = regular.inked(name)
                    apart = gap(ink[first], ink[second], (advance + across) / PIXEL)
                    if apart != 1 + reach + (text[1] == "\u221a"):
                        astray[text] = apart
        assert not astray, f"{len(astray)} pairs: {list(astray.items())[:20]}"


@pytest.mark.parametrize("weight", ["Regular", "Bold"])
def test_junior_sets_quikscript_letters_as_senior_sets_them_unjoined(weight):
    """Every pair of a Quikscript letter and any character, in both orders, stands in Junior as in Senior under ss10. So does a pair of Quikscript letters with a ZWNJ between them, or with a variation selector after either."""
    junior, senior = Font("Junior", weight), Font("Senior", weight)
    selected = [one + "\ufe00" for one in "\ue666\ue67a"]
    texts = [
        text
        for letter in QUIKSCRIPT
        for other in map(chr, sorted(junior.cmap))
        for text in (letter + other, other + letter)
    ]
    texts += [first + "\u200c" + second for first in QUIKSCRIPT for second in QUIKSCRIPT]
    texts += [text for one in selected for other in QUIKSCRIPT for text in (one + other, other + one)]
    astray = [
        text
        for text in texts
        if [glyph[1:] for glyph in junior.shape(text)]
        != [glyph[1:] for glyph in senior.shape(text, ss10=True)]
    ]
    assert not astray, f"{len(astray)} of {len(texts)} texts: {astray[:20]}"


def test_a_digit_keeps_its_distance_from_all_else(family):
    """From a space, a bar and an arrow, in both orders and both weights."""
    kerned = {*FIGURES, *SENTENCE_MARKS, PUNCTUATION_SPACE, *NUMBER_SYMBOLS, *BRACKETS_AND_QUOTES}
    others = [
        one for one in family["Regular"].others if one not in kerned and one not in SHAVIAN + QUIKSCRIPT
    ]
    assert set(" |\u2192") <= set(others)
    for weight, font in family.items():
        for digit in DIGITS:
            astray = {
                pair: kern
                for pair, kern in font.beside(digit, others).items()
                if kern != unclosed_kern(pair) + (bold_reach(pair) if weight == "Bold" else 0)
            }
            assert not astray


def test_a_mark_closes_up_where_there_is_room(family):
    """A pair of boxes a pixel apart is not kerned in Regular and is kerned by 1 in Bold."""
    pairs = {
        "g?": -1,
        "d?": 0,
        "?a": 0,
        "g!": 0,
        "g.": 0,
        ".g": 0,
        "T.": -1,
        ".T": -1,
        "o,": -1,
        "n,": 0,
        "l-": 0,
        "-k": 0,
        "T-": -1,
        "d/": 0,
        "\u00b0C": -1,
        "S$": 0,
        "l\u00b7": 0,
        "\u00b7l": 0,
        "(a": -1,
        "n\u2019": 0,
        "C#": -1,
        "\u00bfQ": -1,
        ").": 0,
        ".\u201d": 0,
        "?!": 0,
        "\U00010451-": 0,
        "__": 0,
        "--": 0,
        "->": -1,
        "\u2019t": 0,
        "1?": -1,
        "7.": 0,
        "\U0001045a.": -1,
    }
    for weight, step in (("Regular", 0), ("Bold", 1)):
        assert {pair: family[weight].kern(pair) - step for pair in pairs} == pairs


def test_a_letter_goes_under_or_over_its_neighbor_where_there_is_room(family):
    """A pair of boxes a pixel apart is not kerned in Regular and is kerned by 1 in Bold. An accent keeps its letter from going where the letter without it goes, and an accent wider than its letter lets the letters beside it under it."""
    pairs = {
        "nn": 0,
        "at": -1,
        "a\u00ef": -1,
        "\u00efv": -1,
        "\u00ef\u00ef": 0,
        "To": -2,
        "T\u00f6": -1,
        "T\u014d": -1,
        "a\u0135": -1,
        "LY": -2,
        "rJ": -2,
        "L\u00aa": -2,
        "T\u0131": -1,
        "fi": 0,
        "aj": -1,
        "gj": 0,
        "\u0237i": 0,
        "2n": 0,
        "s1": 0,
        "T4": 0,
        "r7": -2,
        "1T": -2,
        "l7": 0,
    }
    assert {pair: family["Regular"].kern(pair) for pair in pairs} == pairs
    assert {pair: family["Bold"].kern(pair) for pair in pairs} == {
        pair: kern + 1 for pair, kern in pairs.items()
    }


def test_no_two_letters_touch_across_a_third(family):
    """However far the two reach over and under it. Digits are among the three."""
    font = family["Regular"]
    ones = [*font.letters, *DIGITS]
    ink = {one: font.inked(font.cmap[ord(one)]) for one in ones}
    room = {first + second: clearance(ink[first], ink[second], 0) for first in ones for second in ones}
    origins = {}
    for one in ones:
        advance = font.advance(one)
        origins |= {pair: advance + kern for pair, kern in font.beside(one, ones).items() if pair[0] == one}
    assert not crossings(ones, room, origins)


def test_a_letter_starts_at_its_origin_and_has_a_pixel_of_room_on_its_right(family):
    """By the box around its ink, accents included."""
    font = family["Regular"]
    room = {
        letter: (
            min(left for left, _ in ink.values()),
            font.advances[letter] - max(right for _, right in ink.values()),
        )
        for letter, ink in font.rows.items()
    }
    assert {letter for letter, sides in room.items() if sides != (0, 1)} == set()


def test_the_weights_differ_in_kerning_alone(family):
    assert family["Regular"].advances == family["Bold"].advances


def test_a_letter_keeps_its_distance_from_all_that_is_no_letter(family):
    """From a space, and a mark or a symbol that is neither a digit nor one of `SENTENCE_MARKS`, `SYMBOLS` and `BRACKETS_AND_QUOTES`, in both orders and both weights."""
    regular, bold = family["Regular"], family["Bold"]
    assert regular.others == bold.others and set(SENTENCE_MARKS) < set(regular.others)
    kerned = {*SENTENCE_MARKS, *SYMBOLS, *BRACKETS_AND_QUOTES, *DIGITS, *SHAVIAN, *QUIKSCRIPT}
    others = [one for one in regular.others if one not in kerned]
    assert set(" |\u2192") <= set(others)
    astray = []
    for letter in [*regular.letters, *regular.typed]:
        light, heavy = regular.beside(letter, others), bold.beside(letter, others)
        for pair, kern in heavy.items():
            wanted = unclosed_kern(pair) - (pair.endswith(letter) and plain(letter) == "j")
            if (light[pair], kern) != (wanted, wanted + bold_reach(pair)):
                astray.append(pair)
    assert not astray, f"{len(astray)} pairs: {astray[:40]}"


def test_a_mark_is_ink_of_the_letter_before_it(family):
    """Two letters stand a pixel apart in Regular where the ink of either's mark comes nearest to the other. A mark above lets a letter move in under it, and one below lets one in over it."""
    for text in (
        "i\u030ab",
        "ni\u030a",
        "bl\u0303",
        "l\u0303b",
        "j\u0303b",
        "x\u0303b",
        "To\u030b",
        "Tj\u030b",
        "q\u0327j",
        "x\u0328j",
        "f\u0301i",
    ):
        first, second = family["Regular"].text_rows(text)
        assert clearance(first, second, 0) == 1, text
    assert family["Regular"].kern("i\u030an") == family["Regular"].kern("\u00efn") == -1


def test_a_letter_typed_with_marks_is_spaced_as_its_plain_letter(family):
    """By number, over the two marks between the two letters or after them, or the one on an accented letter, and beside what is no letter."""
    for text, light, heavy in [
        ("x\u0303\u0301j", -1, 0),
        ("aj\u0303\u0301", -1, 0),
        ("a\u0304\u0301n", 0, 1),
        ("f\u0301\u0304i", 0, 0),
        ("di\u0303\u0301", 0, 1),
        ("\u012f\u0301n", 0, 1),
        ("\u012f\u0301j", 0, 0),
        ("\u0105\u0301j", 0, 0),
        ("\u0105\u0301\u0237", 0, 0),
        ("j\u0308\u0301i", 1, 1),
        ("j\u0302\u0301L", 1, 1),
        ("j\u0308\u0301o", 0, 1),
        ("j\u0308\u0301j", 0, 0),
        ("aj\u0308\u0301", -1, 0),
        ("a\u0328\u03011", 0, 1),
        ("5x\u0303\u0301", 0, 1),
        ("\u201cx\u0303\u0301", 1, 1),
        ("x\u0303\u0301)", 1, 1),
        ("j\u0308\u03015", 1, 1),
        ("x\u0301 ", 0, 0),
        ("g\u0303\u0301?", 0, 1),
        ("?x\u0303\u0301", 0, 1),
        ("e\u0304\u0301.", 0, 1),
    ]:
        assert (family["Regular"].kern(text), family["Bold"].kern(text)) == (light, heavy), text
    for text in (
        "x\u0304\u0301n",
        "\u012f\u0301j",
        "\u0105\u0301j",
        "j\u0308\u0301i",
        "j\u0308\u0301o",
        "j\u0308\u03015",
        "di\u0303\u0301",
    ):
        first, second = family["Regular"].text_rows(text)
        assert clearance(first, second, 0) >= 1, text


def test_two_letters_with_an_accent_typed_between_or_after_them_are_spaced_by_their_boxes(family):
    """Whatever the accents, since the font measures single glyphs. Each letter has a cedilla and an ogonek here, which no single glyph of the font has both of, so that a mark is left on its own."""
    for font, letters, kerned in (
        (family["Regular"], family["Regular"].letters, regular_kern),
        (family["Bold"], family["Bold"].letters, bold_kern),
        (family["Regular"], SHAVIAN, lambda first, second: 0),
        (family["Bold"], SHAVIAN, lambda first, second: 1),
    ):
        marks = "\u0327\u0328"
        for letter in letters:
            between = "".join(letter + marks + other + marks for other in letters)
            after = "".join(letter + other + marks for other in letters)
            # An l with a cedilla is one glyph, whose cedilla the tail of a j stays clear of.
            for text, first in ((between, unicodedata.normalize("NFC", letter + marks)[0]), (after, letter)):
                wanted = [kerned(first, other) for other in letters]
                light, loose = font.shape(text), font.shape(text, kern=False)
                bases = [at for at, (name, *_) in enumerate(loose) if not name.startswith("uni03")]
                assert len(bases) == 2 * len(letters) and len(light) == len(loose), letter
                moved = [(light[at][1] - loose[at][1]) / PIXEL for at in bases[::2]]
                assert moved == wanted, letter


def test_shavian_letters_are_spaced_as_latin_ones(family):
    """And no two touch across a third. Regular's are kerned as Bold's are, but for Bold's reach, beside a Quikscript letter, a space, and a mark or a symbol that is none of `SENTENCE_MARKS`, `SYMBOLS` and `BRACKETS_AND_QUOTES`."""
    shavian = SHAVIAN
    regular = family["Regular"]
    ink = {letter: regular.inked(regular.cmap[ord(letter)]) for letter in shavian}
    for weight, apart in (("Regular", 1), ("Bold", 2)):
        assert not spaced_by_their_ink(family[weight], ink, apart), weight
    room, origins = {}, {}
    for letter in shavian:
        advance = regular.advance(letter)
        for pair, kern in regular.beside(letter, shavian).items():
            if pair[0] == letter:
                room[pair], origins[pair] = clearance(ink[letter], ink[pair[1]], 0), advance + kern
    assert not crossings(shavian, room, origins)
    kerned = {*shavian, *regular.letters, *DIGITS, *SENTENCE_MARKS, *SYMBOLS, *BRACKETS_AND_QUOTES}
    others = [one for one in regular.letters + regular.others if one not in kerned]
    for letter in shavian:
        light, heavy = (family[weight].beside(letter, others) for weight in ("Regular", "Bold"))
        assert {pair: kern + bold_reach(pair) for pair, kern in light.items()} == heavy, letter
