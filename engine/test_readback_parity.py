"""Tests that the build crate's read-back (`engine/build-rs/src/readback.rs`, run through `engine/tools/readback_exec.py`) reports what the Python read-back it ports reports, through the parity harness (`engine/tools/readback_parity.py`): `readback_summary.json` byte for byte, the glyph-facts coverage message, and a refusal wherever Python raises. The live build's comparison is the harness's command, which the engine suite does not run (`engine/conftest.py`).

The fonts are compiled from the pipeline's mini fixture as `engine/test_readback.py` compiles them: the dispatched mini font, the alphabet too small to dispatch, and the full font with its Latin features, a variation sequence, kern records and Bold, as `engine/build-rs/tests/fixtures/make_readback_fixtures.py` builds it. Each corruption edits a font or a plan as one of `engine/test_readback.py`'s does.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from engine.pipeline import fixtures, spec_load
from engine.test_readback import (
    UNDISPATCHED_ALPHABET,
    _compiled,
    _differing_neighbors,
    _feature_record,
    _inner,
    _rewrite_whole,
    _settle_buckets,
    _stage_index,
)
from engine.tools import readback_parity

WRITER = (
    Path(__file__).resolve().parents[1]
    / "engine"
    / "build-rs"
    / "tests"
    / "fixtures"
    / "make_readback_fixtures.py"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _compiled(fixtures.mini_spec(), tmp_path_factory.mktemp("parity-mini") / "Mini.otf")


@pytest.fixture(scope="module")
def undispatched(tmp_path_factory):
    spec = spec_load.narrowed(fixtures.mini_spec(), UNDISPATCHED_ALPHABET)
    return _compiled(spec, tmp_path_factory.mktemp("parity-undispatched") / "Undispatched.otf")


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """The full font, Bold beside it, written by the fixture writer's `build_full`, with its plan decoded."""
    from engine.pipeline import emit_exec

    loader = importlib.util.spec_from_file_location("make_readback_fixtures", WRITER)
    assert loader is not None and loader.loader is not None
    writer = importlib.util.module_from_spec(loader)
    sys.modules.setdefault("make_readback_fixtures", writer)
    loader.loader.exec_module(writer)
    directory = tmp_path_factory.mktemp("parity-full")
    held = writer.build_full(directory)
    plan = emit_exec.decode_plan((directory / "plan.json").read_text())
    return directory, plan, held


def _alike(font, plan, cursive, **arguments):
    python, crate, found = readback_parity.compare(font, plan, cursive, **arguments)
    assert found == []
    return python, crate


def _corrupted(built, tmp_path, mutate):
    from fontTools.ttLib import TTFont

    font_path, plan, _cursive, _copies = built
    out = tmp_path / "corrupted.otf"
    font = TTFont(str(font_path))
    try:
        mutate(font, plan)
        font.save(str(out))
    finally:
        font.close()
    return out


def test_the_clean_mini_fonts_report_alike(built, undispatched):
    for font_path, plan, cursive, _copies in (built, undispatched):
        python, _crate = _alike(font_path, plan, cursive)
        assert python.summary is not None and '"pass": true' in python.summary


def test_the_full_font_with_bold_and_the_coverage_check_reports_alike(full):
    directory, plan, held = full
    facts = json.dumps({"glyphs": {"qsGone": {}}})
    for coverage in (None, (facts, held["runes"])):
        python, _crate = _alike(
            directory / "font.otf",
            plan.gsub,
            plan.cursive,
            kern=plan.kern,
            variation_sequences=held["variation"],
            bold=directory / "bold.otf",
            coverage=coverage,
        )
    assert python.coverage is not None and "qsGone" in python.coverage
    assert python.summary is not None and '"pass": true' in python.summary


def _unregister_settle(font, plan):
    calt = _feature_record(font, "GSUB", "calt").Feature
    del calt.LookupListIndex[plan.calt_stages.index("qs_settle")]


def _flag_settle(font, plan):
    font["GSUB"].table.LookupList.Lookup[_stage_index(font, plan, "qs_settle")].LookupFlag = 8


def _retarget_nested(font, plan):
    lookups = font["GSUB"].table.LookupList.Lookup
    _index, buckets = _settle_buckets(font, plan)
    glyph = sorted(buckets)[0]
    _followers, _nested, rules = buckets[glyph][0]
    _inner(lookups[rules[0].records[0][1]].SubTable[0]).mapping[glyph] = "qsPea"


def _reverse_a_nested_class_set(font, plan):
    lookups = font["GSUB"].table.LookupList.Lookup
    _index, buckets = _settle_buckets(font, plan)
    for nested in sorted({named for held in buckets.values() for _f, named, _r in held}):
        for subtable in lookups[nested].SubTable:
            inner = _inner(subtable)
            for class_set in inner.ChainSubClassSet or []:
                if class_set is not None and len(class_set.ChainSubClassRule) > 1:
                    class_set.ChainSubClassRule.reverse()
                    return


def _move_an_anchor(font, _plan):
    for lookup in font["GPOS"].table.LookupList.Lookup:
        subtable = _inner(lookup.SubTable[0])
        if type(subtable).__name__ == "CursivePos":
            record = subtable.EntryExitRecord[0]
            (record.ExitAnchor or record.EntryAnchor).YCoordinate += 50
            return


def _ink_the_zwnj(font, _plan):
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    cff = font["CFF "].cff
    top = cff.topDictIndex[0]
    pen = T2CharStringPen(0, None)
    pen.moveTo((0, 0))
    pen.lineTo((50, 0))
    pen.lineTo((50, 50))
    pen.closePath()
    top.CharStrings["uni200C"] = pen.getCharString(private=top.Private, globalSubrs=cff.GlobalSubrs)


@pytest.mark.parametrize(
    "mutate",
    [
        _unregister_settle,
        _flag_settle,
        _retarget_nested,
        _reverse_a_nested_class_set,
        _move_an_anchor,
        _ink_the_zwnj,
    ],
    ids=lambda mutate: mutate.__name__.strip("_"),
)
def test_a_corrupted_mini_font_reports_alike(built, tmp_path, mutate):
    _font_path, plan, cursive, _copies = built
    python, _crate = _alike(_corrupted(built, tmp_path, mutate), plan, cursive)
    assert python.summary is not None and '"pass": false' in python.summary


@pytest.mark.parametrize("corruption", ["swapped", "dropped"])
def test_a_corrupted_undispatched_lookup_reports_alike(undispatched, tmp_path, corruption):
    _font_path, plan, cursive, _copies = undispatched
    glyph, index, _outcome = _differing_neighbors(plan)

    def mutate(font, plan):
        def edit(sequences):
            rules = sequences[glyph]
            if corruption == "swapped":
                rules[index], rules[index + 1] = rules[index + 1], rules[index]
            else:
                del rules[index]

        _rewrite_whole(font, plan, edit)

    python, _crate = _alike(_corrupted(undispatched, tmp_path, mutate), plan, cursive)
    assert python.summary is not None and "settle: " in python.summary


def test_a_settlement_stage_python_cannot_decompile_is_refused(undispatched, tmp_path):
    def mutate(font, plan):
        calt = _feature_record(font, "GSUB", "calt").Feature
        settle, formation = plan.calt_stages.index("qs_settle"), plan.calt_stages.index("qs_formation")
        calt.LookupListIndex[settle], calt.LookupListIndex[formation] = (
            calt.LookupListIndex[formation],
            calt.LookupListIndex[settle],
        )

    _font_path, plan, cursive, _copies = undispatched
    python, crate, found = readback_parity.compare(_corrupted(undispatched, tmp_path, mutate), plan, cursive)
    assert found == []
    assert python.error is not None and crate.error is not None and "LigatureSubst" in crate.error


def test_a_corrupted_plan_reports_alike(built):
    font_path, plan, cursive, _copies = built
    rules = list(plan.settle_rules)
    other = next(rule.outcome for rule in rules if rule.outcome != rules[0].outcome)
    rules[0] = dataclasses.replace(rules[0], outcome=other)
    retargeted = dataclasses.replace(plan, settle_rules=tuple(rules), namer_midword=frozenset({"qsPea"}))
    displaced = {y: {glyph: ((-1, -1), None) for glyph in held} for y, held in cursive.items()}
    _alike(font_path, retargeted, displaced, variation_sequences={0xFE00: {0xE650: "qsPea"}})
