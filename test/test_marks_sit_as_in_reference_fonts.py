"""Each mark on a Latin letter is on the part of the letter where a font made with care has it: a cedilla under the left leg of ḩ, not under the gap between its legs. The fonts in reference/ are there to be compared with and are no part of these; the letter is scaled to the width of ours. A mark is compared with the first of them that has a place for it: Inter, which puts a cedilla or an ogonek on few letters, then Noto Sans, then Andika. Noto Sans is version 1.06, since version 2 centers such a mark under a letter it has no place for one on."""

import unicodedata
from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
REFERENCES = [
    ROOT / "reference" / name for name in ("Inter-Regular.otf", "NotoSans-Regular.ttf", "Andika-Regular.ttf")
]
FONTS = [ROOT / "site" / f"AbbotsMortonSpaceportSans{name}-Regular.otf" for name in ("Junior", "Senior")]
MARKS = "\u0300\u0301\u0302\u0303\u0304\u0306\u0307\u0308\u030a\u030b\u0327\u0328"
# How far apart the two may be, in our pixels: one, and half of one for a mark that cannot be centered.
ROOM = 1.5
DOTLESS = {"i": "\u0131", "j": "\u0237"}
# The letters whose marks above have another place here: an I has serifs and a J a bar, which Inter's lack, h and k have theirs centered where Inter has them over the stem, and Inter sets a Greek accent before the ohm sign.
ELSEWHERE = "IJhk\u2126"


class Outline(BasePen):
    """The contours of the glyphs drawn with it, as points, each curve as four lines."""

    def __init__(self, glyphs):
        super().__init__(glyphs)
        self.contours: list[list[tuple[float, float]]] = []

    def _moveTo(self, pt):
        self.contours.append([pt])

    def _lineTo(self, pt):
        self.contours[-1].append(pt)

    def _curveToOne(self, pt1, pt2, pt3):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = self.contours[-1][-1], pt1, pt2, pt3
        for t in (0.25, 0.5, 0.75, 1):
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t**2, t**3
            self.contours[-1].append((a * ax + b * bx + c * cx + d * dx, a * ay + b * by + c * cy + d * dy))


class Ink:
    """The ink of a font's texts, in squares, so many to an em."""

    def __init__(self, path: Path, squares: int):
        font = TTFont(path)
        self.glyphs, self.order = font.getGlyphSet(), font.getGlyphOrder()
        self.cmap = font.getBestCmap() or {}
        self.font = hb.Font(hb.Face(hb.Blob.from_file_path(str(path))))
        self.step = self.font.scale[0] / squares  # pyright: ignore[reportAttributeAccessIssue]

    def shape(self, text: str):
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(self.font, buffer)
        return [(self.order[i.codepoint], p) for i, p in zip(buffer.glyph_infos, buffer.glyph_positions)]

    def places(self, text: str) -> bool:
        """Whether the font has one glyph for the letter and its mark, or attaches the mark."""
        glyphs = self.shape(text)
        return ".notdef" not in [name for name, _ in glyphs] and (
            len(glyphs) == 1 or (glyphs[-1][1].x_offset, glyphs[-1][1].y_offset) != (0, 0)
        )

    def edges(self, text: str) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        out, across = [], 0
        for name, place in self.shape(text):
            pen = Outline(self.glyphs)
            self.glyphs[name].draw(pen)
            for contour in pen.contours:
                moved = [(x + across + place.x_offset, y + place.y_offset) for x, y in contour]
                out += zip(moved, moved[1:] + moved[:1])
            across += place.x_advance
        return out

    def cells(self, text: str) -> set[tuple[int, int]]:
        """The squares whose middles have ink."""
        out: set[tuple[int, int]] = set()
        edges = self.edges(text)
        rows = [int(y // self.step) for edge in edges for _, y in edge]
        for row in range(min(rows), max(rows) + 1):
            line, turns = (row + 0.5) * self.step, []
            for (x, y), (to_x, to_y) in edges:
                if (y > line) != (to_y > line):
                    turns.append((x + (line - y) * (to_x - x) / (to_y - y), 1 if to_y > y else -1))
            wound = 0
            for (x, turn), (end, _) in zip(sorted(turns), sorted(turns)[1:] + [(0, 0)]):
                wound += turn
                if wound:
                    out |= {(at, row) for at in range(round(x / self.step), round(end / self.step))}
        return out

    def place(self, letter: str, mark: str) -> tuple[float, int] | None:
        """How far along the letter's width a mark is, by its middle for one above and by where it hangs from for one below, and the letter's width in squares. The mark is the ink past the letter's own rows, and None means that there is none."""
        below = unicodedata.combining(mark) != 230
        rows = {y for _, y in self.cells(letter if below else DOTLESS.get(letter, letter))}
        whole = self.cells(letter + mark)
        past = {(x, y) for x, y in whole if (y < min(rows) if below else y > max(rows))}
        if not past:
            return None
        edge = max(y for _, y in past)
        columns = [x for x, y in past if not below or y == edge]
        body = [x for x, y in whole if min(rows) <= y <= max(rows)]
        width = max(body) + 1 - min(body)
        return ((min(columns) + max(columns) + 1) / 2 - min(body)) / width, width


@pytest.fixture(scope="module")
def references() -> list[Ink]:
    return [Ink(path, 64) for path in REFERENCES]


@pytest.mark.parametrize("path", FONTS, ids=lambda path: path.stem)
def test_each_mark_is_on_the_part_of_its_letter_where_the_references_have_it(references, path):
    ours = Ink(path, 11)
    letters = [
        letter
        for letter in map(chr, sorted(ours.cmap))
        if letter.isalpha() and len(unicodedata.normalize("NFD", letter)) == 1
    ]
    compared, astray = 0, []
    for letter in letters:
        for mark in MARKS:
            text = letter + mark
            # The cedilla of a g is above it, and the dot of an L is over the stem, as its other accents are, where Noto Sans centers it.
            if text in ("g\u0327", "L\u0307") or letter in ELSEWHERE and unicodedata.combining(mark) == 230:
                continue
            if not ours.places(text):
                continue
            there = next(
                (place for font in references if font.places(text) and (place := font.place(letter, mark))),
                None,
            )
            here = ours.place(letter, mark)
            if here is None or there is None:
                continue
            compared += 1
            if abs(here[0] - there[0]) * here[1] > ROOM:
                astray.append(f"{text}: {here[0] * here[1]:.1f} pixels along, not {there[0] * here[1]:.1f}")
    assert compared > 600
    assert not astray, "\n".join(astray)
