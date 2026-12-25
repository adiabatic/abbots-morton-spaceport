"""Build the nested-lookup kit: the fonts, texts and script that ask a Windows shaper whether it gives a nested chained-context lookup the glyphs outside its outer rule's input, and whether it shapes the built font as HarfBuzz does. The settlement dispatch (`engine/build-blood/pack_gsub.blood`) depends on the first, and the OpenType specification does not require it. HarfBuzz, CoreText, DirectWrite and Uniscribe do it, by the runs of this kit that issue #639 records, and no other shaper has been asked. The fleet has no Windows machine, so the kit goes to someone who has one: it needs PowerShell and HarfBuzz's `hb-shape.exe` there, whose `directwrite` and `uniscribe` shapers hand the text to those engines, and its script writes a `results.txt` to send back.

`write_kit` writes the kit directory and `zip_kit` the archive beside it. The directory holds:

- `windows_check.ps1` and `README.txt`, copies of `nested_lookup_kit.ps1` and `nested_lookup_kit_readme.txt` beside this module. The README is the kit's own account of what it holds and how to read the output.
- `cases/fonts/`, one small font a case of `cases`, and `cases/cases.tsv`, one row a test: the font's name, the case's group, the text in the cases' letters, its code points as `hb-shape --unicodes` takes them, and the glyph names HarfBuzz gives, joined with `|`, or `-` where no single answer is right.
- `real/NestedLookupKit.otf`, the built font under names of its own (`copy_renamed`), so that no shaper draws from an installed copy of the font; `real/source.txt`, which says what build it is a copy of; `real/texts.txt`, seeded random texts of one to `MAX_SYMBOLS` symbols over the build's alphabet (`engine.pipeline.alphabet.ALPHABET`), ZWNJ included, one a line; and `real/features.tsv`, one feature setting a line (`feature_settings`).

The script's part 1 shapes every row of `cases.tsv` with each shaper and compares the names with the row's. Every case font has one `calt` lookup, the outer lookup, whose rule for `a` calls a nested chained-context lookup at the input, and whose rule for `p` calls one that substitutes `p.set`, so that a later backtrack reads a glyph substituted earlier in the same pass. A nested lookup's rules are tried in order: the context rule under test, which gives `a.hit`; where the case tests backtrack, the same rule over the raw `p`, which gives `a.raw`; and a rule with no context, which gives `a.fb`. So `a.hit` says the nested lookup read the context, `a.fb` that it ran and its context rule failed, `a.raw` that it read a backtrack glyph as it stood before the pass, and an unchanged `a` that the outer rule failed. The groups are lookahead of one to four glyphs past the outer input, backtrack, the outer lookup in chained-context formats 1 and 3 (the other cases use format 2), Extension on the outer lookup, the nested one or both, nesting two and three levels deep, where the first nested lookup's rule with no context gives `a.fb1`, and controls: the same contexts with no nesting, and ZWNJ rows with no expectation, because shapers differ on whether a context slot skips a ZWNJ. `engine/test_nested_lookup_kit.py` holds every expectation to HarfBuzz and checks that each nesting case gives another name with its nested lookups' context rules removed, which is what a shaper that kept the context from a nested lookup would give.

Part 2 shapes the built font over the texts in each feature setting and counts, for each shaper, the texts whose glyph names are the ones HarfBuzz's own shaper (`ot`) gives, printing the first text that differs. Part 1 is what says whether a difference comes from nesting. DirectWrite applies only the features it is handed once it is handed any, so each setting that asks for a stylistic set names beside it the features a shaper applies unasked (`standing_features`: `calt`, which holds the rules under test, and `ccmp`); a stylistic set asked for alone shapes without `calt`, and its count, near zero, says only that the rules did not run. Uniscribe differs from HarfBuzz on some texts for reasons unrelated to nesting (issue #644), so its part-2 counts fall short.

The tool reads the font and builds nothing: it copies the font as it stands, and does not check that the build is current. A kit is the same bytes for the same font, text count and seed.

Run as: uv run python -m engine.tools.nested_lookup_kit [--font FONT] [--out DIR] [--texts N] [--seed N]. It writes `tmp/nested-lookup-kit/` and `tmp/nested-lookup-kit.zip` from the build's `Senior-Regular.otf` unless told otherwise, and replaces a kit already at `--out`.
"""

from __future__ import annotations

import argparse
import random
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fontTools.fontBuilder import FontBuilder
from fontTools.otlLib.builder import buildCoverage
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables import otTables

from engine.pipeline.alphabet import ALPHABET
from engine.pipeline.coretext_smoke import DEFAULT_FONT, FEATURE_CONFIGURATIONS
from engine.pipeline.fingerprint import file_sha256

# otTables makes its table classes from its data when it is imported, so a type checker sees none of them.
ot: Any = otTables

TOOLS_DIR = Path(__file__).resolve().parent
ROOT = TOOLS_DIR.parents[1]
DEFAULT_OUT = ROOT / "tmp" / "nested-lookup-kit"
SCRIPT_SOURCE = TOOLS_DIR / "nested_lookup_kit.ps1"
README_SOURCE = TOOLS_DIR / "nested_lookup_kit_readme.txt"

# The kit's files, relative to its directory. `windows_check.ps1` reads the data files by these names and the README lists them; `engine/test_nested_lookup_kit.py` holds both to this list.
SCRIPT_NAME = "windows_check.ps1"
README_NAME = "README.txt"
CASE_FONTS_DIR = "cases/fonts"
CASES_FILE = "cases/cases.tsv"
REAL_FONT = "real/NestedLookupKit.otf"
SOURCE_FILE = "real/source.txt"
TEXTS_FILE = "real/texts.txt"
FEATURES_FILE = "real/features.tsv"

# The family the copied font is renamed to. No released font has it, so a shaper that resolves a font by name finds only the kit's file.
KIT_FAMILY = "NestedLookupKit"
DEFAULT_TEXTS = 3000
DEFAULT_SEED = 3
MAX_SYMBOLS = 7
# What `cases.tsv` and `features.tsv` write where a row has no expected names or asks for no feature.
NONE = "-"

LETTERS = {"a": 0xE000, "b": 0xE001, "c": 0xE002, "d": 0xE003, "e": 0xE004, "p": 0xE005, "x": 0xE006}
ZWNJ = 0x200C
# A text's tokens, as `cases.tsv` writes them, to their code points.
TOKENS = {**LETTERS, "zwnj": ZWNJ}
# Each glyph's advance, in glyph order. The advances differ so that a shaper's widths tell the outcomes apart where its glyph names cannot be read.
ADVANCES = {
    ".notdef": 500,
    "space": 300,
    "a": 500,
    "b": 510,
    "c": 520,
    "d": 530,
    "e": 540,
    "p": 550,
    "x": 560,
    "a.hit": 900,
    "a.fb": 700,
    "a.fb1": 650,
    "a.raw": 300,
    "p.set": 600,
    "uni200C": 0,
}
GLYPH_ORDER = list(ADVANCES)
INKLESS = ("space", "uni200C")

# The LookupList of every case font starts with the outer lookup, the single substitutions the rules call and the nested lookup that substitutes `p.set`, at these indices. A case's own nested lookups follow from `FIRST_NESTED`.
OUTER = 0
S_HIT, S_FB, S_FB1, S_RAW, S_PSET = 1, 2, 3, 4, 5
NESTED_P = 6
FIRST_NESTED = 7
SINGLE = {
    S_HIT: ("a", "a.hit"),
    S_FB: ("a", "a.fb"),
    S_FB1: ("a", "a.fb1"),
    S_RAW: ("a", "a.raw"),
    S_PSET: ("p", "p.set"),
}
# The lookahead the context rules read, nearest the input first.
LOOKAHEAD = ("b", "c", "d", "e")


class KitError(RuntimeError):
    """The kit could not be written: the font is missing, or the output directory holds something that is not a kit."""


@dataclass(frozen=True)
class Rule:
    """One chained-context rule with a one-glyph input: its backtrack, nearest the input first, its input glyph, its lookahead, and the lookup it applies at the input."""

    backtrack: tuple[str, ...]
    input: str
    lookahead: tuple[str, ...]
    lookup: int


@dataclass(frozen=True)
class ChainLookup:
    """A chained-context lookup: the format its subtables take, its rules in the order a shaper tries them, and whether its subtables are wrapped in Extension."""

    format: int
    rules: tuple[Rule, ...]
    extension: bool = False


@dataclass(frozen=True)
class Case:
    """One case font: its name, its group, its outer lookup, its nested lookups in LookupList order from `FIRST_NESTED`, and its tests, each a text in `TOKENS` and the glyph names HarfBuzz gives it, or None where no single answer is right."""

    name: str
    group: str
    outer: ChainLookup
    nested: tuple[ChainLookup, ...]
    tests: tuple[tuple[str, tuple[str, ...] | None], ...]


def expected(text: str, a_out: str) -> tuple[str, ...]:
    """Return the glyph names of `text` once `a` has become `a_out`: every `p` is `p.set`, and every other token is its own glyph."""
    renamed = {"a": a_out, "p": "p.set", "zwnj": "uni200C"}
    return tuple(renamed.get(token, token) for token in text.split())


def _case(
    name: str,
    group: str,
    outer: ChainLookup,
    nested: tuple[ChainLookup, ...],
    tests: Iterable[tuple[str, str | None]],
) -> Case:
    """Return the case whose tests are `tests`, each a text and what its `a` becomes, or None for a text with no expectation."""
    return Case(
        name,
        group,
        outer,
        nested,
        tuple((text, None if a_out is None else expected(text, a_out)) for text, a_out in tests),
    )


def _outer_rules(lookahead: Sequence[str], nested: int) -> tuple[Rule, ...]:
    """The outer lookup's two rules: `a` before `lookahead` calls the lookup at `nested`, and `p` calls the lookup that substitutes `p.set`."""
    return (Rule((), "a", tuple(lookahead), nested), Rule((), "p", (), NESTED_P))


def _context_rules(lookahead: Sequence[str]) -> tuple[Rule, ...]:
    """A nested lookup's rules where the case tests backtrack: `a` after the substituted `p.set` gives `a.hit`, `a` after the raw `p` gives `a.raw`, and `a` in any other context gives `a.fb`."""
    return (
        Rule(("p.set",), "a", tuple(lookahead), S_HIT),
        Rule(("p",), "a", tuple(lookahead), S_RAW),
        Rule((), "a", (), S_FB),
    )


def cases() -> list[Case]:
    """Return every case, in the order `cases.tsv` lists them. The module docstring says what the groups ask."""
    out: list[Case] = []
    first = FIRST_NESTED
    full = "a " + " ".join(LOOKAHEAD)
    # Lookahead past the outer input: each nested format, each lookahead length, and the outer rule with and without a lookahead slot of its own.
    for nested_format in (1, 2, 3):
        for length in (1, 2, 3, 4):
            for outer_lookahead in (0, 1):
                nested = ChainLookup(
                    nested_format, (Rule((), "a", LOOKAHEAD[:length], S_HIT), Rule((), "a", (), S_FB))
                )
                outer = ChainLookup(2, _outer_rules(LOOKAHEAD[:outer_lookahead], first))
                # A text that breaks the first lookahead slot also fails an outer rule that reads that slot.
                miss = "a" if outer_lookahead and length == 1 else "a.fb"
                broken: list[str] = list(LOOKAHEAD)
                broken[length - 1] = "x"
                tests = (
                    (full, "a.hit"),
                    (f"p {full}", "a.hit"),
                    ("a " + " ".join(broken), miss),
                    (" ".join(("a", *LOOKAHEAD[: length - 1])), miss),
                )
                name = f"la_n{nested_format}_L{length}_o{outer_lookahead}"
                out.append(_case(name, "lookahead", outer, (nested,), tests))
    # Backtrack that reads a glyph substituted earlier in the same pass.
    for nested_format in (1, 2, 3):
        for outer_lookahead in (0, 1):
            nested = ChainLookup(nested_format, _context_rules(("b",)))
            outer = ChainLookup(2, _outer_rules(LOOKAHEAD[:outer_lookahead], first))
            tests = (
                ("p a b c", "a.hit"),
                ("a b c", "a.fb"),
                ("x a b c", "a.fb"),
                ("p a c", "a" if outer_lookahead else "a.fb"),
            )
            out.append(_case(f"bk_n{nested_format}_o{outer_lookahead}", "backtrack", outer, (nested,), tests))
    # The outer lookup in formats 1 and 3.
    for outer_format in (1, 3):
        nested = ChainLookup(2, _context_rules(LOOKAHEAD))
        outer = ChainLookup(outer_format, _outer_rules(("b",), first))
        tests = (
            ("p a b c d e", "a.hit"),
            ("p a b c d x", "a.fb"),
            ("a b c d e", "a.fb"),
            ("p a x c d e", "a"),
        )
        out.append(_case(f"outer_f{outer_format}_n2_bkL4", "outer format", outer, (nested,), tests))
    # Extension on the nested lookup, the outer one, and both.
    for outer_extension, nested_extension in ((False, True), (True, False), (True, True)):
        for nested_format in (1, 2, 3):
            nested = ChainLookup(nested_format, _context_rules(LOOKAHEAD), extension=nested_extension)
            outer = ChainLookup(2, _outer_rules(("b",), first), extension=outer_extension)
            name = f"ext_o{int(outer_extension)}_n{int(nested_extension)}_n{nested_format}_bkL4"
            tests = (("p a b c d e", "a.hit"), ("p a b c d x", "a.fb"), ("a b c d e", "a.fb"))
            out.append(_case(name, "extension", outer, (nested,), tests))
    # Nesting two and three levels deep: the outer lookup calls a format-2 lookup, which calls a format-3 one, which at three levels calls a format-1 one.
    for depth in (2, 3):
        for extension in (False, True):
            first_level = ChainLookup(
                2, (Rule((), "a", ("b", "c"), first + 1), Rule((), "a", (), S_FB1)), extension=extension
            )
            deepest = (Rule(("p.set",), "a", LOOKAHEAD, S_HIT), Rule((), "a", (), S_FB))
            if depth == 2:
                chains = (first_level, ChainLookup(3, deepest, extension=extension))
            else:
                second_level = ChainLookup(
                    3,
                    (Rule((), "a", ("b", "c", "d"), first + 2), Rule((), "a", (), S_FB)),
                    extension=extension,
                )
                chains = (first_level, second_level, ChainLookup(1, deepest, extension=extension))
            outer = ChainLookup(2, _outer_rules(("b",), first), extension=extension)
            tests = (
                ("p a b c d e", "a.hit"),
                ("p a b c d x", "a.fb"),
                ("p a b x d e", "a.fb1"),
                ("a b c d e", "a.fb"),
            )
            out.append(_case(f"depth{depth}_ext{int(extension)}", "depth", outer, chains, tests))
    # Controls: the context rules in the outer lookup itself, with no nesting, and ZWNJ inside the context with and without nesting.
    direct = ChainLookup(2, (*_context_rules(LOOKAHEAD), Rule((), "p", (), NESTED_P)))
    tests = (
        ("p a b c d e", "a.hit"),
        ("p a b c d x", "a.fb"),
        ("a b c d e", "a.fb"),
        ("p a zwnj b c d e", None),
        ("p zwnj a b c d e", None),
    )
    out.append(_case("direct_bkL4", "control", direct, (), tests))
    nested = ChainLookup(2, _context_rules(LOOKAHEAD))
    tests = (
        ("p a b c d e", "a.hit"),
        ("p a zwnj b c d e", None),
        ("p zwnj a b c d e", None),
        ("p a b zwnj c d e", None),
    )
    out.append(_case("zwnj_n2_bkL4", "control", ChainLookup(2, _outer_rules((), first)), (nested,), tests))
    return out


def case_rows(case: Case) -> list[tuple[str, str, str, str, str]]:
    """Return the case's rows of `cases.tsv`: its name, its group, a test's text, the text's code points as `hb-shape --unicodes` takes them, and the expected glyph names joined with `|`, or `NONE`."""
    return [
        (
            case.name,
            case.group,
            text,
            ",".join(f"U+{TOKENS[token]:04X}" for token in text.split()),
            "|".join(names) if names is not None else NONE,
        )
        for text, names in case.tests
    ]


def _record(lookup: int) -> Any:
    record = ot.SubstLookupRecord()
    record.SequenceIndex = 0
    record.LookupListIndex = lookup
    return record


def _class_def(glyphs: Iterable[str]) -> tuple[Any, dict[str, int]]:
    """Return a ClassDef that gives each of `glyphs` a class of its own, from 1 in the order they first appear, beside the classes."""
    classes = {glyph: index for index, glyph in enumerate(dict.fromkeys(glyphs), start=1)}
    class_def = ot.ClassDef()
    class_def.classDefs = dict(classes)
    return class_def, classes


def _subtables(chain: ChainLookup, glyph_ids: dict[str, int]) -> list[Any]:
    """Return the chain's rules as chained-context subtables of its format: one format-3 subtable a rule, or one format-1 or format-2 subtable that holds each input glyph's rules in the chain's order."""
    rules = chain.rules
    if chain.format == 3:
        out = []
        for rule in rules:
            subtable = ot.ChainContextSubst()
            subtable.Format = 3
            subtable.BacktrackGlyphCount = len(rule.backtrack)
            subtable.BacktrackCoverage = [buildCoverage([glyph], glyph_ids) for glyph in rule.backtrack]
            subtable.InputGlyphCount = 1
            subtable.InputCoverage = [buildCoverage([rule.input], glyph_ids)]
            subtable.LookAheadGlyphCount = len(rule.lookahead)
            subtable.LookAheadCoverage = [buildCoverage([glyph], glyph_ids) for glyph in rule.lookahead]
            subtable.SubstCount = 1
            subtable.SubstLookupRecord = [_record(rule.lookup)]
            out.append(subtable)
        return out
    inputs = sorted(dict.fromkeys(rule.input for rule in rules), key=glyph_ids.__getitem__)
    subtable = ot.ChainContextSubst()
    subtable.Format = chain.format
    subtable.Coverage = buildCoverage(inputs, glyph_ids)
    if chain.format == 1:
        rule_sets = []
        for glyph in inputs:
            rule_set = ot.ChainSubRuleSet()
            rule_set.ChainSubRule = []
            for rule in (rule for rule in rules if rule.input == glyph):
                sub_rule = ot.ChainSubRule()
                sub_rule.BacktrackGlyphCount = len(rule.backtrack)
                sub_rule.Backtrack = list(rule.backtrack)
                sub_rule.InputGlyphCount = 1
                sub_rule.Input = []
                sub_rule.LookAheadGlyphCount = len(rule.lookahead)
                sub_rule.LookAhead = list(rule.lookahead)
                sub_rule.SubstCount = 1
                sub_rule.SubstLookupRecord = [_record(rule.lookup)]
                rule_set.ChainSubRule.append(sub_rule)
            rule_set.ChainSubRuleCount = len(rule_set.ChainSubRule)
            rule_sets.append(rule_set)
        subtable.ChainSubRuleSet = rule_sets
        subtable.ChainSubRuleSetCount = len(rule_sets)
        return [subtable]
    if chain.format != 2:
        raise ValueError(f"no chained-context format {chain.format}")
    backtrack_def, backtrack_classes = _class_def(glyph for rule in rules for glyph in rule.backtrack)
    lookahead_def, lookahead_classes = _class_def(glyph for rule in rules for glyph in rule.lookahead)
    input_def, _ = _class_def(inputs)
    subtable.BacktrackClassDef = backtrack_def
    subtable.InputClassDef = input_def
    subtable.LookAheadClassDef = lookahead_def
    # Class 0, the glyphs outside the ClassDef, has no rules.
    class_sets: list[Any] = [None]
    for glyph in inputs:
        class_set = ot.ChainSubClassSet()
        class_set.ChainSubClassRule = []
        for rule in (rule for rule in rules if rule.input == glyph):
            class_rule = ot.ChainSubClassRule()
            class_rule.BacktrackGlyphCount = len(rule.backtrack)
            class_rule.Backtrack = [backtrack_classes[glyph] for glyph in rule.backtrack]
            class_rule.InputGlyphCount = 1
            class_rule.Input = []
            class_rule.LookAheadGlyphCount = len(rule.lookahead)
            class_rule.LookAhead = [lookahead_classes[glyph] for glyph in rule.lookahead]
            class_rule.SubstCount = 1
            class_rule.SubstLookupRecord = [_record(rule.lookup)]
            class_set.ChainSubClassRule.append(class_rule)
        class_set.ChainSubClassRuleCount = len(class_set.ChainSubClassRule)
        class_sets.append(class_set)
    subtable.ChainSubClassSet = class_sets
    subtable.ChainSubClassSetCount = len(class_sets)
    return [subtable]


def _lookup(lookup_type: int, subtables: list[Any], extension: bool = False) -> Any:
    lookup = ot.Lookup()
    lookup.LookupFlag = 0
    lookup.LookupType = lookup_type
    lookup.SubTable = subtables
    if extension:
        lookup.LookupType = 7
        lookup.SubTable = []
        for subtable in subtables:
            wrapper = ot.ExtensionSubst()
            wrapper.Format = 1
            wrapper.ExtensionLookupType = lookup_type
            wrapper.ExtSubTable = subtable
            lookup.SubTable.append(wrapper)
    lookup.SubTableCount = len(lookup.SubTable)
    return lookup


def _chain(chain: ChainLookup, glyph_ids: dict[str, int]) -> Any:
    return _lookup(6, _subtables(chain, glyph_ids), chain.extension)


def _single(source: str, target: str) -> Any:
    subtable = ot.SingleSubst()
    subtable.mapping = {source: target}
    return _lookup(1, [subtable])


def build_gsub(case: Case, glyph_ids: dict[str, int]) -> Any:
    """Return the case's GSUB: the lookups in the order the index constants give, the case's nested lookups after them, and `calt`, registered for `DFLT` and `latn`, holding the outer lookup alone, so that only the outer lookup reaches a nested one."""
    lookups: list[Any] = [None] * FIRST_NESTED
    lookups[OUTER] = _chain(case.outer, glyph_ids)
    for index, (source, target) in SINGLE.items():
        lookups[index] = _single(source, target)
    lookups[NESTED_P] = _chain(ChainLookup(3, (Rule((), "p", (), S_PSET),)), glyph_ids)
    lookups += [_chain(chain, glyph_ids) for chain in case.nested]
    gsub = ot.GSUB()
    gsub.Version = 0x00010000
    gsub.LookupList = ot.LookupList()
    gsub.LookupList.Lookup = lookups
    gsub.LookupList.LookupCount = len(lookups)
    feature = ot.Feature()
    feature.FeatureParams = None
    feature.LookupListIndex = [OUTER]
    feature.LookupCount = 1
    feature_record = ot.FeatureRecord()
    feature_record.FeatureTag = "calt"
    feature_record.Feature = feature
    gsub.FeatureList = ot.FeatureList()
    gsub.FeatureList.FeatureRecord = [feature_record]
    gsub.FeatureList.FeatureCount = 1
    gsub.ScriptList = ot.ScriptList()
    gsub.ScriptList.ScriptRecord = []
    for tag in ("DFLT", "latn"):
        language = ot.LangSys()
        language.LookupOrder = None
        language.ReqFeatureIndex = 0xFFFF
        language.FeatureIndex = [0]
        language.FeatureCount = 1
        script = ot.Script()
        script.DefaultLangSys = language
        script.LangSysRecord = []
        script.LangSysCount = 0
        script_record = ot.ScriptRecord()
        script_record.ScriptTag = tag
        script_record.Script = script
        gsub.ScriptList.ScriptRecord.append(script_record)
    gsub.ScriptList.ScriptCount = len(gsub.ScriptList.ScriptRecord)
    return gsub


def _box(advance: int, height: int):
    """Return a glyph that is one box as wide as its advance, or an empty glyph when `advance` is 0."""
    pen = TTGlyphPen(None)
    if advance:
        pen.moveTo((50, 0))
        pen.lineTo((50, height))
        pen.lineTo((advance - 50, height))
        pen.lineTo((advance - 50, 0))
        pen.closePath()
    return pen.glyph()


def build_case_font(case: Case) -> TTFont:
    """Return the case's font: the glyphs of `ADVANCES`, a cmap from `LETTERS`, the space and ZWNJ, and the case's GSUB. Each glyph is a box of its own height, and the family and PostScript names are the case's own, so no two case fonts share a name. The `head` dates are fixed, so the saved font is the same bytes on every run."""
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(GLYPH_ORDER)
    builder.setupCharacterMap(
        {0x20: "space", ZWNJ: "uni200C", **{cp: glyph for glyph, cp in LETTERS.items()}}
    )
    builder.setupGlyf(
        {
            glyph: _box(0 if glyph in INKLESS else ADVANCES[glyph], 300 + 20 * index)
            for index, glyph in enumerate(GLYPH_ORDER)
        }
    )
    builder.setupHorizontalMetrics(
        {glyph: (advance, 50 if advance else 0) for glyph, advance in ADVANCES.items()}
    )
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    name = f"NT-{case.name}".replace("_", "-")
    builder.setupNameTable(
        {"familyName": name, "styleName": "Regular", "psName": name, "uniqueFontIdentifier": name}
    )
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    font = builder.font
    table = newTable("GSUB")
    glyph_ids = {glyph: index for index, glyph in enumerate(GLYPH_ORDER)}
    table.table = build_gsub(case, glyph_ids)  # pyright: ignore[reportAttributeAccessIssue]
    font["GSUB"] = table
    font.recalcTimestamp = False
    font["head"].created = 0  # pyright: ignore[reportAttributeAccessIssue]
    font["head"].modified = 0  # pyright: ignore[reportAttributeAccessIssue]
    return font


def random_texts(count: int, seed: int, alphabet: Iterable[int] = ALPHABET) -> list[str]:
    """Return `count` texts of one to `MAX_SYMBOLS` symbols drawn evenly from `alphabet`, the same texts for the same seed."""
    symbols = sorted(alphabet)
    rng = random.Random(seed)
    return [
        "".join(chr(rng.choice(symbols)) for _ in range(rng.randint(1, MAX_SYMBOLS))) for _ in range(count)
    ]


def standing_features(font_path: Path) -> tuple[str, ...]:
    """Return the GSUB features of the font that a shaper applies unasked, sorted: its feature tags that no configuration of `coretext_smoke.FEATURE_CONFIGURATIONS` asks for. On the built font they are `calt`, which holds the settlement lookup, and `ccmp`."""
    asked = {tag for _, tags in FEATURE_CONFIGURATIONS for tag in tags}
    with TTFont(str(font_path)) as font:
        records = font["GSUB"].table.FeatureList.FeatureRecord  # pyright: ignore[reportAttributeAccessIssue]
        return tuple(sorted({record.FeatureTag for record in records} - asked))


def feature_settings(standing: Sequence[str]) -> list[tuple[str, str]]:
    """Return the rows of `features.tsv`: for each configuration of `coretext_smoke.FEATURE_CONFIGURATIONS`, the authority on the configurations the font is shaped under across shapers, its label and the value `hb-shape --features` takes. A configuration with no features is `NONE`, which leaves the shaper its defaults. Any other names the `standing` features ahead of its own, because DirectWrite applies only the features it is handed once it is handed any."""
    return [(label, ",".join((*standing, *tags)) if tags else NONE) for label, tags in FEATURE_CONFIGURATIONS]


def source_line(font_path: Path) -> str:
    """Return what `source.txt` says of the font the kit copies: its full name, its version string and the SHA-256 of its file."""
    with TTFont(str(font_path)) as font:
        names: Any = font["name"]
        full, version = names.getDebugName(4), names.getDebugName(5)
    return f"{full}, {version}, sha256 {file_sha256(font_path)}"


def copy_renamed(source: Path, destination: Path) -> None:
    """Write `source` to `destination` under the kit's names: `KIT_FAMILY` as its family, and the family with the font's style as its full, unique and PostScript names, in the `name` table and in a `CFF ` table's own names. A shaper that resolves a font by name then finds only the kit's file, where the build's names are those of an installed copy of the released font. Only `name` and `CFF ` are rewritten, with `head` for its checksum: every other table, GSUB among them, is copied byte for byte."""
    with TTFont(str(source), recalcBBoxes=False, recalcTimestamp=False) as font:
        names: Any = font["name"]
        style = names.getDebugName(2) or "Regular"
        full = f"{KIT_FAMILY} {style}"
        postscript = f"{KIT_FAMILY}-{style.replace(' ', '')}"
        renamed = {1: KIT_FAMILY, 16: KIT_FAMILY, 3: postscript, 4: full, 6: postscript}
        for record in names.names:
            if record.nameID in renamed:
                record.string = renamed[record.nameID]
        if "CFF " in font:
            cff = font["CFF "].cff  # pyright: ignore[reportAttributeAccessIssue]
            cff.fontNames = [postscript]
            top = cff.topDictIndex[0]
            if hasattr(top, "FullName"):
                top.FullName = full
            if hasattr(top, "FamilyName"):
                top.FamilyName = KIT_FAMILY
        font.save(str(destination))


def _write_lines(path: Path, lines: Iterable[str]) -> None:
    """Write `lines` as UTF-8 with no byte-order mark, each ended by a line feed alone: `hb-shape --text-file` shapes a carriage return as part of the text."""
    path.write_bytes("".join(f"{line}\n" for line in lines).encode("utf-8"))


def _refuse_foreign(out_dir: Path) -> None:
    """Raise unless `out_dir` is missing, an empty directory, or a kit, which `write_kit` replaces: anything else there would be deleted."""
    if not out_dir.exists():
        return
    if not out_dir.is_dir() or (any(out_dir.iterdir()) and not (out_dir / SCRIPT_NAME).is_file()):
        raise KitError(f"{out_dir} exists and is not a kit this tool wrote; remove it or name another --out")


def write_kit(
    font_path: Path, out_dir: Path, *, texts: int = DEFAULT_TEXTS, seed: int = DEFAULT_SEED
) -> Path:
    """Write the kit for the font at `font_path` into `out_dir`, replacing a kit already there, and return `out_dir`. The module docstring lists what the directory holds. The kit is written in a temporary directory beside `out_dir` and renamed into place, so a run that fails leaves `out_dir` as it found it."""
    if not font_path.is_file():
        raise KitError(
            f"no font at {font_path}; the kit copies a built font and builds none (uv run python -m engine.pipeline.run_build)"
        )
    _refuse_foreign(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent, prefix=f".{out_dir.name}.") as scratch:
        staged = Path(scratch) / out_dir.name
        (staged / CASE_FONTS_DIR).mkdir(parents=True)
        rows: list[tuple[str, ...]] = []
        for case in cases():
            build_case_font(case).save(str(staged / CASE_FONTS_DIR / f"{case.name}.ttf"))
            rows += case_rows(case)
        _write_lines(staged / CASES_FILE, ("\t".join(row) for row in rows))
        (staged / REAL_FONT).parent.mkdir()
        copy_renamed(font_path, staged / REAL_FONT)
        _write_lines(staged / SOURCE_FILE, [source_line(font_path)])
        _write_lines(staged / TEXTS_FILE, random_texts(texts, seed))
        settings = feature_settings(standing_features(font_path))
        _write_lines(staged / FEATURES_FILE, ("\t".join(row) for row in settings))
        shutil.copyfile(SCRIPT_SOURCE, staged / SCRIPT_NAME)
        shutil.copyfile(README_SOURCE, staged / README_NAME)
        if out_dir.exists():
            shutil.rmtree(out_dir)
        staged.rename(out_dir)
    return out_dir


def zip_kit(kit_dir: Path) -> Path:
    """Write `<kit_dir>.zip` beside the kit, holding the kit's files under the directory's name, and return its path. The entries are sorted and carry the zip format's earliest date, so the archive is the same bytes for the same kit."""
    archive = kit_dir.with_name(f"{kit_dir.name}.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(path for path in kit_dir.rglob("*") if path.is_file()):
            entry = zipfile.ZipInfo(f"{kit_dir.name}/{path.relative_to(kit_dir).as_posix()}")
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            out.writestr(entry, path.read_bytes())
    return archive


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write the kit that asks the Windows shapers whether a nested chained-context lookup reads the glyphs outside its outer rule's input, and a zip of it."
    )
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT, help="the built font the kit copies")
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help="the kit directory; the zip is written beside it"
    )
    parser.add_argument(
        "--texts", type=int, default=DEFAULT_TEXTS, help="how many random texts part 2 shapes"
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="the seed the texts are drawn with")
    args = parser.parse_args(argv)
    try:
        kit = write_kit(args.font, args.out, texts=args.texts, seed=args.seed)
    except KitError as error:
        raise SystemExit(f"nested-lookup kit: {error}") from None
    archive = zip_kit(kit)
    print(f"{kit}: {len(cases())} case fonts, {args.texts} texts, a copy of {source_line(args.font)}")
    print(archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
