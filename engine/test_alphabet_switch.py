"""Tests for the alphabet switch, `AMS_RUNES` (`spec_load.RUNES_ENV`), which runs a build on a small alphabet for the fault kit: the spec `load_default_spec` narrows to, `alphabet.ALPHABET` taken from that spec when the module is imported, the alphabet token in every stamp over a build while the switch is set and in none while it is unset, and the refusal of every entry point that writes the live tree unless the fault kit started it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import (
    alphabet,
    build_exec,
    build_lock,
    fingerprint,
    run_build,
    spec_load,
)
from engine.review import build, landing
from engine.tools import ams_program, artifact_cycle, blood_build, cycle_timings, fault_kit, skip_keys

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
    """A fresh process under the switch imports `ALPHABET` as the narrowed spec's alphabet, the boundary tokens beside the named letters' code points, and the name the review build's request takes its alphabet from (`review_corpus.ALPHABET`) is that set."""
    probe = (
        "import json\n"
        "from engine.fixtures import pin_scope\n"
        "from engine.pipeline import alphabet, spec_load\n"
        "from engine.review import review_corpus\n"
        "print(json.dumps({\n"
        "    'alphabet': sorted(alphabet.ALPHABET),\n"
        "    'spec_codepoints': sorted(pin_scope.spec_codepoints(spec_load.load_default_spec())),\n"
        "    'imported': review_corpus.ALPHABET is alphabet.ALPHABET,\n"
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
    assert seen["imported"]
    assert alphabet.ALPHABET > frozenset(seen["alphabet"])


def _stamps(root: Path) -> tuple[str, list[str], dict[str, str]]:
    """Every stamp of a build the switch reaches, over `root`: the tables', the lines of the run_build skip key and the Stage A record's values."""
    return run_build.tables_inputs(), skip_keys.run_build_skip_lines(root), fingerprint.stage_a(root)


def test_the_alphabet_token_joins_every_stamp_only_while_the_switch_is_set(monkeypatch, tmp_path):
    """So neither side of the switch takes the other's build for its own, and a stamp over the whole alphabet says nothing of the switch. Nothing else of a stamp changes with it. The program stamps a build the same way (`BuildStamps.of` in `engine/build-blood/build_stamps.blood`)."""
    monkeypatch.setattr(blood_build, "key_lines", lambda root, *names: [])
    monkeypatch.setattr(blood_build, "code_digest", lambda root: "C")
    monkeypatch.setattr(fingerprint, "tables_value", lambda root: "T")
    monkeypatch.delenv(spec_load.RUNES_ENV, raising=False)
    tables, skip, stage_a = _stamps(tmp_path)
    assert (tables, stage_a) == ("T", {"data": fingerprint.data_value(tmp_path), "code": "C"})
    assert not [line for line in skip if line.startswith("alphabet")]
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    assert _stamps(tmp_path) == (
        f"T+alphabet={SMALL_TOKEN}",
        [*skip, f"alphabet\t{SMALL_TOKEN}"],
        {**stage_a, "alphabet": SMALL_TOKEN},
    )


@pytest.mark.parametrize("switch", [None, SMALL])
def test_every_run_of_the_program_over_a_checkout_is_told_the_alphabet(monkeypatch, tmp_path, switch):
    """The program reads no switch of its own, so a run that left the names out would build or sweep the whole alphabet under a small one's stamp."""
    if switch is None:
        monkeypatch.delenv(spec_load.RUNES_ENV, raising=False)
    else:
        monkeypatch.setenv(spec_load.RUNES_ENV, switch)
        monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, spec_load.FAULT_KIT_RUN)
    asked: list[list[str]] = []

    def follow(arguments, **_named):
        asked.append(list(arguments))
        raise ams_program.RunError("the stand-in answers nothing")

    monkeypatch.setattr(run_build, "OUT_DIR", tmp_path / "build")
    monkeypatch.setattr(ams_program, "ensure_current", lambda: None)
    monkeypatch.setattr(skip_keys, "run_build_skip_fingerprint", lambda root: "key")
    monkeypatch.setattr(skip_keys, "run_build_skip_files", lambda root: {})
    monkeypatch.setattr(skip_keys, "conform_skip_fingerprint", lambda root, length: "key")
    monkeypatch.setattr(build_exec, "follow", follow)
    for flags in ([], ["--kern-only"], ["--conform-only"]):
        with pytest.raises(SystemExit, match="answers nothing"):
            run_build.main(flags)
    with pytest.raises(ams_program.RunError):
        run_build.build_candidates(tmp_path / "runes", tmp_path / "candidate")
    named = [] if switch is None else [f"--runes={SMALL_TOKEN}"]
    assert [arguments[0] for arguments in asked] == ["build", "build", "conform", "build"]
    assert [[flag for flag in arguments if flag.startswith("--runes=")] for arguments in asked] == [named] * 4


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
    assert (spec_load.small_alphabet_refusal("run_build") is not None) is refuses


def _refuse_to_run(*args, **kwargs):
    raise AssertionError("the entry point ran past its refusal")


def _run_binary(argv: list[str], *, timeout: float = 60, **options) -> subprocess.CompletedProcess:
    """Run an `ams sweep` command to its end as `subprocess.run` does, spawned holding the relink lock shared, as every spawn of the program is (`ams_program.spawn_held`), so a build in another process never replaces it under the exec."""
    with ams_program.spawn_held():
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
        "run_build",
        "the review build",
    ],
)
def test_each_entry_point_that_writes_the_live_tree_refuses_the_switch(monkeypatch, tmp_path, entry):
    """Each entry point refuses before it reads its command line, here under a cycle's run id, as a shell that leaked the switch into a pass would. What each would run next is replaced by a failure, so a refusal that let it through fails the test without writing anything."""
    monkeypatch.setenv(spec_load.RUNES_ENV, SMALL)
    monkeypatch.setenv(spec_load.CYCLE_RUN_ENV, CYCLE_RUN_ID)
    monkeypatch.setattr(artifact_cycle, "pass_lock", _refuse_to_run)
    monkeypatch.setattr(artifact_cycle, "_run_pass", _refuse_to_run)
    monkeypatch.setattr(run_build, "parse_arguments", _refuse_to_run)
    monkeypatch.setattr(build_lock, "writing", _refuse_to_run)
    monkeypatch.setattr(build, "build_table_diff", _refuse_to_run)
    run = {
        "the artifact cycle": lambda: artifact_cycle.main([]),
        "run_build": lambda: run_build.main([]),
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
