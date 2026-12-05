"""The segment format: an output held as a base and segments under a head, so a pass writes the rows it changes instead of the whole file. Each settlement configuration's windows rows (`windows-<config>.tsv.gz`, `run_build.build_tables`, read through `table.read_windows_head` and `table.materialized_windows`) take it.

For an output named `<name>`, its file name (`windows-default.tsv.gz`), the directory holds three kinds of file, each written through `output_sink.replace_output`:

- The head, `<name>.head`, one JSON document: the output's generation, its content generation, its stamps, and every part with its size and sha256 on disk, its rows and its row bytes (the rows' uncompressed bytes). It is renamed into place last, so it is the single commit point. Parts are referenced only from the head: a part no head lists, left by a failed pass, is ignored by every reader and deleted by the next writer (`remove_unlisted`), and a generation the head no longer names is deleted once the head that replaced it is in place (`commit`). A staging file a writer killed mid-write leaves under a part's name, which no later part takes, is deleted by the windows rows' next writer before it writes (`remove_staging`).
- The base, `<name>.<gen>.base`: the output's own file byte for byte, its inline header and stamps included. The head's stamps override the inline ones, so a pass that moves a stamp and changes no row writes the head alone.
- Segments, `<name>.<gen>.<n>.delta`, numbered from 1 within their generation, at most one a writer step. A segment is gzipped lines: a header naming the format, the output, the generation, the segment's number and how it merges (`segment_header`), then rows, each an upsert or a tombstone of one row in the base's own row encoding. A row in a later part supersedes every earlier part's row at its key: an upsert replaces it, and a tombstone removes it.

An output's head names how its parts merge (`Head.merge`) and every segment header repeats it, so a reader refuses a segment written for another merge (`HeadError`). A segment's rows index its generation's base, so its header also names its generation and number, and a reader refuses a segment whose generation is not the head's or whose number is not its place in the head's list (`HeadError`): a reader that pairs an old head with a refolded base fails loudly instead of merging rows against the wrong base.

By key (`MERGE_KEY`), the windows rows', whose base is in key order with one row a key, as the crate writes them. A segment's rows are in key order too: `+\t<row>` upserts a row at its key and `-\t<key>` removes the row at a key, where a key is a row's leading fields, as the output defines them. The crate's `build-tables` merges a configuration's rows against its previous parts and writes only the rows that differ, and its `replay-emitted` walks the merged rows (`engine/kernel-rs/src/row_merge.rs`); here `merge_keyed` merges them for a materialized form. At each key the row of the latest part that has one there is live, unless it is a tombstone, and a part whose keys do not strictly ascend is refused: by the crate's merge at every row, and by `merge_keyed` at every row of a segment and at a base's rows up to its last change. A reader opens every part the head lists when it reads the head (`open_parts`), so a later writer's deletes cannot reach it, since an open descriptor survives the unlink. `open_parts` checks each part's size against the head, as a reader that seeks needs, and with `sha256=True` its digest too, as the writer that merges a part and `perf_fingerprint` do, since they read every byte anyway.

The materialized form of an output is its head, base and segments merged and re-serialized into the base's layout under the head's stamps: what a writer of the whole file would have written at this content. A fold writes it as the next generation's base, and `perf_fingerprint` reads it.

One rule decides when a writer writes a new base instead of a segment, the fold (`fold_due`): when a head's segments' row bytes reach the base's or their count reaches the output's cap (`SEGMENT_CAP`), the next writer writes the materialized form as the next generation's base, and no segment follows the new base in that pass. Neither a segment's share of its base nor a stamp that moved makes a writer write a new base (#618's decision 74): a table build re-derives every row cold, so it writes a segment of the rows that differ on every pass, an alphabet change, a structure-stamp move and a crate edit included, whatever its size, and each output's route is decided from its head before its writer writes anything, never from a count of what the writer writes.

At most one output folds a pass (`claim_fold`), so the largest fold a pass writes is one base. The pass is the artifact cycle's run (`CYCLE_RUN_ENV`, which every process of a pass inherits), whose claim is one small file in the cycle's directory (`cycle_paths.CYCLE_VAR`, `cycle_paths.FOLD_CLAIM_NAME`) holding the run and the output that holds it, or, outside a cycle, the process, which holds its claim in memory, one for each cycle directory it names, so a test's own directory starts with none. An output whose fold is due and that does not hold the claim writes a segment and waits for a later pass, up to `FOLD_OVERRUN` segments past its cap (`fold_forced`), where it folds whether or not another output folded that pass.

The head's `content` is the output's identity for a reader that takes it from the file: a writer moves it when the rows move and keeps it when it writes the head alone, or when a fold writes a base whose rows are the ones the head already served (`Head.identity`).
"""

from __future__ import annotations

import gzip
import hashlib
import heapq
import json
import os
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import BinaryIO, Protocol

from engine.pipeline import output_sink
from engine.tools import cycle_paths

HEAD_FORMAT = "ams-row-delta-head/1"
SEGMENT_FORMAT = "ams-row-delta-segment/1"
MERGE_KEY = "key"
_MERGES = (MERGE_KEY,)
# The segment cap for every output in this format (#618's decision 53): the windows rows. A reader holds one stream a segment, and at 16 the folds add 0.160 to 0.399 GB to a rune edit at 45 runes, where caps of 8 would add 0.270 to 0.433.
SEGMENT_CAP = 16
# How many segments past its cap an output whose fold is due waits for the pass's one fold before it folds anyway (#618's decision 53): six outputs reaching the cap on one pass fold on six successive passes, the last at its cap plus five.
FOLD_OVERRUN = 5
# `cycle_timings.CYCLE_RUN_ENV`, restated because importing cycle_timings would put its imports into every closure that holds this module, as `spec_load.CYCLE_RUN_ENV` restates it; engine/test_row_delta.py ties the two.
CYCLE_RUN_ENV = "AMS_CYCLE_RUN"
UPSERT = b"+"
TOMBSTONE = b"-"


class Sink(Protocol):
    """What a part's rows are written to: the gzip stream `write_part` opens."""

    def write(self, data: bytes, /) -> int: ...


class HeadError(ValueError):
    """Raised when a head or one of its parts cannot be trusted: a head that does not parse or names another output, a part whose size or sha256 is not the head's, or a segment whose generation or number is not the place the head gives it."""


@dataclass(frozen=True)
class Part:
    """One part as the head lists it: its file name, size and sha256, its rows and their bytes (uncompressed lines), which the fold compares."""

    name: str
    size: int
    sha256: str
    rows: int
    rows_bytes: int

    def document(self) -> dict:
        return {
            "name": self.name,
            "size": self.size,
            "sha256": self.sha256,
            "rows": self.rows,
            "rows_bytes": self.rows_bytes,
        }

    @classmethod
    def parse(cls, document: object) -> Part:
        if not isinstance(document, dict):
            raise HeadError(f"a head lists a part as {document!r}")
        try:
            part = cls(
                str(document["name"]),
                int(document["size"]),
                str(document["sha256"]),
                int(document["rows"]),
                int(document["rows_bytes"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise HeadError(f"a head lists a part it does not describe: {error!r}") from None
        return part


@dataclass(frozen=True)
class Head:
    """One output's head: see the module docstring. `merge` is how its parts merge, `MERGE_KEY`."""

    output: str
    generation: int
    content: int
    stamps: dict
    base: Part
    segments: tuple[Part, ...]
    merge: str

    @property
    def parts(self) -> tuple[Part, ...]:
        return (self.base, *self.segments)

    @property
    def segment_rows_bytes(self) -> int:
        return sum(part.rows_bytes for part in self.segments)

    @property
    def identity(self) -> str:
        return f"{self.output}@{self.content}"

    def document(self) -> dict:
        return {
            "format": HEAD_FORMAT,
            "output": self.output,
            "generation": self.generation,
            "content": self.content,
            "stamps": self.stamps,
            "base": self.base.document(),
            "segments": [part.document() for part in self.segments],
            "merge": self.merge,
        }


def head_name(output: str) -> str:
    return f"{output}.head"


def base_name(output: str, generation: int) -> str:
    return f"{output}.{generation}.base"


def segment_name(output: str, generation: int, number: int) -> str:
    return f"{output}.{generation}.{number}.delta"


def head_path(directory: Path, output: str) -> Path:
    return Path(directory) / head_name(output)


def read_head(directory: Path, output: str) -> Head | None:
    """Return the head of `output` under `directory`, or None when there is none. A head that does not parse, or names another output or format, raises `HeadError`."""
    path = head_path(directory, output)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    return parse_head(raw, output)


def parse_head(raw: bytes, output: str) -> Head:
    """Parse `raw`, the bytes of `output`'s head file, as `read_head` does, for a reader that opened the file itself. A head that does not parse, or names another output or format, raises `HeadError`."""
    name = head_name(output)
    try:
        document = json.loads(raw)
    except ValueError as error:
        raise HeadError(f"{name} does not parse: {error}") from None
    if not isinstance(document, dict) or document.get("format") != HEAD_FORMAT:
        raise HeadError(f"{name} is not an {HEAD_FORMAT} head")
    if document.get("output") != output:
        raise HeadError(f"{name} names the output {document.get('output')!r}")
    stamps = document.get("stamps")
    segments = document.get("segments")
    if not isinstance(stamps, dict) or not isinstance(segments, list):
        raise HeadError(f"{name} holds no stamps or no segment list")
    try:
        generation, content = int(document["generation"]), int(document["content"])
    except KeyError, TypeError, ValueError:
        raise HeadError(f"{name} names no generation") from None
    merge = document.get("merge")
    if merge not in _MERGES:
        raise HeadError(f"{name} merges its parts by {merge!r}")
    head = Head(
        output,
        generation,
        content,
        stamps,
        Part.parse(document.get("base")),
        tuple(Part.parse(part) for part in segments),
        merge,
    )
    if head.base.name != base_name(output, generation):
        raise HeadError(f"{name} lists {head.base.name} as generation {generation}'s base")
    for number, part in enumerate(head.segments, start=1):
        if part.name != segment_name(output, generation, number):
            raise HeadError(f"{name} lists {part.name} as segment {number} of generation {generation}")
    return head


def file_sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


@dataclass
class OpenParts:
    """The parts one head lists, each open for reading: `handles[0]` is the base and `handles[n]` segment `n`. Close it when done."""

    head: Head
    handles: list[BinaryIO] = field(default_factory=list)

    def close(self) -> None:
        handles, self.handles = self.handles, []
        for handle in handles:
            handle.close()

    def __enter__(self) -> OpenParts:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def open_parts(directory: Path, head: Head, *, sha256: bool = False) -> OpenParts:
    """Open every part `head` lists and check each against it: its size always, and its sha256 when `sha256` is true, reading the part through once and returning to its start. A part that is missing or differs raises `HeadError`, with every part opened so far closed."""
    opened = OpenParts(head)
    try:
        for part in head.parts:
            try:
                handle = open(Path(directory) / part.name, "rb")
            except FileNotFoundError:
                raise HeadError(f"{part.name} is missing") from None
            opened.handles.append(handle)
            if os.fstat(handle.fileno()).st_size != part.size:
                raise HeadError(f"{part.name} is not the {part.size} bytes its head records")
            if sha256:
                if hashlib.file_digest(handle, "sha256").hexdigest() != part.sha256:
                    raise HeadError(f"{part.name} does not hash to the sha256 its head records")
                handle.seek(0)
        return opened
    except BaseException:
        opened.close()
        raise


class _Counting:
    """A binary sink that hashes and counts what passes through it into `handle`, so a writer learns its part's size and sha256 without reading the part back, which a part routed to the null device could not give."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self._digest = hashlib.sha256()
        self.size = 0

    def write(self, data) -> int:
        self._handle.write(data)
        self._digest.update(data)
        size = memoryview(data).nbytes
        self.size += size
        return size

    def flush(self) -> None:
        self._handle.flush()

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def write_part(
    directory: Path, name: str, fill: Callable[[Sink], tuple[int, int]], *, gzip_name: str | None = None
) -> Part:
    """Write one part, `name` under `directory`, through `output_sink.replace_output` and return its `Part`. `fill` writes the part's rows into a gzip stream at level 1 with a fixed mtime and returns the rows and their uncompressed bytes. The gzip header names `gzip_name`, by default the part's own name, never the staging file's; an empty `gzip_name` names no file, as a windows base does."""
    written: dict[str, Part] = {}

    def staged(staging: Path) -> None:
        with open(staging, "wb") as raw:
            counting = _Counting(raw)
            with gzip.GzipFile(
                filename=name if gzip_name is None else gzip_name,
                fileobj=counting,
                mode="wb",
                mtime=0,
                compresslevel=1,
            ) as stream:
                rows, rows_bytes = fill(stream)
        written["part"] = Part(name, counting.size, counting.hexdigest(), rows, rows_bytes)

    output_sink.replace_output(Path(directory) / name, writer=staged)
    return written["part"]


def segment_header(output: str, generation: int, number: int, merge: str) -> bytes:
    """Return a segment's header line: its format, output, generation and number, and how it merges."""
    header = {
        "format": SEGMENT_FORMAT,
        "output": output,
        "generation": generation,
        "segment": number,
        "merge": merge,
    }
    return (json.dumps(header) + "\n").encode()


def check_segment_header(line: bytes, output: str, generation: int, number: int, merge: str) -> None:
    """Check a segment's header line against the head that lists it: its format, its output, generation and number, and how it merges. A header that names another raises `HeadError`."""
    try:
        header = json.loads(line)
    except ValueError as error:
        raise HeadError(f"segment {number} has no header: {error}") from None
    if not isinstance(header, dict) or header.get("format") != SEGMENT_FORMAT:
        raise HeadError(f"segment {number} is not an {SEGMENT_FORMAT} segment")
    if (header.get("output"), header.get("generation"), header.get("segment")) != (
        output,
        generation,
        number,
    ):
        raise HeadError(
            f"{output} lists segment {number} of generation {generation}, whose header names segment "
            f"{header.get('segment')} of generation {header.get('generation')}"
        )
    if header.get("merge") != merge:
        raise HeadError(
            f"{output} merges by {merge}, and segment {number}'s header says it merges by {header.get('merge')}"
        )


def gzipped_header(stream: gzip.GzipFile, output: str, number: int) -> bytes:
    """Read a gzipped segment's header line, raising `HeadError` for a segment that is not gzipped."""
    try:
        return stream.readline()
    except gzip.BadGzipFile as error:
        raise HeadError(f"segment {number} of {output} is not a gzipped segment: {error}") from None


def _keyed_rows(lines: Iterable[bytes], output: str, number: int) -> Iterator[tuple[bytes, bytes]]:
    for line in lines:
        op, tab, payload = line.partition(b"\t")
        if op not in (UPSERT, TOMBSTONE) or not tab:
            raise ValueError(f"segment {number} of {output} holds a row that is not an upsert or a tombstone")
        yield op, payload


def keyed_segment_rows(
    handle: BinaryIO, output: str, generation: int, number: int
) -> Iterator[tuple[bytes, bytes]]:
    """Yield one segment's rows of a merge by key from an open handle, from its start, each as its operation and its payload with its newline (a row for an upsert, a key for a tombstone), after checking its header names `output`, `generation`, `number` and a merge by key. A header that names another, a merge by probe among them, raises `HeadError`, and so does a segment that is not gzipped."""
    handle.seek(0)
    with gzip.GzipFile(fileobj=handle, mode="rb") as stream:
        check_segment_header(gzipped_header(stream, output, number), output, generation, number, MERGE_KEY)
        yield from _keyed_rows(stream, output, number)


def merge_keyed(
    base_rows: Iterable[bytes],
    segments: Sequence[Iterable[tuple[bytes, bytes]]],
    key: Callable[[bytes], list[bytes]],
    tombstone_key: Callable[[bytes], list[bytes]],
) -> Iterator[bytes]:
    """Yield the live rows of a base and its segments merged by key, in key order: the materialized rows. `base_rows` yields the base's rows without its header lines, each of `segments` yields one segment's `(operation, payload)` rows (`keyed_segment_rows`), oldest first, `key` gives a row's key and `tombstone_key` a tombstone's, each as the list of its fields, which compare field by field. The segments are merged among themselves first, the latest winning at each key, and the base streams past them, so a base row costs one key comparison, and the base's rows past the last change stream through untouched. A segment whose keys do not strictly ascend, or a base whose keys do not up to its last change, raises `ValueError`; the crate's merge checks every row of every part (`engine/kernel-rs/src/row_merge.rs`)."""

    def keyed(
        number: int, rows: Iterable[tuple[bytes, bytes]]
    ) -> Iterator[tuple[list[bytes], int, bytes, bytes]]:
        previous: list[bytes] | None = None
        for op, payload in rows:
            at = key(payload) if op == UPSERT else tombstone_key(payload)
            if previous is not None and at <= previous:
                raise ValueError(f"segment {number} is out of key order at {at!r}")
            previous = at
            yield at, -number, op, payload

    def latest() -> Iterator[tuple[list[bytes], bytes, bytes]]:
        held: tuple[list[bytes], int, bytes, bytes] | None = None
        for item in heapq.merge(*(keyed(number, rows) for number, rows in enumerate(segments, start=1))):
            if held is None or item[0] != held[0]:
                if held is not None:
                    yield held[0], held[2], held[3]
                held = item
        if held is not None:
            yield held[0], held[2], held[3]

    changes = latest()
    change = next(changes, None)
    previous: list[bytes] | None = None
    base = iter(base_rows)
    for row in base:
        if change is None:
            yield row
            yield from base
            return
        at = key(row)
        if previous is not None and at <= previous:
            raise ValueError(f"the base is out of key order at {at!r}")
        previous = at
        while change is not None and change[0] < at:
            if change[1] == UPSERT:
                yield change[2]
            change = next(changes, None)
        if change is not None and change[0] == at:
            if change[1] == UPSERT:
                yield change[2]
            change = next(changes, None)
        else:
            yield row
    while change is not None:
        if change[1] == UPSERT:
            yield change[2]
        change = next(changes, None)


def fold_due(head: Head, cap: int | None = None) -> bool:
    """The fold: whether the writer that finds `head` writes the materialized form as the next generation's base, once it holds the pass's fold (`claim_fold`). `cap` is the output's segment cap, `SEGMENT_CAP` unless the output names another."""
    return bool(head.segments) and (
        head.segment_rows_bytes >= head.base.rows_bytes
        or len(head.segments) >= (SEGMENT_CAP if cap is None else cap)
    )


def fold_forced(head: Head, cap: int | None = None) -> bool:
    """Whether `head` lists `FOLD_OVERRUN` segments past its cap, so its writer folds whether or not another output holds the pass's fold."""
    return len(head.segments) >= (SEGMENT_CAP if cap is None else cap) + FOLD_OVERRUN


_process_claims: dict[Path, str] = {}


def claim_fold(output: str) -> bool:
    """Claim the pass's one fold for `output` and return whether `output` holds it: True when no other output claimed it this pass, or `output` did, and False when another did. Under a cycle the claim is the file `cycle_paths.FOLD_CLAIM_NAME` in `cycle_paths.CYCLE_VAR`, holding the run (`CYCLE_RUN_ENV`) and the output, written through `output_sink.replace_output`; a claim another run left counts as none. Outside a cycle the process holds it, one claim for each cycle directory, which the engine suite points into each test's own directory (`engine/conftest.py`). Each writer claims once it knows its fold is due and before it writes, the windows rows before the crate starts (`run_build.build_tables`)."""
    directory = cycle_paths.CYCLE_VAR
    run = os.environ.get(CYCLE_RUN_ENV)
    if not run:
        holder = _process_claims.setdefault(directory, output)
        return holder == output
    path = directory / cycle_paths.FOLD_CLAIM_NAME
    try:
        held = json.loads(path.read_bytes())
    except FileNotFoundError, ValueError:
        held = None
    if isinstance(held, dict) and held.get("run") == run:
        return held.get("output") == output
    output_sink.replace_output(path, json.dumps({"run": run, "output": output}) + "\n")
    return True


def _part_pattern(output: str) -> re.Pattern[str]:
    return re.compile(rf"{re.escape(output)}\.\d+\.(?:base|\d+\.delta)")


def remove_matching(directory: Path, pattern: re.Pattern[str], listed: Collection[str] = ()) -> list[str]:
    """Delete every file under `directory` whose whole name `pattern` matches and `listed` does not hold, and return their names: the parts no head lists, or the staging files a killed writer left, of an output whose names one pattern covers."""
    removed = []
    for path in sorted(Path(directory).iterdir()):
        if pattern.fullmatch(path.name) and path.name not in listed:
            path.unlink(missing_ok=True)
            removed.append(path.name)
    return removed


def remove_unlisted(directory: Path, output: str, head: Head | None) -> list[str]:
    """Delete every base and segment of `output` under `directory` that `head` does not list (all of them when `head` is None) and return their names. A staging file is not a part and is left to the writer that owns its name."""
    listed = {part.name for part in head.parts} if head is not None else set()
    return remove_matching(directory, _part_pattern(output), listed)


def staging_pattern(names: re.Pattern[str]) -> re.Pattern[str]:
    """The pattern of the staging files (`output_sink.STAGING_SUFFIX`) of the files `names` matches."""
    return re.compile(rf"(?:{names.pattern}){re.escape(output_sink.STAGING_SUFFIX)}")


def remove_staging(directory: Path, output: str) -> list[str]:
    """Delete every staging file of `output`'s parts and head under `directory` (the name with `output_sink.STAGING_SUFFIX` added) and return their names. Only a writer killed while it filled one leaves it, and a part's name carries its generation and number, so no later part may take that name and replace it. A writer calls this before it writes anything of `output`, while no other writer of `output` runs, as the windows rows' plan does (`run_build._route_of`)."""
    names = re.compile(rf"{_part_pattern(output).pattern}|{re.escape(head_name(output))}")
    return remove_matching(directory, staging_pattern(names))


def commit(directory: Path, head: Head) -> list[str]:
    """Put `head` in place, the commit point, and then delete the parts it does not list: an older generation's, and any a failed pass left. Returns the names deleted."""
    output_sink.replace_output(
        head_path(directory, head.output), json.dumps(head.document(), indent=1) + "\n", keep_if_equal=True
    )
    return remove_unlisted(directory, head.output, head)


def with_segment(head: Head, part: Part, stamps: dict) -> Head:
    """Return `head` with `part` as its next segment, its stamps replaced and its content moved."""
    return replace(head, stamps=stamps, segments=(*head.segments, part), content=head.content + 1)
