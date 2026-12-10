"""Tests that the build crate's emission (`engine/build-rs/src/emit.rs`, run through `engine/tools/emit_exec.py`) emits what the Python emitters it ports emit, through the parity harness (`engine/tools/emit_parity.py`): the GSUB text, the `curs` text, the kern text, `behavior_classes.json`, the shipped settlement order and the read-back plan byte for byte, each configuration's shipped-order context, the two counts `pipeline_summary.json` records, the plan decoded into the objects read-back takes, and each refusal's exception and message. The live build's comparison is the harness's command, which the engine suite does not run (`engine/conftest.py`).

The builds are kernel builds of the pipeline's mini fixture, with ·May's x-height exit declined `safe` so the kern stage resolves it (`engine/test_glyph_chain_exec.py`'s `kernable_spec`), under every settlement configuration, and of `engine/test_kern_glyphs.py`'s marked alphabet. A case that varies what the dump leaves out (kern records) or what the emission alone reads (the mid-word glyphs, a head the fold refuses) reads the build it varies.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from engine.pipeline import conform, emit_gsub, glyph_chain_exec, run_build
from engine.pipeline.model import ResolvedSpec
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.test_kern_glyphs import load as load_marked
from engine.tools import emit_exec, emit_parity

STAMP = "emit-parity"
CONFIGS = conform.SETTLEMENT_CONFIGS
MARKED_CONFIGS = ("default",)
MIDWORD = ("A", "a", "eacute", "one")


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("emit-parity")
    built = {"kernable": root / "kernable", "marked": root / "marked"}
    run_build.build_tables(kernable_spec(), built["kernable"], inputs=STAMP)
    run_build.build_tables(
        load_marked(root / "marked-sources"), built["marked"], inputs=STAMP, configs=MARKED_CONFIGS
    )
    return built


def _alike(
    spec: ResolvedSpec, build: Path, configs=CONFIGS, midword=MIDWORD
) -> tuple[emit_parity.Output, emit_parity.Output]:
    python, crate, found = emit_parity.compare(spec, build, configs, midword)
    assert found == []
    return python, crate


def test_the_mini_build_emits_alike_over_every_configuration(builds):
    """The guarded formation lookup, the marker lookups of every configuration, the namer dot with its mid-word row, the settlement rows the six tables fold into, and each configuration's context agree."""
    _python, crate = _alike(kernable_spec(), builds["kernable"])
    assert crate.refused is None and crate.plan is not None
    gsub = crate.plan.gsub
    assert gsub.formation_guarded_rows and gsub.marker_lines and gsub.namer_midword
    assert len(gsub.settle_rules) == crate.gsub_rule_count > 0
    assert {row.sources[0][0] for row in gsub.settle_rules} > {"default"}
    assert list(crate.contexts) == list(CONFIGS)
    assert crate.texts["kern"] == "" and crate.kern_rules == 0
    assert (
        "guard-form:2-slot" in crate.texts["behavior_classes"]
        or "guard-ignore" in crate.texts["behavior_classes"]
    )


def test_kern_records_reach_the_kern_lookup_alike(builds):
    spec = _with_kern(kernable_spec(), "qsTea", _record("qsTea", -1, 0, family=("qsIt",)))
    _python, crate = _alike(spec, builds["kernable"])
    assert crate.kern_rules > 0 and "feature kern {" in crate.texts["kern"]
    assert crate.plan is not None and crate.plan.kern.rules


def test_no_midword_glyph_leaves_the_namer_dot_without_its_midword_row(builds):
    _python, crate = _alike(kernable_spec(), builds["kernable"], midword=())
    assert crate.plan is not None and crate.plan.gsub.namer_midword == frozenset()
    assert "namer-dot:midword-backtrack" not in crate.texts["behavior_classes"]


@pytest.mark.parametrize("configs", [("default",), ("ss03", "ss03+ss05"), ("ss07", "ss04", "default")])
def test_a_fold_of_some_configurations_emits_alike(builds, configs):
    _alike(kernable_spec(), builds["kernable"], configs=configs)


def test_the_marked_alphabet_emits_alike(builds, tmp_path):
    """The marked alphabet forms its ligature and, with a kern record that its build's tables do not read, kerns ·No before ·It."""
    spec = load_marked(tmp_path, kerns={"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
    _python, crate = _alike(spec, builds["marked"], MARKED_CONFIGS)
    assert crate.kern_rules > 0
    assert crate.plan is not None and crate.plan.gsub.formation_plain + tuple(
        crate.plan.gsub.formation_guarded_rows
    )


def test_a_kern_lookup_that_could_move_a_join_is_refused_alike(builds):
    """·Tea's `half` stance enters at y8 coverage-only, so a kern record that reaches ·Tea as the follower would read a glyph with an entry anchor after the glyph it adjusts."""
    spec = _with_kern(kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",)))
    python, crate = _alike(spec, builds["kernable"])
    assert crate.refused is not None and crate.refused[0] == "KernPlanError"
    with pytest.raises(emit_exec.REFUSALS["KernPlanError"], match="selectable: true"):
        emit_exec.raise_refusal(emit_exec.Emission(refused=crate.refused))
    assert python.refused == crate.refused


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda head: head["buckets"].pop(), "ss05: the table carries"),
        (
            lambda head: head.update(fold_order=list(reversed(head["fold_order"]))),
            "ss05: the crate's exchange expects",
        ),
        (lambda head: head["rules"][0].__setitem__(6, "qsZoo.sole"), "feature fold conflict at ("),
        (lambda head: head["rules"][0].__setitem__(2, ["qsPea@ss03"]), "names the marker tag qsPea@ss03"),
    ],
)
def test_a_table_the_fold_refuses_is_refused_alike(builds, tmp_path, edit, message):
    build = tmp_path / "edited"
    shutil.copytree(builds["kernable"], build)
    emit_parity.edit_head(build, "ss05", edit)
    python, crate = _alike(kernable_spec(), build)
    assert crate.refused is not None and crate.refused[0] == "EmitError"
    assert message in crate.refused[1]
    with pytest.raises(emit_gsub.EmitError):
        emit_exec.raise_refusal(emit_exec.Emission(refused=crate.refused))


def test_an_emission_outside_the_specification_is_refused():
    texts = {name: "" for name in emit_exec.EMITTED}
    good = {"gsub_rule_count": 1, "kern_rules": 0, "texts": texts, "contexts": {}}
    assert emit_exec.decode_emission(good, emit_exec.EMITTED, False, ["default"]).gsub_rule_count == 1
    for bad in (
        {**good, "extra": 1},
        {**good, "texts": {}},
        {**good, "contexts": {"default": ""}},
        {"refused": ["ValueError", "no"]},
        {**good, "kern_rules": True},
    ):
        with pytest.raises(glyph_chain_exec.GlyphChainAnswerError):
            emit_exec.decode_emission(bad, emit_exec.EMITTED, False, ["default"])
