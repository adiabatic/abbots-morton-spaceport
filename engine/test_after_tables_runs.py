"""What follows a build's table (`ams after-tables`) over specs made here, as the tests run it (`chain_runs.after_tables`): the figures its lines give the timings journal, and each class of refusal with the files that stand when it ends the run. What a run writes, in which order, and what each refusal says are held by the build package's own tests (`engine/build-blood/after_tables_tests.blood` and `engine/build-blood/after_read_back_tests.blood`) and, through the command line over a small build, by engine/test_after_tables_cli.py."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import chain_runs, compile_runs, table_runs
from engine.fixtures.compile_runs import REPO_ROOT
from engine.pipeline import fixtures, kern_inventory
from engine.pipeline import table as table_module
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.tools import cycle_timings

STAMP = "after-tables-runs"
CHAIN_FILES = {"behavior_classes.json", "Senior-Regular.otf", "Senior-Bold.otf", "kern.tsv"}
READ_BACK_FILES = {"readback_summary.json", "kern-classes.json", "Senior.glyph-facts.json"}


@pytest.fixture(scope="module")
def build(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("after-tables-runs") / "build"
    table_runs.build_tables(kernable_spec(), directory, STAMP)
    return directory


def _names(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def _checkout(directory: Path, edits: dict[str, str]) -> Path:
    """A checkout under `directory` of what a run reads beside the spec and the tables, the glyph files, the glyph-name map and the Manual pages of this one, with `edits` written over or beside them."""
    glyph_files, names = compile_runs.font_data()
    pages = [REPO_ROOT / page for page in kern_inventory.MANUAL_PAGES]
    for path in (*glyph_files, names, *pages):
        target = directory / path.relative_to(REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for relative, text in edits.items():
        (directory / relative).write_text(text)
    return directory


def test_a_run_s_lines_give_the_journal_its_figures_and_a_second_run_keeps_every_file(build, tmp_path):
    """Over the mini build the run writes every file and answers the object `pipeline_summary.json` holds. Its `[t] readback` line carries the commit and exactly the figures the timings journal reads (`cycle_timings.READBACK_TOKENS`), and a second run keeps the inventory and every file."""
    spec, out = kernable_spec(), tmp_path / "out"
    out.mkdir()
    ran = chain_runs.after_tables(spec, build, STAMP, out, commit="95521363")
    assert _names(out) == CHAIN_FILES | READ_BACK_FILES | {"kern-inventory.json", "pipeline_summary.json"}
    assert json.loads((out / "pipeline_summary.json").read_text()) == ran.summary
    named = [line.removeprefix("[phase] ") for line in ran.lines if line.startswith("[phase] ")]
    assert named == [phase["name"] for phase in ran.phases]
    phases = {phase["label"]: phase for phase in cycle_timings.parse_inner_timings("\n".join(ran.lines))}
    readback = phases["readback"]
    assert readback["commit"] == "95521363" and readback["rss_gb"] > 0
    assert set(readback) == {*cycle_timings.READBACK_TOKENS, "label", "elapsed_s", "rss_gb"}

    signatures = {path.name: (path.stat().st_ino, path.stat().st_mtime_ns) for path in out.iterdir()}
    second = chain_runs.after_tables(spec, build, STAMP, out)
    assert second.summary == ran.summary
    assert {path.name: (path.stat().st_ino, path.stat().st_mtime_ns) for path in out.iterdir()} == signatures
    assert second.lines[-1].endswith("s kept=true")


def _conflicting(build: Path, directory: Path) -> Path:
    """The build's table under `directory`, its head led by a copy of a rule with another of its input's outcomes, so two rules spell one shipped row with different outcomes, stamped as a committed one."""
    shutil.copytree(build, directory)
    head_path = table_module.windows_head_path(directory)
    head = json.loads(head_path.read_text())
    stamp = head["stamps"][table_module.HEAD_FILE_STAMP]
    head_file = directory / stamp["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    index, rule = next(
        (index, rule)
        for index, rule in enumerate(document["rules"])
        if any(other[0] == rule[0] and other[6] != rule[6] for other in document["rules"])
    )
    outcome = next(other[6] for other in document["rules"] if other[0] == rule[0] and other[6] != rule[6])
    document["rules"].insert(0, [*rule[:6], outcome, *rule[7:]])
    document["combinations"]["rules"].insert(0, document["combinations"]["rules"][index])
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode(), mtime=0)
    head_file.write_bytes(packed)
    stamp.update(size=len(packed), sha256=hashlib.sha256(packed).hexdigest())
    head_path.write_text(json.dumps(head))
    return directory


UNREAL = "glyph_data/zzz_doctored.yaml"
REFUSED_INPUTS: dict[str, dict[str, Any]] = {
    "a stamp the heads do not carry": {
        "raised": "GlyphChainError",
        "says": "stamped",
        "inputs": "other",
        "files": set(),
    },
    "a kern record that matches no break": {
        "raised": "KernError",
        "says": "E-KERN-UNMATCHED: ",
        "spec": lambda: _with_kern(
            kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",), exit="top")
        ),
        "files": set(),
    },
    "an ss10 copy of a cell that exits live": {
        "raised": "KernInternalError",
        "says": "which has a live side",
        "spec": fixtures.mini_spec,
        "files": set(),
    },
    "a kern record that would move a join": {
        "raised": "KernPlanError",
        "says": "selectable: true",
        "spec": lambda: _with_kern(kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",))),
        "files": {"kern.tsv"},
    },
    "a table the fold refuses": {
        "raised": "EmitError",
        "says": "feature fold conflict at",
        "tables": _conflicting,
        "files": {"kern.tsv"},
    },
    "a composite whose accent no record draws": {
        "raised": "FontCompileError",
        "says": "undrawnaccent",
        "edits": {UNREAL: "glyphs:\n  uniE000.prop:\n    base: A\n    top: undrawnaccent\n"},
        "files": {"behavior_classes.json", "kern.tsv"},
    },
    "a glyph that advances past 16 bits": {
        "raised": "FontCompileError",
        "says": "glyph 'uniE000': its advance 100000 does not fit its table field",
        "edits": {UNREAL: "glyphs:\n  uniE000.prop:\n    advance_width: 2000\n"},
        "files": {"behavior_classes.json", "kern.tsv"},
    },
    "two proportional keys of one name": {
        "raised": "FontSourceError",
        "says": f"{UNREAL}: glyph uniE000.alt.prop and ",
        "edits": {
            UNREAL: 'glyphs:\n  uniE000.alt.prop:\n    bitmap: ["#"]\n  uniE000.prop.alt:\n    bitmap: ["##"]\n'
        },
        "files": CHAIN_FILES,
    },
    "a Manual page reference the inventory does not read": {
        "raised": "KernInventoryRefusal",
        "says": "site/the-manual.html:1: ",
        "edits": {"site/the-manual.html": "<p>&#1;</p>\n"},
        "files": CHAIN_FILES | READ_BACK_FILES,
    },
}


@pytest.mark.parametrize("label", REFUSED_INPUTS)
def test_an_input_the_program_refuses_is_named_by_its_class(build, tmp_path, label):
    """Each input the program refuses is refused as exactly its class, a kern record's with its issues, and leaves the files its place in the run gives."""
    case = REFUSED_INPUTS[label]
    tables = case["tables"](build, tmp_path / "tables") if "tables" in case else build
    root = _checkout(tmp_path / "root", case["edits"]) if "edits" in case else REPO_ROOT
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(chain_runs.AfterTablesRefused) as refused:
        chain_runs.after_tables(
            case.get("spec", kernable_spec)(), tables, case.get("inputs", STAMP), out, root=root
        )
    assert refused.value.name == case["raised"] and case["says"] in str(refused.value)
    issues = [code for code, _message in refused.value.issues]
    assert issues == (["E-KERN-UNMATCHED"] if case["raised"] == "KernError" else [])
    assert _names(out) == case["files"]
