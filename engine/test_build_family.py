"""Tests for `engine/pipeline/build_family.py`: Mono's and Junior's Quikscript glyphs, variation sequences and features over the checked-in spec, the checks `family_glyphs` makes, and the fonts the build binary compiles from them."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import build_family, compile_exec, fixtures, kern, kernel_exec
from engine.pipeline.build_family import FamilyBuildError
from engine.pipeline.model import Bitmap, CellId
from engine.pipeline.settle import cell_label

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def spec():
    return build_family.load_family_spec()


@pytest.fixture(scope="module")
def family(spec):
    return build_family.family_glyphs(spec)


def _letters(spec) -> list[str]:
    return [name for name, rune in spec.runes.items() if rune.codepoint is not None and not rune.sequence]


class TestTheFamilyGlyphs:
    def test_every_letter_has_its_mono_drawing_and_its_isolated_cell_and_no_ligature_has_a_glyph(
        self, spec, family
    ):
        for name in _letters(spec):
            mono = spec.runes[name].mono
            assert family.records[name]["bitmap"] == list(mono.rows)
            assert family.records[name].get("y_offset", 0) == mono.y_offset
            assert f"{name}.prop" in family.records
            assert family.letters[name] == name
        ligatures = [name for name, rune in spec.runes.items() if rune.sequence]
        assert ligatures
        assert not [key for key in family.records if key.removesuffix(".prop") in ligatures]

    def test_the_variation_sequences_are_the_registrys_for_each_font_under_seniors_names(self, spec, family):
        for font in ("mono", "junior"):
            expected = {
                selector: {
                    spec.runes[rune].codepoint: cell_label(spec, CellId(rune, stance, None, None, ()))
                    for rune, stance in entry.runes.items()
                }
                for selector, entry in spec.registry.variation_sequences.items()
                if font in entry.fonts
            }
            assert expected
            assert family.sequences[font] == expected
        senior_only = [
            selector
            for selector, entry in spec.registry.variation_sequences.items()
            if entry.fonts == ("senior",)
        ]
        assert senior_only and not set(senior_only) & set(family.sequences["junior"])

    def test_junior_draws_a_sequence_as_senior_does_and_mono_from_the_stances_base_bitmap(self, spec, family):
        minted = fixtures.mint_variation_glyphs(spec, {}, font="junior")
        assert minted.sequences == family.sequences["junior"]
        for cell, record in minted.glyphs.items():
            junior = family.records[f"{record.name}.prop"]
            assert junior["bitmap"] == list(record.bitmap)
            assert junior.get("y_offset", 0) == record.y_offset
            base = spec.runes[cell.rune].stances[cell.stance].bitmap
            assert family.records[record.name]["bitmap"] == list(base.rows)
            assert family.letters[record.name] == cell.rune

    def test_an_alternate_whose_base_bitmap_is_not_five_columns_wide_is_refused_for_mono(self, spec):
        selector, entry = next(
            (selector, entry)
            for selector, entry in sorted(spec.registry.variation_sequences.items())
            if "mono" in entry.fonts
        )
        rune_name, stance_name = next(iter(entry.runes.items()))
        rune = spec.runes[rune_name]
        stance = rune.stances[stance_name]
        wide = replace(
            stance, bitmap=Bitmap(tuple(row + " " for row in stance.bitmap.rows), stance.bitmap.y_offset)
        )
        widened = replace(
            spec, runes={**spec.runes, rune_name: replace(rune, stances={**rune.stances, stance_name: wide})}
        )
        with pytest.raises(
            FamilyBuildError, match=f"U\\+{selector:04X} selects {rune_name}'s '{stance_name}' in Mono"
        ):
            build_family.family_glyphs(widened)

    def test_a_letter_without_a_mono_drawing_is_refused(self, spec):
        name = _letters(spec)[0]
        bare = replace(spec, runes={**spec.runes, name: replace(spec.runes[name], mono=None)})
        with pytest.raises(FamilyBuildError, match=f"{name} has no `mono:` drawing"):
            build_family.family_glyphs(bare)

    def test_a_cosmetic_copy_takes_the_name_senior_gives_the_copy_of_the_unjoined_cell(self, spec, family):
        assert family.cosmetic == {"ss06": {"qsOwe": "qsOwe.sole.ss06"}}
        record = spec.runes["qsOwe"].cosmetic[0]
        assert family.records["qsOwe.sole.ss06.prop"]["bitmap"] == list(record.bitmap.rows)
        assert "qsOwe.sole.ss06" not in family.records
        assert family.letters["qsOwe.sole.ss06"] == "qsOwe"


@pytest.fixture(scope="module")
def junior_gsub(tmp_path_factory) -> Any:
    """The GSUB of Junior Regular as the build binary compiles it from the checked-in spec and glyph files: the Latin features, then Junior's Quikscript feature code from the parts `compile_exec.junior_features` gives."""
    directory = tmp_path_factory.mktemp("junior")
    regular, _bold = build_family.build_mono_and_junior(directory, ["junior"])
    return TTFont(regular)["GSUB"].table


def _feature_lookups(gsub: Any) -> dict[str, list[int]]:
    """The lookups each feature of `gsub` applies, by its tag."""
    return {
        record.FeatureTag: list(record.Feature.LookupListIndex) for record in gsub.FeatureList.FeatureRecord
    }


def _one_lookup(gsub: Any, tag: str) -> Any:
    """The lookup the feature `tag` applies, which must be its only one."""
    (index,) = _feature_lookups(gsub)[tag]
    return gsub.LookupList.Lookup[index]


def _context(rule: Any) -> tuple[list[set[str]], list[set[str]], list[set[str]], list[int]]:
    """A chained context rule of format 3: its backtrack, input and lookahead as sets of glyphs, the backtrack nearest the input first, and the lookups it applies."""
    sets = [
        [set(coverage.glyphs) for coverage in getattr(rule, field)]
        for field in ("BacktrackCoverage", "InputCoverage", "LookAheadCoverage")
    ]
    return sets[0], sets[1], sets[2], [record.LookupListIndex for record in rule.SubstLookupRecord]


class TestJuniorsFeatures:
    def test_the_parts_name_the_cosmetic_and_isolated_sets_and_the_shorts(self, spec, family):
        parts = compile_exec.junior_features(spec, family)["junior"]
        assert parts["cosmetic"] == [["ss06", [["qsOwe", "qsOwe.sole.ss06"]]]]
        assert parts["cosmetic_sets"] == ["ss06"] and parts["isolated_sets"] == ["ss10"]
        assert parts["shorts"] == sorted(spec.registry.predicate_classes["shorts"])
        assert parts["letters"] == [[glyph, letter] for glyph, letter in family.letters.items()]
        assert parts["kern"] == build_family.junior_kern(spec, family)

    def test_the_kern_takes_every_letter_cosmetic_copy_and_mark_on_both_sides(self, spec, family):
        """A copy is kerned as its letter, and a glyph a variation sequence selects leads on a side of its own, in no value here, as in Senior."""
        resolved = build_family.junior_kern(spec, family)
        classes = resolved["classes"]
        selected = {glyph for pairs in family.sequences["junior"].values() for glyph in pairs.values()}
        assert resolved["anchors"] == {} and "qsNo.flipped" in selected
        for face in ("leading", "following"):
            sides = classes[face]
            marks = set(spec.kern_glyphs) - ({"periodcentered.lowered"} if face == "leading" else set())
            assert set(family.letters) - selected | marks <= set(sides), face
            assert set(sides) - set(spec.kern_glyphs) - set(family.letters) == set(), face
            assert {glyph: sides[glyph] for glyph in selected - set(family.cells) if glyph in sides} == (
                {glyph: glyph for glyph in selected - set(family.cells)} if face == "leading" else {}
            )
            assert sides["qsOwe.sole.ss06"] == sides["qsOwe"]
        values = {(lead, follow): by for lead, follow, by in classes["values"]}
        assert not (selected - set(family.cells)) & {side for pair in values for side in pair}
        assert values[classes["leading"]["qsDay"], classes["following"]["qsPea"]] < 0

    def test_kern_records_that_do_not_resolve_are_refused(self, spec, family, monkeypatch):
        def fails(*_args, **_keywords):
            raise kern.KernError([("E-KERN-INCOMPARABLE", "two records")])

        monkeypatch.setattr(kern, "resolve", fails)
        with pytest.raises(FamilyBuildError, match="Junior's kerning does not resolve: E-KERN-INCOMPARABLE"):
            build_family.junior_kern(spec, family)

    def test_a_kernel_that_does_not_answer_is_told(self, spec, family, monkeypatch):
        def fails(*_args, **_keywords):
            raise kernel_exec.KernelRunError("no answer")

        monkeypatch.setattr(kern, "resolve", fails)
        with pytest.raises(
            FamilyBuildError, match="the kernel, which resolves Junior's kerning, failed: no answer"
        ):
            build_family.junior_kern(spec, family)

    def test_the_cosmetic_sets_come_first_then_the_isolated_overlay_then_the_namer_dot(self, junior_gsub):
        lookups = _feature_lookups(junior_gsub)
        assert max(lookups["ss06"]) < min(lookups["ss10"]) < min(lookups["calt"])
        assert max(lookups["calt"]) == max(index for indices in lookups.values() for index in indices)
        assert _one_lookup(junior_gsub, "ss06").SubTable[0].mapping["qsOwe"] == "qsOwe.sole.ss06"

    def test_the_isolated_overlay_takes_every_junior_glyph_that_is_not_a_bare_letter_to_its_letter(
        self, family, junior_gsub
    ):
        expected = {glyph: letter for glyph, letter in family.letters.items() if glyph != letter}
        assert expected
        (subtable,) = _one_lookup(junior_gsub, "ss10").SubTable
        assert subtable.mapping == expected

    def test_the_namer_dot_lowers_before_the_junior_glyphs_of_the_shorts_and_keeps_the_mid_word_exception(
        self, spec, family, junior_gsub
    ):
        shorts = spec.registry.predicate_classes["shorts"]
        followers = {glyph for glyph, letter in family.letters.items() if letter in shorts}
        assert "qsOwe.sole.ss06" in followers and "qsNo.flipped" in followers
        midword = fixtures.midword_glyphs()
        assert "a" in midword and "zero" in midword
        rules = [_context(rule) for rule in _one_lookup(junior_gsub, "calt").SubTable]
        dot = [{"periodcentered"}]
        before_zwnj, after_zwnj, ignore = rules[0], rules[1], rules[2]
        assert before_zwnj == ([], dot, [{"uni200C"}], [])
        assert after_zwnj[:3] == ([{"uni200C"}], dot, [followers]) and len(after_zwnj[3]) == 1
        lowered = junior_gsub.LookupList.Lookup[after_zwnj[3][0]].SubTable[0].mapping
        assert lowered == {"periodcentered": "periodcentered.lowered"}
        assert ignore == ([set(midword)], dot, [followers], [])


def test_mono_and_junior_build_from_a_root_that_holds_only_their_inputs(tmp_path):
    """The build reads the glyph files, the rune files and the registry (all under glyph_data/), the schemas, the glyph-name map and the Departure Mono font it bundles into Mono (`compile_exec.departure_layout`) under the root it is given: a root holding copies of those inputs builds the same fonts, byte for byte."""
    root = tmp_path / "root"
    shutil.copytree(REPO_ROOT / "glyph_data", root / "glyph_data")
    shutil.copytree(REPO_ROOT / "engine" / "schema", root / "engine" / "schema")
    shutil.copy(REPO_ROOT / "postscript_glyph_names.yaml", root / "postscript_glyph_names.yaml")
    (root / "reference").mkdir()
    shutil.copy(
        REPO_ROOT / "reference" / "DepartureMono-Regular.otf",
        root / "reference" / "DepartureMono-Regular.otf",
    )
    copied = build_family.build_mono_and_junior(tmp_path / "copied", root=root)
    live = build_family.build_mono_and_junior(tmp_path / "live")
    assert [path.name for path in copied] == [
        build_family.font_file_name(font, style)
        for font in ("mono", "junior")
        for style, _bold in build_family.STYLES
    ]
    assert [path.read_bytes() for path in copied] == [path.read_bytes() for path in live]
