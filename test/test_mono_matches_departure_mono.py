"""Check that AbbotsMortonSpaceportMono shapes Departure Mono's code points the same way Departure Mono does.

The mono font bundles Departure Mono's glyphs and its GDEF, GSUB, and GPOS tables, and keeps Departure's glyph names. Both fonts have 550 units per em and give every Departure glyph but the marks an advance of 350. So the tests compare (glyph name, x advance, x offset, y offset) directly. A combining mark of Mono's is the exception: it has no advance and is drawn a cell to the left of where Departure Mono draws it, over the letter before it, so its x offset is counted from there.
"""

import unicodedata
from pathlib import Path

import pytest
import uharfbuzz as hb
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"

DEPARTURE = ROOT / "reference" / "DepartureMono-Regular.otf"
MONO = SITE_DIR / "AbbotsMortonSpaceportMono-Regular.otf"

ShapedGlyph = tuple[str, int, int, int]


def _hb_font(path: Path) -> hb.Font:
    blob = hb.Blob.from_file_path(str(path))
    return hb.Font(hb.Face(blob))


@pytest.fixture(scope="module")
def departure() -> hb.Font:
    return _hb_font(DEPARTURE)


@pytest.fixture(scope="module")
def mono() -> hb.Font:
    return _hb_font(MONO)


def shape(font: hb.Font, text: str, features: dict[str, bool] | None = None) -> list[ShapedGlyph]:
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf, features)
    advance_of = font.get_glyph_h_advance  # pyright: ignore[reportAttributeAccessIssue]
    return [
        (
            font.glyph_to_string(info.codepoint),
            pos.x_advance,
            pos.x_offset - (350 if advance_of(info.codepoint) == 0 else 0),
            pos.y_offset,
        )
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions)
    ]


def test_per_codepoint_glyph_fidelity(departure, mono):
    """Every code point in Departure's cmap shapes to the same glyph name, advance, and offsets in both fonts with default features. A combining mark on its own is drawn a cell to the left of where Departure Mono draws it."""
    cmap = TTFont(DEPARTURE).getBestCmap()
    assert cmap is not None
    mismatches = []
    for codepoint in sorted(cmap):
        char = chr(codepoint)
        expected = shape(departure, char)
        if unicodedata.category(char) == "Mn":
            expected = [(name, advance, x - 350, y) for name, advance, x, y in expected]
        actual = shape(mono, char)
        if expected != actual:
            mismatches.append(f"U+{codepoint:04X} {char!r}: departure={expected} mono={actual}")
    assert not mismatches, "AMS-Mono diverged from Departure Mono on:\n" + "\n".join(mismatches)


# One input per feature. Some inputs may not trigger a substitution, but they still shape the glyphs the feature targets, so the comparison is still meaningful.
FEATURE_CORPUS = [
    ("combining_mark", "é", None),
    ("stacked_marks", "ǎ́u", None),
    ("frac", "1⁄4", {"frac": True}),
    ("numr", "123", {"numr": True}),
    ("dnom", "123", {"dnom": True}),
    ("sups", "2", {"sups": True}),
    ("subs", "2", {"subs": True}),
    ("sinf", "2", {"sinf": True}),
    ("smcp", "abc", {"smcp": True}),
    ("c2sc", "ABC", {"c2sc": True}),
    ("ordn", "1o", {"ordn": True}),
    ("locl_nl", "ij", {"locl": True}),
    ("locl_tr", "i", {"locl": True}),
    ("ss01", "&", {"ss01": True}),
    ("ss02", "*", {"ss02": True}),
    ("case", "-", {"case": True}),
    ("lnum", "0123", {"lnum": True}),
    ("onum", "0123", {"onum": True}),
    ("pnum", "0123", {"pnum": True}),
    ("tnum", "0123", {"tnum": True}),
]


@pytest.mark.parametrize(("name", "text", "features"), FEATURE_CORPUS, ids=[c[0] for c in FEATURE_CORPUS])
def test_feature_parity(departure, mono, name, text, features):
    """With each feature on, the shaped sequence is identical through both fonts."""
    assert shape(departure, text, features) == shape(mono, text, features)


def _ink(font: hb.Font, text: str) -> list[tuple[int, int, int, int]]:
    """Where the ink of each shaped glyph is: its left, right, bottom and top."""
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    pen, out = 0, []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        extents = font.get_glyph_extents(info.codepoint)  # pyright: ignore[reportAttributeAccessIssue]
        assert extents is not None
        left, top = pen + pos.x_offset + extents.x_bearing, pos.y_offset + extents.y_bearing
        out.append((left, left + extents.width, top + extents.height, top))
        pen += pos.x_advance
    return out


@pytest.mark.parametrize(
    ("letter", "dotless"), [("i", "dotlessi"), ("j", "uni0237"), ("і", "dotlessi"), ("ј", "uni0237")]
)
def test_a_dot_gives_way_to_an_accent_above(mono, letter, dotless):
    """U+030B makes no letter of its own with any of these. A dot below leaves the dot above."""
    assert [name for name, *_ in shape(mono, f"{letter}\u030b")] == [dotless, "uni030B"]
    assert dotless not in [name for name, *_ in shape(mono, f"{letter}\u0323")]


def test_small_caps_leave_an_accented_cyrillic_letter_small(mono):
    """Mono has no Cyrillic small capitals, and Latin ones for the letters that і and ј become without their dot."""
    small_caps = {"smcp": True}
    assert [name for name, *_ in shape(mono, "і\u0301", small_caps)] == ["dotlessi", "acutecomb"]
    assert [name for name, *_ in shape(mono, "ј\u0301", small_caps)] == ["uni0237", "acutecomb"]
    assert [name for name, *_ in shape(mono, "j\u0301", small_caps)] == ["j.sc", "acutecomb"]


def test_accents_attach_to_every_letter(mono):
    """An acute above and a dot below each stand in the cell of the letter before them, not in the next one, the acute clear above the letter's ink and the dot clear below it. Departure Mono's own anchors set an acute lower on ΐ and ΰ, which have accents already."""
    cmap = TTFont(DEPARTURE).getBestCmap()
    assert cmap is not None
    letters = [
        chr(codepoint) for codepoint in sorted(cmap) if unicodedata.category(chr(codepoint)) in ("Lu", "Ll")
    ]
    assert len(letters) > 600
    read, astray = 0, []
    for letter in letters:
        for mark in ("\u0301", "\u0323"):
            placed = _ink(mono, letter + mark)
            if not all(0 <= left and right <= 350 for left, right, _, _ in placed):
                astray.append(f"{letter!r} with U+{ord(mark):04X}: {placed}")
            *inks, (_, _, bottom, top) = placed
            last = shape(mono, letter + mark)[-1][0]
            if last == "acutecomb" and letter not in "\u0390\u03b0":
                clear = bottom >= max(ink[3] for ink in inks)
            elif last == "dotbelowcomb":
                clear = top <= min(0, *(ink[2] for ink in inks))
            else:
                continue
            read += 1
            if not clear:
                astray.append(f"{letter!r} runs into U+{ord(mark):04X}: {placed}")
    assert read > 1000
    assert not astray, "\n".join(astray)
