"""Tests for `engine/pipeline/build_family.py`: Mono's and Junior's Quikscript glyphs, variation sequences and features over the checked-in spec, the checks `family_glyphs` makes, and the fonts the build crate compiles from them."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from engine.pipeline import build_family, compile_exec, fixtures, font_intent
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
def junior_fea(tmp_path_factory) -> str:
    """The `.fea` sidecar the build crate writes beside Junior Regular, built from the checked-in spec and glyph files: the Latin features, a blank line, and Junior's Quikscript feature code from the parts `compile_exec.junior_features` gives."""
    directory = tmp_path_factory.mktemp("junior")
    regular, _bold = build_family.build_mono_and_junior(directory, ["junior"])
    return regular.with_suffix(".fea").read_text()


class TestJuniorsFeatures:
    def test_the_parts_name_the_cosmetic_and_isolated_sets_and_the_shorts(self, spec, family):
        parts = compile_exec.junior_features(spec, family)["junior"]
        assert parts["cosmetic"] == [["ss06", [["qsOwe", "qsOwe.sole.ss06"]]]]
        assert parts["cosmetic_sets"] == ["ss06"] and parts["isolated_sets"] == ["ss10"]
        assert parts["shorts"] == sorted(spec.registry.predicate_classes["shorts"])
        assert parts["letters"] == [[glyph, letter] for glyph, letter in family.letters.items()]

    def test_the_cosmetic_sets_come_first_then_the_isolated_overlay_then_the_namer_dot(self, junior_fea):
        assert junior_fea.index("feature ss06 {") < junior_fea.index("feature ss10 {")
        assert junior_fea.index("feature ss10 {") < junior_fea.index("lookup namer_dot_word_start {")
        assert "    sub qsOwe by qsOwe.sole.ss06;" in junior_fea
        assert junior_fea.endswith("} calt;\n")

    def test_the_isolated_overlay_takes_every_junior_glyph_that_is_not_a_bare_letter_to_its_letter(
        self, family, junior_fea
    ):
        ss10 = junior_fea[junior_fea.index("feature ss10 {") : junior_fea.index("} ss10;")]
        expected = sorted((glyph, letter) for glyph, letter in family.letters.items() if glyph != letter)
        assert expected
        assert ss10.splitlines()[1:] == [f"    sub {glyph} by {letter};" for glyph, letter in expected]

    def test_the_namer_dot_lowers_before_the_junior_glyphs_of_the_shorts_and_keeps_the_mid_word_exception(
        self, spec, family, junior_fea
    ):
        shorts = spec.registry.predicate_classes["shorts"]
        followers = sorted(glyph for glyph, letter in family.letters.items() if letter in shorts)
        assert f"@namer_short_followers = [{' '.join(followers)}];" in junior_fea
        assert "qsOwe.sole.ss06" in followers and "qsNo.flipped" in followers
        midword = fixtures.midword_glyphs(font_intent.load_sources())
        assert "a" in midword and "zero" in midword
        assert f"@namer_midword = [{' '.join(midword)}];" in junior_fea
        after_zwnj = "sub uni200C periodcentered' @namer_short_followers by periodcentered.lowered;"
        ignore = "ignore sub @namer_midword periodcentered' @namer_short_followers;"
        assert (
            junior_fea.index("ignore sub periodcentered' uni200C;")
            < junior_fea.index(after_zwnj)
            < junior_fea.index(ignore)
        )


def test_a_junior_bold_feature_file_is_removed(tmp_path):
    """Junior's feature file is Regular's alone, so a Bold one in the output directory is a leftover the build removes."""
    leftover = tmp_path / build_family.font_file_name("junior", "Bold")
    leftover = leftover.with_suffix(".fea")
    leftover.write_text("feature calt {} calt;\n")
    regular, _bold = build_family.build_mono_and_junior(tmp_path, ["junior"])
    assert regular.with_suffix(".fea").is_file() and not leftover.exists()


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
