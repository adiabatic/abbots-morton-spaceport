"""The parity harness between the two implementations of the review corpus's table diff: Python's, `build.config_diffs` over `engine/review/tablediff.py` and `snapshot.Snapshot`'s readers, and the sweep crate's, `table_diff_exec.config_diffs` over `ams-sweep table-diff` (`engine/sweep-rs/src/table_diff.rs`). `engine/test_table_diff_parity.py` runs it.

`run_both` runs both over one snapshot and build, and `differences` names where their outcomes break the parity rules:

- Where both answer, they answer the same `ConfigDiff`s, entry for entry and certificate for certificate, in the same order.
- Over inputs in the form the kernel and `snapshot.take` write, both answer.
- Where the crate refuses and Python answers, the input is one that `table_diff.rs`'s section "Where the Python implementation differs" lists as refused there and read by Python.
- Where Python refuses, raising anything, the crate refuses too, exiting 1 (`SystemExit` from `table_diff_exec`), but for the one input that section names as read there and refused by Python: a head line whose values of the keys the crate does not read are not the shapes `table._windows_of` builds from.

`write_case` writes a random small snapshot and build: every settled configuration or some of them, reordered slot members and a `-` member, rows moved between buckets and within a table, provenance-only changes, rows only one side has, tables the same on both sides, labels and provenance holding quotation marks, backslashes, control characters, U+2028 and code points outside the Basic Multilingual Plane (some sorting one way by code point and the other in UTF-16), extensions far from zero within 64 bits, tables without their final newline, gzip files of several members or with every optional header field, heads with segments under any generation, guard certificates holding their marker alone, and snapshot certificates with an empty text. A flawed case also writes one flaw from `FLAWS` into one file of one configuration, which it makes the snapshot hold and the build change, so both implementations read every file of it; `FLAWS` gives, for each flaw, what each implementation must make of it (`ANSWERS`, `REFUSES` or `EITHER`). `fuzz` runs many cases. `real` runs both over a checkout's accepted snapshot and its build, or another snapshot's tables standing in for a build (`build_from_snapshot`), and prints each configuration's counts and both implementations' times.

Usage:
    uv run python -m engine.tools.table_diff_parity real [--root <checkout>] [--snapshot <dir>] [--new <dir> | --new-from-snapshot <dir>] [--scratch <dir>]
    uv run python -m engine.tools.table_diff_parity fuzz [--trials N] [--seed S] [--scratch <dir>] [--each-flaw]
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import random
import shutil
import struct
import sys
import tempfile
import time
import zlib
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from engine.pipeline import fixtures, row_delta, table
from engine.review import build, snapshot, tablediff
from engine.tools import table_diff_exec

REPO_ROOT = Path(__file__).resolve().parents[2]

# What one implementation makes of a case: it answers, it refuses, or either is within the rules.
ANSWERS = "answers"
REFUSES = "refuses"
EITHER = "either"


@dataclasses.dataclass
class Outcome:
    """What one implementation made of a snapshot and a build: its diffs, or its refusal's message, and how long it took."""

    diffs: list[build.ConfigDiff] | None
    refusal: str | None
    seconds: float

    @property
    def verdict(self) -> str:
        return ANSWERS if self.diffs is not None else REFUSES


def python_outcome(accepted: snapshot.Snapshot, new_dir: Path, spec_of: Callable[[], Any]) -> Outcome:
    """`build.config_diffs`, every configuration, or whatever it raised as its refusal."""
    start = time.perf_counter()
    try:
        diffs = list(build.config_diffs(accepted, Path(new_dir), spec_of))
    except (SystemExit, Exception) as error:
        return Outcome(None, f"{type(error).__name__}: {error}", time.perf_counter() - start)
    return Outcome(diffs, None, time.perf_counter() - start)


def crate_outcome(accepted: snapshot.Snapshot, new_dir: Path, spec_of: Callable[[], Any]) -> Outcome:
    """`table_diff_exec.config_diffs`, every configuration, or the binary's refusal. An answer the decoder refuses is a failure of the crate, not a refusal, and propagates."""
    start = time.perf_counter()
    try:
        diffs = list(table_diff_exec.config_diffs(accepted, Path(new_dir), spec_of))
    except SystemExit as error:
        return Outcome(None, str(error), time.perf_counter() - start)
    return Outcome(diffs, None, time.perf_counter() - start)


def run_both(
    accepted: snapshot.Snapshot, new_dir: Path, spec_of: Callable[[], Any]
) -> tuple[Outcome, Outcome]:
    return python_outcome(accepted, new_dir, spec_of), crate_outcome(accepted, new_dir, spec_of)


def _first_difference(name: str, ours: Sequence, theirs: Sequence) -> str | None:
    if list(ours) == list(theirs):
        return None
    if len(ours) != len(theirs):
        return f"{name}: Python has {len(ours)}, the crate {len(theirs)}"
    index = next(index for index, (left, right) in enumerate(zip(ours, theirs)) if left != right)
    return f"{name}[{index}]: Python has {ours[index]!r}, the crate {theirs[index]!r}"


def differences(python: Outcome, crate: Outcome, expected: tuple[str, str] | None = None) -> list[str]:
    """Where the two outcomes break the parity rules (the module docstring), each named in a line; none when they keep them. `expected` is what each must make of the inputs, Python's then the crate's, each `ANSWERS`, `REFUSES` or `EITHER`; without it the two must agree, answering or refusing alike."""
    found: list[str] = []
    if expected is None:
        if python.verdict != crate.verdict:
            found.append(
                f"Python {python.verdict} and the crate {crate.verdict}: {python.refusal or crate.refusal}"
            )
    else:
        for name, outcome, wanted in (("Python", python, expected[0]), ("the crate", crate, expected[1])):
            if wanted != EITHER and outcome.verdict != wanted:
                found.append(f"{name} {outcome.verdict} where it {wanted}: {outcome.refusal}")
    if python.diffs is None or crate.diffs is None:
        return found
    configs = [diff.config for diff in python.diffs]
    if configs != [diff.config for diff in crate.diffs]:
        return [
            *found,
            f"Python's changed configurations are {configs}, the crate's {[d.config for d in crate.diffs]}",
        ]
    for ours, theirs in zip(python.diffs, crate.diffs):
        for field in dataclasses.fields(build.ConfigDiff):
            if field.name == "config":
                continue
            message = _first_difference(
                f"{ours.config}.{field.name}", getattr(ours, field.name), getattr(theirs, field.name)
            )
            if message is not None:
                found.append(message)
    return found


def summary(diff: build.ConfigDiff) -> str:
    """One changed configuration's counts: settlement entries and rows by bucket (a regrouped entry's rows are its members), join entries by bucket, and each side's certificates."""
    entries = Counter(entry.bucket for entry in diff.settlement)
    rows = Counter(entry.bucket for entry in diff.settlement for _member in (entry.paired or (entry,)))
    joins = Counter(entry.bucket for entry in diff.joins)
    return (
        f"settlement entries {dict(sorted(entries.items()))} (rows {sum(rows.values())}), "
        f"joins {dict(sorted(joins.items()))}, certificates old {len(diff.old_certificates)} new {len(diff.new_certificates)}"
    )


# ---------------------------------------------------------------- fuzzing

CONFIGS = tablediff.SETTLED_CONFIGS
# Labels holding what JSON escapes or a reader may mistake: a quotation mark, a backslash, control characters (not tab, newline or carriage return, which a table's form gives meaning), DEL, U+2028, and two letters outside ASCII that sort one way by code point, as both implementations sort, and the other in UTF-16 (U+FF5E against U+1F600).
SPECIAL = ('qs"Quote', "qs\\Back", "qs\x01Ctl", "qs\x0cFeed", "qs\x7fDel", "qs Sep", "qs～", "qs\U0001f600")
INPUTS = ("qsPea", "qsTea", "qsDay", "qsIt", "qsTea.noentry", "inputs", " ", *SPECIAL)
MEMBERS = (
    "space",
    "uni200C",
    "periodcentered",
    "#EDGE",
    "-",
    "qsTea.half.ex-y5",
    "qsOy.sole.ex-y0",
    "#C0123456789ab",
    *SPECIAL,
)
OUTCOMES = ("x.sole", "x.full", "x.half.en-y5", "x.full.locked", *SPECIAL)
PROVENANCE = (
    "",
    "glyph_data/runes/qsIt.yaml:policy.extend[0]",
    "a.yaml:p; b.yaml:q",
    'say "so"',
    "back\\slash \x02 and  ",
    "\U0001f600 astral",
)
CELLS = ("qsPea.full", "qsTea.half.ex-y5", "qsIt.sole", *SPECIAL[:4])
JUNCTIONS = ("break", "y5", "y0", "lig")
EXTENSIONS = (-2, -1, 0, 1, 2, 10**12, -(10**15), 2**63 - 1, -(2**63))
GUARD = snapshot.GUARD_MARKER
SPEC = fixtures.mini_spec()
TOKENS = (*SPEC.runes, "space", "uni200C", "periodcentered")
CODE_POINTS = (0, 32, 183, 8204, 58960, 58962, 0x1F600, 0x10FFFF)
SETTLEMENT_COLUMN_LINE = (
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance"
)

BOTH_REFUSE = (REFUSES, REFUSES)
CRATE_STRICTER = (EITHER, REFUSES)
PYTHON_STRICTER = (REFUSES, ANSWERS)
# Every flaw a case may write, with what each implementation must make of it, Python's then the crate's. The crate refuses all of them but `head-unread-key`, the one input `table_diff.rs` reads and Python refuses; Python refuses some, and reads the rest as that module's "Where the Python implementation differs" lists.
FLAWS: dict[str, tuple[str, str]] = {
    # In a table, the snapshot's or the build's.
    "field-count": BOTH_REFUSE,
    "duplicate-row": CRATE_STRICTER,
    "no-header": CRATE_STRICTER,
    "config-comment": CRATE_STRICTER,
    "empty-file": CRATE_STRICTER,
    "blank-line": CRATE_STRICTER,
    "whitespace-line": CRATE_STRICTER,
    "comment-line": CRATE_STRICTER,
    "column-line": CRATE_STRICTER,
    "hash-row": CRATE_STRICTER,
    "column-row": CRATE_STRICTER,
    "carriage-return": CRATE_STRICTER,
    "empty-field": CRATE_STRICTER,
    # In a settlement table alone.
    "reordered-duplicate": CRATE_STRICTER,
    "joint-flag": CRATE_STRICTER,
    "empty-member": CRATE_STRICTER,
    "duplicate-member": CRATE_STRICTER,
    # In a join table alone.
    "extension": CRATE_STRICTER,
    "extension-overflow": CRATE_STRICTER,
    # In the snapshot's certificates.
    "certificate-count": BOTH_REFUSE,
    "certificate-json": BOTH_REFUSE,
    "certificate-rule": CRATE_STRICTER,
    "certificate-field": CRATE_STRICTER,
    "certificate-text": CRATE_STRICTER,
    "certificate-under": CRATE_STRICTER,
    # In a gzip file: a snapshot file's for the first two, a snapshot file's or the head file's for the others.
    "gzip-corrupt": BOTH_REFUSE,
    "gzip-truncated": BOTH_REFUSE,
    "gzip-padding": CRATE_STRICTER,
    "gzip-header-crc": BOTH_REFUSE,
    # In the build's head or head file.
    "head-file-bytes": BOTH_REFUSE,
    "head-size": BOTH_REFUSE,
    "head-sha": BOTH_REFUSE,
    "head-missing": BOTH_REFUSE,
    "head-file-missing": BOTH_REFUSE,
    "head-segment-name": BOTH_REFUSE,
    "head-stamp": BOTH_REFUSE,
    "head-rules": BOTH_REFUSE,
    "head-extra-field": CRATE_STRICTER,
    "head-count-string": CRATE_STRICTER,
    "head-line-unterminated": CRATE_STRICTER,
    "head-line-extra": CRATE_STRICTER,
    "head-duplicate-key": CRATE_STRICTER,
    "head-config": CRATE_STRICTER,
    "head-no-certificates": CRATE_STRICTER,
    "head-certificates-short": CRATE_STRICTER,
    "head-certificates-long": CRATE_STRICTER,
    "head-rule-shape": CRATE_STRICTER,
    "head-unread-key": PYTHON_STRICTER,
    # In a certificate's tokens.
    "unknown-token": BOTH_REFUSE,
    "edge-token": BOTH_REFUSE,
}
_ANY_TABLE = frozenset(
    (
        "field-count",
        "duplicate-row",
        "no-header",
        "config-comment",
        "blank-line",
        "whitespace-line",
        "comment-line",
        "column-line",
        "hash-row",
        "column-row",
        "carriage-return",
        "empty-field",
    )
)
_SETTLEMENT_ONLY = frozenset(("reordered-duplicate", "joint-flag", "empty-member", "duplicate-member"))
_JOINS_ONLY = frozenset(("extension", "extension-overflow"))
# Malformed values of the head-line keys the crate does not read, each refused by `table._windows_of`.
_UNREAD_VALUES = (
    ("cells", [[1, 2]]),
    ("cells", [1]),
    ("deep_classes", [1]),
    ("imports", [1]),
    ("cited_provenance", 1),
    ("fold_order", 1),
    ("buckets", 1),
    ("zwnj_before", 1),
)

Slots = tuple[tuple[str, ...] | None, ...]


@dataclasses.dataclass
class Row:
    """A settlement row as a table writes it: its slots' members in written order."""

    input: str
    slots: Slots
    outcome: str
    joint: bool
    provenance: str

    def key(self) -> tuple:
        return (self.input, *(None if slot is None else frozenset(slot) for slot in self.slots))

    def line(self) -> str:
        slots = ("-" if slot is None else " ".join(slot) for slot in self.slots)
        return "\t".join((self.input, *slots, self.outcome, "joint" if self.joint else "-", self.provenance))


@dataclasses.dataclass
class Case:
    """One fuzz case's inputs: the snapshot, the build directory, the flaw written into one of their files or None, and the writer-shaped variants it wrote, counted."""

    accepted: snapshot.Snapshot
    new_dir: Path
    flaw: str | None
    variants: Counter


def _slots(rng: random.Random) -> Slots:
    slots: list[tuple[str, ...] | None] = []
    for chance in (0.7, 0.5, 0.3, 0.15, 0.1):
        members = tuple(rng.sample(MEMBERS, rng.randint(1, 3))) if rng.random() < chance else None
        # A slot of `-` alone is the unconstrained slot, not a slot holding `-`.
        slots.append(None if members == ("-",) else members)
    return tuple(slots)


def _unique(rows: list[Row]) -> list[Row]:
    seen: set[tuple] = set()
    kept = []
    for row in rows:
        if row.key() not in seen:
            seen.add(row.key())
            kept.append(row)
    return kept


def _fresh_row(rng: random.Random, input_glyph: str | None = None) -> Row:
    return Row(
        input_glyph or rng.choice(INPUTS),
        _slots(rng),
        rng.choice(OUTCOMES),
        rng.random() < 0.3,
        rng.choice(PROVENANCE),
    )


def _evolve(rng: random.Random, old: list[Row]) -> list[Row]:
    """The build's rows from the snapshot's: each row kept, changed in outcome or joint flag, changed in provenance alone, written with its members in another order, dropped, or moved to another slot set; new rows added, some for an input a dropped row had; and the order shuffled in some cases."""
    new: list[Row] = []
    for row in old:
        action = rng.choice(
            ("keep", "keep", "keep", "outcome", "joint", "provenance", "reorder", "drop", "reslot")
        )
        if action == "keep":
            new.append(dataclasses.replace(row))
        elif action == "outcome":
            new.append(
                dataclasses.replace(row, outcome=rng.choice([o for o in OUTCOMES if o != row.outcome]))
            )
        elif action == "joint":
            new.append(dataclasses.replace(row, joint=not row.joint))
        elif action == "provenance":
            new.append(
                dataclasses.replace(
                    row, provenance=rng.choice([p for p in PROVENANCE if p != row.provenance])
                )
            )
        elif action == "reorder":
            new.append(
                dataclasses.replace(
                    row,
                    slots=tuple(
                        None if slot is None else tuple(rng.sample(slot, len(slot))) for slot in row.slots
                    ),
                )
            )
        elif action == "reslot":
            new.append(dataclasses.replace(row, slots=_slots(rng)))
    for _ in range(rng.randint(0, 3)):
        new.append(
            _fresh_row(rng, rng.choice([row.input for row in old]) if old and rng.random() < 0.5 else None)
        )
    if rng.random() < 0.3:
        rng.shuffle(new)
    return _unique(new)


def _join_rows(rng: random.Random) -> dict[tuple[str, str], tuple[str, int]]:
    rows = {}
    for _ in range(rng.randint(0, 6)):
        rows[(rng.choice(CELLS), rng.choice(CELLS))] = (rng.choice(JUNCTIONS), rng.choice(EXTENSIONS))
    return rows


def _evolve_joins(rng: random.Random, old: dict) -> dict:
    new = {}
    for key, (junction, extension) in old.items():
        action = rng.choice(("keep", "keep", "junction", "extension", "drop"))
        if action == "keep":
            new[key] = (junction, extension)
        elif action == "junction":
            new[key] = (rng.choice(JUNCTIONS), extension)
        elif action == "extension":
            new[key] = (junction, rng.choice([value for value in EXTENSIONS if value != extension]))
    for key, value in _join_rows(rng).items():
        new.setdefault(key, value)
    if rng.random() < 0.3:
        items = list(new.items())
        rng.shuffle(items)
        new = dict(items)
    return new


def _settlement_text(config: str, rows: list[Row]) -> str:
    """A settlement table as `DecisionTable.write_tsv` writes one."""
    return f"# settlement table, config {config}\n{SETTLEMENT_COLUMN_LINE}\n" + "".join(
        row.line() + "\n" for row in rows
    )


def _joins_text(config: str, rows: dict) -> str:
    return table.join_tsv(
        config,
        [
            table.JoinRow(left, right, junction, extension)
            for (left, right), (junction, extension) in rows.items()
        ],
    )


def _tokens(rng: random.Random, config: str) -> list[str]:
    tokens = [rng.choice(TOKENS) for _ in range(rng.choice((0, 1, 2, 2, 3, 4)))]
    if rng.random() < 0.15:
        guard = [GUARD, rng.choice([c for c in CONFIGS if c != config])]
        tokens = rng.choice(([GUARD], guard, [*guard, *tokens]))
    return tokens


def _member(data: bytes, *, fields: bool = False, wrong_header_crc: bool = False) -> bytes:
    """`data` as one gzip member, with every optional header field when `fields` says so, its header CRC made wrong when `wrong_header_crc` does."""
    flags = 0x02 | 0x04 | 0x08 | 0x10 if fields else 0
    header = b"\x1f\x8b\x08" + bytes((flags,)) + b"\x00\x00\x00\x00\x00\xff"
    if fields:
        header += struct.pack("<H", 3) + b"xyz" + b"table.tsv\x00" + b"a comment\x00"
        header += struct.pack("<H", (zlib.crc32(header) & 0xFFFF) ^ (1 if wrong_header_crc else 0))
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    body = packer.compress(data) + packer.flush()
    return header + body + struct.pack("<II", zlib.crc32(data), len(data) & 0xFFFFFFFF)


def _gzipped(rng: random.Random, data: bytes, form: str) -> bytes:
    """`data` gzipped in `form`: one plain member, several members, one member with every optional header field, or one of the gzip flaws."""
    if form == "members":
        cuts = sorted(rng.randint(0, len(data)) for _ in range(rng.randint(1, 2)))
        bounds = [0, *cuts, len(data)]
        return b"".join(_member(data[start:end]) for start, end in zip(bounds, bounds[1:]))
    if form == "fields":
        return _member(data, fields=True)
    if form == "gzip-padding":
        return _member(data) + b"\x00" * rng.randint(1, 8)
    if form == "gzip-header-crc":
        return _member(data, fields=True, wrong_header_crc=True)
    if form == "gzip-corrupt":
        packed = bytearray(_member(data))
        packed[rng.randrange(10, len(packed) - 8)] ^= 1 << rng.randrange(8)
        return bytes(packed)
    if form == "gzip-truncated":
        packed = _member(data)
        return packed[: rng.randrange(10, len(packed) - 1)]
    return _member(data)


def _writer_form(rng: random.Random, variants: Counter) -> str:
    form = rng.choices(("plain", "members", "fields"), (0.7, 0.15, 0.15))[0]
    variants[f"gzip {form}"] += 1
    return form


def _write_head(
    new_dir: Path,
    config: str,
    inputs: str,
    line: dict,
    *,
    rng: random.Random | None = None,
    flaw: str | None = None,
    gzip_form: str = "plain",
    generation: int = 1,
    segments: int = 0,
) -> None:
    """The build's windows head and head file for `config`, as `run_build.build_tables` commits them: the head line gzipped in `gzip_form` as the head file, and a head in the segment format at `generation` with `segments` segments, whose stamps name the head file. `flaw`, when it is one of the head's or the head file's, is written into them."""
    rng = rng or random.Random(0)
    head_file = table.windows_head_file(new_dir, config)
    text = f"# {table.WINDOWS_FORMAT}\t" + json.dumps(line, separators=(",", ":"))
    if flaw == "head-duplicate-key":
        text = text.replace("\t{", '\t{"cells":[],', 1)
    content = {"head-line-unterminated": text, "head-line-extra": f"{text}\n# a second line\n"}.get(
        flaw or "", text + "\n"
    )
    raw = _gzipped(rng, content.encode(), gzip_form)
    head_file.write_bytes(raw)
    output = table.windows_output(config)

    def part(name: str) -> row_delta.Part:
        return row_delta.Part(name, 1, "0" * 64, 1, 1)

    parts = [part(row_delta.segment_name(output, generation, number)) for number in range(1, segments + 1)]
    if flaw == "head-segment-name":
        parts.append(part(row_delta.segment_name(output, generation, segments + 2)))
    recorded = {"name": head_file.name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    if flaw == "head-size":
        recorded["size"] += 1
    if flaw == "head-sha":
        recorded["sha256"] = "0" * 64
    stamps = {table.INPUTS_STAMP: inputs, table.TABLE_DIGEST_STAMP: "digest", table.HEAD_FILE_STAMP: recorded}
    head = row_delta.Head(
        output,
        generation,
        generation + 3,
        stamps,
        part(row_delta.base_name(output, generation)),
        tuple(parts),
        row_delta.MERGE_KEY,
    )
    document: dict = head.document()
    if flaw == "head-extra-field":
        document["note"] = "a field the segment format does not write"
    if flaw == "head-count-string":
        document["generation"] = str(generation)
    head_path = table.windows_head_path(new_dir, config)
    head_path.write_text(json.dumps(document, indent=1) + "\n")
    if flaw == "head-file-bytes":
        tampered = bytearray(raw)
        tampered[-1] ^= 1
        head_file.write_bytes(bytes(tampered))
    if flaw == "head-missing":
        head_path.unlink()
    if flaw == "head-file-missing":
        head_file.unlink()


def _flawed_table(rng: random.Random, text: str, flaw: str, settlement: bool) -> str:
    """`text`, a table as its writer writes it with at least one row, with `flaw` written into it."""
    lines = text.split("\n")[:-1]
    header, rows = lines[:2], lines[2:]
    width = 9 if settlement else 4
    columns = SETTLEMENT_COLUMN_LINE if settlement else "\t".join(table.JOIN_COLUMNS)
    if flaw == "no-header":
        return "\n".join(rows) + "\n"
    if flaw == "config-comment":
        header[0] = header[0].rsplit(" ", 1)[0] + " elsewhere"
    if flaw == "carriage-return":
        return "\r\n".join(lines) + "\r\n"
    place = rng.randint(0, len(rows))
    index = rng.randrange(len(rows))
    fields = rows[index].split("\t")
    inserted = {
        "blank-line": "",
        "whitespace-line": rng.choice((" ", "\t" * (width - 1), "\x0c", " ", " \t ")),
        "comment-line": "# a note",
        "column-line": columns,
        "hash-row": "\t".join(("#qsPea", *fields[1:])),
        "column-row": "\t".join((columns.split("\t")[0], *fields[1:])),
        "duplicate-row": rows[index],
    }
    if flaw in inserted:
        rows.insert(place, inserted[flaw])
    elif flaw == "field-count":
        rows[index] = "\t".join(fields[:-1])
    elif flaw == "empty-field":
        fields[rng.choice((0, 6) if settlement else (0, 1, 2))] = ""
        rows[index] = "\t".join(fields)
    elif flaw == "reordered-duplicate":
        twin = [field if field == "-" else " ".join(reversed(field.split(" "))) for field in fields[1:6]]
        rows.insert(place, "\t".join((fields[0], *twin, fields[6] + ".twin", *fields[7:])))
    elif flaw == "joint-flag":
        fields[7] = "yes"
        rows[index] = "\t".join(fields)
    elif flaw in ("empty-member", "duplicate-member"):
        slot = rng.randrange(1, 6)
        member = fields[slot].split(" ")[0] if fields[slot] != "-" else "qsTea.half.ex-y5"
        if flaw == "empty-member":
            fields[slot] = rng.choice(("", f"{member}  {member}x", f"{member} "))
        else:
            fields[slot] = f"{member} {member}"
        rows[index] = "\t".join(fields)
    elif flaw == "extension":
        fields[3] = rng.choice(("+1", "01", "-0", " 2", "1_0"))
        rows[index] = "\t".join(fields)
    elif flaw == "extension-overflow":
        fields[3] = rng.choice((str(2**63), str(-(2**63) - 1)))
        rows[index] = "\t".join(fields)
    return "\n".join(header + rows) + "\n"


def write_case(rng: random.Random, directory: Path, flaw: str | None = None) -> Case:
    """A random small snapshot and build under `directory` (the module docstring), with `flaw` written into one file of one configuration, which the snapshot holds and the build changes, so that both implementations read every file of it."""
    old_dir, new_dir = directory / "snapshot", directory / "build"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    variants: Counter = Counter()
    populated = [config for config in CONFIGS if rng.random() < 0.8]
    flawed_config = rng.choice(CONFIGS) if flaw is not None else None
    held: list[str] = []
    for config in CONFIGS:
        flawed = config == flawed_config
        if config not in populated and not flawed:
            continue
        old_rows = _unique([_fresh_row(rng) for _ in range(rng.randint(1 if flawed else 0, 8))])
        old_joins = _join_rows(rng)
        same = not flawed and rng.random() < 0.15
        new_rows = [dataclasses.replace(row) for row in old_rows] if same else _evolve(rng, old_rows)
        new_joins = dict(old_joins) if same else _evolve_joins(rng, old_joins)
        if flawed:
            new_rows = _unique([*new_rows, Row("qsAdded", (None,) * 5, "x.sole", False, "")])
            old_joins.setdefault(("qsPea.full", "qsIt.sole"), ("y5", 0))
            new_joins.setdefault(("qsIt.sole", "qsPea.full"), ("y0", 1))
        target: str | None = None
        if flawed and flaw in _ANY_TABLE | {"empty-file"}:
            target = rng.choice(("old-settlement", "new-settlement", "old-joins", "new-joins"))
            if flaw == "empty-file" and rng.random() < 0.2:
                target = "old-certificates"
        elif flawed and flaw in _SETTLEMENT_ONLY:
            target = rng.choice(("old-settlement", "new-settlement"))
        elif flawed and flaw in _JOINS_ONLY:
            target = rng.choice(("old-joins", "new-joins"))
        elif flawed and flaw in ("gzip-corrupt", "gzip-truncated"):
            target = rng.choice(("old-settlement", "old-joins", "old-certificates"))
        elif flawed and flaw in ("gzip-padding", "gzip-header-crc"):
            target = rng.choice(("old-settlement", "old-joins", "old-certificates", "head-file"))
        if flaw == "empty-file":
            if target == "old-settlement":
                old_rows = []
            elif target == "new-settlement":
                new_rows = []
            elif target == "old-joins":
                old_joins = {}
            elif target == "new-joins":
                new_joins = {}
        texts = {
            "old-settlement": _settlement_text(config, old_rows),
            "new-settlement": _settlement_text(config, new_rows),
            "old-joins": _joins_text(config, old_joins),
            "new-joins": _joins_text(config, new_joins),
        }
        for name in texts:
            if name == target:
                if flaw == "empty-file":
                    texts[name] = ""
                elif flaw in _ANY_TABLE | _SETTLEMENT_ONLY | _JOINS_ONLY:
                    texts[name] = _flawed_table(rng, texts[name], flaw, name.endswith("settlement"))
            elif rng.random() < 0.05:
                texts[name] = texts[name][:-1]
                variants["no final newline"] += 1

        def packed(name: str, data: bytes) -> bytes:
            if name == target and flaw == "empty-file":
                return b""
            if name == target and flaw is not None and flaw.startswith("gzip-"):
                return _gzipped(rng, data, flaw)
            return _gzipped(rng, data, _writer_form(rng, variants))

        if flawed or rng.random() < 0.85:
            held.append(config)
            (old_dir / snapshot.settlement_name(config)).write_bytes(
                packed("old-settlement", texts["old-settlement"].encode())
            )
            (old_dir / snapshot.joins_name(config)).write_bytes(
                packed("old-joins", texts["old-joins"].encode())
            )
            certificates: list[dict] = []
            for index in range(len(old_rows)):
                chance = rng.random()
                text = (
                    None
                    if chance < 0.15
                    else [] if chance < 0.2 else [rng.choice(CODE_POINTS) for _ in range(rng.randint(1, 4))]
                )
                variants["empty certificate text"] += text == []
                certificates.append({"rule": index, "text": text, "under": rng.choice((None, None, "ss03"))})
            if flawed and certificates:
                record = rng.choice(certificates)
                if flaw == "certificate-count":
                    certificates.remove(record)
                elif flaw == "certificate-rule":
                    record["rule"] += 1
                elif flaw == "certificate-field":
                    record["note"] = 1
                elif flaw == "certificate-text":
                    record["text"] = "ab"
                elif flaw == "certificate-under":
                    record["under"] = 3
            lines = [json.dumps(record, separators=(",", ":")) for record in certificates]
            if flawed and flaw == "certificate-json" and lines:
                lines[rng.randrange(len(lines))] = "{"
            (old_dir / snapshot.certificates_name(config)).write_bytes(
                packed("old-certificates", "".join(line + "\n" for line in lines).encode())
            )
        if flawed or rng.random() < 0.9:
            (new_dir / f"settlement-{config}.tsv").write_text(texts["new-settlement"], newline="")
        else:
            new_rows = []
        if flawed or rng.random() < 0.9:
            (new_dir / f"joins-{config}.tsv").write_text(texts["new-joins"], newline="")
        rules = [
            [
                row.input,
                *(None if slot is None else list(slot) for slot in row.slots),
                row.outcome,
                [row.provenance] if row.provenance else [],
                row.joint,
            ]
            for row in new_rows
        ]
        tokens = [_tokens(rng, config) for _ in rules]
        variants["guard certificates"] += sum(bool(listed) and listed[0] == GUARD for listed in tokens)
        line: dict = {
            "config": config,
            "inputs": "stamp",
            "identity_guard_rules": 0,
            "cited_provenance": [],
            "cells": [],
            "deep_classes": [],
            "rules": rules,
            "certificates": tokens,
            "imports": [],
            "fold_order": [],
            "buckets": [],
        }
        if flawed and rules:
            index = rng.randrange(len(rules))
            if flaw == "head-stamp":
                line["inputs"] = "stamp-other"
            elif flaw == "head-rules":
                rules[index][0] = "qsElsewhere"
            elif flaw == "head-certificates-short":
                tokens.pop()
            elif flaw == "head-certificates-long":
                tokens.append(["qsPea"])
            elif flaw == "head-no-certificates":
                del line["certificates"]
            elif flaw == "head-config":
                line["config"] = rng.choice([other for other in CONFIGS if other != config])
            elif flaw == "head-rule-shape":
                rules[index][2] = "ab"
            elif flaw == "head-unread-key":
                key, value = rng.choice(_UNREAD_VALUES)
                line[key] = value
            elif flaw == "unknown-token":
                tokens[index] = ["qsNowhere"]
            elif flaw == "edge-token":
                tokens[index] = ["#EDGE"]
        generation, segments = rng.randint(1, 4), rng.choice((0, 0, 1, 2))
        variants["head segments"] += segments
        _write_head(
            new_dir,
            config,
            "stamp",
            line,
            rng=rng,
            flaw=flaw if flawed else None,
            gzip_form=flaw if target == "head-file" and flaw else _writer_form(rng, variants),
            generation=generation,
            segments=segments,
        )
    return Case(snapshot.Snapshot(old_dir, {"configs": held}), new_dir, flaw, variants)


def fuzz_trial(
    rng: random.Random, directory: Path, flaw: str | None = None
) -> tuple[Case, Outcome, Outcome, list[str]]:
    """Write one case (`write_case`) with `flaw` under `directory`, run both implementations over it, and return the case, both outcomes and where they break the parity rules: a case without a flaw both answer alike, and a flawed one each makes what `FLAWS` says of it."""
    case = write_case(rng, directory, flaw)
    python, crate = run_both(case.accepted, case.new_dir, lambda: SPEC)
    expected = FLAWS[flaw] if flaw is not None else (ANSWERS, ANSWERS)
    return case, python, crate, differences(python, crate, expected)


def fuzz(
    trials: int, seed: int, directory: Path, *, each_flaw: bool = False
) -> tuple[Counter, Counter, list[str]]:
    """Run `trials` fuzz cases from `seed` under `directory` and return the tally of outcomes by flaw, what the cases covered (the writer-shaped variants written, and, in the cases both implementations answered, changed configurations, entries by table and bucket, regrouped rows and certificates without text), and every break of the parity rules, each naming its case. Half the cases are flawed: with `each_flaw`, the flaws in `FLAWS`' order, round and round, and otherwise a flaw at random. A case that breaks no rule is deleted."""
    rng = random.Random(seed)
    names = list(FLAWS)
    tally: Counter = Counter()
    coverage: Counter = Counter()
    problems: list[str] = []
    for trial in range(trials):
        if each_flaw:
            flaw = None if trial % 2 == 0 else names[(trial // 2) % len(names)]
        else:
            flaw = rng.choice(names) if rng.random() < 0.5 else None
        trial_dir = directory / f"trial-{trial}"
        case, python, crate, found = fuzz_trial(rng, trial_dir, flaw)
        verdicts = {
            (ANSWERS, ANSWERS): "both answered",
            (REFUSES, REFUSES): "both refused",
            (ANSWERS, REFUSES): "the crate refused alone",
            (REFUSES, ANSWERS): "Python refused alone",
        }
        tally[(case.flaw or "writer-shaped", verdicts[(python.verdict, crate.verdict)])] += 1
        coverage.update(case.variants)
        for diff in crate.diffs or ():
            coverage["changed configurations"] += 1
            coverage.update(f"settlement {entry.bucket}" for entry in diff.settlement)
            coverage.update(f"join {entry.bucket}" for entry in diff.joins)
            coverage["regrouped rows"] += sum(len(entry.paired) for entry in diff.settlement)
            coverage["certificates without text"] += sum(not text for _label, text in diff.new_certificates)
            coverage["entries of special labels"] += sum(
                any(label in entry.key.input for label in SPECIAL) for entry in diff.settlement
            )
        problems += [f"trial {trial} (seed {seed}, flaw {case.flaw}): {message}" for message in found]
        if not found:
            shutil.rmtree(trial_dir)
    return tally, coverage, problems


# ---------------------------------------------------------------- real data


def build_from_snapshot(other: snapshot.Snapshot, directory: Path) -> Path:
    """A build directory standing for the snapshot `other`: its tables unpacked under the names a build gives them, and its windows heads and head files linked beside them."""
    directory.mkdir(parents=True, exist_ok=True)
    for config in other.configs:
        for name, path in (
            (f"settlement-{config}.tsv", other.settlement_path(config)),
            (f"joins-{config}.tsv", other.joins_path(config)),
        ):
            with tablediff.open_table(path) as source:
                (directory / name).write_text(source.read())
        for source in (
            table.windows_head_path(other.windows, config),
            table.windows_head_file(other.windows, config),
        ):
            (directory / source.name).symlink_to(source)
    return directory


def real(
    root: Path,
    snapshot_dir: Path | None,
    new_dir: Path | None,
    other_dir: Path | None,
    scratch_parent: Path | None = None,
) -> int:
    """Run both implementations over `root`'s accepted snapshot (the one its pointer names, under `var/keep/review-snapshot`) or `snapshot_dir`, against `root`'s build, `new_dir`, or the snapshot in `other_dir` standing in for a build, unpacked into a directory under `scratch_parent`, with `root`'s spec, and print each configuration's counts, both times and any break of the parity rules. Return the exit status: 0 when they keep the rules, 1 when they break them, 2 when the inputs are not there."""
    if snapshot_dir is None:
        pointer = snapshot.read_pointer(root / snapshot.POINTER_RELATIVE)
        found = (
            None
            if pointer is None
            else snapshot.find(root / "var" / "keep" / "review-snapshot", pointer["digest"])
        )
        if found is None:
            print(f"{root} holds no accepted snapshot", file=sys.stderr)
            return 2
        accepted = found
    else:
        accepted = snapshot.load(snapshot_dir)
    scratch = None
    if other_dir is not None:
        scratch = Path(tempfile.mkdtemp(prefix="table-diff-parity-", dir=scratch_parent))
        new_dir = build_from_snapshot(snapshot.load(other_dir), scratch / "build")
    elif new_dir is None:
        new_dir = root / "engine" / "out" / "build"
    if not (new_dir / "settlement-default.tsv").is_file():
        print(f"{new_dir} holds no build", file=sys.stderr)
        return 2
    try:
        spec = build.load_quiet_spec(root)
        python, crate = run_both(accepted, new_dir, lambda: spec)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch)
    print(f"snapshot {accepted.directory} against {other_dir or new_dir}")
    print(f"Python {python.seconds:.2f} s, crate {crate.seconds:.2f} s")
    for outcome, name in ((python, "Python"), (crate, "crate")):
        if outcome.refusal is not None:
            print(f"{name} refused: {outcome.refusal}")
    changed = {diff.config: diff for diff in python.diffs or ()}
    for config in tablediff.SETTLED_CONFIGS:
        print(f"  {config}: {summary(changed[config]) if config in changed else 'no row changed'}")
    problems = differences(python, crate, (ANSWERS, ANSWERS))
    for problem in problems:
        print(f"PARITY: {problem}")
    if not problems:
        print("parity holds")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="engine.tools.table_diff_parity", description=(__doc__ or "").split("\n\n")[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    real_parser = commands.add_parser(
        "real", help="compare the two over a checkout's accepted snapshot and build"
    )
    real_parser.add_argument("--root", type=Path, default=REPO_ROOT)
    real_parser.add_argument("--snapshot", type=Path)
    targets = real_parser.add_mutually_exclusive_group()
    targets.add_argument("--new", type=Path)
    targets.add_argument("--new-from-snapshot", type=Path)
    real_parser.add_argument("--scratch", type=Path, help="where `--new-from-snapshot` unpacks its tables")
    fuzz_parser = commands.add_parser("fuzz", help="compare the two over random small tables")
    fuzz_parser.add_argument("--trials", type=int, default=1000)
    fuzz_parser.add_argument("--seed", type=int, default=0)
    fuzz_parser.add_argument(
        "--scratch", type=Path, help="where the cases are written; a case that breaks the rules stays there"
    )
    fuzz_parser.add_argument(
        "--each-flaw", action="store_true", help="flaw every other case with the next flaw in turn"
    )
    args = parser.parse_args(argv)
    if args.command == "real":
        raise SystemExit(real(args.root, args.snapshot, args.new, args.new_from_snapshot, args.scratch))
    scratch = Path(tempfile.mkdtemp(prefix="table-diff-fuzz-", dir=args.scratch))
    tally, coverage, problems = fuzz(args.trials, args.seed, scratch, each_flaw=args.each_flaw)
    for (flaw, verdict), count in sorted(tally.items()):
        print(f"{flaw:24} {verdict:24} {count}")
    for name, count in sorted(coverage.items()):
        print(f"covered: {name} {count}")
    for problem in problems:
        print(f"PARITY: {problem}")
    if problems:
        print(f"the cases that break the rules are under {scratch}")
    else:
        shutil.rmtree(scratch)
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
