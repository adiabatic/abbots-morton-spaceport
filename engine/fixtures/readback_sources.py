"""The fonts that `engine/test_program_runs_readback_sources.py` reads back, made when the tests run, and the runs of their read-backs for `make blood-compare ARGS=--runs` (`program_runs`).

`engine/build-blood/fixtures/whole-read-backs/right/` is one small checkout of what read-back's checks of the build's intent read: letters with accents over and under them, combining marks with and without adjustments, dotless letters, Latin kern rules, a code point past U+FFFF, the two rune glyphs of `runes.json`, one of them below the baseline, and whole metadata. `ams-build compile` writes Regular and Bold from it (`compile_fonts` over `checkout()`). Each case of `CASES` is a pair of fonts and the checkout they are read back against: the right fonts as they are against an edited checkout, fonts compiled from an edited checkout against that checkout, or a wrong font of `WRONG`, which is the right fonts with one thing changed, never by a change to the compile or to read-back, read back against the right checkout. A wrong font is compiled from the checkout with one text edit (`Sources`), compiled with feature statements the checkout does not give after the Latin features (`Features`), or the right fonts with the bytes of a table edited (`Bytes`, which `tables_of` and `sfnt` take apart and put together), and names the parts of the divergence lines it must give, written by hand. The read-back plan plans nothing (`EMPTY_PLAN`).
"""

from __future__ import annotations

import io
import json
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from engine.fixtures.program_runs import AT, ProgramRun
from engine.pipeline import compile_exec, readback_exec

RIGHT = Path(__file__).resolve().parents[1] / "build-blood" / "fixtures" / "whole-read-backs" / "right"
GLYPH_FILES = ("kerning.yaml", "letters.yaml", "metadata.yaml")
RUNE_CODEPOINTS = {"qsPea": 0xE650, "qsTea": 0xE652}
VARIATION_SEQUENCES = {0xFE00: {0xE650: "qsTea"}}
# A plan of no rune feature code, as the emission writes one.
EMPTY_PLAN = {
    "format": readback_exec.PLAN_FORMAT,
    "classes": [],
    "gsub": {
        "rule_count": 0,
        "marker_glyphs": {},
        "locked_glyphs": {},
        "named_glyphs": [],
        "ss10_input": {},
        "formation_guarded_rows": [],
        "formation_plain": [],
        "marker_lines": {},
        "settle_rules": [],
        "namer_dot_stage": None,
        "namer_midword": [],
        "calt_stages": [],
        "cosmetic_lines": {},
    },
    "cursive": [],
    "kern": [],
    "labels": {},
}


def checkout(**edits: tuple[tuple[str, str], ...] | str) -> dict[str, str]:
    """The texts of `RIGHT` by file name, each file of `edits` edited: a tuple of (old, new) replacements, each of text the file holds once, or a string that stands for the whole file."""
    texts = {path.name: path.read_text(encoding="utf-8") for path in sorted(RIGHT.iterdir())}
    for name, edit in edits.items():
        file = f"{name}.yaml" if f"{name}.yaml" in texts else f"{name}.json"
        if isinstance(edit, str):
            texts[file] = edit
            continue
        for old, new in edit:
            assert texts[file].count(old) == 1, f"{file} holds {old!r} {texts[file].count(old)} times"
            texts[file] = texts[file].replace(old, new)
    return texts


def lay_sources(texts: dict[str, str], root: Path) -> dict[str, Any]:
    """Lay `texts` under `root`: the request's `intent_sources` over them."""
    root.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (root / name).write_text(text, encoding="utf-8")
    return {
        "glyphs": json.loads(texts["runes.json"]),
        "rune_codepoints": RUNE_CODEPOINTS,
        "glyph_files": [str(root / name) for name in GLYPH_FILES],
        "glyph_names": str(root / "names.yaml"),
        "root": str(root),
    }


def compile_fonts(
    texts: dict[str, str], root: Path, features: list[Any] | None = None
) -> tuple[bytes, bytes]:
    """Regular and Bold compiled by `ams-build compile` from the checkout `texts`, laid under `root`, its variation sequence and `features`, statements after the Latin features."""
    sources = lay_sources(texts, root / "sources")
    code = None
    if features is not None:
        code = root / "features.json"
        code.write_text(json.dumps(features))
    fonts = (root / "Regular.otf", root / "Bold.otf")
    compile_exec.run(
        compile_exec.request_document(
            "senior",
            sources["glyphs"],
            variation_sequences=VARIATION_SEQUENCES,
            glyph_files=[Path(path) for path in sources["glyph_files"]],
            glyph_names=Path(sources["glyph_names"]),
            layout=compile_exec.compiled_layout(code),
            regular=fonts[0],
            bold=fonts[1],
        )
    )
    return fonts[0].read_bytes(), fonts[1].read_bytes()


# The small capitals the cases that select pairs add after the last glyph of the letters, and the edit that leaves `f` out of the rule before `j`.
SMALL_CAPITALS = (
    '  a.sc.prop: {bitmap: ["##"]}\n  f.sc.prop: {bitmap: ["#"]}\n  f.sc.alt.prop: {bitmap: ["#"]}\n'
)
U1F600 = '  u1F600.prop: {bitmap: ["# #", "   ", "###"], advance_width: 7}\n'
UNKERNED_F = (", kerning: [all-before-j]", "")


# A font's tables by tag, to be edited and written again.
Tables = dict[bytes, bytearray]


def tables_of(font: bytes) -> Tables:
    count = struct.unpack_from(">H", font, 4)[0]
    tables: Tables = {}
    for index in range(count):
        tag, _sum, offset, length = struct.unpack_from(">4sLLL", font, 12 + 16 * index)
        tables[tag] = bytearray(font[offset : offset + length])
    return tables


def _checksum(data: bytes | bytearray) -> int:
    padded = bytes(data) + b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(padded) // 4}L", padded)) & 0xFFFFFFFF


def sfnt(tables: Tables) -> bytes:
    """A CFF-flavored font of `tables`, laid in tag order, each padded to four bytes and summed, with `head`'s checksum adjustment."""
    tags = sorted(tables)
    selector = len(tags).bit_length() - 1
    search = 16 << selector
    header = struct.pack(">4sHHHH", b"OTTO", len(tags), search, selector, 16 * len(tags) - search)
    records, body = b"", b""
    start = 12 + 16 * len(tags)
    places = {}
    for tag in tags:
        data = bytes(tables[tag])
        if tag == b"head":
            data = data[:8] + bytes(4) + data[12:]
        places[tag] = start + len(body)
        records += struct.pack(">4sLLL", tag, _checksum(data), places[tag], len(data))
        body += data + b"\0" * (-len(data) % 4)
    font = bytearray(header + records + body)
    if b"head" in places:
        struct.pack_into(">L", font, places[b"head"] + 8, (0xB1B0AFBA - _checksum(font)) & 0xFFFFFFFF)
    return bytes(font)


def _put(tables: Tables, tag: bytes, at: int, value: int) -> None:
    """Write the 16-bit number `value` at byte `at` of the table `tag`."""
    struct.pack_into(">H", tables[tag], at, value & 0xFFFF)


def _swap(tables: Tables, tag: bytes, old: bytes, new: bytes) -> None:
    """Replace the one place `old` stands in the table `tag` by `new`, of the same length."""
    data = tables[tag]
    assert len(old) == len(new) and data.count(old) == 1, f"{old!r} stands {data.count(old)} times in {tag!r}"
    at = data.find(old)
    data[at : at + len(new)] = new


def _top_dict(cff: bytes | bytearray) -> range:
    """The bytes of the CFF's top DICT, which starts past the header, the name INDEX of one name and the top DICT INDEX's own head."""
    name = 4 + 5 + cff[8] - 1
    assert (cff[name + 1], cff[name + 2]) == (1, 1), "one DICT"
    start = name + 5
    return range(start, start + cff[name + 4] - 1)


def _unsay(tables: Tables, second: int) -> None:
    """Put `UnderlinePosition` (12 3), which no check reads, in the place of the top DICT's operator `12 second`; its operands stay."""
    cff = tables[b"CFF "]
    at = next(at for at in _top_dict(cff) if cff[at : at + 2] == bytes([12, second]))
    cff[at + 1] = 3


def _swap_in_top_dict(tables: Tables, old: bytes, new: bytes) -> None:
    """Replace every place `old` stands in the CFF's top DICT by `new`."""
    cff = tables[b"CFF "]
    places = [at for at in _top_dict(cff) if cff[at : at + len(old)] == old]
    assert places, old
    for at in places:
        cff[at : at + len(new)] = new


def _charstring(tables: Tables, glyph: str) -> int:
    """The offset in the CFF of the charstring of `glyph`."""
    from fontTools.cffLib import CFFFontSet

    fonts = CFFFontSet()
    fonts.decompile(io.BytesIO(bytes(tables[b"CFF "])), None)
    charstrings = fonts.topDictIndex[0].CharStrings
    index = charstrings.charStringsIndex
    return index.offsetBase + index.offsets[charstrings.charStrings[glyph]]


def _slant(regular: Tables, _bold: Tables) -> None:
    """Take one from the operand before the `hlineto` that ends qsTea's box, whose closing line then slants."""
    at = _charstring(regular, "qsTea")
    cff = regular[b"CFF "]
    end = next(place for place in range(at, len(cff) - 1) if cff[place : place + 2] == bytes([6, 14]))
    cff[end - 1] -= 1


def _widen_charstring(regular: Tables, _bold: Tables) -> None:
    """Add one to the width qsPea's charstring starts with."""
    regular[b"CFF "][_charstring(regular, "qsPea") + 1] += 1


def _widen_box(regular: Tables, _bold: Tables) -> None:
    """Add one to the right edge of the CFF's FontBBox, 250 of `-100 -150 250 350`."""
    cff = regular[b"CFF "]
    at = next(at for at in _top_dict(cff) if cff[at : at + 5] == bytes([247, 142, 247, 242, 5]))
    cff[at + 1] += 1


def _single_substitutions(gsub: bytes) -> list[tuple[int, int, int]]:
    """Each single substitution's subtable in GSUB, as where it holds the glyph it gives, the first letter it covers when it holds that glyph as a difference from it (format 1), else 0, and the glyph it gives."""
    word = lambda at: struct.unpack_from(">H", gsub, at)[0]  # noqa: E731
    lookups = word(8)
    found = []
    for index in range(word(lookups)):
        lookup = lookups + word(lookups + 2 + 2 * index)
        kind = word(lookup)
        for number in range(word(lookup + 4)):
            subtable = lookup + word(lookup + 6 + 2 * number)
            if kind == 7:
                kind_within = word(subtable + 2)
                subtable += struct.unpack_from(">L", gsub, subtable + 4)[0]
            else:
                kind_within = kind
            if kind_within != 1:
                continue
            if word(subtable) == 1:
                coverage = subtable + word(subtable + 2)
                first = word(coverage + 4)
                found.append((subtable + 4, first, (word(subtable + 4) + first) & 0xFFFF))
            else:
                found.append((subtable + 6, 0, word(subtable + 6)))
    return found


def _trade_dotless(tables: Tables) -> None:
    """Trade the glyphs the two dotless letters' substitutions give: `i` becomes `dotlessj`, and `j` `dotlessi`."""
    (one, from_one, first), (two, from_two, second) = _single_substitutions(bytes(tables[b"GSUB"]))
    _put(tables, b"GSUB", one, second - from_one)
    _put(tables, b"GSUB", two, first - from_two)


def _name_record(tables: Tables, platform: int, name: int) -> int:
    """The index of the name record of `platform` and `name`."""
    data = tables[b"name"]
    return next(
        index
        for index in range(struct.unpack_from(">H", data, 2)[0])
        if struct.unpack_from(">H", data, 6 + 12 * index)[0] == platform
        and struct.unpack_from(">H", data, 6 + 12 * index + 6)[0] == name
    )


def _puts(tag: bytes, values: list[tuple[int, int]]) -> Callable[[Tables, Tables], None]:
    def edit(regular: Tables, _bold: Tables) -> None:
        for at, value in values:
            _put(regular, tag, at, value)

    return edit


def _both(edit: Callable[[Tables], None]) -> Callable[[Tables, Tables], None]:
    def both(regular: Tables, bold: Tables) -> None:
        edit(regular)
        edit(bold)

    return both


def _bold_named_regular(regular: Tables, bold: Tables) -> None:
    for tag in (b"name", b"OS/2", b"head"):
        bold[tag] = bytearray(regular[tag])


def _tables_left_out(regular: Tables, _bold: Tables) -> None:
    for tag in (b"head", b"name", b"post", b"gasp"):
        del regular[tag]


def _name_left_out(regular: Tables, _bold: Tables) -> None:
    _put(regular, b"name", 2, struct.unpack_from(">H", regular[b"name"], 2)[0] - 1)


def _name_of_another_language(regular: Tables, _bold: Tables) -> None:
    _put(regular, b"name", 6 + 12 * _name_record(regular, 3, 1) + 4, 0x809)


class Sources(NamedTuple):
    """A font compiled from the checkout with these edits (`checkout`)."""

    edits: dict[str, Any]


class Features(NamedTuple):
    """A font compiled from the right checkout with these feature statements after the Latin features."""

    statements: list[Any]


class Bytes(NamedTuple):
    """The right fonts with the bytes of Regular's tables, and then of Bold's, edited."""

    edit: Callable[[Tables, Tables], None]


METADATA_EDITS = tuple(
    (f"  {old}", f"  {new}")
    for old, new in (
        ("font_name: Small Fixture", "font_name: Large Fixture"),
        ("version: 2.010", "version: 2.011"),
        ("ascender: 500", "ascender: 550"),
        ("descender: -150", "descender: -200"),
        ("cap_height: 400", "cap_height: 350"),
        ("x_height: 300", "x_height: 250"),
        ("copyright_year: 2026", "copyright_year: 2025"),
        ("license: A", "license: The"),
        ("license_url: https://example.org/license", "license_url: https://example.org/terms"),
        ("designer: A", "designer: The"),
        ("designer_url: https", "designer_url: http"),
        ("manufacturer: A", "manufacturer: The"),
        ("vendor_id: SMAL", "vendor_id: LARG"),
        ("vendor_url: https", "vendor_url: http"),
        ('description: "A fixture’s', "description: \"A fixture's"),
        ("strikeout_position: 200", "strikeout_position: 150"),
        ("strikeout_thickness: 50", "strikeout_thickness: 100"),
        ("underline_position: -100", "underline_position: -50"),
        ("underline_thickness: 50", "underline_thickness: 25"),
        ('sample_text: "\\uE650\\uE652 A"', 'sample_text: "\\uE650\\uE652 B"'),
    )
)
RUNES = json.loads((RIGHT / "runes.json").read_text())


def _runes(rune: int, **fields: Any) -> str:
    edited = [dict(record) for record in RUNES]
    edited[rune].update(fields)
    return json.dumps(edited)


def _row(rune: int, row: int, text: str) -> list[str]:
    rows = list(RUNES[rune]["bitmap"])
    rows[row] = text
    return rows


def _kern_statements(*statements: dict[str, Any]) -> list[Any]:
    """Feature statements that give `kern` a lookup of `statements`, which passes over combining marks as every lookup of the feature does, so what the statements kern is all that is wrong with the font."""
    lookup = {"lookup": "readback_fixture_kern", "skips_marks": True, "statements": list(statements)}
    return [{"feature": "kern", "statements": [lookup]}]


# Each wrong font, with the parts of the divergence lines it must give, each a part of one line of its report.
WRONG: dict[str, tuple[Sources | Features | Bytes, tuple[str, ...]]] = {
    # The ink.
    "ink-moved-up": (
        Sources({"letters": (("f.prop: {", "f.prop: {y_offset: 1, "),)}),
        ("ink: f fills nothing above y 0, where its bitmap fills x 50 to 100",),
    ),
    "ink-of-a-rune-moved-up": (
        Sources({"runes": _runes(1, y_offset=0)}),
        (
            "ink: qsTea fills nothing above y -150, where its bitmap fills x 0 to 50",
            "tables: Regular's head yMax is 450, where the build intends 350",
            "tables: Regular's CFF FontBBox is Some([-100.0, -150.0, 250.0, 450.0]), where its glyphs' ink fills Some([-100.0, -150.0, 250.0, 350.0])",
            "tables: Bold's head yMax is 450, where the build intends 350",
            "tables: Bold's CFF FontBBox is Some([-100.0, -150.0, 275.0, 450.0]), where its glyphs' ink fills Some([-100.0, -150.0, 275.0, 350.0])",
        ),
    ),
    "ink-moved-right": (
        Sources(
            {
                "letters": (
                    ('["# #", "   ", "###"], advance_width: 7', '[" # #", "    ", " ###"], advance_width: 7'),
                )
            }
        ),
        (
            "ink: u1F600 fills x 125 to 275 above y 0, where its bitmap fills x 100 to 250",
            "ink: u1F600 has the left side bearing 125 in Regular's hmtx, where the build intends 100",
            "tables: Regular's head xMax is 275, where the build intends 250",
            "tables: Regular's hhea xMaxExtent is 275, where the build intends 250",
            "tables: Regular's CFF FontBBox is Some([-100.0, -150.0, 275.0, 350.0]), where its glyphs' ink fills Some([-100.0, -150.0, 250.0, 350.0])",
            "ink: u1F600 has the left side bearing 125 in Bold's hmtx, where the build intends 100",
            "tables: Bold's head xMax is 300, where the build intends 275",
            "tables: Bold's hhea xMaxExtent is 300, where the build intends 275",
            "tables: Bold's CFF FontBBox is Some([-100.0, -150.0, 300.0, 350.0]), where its glyphs' ink fills Some([-100.0, -150.0, 275.0, 350.0])",
        ),
    ),
    "ink-of-another-pixel": (
        Sources({"runes": _runes(0, bitmap=_row(0, 1, "## "))}),
        ("ink: qsPea fills x 0 to 100 above y 200, where its bitmap fills x 0 to 50",),
    ),
    "ink-left-out": (
        Sources({"runes": _runes(0, bitmap=["   "] * 6)}),
        ("ink: qsPea fills nothing above y 0, where its bitmap fills x 0 to 150",),
    ),
    "ink-of-a-hole-filled": (
        Sources({"runes": _runes(0, bitmap=_row(0, 4, "###"))}),
        ("ink: qsPea fills x 0 to 150 above y 50, where its bitmap fills x 0 to 50 and 100 to 150",),
    ),
    "ink-of-a-slanted-line": (
        Bytes(_slant),
        (
            "ink: qsTea: the outline holds a diagonal line, which no pixel outline draws",
            "bold: qsTea: the outline holds a diagonal line, which no pixel outline draws",
        ),
    ),
    "composite-without-its-lower-accent": (
        Sources({"letters": (("top: acute, bottom: cedilla", "top: acute"),)}),
        ("ink: aacute fills nothing above y -150, where its bitmap fills x 50 to 150",),
    ),
    "composite-accent-raised": (
        Sources({"letters": (("base_y_adjust: {a: -1, i: 1}", "base_y_adjust: {a: 0, i: 1}"),)}),
        ("ink: aacute fills nothing above y 200, where its bitmap fills x 0 to 50",),
    ),
    "composite-accent-aside": (
        Sources(
            {
                "letters": (
                    ("base_y_adjust: {a: -1, i: 1}", "base_y_adjust: {a: -1, i: 1}, base_x_adjust: {a: 1}"),
                )
            }
        ),
        ("ink: aacute fills x 50 to 100 above y 200, where its bitmap fills x 0 to 50",),
    ),
    "composite-accent-by-another-anchor": (
        Sources({"letters": (("5, top_mark_x: -1", "5"),)}),
        ("ink: aacute fills x 50 to 100 above y 200, where its bitmap fills x 0 to 50",),
    ),
    "bearing-of-regular": (
        Bytes(_puts(b"hmtx", [(2, 0)])),
        ("ink: .notdef has the left side bearing 0 in Regular's hmtx, where the build intends 50",),
    ),
    "bearing-of-bold": (
        Bytes(lambda _regular, bold: _put(bold, b"hmtx", 2, 75)),
        ("ink: .notdef has the left side bearing 75 in Bold's hmtx, where the build intends 50",),
    ),
    # Latin `kern`.
    "kern-left-out": (
        Sources({"kerning": "kerning: {}\n", "letters": (UNKERNED_F,)}),
        (
            "Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 0, where the glyph files' rules move them by -100",
            "Latin kern: the font moves 13 pair(s), ['a j', 'aacute j', 'acute j', 'cedilla j', 'dotlessi j'], by 0, where the glyph files' rules move them by -50",
        ),
    ),
    "kern-rule-left-out": (
        Sources({"kerning": "kerning:\n  all-before-j:\n    right: [j]\n    value: -1\n"}),
        (
            "Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 0, where the glyph files' rules move them by -100",
        ),
    ),
    "kern-of-the-other-sign": (
        Sources({"kerning": (("value: -2", "value: 2"),)}),
        (
            "Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 100, where the glyph files' rules move them by -100",
        ),
    ),
    "kern-of-a-pair-too-many": (
        Sources({"letters": (("kerning: [all-before-j]", "kerning: []"),)}),
        (
            "Latin kern: the font moves 1 pair(s), ['f j'], by -150, where the glyph files' rules move them by -100",
        ),
    ),
    "kern-of-a-pair-by-feature-text": (
        Features(
            _kern_statements(
                {"pos": ["f", "a"], "value": [0, 0, 100, 0]}, {"pos": ["a", "f"], "value": [0, 0, 50, 0]}
            )
        ),
        (
            "Latin kern: the font moves 1 pair(s), ['f a'], by 0, where the glyph files' rules move them by -100",
            "Latin kern: the font moves 1 pair(s), ['a f'], by 50, where the glyph files' rules move them by 0",
        ),
    ),
    "kern-that-places": (
        Features(_kern_statements({"pos": ["a", "f"], "value": [10, 0, 0, 0]})),
        (
            "Latin kern: the font moves 1 pair(s), ['a f'], by [10, 0, 0, 0, 0, 0, 0, 0] (each glyph's placement and advance), where the glyph files' rules move them by 0",
        ),
    ),
    "kern-of-one-glyph": (
        Features(_kern_statements({"pos": ["f"], "value": [0, 0, 50, 0]})),
        (
            "Latin kern: GPOS lookup 5 holds a SinglePos subtable, where the Latin kern rules give pairs alone",
        ),
    ),
    # `ccmp`.
    "ccmp-left-out": (
        Bytes(_both(lambda tables: _swap(tables, b"GSUB", b"ccmp", b"liga"))),
        (
            "ccmp: the font does not substitute i to dotlessi before [uni0301 uni0302], which the glyph files give",
            "ccmp: the font does not substitute j to dotlessj before [uni0301 uni0302]",
        ),
    ),
    "ccmp-of-the-other-letter": (
        Bytes(_both(_trade_dotless)),
        (
            "ccmp: the font substitutes i to dotlessj before [uni0301 uni0302], which the glyph files do not give",
            "ccmp: the font does not substitute i to dotlessi",
            "ccmp: the font substitutes j to dotlessi",
            "ccmp: the font does not substitute j to dotlessj",
        ),
    ),
    "ccmp-before-a-mark-below": (
        Features(
            [
                {
                    "feature": "ccmp",
                    "statements": [
                        {"chain": "sub", "before": [], "at": [["i"]], "after": ["uni0327"], "by": "dotlessi"}
                    ],
                }
            ]
        ),
        ("ccmp: the font substitutes i to dotlessi before [uni0327], which the glyph files do not give",),
    ),
    "ccmp-without-a-context": (
        Features([{"feature": "ccmp", "statements": [{"sub": ["f"], "by": "a"}]}]),
        ("ccmp: GSUB lookup 4 subtable 0 is SingleSubst",),
    ),
    "ccmp-of-another-context": (
        Features(
            [
                {
                    "feature": "ccmp",
                    "statements": [
                        {
                            "chain": "sub",
                            "before": ["a"],
                            "at": [["i"]],
                            "after": ["uni0301"],
                            "by": "dotlessi",
                        }
                    ],
                }
            ]
        ),
        ("is not the substitution of one letter before one mark",),
    ),
    # `mark`.
    "mark-anchor-of-a-base-raised": (
        Sources({"letters": (("top_mark_y: 5", "top_mark_y: 6"),)}),
        (
            "mark: uni0301 attaches to 1 base(s), such as a with its anchor (0, 250) on (50, 250), where the glyph files put its anchor (0, 250) on (50, 200)",
            "mark: uni0302 attaches to 1 base(s), such as a with its anchor (0, 250) on (50, 300), where the glyph files put its anchor (0, 250) on (50, 250)",
        ),
    ),
    "mark-anchor-of-a-base-aside": (
        Sources({"letters": (("top_mark_x: 1", "top_mark_x: 0"),)}),
        (
            "mark: uni0302 attaches to 1 base(s), such as i with its anchor (0, 250) on (50, 300), where the glyph files put its anchor (0, 250) on (100, 300)",
        ),
    ),
    "mark-adjusted-by-less": (
        Sources({"letters": (("{i: 1, dotlessi: 1}", "{i: 0, dotlessi: 1}"),)}),
        (
            "mark: uni0301 attaches to 1 base(s), such as i with its anchor (0, 250) on (50, 350), where the glyph files put its anchor (0, 250) on (100, 350)",
        ),
    ),
    "mark-anchor-of-a-mark-lowered": (
        Sources(
            {"letters": (('["## ", " ##"], y_offset: -2}', '["## ", " ##"], y_offset: -2, top_mark_y: 0}'),)}
        ),
        (
            "mark: uni0301 attaches to 1 base(s), such as cedilla with",
            "where the glyph files attach it to none",
        ),
    ),
    "mark-of-a-base-left-out": (
        Sources({"letters": (("-1, top_mark_y: 6", "-1"),)}),
        (
            "mark: uni0301 does not attach to 1 base(s), such as j, where the glyph files put its anchor (0, 250) on (50, 300)",
        ),
    ),
    "mark-on-a-mark": (
        Features(
            [
                {"mark_class": "@over", "glyphs": "uni0301", "anchor": [0, 0]},
                {"feature": "mark", "statements": [{"mark": "uni0302", "anchors": [[0, 100, "@over"]]}]},
            ]
        ),
        ("holds a MarkMarkPos subtable, where the glyph files give attachments of a mark to a base alone",),
    ),
    # The metadata.
    "metadata": (
        Sources({"metadata": METADATA_EDITS}),
        (
            "tables: Regular's head fontRevision is 131793, where the build intends 131727",
            "tables: Regular's hhea ascender is 550, where the build intends 500",
            "tables: Regular's hhea descender is -200, where the build intends -150",
            "tables: Regular's OS/2 sTypoAscender is 550, where",
            "tables: Regular's OS/2 usWinAscent is 550, where",
            "tables: Regular's OS/2 sTypoDescender is -200, where",
            "tables: Regular's OS/2 usWinDescent is 200, where",
            "tables: Regular's OS/2 sCapHeight is 350, where",
            "tables: Regular's OS/2 sxHeight is 250, where",
            "tables: Regular's OS/2 yStrikeoutPosition is 150, where the build intends 200",
            "tables: Regular's OS/2 yStrikeoutSize is 100, where the build intends 50",
            "tables: Regular's post underlinePosition is -50, where the build intends -100",
            "tables: Regular's post underlineThickness is 25, where the build intends 50",
            'tables: Regular\'s name 0 for platform 3 is "© 2025 The Fixture, with glyphs © 2022 Someone Else", where the build intends "© 2026 The',
            'tables: Regular\'s name 1 for platform 3 is "Large Fixture Sans Senior", where the build intends "Small Fixture Sans Senior"',
            'tables: Regular\'s name 3 for platform 3 is "2.011;LARG;LargeFixtureSansSenior-Regular", where the build intends "2.010;SMAL;SmallFixtureSansSenior-Regular"',
            "tables: Regular's name 4 for platform 3 is",
            'tables: Regular\'s name 5 for platform 3 is "Version 2.011", where the build intends "Version 2.010"',
            'tables: Regular\'s name 6 for platform 3 is "LargeFixtureSansSenior-Regular"',
            "tables: Regular's name 8 for",
            "tables: Regular's name 9 for",
            "tables: Regular's name 10 for",
            "tables: Regular's name 11 for",
            "tables: Regular's name 12 for",
            "tables: Regular's name 13 for",
            "tables: Regular's name 14 for",
            "tables: Regular's name 19 for platform 3 is",
            'tables: Regular\'s CFF name is Some("LargeFixtureSansSenior-Regular")',
            "tables: Regular's CFF FullName is",
            "tables: Regular's CFF FamilyName is",
            "tables: Bold's head fontRevision is 131793, where the build intends 131727",
            "tables: Bold's hhea ascender is 550, where the build intends 500",
            "tables: Bold's hhea descender is -200, where the build intends -150",
            "tables: Bold's OS/2 sTypoAscender is 550, where",
            "tables: Bold's OS/2 usWinAscent is 550, where",
            "tables: Bold's OS/2 sTypoDescender is -200, where",
            "tables: Bold's OS/2 usWinDescent is 200, where",
            "tables: Bold's OS/2 sCapHeight is 350, where",
            "tables: Bold's OS/2 sxHeight is 250, where",
            "tables: Bold's OS/2 yStrikeoutPosition is 150, where the build intends 200",
            "tables: Bold's OS/2 yStrikeoutSize is 100, where the build intends 50",
            "tables: Bold's post underlinePosition is -50, where the build intends -100",
            "tables: Bold's post underlineThickness is 25, where the build intends 50",
            'tables: Bold\'s name 0 for platform 3 is "© 2025 The Fixture, with glyphs © 2022 Someone Else", where the build intends "© 2026 The',
            'tables: Bold\'s name 1 for platform 3 is "Large Fixture Sans Senior", where the build intends "Small Fixture Sans Senior"',
            'tables: Bold\'s name 3 for platform 3 is "2.011;LARG;LargeFixtureSansSenior-Bold", where the build intends "2.010;SMAL;SmallFixtureSansSenior-Bold"',
            "tables: Bold's name 4 for platform 3 is",
            'tables: Bold\'s name 5 for platform 3 is "Version 2.011", where the build intends "Version 2.010"',
        ),
    ),
    "units-per-em": (
        Sources({"metadata": (("units_per_em: 550", "units_per_em: 1000"),)}),
        (
            "tables: Regular's head unitsPerEm is 1000, where the build intends 550",
            "tables: Regular's CFF FontMatrix is left out, which scales by 1/1000, where the font has 550 units per em",
        ),
    ),
    # The other tables.
    "tables-left-out": (
        Bytes(_tables_left_out),
        (
            "tables: Regular holds no head table, which every font of the build does",
            "tables: Regular holds no name table",
            "tables: Regular holds no post table",
            "tables: Regular holds no gasp table",
        ),
    ),
    "head": (
        Bytes(
            _puts(
                b"head",
                [
                    (0, 2),
                    (2, 1),
                    (12, 0),
                    (16, 0x8001),
                    (18, 551),
                    (36, -1),
                    (38, -2),
                    (40, 1),
                    (42, 2),
                    (44, 0x80),
                ],
            )
        ),
        (
            "head majorVersion is 2, where the build intends 1",
            "head minorVersion is 1, where the build intends 0",
            "head magicNumber is 15605, where the build intends 1594834165",
            "head flags is 32769, where the build intends 3",
            "head unitsPerEm is 551, where",
            "head xMin is -1, where the build intends -100",
            "head yMin is -2, where the build intends -150",
            "head xMax is 1, where the build intends 250",
            "head yMax is 2, where the build intends 350",
            "Regular's head macStyle is 128, where the build intends 0",
        ),
    ),
    "hhea": (
        Bytes(
            _puts(
                b"hhea",
                [
                    (4, 0),
                    (6, 0),
                    (8, 90),
                    (10, 0),
                    (12, 7),
                    (14, 8),
                    (16, 9),
                    (18, 0),
                    (20, 1),
                    (22, 3),
                    (30, 1),
                    (32, 1),
                ],
            )
        ),
        (
            "hhea ascender is 0, where the build intends 500",
            "hhea descender is 0, where",
            "hhea lineGap is 90, where the build intends 0",
            "hhea advanceWidthMax is 0, where the build intends 350",
            "hhea minLeftSideBearing is 7, where the build intends 0",
            "hhea minRightSideBearing is 8, where",
            "hhea xMaxExtent is 9, where the build intends 250",
            "hhea caretSlopeRise is 0, where the build intends 1",
            "hhea caretSlopeRun is 1, where",
            "hhea caretOffset is 3, where",
            "hhea reserved is 1, where the build intends 0",
            "hhea metricDataFormat is 1, where",
        ),
    ),
    "os2": (
        Bytes(
            _puts(
                b"OS/2",
                [
                    (0, 3),
                    (2, 1),
                    (4, 700),
                    (6, 3),
                    (8, 2),
                    (26, 0),
                    (28, 150),
                    (62, 0x8020),
                    (64, 9),
                    (66, 9),
                    (68, 1),
                    (70, 1),
                    (72, 1),
                    (74, 1),
                    (76, 0),
                    (86, 1),
                    (88, 1),
                    (90, 1),
                    (92, 1),
                    (94, 0),
                ],
            )
        ),
        (
            "OS/2 version is 3, where the build intends 4",
            "OS/2 xAvgCharWidth is 1, where",
            "OS/2 usWeightClass is 700, where the build intends 400",
            "OS/2 usWidthClass is 3, where the build intends 5",
            "OS/2 fsType is 2, where the build intends 0",
            "OS/2 yStrikeoutSize is 0, where the build intends 50",
            "OS/2 yStrikeoutPosition is 150, where the build intends 200",
            "OS/2 fsSelection is 32800, where the build intends 448",
            "OS/2 usFirstCharIndex is 9, where the build intends 32",
            "OS/2 usLastCharIndex is 9, where the build intends 65535",
            "OS/2 sTypoAscender is 1, where",
            "OS/2 sTypoDescender is 1, where",
            "OS/2 sTypoLineGap is 1, where the build intends 0",
            "OS/2 usWinAscent is 1, where",
            "OS/2 usWinDescent is 0, where the build intends 150",
            "OS/2 sxHeight is 1, where",
            "OS/2 sCapHeight is 1, where",
            "OS/2 usDefaultChar is 1, where the build intends 0",
            "OS/2 usBreakChar is 1, where the build intends 32",
            "OS/2 usMaxContext is 0, where the build intends 2",
            "bold: Bold's usMaxContext 2 is not Regular's 0",
        ),
    ),
    "post": (
        Bytes(_puts(b"post", [(0, 2), (4, 12), (8, 5), (10, 6), (14, 1)])),
        (
            "post version is 131072, where the build intends 196608",
            "post italicAngle is 786432, where the build intends 0",
            "post underlinePosition is 5, where the build intends -100",
            "post underlineThickness is 6, where the build intends 50",
            "post isFixedPitch is 1, where the build intends 0",
        ),
    ),
    "gasp": (
        Bytes(_puts(b"gasp", [(6, 2)])),
        ("tables: Regular's gasp is [00, 00, 00, 01, FF, FF, 00, 02], where the build intends one range",),
    ),
    "bold-named-regular": (
        Bytes(_bold_named_regular),
        (
            'tables: Bold\'s name 2 for platform 3 is "Regular", where the build intends "Bold"',
            "tables: Bold's OS/2 fsSelection is 448, where the build intends 416",
            "tables: Bold's OS/2 usWeightClass is 400, where the build intends 700",
            "tables: Bold's head macStyle is 0, where the build intends 1",
            "tables: Bold's head xMax is 250, where the build intends 275",
        ),
    ),
    "name-left-out": (
        Bytes(_name_left_out),
        ("tables: Regular holds no name 19 for platform 3, where the build intends",),
    ),
    "name-of-another-language": (
        Bytes(_name_of_another_language),
        (
            'tables: Regular holds name 1 for platform 3 in the encoding 1 and the language 2057, "Small Fixture Sans Senior", which the build does not write',
            "tables: Regular holds no name 1 for platform 3, where",
        ),
    ),
    "cmap-without-its-windows-records": (
        Bytes(_both(lambda tables: _put(tables, b"cmap", 2, 3))),
        (
            "tables: Regular's cmap holds the (platform, encoding, format) records [(0, 3, 4), (0, 4, 12), (0, 5, 14)], where the build intends [(0, 3, 4), (0, 4, 12), (0, 5, 14), (3, 1, 4), (3, 10, 12)]",
            "tables: Bold's cmap holds the (platform, encoding, format) records [(0, 3, 4), (0, 4, 12), (0, 5, 14)], where the build intends [(0, 3, 4), (0, 4, 12), (0, 5, 14), (3, 1, 4), (3, 10, 12)]",
        ),
    ),
    # The CFF.
    "cff-without-its-matrix": (
        Bytes(lambda regular, _bold: _unsay(regular, 7)),
        (
            "tables: Regular's CFF FontMatrix is left out, which scales by 1/1000, where the font has 550 units per em",
        ),
    ),
    "cff-of-another-matrix": (
        Bytes(lambda _regular, bold: _swap_in_top_dict(bold, bytes([0x1E, 0x18]), bytes([0x1E, 0x19]))),
        ("tables: Bold's CFF FontMatrix is [",),
    ),
    "cff-of-another-box": (
        Bytes(_widen_box),
        (
            "tables: Regular's CFF FontBBox is Some([-100.0, -150.0, 251.0, 350.0]), where its glyphs' ink fills Some([-100.0, -150.0, 250.0, 350.0])",
        ),
    ),
    "cff-of-another-width": (
        Bytes(_widen_charstring),
        (
            "tables: Regular's charstrings give 1 glyph(s) another advance than hmtx, such as qsPea (201 for 200)",
        ),
    ),
}


# Values of the report's `checked` that a wrong font of `WRONG` must give beside its lines: the metadata's 30 lines of each font, whose list the report cuts short; and the 63 table fields and name records that the right fonts compare (`engine/test_program_runs_readback_sources.py` counts them), less Regular's 11 fields of head, 15 name records and 5 fields of post.
WRONG_CHECKED: dict[str, dict[str, Any]] = {
    "metadata": {"intent_divergences": 60},
    "tables-left-out": {"table_values": {"regular": 32, "bold": 63}},
}


def _as_they_are(_regular: Tables, _bold: Tables) -> None:
    """Leave the right fonts as they are."""


class Case(NamedTuple):
    """A read-back of `CASES`: how its fonts are made, and the edits of the checkout they are read back against (`checkout`)."""

    fonts: Sources | Features | Bytes
    against: dict[str, Any]


def _selected(name: str, selectors: str) -> dict[str, Any]:
    return {
        "kerning": f"kerning:\n  {name}: {{{selectors}, value: 3}}\n",
        "letters": (UNKERNED_F, (U1F600, U1F600 + SMALL_CAPITALS)),
    }


def _respaced(selectors: str) -> dict[str, Any]:
    return {
        "kerning": f"kerning:\n  r: {{{selectors}, right: [space], value: 1}}\n",
        "letters": (UNKERNED_F,),
    }


# The selectors of the Latin kern rules of the cases that select pairs, by case, and the number of pairs each kerns.
SELECTORS = {
    "lists": ("left: [a, f], right: [f, i]", 4),
    "families": ("left_family: [f], right_family: [a, f]", 15),
    "stances": ("left_stance: [f], right_stance: [a]", 6),
    "group": ("left: [i], right_group: sc, except_right: [a]", 2),
    "family-over-stance": (
        "left_family: [a], left_stance: [f], left: [i], right_family: [f], right_stance: [a], right: [i]",
        6,
    ),
    "excepted": ("except_left: [a, qsPea], right_family: [a, f], except_right: [f.sc]", 42),
}
# The selectors of the Latin kern rules before `space` of the cases that respace, by case, and the pair the report names, or None where the rule respaces no Quikscript text.
RESPACINGS = {
    "letter-space": ("left: [f]", None),
    "space-space": ("left: [f, space]", "space|space"),
    "runes-space": ("except_left: [space]", "qsPea|space"),
}
# The metadata of the case that leaves fields out.
LEFT_OUT = {"metadata": (("  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n", ""),)}
CASES: dict[str, Case] = {
    "right-fonts": Case(Bytes(_as_they_are), {}),
    **{
        name: Case(Sources(_selected(name, selectors)), _selected(name, selectors))
        for name, (selectors, _pairs) in SELECTORS.items()
    },
    **{
        name: Case(Sources(_respaced(selectors)), _respaced(selectors))
        for name, (selectors, _pair) in RESPACINGS.items()
    },
    "metadata-left-out": Case(Bytes(_as_they_are), LEFT_OUT),
    **{name: Case(wrong, {}) for name, (wrong, _parts) in WRONG.items()},
}


def make_fonts(case: Case, right: Path, root: Path) -> tuple[bytes, bytes]:
    """The Regular and Bold of `case`, compiled under `root` or edited from the right fonts, `Regular.otf` and `Bold.otf` of `right`."""
    fonts = case.fonts
    if isinstance(fonts, Sources):
        return compile_fonts(checkout(**fonts.edits), root)
    if isinstance(fonts, Features):
        return compile_fonts(checkout(), root, fonts.statements)
    regular, bold = (tables_of((right / name).read_bytes()) for name in ("Regular.otf", "Bold.otf"))
    fonts.edit(regular, bold)
    return sfnt(regular), sfnt(bold)


# The files a read-back lays beside its fonts, and the folder under it of the checkout it reads back against.
PLAN = "plan.json"
CHECKOUT = "right"


def request_at(texts: dict[str, str], place: str) -> dict[str, Any]:
    """The read-back request of the fonts `read-Regular.otf` and `read-Bold.otf` in the folder `place`, against the empty plan as `PLAN` there and the checkout `texts`, laid in its folder `CHECKOUT` (`laid_files`)."""
    root = f"{place}/{CHECKOUT}"
    return {
        "format": readback_exec.FORMAT,
        "font": f"{place}/read-Regular.otf",
        "bold": f"{place}/read-Bold.otf",
        "plan": f"{place}/{PLAN}",
        "variation_sequences": [
            [selector, sorted(map(list, mapping.items()))]
            for selector, mapping in VARIATION_SEQUENCES.items()
        ],
        "coverage": None,
        "intent_sources": {
            "glyphs": json.loads(texts["runes.json"]),
            "rune_codepoints": RUNE_CODEPOINTS,
            "glyph_files": [f"{root}/{name}" for name in GLYPH_FILES],
            "glyph_names": f"{root}/names.yaml",
            "root": root,
        },
    }


def laid_files(texts: dict[str, str]) -> dict[str, bytes]:
    """The files a read-back lays beside its fonts: the empty plan, and the checkout `texts` in `CHECKOUT`."""
    return {
        PLAN: (json.dumps(EMPTY_PLAN, separators=(",", ":")) + "\n").encode(),
        **{f"{CHECKOUT}/{name}": text.encode() for name, text in texts.items()},
    }


# The session build of the right fonts (`engine/test_program_runs_readback_sources.py`), and the folder `program_runs` makes each case's fonts in.
RIGHT_FONTS = "read-back-right-fonts"
CASE_FONTS = "read-back-sources"


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The read-back of every case of `CASES` as a run of `ams-build readback` for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`): the right fonts and each case's fonts made into `scratch` by this tree's programs, as the session build `RIGHT_FONTS` and the tests make them, so both sides read back the same fonts and the runs compare the read-back alone."""
    right = scratch / RIGHT_FONTS
    compile_fonts(checkout(), right)
    runs = []
    for name, case in CASES.items():
        folder = scratch / CASE_FONTS / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, data in zip(("Regular.otf", "Bold.otf"), make_fonts(case, right, folder / "compile")):
            (folder / file).write_bytes(data)
        texts = checkout(**case.against)
        runs.append(
            ProgramRun(
                name=f"whole-read-backs/sources-{name}",
                program="ams-build",
                arguments=("readback", f"{AT}/request.json"),
                input="",
                goes_on=False,
                files={
                    "request.json": (json.dumps(request_at(texts, AT)) + "\n").encode(),
                    **laid_files(texts),
                },
                made={
                    "read-Regular.otf": f"{CASE_FONTS}:{name}/Regular.otf",
                    "read-Bold.otf": f"{CASE_FONTS}:{name}/Bold.otf",
                },
                expect={},
            )
        )
    return runs
