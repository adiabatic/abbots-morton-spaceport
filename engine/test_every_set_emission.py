"""Tests of the GSUB emission over the table `every-set`, the one table that covers every combination of the stylistic sets (`emit_gsub.EverySet`). Its rules ship in place of the fold of the configurations' tables, so a font of it shapes every combination as settlement over the rune files does, where a font of the fold shapes only the configurations it folds.

The table is the `every-set` fixture of `engine/build-rs/tests/fixtures/make_emit_fixtures.py`: six runes of the rune files, every letter a settlement set changes (·Tea, ·It and ·Owe) and ·Tea's ligature with ·Oy among them. The crate emits the same texts from it (`engine/build-rs/tests/emit.rs` and engine/test_emit_fixtures.py hold both to one golden), so what the Python emitters' font shows here holds for the crate's.
"""

from __future__ import annotations

import itertools
import json
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from engine.pipeline import (
    build_exec,
    compile_exec,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    glyph_chain_exec,
    kernel_exec,
    labels,
    settle,
    table_build_exec,
)
from engine.pipeline.model import CellId, ResolvedSpec, marker_glyph_name
from engine.test_emit_fixtures import writer
from engine.test_emitted_order import walked
from engine.test_python_emitters import _edit_head
from engine.test_shaper import Shaper

FIXTURE = next(fixture for fixture in writer.FIXTURES if fixture.name == emit_gsub.EVERY_SET)
STAMP = "every-set-fold"
# The length of the longest text each font is shaped over. A window reaches four letters ahead, and a text of four letters holds every combination of ·Tea, ·It and ·Owe with a letter to spare.
MAX_LENGTH = 4
BOUNDARY_GLYPHS = {
    "space": {"space"},
    "zwnj": {"uni200C", "space"},
    "namer-dot": {"periodcentered", "periodcentered.lowered"},
}


@dataclass(frozen=True)
class Built:
    """The fixture's spec, its build directory, the table as the emitter takes it, the glyphs the crate's chain minted over it, and the sets settlement reads, sorted."""

    spec: ResolvedSpec
    build: Path
    ships: emit_gsub.EverySet
    chain: glyph_chain_exec.GlyphChain
    sets: tuple[str, ...]

    def subsets(self) -> list[frozenset[str]]:
        return [
            frozenset(chosen)
            for count in range(len(self.sets) + 1)
            for chosen in itertools.combinations(self.sets, count)
        ]


def _request(spec: ResolvedSpec, build: Path) -> dict:
    return glyph_chain_exec.request_document(
        spec, build, FIXTURE.configs, FIXTURE.stamp, namer_dots=glyph_chain_exec.namer_dot_glyphs(), allow=()
    )


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Built:
    build = tmp_path_factory.mktemp("every-set")
    writer.stage(FIXTURE, build)
    spec = writer.spec_of(FIXTURE)
    request = _request(spec, build)
    extras = json.loads(FIXTURE.extras.read_text())
    request.update({key: extras[key] for key in writer.EXTRAS_KEYS})
    chain = glyph_chain_exec.run(spec, request).chain
    ships = emit_gsub.EverySet(writer.read_tables(build, FIXTURE.configs)[emit_gsub.EVERY_SET][0])
    sets = tuple(sorted({feature for features in spec.marker_features.values() for feature in features}))
    return Built(spec, build, ships, chain, sets)


@pytest.fixture(scope="module")
def folded(built, tmp_path_factory) -> tuple[Path, dict[str, tuple]]:
    """The same alphabet's tables under the settlement configurations, which the kernel builds."""
    out_dir = tmp_path_factory.mktemp("every-set-fold")
    tables, _digests = table_build_exec.build_tables(built.spec, out_dir, inputs=STAMP)
    return out_dir, tables


def _shaper(built: Built, ships, path: Path) -> Shaper:
    """The font the Python emitters and the crate's compile make of `ships`, over the glyphs minted for the table `every-set`."""
    groups = built.chain.glyphs
    glyphs = {**groups["cells"], **groups["bare"], **groups["copies"], **groups["cosmetic"]}
    plan = emit_gsub.emit_gsub(
        built.spec,
        ships,
        glyphs={**groups["cells"], **groups["bare"]},
        ss10_copies=built.chain.ss10_copies,
        cosmetic_substitutions=built.chain.cosmetic_substitutions,
    )
    features = plan.fea_text + "\n" + emit_gpos.emit_gpos(glyphs, spec=built.spec)
    compile_exec.build_font({**glyphs, **groups["dots"]}, features, path)
    return Shaper(path)


@pytest.fixture(scope="module")
def shaper(built, tmp_path_factory) -> Shaper:
    return _shaper(built, built.ships, tmp_path_factory.mktemp("every-set-font") / "EverySet.otf")


def _expected(built: Built, texts: list[str], features: frozenset[str]) -> list[list[set[str]]]:
    """The glyphs settlement over the rune files gives each text with `features` on, a set for each position: the settled cell's glyph, or what a font can show for a boundary."""
    spec = built.spec
    guard = kernel_exec.guard_sweep(spec)
    names: dict[CellId, str] = {cell: record.name for cell, record in built.chain.glyphs["cells"].items()}
    tokens = [
        settle.form_ligatures(
            spec, settle.tokens_from_codepoints(spec, [ord(character) for character in text]), guard
        )
        for text in texts
    ]
    settled = kernel_exec.settle_sequences(spec, [(sequence, features) for sequence in tokens])
    return [
        [
            {names[trace.settled.cell]} if token.kind == "letter" else BOUNDARY_GLYPHS[token.kind]
            for token, trace in zip(sequence, traces, strict=True)
        ]
        for sequence, traces in zip(tokens, settled, strict=True)
    ]


def _wrong_texts(built: Built, shaper: Shaper) -> Counter[str]:
    """How many texts of up to `MAX_LENGTH` symbols the font shapes otherwise than settlement, by the sets that are on, a combination with none left out."""
    alphabet = sorted(labels.spec_alphabet(built.spec))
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


def test_the_font_of_the_fold_shapes_every_combination_it_does_not_fold_wrongly(built, folded, tmp_path):
    """The control of the test above: over the same alphabet and texts, the fold of the configurations' tables is right for each configuration and wrong for every other combination."""
    _out_dir, tables = folded
    wrong = _wrong_texts(built, _shaper(built, tables, tmp_path / "Folded.otf"))
    combinations = {"+".join(sorted(features)) or "default" for features in built.subsets()}
    assert set(wrong) == combinations - set(conform.SETTLEMENT_CONFIGS)
    assert len(wrong) == 10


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
    redrawn = built.chain.cosmetic_substitutions["ss06"]
    assert redrawn
    alphabet = sorted(labels.spec_alphabet(built.spec))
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


def test_every_row_of_every_configuration_reaches_its_outcome_in_the_one_table_s_shipped_order(built, folded):
    """The shipped-order walk (`replay-emitted`) over the configurations' own rows and the order the one table ships in, which no configuration's table had a part in. Without one of the rules the walk fails."""
    out_dir, tables = folded
    order = fixtures.emitted_order_tsv(built.spec, built.ships)
    assert set(tables) == set(conform.SETTLEMENT_CONFIGS)
    for config in tables:
        walk = walked(built.spec, tables, out_dir, config, order)
        assert walk.returncode == 0, walk.stderr
    lines = order.splitlines(keepends=True)
    last = max(at for at, line in enumerate(lines) if line.startswith("qsTea\t"))
    without = "".join(lines[:last] + lines[last + 1 :])
    walks = [walked(built.spec, tables, out_dir, config, without) for config in tables]
    assert {walk.returncode for walk in walks} == {0, 3}


def _crate_refusal(spec: ResolvedSpec, build: Path, out_dir: Path) -> list[str]:
    """What the crate's emission of the table `every-set` under `build` is refused with, its exception and message."""
    request = _request(spec, build)
    request["emit"] = {
        "midword": [],
        "outputs": dict.fromkeys(
            ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")
        ),
        "answered": [],
        "contexts": False,
        "ships": emit_gsub.EVERY_SET,
    }
    path = out_dir / "request.json"
    path.write_text(json.dumps(request))
    build_exec.ensure_built()
    answer = json.loads(build_exec.run(["glyph-chain", str(kernel_exec._spec_dump(spec)), str(path)]))
    return answer["emission"]["refused"]


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda head: head.pop("buckets"), "every-set: the table carries 0 rule buckets for"),
        (lambda head: head.pop("fold_order"), "every-set: the table's fold order is [], and it ships alone"),
        (
            lambda head: head["fold_order"].insert(0, "default"),
            "every-set: the table's fold order is ['default', 'every-set'], and it ships alone",
        ),
        (
            lambda head: head["buckets"].__setitem__(0, head["buckets"][0] ^ 1),
            "here, but the table placed it in bucket",
        ),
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
def test_a_table_the_emitter_cannot_ship_is_refused_by_both_emitters_in_the_same_words(
    built, tmp_path, edit, message
):
    build = tmp_path / "edited"
    writer.stage(FIXTURE, build)
    _edit_head(build, emit_gsub.EVERY_SET, edit)
    ships = emit_gsub.EverySet(writer.read_tables(build, FIXTURE.configs)[emit_gsub.EVERY_SET][0])
    with pytest.raises(emit_gsub.EmitError) as python:
        emit_gsub._fold_rules(ships, built.spec)
    assert message in str(python.value)
    assert _crate_refusal(built.spec, build, tmp_path) == ["EmitError", str(python.value)]


def test_the_table_is_no_configuration_s(built, folded):
    """The one table never folds with the configurations' tables, and no configuration's table ships in its place, the configuration that turns every set on among them."""
    _out_dir, tables = folded
    with pytest.raises(emit_gsub.EmitError, match="it is not a configuration"):
        emit_gsub._fold_rules({**tables, emit_gsub.EVERY_SET: built.ships.table}, built.spec)
    renamed = replace(built.ships.table, config="+".join(built.sets))
    with pytest.raises(emit_gsub.EmitError, match=r"given for it is ss03\+ss04\+ss05\+ss07's"):
        emit_gsub._fold_rules(emit_gsub.EverySet(renamed), built.spec)
