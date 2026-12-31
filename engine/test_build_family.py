"""Tests of Mono and Junior as `ams fonts` makes them from the checkout (`engine/build-blood/family.blood`): their glyphs, variation sequences and file names, Junior's features and kerning, what the command reads of a checkout, and how a refusal of its reaches Python; and the names the font suite restates. engine/build-blood/family_tests.blood tests how the program draws and names each glyph."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import compile_runs
from engine.pipeline import spec_load
from engine.pipeline.model import CellId
from engine.fixtures.settlement import cell_label
from engine.tools import ams_program, suite_fonts

REPO_ROOT = Path(__file__).resolve().parents[1]
COSMETIC_COPY = "qsOwe.sole.ss06"


def _make(out: Path, root: Path = REPO_ROOT) -> list[Path]:
    """Mono and Junior, Regular and Bold, made from `root` into `out`."""
    ran = ams_program.run(["fonts", f"--root={root}", f"--out={out}", "--only=mono,junior"])
    assert ran.returncode == 0, ran.stderr
    return [Path(line.removeprefix("wrote ")) for line in ran.stdout.splitlines()]


@pytest.fixture(scope="module")
def spec():
    return spec_load.load_default_spec()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict[str, Path]:
    """Mono Regular and Junior Regular as the program makes them, by font."""
    paths = _make(tmp_path_factory.mktemp("family"))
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
        midword = compile_runs.midword_glyphs()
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


class TestTheCheckout:
    @pytest.fixture
    def root(self, tmp_path) -> Path:
        """A root that holds copies of Mono's and Junior's inputs and nothing else: the glyph files, the rune files and the registry (all under glyph_data/), the schemas, the ledger of ligature omissions, the glyph-name map and the Departure Mono font Mono bundles."""
        root = tmp_path / "root"
        for folder in ("glyph_data", "engine/schema"):
            shutil.copytree(REPO_ROOT / folder, root / folder)
        for name in (
            "engine/ligature-omissions.yaml",
            "postscript_glyph_names.yaml",
            "reference/DepartureMono-Regular.otf",
        ):
            (root / name).parent.mkdir(exist_ok=True)
            shutil.copy(REPO_ROOT / name, root / name)
        return root

    def test_mono_and_junior_build_from_a_root_that_holds_only_their_inputs(self, root, tmp_path):
        """The build reads its inputs under the root it is given: a root holding copies of them builds the fonts the checkout builds, byte for byte, under their shipped names."""
        copied = _make(tmp_path / "copied", root)
        live = _make(tmp_path / "live")
        assert [path.name for path in copied] == [
            suite_fonts.font_file_name(font, style)
            for font in ("mono", "junior")
            for style in suite_fonts.STYLES
        ]
        assert [path.read_bytes() for path in copied] == [path.read_bytes() for path in live]

    def test_a_checkout_that_does_not_load_is_refused_with_every_issue(self, root, tmp_path):
        for name in ("qsPea", "qsTea"):
            rune = root / "glyph_data" / "runes" / f"{name}.yaml"
            rune.write_text(f"{rune.read_text()}unheard_of: 1\n")
        out = tmp_path / "fonts"
        ran = ams_program.run(["fonts", f"--root={root}", f"--out={out}", "--only=mono,junior"])
        assert ran.returncode == 1 and not out.exists()
        issues = ams_program.failure(ran).removeprefix("the rune files do not load: ").splitlines()
        assert [issue.split(":")[0] for issue in issues if "unknown key 'unheard_of'" in issue] == [
            "glyph_data/runes/qsPea.yaml",
            "glyph_data/runes/qsTea.yaml",
        ]


def test_the_font_suite_reads_the_fonts_and_the_facts_where_the_program_puts_them():
    """The root conftest and gate:make-test's key find the fonts through `suite_fonts`, which imports nothing: its names are those of `Variant.file_name`, and its sidecar is the one a build leaves beside the Senior."""
    source = (REPO_ROOT / "engine" / "build-blood" / "assembly.blood").read_text(encoding="utf-8")
    body = source.split("pub fn Variant.file_name(", 1)[1].split("\n}\n", 1)[0]
    named = dict(re.findall(r'\.(\w+) => "(\w+)",', body))
    assert {font.lower(): name for font, name in named.items()} == suite_fonts.FILE_PREFIXES
    assert '"$family-$style.otf"' in body
    inputs = (REPO_ROOT / "engine" / "build-blood" / "build_inputs.blood").read_text(encoding="utf-8")
    assert f'glyph_facts: own.built("{suite_fonts.SENIOR_GLYPH_FACTS.name}")' in inputs
    assert suite_fonts.glyph_facts_path(REPO_ROOT).parent == REPO_ROOT / "engine" / "out" / "build"
