"""The decision-table and join-table data model, and the readers and digests for the table artifacts the kernel writes.

The kernel (`engine/kernel-blood`) builds both tables and nothing here folds. `engine/kernel-blood/enumerate.blood` enumerates the windows. `engine/kernel-blood/grain.blood`, `engine/kernel-blood/rulefold.blood` and `engine/kernel-blood/fold.blood` hold the prospect-divergence pass, the per-input rule fold, and the join fold, `engine/kernel-blood/artifacts.blood` gives the text of the settlement TSV and the join TSV, and `engine/kernel-blood/windows.blood` writes the windows payload. What reads its rules, reachable cells, and join rows back goes through `read_windows` and `read_join_tsv`. `engine/test_table.py` replays the kernel's rules against its rows on the mini fixture as an independent check of the fold, and `gate:conform` checks that the compiled font agrees with settlement.

A build makes one table, `every-set` (`TABLE`), for every combination of the settlement sets: each join row carries the mask of combinations whose texts reach it (`JoinRow.under`), the head the same masks for each cell beside a boundary (`Combinations`), and a configuration's view is what is reached under its combination (`joins_under`). The kernel tabulates settlement over every (settled left, rune, right1, right2) window reachable, by fixpoint over reachable left states, so the table is exact. Windows that formation makes impossible are left out, except that a ligature's component pair is enumerated where the late-formation guard blocks the ligature. A window with a formed ligature as its input or at right1 is enumerated only where that ligature's guard does not block. A ZWNJ-locked entry-bearing input is enumerated under its locked copy's name (`model.locked_glyph_name`).

Rows carry two deep slots, `right3` and `right4`. The kernel splits a window by the third raw token only where both nearer slots are letters and the window's outcome can still depend on that token, and by the fourth token likewise one slot deeper. Elsewhere the slot holds `#NA`. `engine/kernel-blood/live.blood` decides which windows are split. A deep slot the kernel splits holds a class id (`deep_class_id`) standing for the letters that settle identically there, listed in `deep_classes`. Class rows are expanded back to labels before folding (`expanded_transitions` on this side), and the fold, the joint-flag pass, the join fold, and the rules all read that expanded stream, so `Rule` objects hold labels only. `_assert_window_arity` checks at import that `Window` and `Rule` have `model.RIGHT_WINDOW_SLOTS` right slots.

`engine/kernel-blood/rulefold.blood` specifies how each input's rows are compressed into rules and the order of those rules. The kernel checks the rules by replaying the rows against them under first-match-wins (`engine/kernel-blood/first_rows.blood`).

A row is joint when either of two conditions holds: the final tiebreak broke a ranking tie between candidates that differ in junction, or the optimistic prospect differs from the follower's settled choice. Both TSV artifacts are diff-stable: a deterministic row order, provenance pointers, and deterministic labels.

The windows artifact stores a built table so the conformance sweep does not rebuild from unchanged sources: the rules, the reachable cells, one certificate per rule, and the enumerated windows, stamped with `fingerprint.tables_value` over the sources the enumeration read. `read_windows` returns the windows as `Window` rows, labels only, which is all a replay reads. The head alone gives the reachable cells, the witness stage's certificates, and the cells settled immediately before and after a ZWNJ (`zwnj_before`, `zwnj_after`; `Grain.beside` in `engine/kernel-blood/fold.blood`), whose product is the set of pairs a ZWNJ separates and which the kern stage reads as breaks, since no join row crosses a boundary, and the same two sets beside the run edge and beside the namer dot (`BESIDE_KEYS`), the cells a non-letter glyph the stage kerns stands beside, each list with the combinations each of its cells is beside under (`combinations`, which also holds each rule's combinations). `table_digest` hashes `combinations`; neither digest in this module reads the certificates, which are evidence about the rules, not part of what the rules say, or the beside lists, which are a function of the window rows the digests already cover.

The table's windows artifact is held in two files and the segment format (`engine/pipeline/row_delta.py`), all written by the font builder's table build (`engine/build-blood/table_build.blood`):

- The head file, `windows-every-set.head.json.gz` (`windows_head_file`): the payload's head line exactly as the kernel writes it, the marker, a tab, the JSON head and a newline, gzipped as a base is, so `read_windows` reads it with `windows=False` as it reads a whole payload.
- The rows, the output `windows-every-set.tsv.gz` (`WINDOWS_OUTPUT`): a head, `windows-every-set.tsv.gz.head` (`windows_head_path`), which merges its parts by key (`row_delta.MERGE_KEY`), lists a base, a whole payload as the kernel wrote it once, its inline head line included, and the segments of the rows that differ that later builds wrote over it. Its stamps are the build's `inputs`, the kernel's `table_digest` over the table's own rows and the head file's name, size and sha256, so the head is the single commit point for both files.

`read_windows_head` is the one Python reader of the table's head, and the review's table diff (`engine/sweep-blood/table_diff.blood`) and the glyph chain (`engine/build-blood/tables.blood`) are the two others, which their own tests hold to the same checks. It checks the head file against the head's stamps before it parses it (`read_head_line`), so a head file a build left without committing its head reads as a missing build, never as a current stamp over old rows. Every Python reader of the head (`run_build.serialized_tables` and through it the conformance sweep, `--kern-only`, the artifact cycle's stamp checks and the deep tools, `deep_sweep.targeted_lines`, and the review server's kern routes, which read only the cells (`cells_only`)) goes through it, and `engine/test_windows.py`'s contract test fails on any other. The materialized form of the rows (`materialized_windows`) is the head file's line, the column line and the base and segments merged by key: the whole payload the kernel would write for the same table, byte for byte (#618's decision 48), which `read_materialized_windows` reads, and `materialized_table_digest` hashes as it streams without building the rows, for the check of an accepted snapshot's rows in `engine/review/accept.py`.
"""

from __future__ import annotations

import errno
import gzip
import hashlib
import io
import itertools
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Generator, Iterable, Iterator, Mapping, Protocol

from engine.pipeline import row_delta
from engine.pipeline.model import RIGHT_WINDOW_SLOTS, CellId

# The one table a build makes, for every combination of the settlement sets, and the name its files carry.
TABLE = "every-set"

EDGE_LABEL = "#EDGE"
NA_LABEL = "#NA"
BOUNDARYISH = {EDGE_LABEL, NA_LABEL, "space", "uni200C", "periodcentered"}
BOUNDARY_LOOKAHEAD_CLASS = ("uni200C", "space", "periodcentered")

DEEP_CLASS_PREFIX = "#C"


def deep_class_id(members: tuple[str, ...]) -> str:
    """Return the content-addressed id for a deep-slot member set: `#C` plus the first 12 hex digits of the SHA-256 of the tab-joined members, which the caller passes sorted. Identical member sets therefore share one id across contexts, configurations, and builds, which keeps cross-configuration artifact comparison meaningful. The `#` prefix keeps ids out of the glyph namespace, and no id is in `BOUNDARYISH`. The kernel mints the ids (`class_label` in `engine/kernel-blood/product.blood`), and `engine/test_table.py` checks a kernel-built table's tokens against this function."""
    digest = hashlib.sha256("\t".join(members).encode()).hexdigest()
    return f"{DEEP_CLASS_PREFIX}{digest[:12]}"


@dataclass(frozen=True, slots=True)
class Window:
    """The label view of one settlement window: the slots that key it and the outcome. This is all a replay reads, so it is all the windows artifact stores and all `read_windows` returns."""

    input_glyph: str
    left: str
    right1: str
    right2: str
    right3: str
    right4: str
    outcome: str

    @property
    def key(self) -> tuple[str, str, str, str, str, str]:
        return (self.input_glyph, self.left, self.right1, self.right2, self.right3, self.right4)


@dataclass(frozen=True)
class Rule:
    input_glyph: str
    backtrack: tuple[str, ...] | None
    look1: tuple[str, ...] | None
    look2: tuple[str, ...] | None
    look3: tuple[str, ...] | None
    look4: tuple[str, ...] | None
    outcome: str
    provenance: tuple[str, ...]
    joint: bool


def _assert_window_arity(expected: int) -> None:
    window_slots = sum(
        1 for name in Window.__dataclass_fields__ if name.startswith("right") and name[5:].isdigit()
    )
    rule_slots = sum(
        1 for name in Rule.__dataclass_fields__ if name.startswith("look") and name[4:].isdigit()
    )
    if window_slots != expected or rule_slots != expected:
        raise AssertionError(
            f"model.RIGHT_WINDOW_SLOTS = {expected} but table.Window carries {window_slots} right slots and table.Rule {rule_slots} look slots — a chain-cap raise without the matching table widening would bake records past the window in silently; widen table/settle/emit_gsub/conform/tablediff together with the constant"
        )


_assert_window_arity(RIGHT_WINDOW_SLOTS)


@dataclass(frozen=True, slots=True)
class JoinRow:
    left: str
    right: str
    junction: str  # a height name or "break"
    extension: int
    under: int  # the combinations whose texts reach the join, bit n for the combination numbered n (`Combinations`); never zero


@dataclass(frozen=True)
class Combinations:
    """The settlement sets of a table in the bit order of a combination's number: bit i of a combination's number is `sets[i]`, which is the order the kernel gives (`LetterCombinations.sets`), not a sorted one. With the head's masks: for each beside list, the combinations each of its cells is beside under, in the list's order; and for each rule, in rule order, the combinations whose rows the fold's replay credits it with."""

    sets: tuple[str, ...]
    beside: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    rules: tuple[int, ...] = ()

    def number(self, config: str) -> int:
        """The number of the combination a configuration token names (`default`, or set names joined by `+`). Raises `ValueError` for a set the table does not have."""
        if config == "default":
            return 0
        number = 0
        for name in config.split("+"):
            if name not in self.sets:
                raise ValueError(
                    f"{config}: {name} is no settlement set of the table ({', '.join(self.sets)})"
                )
            number |= 1 << self.sets.index(name)
        return number


def joins_under(joins: JoinTable, config: str) -> tuple[JoinRow, ...]:
    """The join rows a configuration's texts reach, in the table's order: those whose `under` holds its combination's bit."""
    bit = 1 << Combinations(joins.sets).number(config)
    return tuple(row for row in joins.rows if row.under & bit)


@dataclass
class DecisionTable:
    config: str
    transitions: tuple[Window, ...] = ()
    rules: tuple[Rule, ...] = ()
    identity_guard_rules: int = 0
    cited_provenance: frozenset[str] = (
        frozenset()
    )  # YAML pointers of every record the engine fired while tabulating this configuration (Engine.fired) and of every record a rule cites; the dead-policy check reads them to decide which records are exercised
    deep_classes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    certificates: tuple[tuple[str, ...], ...] = (
        ()
    )  # one token stream per rule, in rule order, built by the kernel to make that rule fire (`engine/kernel-blood/certificate.blood`); the kernel's `witness-rules` settles each and checks that its rule fires in the build's witness stage
    zwnj_before: frozenset[str] | None = (
        None  # the labels of the cells settled immediately before a ZWNJ (`Grain.beside` in `engine/kernel-blood/fold.blood`); None for a head that lists none
    )
    zwnj_after: frozenset[str] | None = None  # the labels of the cells settled immediately after a ZWNJ
    edge_before: frozenset[str] | None = (
        None  # the same two sets beside the run edge, which are the cells a glyph the font has no class for stands beside (`Collection.add_beside_glyphs` in `engine/kernel-blood/kern_breaks.blood`)
    )
    edge_after: frozenset[str] | None = None
    namer_dot_before: frozenset[str] | None = None  # the same two sets beside the namer dot
    namer_dot_after: frozenset[str] | None = None
    combinations: Combinations = field(
        default_factory=lambda: Combinations(())
    )  # the table's sets and its beside and rule masks; a configuration built alone (`--alone=`) has no sets and every mask 1
    _cells: frozenset[CellId] = field(default_factory=frozenset)

    def reachable_cells(self) -> frozenset[CellId]:
        return self._cells

    def joint_rows(self) -> frozenset[int]:
        return frozenset(index for index, rule in enumerate(self.rules) if rule.joint)

    def expanded_transitions(self) -> Iterator[Window]:
        """Yield the label-grain row stream: each class row expanded to its full member product at right3 × right4, with boundary labels and `#NA` passed through. Each expanded row copies the class row's outcome, which is valid because a class's members settle identically. Rows come in `Window.key` order with no duplicate keys, because the member sets at one base are disjoint. On a label-grain table this is `transitions` unchanged."""
        if not self.deep_classes:
            yield from self.transitions
            return
        expanded: list[Window] = []
        for row in self.transitions:
            members3 = self.deep_classes.get(row.right3)
            members4 = self.deep_classes.get(row.right4)
            if members3 is None and members4 is None:
                expanded.append(row)
                continue
            for member3 in members3 if members3 is not None else (row.right3,):
                if members4 is None:
                    expanded.append(replace(row, right3=member3))
                else:
                    for member4 in members4:
                        expanded.append(replace(row, right3=member3, right4=member4))
        expanded.sort(key=lambda r: r.key)
        yield from expanded

    def write_tsv(self, path: Path) -> None:
        lines = [
            f"# settlement table, config {self.config}",
            "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance",
        ]
        for rule in self.rules:
            lines.append(
                "\t".join(
                    (
                        rule.input_glyph,
                        " ".join(rule.backtrack) if rule.backtrack else "-",
                        " ".join(rule.look1) if rule.look1 else "-",
                        " ".join(rule.look2) if rule.look2 else "-",
                        " ".join(rule.look3) if rule.look3 else "-",
                        " ".join(rule.look4) if rule.look4 else "-",
                        rule.outcome,
                        "joint" if rule.joint else "-",
                        "; ".join(dict.fromkeys(p for p in rule.provenance if p)),
                    )
                )
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")


@dataclass
class JoinTable:
    config: str
    sets: tuple[
        str, ...
    ] = ()  # the settlement sets in the bit order of a combination's number (`Combinations`)
    rows: tuple[JoinRow, ...] = ()

    def write_tsv(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(join_tsv(self))


JOIN_COLUMNS = ("left", "right", "junction", "extension", "under")
_JOIN_COMMENT = "# join table, config "
_JOIN_SETS = ", sets "
_HEX_DIGITS = frozenset("0123456789abcdef")


def join_tsv(joins: JoinTable) -> str:
    """Return a join table's text: the comment naming the config and its sets in bit order, the column line, then one line per row, its `under` in lowercase hexadecimal digits with no prefix. `JoinTable.write_tsv` writes it, `read_join_tsv` reads it back, and `kernel_exec.resolve_kern` hands it to the kernel's kern resolution, which reads it with `read_join_tsv` in `engine/kernel-blood/artifacts.blood`."""
    lines = [f"{_JOIN_COMMENT}{joins.config}{_JOIN_SETS}{','.join(joins.sets)}", "\t".join(JOIN_COLUMNS)]
    lines.extend(
        "\t".join((row.left, row.right, row.junction, str(row.extension), format(row.under, "x")))
        for row in joins.rows
    )
    return "\n".join(lines) + "\n"


def read_join_tsv(path: Path) -> JoinTable:
    """Read a join TSV back: the inverse of `JoinTable.write_tsv`. The kernel's `build-tables` subcommand writes the file, and what works on the tables in Python reads it back, because deriving the join table again would repeat the fixpoint. Raises OSError when the file is missing and ValueError when it is not a join table in this format, among them a row whose `under` is zero, is not lowercase hexadecimal digits, or holds a bit past the table's combinations."""
    lines = path.read_text().splitlines()
    if not lines or not lines[0].startswith(_JOIN_COMMENT) or _JOIN_SETS not in lines[0]:
        raise ValueError(f"{path}: not a join table")
    config, _, listed = lines[0].removeprefix(_JOIN_COMMENT).partition(_JOIN_SETS)
    sets = tuple(listed.split(",")) if listed else ()
    if len(lines) < 2 or tuple(lines[1].split("\t")) != JOIN_COLUMNS:
        raise ValueError(f"{path}: join columns are not {JOIN_COLUMNS}")
    combinations = 1 << len(sets)
    rows = []
    for number, line in enumerate(lines[2:], 3):
        fields = line.split("\t")
        if len(fields) != len(JOIN_COLUMNS):
            raise ValueError(f"{path}: line {number} has {len(fields)} fields, expected {len(JOIN_COLUMNS)}")
        left, right, junction, extension, under = fields
        if not under or not _HEX_DIGITS.issuperset(under) or not 0 < int(under, 16) < 1 << combinations:
            raise ValueError(
                f"{path}: line {number} is under {under!r}, not a nonzero mask of {combinations} combinations in lowercase hexadecimal digits"
            )
        rows.append(JoinRow(left, right, junction, int(extension), int(under, 16)))
    return JoinTable(config=config, sets=sets, rows=tuple(rows))


WINDOWS_FORMAT = "ams-windows/4"
WINDOWS_COLUMNS = ("input", "left", "lookahead1", "lookahead2", "lookahead3", "lookahead4", "outcome")
# The head keys that list the cells settled immediately before and after a boundary, each a `DecisionTable` field of the same name: the ZWNJ, the run edge and the namer dot (`Grain.beside` in `engine/kernel-blood/fold.blood`).
BESIDE_KEYS = (
    "zwnj_before",
    "zwnj_after",
    "edge_before",
    "edge_after",
    "namer_dot_before",
    "namer_dot_after",
)
WINDOWS_COLUMN_LINE = ("\t".join(WINDOWS_COLUMNS) + "\n").encode()
WINDOWS_MARKER = f"# {WINDOWS_FORMAT}\t".encode()
# The stamps a windows output's head carries (`read_windows_head`).
INPUTS_STAMP = "inputs"
# The inputs stamp of tables built from sources no fingerprint names, a scratch build's or a test's. A build's own starts with a SHA-256 in hexadecimal digits (`run_build.tables_inputs`), so it is never this, and what takes a build's stamp from its heads refuses this one: `engine.review.snapshot.tables_stamp`, and `ams sweep snapshot-take`, whose `UNNAMED_INPUTS` in `engine/sweep-blood/windows.blood` it is.
UNNAMED_INPUTS = "unnamed-sources"
TABLE_DIGEST_STAMP = "table_digest"
HEAD_FILE_STAMP = "head_file"


# The windows rows as an output in the segment format (`row_delta`), whose head is `<name>.head` and whose parts are `<name>.<gen>.base` and `<name>.<gen>.<n>.delta`.
WINDOWS_OUTPUT = f"windows-{TABLE}.tsv.gz"


def windows_head_path(out_dir: Path) -> Path:
    """The table's windows output's head, the commit point for its rows and its head file."""
    return row_delta.head_path(Path(out_dir), WINDOWS_OUTPUT)


def windows_head_file(out_dir: Path) -> Path:
    """The table's head file, its payload's head line gzipped, which the head's `head_file` stamp names."""
    return Path(out_dir) / f"windows-{TABLE}.head.json.gz"


def joins_path(out_dir: Path) -> Path:
    """The table's join TSV."""
    return Path(out_dir) / f"joins-{TABLE}.tsv"


def settlement_path(out_dir: Path) -> Path:
    """The table's settlement TSV."""
    return Path(out_dir) / f"settlement-{TABLE}.tsv"


def windows_head(out_dir: Path) -> row_delta.Head:
    """Read the table's windows output's head. Raises `FileNotFoundError` when there is none, and `row_delta.HeadError`, a `ValueError`, when it does not read or does not merge by key."""
    path = windows_head_path(out_dir)
    head = row_delta.read_head(Path(out_dir), WINDOWS_OUTPUT)
    if head is None:
        raise FileNotFoundError(errno.ENOENT, "no windows head", str(path))
    if head.merge != row_delta.MERGE_KEY:
        raise row_delta.HeadError(f"{path.name} does not merge its parts by key")
    return head


def _head_file_bytes(out_dir: Path, head: row_delta.Head) -> bytes:
    """Read the head file `head`'s stamps name and check it against them: its name, size and sha256. A head file that differs raises `ValueError`, since the build that wrote it never committed a head over it."""
    recorded = head.stamps.get(HEAD_FILE_STAMP)
    path = windows_head_file(out_dir)
    if not isinstance(recorded, dict) or recorded.get("name") != path.name:
        raise ValueError(f"{windows_head_path(out_dir).name} names no head file {path.name}")
    raw = path.read_bytes()
    if len(raw) != recorded.get("size") or hashlib.sha256(raw).hexdigest() != recorded.get("sha256"):
        raise ValueError(
            f"{path.name} is not the head file its head records: the build that wrote it never committed"
        )
    return raw


def read_head_line(out_dir: Path) -> tuple[row_delta.Head, bytes]:
    """Read the table's windows output's head and its head file's line, the payload's head line as the kernel wrote it, checking the head file against the name, size and sha256 the head's stamps record before it is decompressed. Raises what `read_windows_head` raises for a head or a head file that is missing, does not read, or is not the one the head records. `read_windows_head` parses the line; The font builder re-stamps it on a pass that reuses the tables."""
    head = windows_head(out_dir)
    raw = _head_file_bytes(out_dir, head)
    with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as stream:
        line = stream.readline()
    return head, line


def read_windows_head(out_dir: Path, *, cells_only: bool = False) -> tuple[str, DecisionTable]:
    """Read the table from its head file, without the window rows, as `read_windows` reads a payload with `windows=False`: the fingerprint of the sources it was built from and the decision table. The one reader of the table's head: it reads the windows output's head and checks the head file against the name, size and sha256 its stamps record before it parses it (`read_head_line`). Raises OSError when the head or the head file is missing, and ValueError when either does not read, the head file is not the one the head records, or it is not a head line in this format, so a head file a build left without committing reads as a missing build.

    `cells_only` keeps only the reachable cells and the cells settled beside a ZWNJ, with no rule, certificate or deep class, which is all the kern stage reads of a head. The review server's kern routes (`engine/review/kern_routes.py`) read the table's head this way and keep the tables for their lifetime, and the rules and certificates would hold several hundred megabytes beside them.
    """
    head, line = read_head_line(out_dir)
    path = windows_head_file(out_dir)
    stamp, decision = _windows_of(_Lines(iter((line,))), False, str(path), cells_only=cells_only)
    if stamp != head.stamps.get(INPUTS_STAMP):
        raise ValueError(
            f"{path.name} is stamped {stamp!r} where its head records {head.stamps.get(INPUTS_STAMP)!r}"
        )
    return stamp, decision


_HEADER_SKIP_BYTES = 1 << 16


def check_windows_header(stream: IO[bytes] | gzip.GzipFile, name: str) -> None:
    """Read past a whole payload's head line and column line in `stream`, checking that the first begins with this format's marker and that the second is the column line. The head line, megabytes of JSON, is skipped in reads of at most 64 KiB and never held whole, since no caller needs it and a large line's pieces would stay in the reading process's footprint. A payload that fails either check raises `ValueError`."""
    if stream.read(len(WINDOWS_MARKER)) != WINDOWS_MARKER:
        raise ValueError(f"{name}: not a {WINDOWS_FORMAT} enumeration")
    while (piece := stream.readline(_HEADER_SKIP_BYTES)) and not piece.endswith(b"\n"):
        continue
    if stream.readline(len(WINDOWS_COLUMN_LINE) + 1) != WINDOWS_COLUMN_LINE:
        raise ValueError(f"{name}: window columns are not {WINDOWS_COLUMNS}")


def window_key(row: bytes) -> list[bytes]:
    """A window row's key, its six leading fields, as the list `row_delta.merge_keyed` compares field by field."""
    return row[: row.rindex(b"\t")].split(b"\t")


def _tombstone_key(payload: bytes) -> list[bytes]:
    return payload.rstrip(b"\n").split(b"\t")


def materialized_windows(out_dir: Path, *, sha256: bool = False) -> Generator[bytes, None, None]:
    """Return the table's windows output's materialized form as its lines: the head file's line, the column line, and the base's rows merged by key with its segments' (`row_delta.merge_keyed`), which is the whole payload the kernel writes for the same table, byte for byte. A head with no segment streams the base's rows after the head file's line. The head is read and every part it lists opened before this returns (`row_delta.open_parts`, which checks each part's size, and with `sha256` its digest too), so a later build's deletes cannot reach the parts; the returned generator closes them when it ends or is closed. Raises what `windows_head` and `read_windows_head` raise, and `row_delta.HeadError` for a part that is missing or differs from its head."""
    head = windows_head(out_dir)
    head_line = gzip.decompress(_head_file_bytes(out_dir, head))
    opened = row_delta.open_parts(Path(out_dir), head, sha256=sha256)
    output = WINDOWS_OUTPUT

    def lines() -> Generator[bytes, None, None]:
        try:
            yield head_line
            yield WINDOWS_COLUMN_LINE
            with gzip.GzipFile(fileobj=opened.handles[0], mode="rb") as base:
                check_windows_header(base, head.base.name)
                segments = [
                    row_delta.keyed_segment_rows(handle, output, head.generation, number)
                    for number, handle in enumerate(opened.handles[1:], start=1)
                ]
                yield from row_delta.merge_keyed(base, segments, window_key, _tombstone_key)
        finally:
            opened.close()

    return lines()


def read_materialized_windows(out_dir: Path, *, sha256: bool = False) -> tuple[str, DecisionTable]:
    """Read the table with its window rows from its windows output's materialized form (`materialized_windows`), as `read_windows` reads a whole payload."""
    return _windows_of(
        _Lines(materialized_windows(out_dir, sha256=sha256)),
        True,
        str(windows_head_path(out_dir)),
    )


class _LineSource(Protocol):
    def readline(self) -> str: ...

    def __iter__(self) -> Iterator[str]: ...


class _Lines:
    """Byte lines read as the text stream `_windows_of` reads: `readline`, then iteration over the rest."""

    def __init__(self, lines: Iterable[bytes]) -> None:
        self._lines = iter(lines)

    def readline(self) -> str:
        return next(self._lines, b"").decode("utf-8")

    def __iter__(self) -> Iterator[str]:
        return (line.decode("utf-8") for line in self._lines)


def _cell_key(cell: CellId) -> tuple:
    return (cell.rune, cell.stance, cell.entry or "", cell.exit or "", cell.adjustments)


def _rule_row(rule: Rule) -> list:
    slots = (rule.backtrack, rule.look1, rule.look2, rule.look3, rule.look4)
    return [
        rule.input_glyph,
        *(list(slot) if slot is not None else None for slot in slots),
        rule.outcome,
        list(rule.provenance),
        rule.joint,
    ]


def _rule_of(row: list) -> Rule:
    input_glyph, *slots, outcome, provenance, joint = row
    backtrack, look1, look2, look3, look4 = (tuple(slot) if slot is not None else None for slot in slots)
    return Rule(input_glyph, backtrack, look1, look2, look3, look4, outcome, tuple(provenance), joint)


def read_windows(source: Path | IO[str], windows: bool = True) -> tuple[str, DecisionTable]:
    """Read a whole windows payload back: return the fingerprint of the sources the table was built from, and the table with `Window` rows as its transitions. `write_windows` in `engine/kernel-blood/windows.blood` writes the payload and the font builder gzips it, so the format is defined on both sides and `WINDOWS_FORMAT` is where a mismatch is caught. `windows=False` stops after the head, so a caller that wants only the rules and the reachable cells reads one line and the rest of the gzip stream is never decompressed; the head file a build keeps is that one line, gzipped. Raises OSError when the file is missing and ValueError when it is not an enumeration in this format. A caller that must decide whether to trust the artifact compares the returned fingerprint itself. The table on disk is read through `read_windows_head` or `read_materialized_windows`, which read its head and check what it records.

    A path is opened as gzip. An open text stream is read as is, which lets the build read the head line it kept of the plain payload the kernel wrote without compressing it first.
    """
    if isinstance(source, Path):
        with gzip.open(source, "rt") as handle:
            return _windows_of(handle, windows, str(source))
    return _windows_of(source, windows, str(getattr(source, "name", source)))


def _windows_of(
    handle: IO[str] | _LineSource, windows: bool, name: str, cells_only: bool = False
) -> tuple[str, DecisionTable]:
    marker, _, payload = handle.readline().rstrip("\n").partition("\t")
    if marker != f"# {WINDOWS_FORMAT}":
        raise ValueError(f"{name}: not a {WINDOWS_FORMAT} enumeration")
    head = json.loads(payload)
    del payload
    cells = frozenset(
        CellId(rune, stance, entry, exit_, tuple(adjustments))
        for rune, stance, entry, exit_, adjustments in head["cells"]
    )
    beside: dict[str, frozenset[str] | None] = {
        key: frozenset(head[key]) if key in head else None for key in BESIDE_KEYS
    }
    listed = head["combinations"]
    combinations = Combinations(
        tuple(listed["sets"]),
        {key: tuple(masks) for key, masks in listed["beside"].items()},
        tuple(listed["rules"]),
    )
    if cells_only:
        return head["inputs"], replace(
            DecisionTable(config=head["config"], combinations=combinations, _cells=cells), **beside
        )
    rows: tuple[Window, ...] = ()
    if windows:
        if tuple(handle.readline().rstrip("\n").split("\t")) != WINDOWS_COLUMNS:
            raise ValueError(f"{name}: window columns are not {WINDOWS_COLUMNS}")
        intern = {}
        rows = tuple(
            Window(*(intern.setdefault(label, label) for label in line.rstrip("\n").split("\t")))
            for line in handle
        )
    decision = DecisionTable(
        config=head["config"],
        transitions=rows,
        rules=tuple(_rule_of(row) for row in head["rules"]),
        identity_guard_rules=head["identity_guard_rules"],
        cited_provenance=frozenset(head["cited_provenance"]),
        deep_classes={token: tuple(members) for token, members in head["deep_classes"]},
        certificates=tuple(tuple(tokens) for tokens in head.get("certificates", ())),
        combinations=combinations,
        _cells=cells,
    )
    return head["inputs"], replace(decision, **beside)


def windows_digest(decision: DecisionTable) -> str:
    """Return a hash of a table's settlement rows: the ordered rules, the deep-class map, and the enumerated windows, in the forms the windows artifact stores them, without the inputs stamp. The stamp changes on any hashed source edit, but this digest changes only when settlement does, so it answers whether an ink-only rune edit changed any window. The class map is hashed because a token's member set is part of what a row says."""
    digest = hashlib.sha256()
    digest.update(decision.config.encode())
    digest.update(json.dumps([_rule_row(rule) for rule in decision.rules], separators=(",", ":")).encode())
    digest.update(
        json.dumps(
            [[token, list(members)] for token, members in sorted(decision.deep_classes.items())],
            separators=(",", ":"),
        ).encode()
    )
    for row in decision.transitions:
        digest.update(
            "\t".join(
                (row.input_glyph, row.left, row.right1, row.right2, row.right3, row.right4, row.outcome)
            ).encode()
        )
        digest.update(b"\n")
    return digest.hexdigest()


def table_digest(decision: DecisionTable, joins: JoinTable) -> str:
    """Return a hash of everything a table's build produces: the ordered rules with their provenance and joint flags, every stored window row, the join rows with the combinations each reaches under, the reachable cells, the cited provenance, the identity-guard count, and the head's `combinations` (`combinations_json`), so a change to which combinations reach a row, a cell or a rule moves it. Two builds that should agree, such as before and after a refactor, are compared with this digest. The kernel computes the same digest over what it writes (`engine/kernel-blood/windows.blood`), and the tests hold it to this one. `windows_digest` is narrower: it leaves out the join rows, the cells, the cited provenance, and the guard count, so it answers only whether the settlement rows changed. The deep-class map is not hashed separately, because class ids are content-addressed, so a changed member set changes the ids in the rows that cite it."""
    rows = (
        "\t".join(
            (row.input_glyph, row.left, row.right1, row.right2, row.right3, row.right4, row.outcome)
        ).encode()
        + b"\n"
        for row in decision.transitions
    )
    h = hashlib.sha256()
    for part in _table_digest_parts(decision, joins, rows):
        h.update(part)
    return h.hexdigest()


def materialized_table_digest(out_dir: Path, joins: JoinTable) -> str:
    """Return `table_digest` of the table as its windows output's materialized form holds it (`materialized_windows`, every part's size and sha256 checked against its head), without building its `Window` rows: the rules, cells, cited provenance and guard count from the head line, as `read_windows` reads them, and each row line hashed as it streams, checked to hold the seven fields `_windows_of` splits, since a row's digest line is those fields joined by tabs. Raises what `materialized_windows` raises, and `ValueError` for a head line or column line `_windows_of` refuses and for a row of another width."""
    name = str(windows_head_path(out_dir))
    lines = materialized_windows(out_dir, sha256=True)
    try:
        _, decision = _windows_of(_Lines(itertools.islice(lines, 1)), False, name)
        if tuple(next(lines, b"").decode("utf-8").rstrip("\n").split("\t")) != WINDOWS_COLUMNS:
            raise ValueError(f"{name}: window columns are not {WINDOWS_COLUMNS}")
        h = hashlib.sha256()
        for part in _table_digest_parts(decision, joins, _row_digest_lines(lines, name)):
            h.update(part)
        return h.hexdigest()
    finally:
        lines.close()


def _row_digest_lines(lines: Iterable[bytes], name: str) -> Iterator[bytes]:
    """Yield each window row line of a materialized payload as `table_digest` hashes the row `_windows_of` makes of it: its seven tab-separated fields, decoded as `_windows_of` decodes them, joined by tabs and ended with a newline."""
    width = len(WINDOWS_COLUMNS)
    for line in lines:
        fields = line.decode("utf-8").rstrip("\n").split("\t")
        if len(fields) != width:
            raise ValueError(f"{name}: a window row has {len(fields)} fields, expected {width}")
        yield "\t".join(fields).encode() + b"\n"


def _table_digest_parts(decision: DecisionTable, joins: JoinTable, rows: Iterable[bytes]) -> Iterator[bytes]:
    """Yield what `table_digest` hashes, in order, with `rows` as the window rows' lines."""
    yield f"config\t{decision.config}\n".encode()
    for rule in decision.rules:
        yield (
            "\t".join(
                (
                    rule.input_glyph,
                    " ".join(rule.backtrack) if rule.backtrack else "-",
                    " ".join(rule.look1) if rule.look1 else "-",
                    " ".join(rule.look2) if rule.look2 else "-",
                    " ".join(rule.look3) if rule.look3 else "-",
                    " ".join(rule.look4) if rule.look4 else "-",
                    rule.outcome,
                    "joint" if rule.joint else "-",
                    "; ".join(dict.fromkeys(p for p in rule.provenance if p)),
                )
            ).encode()
            + b"\n"
        )
    yield b"--windows--\n"
    yield from rows
    yield b"--joins--\n"
    for join_row in joins.rows:
        yield (
            "\t".join(
                (
                    join_row.left,
                    join_row.right,
                    join_row.junction,
                    str(join_row.extension),
                    format(join_row.under, "x"),
                )
            ).encode()
            + b"\n"
        )
    yield b"--cells--\n"
    for cell in sorted(decision.reachable_cells(), key=_cell_key):
        yield f"{cell.rune}\t{cell.stance}\t{cell.entry}\t{cell.exit}\t{cell.adjustments}\n".encode()
    yield b"--provenance--\n"
    for pointer in sorted(decision.cited_provenance):
        yield pointer.encode() + b"\n"
    yield f"--guards--\t{decision.identity_guard_rules}\n".encode()
    yield b"--combinations--\n"
    yield combinations_json(decision.combinations).encode() + b"\n"


def combinations_json(combinations: Combinations) -> str:
    """The head's `combinations` object as the kernel writes it (`combinations_json` in `engine/kernel-blood/windows.blood`), which `table_digest` hashes: compact, its keys `sets`, `beside` (in `BESIDE_KEYS` order) and `rules`."""
    document = {
        "sets": list(combinations.sets),
        "beside": {key: list(combinations.beside[key]) for key in BESIDE_KEYS if key in combinations.beside},
        "rules": list(combinations.rules),
    }
    return json.dumps(document, separators=(",", ":"))
