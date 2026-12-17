"""Tests for the boundary between the build and the build crate's emission (`engine/pipeline/emit_exec.py`, which `run_build._run_glyph_chain` runs through `run_build.crate_glyph_chain`): the request's `emit` field, the texts that come through the pipes the build hands the binary and the ones its answer carries, the file it writes, the plan, which is byte for byte what `readback_exec.plan_text` writes for the Python emitters' plan, the emission's refusals raised as the Python emitters raise them, and an emission outside the specification refused. What the crate emits is held by its own tests (`engine/build-rs/tests/emit.rs` and the unit tests of `engine/build-rs/src/emit_gsub.rs` and `emit_gpos.rs`). The Python emitters, which the scratch build, the review app's kern routes and the tests that compile a font of their own run, and the shipped-order writers the walk's tests use (`fixtures.emitted_order_tsv`, `fixtures.emitted_context_tsv`), are held to the crate over the same builds, so none of them describes a font or an order other than the one the build ships; engine/test_emit_fixtures.py holds the crate's goldens to the Python emitters' texts.

The builds are kernel builds of the pipeline's mini fixture with ·May's x-height exit declined `safe` (`engine/test_glyph_chain_exec.py`'s `kernable_spec`), whose kern stage resolves, under every settlement configuration, and of `engine/test_kern_glyphs.py`'s marked alphabet. A case that varies what the dump leaves out (kern records) or what the emission alone reads (the mid-word glyphs, a head the fold refuses) reads the build it varies.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import shutil
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    conform,
    emit_exec,
    emit_gpos,
    emit_gsub,
    fixtures,
    glyph_chain_exec,
    readback_exec,
)
from engine.pipeline import run_build
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.test_kern_glyphs import load as load_marked

STAMP = "emit-exec"
CONFIGS = conform.SETTLEMENT_CONFIGS
MARKED_CONFIGS = ("default",)
MIDWORD = ("A", "a", "eacute", "one")
PIPED = ("substitution", "emitted_order", "plan")


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("emit-exec")
    built = {"kernable": root / "kernable", "marked": root / "marked"}
    run_build.build_tables(kernable_spec(), built["kernable"], inputs=STAMP)
    run_build.build_tables(
        load_marked(root / "marked-sources"), built["marked"], inputs=STAMP, configs=MARKED_CONFIGS
    )
    return built


def _tables(build: Path, configs: Collection[str]) -> dict[str, tuple]:
    return {
        config: (
            table_module.read_windows_head(build, config)[1],
            table_module.read_join_tsv(build / f"joins-{config}.tsv"),
        )
        for config in configs
    }


def _emit(
    spec: ResolvedSpec,
    build: Path,
    out_dir: Path,
    configs: Collection[str] = CONFIGS,
    midword: Collection[str] = MIDWORD,
) -> emit_exec.Ran:
    """The crate's chain and emission over `configs`' tables under `build`, asked for as a build asks for them (`run_build._run_glyph_chain`): `behavior_classes.json` written under `out_dir`, the `curs` and kern texts and the contexts in the answer, and the GSUB text, the shipped order and the plan through pipes."""
    emit = emit_exec.emit_field(
        midword,
        outputs={"behavior_classes": str(out_dir / run_build.BEHAVIOR_CLASSES_JSON)},
        answered=("cursive", "kern"),
        contexts=True,
    )
    request = glyph_chain_exec.request_document(
        spec,
        build,
        list(configs),
        STAMP,
        namer_dots=run_build.namer_dot_glyphs(),
        allow=(),
        answered=glyph_chain_exec.ANSWERABLE,
        emit=emit,
    )
    return emit_exec.run(spec, request, piped=PIPED)


def _python(
    spec: ResolvedSpec, tables: dict[str, tuple], chain: glyph_chain_exec.GlyphChain, midword: Collection[str]
) -> tuple[emit_gsub.GsubPlan, emit_gpos.KernPlan, dict[CellId, GlyphRecord]]:
    """The Python emitters over the chain's records, as the scratch build runs them: the GSUB plan, the kern plan and the glyphs the `curs` feature registers."""
    groups = chain.glyphs
    cells = groups["cells"]
    kern_plan = emit_gpos.kern_plan(fixtures.kern_resolution(spec, chain), cells)
    gsub = emit_gsub.emit_gsub(
        spec,
        tables,
        glyphs={**cells, **groups["bare"], **groups["variation"]},
        ss10_copies=chain.ss10_copies,
        cosmetic_substitutions=chain.cosmetic_substitutions,
        namer_midword=midword,
    )
    return gsub, kern_plan, {**cells, **groups["bare"], **groups["copies"], **groups["cosmetic"]}


def _alike(
    spec: ResolvedSpec,
    build: Path,
    out_dir: Path,
    configs: Collection[str] = CONFIGS,
    midword: Collection[str] = MIDWORD,
) -> emit_exec.Emission:
    """Run the crate's emission as a build does and hold every text, the contexts, the counts and the plan to the Python emitters' and the fixtures' over the same tables and records, the plan byte for byte as `readback_exec.plan_text` writes the Python emitters' plan."""
    ran = _emit(spec, build, out_dir, configs, midword)
    emission = ran.emission
    assert emission is not None and emission.refused is None
    tables = _tables(build, configs)
    gsub, kern_plan, curs_glyphs = _python(spec, tables, ran.chain, midword)
    assert list(emission.piped) == list(PIPED) and list(emission.texts) == ["cursive", "kern"]
    assert emission.piped["substitution"].decode() == gsub.fea_text
    assert emission.texts["cursive"] == emit_gpos.emit_curs(curs_glyphs, spec=spec)
    assert emission.texts["kern"] == emit_gpos.emit_kern(kern_plan)
    assert emission.piped["emitted_order"].decode() == fixtures.emitted_order_tsv(spec, tables)
    assert emission.contexts == {
        config: fixtures.emitted_context_tsv(spec, config, decision)
        for config, (decision, _joins) in tables.items()
    }
    assert (emission.gsub_rule_count, emission.kern_rules) == (gsub.rule_count, len(kern_plan.rules))
    assert emission.piped["plan"].decode() == readback_exec.plan_text(
        gsub, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), kern_plan
    )
    written = json.loads((out_dir / run_build.BEHAVIOR_CLASSES_JSON).read_text())
    assert written["format"] == emit_gsub.BEHAVIOR_CLASSES_FORMAT
    assert written["classes"] == sorted(set(written["classes"])) and written["classes"]
    assert ("kern:adjacent" in written["classes"]) == bool(kern_plan.rules)
    return emission


def test_a_request_carries_the_emit_field_only_when_given():
    spec = kernable_spec()
    plain = glyph_chain_exec.request_document(
        spec, Path("build"), ["default"], STAMP, namer_dots=run_build.namer_dot_glyphs(), allow=()
    )
    assert "emit" not in plain
    emit = emit_exec.emit_field(MIDWORD, outputs={"behavior_classes": "classes.json"}, answered=("kern",))
    asked = glyph_chain_exec.request_document(
        spec, Path("build"), ["default"], STAMP, namer_dots=run_build.namer_dot_glyphs(), allow=(), emit=emit
    )
    assert {key: value for key, value in asked.items() if key != "emit"} == plain
    assert asked["emit"] == {
        "midword": list(MIDWORD),
        "outputs": {
            name: "classes.json" if name == "behavior_classes" else None for name in emit_exec.EMITTED
        },
        "answered": ["kern"],
        "contexts": False,
    }


def test_the_mini_build_emits_through_pipes_and_its_answer_what_the_python_emitters_write(builds, tmp_path):
    """The guarded formation lookup, the marker lookups of every configuration, the namer dot with its mid-word row, the settlement rows the six tables fold into, and each configuration's context agree, and the texts the build reads from pipes arrive whole."""
    emission = _alike(kernable_spec(), builds["kernable"], tmp_path)
    plan = json.loads(emission.piped["plan"])["gsub"]
    assert plan["formation_guarded_rows"] and plan["marker_lines"] and plan["namer_midword"]
    assert len(plan["settle_rules"]) == emission.gsub_rule_count > 0
    assert len(emission.piped["emitted_order"]) > 1 << 16


@pytest.mark.parametrize("configs", [("default",), ("ss03", "ss03+ss05"), ("ss07", "ss04", "default")])
def test_a_fold_of_some_configurations_emits_alike(builds, tmp_path, configs):
    _alike(kernable_spec(), builds["kernable"], tmp_path, configs=configs)


def test_kern_records_and_no_midword_glyph_reach_the_emission_alike(builds, tmp_path):
    spec = _with_kern(kernable_spec(), "qsTea", _record("qsTea", -1, 0, family=("qsIt",)))
    emission = _alike(spec, builds["kernable"], tmp_path, midword=())
    assert emission.kern_rules > 0 and "feature kern {" in emission.texts["kern"]
    assert json.loads(emission.piped["plan"])["gsub"]["namer_midword"] == []


def test_the_marked_alphabet_emits_alike(builds, tmp_path):
    """The marked alphabet forms its ligature and, with a kern record that its build's tables do not read, kerns ·No before ·It."""
    spec = load_marked(tmp_path / "sources", kerns={"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
    emission = _alike(spec, builds["marked"], tmp_path, MARKED_CONFIGS)
    assert emission.kern_rules > 0


def test_a_kern_lookup_that_could_move_a_join_is_refused_as_the_python_emitter_refuses_it(builds, tmp_path):
    """·Tea's `half` stance enters at y8 coverage-only, so a kern record that reaches ·Tea as the follower would read a glyph with an entry anchor after the glyph it adjusts. The refusal carries the Python emitter's message, no text comes through a pipe, and `behavior_classes.json` is not written."""
    spec = _with_kern(kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",)))
    ran = _emit(spec, builds["kernable"], tmp_path)
    assert ran.emission is not None and ran.emission.refused is not None
    with pytest.raises(emit_gpos.KernPlanError, match="selectable: true") as raised:
        emit_exec.raise_refusal(ran.emission)
    with pytest.raises(emit_gpos.KernPlanError) as python:
        emit_gpos.kern_plan(fixtures.kern_resolution(spec, ran.chain), ran.chain.glyphs["cells"])
    assert str(raised.value) == str(python.value)
    assert ran.emission.piped == {}
    assert not (tmp_path / run_build.BEHAVIOR_CLASSES_JSON).exists()


def _edit_head(build: Path, config: str, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite configuration `config`'s head line under `build` through `edit`, and stamp its windows head with the new head file's size and sha256, so both readers read the edited table as a committed one."""
    head_path = table_module.windows_head_path(build, config)
    head = json.loads(head_path.read_text())
    head_file = build / head["stamps"][table_module.HEAD_FILE_STAMP]["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    edit(document)
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode())
    head_file.write_bytes(packed)
    head["stamps"][table_module.HEAD_FILE_STAMP] = {
        "name": head_file.name,
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    head_path.write_text(json.dumps(head))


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
def test_a_table_the_fold_refuses_is_refused_as_the_python_emitter_refuses_it(
    builds, tmp_path, edit, message
):
    build = tmp_path / "edited"
    shutil.copytree(builds["kernable"], build)
    _edit_head(build, "ss05", edit)
    spec = kernable_spec()
    ran = _emit(spec, build, tmp_path)
    assert ran.emission is not None and ran.emission.refused is not None
    with pytest.raises(emit_gsub.EmitError, match=re.escape(message)) as raised:
        emit_exec.raise_refusal(ran.emission)
    with pytest.raises(emit_gsub.EmitError) as python:
        emit_gsub._fold_rules(_tables(build, CONFIGS), spec)
    assert str(raised.value) == str(python.value)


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
