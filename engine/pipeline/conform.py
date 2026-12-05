"""The conformance sweep's shared vocabulary, and the settle memo the build's walks share.

The conformance sweep shapes every text up to a maximum length with HarfBuzz and compares the result with the kernel's settlement of the same text. Its per-text loop and its checks are the sweep binary's (`engine/sweep-rs/src/sweep.rs`), one `ams-sweep` process a unit, which `run_build_gates.run_font_conformance` and `engine/tools/deep_sweep.py` run through `engine/tools/sweep_runner.py`. The comparison allows no exception, so any divergence is a compiler defect. This module holds what the Python side of every sweep shares: the configurations the font is accepted under and the length each is swept to (`SETTLEMENT_CONFIGS`, `OVERLAY_CONFIGS`, `COSMETIC_CONFIGS`, `SWEEP_MAX_LENGTH`, `OVERLAY_MAX_LENGTH`, `COSMETIC_MAX_LENGTH`), a unit's texts (`sweep_texts`) and the letters a configuration's texts must hold for the deep sweep to shape them (`renamed_runes`, `trigger_letters`, `unconfined_feature_records`), the kern assignment every shaped break is checked against (`KernSides`, `load_kern_sides`), the anchors and splitters the binary's facts file carries (`anchors_in_font_units`, `splitting_boundary_chars`), and the result a unit returns and the merges of units and configurations into the summary (`ConformanceConfigResult`, `merge_unit_results`, `merge_conformance_results`, `ConformReport`).

The isolated-overlay configuration (ss10, `OVERLAY_CONFIGS`) has no settlement to compare against. Read-back checks on every build that the ss10 input substitution covers every letter cmap glyph and that no copy appears in any formation sequence, marker line, ZWNJ lock class, or settlement input. So under ss10 every letter renders as its copy at its `hmtx` advance plus its kern, and nothing forms or attaches. The conformance sweep checks this at `OVERLAY_MAX_LENGTH`: single letters show that each letter maps to its copy, and pairs show that no pair forms or joins, and that each moves by exactly its kern.

A cosmetic configuration (ss06 and ss06+ss07, `COSMETIC_CONFIGS`) settles as its settlement configuration does and redraws each unjoined cell of a stance with a `cosmetic:` record after every settlement lookup. The sweep walks it whole to `COSMETIC_MAX_LENGTH`, settling under its settlement features (`model.settlement_features`) and expecting those names with the cosmetic copies substituted (`model.cosmetic_renames`). Read-back checks that each cosmetic lookup is registered under its set alone, runs after every other lookup, and substitutes only anchorless cell glyphs by same-advance anchorless copies, and spec_load keeps every cosmetic set out of the conditions and unlocks, so the short sweep covers every text.

**Kerning.** At a break the kern lookup adds the stage's value to the first glyph's advance, across a ZWNJ as at any other break, and a space or the namer dot between two letters leaves the two unkerned. The namer dot is itself a kern glyph when the registry lists it (`model.ScriptRegistry.kern_glyphs`), and then a letter and the dot beside it are a break like any other, checked against the same assignment; the sweep's texts hold no other kern glyph. HarfBuzz's cursive attachment sets an attached glyph's offset and advance from its entry anchor without changing their difference, so at every slot that does not exit into a join, `x_advance − x_offset` is the glyph's `hmtx` advance plus that kern (`sweep.rs`'s `check_break_advances`). A shaped break between two letters whose sides are no facing pair in the stage's assignment is a divergence of its own (`kern-side`): the stage missed a break HarfBuzz reaches, even when each glyph has its sides from other breaks. A text split at a ZWNJ equals its segments shaped alone once the kern across the split is added to the slot before it (`check_split_buffer`). These checks read the assignment the font was compiled from, `kern-classes.json` beside it (`load_kern_sides`, which the facts file carries); read-back has already checked that the font's kern lookup gives exactly that assignment.

The conformance sweep does not check rule coverage; other stages do. Read-back (engine/pipeline/readback.py) checks that the compiled font holds every emitted rule at its planned position. The crate's fold fails the table build on any rule that no replayed row first-matches (`fold::assert_outcome_partition`). The witness stage (`witness.check_rule_certificates`, run by `run_build` over the certificates the crate writes beside the rules) settles a string that fires each rule. The crate's `replay-strings` subcommand (`engine/kernel-rs/src/replay.rs`, `run_build.run_replay_strings`) checks enumeration completeness: whether each live raw window a string reaches is one the fixpoint enumerated with its slot restrictions satisfied, or one it left at `#NA` or never reached, which the font handles with a wildcard or default rule. It replays the settled-window walk and the first-matching rule over the persisted rules at `run_build.REPLAY_MAX_LENGTH` on every build, over every text after a code or structure change and, after a rune edit, over the texts naming an edited rune or a rune whose records read one (`run_build.replay_families`).

What only the conformance sweep checks is what needs the real binary: HarfBuzz's application semantics (lookup interaction across features, backtrack reading settled glyphs across subtable breaks, default-ignorable skipping, class matching, Extension indirection) and whether the 6-slot window abstraction is sufficient. Certificates cannot test the second, because they are built from that abstraction. `make conform-deep` (engine/tools/deep_sweep.py) runs the same sweep, split-buffer check included, at maximum length 5 or more on demand, less the texts a configuration other than `default` settles and shapes as `default` does. It becomes due when `emit_gsub.behavior_classes`, the font-compilation code, or the uharfbuzz version changes, so a rune edit that adds no new rule shape does not make it due. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline once per build, so the conformance sweep does not check them per shaped slot.

The settle memo is one output per settlement configuration under engine/out/build, `settle-memo-<config>.bin` (`SettleMemoFile`), keyed per family (engine/pipeline/settle_memo_keys.py): the windows the string replay settled, which the witness stage reads through `_SettledWindowWalk`, whose crate settles each distinct raw window it lacks once, in a batch, so every recurrence is a lookup. The output is held in `row_delta`'s segment format with the probe merge: a head lists a base, a whole file in the layout `_write_settle_memo` states, and up to `row_delta.SEGMENT_CAP` segments past it before a fold, each writer step's own (`_settle_memo_segment`): its rows in the same layout, its Bloom filter and dead bitmaps naming the earlier rows it drops, and the head records the stamp and family keys each part was settled under. A reader maps every part the head lists (`_MemoStore`). The string replay is the memo's one writer: every full replay (`read_replay_memo`, from the window memo the `replay-strings` subcommand writes into a pipe it inherits) compares its refill with the standing content and writes a segment of what differs, the head alone, or the refill whole as a base (`compare_replay`), the route decided before any writer of its step writes (`plan_settle_memos`), so after it the memo serves exactly the windows its texts reach. A narrowed replay writes nothing, and a row naming a family edited since serves nothing until the next full replay, since a reader drops it at load. The conformance sweep shares no memo: each of its units settles in its own process.

`_SettledWindowWalk` is the entry point `settle_memo_keys.SETTLE_MEMO_CODE_PATHS` is derived from: every module it reaches is in the memo's stamp.

The crate does all settlement, through `kernel_exec`. `_SettledWindowWalk` sends waves of distinct raw windows to `kernel_exec.settle_windows`. The certificate check (`witness.check_rule_certificates`) calls `kernel_exec.guard_sweep` once and passes its verdicts to every formation call below it. Nothing here re-derives a settled cell.
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import itertools
import json
import mmap
import operator
import os
import pickle
import struct
import sys
import time
from array import array
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Callable, Iterable, Iterator, Literal, Mapping, Sequence, cast

from engine.pipeline import (
    geometry,
    kernel_exec,
    output_sink,
    row_delta,
    settle,
    settle_memo_keys,
)

# `BOUNDARY_GLYPH_NAMES` and `spec_alphabet` are re-exported: the sweeps' callers read them as `conform.BOUNDARY_GLYPH_NAMES` and `conform.spec_alphabet`.
from engine.pipeline.labels import (
    BOUNDARY_GLYPH_NAMES,
    _BOUNDARY_KIND_LABELS,
    features_for_config,
    formed_labels,
    spec_alphabet,
)
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    ResolvedSpec,
    Settled,
    raw_rename_map,
)
from engine.tools import console
from engine.tools.peak_rss import ReapedPeaks

ZWNJ = "\u200c"
ZWNJ_SENTINEL = "<zwnj>"
# The configurations letters settle under. Each has its own settlement table, join table, window enumeration, settle memo, and rule-witness run. One crate `build-tables` process enumerates them all, `default` first and the others as deltas over it or from scratch beside it.
SETTLEMENT_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
# The isolated-overlay taste configurations (`model.isolated_overlay_active`). Nothing settles under them, so they have no table. The conformance sweep covers them at `OVERLAY_MAX_LENGTH`, relying on read-back's isolation check. `engine/test_conform.py` checks that this tuple matches the registry's `overlay: isolated` features.
OVERLAY_CONFIGS = ("ss10",)
# The configurations that hold a cosmetic set (`model.cosmetic_features`), each of which settles as its settlement configuration does (`model.settlement_features`): ss06 as `default`, ss06+ss07 as ss07. A cosmetic set only redraws unjoined shapes after settlement, so these have no table, no settle memo and no review units. The conformance sweep shapes each to `COSMETIC_MAX_LENGTH` against its settlement configuration's stream with the cosmetic copies substituted (`model.cosmetic_renames`), and read-back checks the cosmetic lookups themselves (`readback._check_cosmetic`). `engine/test_conform.py` checks that this tuple is exactly the acceptance configurations that hold a cosmetic set.
COSMETIC_CONFIGS = ("ss06", "ss06+ss07")
# Every configuration the font is accepted under: what the conformance sweep shapes and the Manual pins replay against.
ACCEPTANCE_CONFIGS = SETTLEMENT_CONFIGS + OVERLAY_CONFIGS + COSMETIC_CONFIGS
SWEEP_MAX_LENGTH = 4
# The overlay sweep's length, whatever the conformance sweep's maximum length. Single letters show that each cmap glyph maps to its copy, and pairs show that no pair forms, joins, or moves. Together with read-back's isolation check, that covers every text.
OVERLAY_MAX_LENGTH = 2
# The cosmetic sweep's length, whatever the conformance sweep's maximum length. Every state of a redrawn stance appears by length 3 (unjoined, entered, exiting, both, and after a ZWNJ or the namer dot), and kerning reads only neighbors, so a font whose cosmetic lookup substitutes only unjoined cells after settlement (read-back) and a spec whose conditions name no cosmetic set (spec_load) shape every longer text as its settlement configuration does with the same substitutions.
COSMETIC_MAX_LENGTH = 3
# How many divergences a configuration's result and the merged report keep in full. Every divergence is counted by kind, but a red sweep at a deep maximum length can diverge on millions of texts, and the summaries print only this many.
EXEMPLAR_LIMIT = 20
SETTLE_MEMO_FORMAT = "ams-settle-memo/4"
SETTLE_MEMO_SEGMENT_FORMAT = "ams-settle-memo-segment/1"
# Windows per block when memo entries are encoded as a file's tables and columns (`_memo_blocks`), so the key tuples of a whole memo are never held beside their columns.
SETTLE_MEMO_BLOCK = 65536
# Rows per block when the replay's streaming absorb reads the crate's window memo (`read_replay_memo`): 0.46 MB of a narrow memo and 0.92 MB of a wide one, so each block and its remapped copies stay under a megabyte, the size of block the spawn worker's allocator reuses from one block to the next.
REPLAY_MEMO_BLOCK_ROWS = 1 << 15
# The longest head, label or record line the streaming absorb reads before it refuses the memo as malformed.
_REPLAY_MEMO_LINE_CAP = 1 << 16
_SETTLE_MEMO_READ_ERRORS = (
    OSError,
    struct.error,
    EOFError,
    pickle.UnpicklingError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)


@dataclass
class Divergence:
    text: str
    config: str
    position: int
    expected: str
    got: str
    kind: str


@dataclass
class DivergenceExemplar:
    """A divergence kept in full, with its text's length and its text's rank among the texts of that length in `itertools.product` order over the alphabet, so exemplars from separate sweeps can be put back in sweep order."""

    divergence: Divergence
    length: int
    rank: int


@dataclass
class ConformReport:
    font: str
    sequences: int = 0
    shaping_runs: int = 0
    divergences_by_kind: dict[str, int] = field(default_factory=dict)
    exemplars: list[DivergenceExemplar] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def divergence_count(self) -> int:
        return sum(self.divergences_by_kind.values())

    @property
    def passed(self) -> bool:
        return self.divergence_count == 0

    def write(self, path: Path) -> None:
        summary: dict[str, object] = {
            "font": self.font,
            "sequences": self.sequences,
            "shaping_runs": self.shaping_runs,
            "divergences": self.divergence_count,
            "divergences_by_kind": dict(self.divergences_by_kind),
            "pass": self.passed,
            "notes": self.notes,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        output_sink.write_output(path, json.dumps(summary, indent=2) + "\n", keep_if_equal=True)


def splitting_boundary_chars(spec: ResolvedSpec) -> frozenset[str]:
    """The characters of every boundary token with `splits_runs` set in the registry: space and ZWNJ. The namer dot does not split runs."""
    return frozenset(
        chr(token.codepoint) for token in spec.registry.boundary_tokens.values() if token.splits_runs
    )


def normalize_expected(names: list[str]) -> list[str]:
    return [ZWNJ_SENTINEL if name in ("uni200C", "zwnj", ZWNJ) else name for name in names]


KERN_CLASSES_JSON = "kern-classes.json"
# The format `kern.write_classes` writes (`kern.KERN_CLASSES_FORMAT`). conform.py does not import the kern stage, which would put it in the settle memo's code closure (`settle_memo_keys.SETTLE_MEMO_CODE_PATHS`); engine/test_conform.py checks that the two agree.
KERN_CLASSES_FORMAT = "ams-kern-classes/2"
KERN_PIXEL = geometry.PIXEL


@dataclass(frozen=True)
class KernSides:
    """The kern lookup's assignment as the build compiled it (`kern-classes.json`): each glyph's leading side and following side by name, and the value of every facing pair in font units, 0 included, keyed by the two side names."""

    leading: Mapping[str, str]
    following: Mapping[str, str]
    values: Mapping[tuple[str, str], int]

    def value(self, left: str, right: str) -> int | None:
        """The kern the font adds to `left`'s advance before `right`, in font units, or None when the two glyphs' sides are not a facing pair: either glyph has no side on its face, or each has one from other breaks and the stage never met the two across one. Only a break missing from the stage's list gives None."""
        lead = self.leading.get(left)
        follow = self.following.get(right)
        if lead is None or follow is None:
            return None
        return self.values.get((lead, follow))


def load_kern_sides(path: Path) -> KernSides:
    """Read `kern-classes.json` (`kern.classes_document`) into a `KernSides`. Raises `ValueError` for a document in another format and `OSError` for a file that does not read."""
    document = json.loads(Path(path).read_text())
    if not isinstance(document, dict) or document.get("format") != KERN_CLASSES_FORMAT:
        raise ValueError(f"{path}: not a {KERN_CLASSES_FORMAT} document")
    return KernSides(
        leading=dict(document["leading"]),
        following=dict(document["following"]),
        values={(lead, follow): by * KERN_PIXEL for lead, follow, by in document["values"]},
    )


def anchors_in_font_units(glyphs_by_name: Mapping[str, GlyphRecord]) -> Callable[[str], dict | None]:
    """Return the lookup from a glyph name to its entry and exit anchors in font units, or None for a glyph the inventory does not hold. The lookup converts each glyph once and hands every caller the same dict, so a caller must not change it."""
    pixel = geometry.PIXEL
    offset = geometry.INK_X_OFFSET
    converted: dict[str, dict | None] = {}

    def convert(anchor):
        if anchor is None:
            return None
        return ((anchor[0] + offset) * pixel, anchor[1] * pixel)

    def lookup(glyph_name: str) -> dict | None:
        try:
            return converted[glyph_name]
        except KeyError:
            record = glyphs_by_name.get(glyph_name)
            anchors = (
                None if record is None else {"entry": convert(record.entry), "exit": convert(record.exit)}
            )
            converted[glyph_name] = anchors
            return anchors

    return lookup


def raw_labels(
    spec: ResolvedSpec, text: str, features: frozenset[str], guard_verdicts: settle.FormationGuard
) -> list[str]:
    """The labels the settlement lookup sees for `text`, after formation, the marker renaming, and the ZWNJ lock. Formation goes through `settle.form_ligatures`, so the late-formation guard applies here as it does in the kernel and the emitted lookup. `guard_verdicts` is the crate's verdicts for this spec (`kernel_exec.guard_sweep`), computed once by the caller."""
    by_codepoint = {
        info.codepoint: name for name, info in spec.registry.families.items() if info.codepoint is not None
    }
    boundary_by_codepoint = {token.codepoint: name for name, token in spec.registry.boundary_tokens.items()}
    tokens: list[settle.RightToken] = []
    for ch in text:
        cp = ord(ch)
        if cp in boundary_by_codepoint:
            tokens.append(settle.RightToken(boundary_by_codepoint[cp]))
        elif cp in by_codepoint:
            tokens.append(settle.RightToken("letter", by_codepoint[cp]))
        else:
            raise ValueError(f"U+{cp:04X} outside the spec alphabet")
    return formed_labels(spec, settle.form_ligatures(spec, tokens, guard_verdicts), features)


_WINDOW_BOUNDARIES = frozenset({"space", "uni200C", "periodcentered"})
_EDGE_LABEL = "#EDGE"
_NA_LABEL = "#NA"


def _window_rights(labels: list[str], index: int) -> tuple[str, str, str, str]:
    """The four right slots of the raw settlement window at `index`. Each slot is the next label along, `#EDGE` past the end of the buffer, or `#NA` once the slot before it is a boundary, the edge, or `#NA`, because no record reads past a boundary.

    The table's deep-slot structure plays no part here. A rule that dropped a slot matches any token at it (`witness._first_matching_rule`), so a raw token at a slot the enumeration never split matches the same rule HarfBuzz would. Keying the settle memo on all four raw slots is sound without any relevance check, because the crate reads exactly these slots of a case line. It is also faster: measured on the live alphabet at the conformance sweep's maximum length, the probes that decided which slots to blank cost far more than the blanking saved. `witness._matched_windows` and `_SettledWindowWalk` both call this, so the replay and the memo key read the same window.
    """
    right1 = labels[index + 1] if index + 1 < len(labels) else _EDGE_LABEL
    right2 = (
        _NA_LABEL
        if right1 in _WINDOW_BOUNDARIES or right1 == _EDGE_LABEL
        else (labels[index + 2] if index + 2 < len(labels) else _EDGE_LABEL)
    )
    right3 = (
        _NA_LABEL
        if right2 in _WINDOW_BOUNDARIES or right2 in (_EDGE_LABEL, _NA_LABEL)
        else (labels[index + 3] if index + 3 < len(labels) else _EDGE_LABEL)
    )
    right4 = (
        _NA_LABEL
        if right3 in _WINDOW_BOUNDARIES or right3 in (_EDGE_LABEL, _NA_LABEL)
        else (labels[index + 4] if index + 4 < len(labels) else _EDGE_LABEL)
    )
    return right1, right2, right3, right4


def _label_family(label: str) -> str:
    return label.split(".")[0]


_Window = tuple[str, str, str, str, str, str]
_Ask = tuple[str, str, str, str, str]
_Outcome = tuple[Settled, str, str]


@dataclass
class _WalkState:
    """One text partway through a walk: its tokens and labels, the settled stream and names so far, the position reached, and, while it waits at a memo miss, the window it waits on. Between waves a state is finished (`index` past the last token), waiting at a letter position whose window the memo does not yet hold, or, during a `prefill` under `on_error="drop"`, stopped at a refused window."""

    text: str
    tokens: list[settle.RightToken]
    labels: list[str]
    settled: list[Settled]
    names: list[str]
    lefts: list[str]
    index: int = 0
    window: _Window | None = None

    @property
    def left(self) -> settle.LeftContext:
        """The left context of the position reached: the edge at the start, the boundary before it, or the settled letter before it. Only a memo miss reads it, to write its case line, so it is built on demand."""
        if self.index == 0:
            return settle.LeftContext("edge")
        kind = self.tokens[self.index - 1].kind
        if kind != "letter":
            return settle.LeftContext(kind)
        return settle.LeftContext("letter", self.settled[self.index - 1])


@dataclass(frozen=True)
class _RefusedWindow:
    """A window the crate would not settle, stored in the memo in place of its outcome. Only a walk built with `on_error="drop"` records one, so that a prefill can continue past it. A later `walk` or `walk_many` that reaches this window raises the refusal."""

    message: str


_MEMO_PREFIX = struct.Struct("<Q")
_MEMO_MIX = (
    0x9E3779B97F4A7C15,
    0xBF58476D1CE4E5B9,
    0x94D049BB133111EB,
    0xD6E8FEB86659FD93,
    0xA0761D6478BD642F,
    0xE7037ED1A0B428DB,
)
_MEMO_HASH_BITS = 64
_MEMO_WORD = (1 << _MEMO_HASH_BITS) - 1
_BLOOM_BLOCK_BYTES = row_delta.BLOOM_BLOCK_BITS // 8
_MEMO_HEADER_CAP = 1 << 26
_MemoTypecode = Literal["H", "I"]
_MemoColumn = array | memoryview
_MEMO_TYPECODE_OF_WIDTH: dict[int, _MemoTypecode] = {2: "H", 4: "I"}


def _memo_typecode(count: int) -> _MemoTypecode:
    """The array typecode for an id column: `H` while the table it indexes fits in sixteen bits, otherwise `I`."""
    return "H" if count <= 1 << 16 else "I"


def _memo_aligned(offset: int) -> int:
    """The first eight-byte boundary at or after `offset`. Every section of a settle memo file starts on one, so a mapped column can be cast in place whatever its typecode."""
    return (offset + 7) & ~7


def _memo_slots(columns: Sequence[Iterable[int]], slots: int) -> Iterator[int]:
    """The starting index slot of each row of `columns`, in row order, by the hash `_MemoStore.probe` uses: each id times its column's constant in `_MEMO_MIX`, summed modulo 2^64, keeping the top bits that address `slots`. It is built from C-level maps, so a pass over millions of rows runs no Python-level loop."""
    mask = (1 << _MEMO_HASH_BITS) - 1
    shift = _MEMO_HASH_BITS - (slots.bit_length() - 1)
    total = map(operator.mul, columns[0], itertools.repeat(_MEMO_MIX[0]))
    for column, mix in zip(columns[1:], _MEMO_MIX[1:]):
        total = map(operator.add, total, map(operator.mul, column, itertools.repeat(mix)))
    return map(operator.rshift, map(mask.__and__, total), itertools.repeat(shift))


def _memo_index(columns: Sequence[_MemoColumn], values: _MemoColumn) -> tuple[array, bytearray | None]:
    """Build the open-addressed index over `columns` and return it with a keep mask. The index has the smallest power-of-two slot count at least 2N for N rows, each slot holding row + 1 or 0 for empty, probed linearly from `_memo_slots`. A row whose key an earlier row already holds gives that row its value and is dropped, as a later dict entry replaces an earlier one in place. The mask is None when every key is distinct, and otherwise flags the rows to keep."""
    rows = len(values)
    slots = 1 << (2 * rows - 1).bit_length() if rows else 0
    index = array("I", [0]) * slots
    keep: bytearray | None = None
    if not rows:
        return index, keep
    mask = slots - 1
    c0, c1, c2, c3, c4, c5 = columns
    for row, slot in enumerate(_memo_slots(columns, slots)):
        while True:
            other = index[slot]
            if not other:
                index[slot] = row + 1
                break
            other -= 1
            if (
                c0[other] == c0[row]
                and c1[other] == c1[row]
                and c2[other] == c2[row]
                and c3[other] == c3[row]
                and c4[other] == c4[row]
                and c5[other] == c5[row]
            ):
                values[other] = values[row]
                if keep is None:
                    keep = bytearray(b"\x01") * rows
                keep[row] = 0
                break
            slot = (slot + 1) & mask
    return index, keep


def _memo_column(view: memoryview, start: int, length: int, typecode: _MemoTypecode) -> Sequence[int]:
    """`length` bytes of the mapping at `start` as a column of `typecode`. The file's columns are always little-endian, so this is a cast over the mapping on a little-endian host and a byteswapped copy on a big-endian one."""
    section = view[start : start + length]
    if sys.byteorder == "little":
        return section.cast(typecode)
    copied = array(typecode)
    copied.frombytes(section)
    copied.byteswap()
    return copied


def _memo_view(column: _MemoColumn | bytes) -> memoryview:
    """`column` as the little-endian bytes the file stores: a view over the column itself on a little-endian host, so a write copies nothing, and a byteswapped copy on a big-endian one."""
    view = memoryview(column)
    if sys.byteorder == "little" or view.itemsize == 1:
        return view.cast("B")
    copied = array(_MEMO_TYPECODE_OF_WIDTH[view.itemsize])
    copied.frombytes(view.cast("B"))
    copied.byteswap()
    return memoryview(copied).cast("B")


def _zeroed_column(typecode: _MemoTypecode, rows: int) -> memoryview:
    """A column of `rows` zero ids of `typecode` in anonymous memory, which the system maps zeroed a page at a time as the column is first written, so a column preallocated from a memo's head holds no page before its rows arrive, and goes back to the system whole once its last view is released."""
    size = rows * array(typecode).itemsize
    if not size:
        return memoryview(array(typecode))
    return memoryview(mmap.mmap(-1, size)).cast(typecode)


def _memo_hashes(columns: Sequence[Iterable[int]]) -> array:
    """Each row's 64-bit hash, the sum of each id times its column's constant in `_MEMO_MIX` modulo 2^64, whose top bits `_memo_slots` keeps: a segment's Bloom filter is keyed on it (`row_delta.bloom_filter`, which `_settle_memo_segment` hands it a block of rows at a time), so a probe hashes a window once for every part. Built from C-level maps."""
    total = map(operator.mul, columns[0], itertools.repeat(_MEMO_MIX[0]))
    for column, mix in zip(columns[1:], _MEMO_MIX[1:]):
        total = map(operator.add, total, map(operator.mul, column, itertools.repeat(mix)))
    return array("Q", map(_MEMO_WORD.__and__, total))


class _ChainPastRows(Exception):
    """A probe chain longer than its part's rows, which only a corrupt index holds."""


@dataclass
class _MemoPart:
    """One part of a settle memo a store maps, base or segment: its name, the store row its first row is (`offset`), its rows, the labels and outcomes its own tables list (`listed_labels`, `listed_outcomes`) and the labels listed through it (`labels`), so a key naming a later label cannot be in it; its columns, values and probe index as views over its mapping; for a segment its Bloom filter (`filter`, `blocks` blocks) and how many earlier rows its rows restated when it was written (`shadows`); and how many of its rows the store serves (`live`)."""

    name: str
    offset: int
    rows: int
    listed_labels: int
    listed_outcomes: int
    labels: int
    columns: list[Sequence[int]]
    values: Sequence[int]
    index: Sequence[int]
    shift: int
    mask: int
    blocks: int = 0
    filter: memoryview | None = None
    shadows: int = 0
    live: int = 0


def _memo_part_header(view: memoryview) -> tuple[dict, int]:
    """The header pickle a part starts with, and where the section after it starts. A part shorter than its prefix, a prefix out of range or a header that is not a mapping raises."""
    size = len(view)
    if size < _MEMO_PREFIX.size:
        raise ValueError("shorter than its header prefix")
    (header_length,) = _MEMO_PREFIX.unpack_from(view)
    if header_length > _MEMO_HEADER_CAP or _MEMO_PREFIX.size + header_length > size:
        raise ValueError("header prefix out of range")
    header = pickle.loads(view[_MEMO_PREFIX.size : _MEMO_PREFIX.size + header_length])
    if not isinstance(header, dict):
        raise ValueError("a header that is not a mapping")
    return header, _memo_aligned(_MEMO_PREFIX.size + header_length)


def _memo_part_layout(
    view: memoryview, header: dict, offset: int, trailing: Sequence[int] = ()
) -> tuple[list, list, list[Sequence[int]], Sequence[int], Sequence[int], list[int]]:
    """Lay one part out from its header, at `offset` past it: its tables pickle (the labels and outcomes it lists) and its six id columns, value column and probe index as views over `view`, then the start of each of the `trailing` sections of the lengths given, a segment's filter and dead bitmaps. A header that disagrees with itself or runs past the part raises."""
    size = len(view)
    rows, label_count, outcome_count, slots, tables_length = (
        int(header[key]) for key in ("rows", "labels", "outcomes", "slots", "tables")
    )
    typecode, value_typecode = header["typecode"], header["value_typecode"]
    if (
        typecode not in ("H", "I")
        or value_typecode not in ("H", "I")
        or min(rows, label_count, outcome_count, slots, tables_length) < 0
        or (rows and (slots & (slots - 1) or slots < 2 * rows))
        or (not rows and slots)
    ):
        raise ValueError("malformed header")
    if offset + tables_length > size:
        raise ValueError("truncated before its tables")
    labels, items = pickle.loads(view[offset : offset + tables_length])
    if (
        not isinstance(labels, list)
        or not isinstance(items, list)
        or len(labels) != label_count
        or len(items) != outcome_count
    ):
        raise ValueError("tables disagree with the header")
    offset = _memo_aligned(offset + tables_length)
    itemsize = array(typecode).itemsize
    spans = [rows * itemsize] * 6 + [rows * array(value_typecode).itemsize, slots * 4, *trailing]
    starts: list[int] = []
    for span in spans:
        starts.append(offset)
        offset = _memo_aligned(offset + span)
    if offset > size:
        raise ValueError(f"{size} bytes where its header lays out {offset}")
    columns = [_memo_column(view, start, span, typecode) for start, span in zip(starts[:6], spans[:6])]
    values = _memo_column(view, starts[6], spans[6], value_typecode)
    index = _memo_column(view, starts[7], spans[7], "I")
    return labels, items, columns, values, index, starts[8:]


def _open_memo_head(directory: Path, output: str) -> tuple[row_delta.Head | None, os.stat_result | None]:
    """The head of a settle memo output and the status of the head file it was read through, or (None, None) when there is none. A head that does not parse raises `row_delta.HeadError`."""
    try:
        handle = open(row_delta.head_path(directory, output), "rb")
    except FileNotFoundError:
        return None, None
    with handle:
        status = os.fstat(handle.fileno())
        return row_delta.parse_head(handle.read(), output), status


def _memo_source(head: row_delta.Head | None) -> tuple:
    """What a writer checks the settle memo it planned against by: a head's generation, content generation and parts with their sizes and sha256, or nothing."""
    if head is None:
        return ("none",)
    return (
        "head",
        head.generation,
        head.content,
        tuple((part.name, part.size, part.sha256) for part in head.parts),
    )


def settle_memo_source(memo: SettleMemoFile) -> tuple:
    """The settle memo at `memo.path` as a writer checks it (`_memo_source`) read from disk now, `("unreadable",)` for a head that does not parse."""
    try:
        head, _status = _open_memo_head(memo.path.parent, memo.path.name)
    except row_delta.HeadError, OSError:
        return ("unreadable",)
    return _memo_source(head)


class _MemoStore:
    """One configuration's settle memo, mapped read-only: the part of a walk's memo loaded from disk. The memo is a head and the parts it lists, a base and its segments (`row_delta`'s segment format with the probe merge).

    `load` reads the head, opens and maps every part it lists with each part's size checked against the head, and keeps the mappings and their file objects until `close`. It reads the parts' tables into Python: `labels` (every part's label table in part order, interned: a segment lists only the labels no earlier part lists, so the ids of every part index this one table), `label_ids` (its inverse), and `outcomes` (each part's outcomes in part order, each passed through the walk's `_outcome`, so they are the same objects `windows` holds; an outcome whose cell the spec cannot name, for which `_outcome`'s `geometry.display_name` raises `LookupError`, as it does for a cell of a rune or an anchor height the spec does not hold, is held as a placeholder, its settled item with two empty names, which no writer reads past the settled item). Each part's six id columns, value column and probe index, and each segment's Bloom filter, are `memoryview.cast` slices over its mapping, so they cost the worker no heap. They are pages of the parts, held once per machine in the page cache however many walks map them, and the kernel can evict them under memory pressure.

    One byte array belongs to each walk, a byte a row over every part's rows in part order, base first. `dead` flags every row this walk does not serve: every row of a part that records another stamp than `memo.stamp` (the part serves nothing), a row naming a family whose key changed since its part was settled (`settle_memo_keys.StaleMask` at label grain over the keys its part records, computed over its six columns with C-level maps and one reduce), a row whose outcome is a placeholder (one C-level map over each part's value column, made only when the tables hold a placeholder), a row a later segment's dead bitmap names, or, for a walk restricted by `load_only_asked_by`, a row whose five settlement-independent slots are outside its asks. `live` counts the rows `dead` does not flag, `stale` the rows the stale fold flags that no dead bitmap names, `loaded` the live rows plus the stale ones (a walk's `memo_windows`), `unasked` the rows the restriction dropped, and `foreign` the rows of the parts under another stamp and the rows holding a placeholder. A load with `every_stamp` (the full replay's compare) flags only the rows a dead bitmap names.

    A probe maps the window's six labels through `label_ids`, and a label the tables lack is a miss before any hashing. It hashes the six ids once as every writer did: each id times its slot's odd 64-bit constant in `_MEMO_MIX`, summed modulo 2^64. It then tests the segments newest first, each through its Bloom filter (the test `row_delta.bloom_contains` makes, keyed on that sum) and then its index, shifted right by 64 - k for its 2^k slots with linear probing from there, and then the base through its index, and returns the first live row it finds. The hash is written out so the file does not depend on Python's tuple hash, and `_memo_slots` and `_memo_hashes` are the writers' vectorized forms of it. It sums per-column products so that the ids never have to share one word: six ids at the `H` columns' 16-bit width need 96 bits, a multiply-shift over a 64-bit word that drops two of them clusters badly on the live ids, and the sum keeps chains near one probe at the writer's half-full sizing. Each part's keys are distinct (every writer keeps one row a key in a part), so a probe stops a part at the first row whose ids match, and a dead row there sends it on to the next older part.

    A window more than one live row holds is served by its newest row; the older ones are shadowed (`_shadows`). Such rows are found only in a segment whose header counts rows that restate a live earlier row's window (`shadows`), which no writer of the replay's lays out, since a full replay's segment names every standing row its refill replaces, so `_shadows` costs nothing on a memo the replay wrote. `len` and `items` read the memo one row a window: `len` counts the windows, and `items` yields each at the position of its oldest live row with the outcome of its newest.

    The load reads every part's header and tables, and reads the columns only for the stale fold, the ask restriction, or, when the tables hold a placeholder, the value column of every part not already all dead, one pass each. It does not scan for corruption. A valid index is at least half empty, so every chain reaches a row or an empty slot within N + 1 reads for a part of N rows, the last read of a miss landing on the empty slot. An id past a table or a chain longer than N + 1 reads occurs only in a corrupt part, and the probe that meets it retires every row (`_retire`), so the walk settles everything it asks from then on.

    `items` yields the live rows as (window, outcome) pairs in part order. `close` drops the views and the mappings. A walk whose memo another writer replaced reads the old inodes until then, because a mapping outlives the directory entry it was opened through, and a writer deletes a generation only once the head that replaced it is in place. A mapping that an `items` iterator still reads stays open until that iterator is released.
    """

    def __init__(self) -> None:
        self.labels: list[str] = []
        self.label_ids: dict[str, int] = {}
        self.outcomes: list[_Outcome] = []
        self.parts: list[_MemoPart] = []
        self.dead = bytearray()
        self.live = 0
        self.loaded = 0
        self.stale = 0
        self.unasked = 0
        self.retired = False
        self.refused = False
        self.foreign = 0
        self.head: row_delta.Head | None = None
        self.source: tuple | None = None
        self._order: list[_MemoPart] = []
        self._shadow: dict[int, int] | None = None
        self._mappings: list[mmap.mmap] = []
        self._handles: list[IO[bytes]] = []
        self._path: Path | None = None

    def load(
        self,
        memo: SettleMemoFile,
        spec: ResolvedSpec,
        asks: set[_Ask] | None,
        outcome_of: Callable[[Settled], _Outcome],
        *,
        every_stamp: bool = False,
    ) -> None:
        """Map the memo at `memo.path` and keep what a walk keyed with `memo` may serve: the head and every part it lists. A memo with no head loads nothing, silently, and a part under another stamp, or whose moved family the registry cannot place, is mapped and serves nothing. An outcome `outcome_of` cannot name, raising `LookupError` as the walk's `_outcome` does for a cell of a rune or an anchor height the spec does not hold, loads as a placeholder (the class docstring), and every row holding it serves nothing, counted with the rows of such parts in `foreign`, and the memo still loads and serves its other rows. A segment's tables follow every earlier part's, so a memo can list such an outcome long after its last row is gone. A memo that cannot be read (a head that does not parse, a part missing or not the size its head records, a part short or torn, a header or table that will not unpickle, a layout that runs past the end of its part, a segment or dead bitmap naming another generation or another part's row count) loads nothing and prints a warning. The memo only saves time, so the walk then settles everything itself. An id past a table or an index chain longer than the row count is left for the probe that reaches it, which retires every row, so the load need not scan every page. A part whose recorded family keys differ from `memo.family_keys` serves every row except those naming a changed family, counted in `stale`. A load restricted to `asks` drops the rows outside them, counted in `unasked`. `every_stamp` reads every row no dead bitmap names, whatever stamp or keys its part records. `source` is the version of the memo it read (`_memo_source`), whether it loaded it or refused it, so a writer tells a memo that changed after its plan from one that does not load (`SettleMemoRoute.loaded`)."""
        assert not self.parts and not self.refused, "the store is already loaded"
        directory, output = memo.path.parent, memo.path.name
        try:
            head, status = _open_memo_head(directory, output)
        except (row_delta.HeadError, OSError) as error:
            self.source = ("unreadable",)
            self._refuse(memo, error)
            return
        if head is None:
            return
        try:
            if head.merge != row_delta.MERGE_PROBE or any(part.settled is None for part in head.parts):
                raise ValueError(f"{row_delta.head_name(output)} is not a settle memo's head")
            for part in head.parts:
                try:
                    handle = open(directory / part.name, "rb")
                except FileNotFoundError:
                    raise ValueError(f"{part.name} is missing") from None
                self._handles.append(handle)
                if os.fstat(handle.fileno()).st_size != part.size:
                    raise ValueError(f"{part.name} is not the {part.size} bytes its head records")
            self._map_parts(memo, spec, asks, outcome_of, head, self._handles, every_stamp)
            self.head = head
            self.source = _memo_source(head)
            self._path = memo.path
        except _NotThisFormat:
            self._unmap()
        except _SETTLE_MEMO_READ_ERRORS as error:
            self._unmap()
            self.source = _memo_source(head)
            self._refuse(memo, f"{error}" or type(error).__name__)

    def _refuse(self, memo: SettleMemoFile, problem: object) -> None:
        self.refused = True
        print(
            f"[warn] settle memo: {memo.path} not loaded ({problem}); every window is settled again",
            file=sys.stderr,
            flush=True,
        )

    def _map_parts(
        self,
        memo: SettleMemoFile,
        spec: ResolvedSpec,
        asks: set[_Ask] | None,
        outcome_of: Callable[[Settled], _Outcome],
        head: row_delta.Head,
        handles: Sequence[IO[bytes]],
        every_stamp: bool,
    ) -> None:
        """Map each of `handles`, the base first and then each segment `head` lists, lay each out, and fold the deadness of every row (the class docstring)."""
        labels: list[str] = []
        items: list[Settled] = []
        parts: list[_MemoPart] = []
        stamps: list[tuple[object, object]] = []
        named: dict[int, int] = {}
        for number, handle in enumerate(handles):
            mapping = (
                mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
                if os.fstat(handle.fileno()).st_size
                else None
            )
            if mapping is None:
                raise ValueError("an empty part")
            self._mappings.append(mapping)
            view = memoryview(mapping)
            header, offset = _memo_part_header(view)
            if number == 0:
                if header.get("format") != SETTLE_MEMO_FORMAT:
                    raise _NotThisFormat()
                stamps.append((cast(row_delta.PartStamp, head.base.settled).stamp, head.part_keys(head.base)))
                trailing: list[int] = []
                bitmaps: list[dict] = []
                blocks = shadows = 0
            else:
                part = head.segments[number - 1]
                bitmaps = self._segment_checks(header, head, number, parts)
                blocks, shadows = int(header["filter_blocks"]), int(header["shadows"])
                trailing = [blocks * (row_delta.BLOOM_BLOCK_BITS // 8)] + [
                    (parts[entry["part"]].rows + 7) // 8 for entry in bitmaps
                ]
                stamps.append((cast(row_delta.PartStamp, part.settled).stamp, head.part_keys(part)))
            new_labels, new_items, columns, values, index, starts = _memo_part_layout(
                view, header, offset, trailing
            )
            labels.extend(new_labels)
            items.extend(new_items)
            rows, slots = int(header["rows"]), int(header["slots"])
            filter_view = view[starts[0] : starts[0] + trailing[0]] if number else None
            for entry, start, length in zip(bitmaps, starts[1:], trailing[1:]):
                target = int(entry["part"])
                named[target] = named.get(target, 0) | int.from_bytes(view[start : start + length], "little")
            parts.append(
                _MemoPart(
                    head.parts[number].name,
                    sum(part.rows for part in parts),
                    rows,
                    len(new_labels),
                    len(new_items),
                    len(labels),
                    columns,
                    values,
                    index,
                    _MEMO_HASH_BITS - (slots.bit_length() - 1),
                    slots - 1,
                    blocks,
                    filter_view,
                    shadows,
                )
            )
        interned = list(map(sys.intern, labels))
        label_ids: dict[str, int] = {}
        for label_id, label in enumerate(interned):
            label_ids.setdefault(label, label_id)
        if len(label_ids) != len(interned):
            raise ValueError("names a spelling twice")
        outcomes: list[_Outcome] = []
        unnamed: set[int] = set()
        for outcome_id, item in enumerate(items):
            try:
                outcomes.append(outcome_of(item))
            except LookupError:
                outcomes.append((item, "", ""))
                unnamed.add(outcome_id)
        total = sum(part.rows for part in parts)
        dead = bytearray(total)
        stale = foreign = 0
        for number, (part, (stamp, keys)) in enumerate(zip(parts, stamps)):
            span = slice(part.offset, part.offset + part.rows)
            flags = (
                row_delta.bitmap_flags(named[number].to_bytes((part.rows + 7) // 8, "little"), part.rows)
                if number in named
                else None
            )
            if every_stamp:
                if flags is not None:
                    dead[span] = flags
                continue
            if stamp != memo.stamp or not isinstance(keys, dict):
                dead[span] = b"\x01" * part.rows
                foreign += part.rows
                continue
            mask = settle_memo_keys.StaleMask(spec, settle_memo_keys.moved_families(keys, memo.family_keys))
            if mask.everything:
                dead[span] = b"\x01" * part.rows
                foreign += part.rows
                continue
            folded = flags
            if mask.moved and part.rows:
                bits = [mask.bit_of(_label_family(label)) for label in interned[: part.labels]]
                masks = functools.reduce(
                    lambda left, right: map(operator.or_, left, right),
                    (map(bits.__getitem__, column) for column in part.columns),
                )
                moved = bytes(map(mask.stale, masks))
                if flags is not None:
                    moved = bytes(map(operator.gt, moved, flags))
                    folded = bytes(map(operator.or_, moved, flags))
                else:
                    folded = moved
                stale += moved.count(1)
            if folded is not None:
                dead[span] = folded
        if unnamed:
            for part in parts:
                span = slice(part.offset, part.offset + part.rows)
                held = dead[span]
                if 0 not in held:
                    continue
                hits = bytes(map(unnamed.__contains__, part.values))
                count = bytes(map(operator.gt, hits, held)).count(1)
                if count:
                    dead[span] = bytes(map(operator.or_, held, hits))
                    foreign += count
        unasked = 0
        if asks is not None:
            allowed: set[tuple[int, ...]] = set()
            for ask in asks:
                with suppress(KeyError):
                    allowed.add(tuple(map(label_ids.__getitem__, ask)))
            dropped = bytearray()
            for part in parts:
                columns = part.columns
                dropped += bytes(
                    map(
                        operator.not_,
                        map(
                            allowed.__contains__,
                            zip(columns[0], columns[2], columns[3], columns[4], columns[5]),
                        ),
                    )
                )
            unasked = bytes(map(operator.gt, dropped, dead)).count(1)
            dead = bytearray(map(operator.or_, dead, dropped))
        for part in parts:
            part.live = part.rows - dead[part.offset : part.offset + part.rows].count(1)
        self.labels = interned
        self.label_ids = label_ids
        self.outcomes = outcomes
        self.parts = parts
        self.dead = dead
        self.live = total - dead.count(1)
        self.stale = stale
        self.loaded = self.live + stale
        self.unasked = unasked
        self.foreign = foreign
        self._order = [part for part in reversed(parts) if part.live]

    @staticmethod
    def _segment_checks(
        header: dict, head: row_delta.Head, number: int, parts: Sequence[_MemoPart]
    ) -> list[dict]:
        """Check segment `number`'s header against `head` and the parts before it, and return its dead bitmaps' entries. A segment of another format, merge, output, generation or number, one whose `before` disagrees with the tables the earlier parts list, or a dead bitmap naming another generation, a part at or after it, or another row count, raises."""
        if header.get("format") != SETTLE_MEMO_SEGMENT_FORMAT or header.get("merge") != row_delta.MERGE_PROBE:
            raise ValueError(f"segment {number} is not an {SETTLE_MEMO_SEGMENT_FORMAT} segment")
        if (header.get("output"), header.get("generation"), header.get("segment")) != (
            head.output,
            head.generation,
            number,
        ):
            raise ValueError(
                f"{head.output} lists segment {number} of generation {head.generation}, whose header names segment {header.get('segment')} of generation {header.get('generation')}"
            )
        if header.get("before") != [[part.listed_labels, part.listed_outcomes] for part in parts]:
            raise ValueError(f"segment {number} follows other tables than its head's earlier parts list")
        bitmaps = header.get("dead")
        if not isinstance(bitmaps, list):
            raise ValueError(f"segment {number} holds no dead bitmap list")
        for entry in bitmaps:
            if not isinstance(entry, dict) or entry.get("generation") != head.generation:
                raise ValueError(
                    f"segment {number} holds a dead bitmap of generation {entry.get('generation') if isinstance(entry, dict) else entry!r}, where its head is generation {head.generation}"
                )
            target = entry.get("part")
            if type(target) is not int or not 0 <= target < number or entry.get("rows") != parts[target].rows:
                raise ValueError(f"segment {number} holds a dead bitmap over a part it does not follow")
        return bitmaps

    @property
    def columns(self) -> Sequence[Sequence[int]]:
        """The six id columns of a memo of one part, as views over its mapping; none for a memo of no part. A memo of several has no one column (`chosen`)."""
        assert len(self.parts) <= 1, "only a memo of one part has one column"
        return self.parts[0].columns if self.parts else []

    @property
    def values(self) -> Sequence[int]:
        assert len(self.parts) <= 1, "only a memo of one part has one column"
        return self.parts[0].values if self.parts else array("I")

    @property
    def index(self) -> Sequence[int]:
        """The probe index of a memo of one part, whose row numbers are the store's; none for a memo of several."""
        return self.parts[0].index if len(self.parts) == 1 else array("I")

    def _unmap(self) -> None:
        self.parts = []
        self._order = []
        mappings, handles = self._mappings, self._handles
        self._mappings, self._handles = [], []
        for mapping in mappings:
            with suppress(BufferError):
                mapping.close()
        for handle in handles:
            handle.close()

    def close(self) -> None:
        """Drop the views and the mappings, so the old inodes are released once nothing reads them. Closing a store that was never loaded, or is already closed, does nothing. If an `items` iterator still holds a view, `mmap.close` raises `BufferError`, which is ignored, and the mapping is freed when that iterator is."""
        self.dead = bytearray()
        self.live = 0
        self._shadow = None
        self._unmap()

    def _retire(self, problem: str) -> None:
        """Mark every row dead and warn, after a probe finds a part corrupt. From then on every probe is a miss, `items` yields nothing, and the walk settles everything it asks, as it would if the memo had never loaded."""
        rows = len(self.dead)
        self.dead = bytearray(b"\x01") * rows
        self.live = 0
        self.retired = True
        self._order = []
        self._shadow = {}
        print(
            f"[warn] settle memo: {self._path} retired ({problem}); every window is settled again from here",
            file=sys.stderr,
            flush=True,
        )

    @staticmethod
    def _chain(part: _MemoPart, key: tuple[int, ...], total: int) -> int:
        """The row of `part` whose ids are `key`, whose hash is `total`, or -1. A chain past the part's rows raises `_ChainPastRows`, and a slot naming a row past the columns `IndexError`."""
        index = part.index
        mask = part.mask
        slot = total >> part.shift
        c0, c1, c2, c3, c4, c5 = part.columns
        left = part.rows + 1
        while left:
            row = index[slot]
            if not row:
                return -1
            row -= 1
            if (c0[row], c1[row], c2[row], c3[row], c4[row], c5[row]) == key:
                return row
            slot = (slot + 1) & mask
            left -= 1
        raise _ChainPastRows()

    def _locate(
        self, key: tuple[int, ...], dead: Sequence[int], below: int | None = None
    ) -> tuple[int, _MemoPart] | None:
        """The store row and part of the newest row, in a part before part `below` when it is given, whose ids are `key` and that `dead` does not flag, or None: each segment newest first through its filter and then its index, then the base."""
        m0, m1, m2, m3, m4, m5 = _MEMO_MIX
        total = (
            key[0] * m0 + key[1] * m1 + key[2] * m2 + key[3] * m3 + key[4] * m4 + key[5] * m5
        ) & _MEMO_WORD
        top = max(key)
        high = total >> 32
        mask = 0
        parts = self._order if below is None else [part for part in reversed(self.parts[:below]) if part.live]
        for part in parts:
            if top >= part.labels:
                continue
            bloom = part.filter
            if bloom is not None:
                if not mask:
                    mask = row_delta.bloom_mask(total)
                start = ((high * part.blocks) >> 32) * _BLOOM_BLOCK_BYTES
                if int.from_bytes(bloom[start : start + _BLOOM_BLOCK_BYTES], "little") & mask != mask:
                    continue
            row = self._chain(part, key, total)
            if row >= 0 and not dead[part.offset + row]:
                return part.offset + row, part
        return None

    def _part_number(self, row: int) -> int:
        """The place among the parts of the part store row `row` is in."""
        return bisect.bisect_right([part.offset for part in self.parts], row) - 1

    def _value(self, row: int) -> int:
        part = self.parts[self._part_number(row)]
        return part.values[row - part.offset]

    def probe(self, window: _Window) -> _Outcome | None:
        """The outcome the store holds for `window`, or None. A label the tables lack is a miss before any hashing, a part whose filter rules the key out is skipped, and a dead row sends the probe on to the next older part. A valid index holds one occupied slot per row and at least as many empty ones, so a run of occupied slots is at most the part's row count N long and the chain ends within N + 1 reads. A chain longer than that, a slot naming a row past the columns, or a value past the outcome table retires the store."""
        if not self.live:
            return None
        try:
            key = tuple(map(self.label_ids.__getitem__, window))
        except KeyError:
            return None
        try:
            if len(self._order) == 1 and self._order[0].filter is None:
                part = self._order[0]
                m0, m1, m2, m3, m4, m5 = _MEMO_MIX
                total = key[0] * m0 + key[1] * m1 + key[2] * m2 + key[3] * m3 + key[4] * m4 + key[5] * m5
                row = self._chain(part, key, total & _MEMO_WORD)
                if row < 0 or self.dead[part.offset + row]:
                    return None
                return self.outcomes[part.values[row]]
            found = self._locate(key, self.dead)
            if found is None:
                return None
            row, part = found
            outcome = self.outcomes[part.values[row - part.offset]]
            return outcome
        except IndexError:
            self._retire("an id past its tables")
        except _ChainPastRows:
            self._retire("a probe chain past its rows")
        return None

    def _shadows(self) -> dict[int, int]:
        """Each live row a newer live row at its window shadows, mapped to that newest row: found by probing the older parts with every live row of each segment whose header counts rows it restated (`shadows`), newest first, so a memo whose segments count none costs nothing. A corrupt index met here retires the store."""
        if self._shadow is None:
            shadow: dict[int, int] = {}
            dead = self.dead
            try:
                for number in range(len(self.parts) - 1, 0, -1):
                    part = self.parts[number]
                    if not part.shadows or not part.live:
                        continue
                    for local, key in enumerate(zip(*part.columns)):
                        row = part.offset + local
                        if dead[row] or row in shadow:
                            continue
                        below = number
                        while (older := self._locate(key, dead, below)) is not None:
                            shadow[older[0]] = row
                            below = self._part_number(older[0])
            except IndexError:
                self._retire("an id past its tables")
                return self._shadow or {}
            except _ChainPastRows:
                self._retire("a probe chain past its rows")
                return self._shadow or {}
            self._shadow = shadow
        return self._shadow

    def __len__(self) -> int:
        return self.live - len(self._shadows())

    def items(self) -> Iterator[tuple[_Window, _Outcome]]:
        """The windows the live rows hold, as (window, outcome) pairs in part order, one a window: a window several live rows hold comes at its oldest row with its newest row's outcome. The rows are chosen before their ids are read, so a corrupt id in a row nothing serves is never looked up."""
        flags = bytearray(map(operator.not_, self.dead))
        serving: dict[int, int] = {}
        shadows = self._shadows()
        if shadows:
            first: dict[int, int] = {}
            for row, winner in shadows.items():
                first[winner] = min(row, first.get(winner, row))
            for row, winner in shadows.items():
                if first[winner] != row:
                    flags[row] = 0
            for winner, row in first.items():
                flags[winner] = 0
                serving[row] = self._value(winner)
        return itertools.chain.from_iterable(self._part_items(part, flags, serving) for part in self.parts)

    def _part_items(
        self, part: _MemoPart, flags: bytearray, serving: Mapping[int, int]
    ) -> Iterator[tuple[_Window, _Outcome]]:
        labels = self.labels
        chosen = flags[part.offset : part.offset + part.rows]
        windows = zip(
            *(map(labels.__getitem__, itertools.compress(column, chosen)) for column in part.columns)
        )
        values: Iterable[int] = part.values
        if any(part.offset <= row < part.offset + part.rows for row in serving):
            values = (serving.get(part.offset + local, value) for local, value in enumerate(part.values))
        return cast(
            Iterator[tuple[_Window, _Outcome]],
            zip(windows, map(self.outcomes.__getitem__, itertools.compress(values, chosen))),
        )


class _NotThisFormat(ValueError):
    """A base in another settle memo format, which a store reads as no memo, as it reads a part under another stamp."""


@dataclass(frozen=True)
class SettleMemoFile:
    """Where one configuration's settle memo lives between phases, and the keys a walk must match to read it. `path` names the output, `settle-memo-<config>.bin`: its head, `<path>.head`, its base, `<path>.<gen>.base`, and its segments, `<path>.<gen>.<n>.delta`, beside it (`row_delta`'s naming). The string replay fills the memo on every full replay from the crate's window memo (`read_replay_memo`, `compare_replay`), and is its one writer. The witness stage maps it through `_SettledWindowWalk`, restricted to the rows its certificates can ask for (`_SettledWindowWalk.load_only_asked_by`), settles what it lacks, and keeps what it settles in its own `windows` for the rest of its run.

    `stamp` is the memo's stamp (`settle_memo_keys.settle_memo_stamp`: the walk's code closure, the non-rune data, the resolved spec structure, the capability features, the engine's settlement flags, and the configuration). `family_keys` holds the per-family rune keys (`settle_memo_keys.settle_family_keys`). The two keys follow the window locality rule: a window's settlement depends only on the rune files its six slots name (a formed ligature label names its rune directly, and every ligature rune whose components all appear among the slots counts too). Each part records the stamp and family keys it was settled under, so a part under another stamp serves nothing, and a part under this stamp serves every row that names no family whose key changed since that part was settled, and drops the rest.
    """

    path: Path
    stamp: str
    family_keys: Mapping[str, str] = field(default_factory=dict)


def settle_memo_files(
    out_dir: Path, spec: ResolvedSpec, inputs: settle_memo_keys.SettleMemoInputs | None
) -> dict[str, SettleMemoFile]:
    """One `SettleMemoFile` per settlement configuration under `out_dir`, keyed from `inputs` (read from disk by the caller before loading `spec`) and from `spec`. The overlay configuration settles nothing and gets none. Returns an empty mapping when `inputs` is None."""
    if inputs is None:
        return {}
    keys = settle_memo_keys.settle_family_keys(inputs, spec)
    return {
        config: SettleMemoFile(
            Path(out_dir) / f"settle-memo-{config}.bin",
            settle_memo_keys.settle_memo_stamp(inputs, spec, config, features_for_config(config)).value,
            keys,
        )
        for config in SETTLEMENT_CONFIGS
    }


def settle_memo_standing(memo: SettleMemoFile) -> bool:
    """Whether the memo at `memo.path` is one a walk keyed with `memo` would read whole: a head that reads, every part it lists present at the size it records, and every part recording `memo.stamp`. It reads only the head, never a part. Family keys are not checked, because a part whose keys changed still serves every entry naming no changed family (`_MemoStore.load`), and only a rune edit changes them. So a part left under another stamp makes the next full replay refill and restamp it. `run_build.run_replay_strings` uses this to decide whether the replay must walk every text to refill the memo."""
    try:
        head, _status = _open_memo_head(memo.path.parent, memo.path.name)
    except row_delta.HeadError, OSError:
        return False
    if head is None or head.merge != row_delta.MERGE_PROBE:
        return False
    for part in head.parts:
        if part.settled is None or part.settled.stamp != memo.stamp:
            return False
        try:
            if os.stat(memo.path.parent / part.name).st_size != part.size:
                return False
        except OSError:
            return False
    return True


@dataclass(frozen=True)
class _MemoTables:
    """The two tables a settle memo file holds and how the caller's ids map onto them. `table` lists each label once and `items` each outcome once; `canon` maps each id of the caller's label list to its label's first id, and `canon_outcomes` each id of its outcome list to its outcome's first equal. `typecode` and `value_typecode` are the column typecodes the two tables need."""

    table: list[str]
    canon: list[int]
    items: list[Settled]
    canon_outcomes: list[int]
    typecode: _MemoTypecode
    value_typecode: _MemoTypecode

    @property
    def merges_labels(self) -> bool:
        return len(self.table) < len(self.canon)

    @property
    def merges_outcomes(self) -> bool:
        return len(self.items) < len(self.canon_outcomes)


def _memo_tables(labels: Sequence[str], outcomes: Sequence[Settled]) -> _MemoTables:
    """Merge each repeated label onto its first id and each repeated outcome onto its first equal (`_MemoTables`)."""
    label_ids: dict[str, int] = {}
    table: list[str] = []
    canon: list[int] = []
    for label in labels:
        label_id = label_ids.setdefault(label, len(table))
        if label_id == len(table):
            table.append(label)
        canon.append(label_id)
    outcome_ids: dict[Settled, int] = {}
    items: list[Settled] = []
    canon_outcomes: list[int] = []
    for outcome in outcomes:
        outcome_id = outcome_ids.setdefault(outcome, len(items))
        if outcome_id == len(items):
            items.append(outcome)
        canon_outcomes.append(outcome_id)
    return _MemoTables(
        table, canon, items, canon_outcomes, _memo_typecode(len(table)), _memo_typecode(len(items))
    )


@dataclass(frozen=True)
class FinishedSettleMemo:
    """A settle memo part finished in memory and not yet written, a whole file or a segment: its header and table pickles and its sections, the six id columns, the value column and the probe index, in `_write_settle_memo`'s layout, and for a segment its Bloom filter and dead bitmaps after them (`_settle_memo_segment`), with the row count the header states. A section is a column or bytes. `pieces` yields its bytes in file order with the padding between sections, each section a view over its column, so writing or hashing it copies no column. `SettleMemoRoute.write` writes it as a part, `stage` writes a whole file beside the path it will replace (`_put_settle_memo`), and `digest` hashes it."""

    header: bytes
    tables: bytes
    sections: tuple[_MemoColumn | bytes, ...]
    rows: int

    def pieces(self) -> Iterator[bytes | memoryview]:
        yield _MEMO_PREFIX.pack(len(self.header))
        yield self.header
        yield bytes(-(_MEMO_PREFIX.size + len(self.header)) % 8)
        yield self.tables
        yield bytes(-len(self.tables) % 8)
        for section in self.sections:
            view = _memo_view(section)
            yield view
            yield bytes(-view.nbytes % 8)

    def stage(self, path: Path) -> Path:
        """Write the file to `<path>.<pid>.tmp` beside `path`, the name `_write_settle_memo` stages under, and return that path. An error removes what it wrote and propagates."""
        staged = Path(path).with_name(f"{Path(path).name}.{os.getpid()}.tmp")
        try:
            staged.parent.mkdir(parents=True, exist_ok=True)
            with open(staged, "wb") as handle:
                for piece in self.pieces():
                    handle.write(piece)
        except BaseException:
            with suppress(OSError):
                staged.unlink()
            raise
        return staged

    def digest(self) -> tuple[int, str]:
        """The file's size in bytes and the sha256 of its bytes in order, read from heap without writing them."""
        hasher = hashlib.sha256()
        size = 0
        for piece in self.pieces():
            hasher.update(piece)
            size += memoryview(piece).nbytes
        return size, hasher.hexdigest()


def _settle_memo_head(
    memo: SettleMemoFile, tables: _MemoTables, rows: int, slots: int
) -> tuple[bytes, bytes]:
    """The header and table pickles of a file of `rows` rows over `tables` with an index of `slots` slots, under `memo`'s stamp and family keys: every writer of the layout states its header through this."""
    pickled = pickle.dumps((tables.table, tables.items), protocol=5)
    header = pickle.dumps(
        {
            "format": SETTLE_MEMO_FORMAT,
            "stamp": memo.stamp,
            "family_keys": dict(memo.family_keys),
            "rows": rows,
            "labels": len(tables.table),
            "outcomes": len(tables.items),
            "slots": slots,
            "typecode": tables.typecode,
            "value_typecode": tables.value_typecode,
            "tables": len(pickled),
        },
        protocol=5,
    )
    return header, pickled


def _finish_settle_memo(
    memo: SettleMemoFile, tables: _MemoTables, columns: Sequence[_MemoColumn], values: _MemoColumn
) -> FinishedSettleMemo:
    """Index `columns` and `values`, already in `tables`' id space and typecodes, and lay them out as a file under `memo`'s stamp and family keys: `_memo_index` builds the index and merges a repeated key onto its first row with the later row's value, the merged rows are dropped and the index renumbered, and the header and tables are pickled."""
    index, keep = _memo_index(columns, values)
    if keep is not None:
        columns = [array(tables.typecode, itertools.compress(column, keep)) for column in columns]
        values = array(tables.value_typecode, itertools.compress(values, keep))
        renumber = array("I", [0])
        renumber.extend(itertools.accumulate(keep))
        index = array("I", map(renumber.__getitem__, index))
    header, pickled = _settle_memo_head(memo, tables, len(values), len(index))
    return FinishedSettleMemo(header, pickled, (*columns, values, index), len(values))


def _settled_memo(
    memo: SettleMemoFile,
    labels: Sequence[str],
    outcomes: Sequence[Settled],
    columns: Sequence[array],
    values: array,
) -> FinishedSettleMemo:
    """`_write_settle_memo`'s file, finished in memory and not yet written."""
    tables = _memo_tables(labels, outcomes)
    typecode = tables.typecode
    if tables.merges_labels:
        folded = [array(typecode, map(tables.canon.__getitem__, column)) for column in columns]
    else:
        folded = [column if column.typecode == typecode else array(typecode, column) for column in columns]
    folded_values = array(tables.value_typecode, map(tables.canon_outcomes.__getitem__, values))
    return _finish_settle_memo(memo, tables, folded, folded_values)


def _put_settle_memo(finished: FinishedSettleMemo, path: Path) -> bool:
    """Stage `finished` beside `path` (`FinishedSettleMemo.stage`) and move it into place with `os.replace`, and return whether it was written. If the filesystem refuses the write, this prints a warning and returns False."""
    path = Path(path)
    try:
        os.replace(finished.stage(path), path)
    except OSError as error:
        with suppress(OSError):
            path.with_name(f"{path.name}.{os.getpid()}.tmp").unlink()
        print(f"[warn] settle memo: {path} not written ({error})", file=sys.stderr, flush=True)
        return False
    return True


def _write_settle_memo(
    memo: SettleMemoFile,
    labels: Sequence[str],
    outcomes: Sequence[Settled],
    columns: Sequence[array],
    values: array,
    path: Path | None = None,
) -> bool:
    """Write a settle memo whole, as a single file at `path`, in the layout `_MemoStore` maps, and return whether it was written. This and `read_replay_memo`'s streaming absorb are the writers of that layout, which a base is and a segment repeats before its filter and dead bitmaps (`_settle_memo_segment`), and both lay it out through `_settle_memo_head` and `FinishedSettleMemo`. The pipeline writes a base through a route (`SettleMemoRoute.write`), and so does a test that seeds a standing memo (`_write_settle_memo_base`). No reader maps the single file this writes: `absorb_replay_memo` writes one for a test that compares its bytes with the streaming absorb's.

    The layout is: an eight-byte little-endian length, then the header pickle (the format, `memo.stamp`, `memo.family_keys`, the row count `rows`, the table sizes `labels` and `outcomes`, the index size `slots`, the column typecodes `typecode` and `value_typecode`, and the byte length `tables` of the next pickle), then the label and outcome tables as one pickle, then the six id columns, the value column, and the probe index as fixed-width little-endian arrays. Every section starts on an eight-byte boundary.

    `labels` and `outcomes` are the tables that the caller's `columns` and `values` index, and they may contain repeats. Each repeated label is merged onto its first id and each repeated outcome onto its first equal, and the columns are remapped to match, so the file's tables list each entry once (`_memo_tables`). An id column uses `H` while its table fits in sixteen bits and `I` otherwise. `_memo_index` then builds the index and merges a repeated key onto its first row, with the later entry's outcome, so the file holds one row per window.

    With `H` columns a window costs 12 key bytes, 2 value bytes, and 4 bytes per index slot over the index's 2N to 4N slots: 22 to 30 bytes uncompressed on disk, depending on where the row count falls below its power of two. `du` on `engine/out/build/settle-memo-*.bin.*` reports the sizes of each configuration's head and parts, which grow with the alphabet. While writing, the heap holds the caller's columns, the remapped copies, and the index at once, roughly the file's size plus the columns'. The replay's streaming absorb holds the remapped columns alone, since it remaps each block of rows as it arrives (`read_replay_memo`).

    The file is written to `<path>.<pid>.tmp` (`FinishedSettleMemo.stage`), each section as one write of a view over its array, and moved into place with `os.replace` (`_put_settle_memo`), so the file at `path` is never partial. `path` defaults to `memo.path`. If the filesystem refuses the write, this prints a warning and returns False.
    """
    return _put_settle_memo(
        _settled_memo(memo, labels, outcomes, columns, values), memo.path if path is None else Path(path)
    )


def _settle_memo_segment_head(
    route: SettleMemoRoute,
    store: _MemoStore,
    tables: _MemoTables,
    rows: int,
    slots: int,
    blocks: int,
    dead: Sequence[dict],
    shadows: int,
) -> tuple[bytes, bytes]:
    """The header and table pickles of a segment of `rows` rows with an index of `slots` slots and a Bloom filter of `blocks` blocks over `tables`, the tables of every part before it with this segment's appended (`_MemoTables`, whose typecodes the segment's columns take): every writer of a segment states its header through this. The tables pickle lists only the labels and outcomes no earlier part lists, in first-seen order, so `_memo_tables` over every part's tables in part order gives the materialized tables. The header names the format, the merge, the output, the generation and the segment's number, the label and outcome counts each earlier part lists (`before`), the counts and typecodes a base's header names, the filter's blocks, each dead bitmap's generation, part and row count (`dead`), and how many of the segment's rows restate a window a live earlier row holds (`shadows`)."""
    head = route.head
    assert head is not None
    pickled = pickle.dumps(
        (tables.table[len(store.labels) :], tables.items[len(store.outcomes) :]), protocol=5
    )
    header = pickle.dumps(
        {
            "format": SETTLE_MEMO_SEGMENT_FORMAT,
            "merge": row_delta.MERGE_PROBE,
            "output": head.output,
            "generation": head.generation,
            "segment": len(head.segments) + 1,
            "before": [[part.listed_labels, part.listed_outcomes] for part in store.parts],
            "rows": rows,
            "labels": len(tables.table) - len(store.labels),
            "outcomes": len(tables.items) - len(store.outcomes),
            "slots": slots,
            "typecode": tables.typecode,
            "value_typecode": tables.value_typecode,
            "tables": len(pickled),
            "filter_blocks": blocks,
            "dead": list(dead),
            "shadows": shadows,
        },
        protocol=5,
    )
    return header, pickled


SEGMENT_ROUTE = "segment"
BASE_ROUTE = "base"


def _memo_rows_bytes(rows: int, finished: FinishedSettleMemo) -> int:
    """A part's row bytes as its head records them, which the fold compares: its key and value columns' bytes."""
    header = pickle.loads(finished.header)
    return rows * (6 * array(header["typecode"]).itemsize + array(header["value_typecode"]).itemsize)


@dataclass
class SettleMemoRoute:
    """How one configuration's settle memo is written by one writer, decided before any writer of the pass writes (`plan_settle_memos`), as #618's decisions 74 and 75 settle it for the segment format, with no size test and no stamp clause:

    - `segment`: one segment of what this writer changes, over `head`, beside the dead bitmaps naming the earlier rows it drops; a full replay whose refill settles every window as the memo already holds it writes the head alone.
    - `base`: a whole file as the next generation's base, with its `reason`: `first`, no head; `unusable`, a head that does not parse, a part missing or not the size and sha256 its head records or whose header does not read, a memo the plan passed that a writer's load then refuses (`unusable`, `loaded`), or one whose tables list an outcome the spec cannot name when a full replay compares its refill with it (`compare_replay`), which the cycle reports as `rewritten whole` (`output_sink.note_rewritten`); or `fold`, `head`'s fold is due and this configuration holds the pass's fold (`row_delta.claim_fold`), or holds `row_delta.FOLD_OVERRUN` segments past its cap (`forced`), so it folds whatever another output did.

    `signature` is the memo as the plan found it (`settle_memo_source`): a writer refuses to write once the memo on disk is no longer that one (`current`), warning and writing nothing, since every reader settles what the memo lacks.
    """

    output: str
    directory: Path
    route: str
    reason: str = ""
    head: row_delta.Head | None = None
    forced: bool = False
    signature: tuple = ()

    def current(self, memo: SettleMemoFile) -> bool:
        """Whether the memo on disk is still the one this route was planned against, warning when it is not."""
        if settle_memo_source(memo) == self.signature:
            return True
        print(
            f"[warn] settle memo: {memo.path} changed after its writer's plan; nothing is written, and the readers settle what it lacks",
            file=sys.stderr,
            flush=True,
        )
        return False

    def part_name(self) -> str:
        """The name this writer's part takes: the next segment of `head`'s generation, or the next generation's base."""
        if self.route == SEGMENT_ROUTE:
            assert self.head is not None
            return row_delta.segment_name(self.output, self.head.generation, len(self.head.segments) + 1)
        return row_delta.base_name(self.output, self.generation())

    def generation(self) -> int:
        """The generation a base this route writes takes: 0 with no head before it, the next one otherwise."""
        return 0 if self.head is None else self.head.generation + 1

    def write(self, finished: FinishedSettleMemo) -> row_delta.Part:
        """Write `finished` as this route's part under its final name, which no head lists until `commit`, through `output_sink.replace_output`, and return it."""
        self.directory.mkdir(parents=True, exist_ok=True)
        return row_delta.write_plain_part(
            self.directory,
            self.part_name(),
            finished.pieces(),
            finished.rows,
            _memo_rows_bytes(finished.rows, finished),
        )

    def committed(
        self, memo: SettleMemoFile, part: row_delta.Part | None, restamp: bool = False
    ) -> row_delta.Head:
        """The head this writer commits: on a base route a new head over `part` alone; on the segment route `head` with `part` as its next segment, if any, and its content generation moved with it. The new part records `memo`'s stamp and family keys, and so does every earlier part when `restamp` says the writer compared every one of their rows (the full replay's), while otherwise each earlier part keeps what it recorded."""
        stamps = {"stamp": memo.stamp}
        keys = dict(memo.family_keys)
        if self.route == BASE_ROUTE:
            assert part is not None
            content = 0 if self.head is None else self.head.content + 1
            fresh = row_delta.Head(
                self.output, self.generation(), content, stamps, part, (), row_delta.MERGE_PROBE
            )
            return row_delta.settled_parts(fresh, [(memo.stamp, keys)])
        assert self.head is not None
        prior = self.head
        settled = [
            (
                (memo.stamp, keys)
                if restamp
                else (cast(row_delta.PartStamp, part_of.settled).stamp, cast(dict, prior.part_keys(part_of)))
            )
            for part_of in prior.parts
        ]
        if part is not None:
            prior = row_delta.with_segment(prior, part, stamps)
            settled.append((memo.stamp, keys))
        else:
            prior = replace(prior, stamps=stamps)
        return row_delta.settled_parts(prior, settled)

    def commit(
        self, memo: SettleMemoFile, part: row_delta.Part | None, restamp: bool = False
    ) -> row_delta.Head:
        """Commit this writer's head (`committed`) through `row_delta.commit`, which then deletes every part it does not list. A base written because the memo did not read is counted as `rewritten whole` (`output_sink.note_rewritten`)."""
        head = self.committed(memo, part, restamp)
        if self.reason == "unusable":
            output_sink.note_rewritten(self.output)
        row_delta.commit(self.directory, head)
        return head

    def put(
        self, memo: SettleMemoFile, finished: FinishedSettleMemo
    ) -> tuple[row_delta.Part, row_delta.Head] | None:
        """Write `finished` as this route's part and commit its head (`write`, `commit`), returning both. When the filesystem refuses either, this prints a warning and returns None without failing the build, because every reader settles what the memo lacks; a part written before the refusal is one no head lists, which the next plan deletes (`row_delta.remove_unlisted`)."""
        try:
            part = self.write(finished)
            return part, self.commit(memo, part)
        except OSError as error:
            print(f"[warn] settle memo: {memo.path} not written ({error})", file=sys.stderr, flush=True)
            return None

    def unusable(self) -> SettleMemoRoute:
        """This route as a base written from what its writer has alone, counted as `rewritten whole`, for a writer whose load refused the memo this route was planned against (`loaded`)."""
        return replace(self, route=BASE_ROUTE, reason="unusable", forced=False)

    def loaded(self, memo: SettleMemoFile, store: _MemoStore) -> SettleMemoRoute | str:
        """The route a writer that loaded `store` for this route's segment or fold takes, or the warning it carries in place of a write. The warning, when the store is another version of the memo than the one this route was planned against (`signature`), since every reader settles what the memo lacks; `unusable` when the store refused the memo the plan passed, since the plan checks each part's size, sha256 and header and a load reads its tables and layout besides; otherwise this route."""
        if store.source != self.signature:
            return f"settle memo: {memo.path} changed under its writer; nothing is written, and the readers settle what it lacks"
        if store.refused:
            return self.unusable()
        return self


def _write_settle_memo_base(
    memo: SettleMemoFile,
    labels: Sequence[str],
    outcomes: Sequence[Settled],
    columns: Sequence[array],
    values: array,
) -> bool:
    """Write a settle memo whole, laid out as `_write_settle_memo` lays it out, as generation 0's base of `memo` under a head of its own, as the `first` route writes and commits a base (`SettleMemoRoute.put`), and return whether it was written. The commit deletes every part of an earlier head that the new head does not list (`row_delta.commit`). A test seeds a standing memo through this, for a walk, a plan or a replay's compare to find."""
    route = SettleMemoRoute(memo.path.name, memo.path.parent, BASE_ROUTE, "first")
    return route.put(memo, _settled_memo(memo, labels, outcomes, columns, values)) is not None


def _parts_read(opened: row_delta.OpenParts) -> bool:
    """Whether every part of an open head passes its header check: the base's header names this format, and each segment's names the segment format, the probe merge, the head's output and generation and its own number. Each handle is left at its start."""
    head = opened.head
    for number, handle in enumerate(opened.handles):
        try:
            handle.seek(0)
            prefix = handle.read(_MEMO_PREFIX.size)
            (length,) = _MEMO_PREFIX.unpack(prefix)
            if length > _MEMO_HEADER_CAP:
                return False
            header = pickle.loads(handle.read(length))
        except _SETTLE_MEMO_READ_ERRORS:
            return False
        finally:
            handle.seek(0)
        if not isinstance(header, dict):
            return False
        if number == 0:
            if header.get("format") != SETTLE_MEMO_FORMAT:
                return False
        elif (
            header.get("format"),
            header.get("merge"),
            header.get("output"),
            header.get("generation"),
            header.get("segment"),
        ) != (SETTLE_MEMO_SEGMENT_FORMAT, row_delta.MERGE_PROBE, head.output, head.generation, number):
            return False
    return True


def _plan_route(memo: SettleMemoFile) -> SettleMemoRoute:
    """One configuration's route before any fold is claimed (`plan_settle_memos`): `segment` over a head whose every part opens, hashes to what the head records and passes its header check (`_parts_read`); otherwise a base, `first` with no head or `unusable`. The staging files a killed writer left and the parts no head lists are deleted first (`row_delta.remove_staging`, `row_delta.remove_unlisted`)."""
    directory, output = memo.path.parent, memo.path.name
    if not directory.is_dir():
        return SettleMemoRoute(output, directory, BASE_ROUTE, "first", signature=("none",))
    signature = settle_memo_source(memo)
    row_delta.remove_staging(directory, output)
    try:
        head, _status = _open_memo_head(directory, output)
    except row_delta.HeadError, OSError:
        row_delta.remove_unlisted(directory, output, None)
        return SettleMemoRoute(output, directory, BASE_ROUTE, "unusable", signature=signature)
    row_delta.remove_unlisted(directory, output, head)
    if head is None:
        return SettleMemoRoute(output, directory, BASE_ROUTE, "first", signature=signature)
    if head.merge != row_delta.MERGE_PROBE or any(part.settled is None for part in head.parts):
        return SettleMemoRoute(output, directory, BASE_ROUTE, "unusable", head=head, signature=signature)
    try:
        with row_delta.open_parts(directory, head, sha256=True) as opened:
            readable = _parts_read(opened)
    except row_delta.HeadError:
        readable = False
    if not readable:
        return SettleMemoRoute(output, directory, BASE_ROUTE, "unusable", head=head, signature=signature)
    return SettleMemoRoute(output, directory, SEGMENT_ROUTE, head=head, signature=signature)


@dataclass(frozen=True)
class SettleMemoPlan:
    """Every configuration's settle memo route for one writer step (`plan_settle_memos`), and the seconds the plan took."""

    routes: dict[str, SettleMemoRoute]
    seconds: float

    def tail(self) -> str:
        """The tail of `[t] settle_memo_plan`: how many configurations take each route, and the base routes counted again by reason (`first=`, `unusable=`, `fold=`)."""
        routes = self.routes.values()
        segment = sum(route.route == SEGMENT_ROUTE for route in routes)
        reasons = " ".join(
            f"{reason}={sum(route.route == BASE_ROUTE and route.reason == reason for route in routes)}"
            for reason in ("first", "unusable", "fold")
        )
        return f"segment_routes={segment} base_routes={len(self.routes) - segment} {reasons}"

    def report(self) -> None:
        """Print `[t] settle_memo_plan` with the plan's seconds and `tail`, once a caller has its plan."""
        console.timing("settle_memo_plan", self.seconds, self.tail())


def plan_settle_memos(memos: Mapping[str, SettleMemoFile]) -> SettleMemoPlan:
    """Decide each configuration's settle memo route for one writer step before any of its writers writes (`SettleMemoRoute`), each configuration's head read and its parts hashed on a thread of its own, since the hashes release the interpreter lock. Then the pass's fold is claimed (`row_delta.claim_fold`) among the configurations whose fold is due, the one with the most segments first and then in `memos`' order: the one that holds it folds, and so does any at its overrun (`row_delta.fold_forced`), and the rest write a segment and wait. The full replay plans in `run_build.replay_and_absorb`, before it hands any absorb its route, and prints `[t] settle_memo_plan` once it has its plan (`SettleMemoPlan.report`), whether or not a writer then writes."""
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, len(memos)), thread_name_prefix="settle-memo-plan") as pool:
        routes = dict(zip(memos, pool.map(_plan_route, memos.values())))
    order = {config: position for position, config in enumerate(memos)}
    due = sorted(
        (
            config
            for config, route in routes.items()
            if route.route == SEGMENT_ROUTE and route.head is not None and row_delta.fold_due(route.head)
        ),
        key=lambda config: (-len(cast(row_delta.Head, routes[config].head).segments), order[config]),
    )
    for config in due:
        route = routes[config]
        assert route.head is not None
        holds = row_delta.claim_fold(route.output)
        if holds or row_delta.fold_forced(route.head):
            route.route, route.reason, route.forced = BASE_ROUTE, "fold", not holds
    return SettleMemoPlan(routes, time.perf_counter() - started)


@dataclass(frozen=True)
class _Segment:
    """One segment laid out and not yet written (`_settle_memo_segment`): the file, its rows once a repeated window merged, how many merged within it, how many restate a live earlier row's window, the earlier rows its dead bitmaps name, and its index's slots."""

    finished: FinishedSettleMemo
    rows: int
    merged: int
    shadows: int
    named: int
    slots: int


def _settle_memo_segment(
    route: SettleMemoRoute,
    store: _MemoStore,
    tables: _MemoTables,
    columns: Sequence[_MemoColumn],
    values: _MemoColumn,
    named: bytearray | None,
) -> _Segment:
    """Lay out one segment of `route`'s memo over `store`, the parts `route.head` lists as mapped, from `columns` and `values` in the id space and typecodes of `tables`, every earlier part's tables with this segment's appended, and with a dead bitmap for each part some row of which `named` flags, a flag a store row. The rows are indexed as `_memo_index` indexes a file, a later row's outcome merging onto the first row of its window, and the merged rows dropped. A replay's compared rows restate no live earlier row's window, since `compare_replay` names every standing row its refill replaces, so the header counts no row it restates (`shadows`). The Bloom filter is keyed on each row's 64-bit hash (`_memo_hashes`), hashed and set `_ABSORB_BLOCK_ROWS` rows at a time, so it holds the packed filter, 10 bits a row, and one block's hashes. Layout: a whole file's sections in its order (`_write_settle_memo`), then the filter, then each dead bitmap, each section on an eight-byte boundary, through `_settle_memo_segment_head` and `FinishedSettleMemo`."""
    index, keep = _memo_index(columns, values)
    rows = len(values)
    if keep is not None:
        columns = [array(tables.typecode, itertools.compress(column, keep)) for column in columns]
        values = array(tables.value_typecode, itertools.compress(values, keep))
        renumber = array("I", [0])
        renumber.extend(itertools.accumulate(keep))
        index = array("I", map(renumber.__getitem__, index))
    kept = len(values)
    shadows = 0
    bitmaps: list[bytes] = []
    entries: list[dict] = []
    head = route.head
    assert head is not None
    if named is not None:
        for number, part in enumerate(store.parts):
            flags = named[part.offset : part.offset + part.rows]
            if any(flags):
                bitmaps.append(row_delta.packed_flags(flags))
                entries.append({"generation": head.generation, "part": number, "rows": part.rows})
    blocks = row_delta.bloom_blocks(kept)
    bloom = row_delta.bloom_filter(
        (
            _memo_hashes([column[start : start + _ABSORB_BLOCK_ROWS] for column in columns])
            for start in range(0, kept, _ABSORB_BLOCK_ROWS)
        ),
        blocks,
    )
    header, pickled = _settle_memo_segment_head(
        route, store, tables, kept, len(index), blocks, entries, shadows
    )
    finished = FinishedSettleMemo(header, pickled, (*columns, values, index, bloom, *bitmaps), kept)
    return _Segment(finished, kept, rows - kept, shadows, 0 if named is None else named.count(1), len(index))


def _segment_tables(store: _MemoStore, labels: Sequence[str], outcomes: Sequence[Settled]) -> _MemoTables:
    """`store`'s tables with `labels` and `outcomes` merged after them (`_memo_tables`): a segment's id space, in which every earlier part's ids stand and each label or outcome no earlier part lists takes the next id."""
    return _memo_tables([*store.labels, *labels], [*(outcome[0] for outcome in store.outcomes), *outcomes])


# Rows a piece when a full replay's absorb compares, copies or hashes a column a block at a time (`compare_replay`, `_refill_rows`, `_settle_memo_segment`): a quarter of a megabyte of `I` ids, so each piece stays well under the size of block the spawn worker's allocator reuses from one block to the next.
_ABSORB_BLOCK_ROWS = 1 << 16
_SettleMemoBlock = tuple[list[str], list[Settled], list[array], array]


def _memo_blocks(items: Iterable[tuple[_Window, _Outcome]]) -> Iterable[_SettleMemoBlock]:
    """A walk's memo entries encoded `SETTLE_MEMO_BLOCK` at a time. Each block lists the labels and settled records its rows are the first to name, then six key columns and a value column that index every row into all the labels and records listed so far."""
    items = iter(items)
    label_index: dict[str, int] = {}
    outcome_index: dict[int, int] = {}
    while True:
        rows = list(itertools.islice(items, SETTLE_MEMO_BLOCK))
        if not rows:
            return
        keys, values = zip(*rows)
        columns = list(zip(*keys))
        new_labels: list[str] = []
        for label in dict.fromkeys(itertools.chain.from_iterable(columns)):
            if label not in label_index:
                label_index[label] = len(label_index)
                new_labels.append(label)
        new_items: list[Settled] = []
        for outcome in dict.fromkeys(values):
            if id(outcome) not in outcome_index:
                outcome_index[id(outcome)] = len(outcome_index)
                new_items.append(outcome[0])
        yield (
            new_labels,
            new_items,
            [array("I", map(label_index.__getitem__, column)) for column in columns],
            array("I", map(outcome_index.__getitem__, map(id, values))),
        )


def _memo_columns(
    items: Iterable[tuple[_Window, _Outcome]],
) -> tuple[list[str], list[Settled], list[array], array]:
    """A walk's memo entries as the tables and columns `_write_settle_memo` takes: the labels and settled records in the order the rows first name them, and six `array("I")` key columns and a value column indexing them. The entries are encoded `SETTLE_MEMO_BLOCK` at a time, so the key tuples of a whole memo are never held beside their columns."""
    labels: list[str] = []
    outcomes: list[Settled] = []
    columns = [array("I") for _ in range(6)]
    values = array("I")
    for new_labels, new_items, block_columns, block_values in _memo_blocks(items):
        labels.extend(new_labels)
        outcomes.extend(new_items)
        for column, block in zip(columns, block_columns):
            column.extend(block)
        values.extend(block_values)
    return labels, outcomes, columns, values


def _ambiguous_ids(spelling: Sequence[str], used: Iterable[int]) -> set[int]:
    """Among the ids in `used`, every id whose label another id in `used` shares. Only through these ids can two distinct crate keys become one walk key."""
    first: dict[str, int] = {}
    ambiguous: set[int] = set()
    for label_id in used:
        other = first.setdefault(spelling[label_id], label_id)
        if other != label_id:
            ambiguous.update((label_id, other))
    return ambiguous


def _replay_memo_head(
    head_line: bytes, name: object, config: str
) -> tuple[int, int, int, int, _MemoTypecode]:
    """A window memo's head line, its newline stripped, checked and read as the row, label and record counts, the column width and its typecode. Another format token, a malformed head or another configuration raises `KernelRunError`."""
    marker, _, head_json = head_line.decode(errors="replace").partition("\t")
    if marker != f"# {kernel_exec.REPLAY_MEMO_FORMAT}":
        raise kernel_exec.KernelRunError(
            f"{name} is not a {kernel_exec.REPLAY_MEMO_FORMAT} window memo: {marker!r}"
        )
    try:
        head = json.loads(head_json)
    except ValueError as error:
        raise kernel_exec.KernelRunError(f"{name} carries a malformed head: {error}") from None
    if (
        not isinstance(head, dict)
        or {"config", "max_length", "rows", "labels", "records", "width"} - head.keys()
    ):
        raise kernel_exec.KernelRunError(f"{name} carries a malformed head: {head!r}")
    if head["config"] != config:
        raise kernel_exec.KernelRunError(f"{name} names {head['config']!r} where {config!r} was expected")
    try:
        rows, label_count, record_count, width = (
            int(head[key]) for key in ("rows", "labels", "records", "width")
        )
    except TypeError, ValueError:
        raise kernel_exec.KernelRunError(f"{name} carries a malformed head: {head!r}") from None
    typecode = _MEMO_TYPECODE_OF_WIDTH.get(width)
    if typecode is None or array(typecode).itemsize != width or min(rows, label_count, record_count) < 0:
        raise kernel_exec.KernelRunError(f"{name} carries a malformed head: {head!r}")
    return rows, label_count, record_count, width, typecode


def _replay_memo_tables(
    label_lines: Sequence[bytes], record_lines: Sequence[bytes], spec: ResolvedSpec, config: str, name: object
) -> tuple[list[str], list[Settled]]:
    """A window memo's label table and records in the walk's id space: each label renamed through `model.raw_rename_map` once, then each record's `geometry.display_name`, which is the id space the memo's left column indexes, beside the records decoded through `kernel_exec.settled_of_row`."""
    renames = raw_rename_map(spec, features_for_config(config))
    try:
        labels = [renames.get(label, label) for label in (line.decode() for line in label_lines)]
        records = [kernel_exec.settled_of_row(json.loads(line)) for line in record_lines]
        labels += [geometry.display_name(spec, item.cell) for item in records]
    except (UnicodeDecodeError, ValueError, KeyError, TypeError) as error:
        raise kernel_exec.KernelRunError(f"{name} carries a table this spec cannot read: {error}") from None
    return labels, records


def _check_respelled_rows(
    columns: Sequence[Sequence[int]],
    values: Sequence[int],
    labels: Sequence[str],
    ambiguous_lefts: set[int],
    ambiguous_slots: set[int],
    name: object,
) -> None:
    """Raise `KernelRunError` when two rows that use an ambiguous id (`_ambiguous_ids`), a left in `ambiguous_lefts` or another slot in `ambiguous_slots`, spell the same walk key and settle differently."""
    seen: dict[tuple[str, ...], int] = {}
    for row in zip(*columns, values):
        if row[1] in ambiguous_lefts or any(row[slot] in ambiguous_slots for slot in (0, 2, 3, 4, 5)):
            key = tuple(map(labels.__getitem__, row[:6]))
            if seen.setdefault(key, row[6]) != row[6]:
                raise kernel_exec.KernelRunError(
                    f"{name} settles the window {key!r} two ways once respelled; nothing in it can be trusted"
                )


def absorb_replay_memo(dump: Path, memo: SettleMemoFile, spec: ResolvedSpec, config: str) -> int:
    """Write the crate's window memo for `config`, a dump on disk of the memo `replay-strings --memo-file` writes, as a single settle memo file at `memo.path` under `memo`'s stamp and family keys, and return the row count. This is the in-memory form of the absorb: it reads the whole dump, slices its seven columns out of it, and writes them through `_write_settle_memo`. The build's replay reads each memo through a pipe as it arrives instead (`read_replay_memo`), and gives the same file's bytes from the same dump, which `engine/test_conform.py` holds it to.

    The dump names every window in the crate's form: the input as the raw rune name or its `.noentry` locked copy, the rights as raw labels, and the left as a boundary label or an index into its record table. This function converts that to the `formed_labels` form. Each label is renamed through `model.raw_rename_map` once, each record is decoded through `kernel_exec.settled_of_row` once, and each record's left label is its `geometry.display_name` (`_replay_memo_tables`). The conversion touches only a few thousand strings, and the rows pass through as integer columns: the walk's label table is the renamed label table followed by the records' display names, which is the id space the dump's left column already indexes.

    A dump with another format token, a malformed head, another configuration, or a row byte count that does not match its head raises `KernelRunError` and writes nothing. Two crate keys can become one walk key only through two ids with the same label, so the row-level check runs only over rows that use such an id (`_check_respelled_rows`). If two such rows settle differently, this raises instead of writing the file, because a wrong memo would give wrong results, while a missing one only makes the readers settle the windows themselves.
    """
    data = dump.read_bytes()
    head_line, _, _ = data.partition(b"\n")
    rows, label_count, record_count, width, typecode = _replay_memo_head(head_line, dump, config)
    parts = data.split(b"\n", 1 + label_count + record_count)
    body = parts[-1] if len(parts) == 2 + label_count + record_count else b""
    if len(body) != rows * 7 * width:
        raise kernel_exec.KernelRunError(
            f"{dump} holds {len(body)} row bytes where its head counts {rows} rows of {7 * width}"
        )
    labels, records = _replay_memo_tables(
        parts[1 : 1 + label_count],
        parts[1 + label_count : 1 + label_count + record_count],
        spec,
        config,
        dump,
    )
    flat = array(typecode)
    flat.frombytes(body)
    if sys.byteorder == "big":
        flat.byteswap()
    columns = [flat[slot::7] for slot in range(7)]
    del flat, body, parts, data
    if rows:
        if max(max(columns[slot]) for slot in (0, 2, 3, 4, 5)) >= label_count:
            raise kernel_exec.KernelRunError(f"{dump} indexes a label past its table")
        if max(columns[1]) >= len(labels) or max(columns[6]) >= record_count:
            raise kernel_exec.KernelRunError(f"{dump} indexes a record past its table")
        ambiguous_lefts = _ambiguous_ids(labels, set(columns[1]))
        ambiguous_slots = _ambiguous_ids(
            labels, set().union(*(set(columns[slot]) for slot in (0, 2, 3, 4, 5)))
        )
        if ambiguous_lefts or ambiguous_slots:
            _check_respelled_rows(columns[:6], columns[6], labels, ambiguous_lefts, ambiguous_slots, dump)

    if not _write_settle_memo(memo, labels, records, columns[:6], columns[6]):
        raise kernel_exec.KernelRunError(f"{memo.path} could not be written")
    return rows


@dataclass(frozen=True)
class ReplayMemoRows:
    """One configuration's window memo read into memory by `read_replay_memo`: the settle memo file's merged tables (`_MemoTables`), its six key columns and its value column, already in those tables' id space and typecodes, each in anonymous memory of its own (`_zeroed_column`), and the memo's row count. `finish` indexes them and lays the whole file out (`_finish_settle_memo`), a base route's part; on the segment route `compare_replay` compares them with the standing memo instead, and releases each column once it has copied the rows its segment takes out of it."""

    tables: _MemoTables
    columns: tuple[memoryview, ...]
    values: memoryview
    rows: int

    def finish(self, memo: SettleMemoFile) -> FinishedSettleMemo:
        return _finish_settle_memo(memo, self.tables, self.columns, self.values)


def _memo_line(stream: IO[bytes], name: object) -> bytes:
    line = stream.readline(_REPLAY_MEMO_LINE_CAP)
    if not line.endswith(b"\n"):
        raise kernel_exec.KernelRunError(f"{name} ends or overruns a line inside its head or tables")
    return line[:-1]


def _remapped(source: memoryview, canon: Sequence[int] | None, typecode: _MemoTypecode) -> memoryview:
    """One block's slice of a column in the file's id space and typecode: `source` mapped through `canon` when the merge moves an id, else `source` itself when its typecode is the file's, else a converted copy."""
    if canon is not None:
        return memoryview(array(typecode, map(canon.__getitem__, source)))
    if source.format == typecode:
        return source
    return memoryview(array(typecode, source))


def read_replay_memo(stream: IO[bytes], spec: ResolvedSpec, config: str, name: object) -> ReplayMemoRows:
    """Read the crate's window memo for `config` from `stream` as it arrives, a pipe the crate writes in the build's replay (`run_build.run_replay_strings`), into the columns of its settle memo file, and return them (`ReplayMemoRows`). `name` names the memo in a refusal. It reads the head and the two tables first, so before any row it knows the row count, both typecodes, the label merge (`canon`), the outcome merge and the slot count (`_memo_tables`; `absorb_replay_memo` says how the tables convert). It preallocates the seven columns from the head's row count in anonymous memory (`_zeroed_column`), whose pages the system maps only as the rows that fill them arrive, and reads the rows `REPLAY_MEMO_BLOCK_ROWS` at a time, checking each block's ids against the tables and de-interleaving it into the columns, the six key columns through `canon` and the value column through the outcome merge wherever `_write_settle_memo` would move an id, so no column grows, no row passes through Python one at a time, and the rows the crate frees a chunk at a time as it writes them are held about once between the two processes, never twice.

    The tables alone repeat record display names, so whether two crate keys can become one walk key is decided by the ids the rows use, by role, lefts apart from the other slots (`_ambiguous_ids`). Once every row is in heap, and before anything is laid out, that check runs; a hit sends the rows through `absorb_replay_memo`'s row check over the same columns (`_check_respelled_rows`), and `ReplayMemoRows.finish` then merges any repeated walk key as `_write_settle_memo` does. So the file this gives on a base route is the one `absorb_replay_memo` writes from the same dump, byte for byte, and on the segment route the memo `compare_replay` leaves serves the same windows as that file. A stream with another format token, a malformed head, another configuration, an id past its table, fewer or more row bytes than its head counts, or two rows that settle one walk key differently raises `KernelRunError` and leaves nothing. A reader that raises closes the stream, which breaks the crate's pipe at its next write.
    """
    rows, label_count, record_count, width, dump_typecode = _replay_memo_head(
        _memo_line(stream, name), name, config
    )
    lines = [_memo_line(stream, name) for _ in range(label_count + record_count)]
    labels, records = _replay_memo_tables(lines[:label_count], lines[label_count:], spec, config, name)
    del lines
    tables = _memo_tables(labels, records)
    columns = tuple(_zeroed_column(tables.typecode, rows) for _ in range(6))
    values = _zeroed_column(tables.value_typecode, rows)
    targets = [*columns, values]
    label_canon = tables.canon if tables.merges_labels else None
    outcome_canon = tables.canon_outcomes if tables.merges_outcomes else None
    track_lefts = len(set(labels)) < len(labels)
    track_slots = len(set(labels[:label_count])) < label_count
    used_lefts: set[int] = set()
    used_slots: set[int] = set()
    row_bytes = 7 * width
    done = 0
    while done < rows:
        count = min(rows - done, REPLAY_MEMO_BLOCK_ROWS)
        size = count * row_bytes
        block = stream.read(size)
        if len(block) != size:
            raise kernel_exec.KernelRunError(
                f"{name} holds {done * row_bytes + len(block)} row bytes where its head counts {rows} rows of {row_bytes}"
            )
        if sys.byteorder == "little":
            flat = memoryview(block).cast(dump_typecode)
        else:
            swapped = array(dump_typecode)
            swapped.frombytes(block)
            swapped.byteswap()
            flat = memoryview(swapped)
        slots = [flat[slot::7] for slot in range(7)]
        if max(max(slots[slot]) for slot in (0, 2, 3, 4, 5)) >= label_count:
            raise kernel_exec.KernelRunError(f"{name} indexes a label past its table")
        if max(slots[1]) >= len(labels) or max(slots[6]) >= record_count:
            raise kernel_exec.KernelRunError(f"{name} indexes a record past its table")
        if track_lefts:
            used_lefts.update(slots[1])
        if track_slots:
            for slot in (0, 2, 3, 4, 5):
                used_slots.update(slots[slot])
        for slot in range(6):
            targets[slot][done : done + count] = _remapped(slots[slot], label_canon, tables.typecode)
        targets[6][done : done + count] = _remapped(slots[6], outcome_canon, tables.value_typecode)
        done += count
    if stream.read(1):
        raise kernel_exec.KernelRunError(
            f"{name} holds more row bytes than its head counts, {rows} rows of {row_bytes}"
        )
    ambiguous_lefts = _ambiguous_ids(labels, used_lefts)
    ambiguous_slots = _ambiguous_ids(labels, used_slots)
    if ambiguous_lefts or ambiguous_slots:
        canon = tables.canon
        _check_respelled_rows(
            columns,
            values,
            tables.table,
            {canon[label_id] for label_id in ambiguous_lefts},
            {canon[label_id] for label_id in ambiguous_slots},
            name,
        )
    return ReplayMemoRows(tables, columns, values, rows)


@dataclass(frozen=True)
class ReplayCompare:
    """What a full replay's absorb found comparing its refill with the standing content of its configuration's memo on the segment route (`compare_replay`): the segment to write (`segment`, None when the refill matches the standing content row for row, so the head alone is written), the rows it holds, the standing rows its dead bitmaps name, the windows the refill holds once a repeated one merges (`entries`), whether the columns compared whole (`fast`), the seconds the compare took, and, when the crate probed the standing memo (`_probe_refill`), that process's own peaks (`probe`), which it reached while this process held the refill's columns."""

    segment: FinishedSettleMemo | None
    rows: int
    named: int
    entries: int
    fast: bool
    seconds: float
    probe: ReapedPeaks | None = None


def compare_replay(
    memo: SettleMemoFile, spec: ResolvedSpec, refill: ReplayMemoRows, route: SettleMemoRoute
) -> ReplayCompare | str | None:
    """Compare a full replay's refill (`read_replay_memo`'s rows, held in heap) with the standing content of `memo` on `route`'s segment route, and lay out the segment that makes the memo serve exactly the refill's windows. It returns instead the warning its absorb carries when the memo is no longer the one the route was planned against (`SettleMemoRoute.loaded`), or None when the standing memo does not read, its load refusing it or a probe meeting a corrupt part, or when its tables list an outcome the spec cannot name (`_unnamed_outcome`, such as a cell of a rune the spec does not hold), which leaves the refill whole for the caller to lay out as a base (`SettleMemoRoute.unusable`, `ReplayMemoRows.finish`). Either way the memo then serves exactly the refill's windows, as a compare's segment would make it, and a whole write of the refill also drops such an outcome from the tables, which every absorb's fold carries whole and a walk's load holds as a placeholder (`_MemoStore.load`).

    The standing content is every row no dead bitmap names, whatever stamp or keys its part records (`_MemoStore.load` with `every_stamp`). A standing row whose window the refill settles to the same outcome is kept in place; every other standing row, changed, not in the refill, or an older row at a window a newer row holds, is named in the segment's dead bitmaps, a window several parts hold counting by the row a probe returns; the segment holds the refill's rows whose window no kept row holds, a later refill row at a window winning as `_memo_index` merges it. The head then records every part under the current stamp and keys (`SettleMemoRoute.commit` with `restamp`), so the memo serves the refill's windows, as a whole file of the refill would. A refill whose rows match the standing content row for row writes no segment.

    When the standing memo is one part with nothing named and as many rows as the refill, the refill's columns are compared with its columns in order, a column at a time, each refill column moved into the standing id space (`_same_column`) (`fast`): equal key columns leave only the value column to compare, and a full replay over unchanged texts and crate, the landing pass's, compares equal and writes the head alone. Otherwise each refill row probes the standing memo, in a crate process (`_probe_refill`, `kernel_exec.memo_compare`), which makes the probe a walk's makes (`_MemoStore._locate`). The compare holds the refill's columns, the standing memo's mapped pages, which are the page cache's, its `dead` flags, and a named flag a standing row and a taken flag a refill row, with the crate's answer and its two copies while `kernel_exec.memo_compare` reads the flags out of it; on the probe path the crate process holds, beside it, every standing part's columns and index in its own heap, 22 to 30 bytes a standing row at the `H` width (`_write_settle_memo`), each segment's filter, with three flags a standing row and one a refill row, from its start until it has answered. To lay the segment out it copies the rows it takes out of the refill's columns, releasing each refill column once it is copied, so the caller must not read the refill afterward, and then indexes and filters the copy (`_refill_rows`, `_settle_memo_segment`): where nearly every window changed, the segment's columns and index stand where a base route's refill and index stand, with the flags and the filter beside them, so that route holds 4 to 6 bytes a row more than a base route.
    """
    started = time.perf_counter()
    store = _MemoStore()
    try:
        store.load(memo, spec, None, lambda item: (item, "", ""), every_stamp=True)
        planned = route.loaded(memo, store)
        if isinstance(planned, str):
            return planned
        if planned.route == BASE_ROUTE:
            return None
        unnamed = _unnamed_outcome(spec, store.outcomes)
        if unnamed is not None:
            print(
                f"[warn] settle memo: {memo.path} lists an outcome the spec cannot name ({unnamed}); the refill is written whole",
                file=sys.stderr,
                flush=True,
            )
            return None
        tables = refill.tables
        missing = -1
        label_map = [store.label_ids.get(label, missing) for label in tables.table]
        standing_ids = {outcome[0]: outcome_id for outcome_id, outcome in enumerate(store.outcomes)}
        outcome_map = [standing_ids.get(item, missing) for item in tables.items]
        rows = refill.rows
        standing = len(store.dead)
        named = bytearray(standing)
        taken: bytearray | None = None
        probe: ReapedPeaks | None = None
        fast = False
        if len(store.parts) == 1 and store.live == standing == rows and missing not in label_map:
            part = store.parts[0]
            if all(
                _same_column(mine, theirs, label_map, rows)
                for mine, theirs in zip(refill.columns, part.columns)
            ):
                fast = True
                if not _same_column(refill.values, part.values, outcome_map, rows):
                    named = bytearray(
                        map(operator.ne, map(outcome_map.__getitem__, refill.values), part.values)
                    )
                taken = named
        if taken is None:
            try:
                probed = _probe_refill(store, refill, label_map, outcome_map)
            except kernel_exec.MemoUnreadable as error:
                print(
                    f"[warn] settle memo: {memo.path} did not read for the replay's compare ({error}); the refill is written whole",
                    file=sys.stderr,
                    flush=True,
                )
                return None
            taken, named, probe = probed.taken, probed.named, probed.peaks
        count = taken.count(1)
        if not count and not any(named):
            return ReplayCompare(None, 0, 0, store.live, fast, time.perf_counter() - started, probe)
        kept = sum(map(operator.gt, map(operator.not_, store.dead), named))
        merged, columns, values = _refill_rows(store, refill, label_map, outcome_map, taken, count)
        del taken
        segment = _settle_memo_segment(route, store, merged, columns, values, named)
        del columns, values
        return ReplayCompare(
            segment.finished,
            segment.rows,
            segment.named,
            kept + segment.rows,
            fast,
            time.perf_counter() - started,
            probe,
        )
    finally:
        store.close()


def _unnamed_outcome(spec: ResolvedSpec, outcomes: Iterable[_Outcome]) -> str | None:
    """The text of the lookup error `geometry.display_name` raises for the first of `outcomes` whose cell `spec` cannot name (such as a cell of a rune or an anchor height `spec` does not hold), or None when `spec` names every one."""
    for outcome in outcomes:
        try:
            geometry.display_name(spec, outcome[0].cell)
        except LookupError as error:
            return f"{error}" or type(error).__name__
    return None


def _probe_refill(
    store: _MemoStore, refill: ReplayMemoRows, label_map: Sequence[int], outcome_map: Sequence[int]
) -> kernel_exec.MemoCompared:
    """`compare_replay`'s row-by-row compare, which the crate makes (`kernel_exec.memo_compare`, `engine/kernel-rs/src/settle_memo.rs`): each refill row's window probed in the standing memo, the newest row no dead bitmap names at it kept when it settles alike, and named, with the refill row taken into the segment, when it does not; a refill row whose window no standing row holds, or whose standing row is already named, goes into the segment. Then every standing row no refill row kept is named. Returns a flag a refill row on the rows the segment takes, and the names, a flag a standing row, beside the crate process's peaks. The crate reads the sections a probe reads, each part's columns, index and filter, through views over the store's mappings, with the store's dead flags, and the refill's columns through views over them; it makes the probe `_MemoStore._locate` makes. A standing memo whose index does not read, or a refill id past its map, raises `kernel_exec.MemoUnreadable`."""
    dead = memoryview(store.dead)
    parts = [
        kernel_exec.MemoPartSections(
            part.rows,
            _width_of(part.columns[0]),
            _width_of(part.values),
            part.mask + 1,
            part.labels,
            part.blocks,
            (
                *(_memo_view(cast(_MemoColumn, column)) for column in part.columns),
                _memo_view(cast(_MemoColumn, part.values)),
                _memo_view(cast(_MemoColumn, part.index)),
                b"" if part.filter is None else part.filter,
                dead[part.offset : part.offset + part.rows],
            ),
        )
        for part in store.parts
    ]
    return kernel_exec.memo_compare(
        parts,
        [*map(_memo_view, refill.columns), _memo_view(refill.values)],
        rows=refill.rows,
        width=_width_of(refill.columns[0]),
        value_width=_width_of(refill.values),
        label_map=label_map,
        outcome_map=outcome_map,
        block_rows=_ABSORB_BLOCK_ROWS,
    )


def _typecode_of(column: Sequence[int]) -> str:
    return column.format if isinstance(column, memoryview) else cast(array, column).typecode


def _width_of(column: Sequence[int]) -> int:
    """The bytes an id of `column` takes in a part: 2 for an `H` column, 4 for an `I` one."""
    return array(_typecode_of(column)).itemsize


def _same_column(mine: Sequence[int], theirs: Sequence[int], id_map: Sequence[int], rows: int) -> bool:
    """Whether `mine`, a refill column of `rows` rows, maps through `id_map` onto `theirs`, a standing part's column, row for row: one C-level compare of the two views, which copies nothing, where `id_map` is the identity and the typecodes agree, and otherwise `_ABSORB_BLOCK_ROWS` rows at a time, so it holds one block's moved ids. A map with an id the standing tables lack (-1) answers False, and the caller compares row by row."""
    if min(id_map, default=0) < 0:
        return False
    typecode = _typecode_of(theirs)
    identity = all(map(operator.eq, id_map, range(len(id_map))))
    if identity and _typecode_of(mine) == typecode:
        return memoryview(cast(_MemoColumn, mine)) == memoryview(cast(_MemoColumn, theirs))
    for start in range(0, rows, _ABSORB_BLOCK_ROWS):
        stop = min(start + _ABSORB_BLOCK_ROWS, rows)
        block = mine[start:stop] if identity else map(id_map.__getitem__, mine[start:stop])
        if memoryview(array(typecode, block)) != memoryview(cast(_MemoColumn, theirs[start:stop])):
            return False
    return True


def _refill_rows(
    store: _MemoStore,
    refill: ReplayMemoRows,
    label_map: Sequence[int],
    outcome_map: Sequence[int],
    taken: bytearray,
    count: int,
) -> tuple[_MemoTables, list[memoryview], memoryview]:
    """The rows of the segment `compare_replay` writes: the `count` refill rows `taken` flags, in the standing memo's id space with the labels and outcomes they name that it lacks appended in the refill's own order (`_segment_tables`), as those tables, the six key columns and the value column. The rows are chosen through the flags `_ABSORB_BLOCK_ROWS` rows at a time, the labels and outcomes they name found with a flag an id, and each column copied into anonymous memory (`_zeroed_column`), its refill column released once it is copied, so the refill's columns and the copy are not both held whole and no column grows on the heap."""
    tables = refill.tables
    rows = refill.rows
    spans = [(start, min(start + _ABSORB_BLOCK_ROWS, rows)) for start in range(0, rows, _ABSORB_BLOCK_ROWS)]

    def chosen(column: memoryview, start: int, stop: int) -> Iterator[int]:
        return itertools.compress(column[start:stop], taken[start:stop])

    used_labels = bytearray(len(tables.table))
    used_outcomes = bytearray(len(tables.items))
    for column, used in [
        *((column, used_labels) for column in refill.columns),
        (refill.values, used_outcomes),
    ]:
        for start, stop in spans:
            deque(map(used.__setitem__, chosen(column, start, stop), itertools.repeat(1)), maxlen=0)
    new_labels = [
        tables.table[label]
        for label in itertools.compress(range(len(used_labels)), used_labels)
        if label_map[label] < 0
    ]
    new_items = [
        tables.items[outcome]
        for outcome in itertools.compress(range(len(used_outcomes)), used_outcomes)
        if outcome_map[outcome] < 0
    ]
    merged = _segment_tables(store, new_labels, new_items)
    label_ids = {label: label_id for label_id, label in enumerate(merged.table)}
    labels_to = [label_ids.get(label, 0) for label in tables.table]
    outcome_ids = {item: outcome_id for outcome_id, item in enumerate(merged.items)}
    outcomes_to = [outcome_ids.get(item, 0) for item in tables.items]

    def copied(column: memoryview, typecode: _MemoTypecode, to: Sequence[int]) -> memoryview:
        target = _zeroed_column(typecode, count)
        at = 0
        for start, stop in spans:
            piece = array(typecode, map(to.__getitem__, chosen(column, start, stop)))
            target[at : at + len(piece)] = piece
            at += len(piece)
        column.release()
        return target

    columns = [copied(column, merged.typecode, labels_to) for column in refill.columns]
    return merged, columns, copied(refill.values, merged.value_typecode, outcomes_to)


class _SettledWindowWalk:
    """The memoized settlement walk one configuration runs over its texts. A left-to-right pass computes each letter slot's raw window key (the slots `witness._matched_windows` reads, with the left taken from the stream settled so far) and looks it up in `windows`, a window -> (Settled, glyph name, left label) memo. Only a miss reaches the crate.

    The memo only saves time. It records no coverage, and a walk's result is the same whether every window misses or every window hits. It is sound because every memoized outcome depends only on the window as keyed: the left label is the settled cell's display name (`geometry.display_name`, injective over every CellId field), and the right slots are exactly the raw tokens a case line carries. The key never reads the glyph inventory, so a walk with minted names and a walk without them build the same keys and differ only in the names they return, which is what lets the witness stage read the memo the string replay fills. Because the key holds all the raw right slots, the walk needs no liveness check; blanking the deep slots where the table's relevance filters show nothing reads them costs more in probes than it saves. Interned labels and shared outcome tuples limit the memo's cost to its key tuples. The walk-equivalence sweeps in engine/test_conform.py test all of this. `windows` has no size bound: it keeps every window the walk settles.

    `memo` names the settle memo this walk reads. The string replay fills it on a full replay (`read_replay_memo`, `compare_replay`), and a walk maps it and settles what it lacks without writing it. It is mapped on the first wave that would otherwise reach the crate, so a walk that settles nothing never opens it. `_write_settle_memo` describes a part's layout, `_settle_memo_segment` a segment's, and `_MemoStore` how a walk maps the parts: the tables go on the heap, and the columns, indexes and filters stay pages of the mappings, shared in the page cache by every walk that maps them. An entry whose window names a family whose key changed since its part was settled is dropped at load (`settle_memo_keys.StaleMask` at label grain, including the ligature clause). Loaded entries stay in `_cold`, the `_MemoStore` over the mapping, and a hit is also copied into `windows`, so the witness stage, which prefills its texts and then walks each one again, runs the store's probe once per window and a dict lookup after that.

    A walk over a set of texts fixed before it runs can restrict the load to the windows those texts can ask for (`load_only_asked_by`). Only a window's left slot depends on settlement, so the other five slots of every window the texts reach can be computed in advance. A file row outside that set is marked dead at load, counted in `unasked_windows`, and never served. The witness stage's walk restricts its load: it serves the rows the load kept, and keeps what it settles in `windows` for the rest of its run.

    Batching is what makes the crate affordable here. `settle-cases` settles independent windows, but a text's next left is the previous window's outcome, so `_run` advances all its texts in waves. Each state runs forward to its first memo miss, each distinct missed key contributes one case line (a key two states reach in the same wave is asked once), and one `kernel_exec.settle_windows` call settles up to `batch` of them before every state advances again. A wave collects at most `batch` new keys and leaves the rest for the next wave, so a caller's chunk size bounds its own memory use and not the call's. `walk` runs the same loop over a single text, so each miss there costs a whole kernel spawn for one window. `single_settles` counts those, so a caller that forgot to `prefill` can see the cost.

    A refusal is the only thing the memo holds that is not an outcome. With `on_error="raise"`, the default, a refusal raises from the batch that met it. With `on_error="drop"`, a refusal met during `prefill` is memoized as a `_RefusedWindow`, the text containing it stops advancing, and the other texts finish, while `walk` and `walk_many` raise `settle.SettleError` when they reach that key. This lets a caller prefill a set of strings and report each refusal against the string that contained it, without one refusal aborting the rest. The certificate check uses this to name the rule whose certificate the crate refused.

    `audit_dedupe` checks the dedupe: every distinct raw case line a memo key covers beyond the first one asked is also settled and asserted equal to the memoized outcome. That tests the assumption behind `_window_rights`' `#NA` slots, that two raw windows with the same key settle the same way.
    """

    def __init__(
        self,
        spec: ResolvedSpec,
        features: frozenset[str],
        glyph_names: Mapping[CellId, str],
        guard_verdicts: settle.FormationGuard,
        *,
        batch: int = kernel_exec.SETTLE_WINDOW_BATCH,
        audit_dedupe: bool = False,
        on_error: str = "raise",
        memo: SettleMemoFile | None = None,
    ):
        self.spec = spec
        self.features = features
        self.glyph_names = glyph_names
        self.guard_verdicts = guard_verdicts
        self.batch = max(1, batch)
        self.audit_dedupe = audit_dedupe
        self.on_error = on_error
        self.memo = memo
        self.windows: dict[_Window, _Outcome | _RefusedWindow] = {}
        self._cold = _MemoStore()
        self.single_settles = 0
        self.audit_extra_rows = 0
        self.audit_multi_keys: set[_Window] = set()
        self.memo_windows = 0
        self.stale_windows = 0
        self.unasked_windows = 0
        self.fresh_windows = 0
        self.memo_seconds = 0.0
        self._memo_loaded = False
        self._asks: set[_Ask] | None = None
        self._outcomes: dict[Settled, _Outcome] = {}
        self._char_tokens: dict[str, settle.RightToken] = {}
        self._lead_runes = frozenset(rune.sequence[0] for rune in spec.runes.values() if rune.sequence)
        self._lead_chars: set[str] = set()
        self._labels: tuple[dict[settle.RightToken, str], dict[settle.RightToken, str]] = ({}, {})
        self._settle_calls = 0
        self._audit_seen: set[tuple[settle.LeftContext, settle.RightToken, tuple[settle.RightToken, ...]]] = (
            set()
        )
        self._audit_pending: list[tuple[_Window, str]] = []

    def walk(self, text: str) -> tuple[list[Settled], list[str]]:
        """Settle one text through the memo and return (settled items, their glyph names). Every miss is its own kernel call, counted in `single_settles`; a caller with many texts should `prefill` them first."""
        before = self._settle_calls
        settled, names = self._run([text], collect=True)[0]
        self.single_settles += self._settle_calls - before
        return settled, names

    def walk_many(self, texts: Sequence[str]) -> list[tuple[list[Settled], list[str]]]:
        """Settle `texts` in waves and return one (settled, names) pair per text, in order."""
        return self._run(texts, collect=True)

    def prefill(self, texts: Sequence[str]) -> None:
        """Fill the memo from `texts` in waves and return nothing, so that walking them one at a time later needs no kernel calls. Under `on_error="drop"`, a window the crate refuses is memoized as a refusal and its text stops advancing, so the prefill finishes and the refusal is raised by a later `walk` that reaches it."""
        self._run(texts, collect=False)

    def load_only_asked_by(self, texts: Sequence[str]) -> set[_Ask]:
        """Restrict the memo load to the windows `texts` can ask for, and return that ask set. It holds, for every letter position of every text, the window's input and right slots (`_Ask`, the five settlement-independent slots of a `_Window`), computed through the same `_state` and `_window_rights` path `_window` uses. So it covers everything `prefill` and `walk` over these texts can reach: the left slot is the only one settlement decides, and a boundary position never reaches the memo. A row outside the set is dropped at load (`_load_memo`). Call this before the first wave loads the memo."""
        assert not self._memo_loaded, "the memo is already loaded"
        asks: set[_Ask] = set()
        for text in texts:
            state = self._state(text)
            labels = state.labels
            for index, token in enumerate(state.tokens):
                if token.kind == "letter":
                    asks.add((labels[index], *_window_rights(labels, index)))
        self._asks = asks
        return asks

    def _state(self, text: str) -> _WalkState:
        """Return the state a walk of `text` starts from: its raw tokens (`settle.tokens_from_codepoints`), formed (`settle.form_ligatures`), and their labels (`formed_labels`). A walk meets each character and each token in many texts, so it asks those functions about a character once and about a token once on each side of a ZWNJ, and forms only a text that holds a rune some ligature starts with, since no other text can form one."""
        spec = self.spec
        char_tokens = self._char_tokens
        try:
            tokens = [char_tokens[ch] for ch in text]
        except KeyError:
            for ch in text:
                if ch not in char_tokens:
                    (token,) = settle.tokens_from_codepoints(spec, [ord(ch)])
                    char_tokens[ch] = token
                    if token.rune in self._lead_runes:
                        self._lead_chars.add(ch)
            tokens = [char_tokens[ch] for ch in text]
        if not self._lead_chars.isdisjoint(text):
            tokens = settle.form_ligatures(spec, tokens, self.guard_verdicts)
        labels: list[str] = []
        after_zwnj = False
        for token in tokens:
            known = self._labels[after_zwnj]
            label = known.get(token)
            if label is None:
                label = known[token] = formed_labels(
                    spec, [settle.ZWNJ, token] if after_zwnj else [token], self.features
                )[-1]
            labels.append(label)
            after_zwnj = token.kind == "zwnj"
        return _WalkState(
            text=text,
            tokens=tokens,
            labels=labels,
            settled=[],
            names=[],
            lefts=[],
        )

    def _window(self, state: _WalkState) -> _Window:
        labels, index = state.labels, state.index
        if index == 0:
            left = _EDGE_LABEL
        elif labels[index - 1] in _WINDOW_BOUNDARIES:
            left = labels[index - 1]
        else:
            left = state.lefts[index - 1]
        return (labels[index], left, *_window_rights(labels, index))

    def _rights(self, state: _WalkState) -> tuple[settle.RightToken, ...]:
        tokens, index = state.tokens, state.index
        return tuple(
            tokens[slot] if slot < len(tokens) else settle.EDGE for slot in range(index + 1, index + 5)
        )

    def _commit(self, state: _WalkState, outcome: _Outcome) -> None:
        item, name, left = outcome
        state.settled.append(item)
        state.names.append(name)
        state.lefts.append(left)
        state.index += 1

    def _advance(self, state: _WalkState, tolerant: bool = False) -> bool:
        """Run one state forward until it needs an outcome this walk does not have, and return True if it stopped at a memo miss. Boundary positions settle to their model constant here and never reach the kernel. A memoized refusal raises unless `tolerant`, in which case the state stops where it is and its partial stream is discarded."""
        while state.index < len(state.tokens):
            token = state.tokens[state.index]
            if token.kind != "letter":
                state.settled.append(settle.boundary_settled(token.kind))
                state.names.append(_BOUNDARY_KIND_LABELS[token.kind])
                state.lefts.append(_BOUNDARY_KIND_LABELS[token.kind])
                state.index += 1
                continue
            window = state.window
            if window is None:
                window = self._window(state)
            else:
                state.window = None
            outcome = self.windows.get(window)
            if outcome is None:
                store = self._cold
                if store.live:
                    outcome = store.probe(window)
                    if outcome is not None:
                        self.windows[window] = outcome
                if outcome is None:
                    state.window = window
                    return True
            if isinstance(outcome, _RefusedWindow):
                if tolerant:
                    return False
                raise settle.SettleError(outcome.message)
            if self.audit_dedupe:
                self._note_raw(window, state)
            self._commit(state, outcome)
        return False

    def _record(self, window: _Window, item: Settled | None, state: _WalkState) -> None:
        self.fresh_windows += 1
        if item is None:
            self.windows[window] = _RefusedWindow(
                f"the kernel refused the window {window!r}, reached in {state.text!r}"
            )
            return
        self.windows[window] = self._outcome(item)

    def _outcome(self, item: Settled) -> _Outcome:
        """The shared memo value for `item` in this walk: the settled item, the name this walk's inventory gives it, and the display name every walk uses as the next window's left slot."""
        outcome = self._outcomes.get(item)
        if outcome is None:
            left = sys.intern(geometry.display_name(self.spec, item.cell))
            name = self.glyph_names.get(item.cell)
            outcome = (item, sys.intern(name) if name else left, left)
            self._outcomes[item] = outcome
        return outcome

    def _load_memo(self) -> None:
        """Map the shared memo, its head and every part it lists, into `_cold`, the walk's `_MemoStore`, once, on the first wave that would otherwise reach the crate. A memo that is missing or cannot be read loads nothing, and a part under another stamp serves nothing, so the walk settles what they lack itself. A part under this stamp whose recorded family keys differ from the walk's serves every row except those naming a changed family (by a letter's label, by a formed ligature's label, or by all components of a changed ligature rune), counted in `stale_windows`; a changed family the registry cannot place makes the whole part stale. An outcome whose cell this walk's spec cannot name (`_outcome` raising `LookupError`, as it does for a cell of a rune or an anchor height the spec does not hold) does not refuse the memo: every row holding it serves nothing, and the memo's other rows serve (`_MemoStore.load`). A walk restricted by `load_only_asked_by` serves only the rows whose five settlement-independent slots are in its ask set, and counts the rest in `unasked_windows`. `memo_windows` counts the rows the walk can serve plus the stale ones."""
        self._memo_loaded = True
        if self.memo is None:
            return
        started = time.perf_counter()
        store = self._cold
        try:
            store.load(self.memo, self.spec, self._asks, self._outcome)
        finally:
            self.memo_windows = store.loaded
            self.stale_windows = store.stale
            self.unasked_windows = store.unasked
            self.memo_seconds += time.perf_counter() - started

    def _settle(self, cases: list[str]) -> list[Settled | None]:
        self._settle_calls += 1
        return kernel_exec.settle_windows(
            self.spec, cases, self.features, batch=self.batch, on_error=self.on_error
        )

    def _note_raw(self, window: _Window, state: _WalkState) -> None:
        """Queue a raw case line not yet seen for this memo key. The first line per key is the one the wave already asked. Every later one is a distinct case the dedupe assumes has the same outcome, and `_drain_audit` checks that."""
        raw = (state.left, state.tokens[state.index], self._rights(state))
        if raw in self._audit_seen:
            return
        self._audit_seen.add(raw)
        self.audit_multi_keys.add(window)
        self._audit_pending.append((window, kernel_exec.case_line(*raw)))

    def _drain_audit(self) -> None:
        """Settle the queued raw case lines and assert that each matches its key's memoized outcome."""
        pending, self._audit_pending = self._audit_pending, []
        self.audit_extra_rows += len(pending)
        for start in range(0, len(pending), self.batch):
            chunk = pending[start : start + self.batch]
            for (window, _case), item in zip(chunk, self._settle([case for _window, case in chunk])):
                memoized = self.windows.get(window)
                if memoized is None:
                    memoized = self._cold.probe(window)
                assert memoized is not None and not isinstance(memoized, _RefusedWindow), (window, memoized)
                assert item == memoized[0], (window, item, memoized[0])

    def _run(self, texts: Sequence[str], collect: bool) -> list[tuple[list[Settled], list[str]]]:
        tolerant = self.on_error == "drop" and not collect
        states = [self._state(text) for text in texts]
        pending = [state for state in states if self._advance(state, tolerant)]
        if pending and not self._memo_loaded:
            self._load_memo()
            pending = [state for state in pending if self._advance(state, tolerant)]
        while pending:
            keys: list[_Window] = []
            reached_in: list[_WalkState] = []
            cases: list[str] = []
            asked: set[_Window] = set()
            for state in pending:
                window = state.window
                assert window is not None
                if window in asked:
                    if self.audit_dedupe:
                        self._note_raw(window, state)
                    continue
                if len(cases) >= self.batch:
                    continue
                asked.add(window)
                keys.append(window)
                reached_in.append(state)
                cases.append(
                    kernel_exec.case_line(state.left, state.tokens[state.index], self._rights(state))
                )
                if self.audit_dedupe:
                    self._audit_seen.add((state.left, state.tokens[state.index], self._rights(state)))
            for window, asker, item in zip(keys, reached_in, self._settle(cases)):
                self._record(window, item, asker)
            pending = [state for state in pending if self._advance(state, tolerant)]
            if self._audit_pending:
                self._drain_audit()
        if self._audit_pending:
            self._drain_audit()
        return [(state.settled, state.names) for state in states] if collect else []


class WitnessError(Exception):
    """A settlement rule whose certificate does not fire it: the certificate text, settled through the crate, fires some other rule or none at the input it names. That means the worklist's slot restrictions or the fold's rule order is wrong."""


@dataclass
class WitnessReport:
    """One configuration's certificate check: how many rules the table has, the certificate text each verified rule fired in, one message per rule whose certificate did not fire it, and how many of the witnessed rules are guard rules, whose certificates settle under the configuration that keeps their window live (`witness.GUARD_MARKER`). Three fields count the walk's windows: `served` the settle memo rows the load kept, stale rows included (`memo_windows`), `unasked` the rows it dropped as outside what the certificates can ask for, and `fresh` the windows the crate settled for this check, which the walk keeps for the rest of the check and writes nowhere."""

    config: str
    rules: int
    witnessed: dict[int, str] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    guards: int = 0
    served: int = 0
    unasked: int = 0
    fresh: int = 0

    @property
    def passed(self) -> bool:
        return not self.failures and len(self.witnessed) == self.rules


@dataclass
class ConformanceConfigResult:
    config: str
    sequences: int = 0
    shaping_runs: int = 0
    divergences_by_kind: dict[str, int] = field(default_factory=dict)
    exemplars: list[DivergenceExemplar] = field(default_factory=list)
    first_seen: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)


def sweep_texts(
    alphabet: Sequence[str], length: int, last: str | None = None, triggers: frozenset[str] = frozenset()
) -> Iterator[str]:
    """Yield the conformance sweep's texts of `length` characters over `alphabet` in `itertools.product` order, or, with `last`, only the ones that end in `last`, in the same order. With `triggers`, only the ones that contain one of its characters are yielded, in the same order."""
    if last is None:
        texts = ("".join(combo) for combo in itertools.product(alphabet, repeat=length))
    else:
        texts = ("".join(combo) + last for combo in itertools.product(alphabet, repeat=length - 1))
    if not triggers or last in triggers:
        return texts
    return (text for text in texts if not triggers.isdisjoint(text))


def renamed_runes(spec: ResolvedSpec, config: str) -> frozenset[str]:
    """Return the runes `config`'s marker renaming renames (`raw_rename_map`): each rune with a marker copy for one of its features. A text without one of them reaches the font's settlement lookup with the glyphs `default` gives it, since the stylistic sets' lookups rename only these runes. The set is empty for `default` and for an overlay configuration."""
    return frozenset(name for name in raw_rename_map(spec, features_for_config(config)) if name in spec.runes)


def trigger_letters(spec: ResolvedSpec, runes: Iterable[str]) -> frozenset[str]:
    """Return the characters a text must contain to name one of `runes`: a rune's code point, and each character of a ligature rune's sequence, since a text forms the ligature only where it spells that sequence."""
    letters: set[str] = set()
    for name in runes:
        rune = spec.runes[name]
        members = rune.sequence or (name,)
        letters.update(
            chr(codepoint) for member in members if (codepoint := spec.runes[member].codepoint) is not None
        )
    return frozenset(letters)


def unconfined_feature_records(spec: ResolvedSpec, config: str) -> tuple[str, ...]:
    """Return the policy records gated on one of `config`'s features (`when: feature:`) that restrict no slot of their window to the runes their feature renames (`raw_rename_map`), each named by its provenance. A record restricts a slot when it belongs to such a rune, which the text then names, or when its `left:` condition names families and each of them is such a rune, or, for a refuse, extend or contract record, when its `right:` condition does. The left slot holds the left neighbor's settled rune and the right slot the raw letter after the position, and in a text without such a rune neither slot can hold one. A prefer or resolve record's `right:` does not count, because the simulated prospect settles a deeper letter with its right slot `UNKNOWN`, which leaves the condition undecided, and those two kinds treat an undecided condition as firing, while the other three need a definite match. A class or a `then:` hop does not count either: a class's members come from the registry or a rune's group, and a hop past a boundary reads `#NA`, which the engine resolves permissively.

    Unlock rows need no check, since a rune with an unlock row for a feature is renamed under it. So when this returns nothing, no record or unlock row that reads one of `config`'s features fires on a window of a text that names none of `renamed_runes`, and that text settles as it does under `default`.
    """
    features = features_for_config(config)
    unconfined: list[str] = []
    for name, rune in spec.runes.items():
        for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
            for index, record in enumerate(getattr(rune.policy, kind)):
                feature = record.when.feature
                if feature is None or feature not in features:
                    continue
                renamed = frozenset(raw_rename_map(spec, frozenset({feature})))
                conditions = (
                    (record.when.left,)
                    if kind in ("prefer", "resolve")
                    else (record.when.left, record.when.right)
                )
                if name in renamed or any(
                    condition is not None and condition.family and renamed.issuperset(condition.family)
                    for condition in conditions
                ):
                    continue
                unconfined.append(
                    str(record.provenance) if record.provenance else f"{name}:policy.{kind}[{index}]"
                )
    return tuple(unconfined)


def merge_unit_results(config: str, results: Iterable[ConformanceConfigResult]) -> ConformanceConfigResult:
    """Merge the results of `config`'s units, each the texts of one last symbol or a slice of a targeted run's texts, which split its texts between them, into the result one run over all of those texts returns. Sequences and shaping runs are summed. Divergence counts are summed by kind, in the order of each kind's earliest `first_seen`, which is the order a single run meets them. The exemplars are ordered by their text's length, then its product-order rank, then the order the checks found them, which is the order a single run records them, and the first `EXEMPLAR_LIMIT` are kept: each unit keeps its own first `EXEMPLAR_LIMIT`, so no divergence among the first `EXEMPLAR_LIMIT` overall is missing. Notes are concatenated in the caller's order and the comparison modes merged, so the result does not depend on which unit finished first when the caller passes them in a fixed order."""
    merged = ConformanceConfigResult(config=config)
    counts: dict[str, int] = {}
    first_seen: dict[str, tuple[int, int, int]] = {}
    exemplars: list[DivergenceExemplar] = []
    modes: set[str] = set()
    for result in results:
        assert result.config == config, (result.config, config)
        merged.sequences += result.sequences
        merged.shaping_runs += result.shaping_runs
        for kind, count in result.divergences_by_kind.items():
            counts[kind] = counts.get(kind, 0) + count
        for kind, seen in result.first_seen.items():
            first_seen[kind] = min(first_seen.get(kind, seen), seen)
        exemplars.extend(result.exemplars)
        merged.notes.extend(result.notes)
        modes.update(result.modes)
    order = sorted(counts, key=first_seen.__getitem__)
    merged.divergences_by_kind = {kind: counts[kind] for kind in order}
    merged.first_seen = {kind: first_seen[kind] for kind in order}
    exemplars.sort(key=lambda exemplar: (exemplar.length, exemplar.rank))
    merged.exemplars = exemplars[:EXEMPLAR_LIMIT]
    merged.modes = sorted(modes)
    return merged


def merge_conformance_results(font_path: Path, results: Iterable[ConformanceConfigResult]) -> ConformReport:
    """Merge per-configuration results into one ConformReport. `sequences` comes from the first result, which sweeps every text: the per-edit sweep sweeps the same texts in every settlement configuration, and the deep sweep, which sweeps some configurations only over the texts that contain their trigger letters (`sweep_texts`), passes `default`'s result first, in `ACCEPTANCE_CONFIGS` order. The overlay's shorter sweep and the texts a configuration skips show only in the shaping runs. Shaping runs are summed, divergence counts are summed by kind in the order each kind first appears, and exemplars and notes are concatenated in the caller's configuration order, the exemplars up to `EXEMPLAR_LIMIT`. Each result keeps its own first `EXEMPLAR_LIMIT` divergences, so the merged exemplars are the first `EXEMPLAR_LIMIT` of every configuration's divergences in that order. The comparison modes are merged and appended in sorted order, so the report does not depend on which configuration finished first."""
    report = ConformReport(font=str(font_path))
    results = list(results)
    report.sequences = results[0].sequences if results else 0
    modes: set[str] = set()
    for result in results:
        report.shaping_runs += result.shaping_runs
        for kind, count in result.divergences_by_kind.items():
            report.divergences_by_kind[kind] = report.divergences_by_kind.get(kind, 0) + count
        report.exemplars.extend(result.exemplars[: EXEMPLAR_LIMIT - len(report.exemplars)])
        report.notes.extend(result.notes)
        modes.update(result.modes)
    report.notes.extend(sorted(modes))
    return report
