"""Tests for the Python side of the review corpus's table diff (`engine/review/table_diff.py`), at the boundary with the sweep binary (`ams-sweep table-diff`). The crate's own tests in `engine/sweep-rs/src/table_diff.rs`, `gzip.rs` and `tests/table_diff.rs` pin the diff, its readers and its refusals; `table_diff.rs`'s module docstring specifies them.

Here: kernel builds of the pipeline's mini fixture spec before and after an edit, diffed both ways and against themselves; the build's certificates as the crate reads them, held equal to what `snapshot.take` writes for the same build; a windows head or head file tampered each way `table.read_windows_head` refuses, which the crate refuses too; `engine/test_review_tablediff.py`'s tables, whose entries come in the specified order; the spec loaded only when a settlement row changed; a refusal, as the binary's one-line message, before which the configurations answered come through, and as the corpus build's and the accept's sweep's own refusals; the protocol against a scripted stand-in for the binary; the decoder's reading and refusals; and the request.

The mini builds hold only tables, windows heads and stand-ins for the font and the kern table, which `snapshot.take` copies without reading.
"""

import gzip
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import fixtures, kernel_io, row_delta, run_build, table
from engine.review import accept_sweep, build, diff_units, snapshot, table_diff, tablediff
from engine.test_review_diff_units import _without_tea_extension
from engine.test_review_tablediff import JOINS_NEW, JOINS_OLD, SETTLEMENT_NEW, SETTLEMENT_OLD

SPEC = fixtures.mini_spec()
EDITED_SPEC = _without_tea_extension(fixtures.mini_spec())
FIXTURE_FONT = Path(__file__).resolve().parent / "review" / "fixtures" / "mini" / "Senior-Regular.otf"


def _tables_build(spec, out: Path, inputs: str) -> Path:
    """A kernel build of `spec`'s tables and windows heads in `out`, with the font and kern table `snapshot.take` copies standing in as placeholders."""
    out.mkdir(parents=True, exist_ok=True)
    run_build.build_tables(spec, out, inputs=inputs)
    (out / snapshot.FONT_NAME).write_bytes(b"a placeholder for the font, which the table diff never reads")
    (out / snapshot.KERN_SOURCE).write_text("# kern table\n", encoding="utf-8")
    return out


@pytest.fixture(scope="module")
def mini_builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("table-diff")
    accepted = _tables_build(SPEC, root / "accepted", "fp-accepted")
    edited = _tables_build(EDITED_SPEC, root / "edited", "fp-edited")
    taken = snapshot.take(accepted, root / "home", spec=SPEC)
    taken_edited = snapshot.take(edited, root / "home-edited", spec=EDITED_SPEC)
    return accepted, edited, taken, taken_edited


def _diffs(accepted: snapshot.Snapshot, new_dir: Path, spec) -> list[table_diff.ConfigDiff]:
    return list(table_diff.config_diffs(accepted, new_dir, lambda: spec))


def test_the_mini_builds_diff_both_ways_and_not_against_themselves(mini_builds):
    """The edit removes ·Tea's x-height entry extension, which moves ·Tea's rules and the joins they make in every configuration, so either way every configuration changes, with ·Tea's rules among the changed rows and both tables' certificates; a build diffed against its own snapshot changes nothing."""
    accepted, edited, taken, taken_edited = mini_builds
    forward = _diffs(taken, edited, EDITED_SPEC)
    assert [diff.config for diff in forward] == list(tablediff.SETTLED_CONFIGS)
    assert any(entry.key.input == "qsTea" and entry.bucket == "changed" for entry in forward[0].settlement)
    assert all(diff.new_certificates and diff.old_certificates for diff in forward)
    assert [diff.config for diff in _diffs(taken_edited, accepted, SPEC)] == list(tablediff.SETTLED_CONFIGS)
    assert _diffs(taken, accepted, SPEC) == [] and _diffs(taken_edited, edited, EDITED_SPEC) == []
    assert _diffs(taken, edited, EDITED_SPEC) == forward


def test_the_build_certificates_are_the_ones_a_snapshot_of_the_build_holds(mini_builds):
    """The crate spells the build's certificates from its windows head over the spec dump; `snapshot.take` spells the same build's through `snapshot.certificates_of` and writes them beside its tables. Rule for rule the two agree, the build's outcomes beside them, and the snapshot's side of the diff is the accepted snapshot's own."""
    accepted, edited, taken, taken_edited = mini_builds
    diffs = _diffs(taken, edited, EDITED_SPEC)
    assert diffs and all(diff.new_certificates for diff in diffs)
    for diff in diffs:
        config = diff.config
        texts = [certificate.text for certificate in taken_edited.certificates(config)]
        inputs = snapshot._rule_inputs(edited / f"settlement-{config}.tsv")
        assert diff.new_certificates == list(zip(inputs, texts)), config
        assert diff.new_outcomes == list(zip(taken_edited.outcomes(config), texts)), config
        old_texts = [certificate.text for certificate in taken.certificates(config)]
        old_inputs = snapshot._rule_inputs(accepted / f"settlement-{config}.tsv")
        assert diff.old_certificates == list(zip(old_inputs, old_texts)), config


def _restamp(new_dir: Path, config: str, raw: bytes) -> None:
    """Write `raw` as the head file of `config` and record its size and sha256 in the head, as a build commits a head file."""
    table.windows_head_file(new_dir, config).write_bytes(raw)
    path = table.windows_head_path(new_dir, config)
    head = json.loads(path.read_text())
    head["stamps"][table.HEAD_FILE_STAMP].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    path.write_text(json.dumps(head, indent=1) + "\n")


def _edit_head(new_dir: Path, config: str, edit) -> None:
    path = table.windows_head_path(new_dir, config)
    head = json.loads(path.read_text())
    edit(head["stamps"])
    path.write_text(json.dumps(head, indent=1) + "\n")


def _flip_byte(new_dir: Path, config: str) -> None:
    path = table.windows_head_file(new_dir, config)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 1
    path.write_bytes(bytes(raw))


def _drop_a_rule(new_dir: Path, config: str) -> None:
    """Rewrite the head line without its last rule and certificate, and commit it under the head, so the head reads and its rules are no longer the settlement table's."""
    line = gzip.decompress(table.windows_head_file(new_dir, config).read_bytes())
    marker, document = line.rstrip(b"\n").split(b"\t", 1)
    payload = json.loads(document)
    payload["rules"] = payload["rules"][:-1]
    payload["certificates"] = payload["certificates"][:-1]
    rewritten = marker + b"\t" + json.dumps(payload, separators=(",", ":")).encode() + b"\n"
    _restamp(new_dir, config, gzip.compress(rewritten, mtime=0))


# Each tamper, and the words of the check that refuses it, which `table.read_windows_head` and the crate share; the crate quotes a stamp as JSON and Python as `repr`, so quotation marks are left out of the comparison.
TAMPERS = {
    "head-file-bytes": (_flip_byte, "is not the head file its head records"),
    "head-file-size": (
        lambda new_dir, config: _edit_head(
            new_dir, config, lambda stamps: stamps[table.HEAD_FILE_STAMP].update(size=1)
        ),
        "is not the head file its head records",
    ),
    "head-file-sha256": (
        lambda new_dir, config: _edit_head(
            new_dir, config, lambda stamps: stamps[table.HEAD_FILE_STAMP].update(sha256="0" * 64)
        ),
        "is not the head file its head records",
    ),
    "inputs-stamp": (
        lambda new_dir, config: _edit_head(
            new_dir, config, lambda stamps: stamps.update({table.INPUTS_STAMP: "fp-another-build"})
        ),
        "is stamped fp-edited where its head records fp-another-build",
    ),
}


def _unquoted(message: str) -> str:
    return message.replace("'", "").replace('"', "")


@pytest.mark.parametrize("tamper", sorted(TAMPERS))
def test_a_head_read_windows_head_refuses_is_one_the_crate_refuses(mini_builds, tmp_path, tamper):
    """The head file's bytes, its size or sha256 as the head records them, or the head's inputs stamp, each changed after the build committed them: `table.read_windows_head` refuses the head by the check the change fails, and the crate, which reads the build's certificates from it, refuses the diff by the same check, with the message that names the rebuild."""
    _accepted, edited, taken, _taken_edited = mini_builds
    new_dir = tmp_path / "build"
    shutil.copytree(edited, new_dir)
    change, check = TAMPERS[tamper]
    change(new_dir, "default")
    with pytest.raises(ValueError) as python:
        table.read_windows_head(new_dir, "default")
    assert check in _unquoted(str(python.value)), str(python.value)
    with pytest.raises(table_diff.TableDiffRefusal) as refused:
        _diffs(taken, new_dir, EDITED_SPEC)
    message = str(refused.value)
    assert message.startswith("the default windows head does not read (")
    assert check in _unquoted(message), message
    assert message.endswith("run `uv run python -m engine.pipeline.run_build`")


def test_a_head_whose_rules_are_not_the_tables_is_refused(mini_builds, tmp_path):
    """A head committed over rules that are not its settlement table's reads in `table.read_windows_head`, and the crate refuses it, since its certificates would be another table's."""
    _accepted, edited, taken, _taken_edited = mini_builds
    new_dir = tmp_path / "build"
    shutil.copytree(edited, new_dir)
    _drop_a_rule(new_dir, "default")
    _stamp, decision = table.read_windows_head(new_dir, "default")
    assert [rule.input_glyph for rule in decision.rules] != snapshot._rule_inputs(
        new_dir / "settlement-default.tsv"
    )
    with pytest.raises(table_diff.TableDiffRefusal) as refused:
        _diffs(taken, new_dir, EDITED_SPEC)
    assert str(refused.value) == (
        f"{new_dir}'s default settlement table and windows head hold different rules; "
        "run `uv run python -m engine.pipeline.run_build`"
    )


def _write_head(new_dir: Path, config: str, inputs: str, line: dict) -> None:
    """The build's windows head and head file for `config`, as `run_build.build_tables` commits them: the head line gzipped as the head file, and a head in the segment format whose stamps name it."""
    raw = gzip.compress(
        (f"# {table.WINDOWS_FORMAT}\t" + json.dumps(line, separators=(",", ":")) + "\n").encode(), mtime=0
    )
    table.windows_head_file(new_dir, config).write_bytes(raw)
    output = table.windows_output(config)
    stamps = {
        table.INPUTS_STAMP: inputs,
        table.TABLE_DIGEST_STAMP: "digest",
        table.HEAD_FILE_STAMP: {
            "name": table.windows_head_file(new_dir, config).name,
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
    }
    head = row_delta.Head(
        output,
        1,
        4,
        stamps,
        row_delta.Part(row_delta.base_name(output, 1), 1, "0" * 64, 1, 1),
        (),
        row_delta.MERGE_KEY,
    )
    table.windows_head_path(new_dir, config).write_text(json.dumps(head.document(), indent=1) + "\n")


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
        _write_head(new_dir, config, "stamp", line)
    return snapshot.Snapshot(old_dir, {"configs": list(tables)}), new_dir


# A certificate's tokens for each input of `SETTLEMENT_NEW`: a guard certificate, an empty token list, boundary labels around a rune, and a ligature beside a rune.
CERTIFICATE_TOKENS = {
    "qsIt": [snapshot.GUARD_MARKER, "ss03", "qsIt", "space"],
    "qsOy": [],
    "qsPea": ["uni200C", "qsPea", "periodcentered"],
    "qsTea": ["qsDay_qsUtter", "qsTea"],
}


def _spelled(tokens: list[str]) -> tuple[int, ...] | None:
    """The text `snapshot.certificates_of` gives a rule's tokens: a guard certificate's after its marker and configuration, spelled by `snapshot.certificate_text`, and none for no token."""
    if tokens and tokens[0] == snapshot.GUARD_MARKER:
        tokens = tokens[2:]
    return snapshot.certificate_text(SPEC, tokens) if tokens else None


def test_the_tablediff_fixture_tables_give_their_entries_in_order(tmp_path):
    """`engine/test_review_tablediff.py`'s tables, in which ·Pea regroups, ·It changes, ·May goes and ·Oy arrives, and whose ·Pea slot lists `space uni200C` out of byte order: the changed entries first, then the regrouped, the removals and the additions, the regrouped entry pairing its removal and then its two additions, and the join rows' change and addition. The build's certificates are a guard certificate, an empty token list, boundary labels around a rune, and a ligature with its rune, and the crate spells each as `snapshot.certificate_text` does, a guard certificate less its marker and configuration and an empty list as no text."""
    accepted, new_dir = _write_snapshot_and_build(
        tmp_path,
        {"default": (SETTLEMENT_OLD, SETTLEMENT_NEW, JOINS_OLD, JOINS_NEW)},
        CERTIFICATE_TOKENS.__getitem__,
    )
    (diff,) = _diffs(accepted, new_dir, SPEC)
    inputs = [line.split("\t")[0] for line in SETTLEMENT_NEW.splitlines()[2:] if line]
    assert diff.new_certificates == [(name, _spelled(CERTIFICATE_TOKENS[name])) for name in inputs]
    spelled = dict(diff.new_certificates)
    assert spelled["qsOy"] is None and spelled["qsIt"] == snapshot.certificate_text(SPEC, ["qsIt", "space"])
    assert [(entry.bucket, entry.key.input) for entry in diff.settlement] == [
        ("changed", "qsIt"),
        ("regrouped", "qsPea"),
        ("removed", "qsMay"),
        ("added", "qsOy"),
    ]
    assert [member.bucket for member in diff.settlement[1].paired] == ["removed", "added", "added"]
    assert [(entry.bucket, entry.key.left) for entry in diff.joins] == [
        ("changed", "qsTea.half.ex-y5"),
        ("added", "qsOy.sole.ex-y0"),
    ]


def test_the_spec_is_loaded_only_when_a_settlement_row_changed(tmp_path, monkeypatch):
    """The caller asks the binary without the spec first: a diff with no change never calls `spec_of`, one whose joins alone changed calls it for that configuration but writes no dump, and one whose settlement changed writes the dump once and asks again from that configuration."""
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
    diffs = list(table_diff.config_diffs(accepted, new_dir, spec_of, configs=("default",)))
    assert diffs == [] and calls == [] and dumps == []
    diffs = list(table_diff.config_diffs(accepted, new_dir, spec_of, configs=("default", "ss03")))
    assert [diff.config for diff in diffs] == ["ss03"] and calls == ["spec"] and dumps == []
    calls.clear()
    diffs = list(table_diff.config_diffs(accepted, new_dir, spec_of, configs=("ss03", "ss05", "default")))
    assert [diff.config for diff in diffs] == ["ss03", "ss05"]
    assert dumps == [SPEC] and calls == ["spec", "spec", "spec"]
    inputs = [line.split("\t")[0] for line in SETTLEMENT_NEW.splitlines()[2:] if line]
    assert diffs[1].new_certificates == [(name, None) for name in inputs]


def _refused_build(tmp_path: Path) -> tuple[snapshot.Snapshot, Path]:
    return _write_snapshot_and_build(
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


REBUILD = "; rebuild it with `uv run python -m engine.pipeline.run_build`"


def test_a_refusal_is_the_binary_s_one_line_message_and_what_mends_it(tmp_path):
    """A table the binary refuses ends the diff with `TableDiffRefusal` carrying the binary's message, which names the file and the line, and what mends a file of that side: a build's table is rebuilt, and a snapshot's is taken again."""
    accepted, new_dir = _refused_build(tmp_path)
    with pytest.raises(table_diff.TableDiffRefusal) as refused:
        _diffs(accepted, new_dir, SPEC)
    message = str(refused.value)
    assert (
        message
        == f'{new_dir}/settlement-default.tsv: line 5: the joint flag is "maybe", not joint or -{REBUILD}'
    )
    accepted, new_dir = _write_snapshot_and_build(
        tmp_path / "snapshot-side",
        {"default": (SETTLEMENT_OLD, SETTLEMENT_NEW, JOINS_OLD, JOINS_NEW)},
        lambda name: [],
    )
    snapshot_joins = accepted.joins_path("default")
    snapshot_joins.write_bytes(gzip.compress(JOINS_OLD.replace("\ty5\t0\n", "\ty5\t+0\n").encode(), mtime=0))
    with pytest.raises(table_diff.TableDiffRefusal) as refused:
        _diffs(accepted, new_dir, SPEC)
    message = str(refused.value)
    assert message.startswith(f"{snapshot_joins}: line 4: ") and message.endswith("; take the snapshot again")
    assert "\n" not in message


def test_a_refusal_that_says_what_mends_it_or_names_no_side_s_file_is_the_binary_s_alone(tmp_path):
    accepted = snapshot.Snapshot(tmp_path / "snap", {"configs": []})
    said = "the default windows head does not read (x); run `uv run python -m engine.pipeline.run_build`"
    assert table_diff._remedied(said, accepted, tmp_path / "build") == said
    assert table_diff._remedied("the request does not read", accepted, tmp_path / "build") == (
        "the request does not read"
    )
    assert table_diff._remedied(
        f"{tmp_path}/build/joins-ss03.tsv: line 2: x", accepted, tmp_path / "build"
    ) == (f"{tmp_path}/build/joins-ss03.tsv: line 2: x{REBUILD}")


def test_the_corpus_build_and_the_accept_s_sweep_refuse_with_the_binary_s_message(tmp_path):
    """The corpus build turns a refusal into its exit with the refusal's message, and the accept's sweep into a `SweepError` with it, which the accept prints as a refusal: both name the refused file and what mends it."""
    accepted, new_dir = _refused_build(tmp_path)
    expected = f'{new_dir}/settlement-default.tsv: line 5: the joint flag is "maybe", not joint or -{REBUILD}'
    fonts = diff_units.Fonts(*(FIXTURE_FONT,) * 2)
    with pytest.raises(SystemExit) as exited:
        build.table_diff_units(accepted, new_dir, fonts, SPEC)
    assert str(exited.value) == expected
    with pytest.raises(accept_sweep.SweepError) as refused:
        accept_sweep.plan(accepted, new_dir, spec=SPEC, diff=lambda *_args: pytest.fail("a window diff"))
    assert str(refused.value) == expected


def test_a_refusal_after_a_yield_ends_the_diff_there(tmp_path):
    """The configurations the binary answered before it refused are yielded first, and the refusal is raised at the next."""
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
    diffs = table_diff.config_diffs(accepted, new_dir, lambda: SPEC)
    first = next(diffs)
    assert first.config == "default" and [entry.bucket for entry in first.joins] == ["changed"]
    with pytest.raises(
        table_diff.TableDiffRefusal, match="settlement-ss03.tsv: line 5: the joint flag .*rebuild it with"
    ):
        next(diffs)


class _ScriptedBinary:
    """Stands in for the binary in `table_diff._answers`: each spawn answers the next of `runs`, each its stdout lines, its stderr and its exit status, after reading the request. `arguments` holds each spawn's arguments."""

    SCRIPT = "import sys, json; run = json.loads(sys.argv[1]); sys.stdin.read(); sys.stdout.write(''.join(line + '\\n' for line in run[0])); sys.stderr.write(run[1]); sys.exit(run[2])"

    def __init__(self, monkeypatch, runs):
        self.runs = list(runs)
        self.arguments: list[list[str]] = []
        monkeypatch.setattr(table_diff.sweep_binary, "ensure_built", lambda: None)
        monkeypatch.setattr(table_diff.sweep_binary, "spawn", self.spawn)

    def spawn(self, arguments, *, stdin):
        self.arguments.append(list(arguments))
        run = self.runs.pop(0)
        return subprocess.Popen(
            [sys.executable, "-c", self.SCRIPT, json.dumps(run)],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )


FORMAT_LINE = json.dumps({"format": table_diff.ANSWER_FORMAT})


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
    diffs = list(table_diff.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03", "ss05")))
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
    with pytest.raises(table_diff.TableDiffAnswerError, match=message):
        list(table_diff.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03")))


def test_an_exit_of_1_is_a_refusal_with_the_binary_s_message(tmp_path, monkeypatch):
    _ScriptedBinary(
        monkeypatch, [([FORMAT_LINE, _changed("default")], "ams-sweep: a table that does not read\n", 1)]
    )
    accepted = snapshot.Snapshot(tmp_path, {"configs": []})
    diffs = table_diff.config_diffs(accepted, tmp_path, lambda: SPEC, ("default", "ss03"))
    assert next(diffs).config == "default"
    with pytest.raises(table_diff.TableDiffRefusal, match="^a table that does not read$"):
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
    deep = [
        "removed",
        ["qsTea", ["b"], ["l1"], ["l2"], ["l3a", "l3b"], ["l4"]],
        ["qsTea.x", True, ""],
        None,
        [],
    ]
    diff = table_diff._config_diff(
        "default",
        _record(
            settlement=[["regrouped", REMOVAL[1], None, None, [REMOVAL, ADDITION]], deep],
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
    assert diff.settlement[1].key == tablediff.SettlementKey(
        "default",
        "qsTea",
        frozenset({"b"}),
        frozenset({"l1"}),
        frozenset({"l2"}),
        frozenset({"l3a", "l3b"}),
        frozenset({"l4"}),
    )
    assert diff.settlement[1].old == tablediff.SettlementValue("qsTea.x", True, "")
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
    with pytest.raises(table_diff.TableDiffAnswerError):
        table_diff._config_diff("default", _record(**fields), held=True)


def test_the_decoder_refuses_old_certificates_for_a_configuration_the_snapshot_lacks():
    with pytest.raises(table_diff.TableDiffAnswerError, match="does not hold"):
        table_diff._config_diff("default", _record(settlement=[ADDITION], old=[["qsPea", None]]), held=False)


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
    with pytest.raises(table_diff.TableDiffAnswerError):
        table_diff._config_line(line)


def test_the_request_names_the_snapshot_s_files_only_for_a_configuration_it_holds(tmp_path):
    accepted = snapshot.Snapshot(tmp_path / "snap", {"configs": ["default"]})
    document = table_diff.request_document(accepted, tmp_path / "build", ("default", "ss03"))
    assert document["format"] == table_diff.REQUEST_FORMAT
    first, second = document["configs"]
    assert first["old"]["certificates"] == str(tmp_path / "snap" / snapshot.certificates_name("default"))
    assert second["old"] is None
    assert second["new"]["head"] == str(table.windows_head_path(tmp_path / "build", "ss03"))
    assert second["new"]["head_file"] == str(table.windows_head_file(tmp_path / "build", "ss03"))
