"""Tests for `engine/pipeline/build_family.py`: Mono and Junior as the build binary makes them from the checked-in spec (`engine/build-blood/family.blood`), their glyphs, variation sequences, Junior's features and kerning, and a refusal of the family request. engine/build-blood/family_tests.blood tests how the binary draws and names each glyph."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import build_family, compile_exec, fixtures, kernel_io
from engine.pipeline.model import CellId
from engine.pipeline.settle import cell_label

REPO_ROOT = Path(__file__).resolve().parents[1]
COSMETIC_COPY = "qsOwe.sole.ss06"


@pytest.fixture(scope="module")
def spec():
    return build_family.load_family_spec()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict[str, Path]:
    """Mono Regular and Junior Regular as the build binary makes them, by font."""
    paths = build_family.build_mono_and_junior(tmp_path_factory.mktemp("family"))
    return {"mono": paths[0], "junior": paths[2]}


@pytest.fixture(scope="module")
def fonts(built) -> dict[str, TTFont]:
    return {font: TTFont(path) for font, path in built.items()}


def _letters(spec) -> list[str]:
    return [name for name, rune in spec.runes.items() if rune.codepoint is not None and not rune.sequence]


def _sequences(font: TTFont) -> dict[int, dict[int, str]]:
    """The font's variation sequences, by selector and base."""
    (table,) = [table for table in font["cmap"].tables if table.format == 14]
    return {selector: dict(pairs) for selector, pairs in table.uvsDict.items()}


def _junior_letters(spec, font: TTFont) -> dict[str, str]:
    """Each Junior Quikscript glyph that is not a bare letter, with the letter it draws: the cosmetic copy and the glyphs the variation sequences select."""
    by_codepoint = {rune.codepoint: name for name, rune in spec.runes.items() if rune.codepoint is not None}
    selected = {
        glyph: by_codepoint[base] for pairs in _sequences(font).values() for base, glyph in pairs.items()
    }
    return {COSMETIC_COPY: "qsOwe", **selected}


class TestTheFamilyGlyphs:
    def test_every_letter_has_its_glyph_in_both_fonts_and_no_ligature_has_one(self, spec, fonts):
        ligatures = [name for name, rune in spec.runes.items() if rune.sequence]
        assert ligatures
        for font in fonts.values():
            cmap = font.getBestCmap()
            assert all(cmap[spec.runes[name].codepoint] == name for name in _letters(spec))
            assert not [glyph for glyph in font.getGlyphOrder() if glyph.split(".")[0] in ligatures]

    def test_the_variation_sequences_are_the_registrys_for_each_font_under_seniors_names(self, spec, fonts):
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
            assert _sequences(fonts[font]) == expected
        senior_only = [
            selector
            for selector, entry in spec.registry.variation_sequences.items()
            if entry.fonts == ("senior",)
        ]
        assert senior_only and not set(senior_only) & set(_sequences(fonts["junior"]))

    def test_only_junior_has_the_cosmetic_copy(self, fonts):
        assert COSMETIC_COPY in fonts["junior"].getGlyphOrder()
        assert COSMETIC_COPY not in fonts["mono"].getGlyphOrder()

    def test_a_refusal_is_the_binarys_message_and_writes_nothing(self, spec, tmp_path):
        name = _letters(spec)[0]
        bare = replace(spec, runes={**spec.runes, name: replace(spec.runes[name], mono=None)})
        dump = tmp_path / "spec.json"
        kernel_io.write_spec(bare, dump)
        regular, bold = tmp_path / "Mono-Regular.otf", tmp_path / "Mono-Bold.otf"
        outputs = {"mono": {"regular": str(regular), "bold": str(bold)}, "junior": None}
        with pytest.raises(compile_exec.FontCompileError, match=f"^{name} has no `mono:` drawing for Mono$"):
            compile_exec.run(build_family.family_request(bare, dump, outputs))
        assert not regular.exists() and not bold.exists()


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
    def test_the_cosmetic_sets_come_first_then_the_isolated_overlay_then_the_namer_dot(self, fonts):
        gsub = fonts["junior"]["GSUB"].table
        lookups = _feature_lookups(gsub)
        assert max(lookups["ss06"]) < min(lookups["ss10"]) < min(lookups["calt"])
        assert max(lookups["calt"]) == max(index for indices in lookups.values() for index in indices)
        assert _one_lookup(gsub, "ss06").SubTable[0].mapping["qsOwe"] == COSMETIC_COPY

    def test_the_isolated_overlay_takes_every_junior_glyph_that_is_not_a_bare_letter_to_its_letter(
        self, spec, fonts
    ):
        (subtable,) = _one_lookup(fonts["junior"]["GSUB"].table, "ss10").SubTable
        assert subtable.mapping == _junior_letters(spec, fonts["junior"])

    def test_the_namer_dot_lowers_before_the_junior_glyphs_of_the_shorts_and_keeps_the_mid_word_exception(
        self, spec, fonts
    ):
        gsub = fonts["junior"]["GSUB"].table
        shorts = spec.registry.predicate_classes["shorts"]
        letters = {**{name: name for name in _letters(spec)}, **_junior_letters(spec, fonts["junior"])}
        followers = {glyph for glyph, letter in letters.items() if letter in shorts}
        assert COSMETIC_COPY in followers and "qsNo.flipped" in followers
        midword = fixtures.midword_glyphs()
        assert "a" in midword and "zero" in midword
        rules = [_context(rule) for rule in _one_lookup(gsub, "calt").SubTable]
        dot = [{"periodcentered"}]
        before_zwnj, after_zwnj, ignore = rules[0], rules[1], rules[2]
        assert before_zwnj == ([], dot, [{"uni200C"}], [])
        assert after_zwnj[:3] == ([{"uni200C"}], dot, [followers]) and len(after_zwnj[3]) == 1
        lowered = gsub.LookupList.Lookup[after_zwnj[3][0]].SubTable[0].mapping
        assert lowered == {"periodcentered": "periodcentered.lowered"}
        assert ignore == ([set(midword)], dot, [followers], [])


class TestJuniorsKerning:
    @pytest.fixture(scope="class")
    def shaper(self, built):
        """Junior Regular as HarfBuzz shapes it (`test_shaper.Shaper`)."""
        from engine.test_shaper import Shaper

        return Shaper(built["junior"])

    @staticmethod
    def _shaped(
        shaper, codepoints: list[int], features: frozenset[str] = frozenset()
    ) -> list[tuple[str, int]]:
        return [
            (glyph["name"], glyph["x_advance"])
            for glyph in shaper.shape("".join(map(chr, codepoints)), features)
        ]

    def test_a_kern_record_moves_a_pair_of_letters(self, spec, shaper):
        (glyph, advance), _ = self._shaped(
            shaper, [spec.runes["qsDay"].codepoint, spec.runes["qsPea"].codepoint]
        )
        assert glyph == "qsDay" and advance < shaper.advance("qsDay")

    def test_the_cosmetic_copy_is_kerned_as_its_letter(self, spec, shaper):
        owe = spec.runes["qsOwe"].codepoint
        for name in _letters(spec):
            other = spec.runes[name].codepoint
            for text in ([owe, other], [other, owe]):
                plain, copied = self._shaped(shaper, text), self._shaped(shaper, text, frozenset({"ss06"}))
                assert COSMETIC_COPY in [glyph for glyph, _advance in copied]
                assert [advance for _glyph, advance in copied] == [advance for _glyph, advance in plain], name

    def test_a_glyph_a_variation_sequence_selects_is_kerned_before_no_letter(self, spec, shaper):
        for selector, entry in spec.registry.variation_sequences.items():
            if "junior" not in entry.fonts:
                continue
            for rune in entry.runes:
                for name in _letters(spec):
                    text = [spec.runes[rune].codepoint, selector, spec.runes[name].codepoint]
                    (glyph, advance), *_rest = self._shaped(shaper, text)
                    assert glyph != rune and advance == shaper.advance(glyph), name


def test_mono_and_junior_build_from_a_root_that_holds_only_their_inputs(tmp_path):
    """The build reads the glyph files, the rune files and the registry (all under glyph_data/), the schemas, the glyph-name map and the Departure Mono font it bundles into Mono (`compile_exec.DEPARTURE_MONO`) under the root it is given: a root holding copies of those inputs builds the same fonts, byte for byte."""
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
