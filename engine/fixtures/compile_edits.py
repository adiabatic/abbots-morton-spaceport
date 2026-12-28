"""The edits of fonts that the compile case folders under `engine/build-blood/fixtures/compile-runs/` name in `made` (`edit:<function>:<from>`, `engine/fixtures/program_runs.py`), each registered in `program_runs.EDITS` when this module is imported.

`departure-flags` sets other lookup flags on a few lookups of Departure Mono (`DEPARTURE_FLAGS`): a mark attachment type, IgnoreMarks and IgnoreLigatures, which Departure Mono's own lookups do not carry, so that a run shows the Mono remap keeps every bit of a lookup's flag. The edit writes the flag words in place and changes no other byte, so every offset of the font still holds.

`departure-required` gives a few of Departure Mono's language systems a required feature (`DEPARTURE_REQUIRED`), which Departure Mono's own do not have and which HarfBuzz applies with every feature turned off. It writes the words in place too, so every language system that Departure Mono writes as the same bytes takes it: in GSUB `DFLT` shares its default with `latn`, and in GPOS every language system but `latn`'s default shares one.

`departure-anchors` gives two of Departure Mono's bases anchors of the other formats (`DEPARTURE_ANCHORS`), which the remap writes as they are: a format-2 anchor with a contour point, and a format-3 anchor whose devices read. `departure-unread-device` gives one base a format-3 anchor whose device has a delta format that no Device table has, which the remap cannot write, so Mono's GPOS would not hold what Departure Mono's does. Both are fontTools edits of the GPOS alone, which fontTools writes anew.

`foreign-layout` gives a font that the `rich` code compiles to (glyphs `.notdef`, `space`, `uni200C` and the runes ·Pea, ·Tea and ·Oy) layout tables of a shape that the project's own feature code does not compile to, which feaLib builds from `FOREIGN_GSUB` and `FOREIGN_GPOS`, so that a kern recompile of it shows that the splice reads and writes again a GPOS it did not write: mark-to-ligature and mark-to-mark attachment, an extension lookup, lookup flags with a mark attachment type and a mark filtering set, the scripts `DFLT`, `cyrl` and `latn` with a `TRK ` language system, two records of the `kern` feature, and a GDEF of glyph classes, mark attachment classes and mark glyph sets. Its GSUB holds multiple, alternate, ligature, chained and reverse chained substitutions, and its reverse chain reads the longest context of the kept tables, so a recompile that drops the old kern lookups, whose context is longer still, finds its `usMaxContext` there. `foreign-layout-ungsubbed` is the same font with no GSUB and one `kern` record for every language system. Each sets `usMaxContext` to what fontTools reckons of its tables and keeps every other table as fontTools writes it again, with the times of `head` as they are.
"""

from __future__ import annotations

import io
import struct
from typing import Any, cast

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.otlLib.maxContextCalc import maxCtxFont
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables

from engine.fixtures.program_runs import register_edit

# fontTools makes its table classes when it is imported, so a type checker does not see them.
OT: Any = otTables

# By table, the lookups `departure-flags` sets and the flag each takes. A flag keeps UseMarkFilteringSet (0x0010) where the lookup has it, since its mark filtering set follows its subtables.
DEPARTURE_FLAGS: dict[str, dict[int, int]] = {
    "GSUB": {1: 0x0110, 2: 0x0008, 4: 0x0004},
    "GPOS": {0: 0x0100, 3: 0x0214},
}

# By table, the language systems `departure-required` writes a required feature into, by script tag and language system tag (`dflt` for the script's default), with the index of the feature in the table's feature list: ss01 of GSUB and mkmk of GPOS.
DEPARTURE_REQUIRED: dict[str, dict[tuple[str, str], int]] = {
    "GSUB": {("latn", "dflt"): 18},
    "GPOS": {("latn", "ROM "): 2},
}
# The lookup of mark-to-base attachment of Departure Mono's GPOS that `departure-anchors` edits, and by base glyph, the anchor of the first mark class (the marks above) each takes in it.
DEPARTURE_ANCHOR_LOOKUP = 2
DEPARTURE_ANCHORS: dict[str, dict[str, Any]] = {
    "Aacute": {"Format": 2, "XCoordinate": 175, "YCoordinate": 600, "AnchorPoint": 3},
    "Abreve": {
        "Format": 3,
        "XCoordinate": 200,
        "YCoordinate": 550,
        "XDeviceTable": (12, 12, 1, [1]),
        "YDeviceTable": (12, 12, 1, [-1]),
    },
}
# The base glyph whose anchor `departure-unread-device` gives a device of the delta format 4, which no Device table has.
DEPARTURE_UNREAD = "Acircumflex"

# The language systems, classes and GDEF of the foreign layouts: ·Oy and uni200C are marks, of two mark attachment classes, and ·Tea a ligature of two components.
FOREIGN_SHARED = """
languagesystem DFLT dflt;
languagesystem cyrl dflt;
languagesystem latn dflt;
languagesystem latn TRK;
table GDEF { GlyphClassDef [space qsPea], [qsTea], [qsOy uni200C], ; } GDEF;
markClass qsOy <anchor 0 500> @ABOVE;
markClass uni200C <anchor 0 -100> @BELOW;
@FILTER = [qsOy];
"""

# The GSUB of `foreign-layout`. The reverse chain reads a context of 3, its input and two glyphs ahead, and every other lookup a shorter one.
FOREIGN_GSUB = """
lookup multiple { sub qsPea by qsPea qsTea; } multiple;
lookup alternates { sub qsTea from [qsPea qsOy]; } alternates;
lookup joined { sub qsPea qsTea by qsTea; } joined;
lookup substituted { lookupflag RightToLeft IgnoreMarks UseMarkFilteringSet @FILTER; sub qsPea' lookup joined qsTea'; } substituted;
lookup reversed { rsub [qsPea qsTea] qsOy' qsTea qsPea by qsTea; } reversed;
feature ccmp { lookup multiple; } ccmp;
feature salt { lookup alternates; } salt;
feature liga { lookup substituted; } liga;
feature rclt { script cyrl; lookup reversed; } rclt;
"""

# The GPOS of `foreign-layout`, with `{kern}` for the `kern` feature: its lookups up to `cursive`, which the `curs` feature names, are the ones a kern recompile keeps, and `qs_kern_value_m50` and `qs_kern` after it are the old rune kern lookups, whose chain reads a context of 4.
FOREIGN_GPOS = """
lookup latin { pos qsPea qsTea -20; pos [qsTea qsOy] [qsPea] -10; } latin;
lookup ligatured { pos ligature qsTea <anchor 100 600> mark @ABOVE ligComponent <anchor 300 600> mark @ABOVE; } ligatured;
lookup based { lookupflag MarkAttachmentType @BELOW; pos base qsPea <anchor 50 -50> mark @BELOW; } based;
lookup stacked { pos mark qsOy <anchor 0 800> mark @ABOVE; } stacked;
lookup far useExtension { pos qsTea <5 0 10 0>; } far;
lookup filtered { lookupflag RightToLeft IgnoreMarks UseMarkFilteringSet @FILTER; pos qsPea qsOy 15; } filtered;
lookup chained { lookupflag IgnoreMarks MarkAttachmentType @BELOW; pos qsPea' lookup far qsTea; pos [qsTea qsOy]' lookup far [qsPea]; } chained;
lookup cursive { pos cursive qsPea <anchor NULL> <anchor 150 0>; pos cursive qsTea <anchor 0 0> <anchor NULL>; } cursive;
lookup qs_kern_value_m50 { pos qsPea -50; } qs_kern_value_m50;
lookup qs_kern { pos qsPea' lookup qs_kern_value_m50 qsOy; pos qsPea' lookup qs_kern_value_m50 uni200C uni200C qsOy; } qs_kern;
feature curs { lookup cursive; } curs;
feature mark { lookup ligatured; lookup based; } mark;
feature mkmk { lookup stacked; } mkmk;
feature ss01 { script cyrl; lookup filtered; lookup far; } ss01;
feature dist { lookup chained; } dist;
{kern}
"""

# The `kern` feature of `foreign-layout`: the Latin lookup and the old rune kern lookups, but for `latn TRK `, which takes the rune kern lookups alone, in a record of its own.
FOREIGN_KERN = "feature kern { lookup latin; lookup qs_kern; script latn; language TRK exclude_dflt; lookup qs_kern; } kern;"
# The `kern` feature of `foreign-layout-ungsubbed`, one record for every language system.
FOREIGN_KERN_ONE = "feature kern { lookup latin; lookup qs_kern; } kern;"


def _table_offsets(data: bytes) -> dict[str, int]:
    (count,) = struct.unpack_from(">H", data, 4)
    offsets = {}
    for at in range(count):
        tag, _checksum, offset, _length = struct.unpack_from(">4sIII", data, 12 + 16 * at)
        offsets[tag.decode("latin-1")] = offset
    return offsets


@register_edit("departure-flags")
def departure_flags(data: bytes) -> bytes:
    """Departure Mono with the flags of `DEPARTURE_FLAGS`. Raises `ValueError` where a lookup's UseMarkFilteringSet bit would change, which would move its subtables' end."""
    out = bytearray(data)
    offsets = _table_offsets(data)
    for tag, flags in DEPARTURE_FLAGS.items():
        table = offsets[tag]
        (lookup_list,) = struct.unpack_from(">H", data, table + 8)
        for index, flag in flags.items():
            (lookup,) = struct.unpack_from(">H", data, table + lookup_list + 2 + 2 * index)
            at = table + lookup_list + lookup + 2
            (was,) = struct.unpack_from(">H", data, at)
            if (was ^ flag) & 0x0010:
                raise ValueError(
                    f"{tag} lookup {index}'s flag {was:#06x} and {flag:#06x} differ in UseMarkFilteringSet"
                )
            struct.pack_into(">H", out, at, flag)
    return bytes(out)


def _language_systems(data: bytes, table: int) -> dict[tuple[str, str], int]:
    """The place of each language system of the layout table at `table`, by its script's tag and its own (`dflt` for the default)."""
    (scripts,) = struct.unpack_from(">H", data, table + 4)
    scripts += table
    (count,) = struct.unpack_from(">H", data, scripts)
    places = {}
    for at in range(count):
        tag, offset = struct.unpack_from(">4sH", data, scripts + 2 + 6 * at)
        script = scripts + offset
        default, languages = struct.unpack_from(">HH", data, script)
        if default:
            places[(tag.decode("latin-1"), "dflt")] = script + default
        for place in range(languages):
            language, offset = struct.unpack_from(">4sH", data, script + 4 + 6 * place)
            places[(tag.decode("latin-1"), language.decode("latin-1"))] = script + offset
    return places


@register_edit("departure-required")
def departure_required(data: bytes) -> bytes:
    """Departure Mono with the required features of `DEPARTURE_REQUIRED`, each written in place of a language system's 0xFFFF. Raises `ValueError` where one already has a required feature."""
    out = bytearray(data)
    offsets = _table_offsets(data)
    for tag, required in DEPARTURE_REQUIRED.items():
        places = _language_systems(data, offsets[tag])
        for system, feature in required.items():
            at = places[system] + 2
            (was,) = struct.unpack_from(">H", data, at)
            if was != 0xFFFF:
                raise ValueError(f"{tag} {system} has the required feature {was} already")
            struct.pack_into(">H", out, at, feature)
    return bytes(out)


def _device(start: int, end: int, delta_format: int, deltas: list[int]) -> Any:
    device = OT.Device()
    device.StartSize, device.EndSize, device.DeltaFormat, device.DeltaValue = start, end, delta_format, deltas
    return device


def _anchor(fields: dict[str, Any]) -> Any:
    anchor = OT.Anchor()
    for name, value in fields.items():
        setattr(anchor, name, _device(*value) if name.endswith("DeviceTable") else value)
    return anchor


def _with_anchors(data: bytes, anchors: dict[str, Any]) -> bytes:
    """Departure Mono with each base glyph of `anchors` given that anchor for the marks above, in the lookup `DEPARTURE_ANCHOR_LOOKUP`."""
    font = TTFont(io.BytesIO(data))
    (subtable,) = cast(Any, font["GPOS"]).table.LookupList.Lookup[DEPARTURE_ANCHOR_LOOKUP].SubTable
    for glyph, anchor in anchors.items():
        record = subtable.BaseArray.BaseRecord[subtable.BaseCoverage.glyphs.index(glyph)]
        record.BaseAnchor[0] = anchor
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


@register_edit("departure-anchors")
def departure_anchors(data: bytes) -> bytes:
    """Departure Mono with the anchors of `DEPARTURE_ANCHORS`."""
    return _with_anchors(data, {glyph: _anchor(fields) for glyph, fields in DEPARTURE_ANCHORS.items()})


@register_edit("departure-unread-device")
def departure_unread_device(data: bytes) -> bytes:
    """Departure Mono with a format-3 anchor on `DEPARTURE_UNREAD` whose x device has the delta format 4."""
    anchor = _anchor({"Format": 3, "XCoordinate": 175, "YCoordinate": 550, "XDeviceTable": (12, 12, 4, [])})
    anchor.YDeviceTable = None
    return _with_anchors(data, {DEPARTURE_UNREAD: anchor})


def _foreign(data: bytes, gsub: bool, kern: str) -> bytes:
    """The font `data` with the layout tables that feaLib builds of the foreign code, `FOREIGN_GSUB` among it where `gsub` is true, and `kern` for its `kern` feature, and with its `usMaxContext` theirs."""
    font = TTFont(io.BytesIO(data), recalcTimestamp=False, recalcBBoxes=False)
    for tag in ("GSUB", "GPOS", "GDEF"):
        if tag in font:
            del font[tag]
    code = FOREIGN_SHARED + (FOREIGN_GSUB if gsub else "") + FOREIGN_GPOS.replace("{kern}", kern)
    addOpenTypeFeaturesFromString(font, code)
    cast(Any, font["OS/2"]).usMaxContext = maxCtxFont(font)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


@register_edit("foreign-layout")
def foreign_layout(data: bytes) -> bytes:
    """A font of the `rich` code with the foreign layout tables, GSUB among them, and two `kern` records."""
    return _foreign(data, True, FOREIGN_KERN)


@register_edit("foreign-layout-ungsubbed")
def foreign_layout_ungsubbed(data: bytes) -> bytes:
    """A font of the `rich` code with the foreign GPOS and GDEF, no GSUB, and one `kern` record."""
    return _foreign(data, False, FOREIGN_KERN_ONE)
