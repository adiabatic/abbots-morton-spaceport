"""The Python side of the review corpus's table diff, which the sweep binary runs (`ams-sweep table-diff`, whose module docstring in `engine/sweep-rs/src/table_diff.rs` specifies the diff, its request and its answer): `config_diffs` writes the request, runs the binary and decodes its answer strictly into each changed configuration's `ConfigDiff`, holding `tablediff.SettlementDiffEntry` and `tablediff.JoinDiffEntry` entries and the certificates of both tables' rules. The corpus build (`build.table_diff_units`) and the accept's sweep (`accept_sweep.plan`) read their diffs from it.

`config_diffs` writes the request (`request_document`) from the snapshot, which `snapshot.load` has checked, and the build directory, so every file name stays on this side, and reads the answer a line at a time, yielding each configuration while the binary diffs the next. It asks the binary first without a spec. The answer stops at the first configuration whose build certificates need spelling, and `config_diffs` then calls `spec_of()`, writes the spec's dump (`kernel_io.write_spec`) into a scratch directory it removes when it ends, and asks again from that configuration with it, so the spec is loaded only when a settlement row changed. It calls `spec_of()` for each changed configuration before yielding it.

A refusal by the binary, an input its docstring does not admit, exits it 1, and `config_diffs` raises `TableDiffRefusal` with its one-line message, which names the file and what is wrong in it. Three of the binary's refusals say what mends them: a windows head that does not read and a build whose settlement table and windows head hold different rules name the rebuild, and a snapshot whose certificates do not count its rules names a new snapshot. To any other refusal of a build's file or a snapshot's, `config_diffs` adds the same (`_remedied`), so every caller prints one message. Each caller turns the refusal into its own: the corpus build exits with it and the accept's sweep refuses with it. An answer that is not the one the docstring specifies, a usage error and any other failure of the binary raise `TableDiffAnswerError`, a `sweep_binary.SweepRunError`.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import kernel_io, table
from engine.review import snapshot, tablediff
from engine.tools import sweep_binary
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The request's and the answer's `format` values, `table_diff.rs`'s `REQUEST_FORMAT` and `ANSWER_FORMAT`.
REQUEST_FORMAT = "ams-table-diff-request/1"
ANSWER_FORMAT = "ams-table-diff/1"
# The states of a configuration's answer line, in `table_diff.rs`'s words.
SETTLED_STATES = ("absent", "same", "unchanged")
UNSPELLED = "unspelled"
CHANGED = "changed"
_STATE_KEYS = frozenset({"config", "state"})
_CHANGED_KEYS = frozenset({"config", "state", "settlement", "joins", "old", "new"})
_JOIN_BUCKETS = frozenset({"added", "removed", "changed"})
_MAX_CODE_POINT = 0x10FFFF


class TableDiffAnswerError(sweep_binary.SweepRunError):
    """`table-diff` answered something other than what `table_diff.rs` specifies, or failed other than by refusing its input."""


class TableDiffRefusal(RuntimeError):
    """`table-diff` refused an input it does not read: a table, a certificates file, a windows head or head file that is not what `table_diff.rs` describes, or a snapshot or build whose parts do not agree. The message is the binary's one line."""


@dataclass(frozen=True)
class ConfigDiff:
    """One settled configuration's row diff between a snapshot and a build (`config_diffs`): its changed settlement and join rows, and the certificates of both tables' rules, each an (input label, certificate text) pair per rule in rule order, the build's only when a settlement row changed. `new_outcomes` pairs each of the build's rules' outcome with its certificate's text, for the glyph bucket, and is empty where `new_certificates` is."""

    config: str
    settlement: list[tablediff.SettlementDiffEntry]
    joins: list[tablediff.JoinDiffEntry]
    old_certificates: list[tuple[str, tuple[int, ...] | None]]
    new_certificates: list[tuple[str, tuple[int, ...] | None]]
    new_outcomes: list[tuple[str, tuple[int, ...] | None]]


def request_document(accepted: snapshot.Snapshot, new_dir: Path, configs: Sequence[str]) -> dict:
    """The request for `configs`, in order: each configuration's snapshot files where `accepted` holds it (`snapshot.settlement_name`, `joins_name`, `certificates_name`), and the build's two tables, windows head and head file under `new_dir`, the head and head file named as `table.read_windows_head` names them."""
    new_dir = Path(new_dir)
    return {
        "format": REQUEST_FORMAT,
        "configs": [
            {
                "config": config,
                "old": (
                    {
                        "settlement": str(accepted.settlement_path(config)),
                        "joins": str(accepted.joins_path(config)),
                        "certificates": str(accepted.directory / snapshot.certificates_name(config)),
                    }
                    if config in accepted.configs
                    else None
                ),
                "new": {
                    "settlement": str(new_dir / f"settlement-{config}.tsv"),
                    "joins": str(new_dir / f"joins-{config}.tsv"),
                    "head": str(table.windows_head_path(new_dir, config)),
                    "head_file": str(table.windows_head_file(new_dir, config)),
                },
            }
            for config in configs
        ],
    }


def config_diffs(
    accepted: snapshot.Snapshot,
    new_dir: Path,
    spec_of: Callable[[], Any],
    configs: Sequence[str] = tablediff.SETTLED_CONFIGS,
    peaks: list[ReapedPeaks] | None = None,
) -> Iterator[ConfigDiff]:
    """Diff `configs` between `accepted` and `new_dir`, every settled configuration by default, in the binary and yield each configuration whose rows changed, in order (the module docstring). A configuration whose two tables hold the same bytes on both sides is passed over unparsed. `peaks`, when given, gets each process's peaks as it ends, one process or two. Raises `TableDiffRefusal` for an input the binary refuses, after yielding the configurations it answered before it, its message carrying what mends it (`_remedied`)."""
    remaining = list(configs)
    spec_path: Path | None = None
    with contextlib.ExitStack() as scratch:
        while remaining:
            document = request_document(accepted, new_dir, remaining)
            stopped_at: str | None = None
            answered = 0
            answers = _answers(document, spec_path, peaks)
            while True:
                try:
                    config, record = next(answers)
                except StopIteration:
                    break
                except TableDiffRefusal as refusal:
                    raise TableDiffRefusal(_remedied(str(refusal), accepted, new_dir)) from None
                if answered == len(remaining) or config != remaining[answered]:
                    expected = remaining[answered] if answered < len(remaining) else "nothing"
                    raise TableDiffAnswerError(
                        f"table-diff answered {config!r} where {expected!r} comes next"
                    )
                answered += 1
                state = record["state"]
                if state == UNSPELLED:
                    if spec_path is not None:
                        raise TableDiffAnswerError(
                            f"table-diff left {config} unspelled with the spec in hand"
                        )
                    stopped_at = config
                    continue
                if state == CHANGED:
                    spec_of()
                    yield _config_diff(config, record, held=config in accepted.configs)
            if stopped_at is None:
                if answered != len(remaining):
                    raise TableDiffAnswerError(
                        f"table-diff answered {answered} of the {len(remaining)} configurations it was asked for"
                    )
                return
            if answered != remaining.index(stopped_at) + 1:
                raise TableDiffAnswerError(f"table-diff answered past {stopped_at}, which it left unspelled")
            directory = Path(scratch.enter_context(tempfile.TemporaryDirectory(prefix="table-diff-spec-")))
            spec_path = directory / "spec.json"
            kernel_io.write_spec(spec_of(), spec_path)
            remaining = remaining[remaining.index(stopped_at) :]


# What the binary's refusals that name their mend say to do, so `_remedied` adds nothing to them.
_REMEDIES = ("run `uv run python -m engine.pipeline.run_build`", "take the snapshot again")


def _remedied(message: str, accepted: snapshot.Snapshot, new_dir: Path) -> str:
    """The binary's refusal with what mends it where its own message says nothing: a refused file of the build is mended by rebuilding the build, and one of the snapshot by taking the snapshot again. A message that names a file of neither, or already says what mends it, is the binary's alone."""
    if any(remedy in message for remedy in _REMEDIES):
        return message
    sides = (
        (f"{accepted.directory}/", "take the snapshot again"),
        (f"{new_dir}/", "rebuild it with `uv run python -m engine.pipeline.run_build`"),
    )
    for directory, remedy in sorted(sides, key=lambda side: -len(side[0])):
        if directory in message:
            return f"{message}; {remedy}"
    return message


def _answers(
    document: dict, spec_path: Path | None, peaks: list[ReapedPeaks] | None = None
) -> Iterator[tuple[str, dict]]:
    """Run `table-diff` over `document`, on its standard input, and yield each configuration's answer line, checked for its keys and state, as it arrives. An answer whose first line is not the format's, a line that is not a JSON object of a configuration's keys, an `unspelled` line that is not the last, and anything on stderr after a clean exit raise `TableDiffAnswerError`; an exit of 1 raises `TableDiffRefusal` with the binary's message. The process's peaks are read as it is reaped (`peak_rss.reap_peaks_bytes`) and appended to `peaks` when it is given. A caller that stops reading kills the binary."""
    sweep_binary.ensure_built()
    arguments = ["table-diff", "-"]
    if spec_path is not None:
        arguments.append(f"--spec={spec_path}")
    process = sweep_binary.spawn(arguments, stdin=subprocess.PIPE)
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    stdout, stderr = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stderr.read()), daemon=True)
    reader.start()
    with stdout, stderr:
        try:
            try:
                process.stdin.write((json.dumps(document, separators=(",", ":")) + "\n").encode())
                process.stdin.close()
            except BrokenPipeError:
                pass
            first = stdout.readline()
            if first:
                if _json_line(first) != {"format": ANSWER_FORMAT}:
                    raise TableDiffAnswerError(f"table-diff's answer opens with {first[:200]!r}")
                stopped = False
                for raw in stdout:
                    if stopped:
                        raise TableDiffAnswerError(
                            "table-diff answered past a configuration it left unspelled"
                        )
                    record = _config_line(_json_line(raw))
                    stopped = record["state"] == UNSPELLED
                    yield record["config"], record
            reaped = reap_peaks_bytes(process)
            if peaks is not None:
                peaks.append(reaped)
            returncode = process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        reader.join()
    errors = (taken[0] if taken else b"").decode(errors="replace").strip()
    if returncode == 1:
        raise TableDiffRefusal(errors.removeprefix("ams-sweep: "))
    if returncode != 0:
        raise TableDiffAnswerError(f"the sweep binary exited {returncode} on table-diff: {errors}")
    if errors:
        raise TableDiffAnswerError(f"the sweep binary wrote to stderr on a clean table-diff exit: {errors}")
    if not first:
        raise TableDiffAnswerError("table-diff answered nothing")


def _json_line(raw: bytes) -> object:
    if not raw.endswith(b"\n"):
        raise TableDiffAnswerError("table-diff's answer ends without a newline")
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise TableDiffAnswerError(f"a table-diff answer line is not JSON: {error}") from None


def _config_line(record: object) -> dict:
    """An answer line as a configuration's record: a state line holds the configuration and its state, and a changed one also its entries and certificates."""
    if not isinstance(record, dict) or not isinstance(record.get("config"), str) or not record["config"]:
        raise TableDiffAnswerError(f"a table-diff answer line names no configuration: {str(record)[:200]}")
    state = record.get("state")
    expected = _CHANGED_KEYS if state == CHANGED else _STATE_KEYS
    if state not in (*SETTLED_STATES, UNSPELLED, CHANGED) or record.keys() != expected:
        raise TableDiffAnswerError(
            f"table-diff's answer for {record['config']} has the state {state!r} and the keys {sorted(record)}"
        )
    return record


class _Refused(Exception):
    """A part of an answer line that is not what `table_diff.rs` specifies."""


def _need(condition: object, message: str) -> None:
    if not condition:
        raise _Refused(message)


def _string(value: object, what: str, *, empty: bool = False) -> str:
    _need(isinstance(value, str) and (empty or value), f"{what} is not a non-empty string")
    assert isinstance(value, str)
    return value


def _integer(value: object, what: str) -> int:
    _need(type(value) is int, f"{what} is not an integer")
    assert isinstance(value, int)
    return value


def _list(value: object, what: str, length: int | None = None) -> list:
    _need(
        isinstance(value, list) and (length is None or len(value) == length),
        f"{what} is not a list of {length or 'any number of'} items",
    )
    assert isinstance(value, list)
    return value


def _slot(value: object, what: str) -> frozenset[str] | None:
    if value is None:
        return None
    members = [_string(member, what) for member in _list(value, what)]
    _need(members and members == sorted(set(members)), f"{what} is not its members once each in byte order")
    return frozenset(members)


def _settlement_key(value: object, config: str) -> tablediff.SettlementKey:
    fields = _list(value, "a settlement key", 6)
    input_glyph = _string(fields[0], "a settlement key's input")
    slots = [_slot(slot, f"{input_glyph}'s slot") for slot in fields[1:]]
    return tablediff.SettlementKey(config, input_glyph, *slots)


def _settlement_value(value: object) -> tablediff.SettlementValue | None:
    if value is None:
        return None
    outcome, joint, provenance = _list(value, "a settlement value", 3)
    _need(type(joint) is bool, "a settlement value's joint flag is not a boolean")
    return tablediff.SettlementValue(
        outcome=_string(outcome, "an outcome"),
        joint=joint,
        provenance=_string(provenance, "a provenance", empty=True),
    )


def _settlement_entry(value: object, config: str, *, member: bool = False) -> tablediff.SettlementDiffEntry:
    """One settlement entry, `[bucket, key, old, new, paired]`, checked for what its bucket implies: a changed entry's values differ in outcome or joint flag and a provenance-only entry's only in provenance, a removal has only an old value and an addition only a new one, and a regrouped entry, never a member itself, has no value and pairs one or more removals then one or more additions of its input, its key the first removal's."""
    bucket, key_value, old_value, new_value, paired_value = _list(value, "a settlement entry", 5)
    _need(bucket in tablediff.DIFF_BUCKETS, f"{bucket!r} is not a bucket")
    key = _settlement_key(key_value, config)
    old, new = _settlement_value(old_value), _settlement_value(new_value)
    members = tuple(
        _settlement_entry(item, config, member=True)
        for item in _list(paired_value, "a regrouped entry's members")
    )
    if bucket == "regrouped":
        _need(not member and old is None and new is None, "a regrouped entry carries a value or is a member")
        buckets = [entry.bucket for entry in members]
        removals = buckets.count("removed")
        _need(
            removals
            and len(buckets) > removals
            and buckets == ["removed"] * removals + ["added"] * (len(buckets) - removals),
            "a regrouped entry does not pair removals and then additions",
        )
        _need(all(entry.key.input == key.input for entry in members), "a regrouped entry pairs other inputs")
        _need(members[0].key == key, "a regrouped entry's key is not its first removal's")
    else:
        _need(not members, f"a {bucket} entry has members")
        if bucket == "removed":
            _need(old is not None and new is None, "a removal does not carry only its old value")
        elif bucket == "added":
            _need(old is None and new is not None, "an addition does not carry only its new value")
        else:
            _need(
                old is not None and new is not None and old != new,
                f"a {bucket} entry does not carry two values",
            )
            assert old is not None and new is not None
            behavior_same = (old.outcome, old.joint) == (new.outcome, new.joint)
            _need(
                behavior_same == (bucket == "provenance-only"),
                f"a {bucket} entry's values are not its bucket's",
            )
    return tablediff.SettlementDiffEntry(
        bucket=bucket, config=config, key=key, old=old, new=new, paired=members
    )


def _join_value(value: object) -> tablediff.JoinValue | None:
    if value is None:
        return None
    junction, extension = _list(value, "a join value", 2)
    return tablediff.JoinValue(_string(junction, "a junction"), _integer(extension, "an extension"))


def _join_entry(value: object, config: str) -> tablediff.JoinDiffEntry:
    bucket, key_value, old_value, new_value = _list(value, "a join entry", 4)
    _need(bucket in _JOIN_BUCKETS, f"{bucket!r} is not a join bucket")
    left, right = (_string(cell, "a join key's cell") for cell in _list(key_value, "a join key", 2))
    old, new = _join_value(old_value), _join_value(new_value)
    sides = {"removed": (True, False), "added": (False, True), "changed": (True, True)}[bucket]
    _need(
        (old is not None, new is not None) == sides,
        f"a {bucket} join entry does not carry its bucket's values",
    )
    _need(bucket != "changed" or old != new, "a changed join entry's values are the same")
    return tablediff.JoinDiffEntry(
        bucket=bucket, config=config, key=tablediff.JoinKey(config, left, right), old=old, new=new
    )


def _text(value: object) -> tuple[int, ...] | None:
    if value is None:
        return None
    points = tuple(_integer(point, "a code point") for point in _list(value, "a certificate's text"))
    _need(all(0 <= point <= _MAX_CODE_POINT for point in points), "a certificate's text holds no code point")
    return points


def _config_diff(config: str, record: dict, *, held: bool) -> ConfigDiff:
    """A changed configuration's answer line as a `ConfigDiff`. Its old certificates are none where the snapshot does not hold the configuration, and its new ones none where no settlement row changed."""
    try:
        settlement = [_settlement_entry(item, config) for item in _list(record["settlement"], "settlement")]
        joins = [_join_entry(item, config) for item in _list(record["joins"], "joins")]
        _need(settlement or joins, "a changed configuration has no entry")
        old_certificates: list[tuple[str, tuple[int, ...] | None]] = []
        for item in _list(record["old"], "old"):
            label, text = _list(item, "an old certificate", 2)
            old_certificates.append((_string(label, "a rule's input"), _text(text)))
        _need(held or not old_certificates, "a configuration the snapshot does not hold has old certificates")
        new_certificates: list[tuple[str, tuple[int, ...] | None]] = []
        new_outcomes: list[tuple[str, tuple[int, ...] | None]] = []
        for item in _list(record["new"], "new"):
            label, outcome, text = _list(item, "a new certificate", 3)
            points = _text(text)
            new_certificates.append((_string(label, "a rule's input"), points))
            new_outcomes.append((_string(outcome, "a rule's outcome"), points))
        _need(
            settlement or not new_certificates,
            "a configuration whose settlement rows did not change has new certificates",
        )
    except (_Refused, ValueError, TypeError) as error:
        raise TableDiffAnswerError(f"table-diff's {config} answer: {error}") from None
    return ConfigDiff(config, settlement, joins, old_certificates, new_certificates, new_outcomes)
