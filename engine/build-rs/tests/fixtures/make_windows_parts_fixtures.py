"""Write the fixtures of the build crate's windows writer (`engine/build-rs/src/windows_parts.rs`, whose tests are in its `tests` module) by running the Python writer: `row_delta`'s parts, heads, fold and claim, `table`'s head-file half, and the functions of `run_build` that drive them (`_plan_windows`, `_take_windows`, `_pack_config`, `_restamped_heads`, `_restamp_config`). The crate's tests run the same scripted passes through the crate's writer and hold what it leaves to what is recorded here.

A sequence (`SEQUENCES`) is one tables directory taken through scripted passes, each over hand-made payloads, which the writer copies without reading a row: a head line, the column line and rows for a base, a head line and upsert and tombstone lines for a segment. A fixture file, `windows-parts/<sequence>.json`, holds for each pass what both sides need to run it and what the Python writer did:

- `run`, the cycle's run the pass is a process of, or null outside a cycle; `before`, changes made to the directory before the pass (`apply`); `kind`, `build` or `restamp`; `abort`, whether the pass is given up after its payloads are read, as a build whose crate failed discards what it wrote; and for each configuration its stamp, its table digest and both payloads the crate could write for it, `whole` for a base route and `delta` for a segment route, of which a side reads the one its own route asks for.
- `expect`: each configuration's route; the bytes each payload's reader received, or the refusal it raised; the names each commit deleted; the head line each committed head serves (`table.read_head_line`); every file the directory holds afterwards (`describe`); the claim record's text; and the counts lines by the phase that wrote them.

`refusals.json` holds the module constants, the names, the texts and the refusals of the functions that take no directory, each call with what Python answered.

What a file's description records, and what it leaves out: a head by its text with every `size` and `sha256` value replaced (`normalized`), since those are of packed bytes; a gzip file by its header's bytes and its unpacked bytes' length and sha256; any other file by its own length and sha256. A counts line keeps its figure only where it is no packed size and no head's length (a head's length moves with the digits of the sizes it records). So no file here depends on the bytes zlib packs, which differ with its build, and the crate, whose deflate stream is another's, is held to everything else. The gzip files a `before` change plants are stored members made by hand (`stored_member`), the same bytes everywhere.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_windows_parts_fixtures.py` writes every fixture; with `--check` it writes nothing and exits 1, naming each file, where the fixtures on disk are not what the Python writes now, which `engine/test_windows_parts.py` runs.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import dataclasses
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import output_sink, row_delta, run_build  # noqa: E402
from engine.pipeline import table as table_module  # noqa: E402
from engine.tools import cycle_paths  # noqa: E402

FIXTURES = HERE / "windows-parts"
FORMAT = "ams-windows-parts-fixture/1"
REFUSALS = "refusals.json"
# What stands in a head's text for a packed size or a packed sha256.
PACKED = "<packed>"
# The filler of the long head line `check_windows_header`'s case reads past, longer than either reader's buffer.
FILLER = 700_000
_PACKED_LINE = re.compile(r'^(\s*"(?:size|sha256)": ).*?(,?)$', re.M)

Table = dict[int, str]


def table(count: int, outcome: str = "a", start: int = 0) -> Table:
    """A logical table of `count` rows from key `start`, each settling to `outcome`."""
    return {number: outcome for number in range(start, start + count)}


def _key(number: int) -> str:
    return f"qs{number:03d}\t#EDGE\tqsIt\t-\t-\t-"


def head_line(config: str, inputs: str, rows: int) -> bytes:
    """A payload's head line as the crate opens one: the marker, then an object whose first keys are `config` and `inputs`. The rest is filler that tells one table's line from another's."""
    record = f'{{"config":"{config}","inputs":"{inputs}","cells":[["qsTea","full",null,null,[]]],"note":"\\u00b7Tea, {rows} rows"}}'
    return table_module.WINDOWS_MARKER + record.encode() + b"\n"


def whole(config: str, inputs: str, rows: Table) -> bytes:
    """The payload the crate writes for a base: the head line, the column line and every row in key order."""
    lines = [f"{_key(number)}\tout.{rows[number]}\n" for number in sorted(rows)]
    return head_line(config, inputs, len(rows)) + table_module.WINDOWS_COLUMN_LINE + "".join(lines).encode()


def delta(config: str, inputs: str, before: Table, after: Table) -> bytes:
    """The payload the crate writes for a segment: the head line and, in key order, an upsert for each row that is new or differs and a tombstone for each key that left."""
    lines = []
    for number in sorted({*before, *after}):
        if number not in after:
            lines.append(f"-\t{_key(number)}\n")
        elif before.get(number) != after[number]:
            lines.append(f"+\t{_key(number)}\tout.{after[number]}\n")
    return head_line(config, inputs, len(after)) + "".join(lines).encode()


def stored_member(data: bytes, name: bytes = b"") -> bytes:
    """`data` as one gzip member of stored blocks, made by hand so its bytes are the same under every zlib."""
    header = b"\x1f\x8b\x08" + (b"\x08" if name else b"\x00") + b"\x00\x00\x00\x00\x04\xff"
    if name:
        header += name + b"\x00"
    blocks = b""
    pieces = [data[at : at + 0xFFFF] for at in range(0, len(data), 0xFFFF)] or [b""]
    for position, piece in enumerate(pieces):
        last = position == len(pieces) - 1
        size = len(piece)
        blocks += (
            bytes([1 if last else 0]) + size.to_bytes(2, "little") + (size ^ 0xFFFF).to_bytes(2, "little")
        )
        blocks += piece
    return (
        header
        + blocks
        + zlib.crc32(data).to_bytes(4, "little")
        + (len(data) & 0xFFFFFFFF).to_bytes(4, "little")
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def write(name: str, data: bytes) -> dict:
    """A `before` change: put `data` at `name`."""
    return {"op": "write", "name": name, "base64": _b64(data)}


def corrupt(name: str, how: str) -> dict:
    """A `before` change to the file at `name`: `flip` its last byte's low bit, `truncate` its last byte, `append` a zero byte, `delete` it, or `retime` it, which flips a bit of its gzip header's time, a field no reader reads, so the file unpacks as it did and only its sha256 tells it from the one its head records."""
    return {"op": "corrupt", "name": name, "how": how}


def replace_part(config: str, name: str, data: bytes) -> dict:
    """A `before` change: put `data` at the part `name` and record its size and sha256 for that part in `config`'s head, so the part hashes to its head whatever it holds."""
    return {"op": "replace_part", "config": config, "name": name, "base64": _b64(data)}


def head_text(config: str, text: str) -> dict:
    """A `before` change: put `text` at `config`'s head."""
    return {"op": "head_text", "config": config, "text": text}


def claim(output: str) -> dict:
    """A `before` change: another writer of the pass claims its fold for `output`, as a process of the same run would."""
    return {"op": "claim", "output": output}


@dataclasses.dataclass
class Pass:
    """One scripted pass: see the module docstring. `tables` gives each configuration's table after the pass; a configuration it leaves out keeps its table. `payloads` replaces a configuration's two payloads with one text, for a payload the crate would never write."""

    label: str
    tables: dict[str, Table] = dataclasses.field(default_factory=dict)
    inputs: str = "fp-1"
    run: str | None = None
    kind: str = "build"
    abort: bool = False
    before: list[dict] = dataclasses.field(default_factory=list)
    payloads: dict[str, bytes] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass
class Sequence:
    name: str
    configs: tuple[str, ...]
    passes: list[Pass]
    cap: int = row_delta.SEGMENT_CAP
    about: str = ""


def _output(config: str) -> str:
    return table_module.windows_output(config)


def _first_build() -> Sequence:
    """A first build; the same rows under the same stamp, which leaves the head as it is; the same rows under a new stamp, which moves the head file and the head and writes no part."""
    rows = {"default": table(6), "ss03": table(4, "b")}
    return Sequence(
        "first-build",
        ("default", "ss03"),
        [
            Pass("a first build writes each base", rows),
            Pass("the same rows under the same stamp leave every head in place", rows),
            Pass("the same rows under a new stamp move the head alone", rows, inputs="fp-2"),
        ],
    )


def _segments() -> Sequence:
    """Rows that differ are written as segments, numbered within their generation, each a pass."""
    first = {"default": table(40), "ss03": table(40, "b")}
    second = {"default": {**table(40), 3: "c", 40: "c"}, "ss03": {**table(39, "b"), 7: "c"}}
    third = {"default": {**second["default"], 5: "d"}, "ss03": second["ss03"]}
    return Sequence(
        "segments",
        ("default", "ss03"),
        [
            Pass("a first build", first),
            Pass("a rune edit writes a segment each", second, inputs="fp-2"),
            Pass(
                "a second edit writes one configuration's second segment and the other's head",
                third,
                inputs="fp-3",
            ),
        ],
    )


def _fold_due() -> Sequence:
    """Segments whose row bytes reach their base's make the fold due. Under a cycle's run one configuration folds a pass, the first in order among those with the most segments, and its superseded generation is deleted after its head; a second process of the same run finds the fold held; the next run's first claimant takes it over."""
    first = {"default": table(4), "ss03": table(4, "b")}
    grown = {"default": table(12, "c"), "ss03": table(12, "d")}
    more = {"default": {**grown["default"], 12: "e"}, "ss03": {**grown["ss03"], 12: "e"}}
    last = {"default": more["default"], "ss03": {**more["ss03"], 13: "f"}}
    return Sequence(
        "fold-due",
        ("default", "ss03"),
        [
            Pass("a first build", first, run="run-1"),
            Pass("a segment past its base's row bytes each", grown, inputs="fp-2", run="run-2"),
            Pass("one configuration folds and the other writes a segment", more, inputs="fp-3", run="run-3"),
            Pass("a second process of the run finds the fold held", last, inputs="fp-4", run="run-3"),
            Pass("the next run's first claimant folds", last, inputs="fp-5", run="run-4"),
        ],
    )


def _most_segments() -> Sequence:
    """Of the configurations whose fold is due, the one with the most segments claims the pass's fold first, whatever its place in the configurations' order: here the second, with two segments to the first's one, folds, and the first writes a segment and waits."""
    first = {"default": table(4), "ss03": table(4, "b")}
    second = {"default": first["default"], "ss03": {**first["ss03"], 0: "c"}}
    third = {"default": table(12, "d"), "ss03": table(12, "e")}
    fourth = {"default": {**third["default"], 12: "f"}, "ss03": {**third["ss03"], 12: "f"}}
    return Sequence(
        "most-segments",
        ("default", "ss03"),
        [
            Pass("a first build", first, run="run-1"),
            Pass("a small segment for the second configuration alone", second, inputs="fp-2", run="run-2"),
            Pass("a segment past its base's row bytes each", third, inputs="fp-3", run="run-3"),
            Pass(
                "the second configuration, with two segments, folds before the first",
                fourth,
                inputs="fp-4",
                run="run-4",
            ),
        ],
    )


def _overrun() -> Sequence:
    """At the real cap: sixteen segments make the fold due by their count alone, and while another output holds each pass's fold the configuration writes a segment and waits, until it lists `FOLD_OVERRUN` past the cap and folds anyway."""
    rows = table(60)
    passes = [Pass("a first build", {"default": dict(rows)}, run="run-0")]
    waiting = row_delta.SEGMENT_CAP + row_delta.FOLD_OVERRUN
    for number in range(1, waiting + 1):
        rows = {**rows, number: f"s{number}"}
        held = number > row_delta.SEGMENT_CAP
        passes.append(
            Pass(
                f"segment {number}" + (", its fold due and held by another output" if held else ""),
                {"default": dict(rows)},
                inputs=f"fp-{number}",
                run=f"run-{number}",
                before=[claim("another-output.tsv.gz")] if held else [],
            )
        )
    rows = {**rows, 0: "folded"}
    passes.append(
        Pass(
            "at its overrun it folds though another output holds the fold",
            {"default": dict(rows)},
            inputs="fp-fold",
            run="run-fold",
            before=[claim("another-output.tsv.gz")],
        )
    )
    return Sequence("overrun", ("default",), passes)


def _unusable() -> Sequence:
    """A head or a part that does not read routes to a new base, counted as rewritten whole: a part of another sha256, a missing part and a head that does not parse; then parts that hash to their head but fail their header check, a base of another format, a segment of another generation and a segment that is not gzip; then parts of another size than their heads record, and a part cut in its last byte."""
    configs = ("default", "ss03", "ss04")
    first = {config: table(30, config[-1]) for config in configs}
    second = {config: {**first[config], 2: "x"} for config in configs}
    third = {config: {**second[config], 4: "y"} for config in configs}
    fourth = {config: {**third[config], 6: "z"} for config in configs}
    fifth = {config: {**fourth[config], 8: "w"} for config in configs}
    out = {config: _output(config) for config in configs}
    foreign_base = stored_member(b"# ams-windows/2\t{}\n" + table_module.WINDOWS_COLUMN_LINE + b"a\tb\n")
    other_generation = stored_member(
        row_delta.segment_header(out["ss03"], 7, 1, row_delta.MERGE_KEY) + b"+\ta\tb\n",
        row_delta.segment_name(out["ss03"], 1, 1).encode(),
    )
    return Sequence(
        "unusable",
        configs,
        [
            Pass("a first build", first),
            Pass("a segment each", second, inputs="fp-2"),
            Pass(
                "a segment of another sha256 that unpacks as before, a missing base and a head that does not parse each route to a new base",
                third,
                inputs="fp-3",
                before=[
                    corrupt(row_delta.segment_name(out["default"], 0, 1), "retime"),
                    corrupt(row_delta.base_name(out["ss03"], 0), "delete"),
                    head_text("ss04", "not a head\n"),
                ],
            ),
            Pass("a segment each over the new bases", fourth, inputs="fp-4"),
            Pass(
                "a base of another format, a segment of another generation and a segment that is not gzip",
                fifth,
                inputs="fp-5",
                before=[
                    replace_part("default", row_delta.base_name(out["default"], 1), foreign_base),
                    replace_part("ss03", row_delta.segment_name(out["ss03"], 1, 1), other_generation),
                    replace_part("ss04", row_delta.segment_name(out["ss04"], 0, 1), b"not gzip at all\n"),
                ],
            ),
            Pass(
                "a segment each again",
                {config: {**fifth[config], 9: "v"} for config in configs},
                inputs="fp-6",
            ),
            Pass(
                "a base one byte longer and a segment one byte shorter than their heads record, and a segment whose last byte differs",
                {config: {**fifth[config], 9: "u"} for config in configs},
                inputs="fp-7",
                before=[
                    corrupt(row_delta.base_name(out["default"], 2), "append"),
                    corrupt(row_delta.segment_name(out["ss03"], 2, 1), "truncate"),
                    corrupt(row_delta.segment_name(out["ss04"], 1, 1), "flip"),
                ],
            ),
        ],
    )


def _leftovers() -> Sequence:
    """What a failed or killed pass leaves is deleted by the next: the parts no head lists and the staging files of the parts and the head. A name that only resembles one, another output's among them, is left, and a configuration whose name holds a character a pattern would read specially matches only its own files."""
    configs = ("default", "ss03+ss05")
    first = {config: table(20) for config in configs}
    second = {config: {**first[config], 1: "b"} for config in configs}
    strays = []
    for config in configs:
        out = _output(config)
        strays += [
            write(row_delta.segment_name(out, 0, 1), b"an unlisted segment\n"),
            write(row_delta.segment_name(out, 0, 7), b"another\n"),
            write(row_delta.base_name(out, 1), b"an unlisted base\n"),
            write(row_delta.base_name(out, 12), b"a later one\n"),
            write(row_delta.segment_name(out, 0, 2) + output_sink.STAGING_SUFFIX, b""),
            write(row_delta.base_name(out, 0) + output_sink.STAGING_SUFFIX, b"half a base"),
            write(row_delta.head_name(out) + output_sink.STAGING_SUFFIX, b"{"),
            write(f"windows-{config}.head.json.gz.tmp", b"a staged head file"),
            write(out, b"a single file under the output's name\n"),
            write(f"{out}.x.base", b"no generation\n"),
            write(f"{out}.0.base.bak", b"a copy\n"),
            write(
                f"{out}.0.1.delta{output_sink.STAGING_SUFFIX}{output_sink.STAGING_SUFFIX}", b"twice staged\n"
            ),
            write(f"{out}.0.x.delta", b"no number\n"),
            write(f"{out}.0.1.2.delta", b"three numbers\n"),
            write(f"{out}..base", b"an empty generation\n"),
        ]
    strays += [
        write("windows-ss03ss05.tsv.gz.0.base", b"another output's base\n"),
        write("windows-ss033ss05.tsv.gz.0.1.delta", b"another output's segment\n"),
        write("windows-defaultxtsv.gz.0.base", b"a dot is a dot\n"),
        write("xwindows-default.tsv.gz.0.base", b"a longer name\n"),
        write("joins-default.tsv", b"a join table\n"),
    ]
    return Sequence(
        "leftovers",
        configs,
        [
            Pass("a first build", first),
            Pass(
                "the next pass deletes what a failed one left and nothing else",
                second,
                inputs="fp-2",
                before=strays,
            ),
        ],
    )


def _restamp() -> Sequence:
    """A pass that reuses its tables re-stamps each head line and commits the head over it; the same stamp again leaves each head in place."""
    first = {"default": table(10), "ss03": table(10, "b")}
    second = {"default": {**first["default"], 2: "c"}, "ss03": first["ss03"]}
    return Sequence(
        "restamp",
        ("default", "ss03"),
        [
            Pass("a first build", first),
            Pass("a segment and a head", second, inputs="fp-2"),
            Pass("a re-stamp moves each head file and head", kind="restamp", inputs="fp-3"),
            Pass("the same stamp again keeps each head", kind="restamp", inputs="fp-3"),
        ],
    )


def _given_up() -> Sequence:
    """A pass that is given up deletes what it staged and wrote and leaves the heads as they were: a base whose payload's second line is not the column line, a payload the crate never wrote, and a fold given up after its base is written."""
    first = {"default": table(6), "ss03": table(6, "b")}
    grown = {"default": table(20, "c"), "ss03": table(20, "d")}
    bad_columns = head_line("ss03", "fp-1", 6) + b"input\tleft\toutcome\n" + b"a\tb\n"
    return Sequence(
        "given-up",
        ("default", "ss03"),
        [
            Pass(
                "a first build with a payload of other columns is given up",
                first,
                abort=True,
                payloads={"ss03": bad_columns},
            ),
            Pass(
                "a first build the crate wrote nothing of is given up",
                first,
                abort=True,
                payloads={"default": b"", "ss03": b""},
            ),
            Pass("a first build", first),
            Pass("a segment past its base's row bytes each", grown, inputs="fp-2"),
            Pass("a fold that is given up leaves its generation", grown, inputs="fp-3", abort=True),
            Pass("the fold again", grown, inputs="fp-3"),
        ],
    )


SEQUENCES: tuple[Callable[[], Sequence], ...] = (
    _first_build,
    _segments,
    _fold_due,
    _most_segments,
    _overrun,
    _unusable,
    _leftovers,
    _restamp,
    _given_up,
)


def normalized(text: str) -> str:
    """A head's text with every `size` and `sha256` value replaced by `PACKED`: the fields that are of packed bytes, a part's and the head file's."""
    return _PACKED_LINE.sub(rf"\g<1>{PACKED}\g<2>", text)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _gzip_header(raw: bytes) -> bytes | None:
    """The header of the gzip member `raw` opens with, through its name when it has one, or None when `raw` is no member with at most a name."""
    if len(raw) < 10 or raw[:3] != b"\x1f\x8b\x08" or raw[3] not in (0, 8):
        return None
    if raw[3] == 0:
        return raw[:10]
    end = raw.find(b"\x00", 10)
    return None if end < 0 else raw[: end + 1]


def describe(path: Path) -> dict:
    """What a fixture records of one file: see the module docstring."""
    raw = path.read_bytes()
    if path.name.endswith(".head"):
        return {"kind": "head", "text": normalized(raw.decode())}
    header = _gzip_header(raw)
    if header is not None:
        try:
            unpacked = gzip.decompress(raw)
        except OSError, EOFError, zlib.error:
            unpacked = None
        if unpacked is not None:
            return {
                "kind": "gzip",
                "header": header.hex(),
                "size": len(unpacked),
                "sha256": _sha256(unpacked),
            }
    return {"kind": "other", "size": len(raw), "sha256": _sha256(raw)}


def apply(change: dict, tables_dir: Path, cycle: Path, run: str | None) -> dict:
    """Make one `before` change and return what it answered, which a fixture records beside it."""
    op = change["op"]
    if op == "write":
        (tables_dir / change["name"]).write_bytes(base64.b64decode(change["base64"]))
    elif op == "corrupt":
        path = tables_dir / change["name"]
        raw = path.read_bytes()
        if change["how"] == "delete":
            path.unlink()
        elif change["how"] == "flip":
            path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        elif change["how"] == "truncate":
            path.write_bytes(raw[:-1])
        elif change["how"] == "append":
            path.write_bytes(raw + b"\x00")
        elif change["how"] == "retime":
            path.write_bytes(raw[:4] + bytes([raw[4] ^ 1]) + raw[5:])
        else:
            raise ValueError(change["how"])
    elif op == "replace_part":
        data = base64.b64decode(change["base64"])
        (tables_dir / change["name"]).write_bytes(data)
        path = table_module.windows_head_path(tables_dir, change["config"])
        document = json.loads(path.read_bytes())
        (listed,) = [
            part for part in (document["base"], *document["segments"]) if part["name"] == change["name"]
        ]
        listed["size"], listed["sha256"] = len(data), _sha256(data)
        path.write_text(json.dumps(document, indent=1) + "\n")
    elif op == "head_text":
        table_module.windows_head_path(tables_dir, change["config"]).write_text(change["text"])
    elif op == "claim":
        with _process_of(cycle, run):
            return {"holds": row_delta.claim_fold(change["output"])}
    else:
        raise ValueError(op)
    return {}


@contextlib.contextmanager
def _environment(name: str, value: str | None) -> Iterator[None]:
    before = os.environ.get(name)
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before


@contextlib.contextmanager
def _process_of(cycle: Path, run: str | None) -> Iterator[None]:
    """One process of a pass: the cycle's run in its environment, and no fold held in memory, as a new process holds none."""
    held = dict(row_delta._process_claims)
    row_delta._process_claims.clear()
    try:
        with _environment(row_delta.CYCLE_RUN_ENV, run):
            yield
    finally:
        row_delta._process_claims.clear()
        row_delta._process_claims.update(held)


class _CountsReader:
    """The counts file read a phase at a time."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._at = 0
        self.phases: list[dict] = []

    def phase(self, name: str) -> None:
        raw = self._path.read_bytes()
        lines = raw[self._at :].decode().splitlines()
        self._at = len(raw)
        kept = []
        for line in lines:
            outcome, _, figure = line.partition("\t")
            # A claim's record and a rewritten output's name are the same bytes on both sides; a part's packed size and a head's length are not.
            exact = outcome == output_sink.REWRITTEN or name in ("plan", "before")
            kept.append(line if exact else outcome)
        if kept:
            self.phases.append({"phase": name, "lines": kept})


def _payloads(step: Pass, config: str, current: Table, after: Table) -> dict[str, str]:
    if config in step.payloads:
        text = step.payloads[config].decode()
        return {"whole": text, "delta": text}
    return {
        "whole": whole(config, step.inputs, after).decode(),
        "delta": delta(config, step.inputs, current, after).decode(),
    }


def run_sequence(sequence: Sequence, scratch: Path) -> dict:
    """Run `sequence` through the Python writer under `scratch` and return its fixture document."""
    tables_dir, cycle, counts_path = scratch / "tables", scratch / "cycle", scratch / "counts"
    tables_dir.mkdir(parents=True)
    counts_path.write_bytes(b"")
    current: dict[str, Table] = {config: {} for config in sequence.configs}
    digests: dict[str, str] = {}
    passes = []
    removed: dict[str, list[str]] = {}
    commit = row_delta.commit

    def recording_commit(directory: Path, head: row_delta.Head) -> list[str]:
        removed[head.output] = commit(directory, head)
        return removed[head.output]

    saved = cycle_paths.CYCLE_VAR, row_delta.SEGMENT_CAP, row_delta.commit
    cycle_paths.CYCLE_VAR, row_delta.SEGMENT_CAP, row_delta.commit = cycle, sequence.cap, recording_commit
    try:
        with (
            _environment(output_sink.OUTPUT_COUNTS_ENV, str(counts_path)),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            for number, step in enumerate(sequence.passes):
                counts = _CountsReader(counts_path)
                counts.phase("earlier")
                counts.phases.clear()
                before = [{**change, **apply(change, tables_dir, cycle, step.run)} for change in step.before]
                counts.phase("before")
                removed.clear()
                expect: dict[str, Any] = {}
                entries = []
                with _process_of(cycle, step.run):
                    if step.kind == "restamp":
                        restamped = run_build._restamped_heads(tables_dir, sequence.configs, step.inputs)
                        for config in sequence.configs:
                            head, line = restamped[config]
                            route = run_build.WindowsRoute(
                                config, tables_dir, run_build.SEGMENT_ROUTE, prior=head
                            )
                            digest = head.stamps[table_module.TABLE_DIGEST_STAMP]
                            run_build._restamp_config(tables_dir, config, route, line, step.inputs, digest)
                            counts.phase(f"commit:{config}")
                            entries.append({"config": config, "inputs": step.inputs, "digest": digest})
                    else:
                        after = {
                            config: step.tables.get(config, current[config]) for config in sequence.configs
                        }
                        for config in sequence.configs:
                            digest = _sha256(repr(sorted(after[config].items())).encode())
                            entries.append(
                                {
                                    "config": config,
                                    "inputs": step.inputs,
                                    "digest": digest,
                                    **_payloads(step, config, current[config], after[config]),
                                }
                            )
                        routes = run_build._plan_windows(tables_dir, sequence.configs)
                        counts.phase("plan")
                        expect["routes"] = [
                            {
                                "config": config,
                                "route": route.route,
                                "reason": route.reason,
                                "forced": route.forced,
                            }
                            for config, route in routes.items()
                        ]
                        expect["taken"] = []
                        failed = False
                        for entry in entries:
                            config, route = entry["config"], routes[entry["config"]]
                            payload = entry[
                                "whole" if route.route == run_build.BASE_ROUTE else "delta"
                            ].encode()
                            try:
                                taken = run_build._take_windows(io.BytesIO(payload), route)
                            except ValueError as error:
                                expect["taken"].append(
                                    {"config": config, "class": type(error).__name__, "message": str(error)}
                                )
                                failed = True
                                counts.phase(f"take:{config}")
                                break
                            expect["taken"].append({"config": config, "received": taken.received})
                            counts.phase(f"take:{config}")
                        if step.abort:
                            for route in routes.values():
                                route.discard()
                        else:
                            assert not failed, f"{sequence.name}: pass {number} raised and is not given up"
                            for entry in entries:
                                config = entry["config"]
                                run_build._pack_config(
                                    tables_dir, config, routes[config], step.inputs, entry["digest"]
                                )
                                counts.phase(f"commit:{config}")
                                routes[config].close()
                            current, digests = after, {entry["config"]: entry["digest"] for entry in entries}
                expect["removed"] = {config: removed.get(_output(config), []) for config in sequence.configs}
                expect["head_lines"] = {}
                for config in sequence.configs:
                    if table_module.windows_head_path(tables_dir, config).exists():
                        _head, line = table_module.read_head_line(tables_dir, config)
                        expect["head_lines"][config] = line.decode()
                expect["files"] = {path.name: describe(path) for path in sorted(tables_dir.iterdir())}
                record = cycle / cycle_paths.FOLD_CLAIM_NAME
                expect["claim"] = record.read_text() if record.exists() else None
                expect["counts"] = counts.phases
                passes.append(
                    {
                        "label": step.label,
                        "run": step.run,
                        "kind": step.kind,
                        "abort": step.abort,
                        "before": before,
                        "configs": entries,
                        "expect": expect,
                    }
                )
    finally:
        cycle_paths.CYCLE_VAR, row_delta.SEGMENT_CAP, row_delta.commit = saved
    return {
        "format": FORMAT,
        "name": sequence.name,
        "about": sequence.about,
        "cap": sequence.cap,
        "configs": list(sequence.configs),
        "passes": passes,
    }


def _answer(call: Callable[[], Any]) -> dict:
    """What a call answered: its value, or the class and message of what it raised."""
    try:
        value = call()
    except ValueError as error:
        return {"class": type(error).__name__, "message": str(error)}
    if isinstance(value, bytes):
        value = value.decode()
    elif isinstance(value, row_delta.Head):
        value = normalized(json.dumps(value.document(), indent=1) + "\n")
    return {"value": value}


def _part(name: str, rows_bytes: int = 10) -> dict:
    return {"name": name, "size": 1, "sha256": "", "rows": 1, "rows_bytes": rows_bytes}


def _head_document(output: str, count: int = 0, /, **changes: Any) -> dict:
    document = {
        "format": row_delta.HEAD_FORMAT,
        "output": output,
        "generation": 2,
        "content": 5,
        "stamps": {"inputs": "fp", "nested": {"list": [1, None, True, "\u00b7Tea"]}},
        "base": _part(row_delta.base_name(output, 2), 100),
        "segments": [_part(row_delta.segment_name(output, 2, number)) for number in range(1, count + 1)],
        "merge": row_delta.MERGE_KEY,
    }
    document.update(changes)
    return {key: value for key, value in document.items() if value is not ...}


def refusals() -> dict:
    """The fixture of the functions that take no directory: see the module docstring. Each case holds its arguments and what Python answered; `prefix` marks a message that ends in a parser's own words, of which a reader holds only the part before them; `stricter` lists inputs the Python reader takes that the crate's refuses, each with the part of the crate's refusal that names why."""
    out = "rows.tsv.gz"

    def head_cases() -> list[dict]:
        cases = [
            ("a head with two segments", _head_document(out, 2), False),
            ("no JSON", "not json", True),
            ("a list", [], False),
            ("another format", _head_document(out, format="ams-row-delta-head/0"), False),
            ("another output", _head_document(out, output="other.tsv.gz"), False),
            ("no output", _head_document(out, output=...), False),
            ("stamps that are a list", _head_document(out, stamps=[]), False),
            ("no segment list", _head_document(out, segments=...), False),
            ("no generation", _head_document(out, generation=...), False),
            ("no content", _head_document(out, content=...), False),
            ("another merge", _head_document(out, merge="probe"), False),
            ("no merge", _head_document(out, merge=...), False),
            ("no base", _head_document(out, base=...), False),
            ("a base that is a list", _head_document(out, base=[1, "two", None, True]), False),
            ("a base with no size", _head_document(out, base={"name": row_delta.base_name(out, 2)}), False),
            (
                "a base of another generation",
                _head_document(out, base=_part(row_delta.base_name(out, 3))),
                False,
            ),
            (
                "a segment out of its place",
                _head_document(out, segments=[_part(row_delta.segment_name(out, 2, 2))]),
                False,
            ),
            ("a segment that is a string", _head_document(out, segments=["a part"]), False),
        ]
        answers = []
        for label, document, prefix in cases:
            raw = document if isinstance(document, str) else json.dumps(document)
            answer = _answer(lambda raw=raw: row_delta.parse_head(raw.encode(), out))
            if prefix:
                answer["message"] = answer["message"][: answer["message"].index(": ") + 2]
            answers.append({"label": label, "raw": raw, "output": out, "prefix": prefix, **answer})
        return answers

    def header_cases() -> list[dict]:
        good = row_delta.segment_header(out, 2, 1, row_delta.MERGE_KEY).decode()
        cases = [
            ("its own header", good, False),
            ("an empty line", "", True),
            ("another format", json.dumps({"format": "x"}), False),
            ("a list", "[1]", False),
            ("another generation", row_delta.segment_header(out, 3, 1, row_delta.MERGE_KEY).decode(), False),
            ("another number", row_delta.segment_header(out, 2, 4, row_delta.MERGE_KEY).decode(), False),
            (
                "another output",
                row_delta.segment_header("other.tsv.gz", 2, 1, row_delta.MERGE_KEY).decode(),
                False,
            ),
            (
                "no number",
                json.dumps({"format": row_delta.SEGMENT_FORMAT, "output": out, "generation": 2}),
                False,
            ),
            ("another merge", row_delta.segment_header(out, 2, 1, "probe").decode(), False),
            (
                "no merge",
                json.dumps(
                    {"format": row_delta.SEGMENT_FORMAT, "output": out, "generation": 2, "segment": 1}
                ),
                False,
            ),
        ]
        answers = []
        for label, line, prefix in cases:
            answer = _answer(
                lambda line=line: row_delta.check_segment_header(
                    line.encode(), out, 2, 1, row_delta.MERGE_KEY
                )
            )
            if prefix:
                answer["message"] = answer["message"][: answer["message"].index(": ") + 2]
            answers.append(
                {
                    "label": label,
                    "line": line,
                    "output": out,
                    "generation": 2,
                    "number": 1,
                    "merge": row_delta.MERGE_KEY,
                    "prefix": prefix,
                    **answer,
                }
            )
        return answers

    def restamp_cases() -> list[dict]:
        line = head_line("default", "fp-1", 3).decode()
        cases = [
            ("a new stamp", line, "default", "fp-1", "fp-2+deep-classes"),
            ("the same stamp", line, "default", "fp-1", "fp-1"),
            ("an empty stamp", line, "default", "fp-1", ""),
            ("another stamp than the line's", line, "default", "fp-0", "fp-2"),
            ("another configuration", line, "ss03", "fp-1", "fp-2"),
            ("no marker", line.partition("\t")[2], "default", "fp-1", "fp-2"),
            ("a quotation mark", line, "default", "fp-1", 'fp"2'),
            ("a single and a double quotation mark", line, "default", "fp-1", "f'p\"2"),
            ("a backslash", line, "default", "fp\\1", "fp-2"),
            ("a letter outside ASCII", line, "d\u00e9faut", "fp-1", "fp-2"),
            ("a control character", line, "default", "fp-1", "fp\x7f2"),
            ("a tab", line, "default", "fp-1", "fp\t2"),
        ]
        return [
            {
                "label": label,
                "line": text,
                "config": config,
                "stamped": stamped,
                "inputs": inputs,
                **_answer(
                    lambda text=text, config=config, stamped=stamped, inputs=inputs: table_module.restamped_head_line(
                        text.encode(), config, stamped, inputs
                    )
                ),
            }
            for label, text, config, stamped, inputs in cases
        ]

    def payload_cases() -> list[dict]:
        columns = table_module.WINDOWS_COLUMN_LINE.decode()
        marker = table_module.WINDOWS_MARKER.decode()
        long_text = marker + "{" + "x" * FILLER + "}\n" + columns + "rest"
        cases = [
            ("a payload", marker + "{}\n" + columns + "a\tb\n", "a\tb\n"),
            ("a head line longer than the reader's buffer", long_text, "rest"),
            ("another format", "# ams-windows/2\t{}\n" + columns, None),
            ("an empty stream", "", None),
            ("other columns", marker + "{}\n" + "input\tleft\n" + columns, None),
            ("a longer column line", marker + "{}\n" + columns[:-1] + "\textra\n", None),
            ("a head line that never ends", marker + "{", None),
        ]
        answers = []
        for label, text, rest in cases:
            stream = io.BytesIO(text.encode())
            answer = _answer(lambda stream=stream: table_module.check_windows_header(stream, "a base"))
            if "value" in answer:
                assert stream.read().decode() == rest
                answer["value"] = rest
            case = {"label": label, "name": "a base", "sha256": _sha256(text.encode()), **answer}
            # The long line is recorded by its recipe and not spelled out: the marker, a brace, so many of the letter x, and the rest.
            if text is long_text:
                case["filler"] = {
                    "before": marker + "{",
                    "letter": "x",
                    "count": FILLER,
                    "after": "}\n" + columns + "rest",
                }
            else:
                case["text"] = text
            answers.append(case)
        return answers

    def fold_cases() -> list[dict]:
        def head(base_bytes: int, segment_bytes: int, segments: int) -> row_delta.Head:
            document = _head_document(out, segments)
            document["base"]["rows_bytes"] = base_bytes
            for part in document["segments"]:
                part["rows_bytes"] = segment_bytes
            return row_delta.parse_head(json.dumps(document).encode(), out)

        cases = []
        for base_bytes, segment_bytes, segments, cap in (
            (100, 10, 0, None),
            (100, 10, 9, None),
            (100, 10, 10, None),
            (100, 99, 1, None),
            (100, 100, 1, None),
            (10_000, 1, 15, None),
            (10_000, 1, 16, None),
            (10_000, 1, 20, None),
            (10_000, 1, 21, None),
            (10_000, 1, 2, 3),
            (10_000, 1, 3, 3),
            (10_000, 1, 7, 3),
            (10_000, 1, 8, 3),
            (0, 0, 1, None),
        ):
            read = head(base_bytes, segment_bytes, segments)
            cases.append(
                {
                    "base_rows_bytes": base_bytes,
                    "segment_rows_bytes": segment_bytes,
                    "segments": segments,
                    "cap": cap,
                    "due": row_delta.fold_due(read, cap),
                    "forced": row_delta.fold_forced(read, cap),
                }
            )
        return cases

    stricter = [
        {
            "label": "a generation written as a string",
            "raw": json.dumps(_head_document(out, generation="2")),
            "refusal": "names no generation",
        },
        {
            "label": "a part's size written as a string",
            "raw": json.dumps(_head_document(out, base={**_part(row_delta.base_name(out, 2)), "size": "1"})),
            "refusal": "a head lists a part whose size is '1'",
        },
        {
            "label": "a part's rows written with a fraction",
            "raw": json.dumps(_head_document(out, base={**_part(row_delta.base_name(out, 2)), "rows": 1.0})),
            "refusal": "a head lists a part whose rows is 1.0",
        },
    ]
    for case in stricter:
        assert row_delta.parse_head(case["raw"].encode(), out).generation == 2, case["label"]
    return {
        "format": FORMAT,
        "constants": {
            "HEAD_FORMAT": row_delta.HEAD_FORMAT,
            "SEGMENT_FORMAT": row_delta.SEGMENT_FORMAT,
            "MERGE_KEY": row_delta.MERGE_KEY,
            "SEGMENT_CAP": row_delta.SEGMENT_CAP,
            "FOLD_OVERRUN": row_delta.FOLD_OVERRUN,
            "CYCLE_RUN_ENV": row_delta.CYCLE_RUN_ENV,
            "OUTPUT_COUNTS_ENV": output_sink.OUTPUT_COUNTS_ENV,
            "STAGING_SUFFIX": output_sink.STAGING_SUFFIX,
            "FOLD_CLAIM_NAME": cycle_paths.FOLD_CLAIM_NAME,
            "WINDOWS_FORMAT": table_module.WINDOWS_FORMAT,
            "WINDOWS_COLUMNS": list(table_module.WINDOWS_COLUMNS),
            "WINDOWS_COLUMN_LINE": table_module.WINDOWS_COLUMN_LINE.decode(),
            "WINDOWS_MARKER": table_module.WINDOWS_MARKER.decode(),
            "INPUTS_STAMP": table_module.INPUTS_STAMP,
            "TABLE_DIGEST_STAMP": table_module.TABLE_DIGEST_STAMP,
            "HEAD_FILE_STAMP": table_module.HEAD_FILE_STAMP,
            "HEAD_FILE_STAGING_SUFFIX": run_build._head_file_staging(Path("."), "x").name.removeprefix(
                table_module.windows_head_file(Path("."), "x").name
            ),
            "outcomes": [output_sink.CHANGED, output_sink.WRITTEN, output_sink.KEPT, output_sink.REWRITTEN],
            "routes": [run_build.SEGMENT_ROUTE, run_build.BASE_ROUTE],
        },
        "names": [
            {
                "config": config,
                "generation": generation,
                "number": number,
                "output": _output(config),
                "head": row_delta.head_name(_output(config)),
                "base": row_delta.base_name(_output(config), generation),
                "segment": row_delta.segment_name(_output(config), generation, number),
                "head_file": table_module.windows_head_file(Path("."), config).name,
                "head_file_staging": run_build._head_file_staging(Path("."), config).name,
                "segment_header": row_delta.segment_header(
                    _output(config), generation, number, row_delta.MERGE_KEY
                ).decode(),
                "claim": json.dumps({"run": f"run \u00b7 {number}", "output": _output(config)}) + "\n",
                "run": f"run \u00b7 {number}",
            }
            for config, generation, number in (
                ("default", 0, 1),
                ("ss03+ss05", 12, 21),
                ('d\u00e9faut "q"', 3, 4),
            )
        ],
        "parse_head": head_cases(),
        "check_segment_header": header_cases(),
        "restamped_head_line": restamp_cases(),
        "check_windows_header": payload_cases(),
        "fold": fold_cases(),
        "stricter": stricter,
    }


def documents() -> dict[str, str]:
    """Every fixture file's text by its name."""
    written = {}
    with tempfile.TemporaryDirectory(prefix="ams-windows-parts-") as scratch:
        for maker in SEQUENCES:
            sequence = dataclasses.replace(maker(), about=" ".join((maker.__doc__ or "").split()))
            document = run_sequence(sequence, Path(scratch) / sequence.name)
            written[f"{sequence.name}.json"] = json.dumps(document, indent=1) + "\n"
    written[REFUSALS] = json.dumps(refusals(), indent=1) + "\n"
    return written


def check() -> list[str]:
    """The fixture files on disk that are not what `documents` writes now: one that differs, one that is missing, and one no sequence writes."""
    written = documents()
    on_disk = {path.name for path in FIXTURES.glob("*.json")} if FIXTURES.is_dir() else set()
    stale = [
        name for name, text in written.items() if name not in on_disk or (FIXTURES / name).read_text() != text
    ]
    return sorted([*stale, *(on_disk - set(written))])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write the windows writer's fixtures from the Python writer."
    )
    parser.add_argument(
        "--check", action="store_true", help="write nothing and name the fixtures that differ"
    )
    args = parser.parse_args(argv)
    if args.check:
        stale = check()
        for name in stale:
            print(f"{FIXTURES.relative_to(ROOT)}/{name} is not what the Python writer writes")
        return 1 if stale else 0
    written = documents()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for path in FIXTURES.glob("*.json"):
        if path.name not in written:
            path.unlink()
    for name, text in written.items():
        (FIXTURES / name).write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
