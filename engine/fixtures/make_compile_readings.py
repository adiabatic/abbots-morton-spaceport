"""Write what fontTools reads in the fonts of `ams compile`, which `engine/test_compile_readings.py` holds the program's fonts to: `engine/fixtures/compile/<case>.json`, one file for each of `CASES`.

A case is a run of a case folder of `engine/build-blood/fixtures/compile-runs/` (`engine/fixtures/program_runs.py`), whose `expect` names the case under `reading`. A reading says what the font holds, in words a person can check against the case's inputs: the glyphs, their metrics and their contours, the cmap, the names, the fields of `head`, `hhea`, `maxp`, `OS/2`, `post`, `gasp` and the CFF, and every rule of the layout. `reading` makes it, and reads the font through fontTools alone.

A file holds under `both` what Regular and Bold agree on, and under `Regular` and `Bold` the rest. Mono's leaves out the glyphs and the layout tables that Mono takes from Departure Mono, which the test holds to Departure Mono itself.

Run it from the repository root, `uv run python -m engine.fixtures.make_compile_readings`: it builds the program, compiles every case and writes the readings of its fonts. A reading is only as right as the font it is made from, so check each line that changes against the change that means to move it.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from typing import Any, cast

from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otBase, otTables

from engine.fixtures import program_runs
from engine.tools import ams_program

ENGINE = Path(__file__).resolve().parents[1]
RUNS = ENGINE / "build-blood" / "fixtures" / "compile-runs"
OUT = Path(__file__).resolve().parent / "compile"
DEPARTURE = ENGINE.parent / "reference" / "DepartureMono-Regular.otf"

STYLES = {"Regular": "R.otf", "Bold": "B.otf"}
# Each case, with the case folder of `RUNS` that holds its run and the run's name there.
CASES = {
    "runes": ("fonts", "runes alone"),
    "full": ("fonts", "no layout"),
    "senior": ("fonts", "Senior"),
    "senior-kern": ("fonts", "Senior with other rune kerning"),
    "dispatch": ("dispatch", "the settlement lookup of every kind of context"),
    "junior": ("junior", "no feature code, so only the Latin features"),
    "junior-features": ("junior", "feature code of Junior's own"),
    "junior-parts": ("junior", "the parts of Junior's feature code"),
    "junior-kerned": ("junior", "Junior with its Quikscript letters kerned"),
    "mono": ("mono", "over the whole of Departure Mono"),
}
# The fields of a font's tables that follow its bytes and not what it holds.
PACKING_FIELDS = {"head": {"checkSumAdjustment"}, "CFF ": {"charset", "CharStrings", "Private"}}
LAYOUT = ("GDEF", "GPOS", "GSUB")
# A lookup that a contextual rule applies, by the name of its record, which is also the rule's field.
LOOKUP_RECORDS = ("SubstLookupRecord", "PosLookupRecord")
# The arrays of a layout subtable that hold one record for each glyph of a coverage: the coverage's field, then the array's, in a table of its own or in the subtable.
BY_GLYPH = (
    ("Coverage", None, "Value"),
    ("Coverage", None, "PairSet"),
    ("Coverage", None, "EntryExitRecord"),
    ("Coverage", None, "ChainSubRuleSet"),
    ("Coverage", None, "ChainPosRuleSet"),
    ("MarkCoverage", "MarkArray", "MarkRecord"),
    ("BaseCoverage", "BaseArray", "BaseRecord"),
    ("Mark1Coverage", "Mark1Array", "MarkRecord"),
    ("Mark2Coverage", "Mark2Array", "Mark2Record"),
)


def compile_case(case: str, directory: Path) -> dict[str, Path]:
    """Lay the case's inputs in `directory`, compile them, and return the font of each style."""
    folder, name = CASES[case]
    run = lay_run(folder, name, directory)
    ams_program.output(
        "build", [argument.replace(program_runs.AT, str(directory)) for argument in run.arguments]
    )
    return {style: directory / path for style, path in STYLES.items()}


def lay_run(folder: str, name: str, directory: Path) -> program_runs.ProgramRun:
    """Lay the run `name` of the case folder `folder` in `directory` and return it. A file that an earlier run of the case writes is made by compiling that run, in a folder beside `directory`."""
    run = next(run for run in program_runs.read_case(RUNS / folder) if run.name.rpartition("/")[2] == name)

    def made(text: str) -> bytes:
        kind, _, rest = text.partition(":")
        if kind == "checkout":
            return program_runs.checkout_file(rest)
        if kind != "compile":
            raise ValueError(f"{run.name} reads {text}, which no compile makes")
        earlier, _, file = rest.partition("/")
        at = directory.parent / f"{directory.name}.{len(list(directory.parent.glob(f'{directory.name}.*')))}"
        laid = lay_run(folder, earlier, at)
        ams_program.output(
            "build", [argument.replace(program_runs.AT, str(at)) for argument in laid.arguments]
        )
        return (at / file).read_bytes()

    directory.mkdir(parents=True, exist_ok=True)
    program_runs.lay(run, directory, made)
    return run


def _fields(font: TTFont, tag: str) -> dict[str, Any]:
    """Every field of a table of plain fields."""
    fields = {name: value for name, value in vars(font[tag]).items() if name != "tableTag"}
    if "panose" in fields:
        fields["panose"] = vars(fields["panose"])
    return {name: value for name, value in fields.items() if name not in PACKING_FIELDS.get(tag, ())}


def glyph(font: TTFont, name: str) -> dict[str, Any]:
    """The glyph's advance and left side bearing in `hmtx`, and the contours and the width its charstring draws."""
    pen = RecordingPen()
    charstring = cast(Any, font["CFF "]).cff.topDictIndex[0].CharStrings[name]
    charstring.draw(pen)
    contours: list[list[Any]] = []
    for operator, points in pen.value:
        if operator == "moveTo":
            contours.append([])
        if operator in ("moveTo", "lineTo"):
            contours[-1].append(list(points[0]))
        elif operator != "closePath":
            raise ValueError(f"{name} draws {operator}")
    advance, bearing = cast(Any, font["hmtx"])[name]
    return {"advance": advance, "lsb": bearing, "width": charstring.width, "contours": contours}


def _cmap(font: TTFont) -> dict[str, Any]:
    """The mapping of the fullest subtable, the variation sequences, and each subtable by its platform, encoding, format and language, with the code points of the mapping it leaves out. One that maps a code point otherwise is refused."""
    tables = cast(Any, font["cmap"]).tables
    mappings = [table.cmap for table in tables if table.format != 14]
    whole = max(mappings, key=len)
    if any(mapping.items() - whole.items() for mapping in mappings):
        raise ValueError("two cmap subtables disagree")
    return {
        "mapping": {f"{code:04X}": name for code, name in sorted(whole.items())},
        "sequences": [
            [f"{selector:04X}", f"{code:04X}", name]
            for table in tables
            if table.format == 14
            for selector, pairs in sorted(table.uvsDict.items())
            for code, name in sorted(pairs)
        ],
        "subtables": [
            [
                *(table.platformID, table.platEncID, table.format, table.language),
                [] if table.format == 14 else [f"{code:04X}" for code in sorted(whole.keys() - table.cmap)],
            ]
            for table in tables
        ],
    }


def _table(table: otBase.BaseTable) -> Any:
    """A layout table's fields but the counts. An array of `BY_GLYPH` is by glyph, and a rule of a contextual subtable is `<backtrack> | <input past its first glyph> | <lookahead> | <lookups>`, the backtrack from the nearest glyph out."""
    table.ensureDecompiled()
    fields = {
        name: _layout(field)
        for name, field in vars(table).items()
        if field is not None and not name.endswith("Count")
    }
    for records in LOOKUP_RECORDS:
        parts = ("Backtrack", "Input", "LookAhead", records)
        if set(fields) == set(parts):
            return " | ".join(" ".join(map(str, fields[part])) for part in parts)
    for coverage, holder, array in BY_GLYPH:
        held = fields if holder is None else fields.get(holder, {})
        if coverage in fields and isinstance(held.get(array), list):
            held[array] = dict(zip(fields.pop(coverage).split(" "), held[array], strict=True))
    return fields


def _layout(value: Any) -> Any:
    """A part of a layout table. A coverage is its glyphs, a class definition the glyphs of each class but 0, and a lookup that a rule applies `<place in the input>:<lookup>`."""
    match value:
        case otTables.Coverage():
            return " ".join(value.glyphs)
        case otTables.ClassDef():
            classes: dict[int, list[str]] = {}
            for name, number in value.classDefs.items():
                classes.setdefault(number, []).append(name)
            return {str(number): " ".join(names) for number, names in sorted(classes.items())}
        case otBase.BaseTable() if type(value).__name__ in LOOKUP_RECORDS:
            return f"{value.SequenceIndex}:{value.LookupListIndex}"
        case otBase.BaseTable():
            return _table(value)
        case otBase.ValueRecord():
            return dict(vars(value))
        case dict():
            return {name: _layout(field) for name, field in value.items()}
        case list():
            return [_layout(item) for item in value]
        case None | int() | str():
            return value
    raise TypeError(f"a layout table holds a {type(value).__name__}")


def layout(font: TTFont) -> dict[str, Any]:
    """The font's layout tables, by tag."""
    return {tag: _layout(cast(Any, font[tag]).table) for tag in LAYOUT if tag in font}


def reading(path: Path) -> dict[str, Any]:
    """What fontTools reads in the font."""
    with TTFont(path) as font:
        cff = cast(Any, font["CFF "]).cff
        (top,) = cff.topDictIndex
        return {
            "tables": sorted(set(font.keys()) - {"GlyphOrder"}),
            "glyph_order": font.getGlyphOrder(),
            "glyphs": {name: glyph(font, name) for name in font.getGlyphOrder()},
            "cmap": _cmap(font),
            "names": sorted(
                [record.platformID, record.platEncID, record.langID, record.nameID, record.toUnicode()]
                for record in cast(Any, font["name"]).names
            ),
            **{tag: _fields(font, tag) for tag in ("head", "hhea", "maxp", "OS/2", "post", "gasp")},
            "CFF": {
                "names": cff.fontNames,
                "top": {
                    name: value for name, value in top.rawDict.items() if name not in PACKING_FIELDS["CFF "]
                },
                "private": top.Private.rawDict,
            },
            **layout(font),
        }


def case_reading(case: str, fonts: dict[str, Path]) -> dict[str, Any]:
    """The readings of the case's fonts, as its file holds them."""
    readings = [reading(path) for path in fonts.values()]
    if case == "mono":
        with TTFont(DEPARTURE) as departure:
            taken = set(departure.getGlyphOrder()) - {".notdef"}
        for held in readings:
            held["glyphs"] = {name: drawn for name, drawn in held["glyphs"].items() if name not in taken}
            for tag in LAYOUT:
                del held[tag]
    # Through JSON and back, so that a key fontTools gives as a number compares as the file has it.
    regular, bold = json.loads(json.dumps(readings))
    both = {name: held for name, held in regular.items() if bold.get(name) == held}
    return {
        "both": both,
        "Regular": {name: held for name, held in regular.items() if name not in both},
        "Bold": {name: held for name, held in bold.items() if name not in both},
    }


def text(value: Any, indent: str = "") -> str:
    """The value as JSON, each part of it that fits on one line of a hundred characters on one."""
    line = json.dumps(value, ensure_ascii=False)
    if len(indent) + len(line) <= 100 or not isinstance(value, (dict, list)):
        return line
    within = indent + " "
    if isinstance(value, dict):
        parts = [
            f"{json.dumps(name, ensure_ascii=False)}: {text(held, within)}" for name, held in value.items()
        ]
        return "{\n" + ",\n".join(within + part for part in parts) + f"\n{indent}}}"
    return "[\n" + ",\n".join(within + text(held, within) for held in value) + f"\n{indent}]"


def main() -> None:
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    ams_program.ensure_built()
    OUT.mkdir(exist_ok=True)
    for case in CASES:
        with tempfile.TemporaryDirectory() as directory:
            held = case_reading(case, compile_case(case, Path(directory)))
        (OUT / f"{case}.json").write_text(text(held) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
