"""Tests that hold the Python emitters to the build crate's emission (`engine/build-rs/src/emit.rs`), which every build ships. The Python emitters (`emit_gsub`, `emit_gpos`, `readback_exec.plan_text`), which the scratch build, the review app's kern routes and the tests that compile a font of their own run, and the shipped-order writers the walk's tests use (`fixtures.emitted_order_tsv`, `fixtures.emitted_context_tsv`), write over the same builds what the crate writes, and refuse what it refuses in the same words, so none of them describes a font or an order other than the one the build ships. The crate runs as `ams-build glyph-chain`, asked for the emission and for each text at a path of the test's own. What the crate emits is held by its own tests (`engine/build-rs/tests/emit.rs` and the unit tests of `engine/build-rs/src/emit_gsub.rs` and `emit_gpos.rs`), and engine/test_emit_fixtures.py holds their goldens to the Python emitters' texts.

The builds are kernel builds of the pipeline's mini fixture with ·May's x-height exit declined `safe` (`engine/test_glyph_chain_exec.py`'s `kernable_spec`), whose kern stage resolves, under every settlement configuration, and of `engine/test_kern_glyphs.py`'s marked alphabet. A case that varies what the dump leaves out (kern records) or what the emission alone reads (the mid-word glyphs, a head the fold refuses) reads the build it varies.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    conform,
    emit_gpos,
    emit_gsub,
    fixtures,
    glyph_chain_exec,
    kernel_exec,
    readback_exec,
)
from engine.pipeline import table_build_exec
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.test_kern_glyphs import load as load_marked

STAMP = "emit-exec"
CONFIGS = conform.SETTLEMENT_CONFIGS
MARKED_CONFIGS = ("default",)
MIDWORD = ("A", "a", "eacute", "one")


@dataclass(frozen=True)
class Emitted:
    """What the crate's chain and emission came to: the chain as decoded, the emission's refusal as `(exception name, message)` or its counts and contexts, and each text it wrote."""

    chain: glyph_chain_exec.GlyphChain
    refused: tuple[str, str] | None
    gsub_rule_count: int
    kern_rules: int
    contexts: dict[str, str]
    texts: dict[str, str]


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("emit-exec")
    built = {"kernable": root / "kernable", "marked": root / "marked"}
    table_build_exec.build_tables(kernable_spec(), built["kernable"], inputs=STAMP)
    table_build_exec.build_tables(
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
) -> Emitted:
    """The crate's chain and emission over `configs`' tables under `build`, each text written under `out_dir` as `<name>.txt` and the contexts in the answer."""
    outputs = {name: out_dir / f"{name}.txt" for name in after_tables_exec.EMITTED}
    request = glyph_chain_exec.request_document(
        spec,
        build,
        list(configs),
        STAMP,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=(),
        emit={
            "midword": list(midword),
            "outputs": {name: str(path) for name, path in outputs.items()},
            "answered": [],
            "contexts": True,
        },
    )
    path = out_dir / "request.json"
    path.write_text(json.dumps(request))
    build_exec.ensure_built()
    answer = json.loads(build_exec.run(["glyph-chain", str(kernel_exec._spec_dump(spec)), str(path)]))
    emission = answer.pop("emission")
    chain = glyph_chain_exec.decode_answer(answer)
    texts = {name: path.read_text() for name, path in outputs.items() if path.exists()}
    if "refused" in emission:
        return Emitted(chain, tuple(emission["refused"]), 0, 0, {}, texts)
    return Emitted(
        chain, None, emission["gsub_rule_count"], emission["kern_rules"], emission["contexts"], texts
    )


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
) -> Emitted:
    """Run the crate's emission and hold every text, the contexts, the counts and the plan to the Python emitters' and the fixtures' over the same tables and records, the plan byte for byte as `readback_exec.plan_text` writes the Python emitters' plan."""
    emission = _emit(spec, build, out_dir, configs, midword)
    assert emission.refused is None and set(emission.texts) == set(after_tables_exec.EMITTED)
    tables = _tables(build, configs)
    gsub, kern_plan, curs_glyphs = _python(spec, tables, emission.chain, midword)
    assert emission.texts["substitution"] == gsub.fea_text
    assert emission.texts["cursive"] == emit_gpos.emit_curs(curs_glyphs, spec=spec)
    assert emission.texts["kern"] == emit_gpos.emit_kern(kern_plan)
    assert emission.texts["emitted_order"] == fixtures.emitted_order_tsv(spec, tables)
    assert emission.contexts == {
        config: fixtures.emitted_context_tsv(spec, config, decision)
        for config, (decision, _joins) in tables.items()
    }
    assert (emission.gsub_rule_count, emission.kern_rules) == (gsub.rule_count, len(kern_plan.rules))
    assert emission.texts["plan"] == readback_exec.plan_text(
        gsub, emit_gpos.cursive_registrations(curs_glyphs, spec=spec), kern_plan
    )
    written = json.loads(emission.texts["behavior_classes"])
    assert written["format"] == emit_gsub.BEHAVIOR_CLASSES_FORMAT
    assert written["classes"] == sorted(set(written["classes"])) and written["classes"]
    assert ("kern:adjacent" in written["classes"]) == bool(kern_plan.rules)
    return emission


def test_the_mini_build_emits_what_the_python_emitters_write(builds, tmp_path):
    """The guarded formation lookup, the marker lookups of every configuration, the namer dot with its mid-word row, the settlement rows the six tables fold into, and each configuration's context agree."""
    emission = _alike(kernable_spec(), builds["kernable"], tmp_path)
    plan = json.loads(emission.texts["plan"])["gsub"]
    assert plan["formation_guarded_rows"] and plan["marker_lines"] and plan["namer_midword"]
    assert len(plan["settle_rules"]) == emission.gsub_rule_count > 0


@pytest.mark.parametrize("configs", [("default",), ("ss03", "ss03+ss05"), ("ss07", "ss04", "default")])
def test_a_fold_of_some_configurations_emits_alike(builds, tmp_path, configs):
    _alike(kernable_spec(), builds["kernable"], tmp_path, configs=configs)


def test_kern_records_and_no_midword_glyph_reach_the_emission_alike(builds, tmp_path):
    spec = _with_kern(kernable_spec(), "qsTea", _record("qsTea", -1, 0, family=("qsIt",)))
    emission = _alike(spec, builds["kernable"], tmp_path, midword=())
    assert emission.kern_rules > 0 and "feature kern {" in emission.texts["kern"]
    assert json.loads(emission.texts["plan"])["gsub"]["namer_midword"] == []


def test_the_marked_alphabet_emits_alike(builds, tmp_path):
    """The marked alphabet forms its ligature and, with a kern record that its build's tables do not read, kerns ·No before ·It."""
    spec = load_marked(tmp_path / "sources", kerns={"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
    emission = _alike(spec, builds["marked"], tmp_path, MARKED_CONFIGS)
    assert emission.kern_rules > 0


def test_a_kern_lookup_that_could_move_a_join_is_refused_as_the_python_emitter_refuses_it(builds, tmp_path):
    """·Tea's `half` stance enters at y8 coverage-only, so a kern record that reaches ·Tea as the follower would read a glyph with an entry anchor after the glyph it adjusts. The refusal carries the Python emitter's message, and no text is written."""
    spec = _with_kern(kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",)))
    ran = _emit(spec, builds["kernable"], tmp_path)
    assert ran.refused is not None and ran.refused[0] == "KernPlanError"
    assert "selectable: true" in ran.refused[1]
    with pytest.raises(emit_gpos.KernPlanError) as python:
        emit_gpos.kern_plan(fixtures.kern_resolution(spec, ran.chain), ran.chain.glyphs["cells"])
    assert ran.refused[1] == str(python.value)
    assert ran.texts == {}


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
    assert ran.refused is not None and ran.refused[0] == "EmitError"
    assert message in ran.refused[1]
    with pytest.raises(emit_gsub.EmitError) as python:
        emit_gsub._fold_rules(_tables(build, CONFIGS), spec)
    assert ran.refused[1] == str(python.value)
