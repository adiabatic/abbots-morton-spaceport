"""Write the word lists of the Manual letter survey from `site/the-manual.html`.

The survey (`reference/manual-letters/`) records where every handwritten Quikscript letter sits on the scanned pages of `reference/Quikscript Manual.pdf`. This script supplies the part the HTML transcription already knows: for each PDF page, the words in reading order, their letters, the orthodox gloss where the markup gives one, and a first guess at each letter's form (full, half, alt) and at each join. The guess comes from shaping the word with the built Sans fonts, so it is the pixel font's opinion, and `src` says whether a `data-expect` attribute backs it (`expect`) or nothing does (`font`). The positions (`line`, `x`, `cuts`) start empty and are filled by eye against the scan; `tools/manual_letters.py` draws the views for that and builds the crops.

Run it from the repository root after `make all`, since it shapes with the fonts under `site/`:

    uv run python tools/manual_letters_prefill.py            # every page that has no word list yet
    uv run python tools/manual_letters_prefill.py --page 16  # one page
    uv run python tools/manual_letters_prefill.py --refresh  # rewrite the guesses of the words not yet placed
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

from engine.tools import pins_exec, suite_fonts  # noqa: E402
from engine.tools.pins_exec import ShapedText, TextAnswer, TextChecker, TextRequest  # noqa: E402

from manual_letters_words import load_page, page_path, save_page  # noqa: E402

MANUAL_HTML = ROOT / "site" / "the-manual.html"

BLOCK_TAGS = frozenset(
    "p td th tr table div section h1 h2 h3 h4 h5 h6 li ul ol blockquote dd dt dl hgroup aside br hr figure figcaption".split()
)
VOID_TAGS = frozenset("br hr img input meta link wbr".split())
JOIN_CODES = {0: "b", 5: "x", 6: "6", 8: "t"}
ZWNJ = "‌"


def _is_letter(ch: str) -> bool:
    return "" <= ch <= "" or "" <= ch <= ""


@dataclass
class _Char:
    ch: str
    font: str
    features: tuple[str, ...]
    expect: str | None
    cell: tuple[int, int, int] | None
    paragraph: int | None


@dataclass
class _Collector(HTMLParser):
    """Flatten the Manual's markup into per-page streams of characters, with a `None` wherever a block boundary ends a word."""

    pages: dict[int, list[_Char | None]] = field(default_factory=dict)
    cells: dict[tuple[int, int, int], str] = field(default_factory=dict)
    orthodox: dict[int, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._page = 0
        self._stack: list[tuple[str, str | None, str | None, int | None, tuple[str, ...]]] = []
        self._table = 0
        self._row = 0
        self._col = 0
        self._cell: tuple[int, int, int] | None = None
        self._paragraphs = 0

    def _inherited(self, index: int) -> Any:
        for entry in reversed(self._stack):
            if entry[index] is not None:
                return entry[index]
        return None

    def _break(self) -> None:
        self.pages.setdefault(self._page, []).append(None)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        page = re.fullmatch(r"pdf-page-(\d+)", attr.get("id") or "")
        if page:
            self._page = int(page.group(1))
        if tag in BLOCK_TAGS:
            self._break()
        if tag == "table":
            self._table += 1
            self._row = 0
        elif tag == "tr":
            self._row += 1
            self._col = 0
        elif tag in ("td", "th"):
            self._col += 1
            self._cell = (self._table, self._row, self._col)
        if tag in VOID_TAGS:
            return
        classes = (attr.get("class") or "").split()
        font = "junior" if "force-junior" in classes else "senior" if "force-senior" in classes else None
        expect = attr.get("data-expect", attr.get("data-expect-noncanonically"))
        paragraph = None
        if attr.get("data-orthodox"):
            self._paragraphs += 1
            paragraph = self._paragraphs
            self.orthodox[paragraph] = attr["data-orthodox"] or ""
        sets = tuple(f"ss{number.zfill(2)}" for number in (attr.get("data-stylistic-set") or "").split())
        self._stack.append((tag, font, expect, paragraph, sets))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID_TAGS:
            return
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break
        if tag in ("td", "th"):
            self._cell = None
        if tag in BLOCK_TAGS:
            self._break()

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self.cells[self._cell] = self.cells.get(self._cell, "") + data
        font = self._inherited(1) or "senior"
        expect = self._inherited(2)
        paragraph = self._inherited(3)
        features = tuple(sorted({name for entry in self._stack for name in entry[4]}))
        stream = self.pages.setdefault(self._page, [])
        for ch in data:
            stream.append(_Char(ch, font, features, expect, self._cell, paragraph))


def _split_words(stream: list[_Char | None]) -> list[list[_Char]]:
    words: list[list[_Char]] = []
    current: list[_Char] = []
    for item in [*stream, None]:
        if item is None or (item.ch.isspace() and item.ch != ZWNJ):
            if any(_is_letter(c.ch) for c in current):
                words.append(current)
            current = []
        else:
            current.append(item)
    return words


def _font(variant: str) -> TextChecker:
    """The Senior or Junior under site/, as the `data-expect` checker shapes texts with it (`pins_exec.check_texts`), with the Senior's glyph-facts sidecar, which also names the traits of the Junior glyphs that share a name with a Senior one. The Junior is held to glyph identity, since it has no joins."""
    path = suite_fonts.font_paths(ROOT)[variant]
    return TextChecker(path, suite_fonts.glyph_facts_path(ROOT), glyphs_only=variant != "senior")


def _runs(chars: list[_Char]) -> list[tuple[int, int]]:
    """Return the stretches of `chars` that shape with one font and one feature set, as `(start, end)`."""
    runs = []
    start = 0
    while start < len(chars):
        end = start
        while end < len(chars) and (chars[end].font, chars[end].features) == (
            chars[start].font,
            chars[start].features,
        ):
            end += 1
        runs.append((start, end))
        start = end
    return runs


def _shape_words(words: list[list[_Char]]) -> list[list[tuple[ShapedText, TextAnswer]]]:
    """Shape every run of every word, in one run of the checker for each font, and return each word's runs in order, each beside the answer that holds its glyphs' facts."""
    requests: dict[str, list[TextRequest]] = {"senior": [], "junior": []}
    placed: list[list[tuple[str, int]]] = []
    for chars in words:
        runs = []
        for start, end in _runs(chars):
            font = chars[start].font
            runs.append((font, len(requests[font])))
            requests[font].append(TextRequest("".join(c.ch for c in chars[start:end]), chars[start].features))
        placed.append(runs)
    answers = {font: _font(font).check(batch) for font, batch in requests.items()}
    return [[(answers[font].texts[index], answers[font]) for font, index in runs] for runs in placed]


def _predict(
    chars: list[_Char], names: dict[str, str], shaped: list[tuple[ShapedText, TextAnswer]]
) -> tuple[list[str], list[str]]:
    """Return the font's form for each letter (`qsPea.half`) and the join after each letter but the last (`b`, `x`, `t`, `6`, `+` inside a font ligature, `|` for none), from the word's shaped runs (`_shape_words`)."""
    letter_index = [i for i, c in enumerate(chars) if _is_letter(c.ch)]
    forms = [names[chars[i].ch] for i in letter_index]
    joins = ["|"] * (len(letter_index) - 1)
    position = {char_index: n for n, char_index in enumerate(letter_index)}

    for (start, end), (result, answer) in zip(_runs(chars), shaped):
        for g, (name, cluster) in enumerate(zip(result.names, result.clusters)):
            next_cluster = result.clusters[g + 1] if g + 1 < len(result.names) else end - start
            covered = [position[start + k] for k in range(cluster, next_cluster) if start + k in position]
            facts = answer.glyphs[name].facts
            if covered and facts is not None:
                for trait in ("half", "alt"):
                    if trait in facts.traits:
                        forms[covered[0]] += f".{trait}"
        for k, junction in enumerate(result.junctions):
            if start + k not in position or start + k + 1 not in position:
                continue
            if junction == "lig":
                joins[position[start + k]] = "+"
            elif junction != "break":
                height = min(int(part.removeprefix("y")) for part in junction.split("+"))
                joins[position[start + k]] = JOIN_CODES.get(height, str(height))
    return forms, joins


def _pattern(chars: list[_Char]) -> str:
    return "".join("L" if _is_letter(c.ch) else "‌" if c.ch == ZWNJ else c.ch for c in chars).replace(
        "‌", "/"
    )


def build_pages() -> dict[int, list[dict[str, Any]]]:
    collector = _Collector()
    collector.feed(MANUAL_HTML.read_text(encoding="utf-8"))
    collector.close()
    names = {char: name for name, char in pins_exec.glyph_characters().items()}
    split = {page: _split_words(stream) for page, stream in sorted(collector.pages.items())}
    shaped = iter(_shape_words([chars for words in split.values() for chars in words]))

    by_paragraph: dict[int, list[dict[str, Any]]] = {}
    pages: dict[int, list[dict[str, Any]]] = {}
    for page, page_words in split.items():
        words = []
        for n, chars in enumerate(page_words, 1):
            forms, joins = _predict(chars, names, next(shaped))
            first = next(c for c in chars if _is_letter(c.ch))
            gloss = ""
            if first.cell is not None:
                table, row, col = first.cell
                above = collector.cells.get((table, row - 1, col), "")
                if above and not any(_is_letter(ch) for ch in above):
                    gloss = " ".join(above.split())
            word: dict[str, Any] = {
                "id": f"p{page:02d}-w{n:03d}",
                "gloss": gloss,
                "letters": forms,
                "joins": joins,
                "src": "expect" if first.expect else "font",
                "font": first.font,
                "pattern": _pattern(chars),
                "expect": first.expect or "",
                "line": None,
                "x": None,
                "cuts": [],
                "note": "",
            }
            words.append(word)
            if first.paragraph is not None:
                by_paragraph.setdefault(first.paragraph, []).append(word)
        if words:
            pages[page] = words

    for paragraph, words in by_paragraph.items():
        orthodox = collector.orthodox[paragraph].split()
        if len(orthodox) == len(words):
            for word, gloss in zip(words, orthodox):
                word["gloss"] = gloss
    return pages


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the word lists of the Manual letter survey.")
    parser.add_argument(
        "--page", type=int, action="append", help="PDF page to write (repeatable); default every page"
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="rewrite existing lists, keeping every word that has a position or a note",
    )
    args = parser.parse_args()

    for page, words in build_pages().items():
        if args.page and page not in args.page:
            continue
        path = page_path(page)
        lines = []
        if path.exists():
            if not args.refresh:
                print(f"{path.relative_to(ROOT)}: exists, skipped")
                continue
            old = load_page(page)
            lines = old["lines"]
            placed = {word["id"]: word for word in old["words"] if word["x"] is not None or word["note"]}
            words = [placed.get(word["id"], word) for word in words]
        save_page({"page": page, "lines": lines, "words": words})
        print(
            f"{path.relative_to(ROOT)}: {len(words)} words, {sum(len(w['letters']) for w in words)} letters"
        )


if __name__ == "__main__":
    main()
