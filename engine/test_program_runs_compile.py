"""Runs of `ams compile` held to what they are for: every run of the case folders under `engine/build-blood/fixtures/compile-runs/` (read by `engine/fixtures/program_runs.py`) and the layouts past 64 KB that `engine/fixtures/large_layouts.py` generates, each run through the release binary and held to its hand-written `expect`.

`expect` holds `status`; `refused`, a phrase of the one line a refusal says on stderr, for every refusal, which also writes no file; `wrote`, the names of the files a run writes; `printed`, phrases of its stdout, with `@AT@` for the run's folder; `same`, files of the run's folder, each with the bytes of a file that an earlier run of the case writes, named as `made` names one, which holds a kern recompile to the fonts a whole compile of the same code writes; `spliced`, by the name of a font the run writes, the `source` font of the run's folder that it recompiles and `kern`, the font of a whole compile, named as `made` names one, whose rune kern lookups it takes, or null for none, which holds a kern recompile of a source whose layout tables the project's code does not compile to what it keeps and what it replaces (`spliced`); `reading`, the case of `engine/fixtures/make_compile_readings.py` that compiles the same run, which `engine/test_compile_readings.py` holds to its fontTools reading; and `tables`, by the name of a font the run writes, facts that fontTools and HarfBuzz read in it, which share no code with the compile (`FACTS`). A success answers one line of JSON that names each font it wrote, at its path in the run's folder, with its size, its glyph count and its table directory, each of which fontTools reads in the font too.

`shapes` in `tables` are texts HarfBuzz shapes, each given as glyph names that the font's cmap maps, with the features it turns on, and what it gives: each glyph's name, and after it `dx=` for the change to its advance, `ox=` and `oy=` for its offsets, in font units, each left out where it is 0.

The fonts' bytes are no test's: `make blood-compare ARGS=--runs` compares them between two commits.
"""

from __future__ import annotations

import functools
import io
import itertools
import json
import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

import pytest
from fontTools.misc.testTools import getXML
from fontTools.otlLib.maxContextCalc import maxCtxFont
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont

from engine.fixtures import compile_edits  # noqa: F401  (registers the edits the case folders name in `made`)
from engine.fixtures import large_layouts, make_compile_readings, program_runs
from engine.pipeline import build_exec
from engine.tools import ams_program

HOME = program_runs.ENGINE / "build-blood" / "fixtures" / "compile-runs"
LAYOUT = ("GSUB", "GPOS")
# The longest a table can be and still be reached by a 16-bit offset.
REACH = 0xFFFF


def _runs() -> list[program_runs.ProgramRun]:
    runs = [
        run for folder in sorted(HOME.glob("*/runs.json")) for run in program_runs.read_case(folder.parent)
    ]
    return runs + large_layouts.program_runs(HOME)


RUNS = {run.name: run for run in _runs()}


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    ams_program.ensure_built()


def _invoke(run: program_runs.ProgramRun, at: Path) -> Any:
    arguments = [argument.replace(program_runs.AT, str(at)) for argument in run.arguments]
    assert (
        run.program == "build" and arguments[:1] == ["compile"] and not run.input and not run.goes_on
    ), run.name
    return build_exec.invoke(arguments)


def _ran(name: str, root: str) -> tuple[Path, Any, frozenset[str]]:
    """The folder `RUNS[name]` ran in, under `root`, what it answered, and the files it laid. An earlier run that a `compile:` names runs here first, in a folder of its own, so that every test that reads it reads its inputs."""
    run = RUNS[name]
    at = Path(root) / str(len(list(Path(root).iterdir())))
    at.mkdir()
    program_runs.lay(run, at, functools.partial(_made, run, root))
    laid = frozenset(path.relative_to(at).as_posix() for path in at.rglob("*") if path.is_file())
    return at, _invoke(run, at), laid


def _made(run: program_runs.ProgramRun, root: str, made: str) -> bytes:
    kind, _, rest = made.partition(":")
    if kind == "checkout":
        return program_runs.checkout_file(rest)
    if kind == "edit":
        name, _, source = rest.partition(":")
        return program_runs.EDITS[name](_made(run, root, source))
    assert kind == "compile", f"{run.name}: no session build makes {made}"
    earlier, _, file = rest.partition("/")
    at, done, _laid = _ran(f"{run.case}/{earlier}", root)
    assert done.returncode == 0, f"{run.name} reads {made}, and that run is refused"
    return (at / file).read_bytes()


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> str:
    return str(tmp_path_factory.mktemp("compile-runs"))


# What fontTools and HarfBuzz read in a font.


def _lookup_kind(lookup: Any) -> tuple[int, list[Any], bool]:
    """A lookup's type and subtables, through its extension subtables, and whether it has them."""
    if lookup.LookupType in (7, 9):
        subtables = [subtable.ExtSubTable for subtable in lookup.SubTable]
        return lookup.SubTable[0].ExtensionLookupType, subtables, True
    return lookup.LookupType, list(lookup.SubTable), False


def _shape(lookup: Any) -> str:
    """`<type>x<subtables> f<formats>`, after `ext ` for a lookup of extension subtables."""
    kind, subtables, extended = _lookup_kind(lookup)
    formats = ",".join(str(number) for number in sorted({getattr(table, "Format", 0) for table in subtables}))
    return f"{'ext ' if extended else ''}{kind}x{len(subtables)} f{formats}"


def _lookup_text(lookup: Any) -> str:
    """A single substitution as its pairs, `from>to` in the order of their names, and any other lookup as its shape."""
    kind, subtables, _extended = _lookup_kind(lookup)
    if kind != 1:
        return _shape(lookup)
    pairs = {pair for table in subtables for pair in table.mapping.items()}
    return " ".join(f"{was}>{now}" for was, now in sorted(pairs))


def _features(font: TTFont, tag: str) -> dict[str, list[int]]:
    """Each feature of the table by its tag, with the lookups of all its records, in order."""
    found: dict[str, list[int]] = {}
    if tag in font:
        for record in cast(Any, font[tag]).table.FeatureList.FeatureRecord:
            found.setdefault(record.FeatureTag, []).extend(record.Feature.LookupListIndex)
    return found


def _lookups(font: TTFont, tag: str) -> list[Any]:
    return list(cast(Any, font[tag]).table.LookupList.Lookup) if tag in font else []


def _cmap(font: TTFont, stated: Mapping[str, str | None]) -> dict[str, str | None]:
    mapping = font.getBestCmap() or {}
    return {code: mapping.get(int(code.removeprefix("U+"), 16)) for code in stated}


def _sequences(font: TTFont, _stated: Any) -> list[list[str | None]]:
    """The whole of the cmap subtable of variation sequences, as `[selector, base, glyph]`, a glyph of None for the base's default: the selectors in the order the font lists them, which is the order of their code points in a font a shaper's binary search reads right, and each one's bases in that order."""
    return [
        [f"U+{selector:04X}", f"U+{code:04X}", name]
        for table in cast(Any, font["cmap"]).tables
        if table.format == 14
        for selector, pairs in table.uvsDict.items()
        for code, name in sorted(pairs)
    ]


def _fields(font: TTFont, stated: Mapping[str, Any]) -> dict[str, Any]:
    found = {}
    for field in stated:
        tag, _, name = field.partition(".")
        value = getattr(font[tag], name)
        found[field] = value.decode("latin-1") if isinstance(value, bytes) else value
    return found


def _names(font: TTFont, stated: Mapping[str, str]) -> dict[str, str | None]:
    table = cast(Any, font["name"])
    return {
        number: (record.toUnicode() if (record := table.getName(int(number), 3, 1, 0x409)) else None)
        for number in stated
    }


def _advances(font: TTFont, stated: Mapping[str, int]) -> dict[str, int]:
    return {name: cast(Any, font["hmtx"])[name][0] for name in stated}


def _bounds(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[int] | None]:
    glyphs = font.getGlyphSet()
    found = {}
    for name in stated:
        pen = BoundsPen(glyphs)
        glyphs[name].draw(pen)
        found[name] = None if pen.bounds is None else [round(value) for value in pen.bounds]
    return found


def _feature_tags(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[str]]:
    return {tag: sorted(_features(font, tag)) for tag in stated}


def _lookups_of(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each stated feature's lookups, as `_lookup_text` gives them, in the order the feature lists them."""
    found = {}
    for feature in stated:
        tag = next((tag for tag in LAYOUT if feature in _features(font, tag)), None)
        found[feature] = (
            []
            if tag is None
            else [_lookup_text(_lookups(font, tag)[at]) for at in _features(font, tag)[feature]]
        )
    return found


def _feature_lookups(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[int]]:
    """Each stated feature's lookups, by their indices in the table that has the feature, in the order the feature lists them."""
    found = {}
    for feature in stated:
        tag = next((tag for tag in LAYOUT if feature in _features(font, tag)), None)
        found[feature] = [] if tag is None else _features(font, tag)[feature]
    return found


def _contexts(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[str]]:
    """The shapes of each table's chained-context lookups, in order."""
    return {
        tag: [_shape(lookup) for lookup in _lookups(font, tag) if _lookup_kind(lookup)[0] in (6, 8)]
        for tag in stated
    }


def _lookup_count(font: TTFont, stated: Mapping[str, Any]) -> dict[str, int]:
    return {tag: len(_lookups(font, tag)) for tag in stated}


def _kern_classes(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[Any]]:
    """By its place in the `kern` feature, a lookup of one class pair subtable: its first glyphs, its second glyphs, each in the order of their names, and the advance it changes the first by."""
    kern = _features(font, "GPOS").get("kern", [])
    found = {}
    for place in stated:
        (table,) = _lookup_kind(_lookups(font, "GPOS")[kern[int(place)]])[1]
        assert table.Format == 2, place
        firsts = sorted(table.Coverage.glyphs)
        seconds = sorted(name for name, number in table.ClassDef2.classDefs.items() if number == 1)
        found[place] = [
            firsts,
            seconds,
            table.Class1Record[1 if table.ClassDef1.classDefs else 0].Class2Record[1].Value1.XAdvance,
        ]
    return found


def _pair_formats(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[int]]:
    """By each stated feature of GPOS, the formats of the pair subtables of its lookups, in the order the subtables come in, a format once for each run of subtables of it."""
    found = {}
    for feature in stated:
        formats: list[int] = []
        for at in _features(font, "GPOS").get(feature, []):
            kind, subtables, _extended = _lookup_kind(_lookups(font, "GPOS")[at])
            for table in subtables if kind == 2 else ():
                if not formats or formats[-1] != table.Format:
                    formats.append(table.Format)
        found[feature] = formats
    return found


def _extension(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[bool]]:
    """Whether each lookup of the table, in order, takes extension subtables."""
    return {tag: [_lookup_kind(lookup)[2] for lookup in _lookups(font, tag)] for tag in stated}


def _lookup_flags(font: TTFont, stated: Mapping[str, Any]) -> dict[str, dict[str, int]]:
    """By table, each lookup whose flag is not 0, by its index, with its flag."""
    return {
        tag: {
            str(at): lookup.LookupFlag for at, lookup in enumerate(_lookups(font, tag)) if lookup.LookupFlag
        }
        for tag in stated
    }


def _required(font: TTFont, stated: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """By table, each language system that has a required feature, as `<script>/<language>` (`dflt` for the script's default), with that feature's tag."""
    found = {}
    for tag in stated:
        table = cast(Any, font[tag]).table
        records = table.FeatureList.FeatureRecord
        systems: dict[str, str] = {}
        for script in table.ScriptList.ScriptRecord:
            languages = [("dflt", script.Script.DefaultLangSys)] + [
                (record.LangSysTag, record.LangSys) for record in script.Script.LangSysRecord
            ]
            for language, system in languages:
                if system is not None and system.ReqFeatureIndex != 0xFFFF:
                    systems[f"{script.ScriptTag}/{language}"] = records[system.ReqFeatureIndex].FeatureTag
        found[tag] = systems
    return found


def _device(device: Any) -> list[Any] | None:
    return None if device is None else [device.StartSize, device.EndSize, list(device.DeltaValue)]


def _base_anchors(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[list[Any]]]:
    """By base glyph, its anchors in each mark-to-base subtable that covers it, in the order of the lookups and of the mark classes: `[1, x, y]`, `[2, x, y, point]` or `[3, x, y, x device, y device]`, a device as `[first size, last size, deltas]`."""
    found: dict[str, list[list[Any]]] = {name: [] for name in stated}
    for lookup in _lookups(font, "GPOS"):
        kind, subtables, _extended = _lookup_kind(lookup)
        for table in subtables if kind == 4 else ():
            for name in stated:
                if name not in table.BaseCoverage.glyphs:
                    continue
                record = table.BaseArray.BaseRecord[table.BaseCoverage.glyphs.index(name)]
                for anchor in record.BaseAnchor:
                    if anchor is None:
                        continue
                    held = [anchor.Format, anchor.XCoordinate, anchor.YCoordinate]
                    if anchor.Format == 2:
                        held.append(anchor.AnchorPoint)
                    if anchor.Format == 3:
                        held += [_device(anchor.XDeviceTable), _device(anchor.YDeviceTable)]
                    found[name].append(held)
    return found


def _lookup_types(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[Any]]:
    """By table, the type of each of its lookups in order, a lookup of extension subtables as `[<its type>, <the type it extends>]`; a table the font lacks has none."""
    found: dict[str, list[Any]] = {}
    for tag in stated:
        found[tag] = []
        for lookup in _lookups(font, tag):
            kind, _subtables, extended = _lookup_kind(lookup)
            found[tag].append([lookup.LookupType, kind] if extended else kind)
    return found


def _subtable_counts(font: TTFont, stated: Mapping[str, Any]) -> dict[str, list[int]]:
    """By table, how many subtables each of its lookups holds, in order."""
    return {tag: [len(lookup.SubTable) for lookup in _lookups(font, tag)] for tag in stated}


def _table_features(font: TTFont, stated: Mapping[str, Any]) -> dict[str, dict[str, list[int]]]:
    """By table, the whole of its feature list: each feature tag with the indices of the lookups it applies. Two records of one tag apply the same lookups."""
    found = {}
    for tag in stated:
        found[tag] = {}
        if tag in font:
            for record in cast(Any, font[tag]).table.FeatureList.FeatureRecord:
                indices = list(record.Feature.LookupListIndex)
                assert found[tag].setdefault(record.FeatureTag, indices) == indices, record.FeatureTag
    return found


def _classes(font: TTFont, stated: Mapping[str, int]) -> dict[str, int]:
    """The GDEF glyph class of each named glyph, 0 for one GDEF leaves unclassed."""
    table = cast(Any, font["GDEF"]).table if "GDEF" in font else None
    classes = {} if table is None or table.GlyphClassDef is None else table.GlyphClassDef.classDefs
    return {name: classes.get(name, 0) for name in stated}


def _pair(font: TTFont, feature: str, first: str, second: str) -> str:
    """The value record of `first` in the first pair subtable of `feature` that holds the pair, as `<field>=<value>` joined by spaces, empty for a record of no field, or `none` where no subtable holds it. A subtable of glyph pairs holds the pairs it lists, one of class pairs every pair whose first glyph it covers."""
    for at in _features(font, "GPOS").get(feature, []):
        kind, subtables, _extended = _lookup_kind(_lookups(font, "GPOS")[at])
        for table in subtables if kind == 2 else ():
            if first not in table.Coverage.glyphs:
                continue
            if table.Format == 1:
                pairs = table.PairSet[table.Coverage.glyphs.index(first)].PairValueRecord
                held = next((pair.Value1 for pair in pairs if pair.SecondGlyph == second), False)
                if held is False:
                    continue
            else:
                row = table.Class1Record[table.ClassDef1.classDefs.get(first, 0)]
                held = row.Class2Record[table.ClassDef2.classDefs.get(second, 0)].Value1
            return " ".join([] if held is None else [f"{name}={value}" for name, value in vars(held).items()])
    return "none"


def _pairs(font: TTFont, stated: Mapping[str, Mapping[str, str]]) -> dict[str, dict[str, str]]:
    """By feature tag of GPOS, pairs of glyph names, `<first> <second>`, each with what `_pair` reads of it."""
    return {
        feature: {text: _pair(font, feature, *text.split()) for text in pairs}
        for feature, pairs in stated.items()
    }


def _longer(font: TTFont, _stated: Any) -> list[str]:
    """The tables past what a 16-bit offset reaches."""
    reader = cast(Any, font.reader)
    return sorted(tag for tag in reader.keys() if reader.tables[tag].length > REACH)


def shaped(path: Path, font: TTFont, text: str, features: Mapping[str, bool]) -> list[str]:
    """`text`, glyph names the cmap maps, shaped by HarfBuzz with `features`, as `shapes` states it."""
    import uharfbuzz as hb

    codes = {name: code for code, name in (font.getBestCmap() or {}).items()}
    order = font.getGlyphOrder()
    metrics = cast(Any, font["hmtx"])
    buffer = hb.Buffer()
    buffer.add_str("".join(chr(codes[name]) for name in text.split()))
    buffer.guess_segment_properties()
    hb.shape(hb.Font(hb.Face(hb.Blob.from_file_path(str(path)))), buffer, dict(features))
    out = []
    for info, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
        name = order[info.codepoint]
        moved = {
            "dx": position.x_advance - metrics[name][0],
            "ox": position.x_offset,
            "oy": position.y_offset,
        }
        out.append(" ".join([name, *(f"{key}={value}" for key, value in moved.items() if value)]))
    return out


def _shapes(font: TTFont, stated: list[Mapping[str, Any]], path: Path) -> list[dict[str, Any]]:
    return [
        dict(shape, gives=shaped(path, font, shape["text"], shape.get("features", {}))) for shape in stated
    ]


def _slot(slot: Any, lookups: Mapping[str, Mapping[str, str]]) -> tuple[frozenset[str], str | None]:
    """A slot of a contextual rule of the feature code: its glyphs, and the lookup it applies, the name in it that is a lookup's."""
    names = [slot] if isinstance(slot, str) else list(slot)
    return frozenset(name for name in names if name not in lookups), next(
        (name for name in names if name in lookups), None
    )


def settled(
    glyphs: list[str], rules: list[Mapping[str, Any]], lookups: Mapping[str, Mapping[str, str]]
) -> list[str]:
    """`glyphs` as a lookup of contextual rules of one input glyph applies them, read from the feature code: at each glyph in turn, the first rule whose context the glyphs around it match applies its lookup there, the glyphs before it as substituted already."""
    out = list(glyphs)
    for at in range(len(out)):
        for rule in rules:
            before = [_slot(slot, lookups)[0] for slot in rule["before"]]
            ((inputs, lookup),) = [_slot(slot, lookups) for slot in rule["at"]]
            after = [_slot(slot, lookups)[0] for slot in rule["after"]]
            if at < len(before) or at + len(after) >= len(out):
                continue
            seen = out[at - len(before) : at] + out[at : at + 1 + len(after)]
            if all(glyph in allowed for glyph, allowed in zip(seen, [*before, inputs, *after], strict=True)):
                out[at] = lookups[lookup].get(out[at], out[at]) if lookup else out[at]
                break
    return out


def _rules_apply(font: TTFont, stated: Mapping[str, Any], path: Path) -> Any:
    """Whether every text of `alphabet`, up to `longest` glyphs, shapes in HarfBuzz as the feature code `code` beside the font says its lookup `lookup` substitutes it (`settled`): the stated fact where every text does, and the first that does not where one does not."""
    code = json.loads((path.parent / stated["code"]).read_text(encoding="utf-8"))
    lookups = {
        statement["lookup"]: {rule["sub"][0]: rule["by"] for rule in statement["statements"]}
        for statement in code
        if "lookup" in statement and all("sub" in rule for rule in statement["statements"])
    }
    (rules,) = [statement["statements"] for statement in code if statement.get("lookup") == stated["lookup"]]
    rules = [rule for rule in rules if rule != "subtable"]
    for length in range(1, stated["longest"] + 1):
        for text in itertools.product(stated["alphabet"], repeat=length):
            want = settled(list(text), rules, lookups)
            got = [held.split(" ")[0] for held in shaped(path, font, " ".join(text), {})]
            if got != want:
                return {"text": " ".join(text), "the rules give": want, "HarfBuzz gives": got}
    return dict(stated)


FACTS: dict[str, Callable[..., Any]] = {
    "tags": lambda font, _stated: sorted(set(font.keys()) - {"GlyphOrder"}),
    "glyphs": lambda font, _stated: len(font.getGlyphOrder()),
    "glyph_order": lambda font, _stated: font.getGlyphOrder(),
    "cmap": _cmap,
    "sequences": _sequences,
    "fields": _fields,
    "names": _names,
    "advances": _advances,
    "bounds": _bounds,
    "features": _feature_tags,
    "lookups_of": _lookups_of,
    "feature_lookups": _feature_lookups,
    "contexts": _contexts,
    "lookup_count": _lookup_count,
    "lookup_types": _lookup_types,
    "subtables": _subtable_counts,
    "table_features": _table_features,
    "classes": _classes,
    "pairs": _pairs,
    "kern_classes": _kern_classes,
    "pair_formats": _pair_formats,
    "extension": _extension,
    "lookup_flags": _lookup_flags,
    "required": _required,
    "base_anchors": _base_anchors,
    "longer_than_64k": _longer,
    "shapes": _shapes,
    "rules_apply": _rules_apply,
}


# The facts that read the font through HarfBuzz too, from its path.
WITH_PATH = frozenset({"shapes", "rules_apply"})


def read_facts(path: Path, stated: Mapping[str, Any]) -> dict[str, Any]:
    """What the font at `path` holds of each fact `stated` names, in the form it is stated in. Every layout table is decompiled whole first, so a table whose offsets fontTools cannot follow fails here."""
    with TTFont(path, lazy=False) as font:
        for tag in (*LAYOUT, "GDEF"):
            if tag in font:
                cast(Any, font[tag]).table.ensureDecompiled(recurse=True)
        return {
            fact: FACTS[fact](font, held, path) if fact in WITH_PATH else FACTS[fact](font, held)
            for fact, held in stated.items()
        }


# What a kern recompile keeps of a font and what it replaces.

# Where `head` holds its checksum adjustment and `OS/2` its `usMaxContext`, which a recompile writes anew.
HEAD_CHECKSUM = slice(8, 12)
OS2_CONTEXT = slice(94, 96)


def _xml(part: Any, font: TTFont) -> str:
    return "\n".join(getXML(part.toXML, font))


def _cut(gpos: Any) -> int:
    """The index of the first rune kern lookup: the one after the last that the `curs` feature names."""
    return 1 + max(
        index
        for record in gpos.FeatureList.FeatureRecord
        if record.FeatureTag == "curs"
        for index in record.Feature.LookupListIndex
    )


def _kern_lookups(font: TTFont) -> tuple[list[str], list[int]]:
    """The rune kern lookups of a font's GPOS, each as fontTools writes it in XML with every lookup index in it counted from the first of them, and the lookups of them that the `kern` feature names, counted so too, which every `kern` record names after its other lookups."""
    gpos = cast(Any, font["GPOS"]).table
    cut = _cut(gpos)
    lookups = [
        re.sub(
            r'<LookupListIndex value="(\d+)"/>',
            lambda found: f'<LookupListIndex value="{int(found[1]) - cut}"/>',
            _xml(lookup, font),
        )
        for lookup in gpos.LookupList.Lookup[cut:]
    ]
    named = [
        [index - cut for index in record.Feature.LookupListIndex if index >= cut]
        for record in gpos.FeatureList.FeatureRecord
        if record.FeatureTag == "kern"
    ]
    assert named and all(roots == named[0] for roots in named), named
    return lookups, named[0]


def _table_bytes(font: TTFont, tag: str) -> bytes:
    data = bytearray(cast(Any, font.reader)[tag])
    if tag == "head":
        data[HEAD_CHECKSUM] = bytes(4)
    if tag == "OS/2":
        data[OS2_CONTEXT] = bytes(2)
    return bytes(data)


def spliced(out: Path, source: Path, kern: bytes | None) -> None:
    """Holds the font `out` to what a kern recompile of `source` with the rune kern lookups of the font `kern` (none where it is None) makes, as fontTools reads both: every table but GPOS has the source's bytes, but for the checksum adjustment of `head` and `usMaxContext`, which is what fontTools reckons of the font's layout tables; the GPOS lookups before the cut, the script list and every feature but `kern` read as the source's; the lookups after the cut read as the rune kern lookups of `kern`, moved past the kept ones; and each `kern` record names the source record's lookups before the cut and then the rune kern lookups that the `kern` feature of `kern` names."""
    with TTFont(out, lazy=False) as made, TTFont(source, lazy=False) as was:
        assert sorted(cast(Any, made.reader).keys()) == sorted(cast(Any, was.reader).keys())
        for tag in cast(Any, was.reader).keys():
            if tag != "GPOS":
                assert _table_bytes(made, tag) == _table_bytes(was, tag), tag
        assert cast(Any, made["OS/2"]).usMaxContext == maxCtxFont(made)
        new, old = cast(Any, made["GPOS"]).table, cast(Any, was["GPOS"]).table
        cut = _cut(old)
        assert [_xml(lookup, made) for lookup in new.LookupList.Lookup[:cut]] == [
            _xml(lookup, was) for lookup in old.LookupList.Lookup[:cut]
        ]
        assert _xml(new.ScriptList, made) == _xml(old.ScriptList, was)
        if kern is None:
            lookups, roots = [], []
        else:
            with TTFont(io.BytesIO(kern), lazy=False) as whole:
                lookups, roots = _kern_lookups(whole)
        assert _kern_lookups(made)[0] == lookups and len(new.LookupList.Lookup) == cut + len(lookups)
        records = list(zip(new.FeatureList.FeatureRecord, old.FeatureList.FeatureRecord, strict=True))
        assert any(old_record.FeatureTag == "kern" for _new, old_record in records)
        for new_record, old_record in records:
            assert new_record.FeatureTag == old_record.FeatureTag
            if old_record.FeatureTag != "kern":
                assert _xml(new_record, made) == _xml(old_record, was), old_record.FeatureTag
                continue
            kept = [index for index in old_record.Feature.LookupListIndex if index < cut]
            assert list(new_record.Feature.LookupListIndex) == kept + [root + cut for root in roots]


def _directory(path: Path) -> tuple[int, list[list[Any]]]:
    """The font's glyph count, and its table directory as `[tag, length]` pairs in the order the tables come in the file, as the answer states them."""
    with TTFont(path) as font:
        tables = cast(Any, font.reader).tables
        entries = sorted(tables.items(), key=lambda item: item[1].offset)
        return len(font.getGlyphOrder()), [[tag, entry.length] for tag, entry in entries]


def check(run: program_runs.ProgramRun, at: Path, done: Any, laid: frozenset[str], root: str) -> None:
    expect = run.expect
    said = done.stderr.decode()
    assert done.returncode == expect["status"], said
    written = sorted(
        name
        for path in at.rglob("*")
        if path.is_file() and (name := path.relative_to(at).as_posix()) not in laid
    )
    if "refused" in expect:
        assert done.returncode == 1 and done.stdout == b""
        assert said.startswith("ams: ") and said.count("\n") == 1, said
        assert expect["refused"] in said, said
        assert written == []
        return
    assert done.returncode == 0
    assert written == sorted(expect.get("wrote", ()))
    answer = json.loads(done.stdout)
    assert done.stdout.decode().count("\n") == 1 and answer["format"] == "ams-compile/1"
    named = [Path(font["path"]) for font in answer["fonts"]]
    assert all(path.parent == at for path in named), answer
    assert {path.name for path in named} >= {name for name in written if name.endswith(".otf")}
    for font in answer["fonts"]:
        path = Path(font["path"])
        assert font["bytes"] == path.stat().st_size, font["path"]
        assert (font["glyphs"], font["tables"]) == _directory(path), font["path"]
    for phrase in expect.get("printed", ()):
        assert phrase.replace(program_runs.AT, str(at)) in done.stdout.decode()
    for file, other in expect.get("same", {}).items():
        assert (at / file).read_bytes() == _made(run, root, other), f"{file} is not {other}"
    for file, kept in expect.get("spliced", {}).items():
        kern = None if kept["kern"] is None else _made(run, root, kept["kern"])
        spliced(at / file, at / kept["source"], kern)
    if "reading" in expect:
        assert make_compile_readings.CASES[expect["reading"]] == (
            run.case.rpartition("/")[2],
            run.name.rpartition("/")[2],
        )
    for file, stated in expect.get("tables", {}).items():
        assert read_facts(at / file, stated) == dict(stated), file


@pytest.mark.parametrize("name", RUNS)
def test_a_run_does_what_it_is_for(name, root):
    run = RUNS[name]
    assert {"status"} <= set(run.expect) and ("refused" in run.expect) == (run.expect["status"] != 0), name
    at, done, laid = _ran(name, root)
    check(run, at, done, laid, root)


def test_every_case_of_the_readings_is_a_run_that_names_it():
    named = {
        run.expect["reading"]: (run.case.rpartition("/")[2], run.name.rpartition("/")[2])
        for run in RUNS.values()
        if "reading" in run.expect
    }
    assert named == make_compile_readings.CASES
