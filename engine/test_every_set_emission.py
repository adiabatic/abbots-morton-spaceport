"""Tests of the emission of the table `every-set`, the one table that covers every combination of the stylistic sets (`engine/build-blood/emit_gsub.blood`): a font of it shapes every combination as settlement over the rune files does.

The table is the `every-set` fixture of `engine/fixtures/make_emit_fixtures.py`: six runes of the rune files, every letter a settlement set changes (·Tea, ·It and ·Owe) and ·Tea's ligature with ·Oy among them. `engine/build-blood/emit_build_tests.blood` holds the texts the program emits from it to parts written by hand, and this module holds the font they make to the settlement.
"""

from __future__ import annotations

import itertools
import json
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest

from engine.fixtures import chain_runs, compile_runs, kernel_runs, settlement, spec_dumps
from engine.fixtures import make_emit_fixtures as writer
from engine.pipeline import table
from engine.pipeline.model import CellId, ResolvedSpec, marker_glyph_name
from engine.test_combined_sweep import _short, with_it_and_tea
from engine.test_emission import combination_context_of, edit_head
from engine.test_every_set import build_tables, head_of
from engine.test_shaper import Shaper
from engine.tools import ams_program

FIXTURE = next(fixture for fixture in writer.FIXTURES if fixture.name == table.TABLE)
# The length of the longest text each font is shaped over. A window reaches four letters ahead, and a text of four letters holds every combination of ·Tea, ·It and ·Owe with a letter to spare.
MAX_LENGTH = 4
BOUNDARY_GLYPHS = {
    "space": {"space"},
    "zwnj": {"uni200C", "space"},
    "namer-dot": {"periodcentered", "periodcentered.lowered"},
}


@dataclass(frozen=True)
class Built:
    """The fixture's spec, its build directory, what the font builder emits for the table, and the sets settlement reads, sorted."""

    spec: ResolvedSpec
    build: Path
    emission: chain_runs.Emission
    sets: tuple[str, ...]

    def subsets(self) -> list[frozenset[str]]:
        return [
            frozenset(chosen)
            for count in range(len(self.sets) + 1)
            for chosen in itertools.combinations(self.sets, count)
        ]

    def combinations(self) -> list[str]:
        """Each subset's configuration token."""
        return ["+".join(sorted(features)) or "default" for features in self.subsets()]


def _emission(spec: ResolvedSpec, build: Path) -> chain_runs.Emission:
    """What the font builder emits for the fixture's table under `build`."""
    extras = json.loads(FIXTURE.extras.read_text())
    return chain_runs.emission(
        spec, build, inputs=FIXTURE.stamp, extras={key: extras[key] for key in writer.EXTRAS_KEYS}
    )


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Built:
    build = tmp_path_factory.mktemp("every-set")
    writer.stage(FIXTURE, build)
    spec = writer.spec_of(FIXTURE)
    sets = tuple(sorted({feature for features in spec.marker_features.values() for feature in features}))
    return Built(spec, build, _emission(spec, build), sets)


@pytest.fixture(scope="module")
def alone(built, tmp_path_factory) -> Path:
    """The same alphabet's table under each combination built alone (`build-tables --alone=`), which no build makes."""
    out_dir = tmp_path_factory.mktemp("every-set-alone")
    build_tables(built.spec, out_dir, f"--alone={','.join(built.combinations())}")
    return out_dir


def _shaper(emission: chain_runs.Emission, path: Path) -> Shaper:
    """The font the font compile makes of `emission`."""
    compile_runs.build_font(emission.glyphs, emission.code(), path)
    return Shaper(path)


@pytest.fixture(scope="module")
def shaper(built, tmp_path_factory) -> Shaper:
    return _shaper(built.emission, tmp_path_factory.mktemp("every-set-font") / "EverySet.otf")


def _expected(built: Built, texts: list[str], features: frozenset[str]) -> list[list[set[str]]]:
    """The glyphs settlement over the rune files gives each text with `features` on, a set for each position: the settled cell's glyph, or what a font can show for a boundary."""
    spec = built.spec
    guard = kernel_runs.guard_sweep(spec)
    names: dict[CellId, str] = {
        cell: record.name for cell, record in built.emission.chain.glyphs["cells"].items()
    }
    tokens = [
        settlement.form_ligatures(
            spec, settlement.tokens_from_codepoints(spec, [ord(character) for character in text]), guard
        )
        for text in texts
    ]
    settled = kernel_runs.settle_sequences(spec, [(sequence, features) for sequence in tokens])
    return [
        [
            {names[trace.settled.cell]} if token.kind == "letter" else BOUNDARY_GLYPHS[token.kind]
            for token, trace in zip(sequence, traces, strict=True)
        ]
        for sequence, traces in zip(tokens, settled, strict=True)
    ]


def _wrong_texts(built: Built, shaper: Shaper) -> Counter[str]:
    """How many texts of up to `MAX_LENGTH` symbols the font shapes otherwise than settlement, by the sets that are on, a combination with none left out."""
    alphabet = sorted(spec_dumps.spec_alphabet(built.spec))
    texts = [
        "".join(symbols)
        for length in range(1, MAX_LENGTH + 1)
        for symbols in itertools.product(alphabet, repeat=length)
    ]
    wrong: Counter[str] = Counter()
    for features in built.subsets():
        for text, expected in zip(texts, _expected(built, texts, features), strict=True):
            shaped = [slot["name"] for slot in shaper.shape(text, features)]
            if len(shaped) != len(expected) or any(a not in b for a, b in zip(shaped, expected)):
                wrong["+".join(sorted(features)) or "default"] += 1
    return wrong


def test_the_font_of_the_one_table_shapes_every_combination_as_settlement_does(built, shaper):
    assert built.sets == ("ss03", "ss04", "ss05", "ss07")
    assert len(built.subsets()) == 16
    assert _wrong_texts(built, shaper) == {}


def test_a_font_without_the_rules_only_ss04_beside_a_set_of_tea_reaches_shapes_those_combinations_wrongly(
    built, tmp_path
):
    """The control of the test above: over the same alphabet and texts, a font of the table without the rules for a copy of ·Tea before ·It's copy for ss04 (`_short`) is right under every combination but the ones that turn ss04 on beside one of ·Tea's sets."""
    build = tmp_path / "short"
    writer.stage(FIXTURE, build)
    edit_head(build, _short)
    emission = _emission(built.spec, build)
    assert emission.refused is None, emission.refused
    wrong = _wrong_texts(built, _shaper(emission, tmp_path / "Short.otf"))
    assert (
        set(wrong)
        == {config for config in built.combinations() if with_it_and_tea(built.spec, config)}
        == {
            "ss03+ss04",
            "ss04+ss05",
            "ss03+ss04+ss05",
            "ss03+ss04+ss07",
            "ss04+ss05+ss07",
            "ss03+ss04+ss05+ss07",
        }
    )
    assert all(count > 0 for count in wrong.values())


def _raw_names(shaper: Shaper, text: str, order: tuple[str, ...]) -> list[str]:
    """The glyphs HarfBuzz gives `text` with `calt` off and the sets of `order` on, handed to it in that order."""
    import uharfbuzz as hb

    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(shaper.hb_font, buffer, {"calt": False, **dict.fromkeys(order, True)})
    names = shaper.tt.getGlyphOrder()
    return [names[info.codepoint] for info in buffer.glyph_infos]


def test_two_sets_rename_a_letter_to_its_joint_copy_in_whichever_order_they_are_turned_on(built, shaper):
    """With `calt` off nothing forms or settles, so the glyphs are the ones the sets' marker lookups leave for settlement to read. Each letter is the copy for the sets of its own that are on, ·Tea the joint copy with ss03 and ss05 both on, whatever order the caller lists the sets in: a shaper runs the lookups in the order of the lookup list, where each set's lookup follows those of the sets before it in name order and takes their copies too."""
    letters = [name for name, rune in built.spec.runes.items() if not rune.sequence]
    text = "".join(chr(built.spec.runes[name].codepoint) for name in letters)
    assert built.spec.marker_features["qsTea"] == ("ss03", "ss05")
    for features in built.subsets():
        expected = [
            marker_glyph_name(name, features & set(built.spec.marker_features.get(name, ())))
            for name in letters
        ]
        assert ("qsTea.ss03_ss05" in expected) == ({"ss03", "ss05"} <= features)
        for order in itertools.permutations(sorted(features)):
            assert _raw_names(shaper, text, order) == expected, order


def test_the_marker_lookups_stand_in_the_lookup_list_in_the_order_they_compose_in(shaper):
    """Each set's lookup takes the bare letter and the copies of the sets before it in name order, so the lookups give the joint copy only in that order, which is the order a shaper applies lookups in: ascending in the lookup list, whatever the feature list's order."""
    gsub = shaper.tt["GSUB"].table
    indices = {
        record.FeatureTag: record.Feature.LookupListIndex
        for record in gsub.FeatureList.FeatureRecord
        if record.FeatureTag in {"ss03", "ss04", "ss05", "ss07"}
    }
    assert sorted(indices) == ["ss03", "ss04", "ss05", "ss07"]
    assert [indices[tag] for tag in sorted(indices)] == sorted(indices.values())
    assert all(len(lookups) == 1 for lookups in indices.values())


def test_a_set_that_only_redraws_and_the_isolated_set_stand_beside_every_combination(built, shaper):
    """ss06 swaps the glyphs its records redraw after settlement, and ss10 replaces every letter before it, so neither needs a state of its own in the table."""
    redrawn = built.emission.chain.cosmetic_substitutions["ss06"]
    assert redrawn
    alphabet = sorted(spec_dumps.spec_alphabet(built.spec))
    changed = 0
    for text in map("".join, itertools.product(alphabet, repeat=3)):
        isolated = shaper.shape(text, frozenset({"ss10"}))
        for features in built.subsets():
            plain = [slot["name"] for slot in shaper.shape(text, features)]
            with_ss06 = [slot["name"] for slot in shaper.shape(text, features | {"ss06"})]
            assert with_ss06 == [redrawn.get(name, name) for name in plain]
            changed += with_ss06 != plain
            assert shaper.shape(text, features | {"ss10"}) == isolated
    assert changed


def _walked(spec: ResolvedSpec, alone: Path, config: str, order: str, scratch: Path):
    """The shipped-order walk (`replay-emitted`) of `config`'s own rows, built alone under `alone`, against the shipped order `order`, with the labels read as a font under `config` reads them (`combination_context_of`)."""
    (scratch / "order.tsv").write_text(order)
    (scratch / "context.tsv").write_text(
        combination_context_of(spec, config, dict(head_of(alone, config)["deep_classes"]))
    )
    return subprocess.run(
        [
            *ams_program.command("kernel"),
            "replay-emitted",
            str(alone / f"windows-{config}.tsv"),
            f"--table={alone / f'settlement-{config}.tsv'}",
            f"--order={scratch / 'order.tsv'}",
            f"--order-rules={len(order.splitlines()) - 2}",
            f"--context={scratch / 'context.tsv'}",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_every_row_of_every_combination_reaches_its_outcome_in_the_one_table_s_shipped_order(
    built, alone, tmp_path
):
    """The shipped-order walk over each combination's own rows, built alone, and the order the one table ships in. Without one of the rules the walk fails under some combination and not under all."""
    order = built.emission.texts["emitted_order"]
    for config in built.combinations():
        walk = _walked(built.spec, alone, config, order, tmp_path)
        assert walk.returncode == 0, f"{config}: {walk.stderr}"
    lines = order.splitlines(keepends=True)
    last = max(at for at, line in enumerate(lines) if line.startswith("qsTea\t"))
    without = "".join(lines[:last] + lines[last + 1 :])
    walks = [_walked(built.spec, alone, config, without, tmp_path) for config in built.combinations()]
    assert {walk.returncode for walk in walks} == {0, 3}


@pytest.mark.parametrize(
    "edit, message",
    [
        (
            lambda head: head["rules"][0].__setitem__(2, ["qsIt@ss07"]),
            "names qsIt with the sets ['ss07'] on, and qsIt has a copy for each combination of ['ss04']",
        ),
        (
            lambda head: head["rules"][0].__setitem__(1, ["qsTea@ss05_ss03.noentry"]),
            "names qsTea with the sets ['ss05', 'ss03'] on, and qsTea has a copy for each combination of ['ss03', 'ss05'], its sets in that order",
        ),
        (
            lambda head: head["rules"][0].__setitem__(6, "qsAh@ss03"),
            "names qsAh with the sets ['ss03'] on, and qsAh has no copy for any set",
        ),
        (
            lambda head: head["rules"][0].__setitem__(6, "qsTea@ss03"),
            "names qsTea with the sets ['ss03'] on as its outcome, where the letter has settled",
        ),
        (
            lambda head: head["rules"][0].__setitem__(6, "qsIt.noentry"),
            "names qsIt as its outcome, where the letter has settled",
        ),
        (
            lambda head: head["rules"][0].__setitem__(1, ["qsOwe"]),
            "names qsOwe before it, where the letter has settled",
        ),
    ],
)
def test_a_table_that_cannot_ship_is_refused(built, tmp_path, edit, message):
    build = tmp_path / "edited"
    writer.stage(FIXTURE, build)
    edit_head(build, edit)
    refused = _emission(built.spec, build).refused
    assert refused is not None
    error, said = refused
    assert error == "EmitError" and message in said
