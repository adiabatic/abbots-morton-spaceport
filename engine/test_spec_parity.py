"""Parity of the Rust spec loader (`engine/spec-rs`) with Python's (`spec_load.load_spec` and `kernel_io`), through the harness in `engine/tools/spec_parity.py`, which says what a comparison holds equal and which named classes of difference it accepts.

The default lane runs the fast core: the checkout's store, every alphabet the fault kit and the tests narrow it to, schema files that break the contract, a few mutated stores, and the harness's own check that a changed message is a difference even beside a construct the two YAML readers read differently. The slow lane (`make test-engine-slow`) runs every load the loader's own test modules make, each failing case among them, recorded as those modules run (`spec_parity.RecordingPlugin`), and a longer run of mutated stores; `AMS_SPEC_FUZZ_STORES` sets its length.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import warnings
from pathlib import Path

import pytest
import yaml

from engine.pipeline import spec_load
from engine.tools import spec_exec, spec_parity

REPO_ROOT = Path(__file__).resolve().parent.parent
FAST_STORE_TRIALS = 4
SLOW_STORE_TRIALS = int(os.environ.get("AMS_SPEC_FUZZ_STORES", "64"))
# The test modules whose loads are recorded: every module that loads a store it writes or edits, or asserts on a load's failure.
RECORDED_MODULES = (
    "engine/test_spec_load.py",
    "engine/test_kern_glyphs.py",
    "engine/test_cosmetic.py",
    "engine/test_ligature_outgoing.py",
    "engine/test_kern.py",
    "engine/test_surface.py",
    "engine/test_defects.py",
    "engine/test_review_kern_writer.py",
    "engine/test_review_kern_routes.py",
    "engine/test_alphabet_switch.py",
)
# The alphabets the switch is set to besides the fault kit's: the tests', and the switch's refusals.
TEST_ALPHABETS = (
    "qsTea, qsUtter,qsDay_qsUtter,qsDay",
    "qsTea,qsMay",
    "qsDay,qsUtter,qsDay_qsUtter",
    "",
    " , ",
    "qsDay,qsNope",
    "qsDay,qsDay_qsUtter",
)
DEFAULT_INPUTS = (spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR)


def _fault_kit_alphabets() -> list[str]:
    manifest = yaml.safe_load((REPO_ROOT / "engine" / "perf" / "faults.yaml").read_text())
    rows = manifest.get("rows") if isinstance(manifest, dict) else None
    found = []
    for row in rows if isinstance(rows, list) else []:
        alphabet = row.get("alphabet") if isinstance(row, dict) else None
        if isinstance(alphabet, list):
            found.append(",".join(alphabet))
    return sorted(set(found))


@pytest.fixture(scope="module")
def built() -> None:
    spec_exec.ensure_built()


@pytest.fixture(scope="module")
def whole(built):
    """The checkout's store as Python loads it, with the warnings the load raised."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        spec = spec_load.load_spec(*DEFAULT_INPUTS)
    return spec, list(caught)


def test_the_checkouts_store_loads_the_same(whole):
    spec, caught = whole
    loaded = spec_exec.load(spec_exec.load_arguments(*DEFAULT_INPUTS))
    assert loaded.returncode == 0, loaded.document.get("error")
    assert spec_parity.same(spec_parity.outcome_from(spec, None, caught), loaded)


@pytest.mark.parametrize("alphabet", [*_fault_kit_alphabets(), *TEST_ALPHABETS])
def test_each_alphabet_narrows_the_same(whole, alphabet):
    spec, caught = whole
    try:
        names = sorted({name.strip() for name in alphabet.split(",") if name.strip()})
        narrowed, error = spec_load.narrowed(spec, names), None
    except spec_load.SpecError as failure:
        narrowed, error = None, failure
    python = spec_parity.outcome_from(narrowed, error, caught)
    loaded = spec_exec.load(spec_exec.load_arguments(*DEFAULT_INPUTS, runes=alphabet))
    assert spec_parity.same(python, loaded), spec_parity.describe(python, loaded)


def test_the_checkouts_store_reads_alike_in_both_yaml_readings():
    """No file of the checkout's store holds a construct the two YAML readers read differently (`spec_parity.file_facts`), so a mutated store that does got there through its mutation."""
    inputs = spec_parity.LoadInputs(
        *DEFAULT_INPUTS, spec_load.DEFAULT_KERN_GLYPHS_PATH, spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH
    )
    found = {
        name: facts
        for name, (_, facts) in spec_parity.facts_of(inputs).items()
        if facts.error or facts.rewrites or facts.evidence or facts.cyclic
    }
    assert not found


def test_the_fault_kit_names_alphabets():
    assert (
        _fault_kit_alphabets()
    ), "engine/perf/faults.yaml lists no alphabet, so the harness covers none of the kit's"


SCHEMA_EDITS = (
    ("an unsupported keyword", lambda schema: schema.__setitem__("format", "date")),
    ("an unsupported type", lambda schema: schema["$defs"]["familyName"].__setitem__("type", "number")),
    ("a type list", lambda schema: schema["$defs"]["familyName"].__setitem__("type", ["string", "integer"])),
    ("a nested $id", lambda schema: schema["$defs"]["familyName"].__setitem__("$id", "x")),
    (
        "another dialect",
        lambda schema: schema.__setitem__("$schema", "http://json-schema.org/draft-07/schema#"),
    ),
    ("a remote reference", lambda schema: schema["properties"]["rune"].__setitem__("$ref", "other.json#/x")),
    ("a dangling reference", lambda schema: schema["properties"]["rune"].__setitem__("$ref", "#/$defs/nope")),
    (
        "a reference to data",
        lambda schema: schema["properties"]["rune"].__setitem__("$ref", "#/$defs/height/enum"),
    ),
)


@pytest.mark.parametrize(("label", "edit"), SCHEMA_EDITS, ids=[label for label, _ in SCHEMA_EDITS])
def test_a_schema_that_breaks_the_contract_is_refused_the_same(built, tmp_path, label, edit):
    schema_dir = tmp_path / "schema"
    shutil.copytree(spec_load.DEFAULT_SCHEMA_DIR, schema_dir)
    path = schema_dir / "rune.schema.json"
    schema = json.loads(path.read_text())
    edit(schema)
    path.write_text(json.dumps(schema))
    inputs = (spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, schema_dir)
    python = spec_parity.python_outcome(*inputs)
    assert python.error is not None, label
    loaded = spec_exec.load(spec_exec.load_arguments(*inputs))
    assert spec_parity.same(python, loaded), spec_parity.describe(python, loaded)


def _copy_store(tmp_path: Path) -> dict[str, Path]:
    store = {
        "runes": tmp_path / "runes",
        "registry": tmp_path / "script.yaml",
        "glyphs": tmp_path / "punctuation.yaml",
        "ledger": tmp_path / "ligature-omissions.yaml",
    }
    shutil.copytree(spec_load.DEFAULT_RUNES_DIR, store["runes"])
    shutil.copy(spec_load.DEFAULT_REGISTRY_PATH, store["registry"])
    shutil.copy(spec_load.DEFAULT_KERN_GLYPHS_PATH, store["glyphs"])
    shutil.copy(spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH, store["ledger"])
    return store


def mutated_store_class(tmp_path: Path, seed: int) -> tuple[str, str | None]:
    """Mutate one file of a copy of the checkout's store, a rune file most often, and classify the two loaders' outcomes."""
    rng = random.Random(seed)
    store = _copy_store(tmp_path)
    runes = sorted(store["runes"].glob("*.yaml"))
    target = rng.choices(
        [*runes, store["registry"], store["glyphs"], store["ledger"]],
        weights=[*([1.0] * len(runes)), 4.0, 3.0, 2.0],
    )[0]
    names = tuple(path.stem for path in runes)
    target.write_text(spec_parity.mutate_document(target.read_text(), rng, names))
    inputs = spec_parity.LoadInputs(
        store["runes"],
        store["registry"],
        spec_load.DEFAULT_SCHEMA_DIR,
        store["glyphs"],
        store["ledger"],
    )
    python = spec_parity.python_outcome(*inputs)
    loaded = spec_exec.load(spec_exec.load_arguments(*inputs))
    arguments = {key: None if value is None else str(value) for key, value in inputs._asdict().items()}
    return spec_parity.classify(
        python, loaded, inputs, lambda seed: spec_parity.rerun_under_seed(arguments, seed)
    )


SMALL_REGISTRY = """heights: {baseline: 0, x-height: 5, y6: 6, top: 8}
boundary_tokens:
  space: {codepoint: 0x0020, splits_runs: true}
features:
  ss04: {kind: capability, description: test capability}
predicate_classes:
  can-enter-at-baseline: {can_enter_at: baseline}
families:
  qsIt: {codepoint: 0xE670}
"""
# A rune whose one stance names a motion the ductus lacks, so both loaders refuse it with the same lint.
SMALL_RUNE = """rune: qsIt
codepoint: 0xE670
ductus:
  sole: |
    A vertical stroke.
stances:
  sole:
    motion: pole
    bitmap: ["#", "#", "#", "#", "#", "#"]
    surface:
      entries:
        baseline: {x: 0}
      exits:
        baseline: {x: 1, unjoined: safe}
"""
MOTION_MESSAGE = "which is not in the ductus"


def _small_store(tmp_path: Path, registry: str) -> spec_parity.LoadInputs:
    (tmp_path / "runes").mkdir()
    (tmp_path / "runes" / "qsIt.yaml").write_text(SMALL_RUNE)
    (tmp_path / "script.yaml").write_text(registry)
    return spec_parity.LoadInputs(
        tmp_path / "runes",
        tmp_path / "script.yaml",
        spec_load.DEFAULT_SCHEMA_DIR,
        tmp_path / "punctuation.yaml",
    )


def _altered(loaded: spec_exec.Loaded) -> spec_exec.Loaded:
    """The binary's document with the motion lint worded otherwise."""
    assert MOTION_MESSAGE in loaded.text
    text = loaded.text.replace(MOTION_MESSAGE, "which the ductus lacks")
    return loaded._replace(document=json.loads(text), text=text)


def test_a_changed_message_beside_a_yaml_1_1_scalar_is_a_difference(built, tmp_path, monkeypatch):
    """A registry `description: yes` is a difference the rewrite to `"yes"` settles; the motion lint the binary words otherwise is a difference all the same, whether only the original document or every run of the binary words it so."""
    inputs = _small_store(tmp_path, SMALL_REGISTRY.replace("test capability", "yes"))
    python = spec_parity.python_outcome(*inputs)
    loaded = spec_exec.load(spec_exec.load_arguments(*inputs))
    assert spec_parity.classify(python, loaded, inputs)[0] == "yaml-1.1-typing"
    assert spec_parity.classify(python, _altered(loaded), inputs)[0] == spec_parity.DIFFER
    load = spec_exec.load
    monkeypatch.setattr(spec_exec, "load", lambda arguments: _altered(load(arguments)))
    assert spec_parity.classify(python, spec_exec.load(spec_exec.load_arguments(*inputs)), inputs)[0] == (
        spec_parity.DIFFER
    )


def test_a_reader_issue_without_its_construct_is_a_difference(built, tmp_path):
    """A key the registry repeats is the reader's issue the rewrite settles; the same issue at a line that holds no repeated key is a difference."""
    inputs = _small_store(tmp_path, SMALL_REGISTRY.replace("top: 8}", "top: 8, top: 8}"))
    python = spec_parity.python_outcome(*inputs)
    loaded = spec_exec.load(spec_exec.load_arguments(*inputs))
    assert spec_parity.classify(python, loaded, inputs)[0] == "yaml-duplicate-key"
    document = json.loads(loaded.text)
    (issue,) = [issue for issue in document["error"]["issues"] if issue["reader"]]
    issue["line"] += 1
    moved = loaded._replace(document=document, text=json.dumps(document))
    assert spec_parity.classify(python, moved, inputs)[0] == spec_parity.DIFFER


@pytest.mark.parametrize("seed", range(FAST_STORE_TRIALS))
def test_a_mutated_store_loads_the_same(built, tmp_path, seed):
    kind, detail = mutated_store_class(tmp_path, seed)
    assert kind != spec_parity.DIFFER, f"seed {seed}: {detail}"


@pytest.mark.slow
@pytest.mark.parametrize("seed", range(FAST_STORE_TRIALS, FAST_STORE_TRIALS + SLOW_STORE_TRIALS))
def test_a_mutated_store_loads_the_same_slowly(built, tmp_path, seed):
    kind, detail = mutated_store_class(tmp_path, seed)
    assert kind != spec_parity.DIFFER, f"seed {seed}: {detail}"


def recorded_loads(module: str, directory: Path) -> tuple[list[dict], subprocess.CompletedProcess[str]]:
    """Run a test module with every load recorded (`spec_parity.RecordingPlugin`), and return the records."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("PYTEST_", "AMS_RUN_PYRIGHT", "AMS_POOL_UNIT", "AMS_SPEC_PARITY"))
    }
    environment[spec_parity.RECORD_ENV] = str(directory)
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "engine.tools.spec_parity",
            "-q",
            "-n",
            "0",
            module,
        ],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    records = [
        json.loads(line)
        for path in sorted(directory.glob("records-*.jsonl"))
        for line in path.read_text().splitlines()
    ]
    return records, finished


@pytest.mark.slow
@pytest.mark.parametrize("module", RECORDED_MODULES)
def test_every_load_a_loader_test_makes_gives_the_same_answer(built, tmp_path, module):
    """Run the module's tests with every load recorded, and hold each load to `spec_parity.classify`. The module's own pass or fail does not matter here: a test that needs a build the checkout lacks still makes its loads."""
    records, finished = recorded_loads(module, tmp_path)
    assert records, f"{module} made no load:\n{finished.stdout[-3000:]}\n{finished.stderr[-3000:]}"
    problems = [
        f"{record['test']}: {record.get('harness_error') or record['detail']}"
        for record in records
        if "harness_error" in record or record["class"] == spec_parity.DIFFER
    ]
    assert not problems, f"{len(problems)} of {len(records)} loads differ:\n" + "\n".join(problems[:20])
