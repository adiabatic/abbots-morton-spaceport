"""Tests that the sweep crate's table diff (`ams-sweep table-diff`, `engine/sweep-rs/src/table_diff.rs`, run through `engine/tools/table_diff_exec.py`) yields what `build.config_diffs` yields, through the parity harness (`engine/tools/table_diff_parity.py`): over `engine/test_review_tablediff.py`'s tables, over kernel builds of the pipeline's mini fixture spec before and after an edit, over fuzzed small tables, and, in the slow lane, over the checkout's own accepted snapshot and build. Beside them, the caller's own contract: it loads the spec only when a settlement row changed, it refuses with the binary's message, after the configurations answered before the refusal, and it refuses an answer outside the specification, whose protocol a scripted stand-in for the binary breaks one way at a time.

The mini builds hold only tables, windows heads and stand-ins for the font and the kern table, which `snapshot.take` copies without reading.
"""

import dataclasses
import gzip
import json
import random
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from engine.pipeline import fixtures, kernel_io, run_build, table
from engine.review import build, snapshot, tablediff
from engine.test_review_diff_units import _without_tea_extension
from engine.test_review_tablediff import JOINS_NEW, JOINS_OLD, SETTLEMENT_NEW, SETTLEMENT_OLD
from engine.tools import table_diff_exec
from engine.tools import table_diff_parity as parity

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = fixtures.mini_spec()
EDITED_SPEC = _without_tea_extension(fixtures.mini_spec())


def _tables_build(spec, out: Path, inputs: str) -> Path:
    """A kernel build of `spec`'s tables and windows heads in `out`, with the font and kern table `snapshot.take` copies standing in as placeholders."""
    out.mkdir(parents=True, exist_ok=True)
    run_build.build_tables(spec, out, inputs=inputs)
    (out / snapshot.FONT_NAME).write_bytes(b"a placeholder for the font, which the table diff never reads")
    (out / snapshot.KERN_SOURCE).write_text("# kern table\n", encoding="utf-8")
    return out


@pytest.fixture(scope="module")
def mini_builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("table-diff-parity")
    accepted = _tables_build(SPEC, root / "accepted", "fp-accepted")
    edited = _tables_build(EDITED_SPEC, root / "edited", "fp-edited")
    taken = snapshot.take(accepted, root / "home", spec=SPEC)
    taken_edited = snapshot.take(edited, root / "home-edited", spec=EDITED_SPEC)
    return accepted, edited, taken, taken_edited


def _assert_parity(accepted, new_dir, spec, *, changed: list[str] | None = None) -> list[build.ConfigDiff]:
    python, crate = parity.run_both(accepted, new_dir, lambda: spec)
    assert python.refusal is None, python.refusal
    assert parity.differences(python, crate, (parity.ANSWERS, parity.ANSWERS)) == []
    assert crate.diffs is not None
    if changed is not None:
        assert [diff.config for diff in crate.diffs] == changed
    return crate.diffs


def test_the_mini_builds_diff_alike_both_ways_and_against_themselves(mini_builds):
    """The edit removes ·Tea's x-height entry extension, which moves ·Tea's rules and the joins they make in every configuration; diffed either way the two implementations agree entry for entry and certificate for certificate, and a build diffed against its own snapshot changes nothing in either."""
    accepted, edited, taken, taken_edited = mini_builds
    forward = _assert_parity(taken, edited, EDITED_SPEC, changed=list(tablediff.SETTLED_CONFIGS))
    assert any(entry.key.input == "qsTea" and entry.bucket == "changed" for entry in forward[0].settlement)
    assert all(diff.new_certificates and diff.old_certificates for diff in forward)
    _assert_parity(taken_edited, accepted, SPEC, changed=list(tablediff.SETTLED_CONFIGS))
    _assert_parity(taken, accepted, SPEC, changed=[])
    _assert_parity(taken_edited, edited, EDITED_SPEC, changed=[])


def _write_snapshot_and_build(
    directory: Path, tables: dict[str, tuple[str, str, str, str]], tokens
) -> tuple[snapshot.Snapshot, Path]:
    """A snapshot and a build under `directory` holding, for each configuration, the old and new settlement and join tables `tables` gives, the snapshot's certificates one empty text a rule, and a windows head whose rules are the new table's, each certified by `tokens(input)`."""
    old_dir, new_dir = directory / "snapshot", directory / "build"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    for config, (old_settlement, new_settlement, old_joins, new_joins) in tables.items():
        for name, text in (
            (snapshot.settlement_name(config), old_settlement),
            (snapshot.joins_name(config), old_joins),
        ):
            (old_dir / name).write_bytes(gzip.compress(text.encode(), mtime=0))
        old_rules = [line for line in old_settlement.splitlines()[2:] if line]
        certificates = "".join(
            json.dumps({"rule": index, "text": None, "under": None}) + "\n" for index in range(len(old_rules))
        )
        (old_dir / snapshot.certificates_name(config)).write_bytes(
            gzip.compress(certificates.encode(), mtime=0)
        )
        (new_dir / f"settlement-{config}.tsv").write_text(new_settlement)
        (new_dir / f"joins-{config}.tsv").write_text(new_joins)
        inputs = [line.split("\t")[0] for line in new_settlement.splitlines()[2:] if line]
        line = {
            "config": config,
            "inputs": "stamp",
            "identity_guard_rules": 0,
            "cited_provenance": [],
            "cells": [],
            "deep_classes": [],
            "rules": [[name, None, None, None, None, None, "x", [], False] for name in inputs],
            "certificates": [tokens(name) for name in inputs],
        }
        parity._write_head(new_dir, config, "stamp", line)
    return snapshot.Snapshot(old_dir, {"configs": list(tables)}), new_dir


def test_the_tablediff_fixture_tables_diff_alike(tmp_path):
    """`engine/test_review_tablediff.py`'s tables, in which ·Pea regroups, ·It changes, ·May goes and ·Oy arrives, and whose ·Pea slot lists `space uni200C` out of byte order, give the same entries, in the same order, from both."""
    accepted, new_dir = _write_snapshot_and_build(
        tmp_path,
        {"default": (SETTLEMENT_OLD, SETTLEMENT_NEW, JOINS_OLD, JOINS_NEW)},
        lambda name: [name, "space"] if name in SPEC.runes else [],
    )
    (diff,) = _assert_parity(accepted, new_dir, SPEC, changed=["default"])
    assert [(entry.bucket, entry.key.input) for entry in diff.settlement] == [
        ("changed", "qsIt"),
        ("regrouped", "qsPea"),
        ("removed", "qsMay"),
        ("added", "qsOy"),
    ]
    assert [member.bucket for member in diff.settlement[1].paired] == ["removed", "added", "added"]
    assert diff.new_certificates[0] == ("qsIt", (58992, 32))


def test_fuzzed_tables_keep_parity(tmp_path):
    """Random small tables keep the parity rules (the harness's docstring): writer-shaped ones both answer alike, and each flaw, written in turn into every other case, is made by each implementation what `FLAWS` says. The cases cover every flaw twice, every bucket of both tables, and each writer-shaped variant."""
    tally, coverage, problems = parity.fuzz(4 * len(parity.FLAWS), 20261206, tmp_path, each_flaw=True)
    assert problems == []
    flaws = Counter()
    for (flaw, _verdict), count in tally.items():
        flaws[flaw] += count
    assert set(flaws) == {"writer-shaped", *parity.FLAWS}
    assert min(flaws.values()) >= 2
    assert tally[("writer-shaped", "both answered")] == 2 * len(parity.FLAWS)
    for bucket in tablediff.DIFF_BUCKETS:
        assert coverage[f"settlement {bucket}"] > 0, bucket
    for bucket in ("added", "removed", "changed"):
        assert coverage[f"join {bucket}"] > 0, bucket
    for variant in (
        "gzip members",
        "gzip fields",
        "no final newline",
        "head segments",
        "guard certificates",
        "empty certificate text",
        "certificates without text",
        "entries of special labels",
    ):
        assert coverage[variant] > 0, variant


def test_the_spec_is_loaded_only_when_a_settlement_row_changed(tmp_path, monkeypatch):
    """The caller asks the binary without the spec first: a diff with no change never calls `spec_of`, one whose joins alone changed calls it for that configuration, as `build.config_diffs` does, but writes no dump, and one whose settlement changed writes the dump once and asks again from that configuration."""
    dumps: list[object] = []
    real_write = kernel_io.write_spec
    monkeypatch.setattr(
        kernel_io, "write_spec", lambda spec, path: dumps.append(spec) or real_write(spec, path)
    )
    calls: list[str] = []

    def spec_of():
        calls.append("spec")
        return SPEC

    joins_moved = JOINS_OLD.replace("\ty5\t0\n", "\ty5\t1\n")
    tables = {
        "default": (SETTLEMENT_OLD, SETTLEMENT_OLD, JOINS_OLD, JOINS_OLD),
        "ss03": (
            SETTLEMENT_OLD.replace("default", "ss03"),
            SETTLEMENT_OLD.replace("default", "ss03"),
            JOINS_OLD.replace("default", "ss03"),
            joins_moved.replace("default", "ss03"),
        ),
        "ss05": (
            SETTLEMENT_OLD.replace("default", "ss05"),
            SETTLEMENT_NEW.replace("default", "ss05"),
            JOINS_OLD.replace("default", "ss05"),
            JOINS_OLD.replace("default", "ss05"),
        ),
    }
    accepted, new_dir = _write_snapshot_and_build(tmp_path, tables, lambda name: [])
    diffs = list(table_diff_exec.config_diffs(accepted, new_dir, spec_of, configs=("default",)))
    assert diffs == [] and calls == [] and dumps == []
    diffs = list(table_diff_exec.config_diffs(accepted, new_dir, spec_of, configs=("default", "ss03")))
    assert [diff.config for diff in diffs] == ["ss03"] and calls == ["spec"] and dumps == []
    calls.clear()
    diffs = list(
        table_diff_exec.config_diffs(accepted, new_dir, spec_of, configs=("ss03", "ss05", "default"))
    )
    assert [diff.config for diff in diffs] == ["ss03", "ss05"]
    assert dumps == [SPEC] and calls == ["spec", "spec", "spec"]
    assert diffs == list(build.config_diffs(accepted, new_dir, lambda: SPEC))


def test_a_refusal_is_the_binary_s_one_line_message(tmp_path):
    """A table the binary refuses ends the diff with `SystemExit` carrying the binary's message, which names the file and the line, as `build.config_diffs` refuses a table it cannot read."""
    accepted, new_dir = _write_snapshot_and_build(
        tmp_path,
        {
            "default": (
                SETTLEMENT_OLD,
                SETTLEMENT_NEW.replace("\t-\tnew-pointer\n", "\tmaybe\tnew-pointer\n", 1),
                JOINS_OLD,
                JOINS_NEW,
            )
        },
        lambda name: [],
    )
    with pytest.raises(SystemExit) as refused:
        list(table_diff_exec.config_diffs(accepted, new_dir, lambda: SPEC))
    message = str(refused.value)
    assert 'settlement-default.tsv: line 5: the joint flag is "maybe"' in message
    assert "\n" not in message


def test_a_refusal_after_a_yield_ends_the_diff_there(tmp_path):
    """The configurations the binary answered before it refused are yielded first, as `build.config_diffs` yields the configurations before the one it cannot read, and the refusal is raised at the next."""
    joins_moved = JOINS_OLD.replace("\ty5\t0\n", "\ty5\t1\n")
    accepted, new_dir = _write_snapshot_and_build(
        tmp_path,
        {
            "default": (SETTLEMENT_OLD, SETTLEMENT_OLD, JOINS_OLD, joins_moved),
            "ss03": (
                SETTLEMENT_OLD.replace("default", "ss03"),
                SETTLEMENT_OLD.replace("default", "ss03").replace(
                    "\t-\told-pointer\n", "\tmaybe\told-pointer\n"
                ),
                JOINS_OLD.replace("default", "ss03"),
                JOINS_OLD.replace("default", "ss03"),
            ),
        },
        lambda name: [],
    )
    diffs = table_diff_exec.config_diffs(accepted, new_dir, lambda: SPEC)
    first = next(diffs)
    assert first.config == "default" and [entry.bucket for entry in first.joins] == ["changed"]
    with pytest.raises(SystemExit, match="settlement-ss03.tsv: line 5: the joint flag"):
        next(diffs)


class _ScriptedBinary:
    """Stands in for the binary in `table_diff_exec._answers`: each spawn answers the next of `runs`, each its stdout lines, its stderr and its exit status, after reading the request. `arguments` holds each spawn's arguments."""

    SCRIPT = "import sys, json; run = json.loads(sys.argv[1]); sys.stdin.read(); sys.stdout.write(''.join(line + '\\n' for line in run[0])); sys.stderr.write(run[1]); sys.exit(run[2])"

    def __init__(self, monkeypatch, runs):
        self.runs = list(runs)
        self.arguments: list[list[str]] = []
        monkeypatch.setattr(table_diff_exec.sweep_binary, "ensure_built", lambda: None)
        monkeypatch.setattr(table_diff_exec.sweep_binary, "spawn", self.spawn)

    def spawn(self, arguments, *, stdin):
        self.arguments.append(list(arguments))
        run = self.runs.pop(0)
        return subprocess.Popen(
            [sys.executable, "-c", self.SCRIPT, json.dumps(run)],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )


FORMAT_LINE = json.dumps({"format": table_diff_exec.ANSWER_FORMAT})


def _state(config: str, state: str) -> str:
    return json.dumps({"config": config, "state": state})


def _changed(config: str) -> str:
    return json.dumps(
        {
            "config": config,
            "state": "changed",
            "settlement": [],
            "joins": [["added", ["a", "b"], None, ["y5", 0]]],
            "old": [],
            "new": [],
        }
    )


def test_a_scripted_answer_in_order_is_decoded_and_asked_again_with_the_spec(tmp_path, monkeypatch):
    """The scripted binary keeps the protocol: the first answer stops at `ss03`, which it leaves unspelled, and the second, asked from `ss03` with the spec, answers it and the rest. The caller yields the changed configurations of both and passes `--spec=` only the second time."""
    binary = _ScriptedBinary(
        monkeypatch,
        [
            ([FORMAT_LINE, _changed("default"), _state("ss03", "unspelled")], "", 0),
            ([FORMAT_LINE, _changed("ss03"), _state("ss05", "same")], "", 0),
        ],
    )
    accepted = snapshot.Snapshot(tmp_path, {"configs": []})
    diffs = list(table_diff_exec.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03", "ss05")))
    assert [diff.config for diff in diffs] == ["default", "ss03"]
    assert [arguments[-1].startswith("--spec=") for arguments in binary.arguments] == [False, True]


@pytest.mark.parametrize(
    "runs, message",
    (
        ([(['{"format":"ams-table-diff/2"}', _state("default", "same")], "", 0)], "opens with"),
        (
            [([FORMAT_LINE, _state("default", "unspelled"), _state("ss03", "same")], "", 0)],
            "past a configuration it left unspelled",
        ),
        (
            [([FORMAT_LINE, _state("default", "same"), _state("ss03", "same")], "a stray line", 0)],
            "wrote to stderr on a clean",
        ),
        (
            [([FORMAT_LINE, _state("ss03", "same"), _state("default", "same")], "", 0)],
            "where 'default' comes next",
        ),
        (
            [
                (
                    [FORMAT_LINE, _state("default", "same"), _state("ss03", "same"), _state("ss05", "same")],
                    "",
                    0,
                )
            ],
            "where 'nothing' comes next",
        ),
        ([([FORMAT_LINE, _state("default", "same")], "", 0)], "answered 1 of the 2"),
        (
            [
                ([FORMAT_LINE, _state("default", "unspelled")], "", 0),
                ([FORMAT_LINE, _state("default", "unspelled")], "", 0),
            ],
            "unspelled with the spec in hand",
        ),
        ([([], "", 0)], "answered nothing"),
        ([([FORMAT_LINE], "ams-sweep: usage", 2)], "exited 2"),
    ),
)
def test_an_answer_that_breaks_the_protocol_is_refused(tmp_path, monkeypatch, runs, message):
    """A first line other than the format line, a line after `unspelled`, anything on stderr after a clean exit, configurations out of order or beyond the request, too few of them, a second `unspelled` once the spec is given, no answer at all and a usage error each raise `TableDiffAnswerError`."""
    _ScriptedBinary(monkeypatch, runs)
    accepted = snapshot.Snapshot(tmp_path, {"configs": []})
    with pytest.raises(table_diff_exec.TableDiffAnswerError, match=message):
        list(table_diff_exec.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03")))


def test_an_exit_of_1_is_a_refusal_with_the_binary_s_message(tmp_path, monkeypatch):
    _ScriptedBinary(
        monkeypatch, [([FORMAT_LINE, _changed("default")], "ams-sweep: a table that does not read\n", 1)]
    )
    accepted = snapshot.Snapshot(tmp_path, {"configs": []})
    diffs = table_diff_exec.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03"))
    assert next(diffs).config == "default"
    with pytest.raises(SystemExit, match="^a table that does not read$"):
        next(diffs)


def _record(**fields) -> dict:
    return {
        "config": "default",
        "state": "changed",
        "settlement": [],
        "joins": [],
        "old": [],
        "new": [],
        **fields,
    }


REMOVAL = [
    "removed",
    ["qsPea", ["space", "uni200C"], None, None, None, None],
    ["qsPea.full", False, "p"],
    None,
    [],
]
ADDITION = ["added", ["qsPea", ["space"], None, None, None, None], None, ["qsPea.full", False, "p"], []]


def test_the_decoder_reads_an_answer_into_the_python_types():
    diff = table_diff_exec._config_diff(
        "default",
        _record(
            settlement=[["regrouped", REMOVAL[1], None, None, [REMOVAL, ADDITION]]],
            joins=[["changed", ["a", "b"], ["y5", 0], ["y5", -1]]],
            old=[["qsPea", [58960, 32]]],
            new=[["qsPea", "qsPea.full", None], ["qsPea", "qsPea.full", [58960]]],
        ),
        held=True,
    )
    key = tablediff.SettlementKey("default", "qsPea", frozenset({"space", "uni200C"}), None, None, None, None)
    assert diff.settlement[0].key == key and diff.settlement[0].paired[1].key.backtrack == frozenset(
        {"space"}
    )
    assert diff.joins == [
        tablediff.JoinDiffEntry(
            bucket="changed",
            config="default",
            key=tablediff.JoinKey("default", "a", "b"),
            old=tablediff.JoinValue("y5", 0),
            new=tablediff.JoinValue("y5", -1),
        )
    ]
    assert diff.old_certificates == [("qsPea", (58960, 32))]
    assert diff.new_certificates == [("qsPea", None), ("qsPea", (58960,))]
    assert diff.new_outcomes == [("qsPea.full", None), ("qsPea.full", (58960,))]


@pytest.mark.parametrize(
    "fields",
    (
        {"settlement": [["changed", *REMOVAL[1:4], []]]},
        {"settlement": [["provenance-only", REMOVAL[1], REMOVAL[2], ["qsPea.x", False, "q"], []]]},
        {"settlement": [["changed", REMOVAL[1], REMOVAL[2], REMOVAL[2], []]]},
        {"settlement": [["regrouped", REMOVAL[1], None, None, [ADDITION, REMOVAL]]]},
        {"settlement": [["regrouped", ADDITION[1], None, None, [REMOVAL, ADDITION]]]},
        {"settlement": [["regrouped", REMOVAL[1], None, None, [REMOVAL]]]},
        {"settlement": [["moved", *REMOVAL[1:]]]},
        {
            "settlement": [
                [
                    "removed",
                    ["qsPea", ["uni200C", "space"], None, None, None, None],
                    ["x", False, ""],
                    None,
                    [],
                ]
            ]
        },
        {
            "settlement": [
                ["removed", ["qsPea", ["space", "space"], None, None, None, None], ["x", False, ""], None, []]
            ]
        },
        {"settlement": [["removed", ["qsPea", [], None, None, None, None], ["x", False, ""], None, []]]},
        {"settlement": [["removed", REMOVAL[1], ["x", 0, ""], None, []]]},
        {"settlement": [REMOVAL[:4]]},
        {"joins": [["changed", ["a", "b"], ["y5", 0], ["y5", 0]]]},
        {"joins": [["added", ["a", "b"], ["y5", 0], None]]},
        {"joins": [["added", ["a", "b"], None, ["y5", True]]]},
        {"joins": [["regrouped", ["a", "b"], None, ["y5", 1]]]},
        {"settlement": [REMOVAL], "old": [["qsPea", [-1]]]},
        {"settlement": [REMOVAL], "old": [["qsPea", [0x110000]]]},
        {"settlement": [REMOVAL], "old": [["qsPea", "ab"]]},
        {"settlement": [], "joins": [["added", ["a", "b"], None, ["y5", 1]]], "new": [["qsPea", "x", None]]},
        {"settlement": [], "joins": []},
    ),
)
def test_the_decoder_refuses_an_answer_outside_the_specification(fields):
    with pytest.raises(table_diff_exec.TableDiffAnswerError):
        table_diff_exec._config_diff("default", _record(**fields), held=True)


def test_the_decoder_refuses_old_certificates_for_a_configuration_the_snapshot_lacks():
    with pytest.raises(table_diff_exec.TableDiffAnswerError, match="does not hold"):
        table_diff_exec._config_diff(
            "default", _record(settlement=[ADDITION], old=[["qsPea", None]]), held=False
        )


@pytest.mark.parametrize(
    "line",
    (
        {"config": "default"},
        {"config": "default", "state": "moved"},
        {"config": "default", "state": "same", "settlement": []},
        {"config": "", "state": "same"},
        {"config": "default", "state": "changed", "settlement": []},
        ["default", "same"],
    ),
)
def test_an_answer_line_holds_a_configuration_s_keys_for_its_state(line):
    with pytest.raises(table_diff_exec.TableDiffAnswerError):
        table_diff_exec._config_line(line)


def test_the_request_names_the_snapshot_s_files_only_for_a_configuration_it_holds(tmp_path):
    accepted = snapshot.Snapshot(tmp_path / "snap", {"configs": ["default"]})
    document = table_diff_exec.request_document(accepted, tmp_path / "build", ("default", "ss03"))
    assert document["format"] == table_diff_exec.REQUEST_FORMAT
    first, second = document["configs"]
    assert first["old"]["certificates"] == str(tmp_path / "snap" / snapshot.certificates_name("default"))
    assert second["old"] is None
    assert second["new"]["head"] == str(table.windows_head_path(tmp_path / "build", "ss03"))
    assert second["new"]["head_file"] == str(table.windows_head_file(tmp_path / "build", "ss03"))


@pytest.mark.slow
def test_the_checkout_s_snapshot_and_build_diff_alike():
    """Runs the harness over this checkout's accepted snapshot and its build, every configuration, in a child process, since the engine suite's guard keeps its own process off `engine/out/` and `var/`. It skips where either is absent, as in a fresh worktree."""
    pointer = snapshot.read_pointer(REPO_ROOT / snapshot.POINTER_RELATIVE)
    record = (
        None
        if pointer is None
        else REPO_ROOT
        / "var"
        / "keep"
        / "review-snapshot"
        / pointer["digest"][: snapshot.DIGEST_NAME_LENGTH]
        / snapshot.RECORD_NAME
    )
    if (
        record is None
        or not record.is_file()
        or not (REPO_ROOT / "engine" / "out" / "build" / "settlement-default.tsv").is_file()
    ):
        pytest.skip("this checkout holds no accepted snapshot or no build")
    finished = subprocess.run(
        [sys.executable, "-m", "engine.tools.table_diff_parity", "real", "--root", str(REPO_ROOT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert "parity holds" in finished.stdout


def test_one_case_is_answered_alike_twice(tmp_path):
    """The binary's answer depends on its inputs alone: one fuzz case answered twice gives the same diffs, or the same refusal."""
    case = parity.write_case(random.Random(5), tmp_path)
    first = parity.crate_outcome(case.accepted, case.new_dir, lambda: SPEC)
    second = parity.crate_outcome(case.accepted, case.new_dir, lambda: SPEC)
    assert dataclasses.astuple(first)[:2] == dataclasses.astuple(second)[:2]
