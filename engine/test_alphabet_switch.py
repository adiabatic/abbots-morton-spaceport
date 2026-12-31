"""Tests for the alphabet switch, `AMS_RUNES` (`spec_load.RUNES_ENV`), which runs a build on a small alphabet for the fault kit: the spec `load_default_spec` narrows to, `alphabet.ALPHABET` taken from that spec when the module is imported, the names given to a run of the program that reads no switch of its own, and the refusal of every entry point that writes the live tree unless the fault kit started it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import alphabet, build_lock, spec_load
from engine.review import build, landing
from engine.tools import (
    ams_program,
    artifact_cycle,
    cycle_timings,
    fault_kit,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SMALL = "qsTea, qsUtter,qsDay_qsUtter,qsDay"
SMALL_RUNES = ("qsDay", "qsDay_qsUtter", "qsTea", "qsUtter")
SMALL_TOKEN = "qsDay,qsDay_qsUtter,qsTea,qsUtter"
CYCLE_RUN_ID = "cafef00d1234"


@pytest.fixture(scope="module")
def whole_spec():
    return spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )


def test_the_switch_narrows_the_default_spec_to_the_named_runes(monkeypatch, whole_spec):
    """The whole store loads and resolves before the narrowing, so the registry, its predicate classes and every kept rune's resolved records are the whole store's, and the runes kept are exactly the ones named: ·Tea·Oy, whose ·Tea is named, is left out."""
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    small = spec_load.load_default_spec()
    assert tuple(sorted(small.runes)) == SMALL_RUNES
    assert list(small.runes) == [name for name in whole_spec.runes if name in SMALL_RUNES]
    assert small.registry == whole_spec.registry
    assert all(small.runes[name] == whole_spec.runes[name] for name in SMALL_RUNES)
    assert small.narrowed and not whole_spec.narrowed


def test_a_spec_holding_every_rune_of_the_store_is_not_narrowed(whole_spec):
    """A spec is marked narrowed (`model.ResolvedSpec.narrowed`), the mark the kern stage reads to leave stale records to the whole alphabet's build, when it holds fewer runes than its input or its input is already narrowed: naming every rune of the store gives a spec the kern stage treats as the whole alphabet, and narrowing a narrowed spec again keeps the mark."""
    assert not spec_load.narrowed(whole_spec, whole_spec.runes).narrowed
    small = spec_load.narrowed(whole_spec, SMALL_RUNES)
    assert spec_load.narrowed(small, SMALL_RUNES).narrowed


@pytest.mark.parametrize(
    ("names", "complaint"),
    [
        ((), "names no runes"),
        (("qsDay", "qsNope"), "does not hold: qsNope"),
        (("qsDay", "qsDay_qsUtter"), "without every component they name: qsDay_qsUtter"),
    ],
)
def test_the_switch_refuses_an_alphabet_other_than_the_one_it_names(whole_spec, names, complaint):
    with pytest.raises(spec_load.SpecError, match=complaint):
        spec_load.narrowed(whole_spec, names)


def test_the_alphabet_is_the_narrowed_spec_s_alphabet_when_imported_under_the_switch():
    """A fresh process under the switch imports `ALPHABET` as the narrowed spec's alphabet, the boundary tokens beside the named letters' code points."""
    probe = (
        "import json\n"
        "from engine.fixtures import pin_scope\n"
        "from engine.pipeline import alphabet, spec_load\n"
        "print(json.dumps({\n"
        "    'alphabet': sorted(alphabet.ALPHABET),\n"
        "    'spec_codepoints': sorted(pin_scope.spec_codepoints(spec_load.load_default_spec())),\n"
        "}))\n"
    )
    environment = {**os.environ, spec_load.RUNES_ENV: SMALL}
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    seen = json.loads(result.stdout)
    assert seen["alphabet"] == [0x0020, 0x00B7, 0x200C, 0xE652, 0xE653, 0xE67A]
    assert seen["spec_codepoints"] == seen["alphabet"]
    assert alphabet.ALPHABET > frozenset(seen["alphabet"])


def test_the_corpus_counts_the_letters_the_switch_names(tmp_path, monkeypatch):
    """The program loads the corpus's alphabet from the checkout's rune files and narrows it to the runes the switch names, as `ALPHABET` is narrowed, so the manifest counts those letters against every letter of Quikscript."""
    from engine.test_review_corpus import golden_inputs

    root = golden_inputs(tmp_path.resolve())
    whole = build.build_table_diff(
        root / "whole", None, root / "new", repo_root=root, static_dir=root / "static"
    )
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    small = build.build_table_diff(
        root / "small", None, root / "new", repo_root=root, static_dir=root / "static"
    )
    letters = len([point for point in alphabet.ALPHABET if point > 0xE000])
    assert whole["alphabet"] == {"built": letters, "total": letters}
    assert small["alphabet"] == {"built": 3, "total": letters}


@pytest.mark.parametrize(
    ("switch", "cycle_run", "refuses"),
    [
        (None, None, False),
        (SMALL, None, True),
        (SMALL, CYCLE_RUN_ID, True),
        (SMALL, "fault-kit", False),
    ],
)
def test_only_the_fault_kit_runs_with_the_switch_set(monkeypatch, switch, cycle_run, refuses):
    assert spec_load.CYCLE_RUN_ENV == cycle_timings.CYCLE_RUN_ENV
    assert spec_load.FAULT_KIT_RUN == fault_kit.CYCLE_RUN_VALUE
    for name, value in ((spec_load.RUNES_ENV, switch), (spec_load.CYCLE_RUN_ENV, cycle_run)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    assert (spec_load.small_alphabet_refusal("a build") is not None) is refuses


def _refuse_to_run(*args, **kwargs):
    raise AssertionError("the entry point ran past its refusal")


def _run_binary(argv: list[str], *, timeout: float = 60, **options) -> subprocess.CompletedProcess:
    """Run an `ams sweep` command to its end as `subprocess.run` does."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


@pytest.mark.parametrize(
    "entry",
    [
        "the artifact cycle",
        "the review build",
    ],
)
def test_each_entry_point_that_writes_the_live_tree_refuses_the_switch(monkeypatch, tmp_path, entry):
    """Each entry point refuses before it reads its command line, here under a cycle's run id, as a shell that leaked the switch into a pass would. What each would run next is replaced by a failure, so a refusal that let it through fails the test without writing anything."""
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, CYCLE_RUN_ID)
    monkeypatch.setattr(artifact_cycle, "pass_lock", _refuse_to_run)
    monkeypatch.setattr(artifact_cycle, "_run_pass", _refuse_to_run)
    monkeypatch.setattr(build_lock, "reading", _refuse_to_run)
    monkeypatch.setattr(build, "build_table_diff", _refuse_to_run)
    run = {
        "the artifact cycle": lambda: artifact_cycle.main([]),
        "the review build": lambda: build.main(["--out", str(tmp_path / "corpus")]),
    }[entry]
    with pytest.raises(SystemExit) as refused:
        run()
    assert isinstance(refused.value.code, str)
    assert refused.value.code.startswith(f"{entry} refuses: {spec_load.RUNES_ENV} is set")


def test_the_land_refuses_the_switch_in_the_spec_loader_s_words_before_it_reads_its_arguments(
    monkeypatch, tmp_path
):
    """The land, `ams sweep land`, refuses the switch under a cycle's run id as the Python entry points do: the spec loader's refusal (`spec_load.small_alphabet_refusal`), word for word, on stderr, exit 1 and nothing written, before it reads its arguments. Under the fault kit's run id it goes on to read them."""
    ams_program.ensure_built()
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, CYCLE_RUN_ID)
    argv = landing.land_argv(tmp_path / "autosave.json", tmp_path / "run", tmp_path / "corpus")
    refused = _run_binary([*argv, "--no-such-flag"], text=True)
    assert (refused.returncode, refused.stdout) == (1, "")
    assert refused.stderr.strip() == spec_load.small_alphabet_refusal("the land")
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, spec_load.FAULT_KIT_RUN)
    assert spec_load.small_alphabet_refusal("the land") is None
    kit = _run_binary(argv, text=True)
    assert kit.returncode == 1 and kit.stdout.startswith("land aborted: ")
    assert "refuses" not in kit.stderr


def test_a_build_refuses_the_switch_in_the_same_words_before_it_reads_the_checkout(monkeypatch, tmp_path):
    ams_program.ensure_built()
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, CYCLE_RUN_ID)
    argv = [str(ams_program.BINARY), "build", f"--root={tmp_path}"]
    refused = _run_binary(argv, text=True)
    assert (refused.returncode, refused.stdout) == (1, "")
    assert refused.stderr.strip() == f"ams: {spec_load.small_alphabet_refusal('a build')}"
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, spec_load.FAULT_KIT_RUN)
    assert "there are no rune files at" in _run_binary(argv, text=True).stderr
    assert list(tmp_path.iterdir()) == []
