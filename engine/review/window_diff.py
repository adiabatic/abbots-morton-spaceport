"""The accept's window diff (doc/review-design.md §2.3): every settlement window the new build settles differently from the accepted snapshot, and witness texts for each cell change those windows make.

A configuration's windows rows (`engine/pipeline/table.py`) key each reachable settlement window, (input, left, right1 … right4), to the cell it settles to, where the left is the cell settled before the input and the right slots are raw tokens. In a text the two builds settle differently, the first position that differs follows a prefix both settle alike, so it has the same left cell in both, and its right slots are the text's own, so it is one window that both tables hold with two outcomes. Every visible settlement change therefore has a window in both tables whose outcome differs, and diffing the rows finds each one whatever the length of the text that shows it. A window only one table holds, behind a left cell only one build reaches, follows a first difference, so it is not compared.

`diff_config` streams the snapshot's windows output and the new build's in key order (`table.materialized_windows`) and compares them a group at a time, a group being the rows of one (input, left, right1, right2). Within a group the rows split by right3 and right4 into tokens, content-addressed classes (`table.deep_class_id`, defined by either head's `deep_classes`) or `#NA`, which stands for every token the group does not split by. A group whose rows are the same bytes in both outputs is passed over, and another is refined to concrete tokens (`compare_group`), `ANY` standing for a token that neither output's rows name; each concrete window both outputs cover and settle differently is a changed window, gathered by its cell change, (input, old cell, new cell).

Witnesses. While it streams the new rows, the diff keeps a graph of states (`Witnesses`), a state being a settled cell and the raw token after it: a row with input Y, left L' and right1 X that settles to L joins (L', Y) to (L, X), at the code points Y spells. A text starts at the run edge or after a boundary, so (#EDGE, Y) costs nothing and (boundary, Y) one code point. The cheapest path to (L, X) gives a prefix after which X follows a position settled to L. The path matches each position's next token and not the ones after it, so a witness can miss its window. The accept's sweep shapes every witness in both fonts and keeps only the changes they show (`engine/review/accept_sweep.py`), so the diff offers up to `WITNESS_WINDOWS` windows of each cell change, the cheapest first. A witness is the path's inputs, then the changed window's input and its right slots up to the first that is `#EDGE`, `#NA` or `ANY`, all as labels; `spell` turns it into a text.

The diff runs one configuration a process (`run_config`), since each streams two outputs of tens of millions of rows; `WINDOW_DIFF_BYTES` in `engine/review/accept_sweep.py` is what one holds.
"""

from __future__ import annotations

import heapq
import json
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from engine.pipeline import table
from engine.pipeline.model import ResolvedSpec
from engine.tools import peak_rss

EDGE = table.EDGE_LABEL.encode()
NA = table.NA_LABEL.encode()
ANY = b"*"
CLASS_PREFIX = table.DEEP_CLASS_PREFIX.encode()
BOUNDARIES = frozenset(
    label.encode() for label in table.BOUNDARY_LEFT_LABELS.values() if label != table.EDGE_LABEL
)
# How many changed windows of one cell change, cheapest witness first, the diff makes a witness for. A witness's path matches only each position's next token, so one can settle its left cell differently from the window it was made for; the first of these that the sweep's shaping shows stands for the change.
WITNESS_WINDOWS = 4
# Label ids are packed four to an edge in 16 bits each.
_ID_BITS = 16
_ID_MASK = (1 << _ID_BITS) - 1

Group = tuple[bytes, list[bytes]]


@dataclass(frozen=True, order=True)
class ChangedWindow:
    """One concrete window both outputs hold and settle differently: its input, left and right slots, `right3` and `right4` refined to concrete tokens or `ANY`, and its outcome in each."""

    input: str
    left: str
    right1: str
    right2: str
    right3: str
    right4: str
    old: str
    new: str

    @property
    def slots(self) -> tuple[str, str, str, str, str, str]:
        return (self.input, self.left, self.right1, self.right2, self.right3, self.right4)


@dataclass(frozen=True)
class CellFind:
    """One cell change the diff found under one configuration: the window input, the cell the snapshot settles it to and the cell the new build does, how many changed windows make it, the cheapest of them, and up to `WITNESS_WINDOWS` witnesses as label sequences, cheapest first (empty when no changed window's left cell is reached)."""

    input: str
    old: str
    new: str
    windows: int
    example: tuple[str, ...]
    witnesses: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class ConfigDiff:
    """What `diff_config` found under one configuration: the groups both outputs hold, those whose rows differ, those only one holds, the changed windows, the cell changes in (input, old, new) order, its time, and the peak footprint of the process that ran it, 0 when unread."""

    config: str
    groups: int
    differing: int
    one_sided: int
    windows: int
    cells: tuple[CellFind, ...]
    seconds: float
    peak_bytes: int = 0


def _class_map(head_line: bytes) -> dict[bytes, frozenset[bytes]]:
    """The deep classes a payload's head line defines, by id."""
    _marker, _tab, document = head_line.partition(b"\t")
    classes = json.loads(document).get("deep_classes") or ()
    return {
        str(class_id).encode(): frozenset(str(member).encode() for member in members)
        for class_id, members in classes
    }


def _groups(rows: Iterator[bytes]) -> Iterator[Group]:
    """Each group of window rows in key order: its prefix, `input\\tleft\\tright1\\tright2\\t`, and its rows' remainders, `right3\\tright4\\toutcome\\n`. A tab sorts below every byte a label holds, so prefixes compare as the keys they open do."""
    prefix: bytes | None = None
    remainders: list[bytes] = []
    for row in rows:
        if prefix is not None and row.startswith(prefix):
            remainders.append(row[len(prefix) :])
            continue
        if prefix is not None:
            yield prefix, remainders
        cut = -1
        for _field in range(4):
            cut = row.index(b"\t", cut + 1)
        prefix = row[: cut + 1]
        remainders = [row[cut + 1 :]]
    if prefix is not None:
        yield prefix, remainders


def _rows(lines: Iterator[bytes]) -> tuple[bytes, Iterator[bytes]]:
    """A materialized output's head line and its rows, past the column line."""
    head_line = next(lines)
    if next(lines, b"") != table.WINDOWS_COLUMN_LINE:
        raise ValueError("a windows output's column line is not the windows columns")
    return head_line, lines


class Tokens:
    """Class membership and code-point counts over both outputs' deep classes."""

    def __init__(self, classes: Mapping[bytes, frozenset[bytes]]) -> None:
        self.classes = dict(classes)
        self._letters: dict[bytes, int] = {}

    def names(self, value: bytes, token: bytes) -> bool:
        """Whether a slot value (a token or a class) names the concrete token `token`."""
        if value == token:
            return True
        members = self.classes.get(value)
        return members is not None and token in members

    def concrete(self, value: bytes) -> frozenset[bytes]:
        """The concrete tokens a slot value names: a class's members, a token itself, none for `#NA`. Raises `ValueError` for a class neither head defines, since a head and its rows are one build's (`table.read_head_line` checks the head file against the head's stamps), so such a class means rows that are not the head's."""
        if value == NA:
            return frozenset()
        if value.startswith(CLASS_PREFIX):
            members = self.classes.get(value)
            if members is None:
                raise ValueError(
                    f"the windows rows name the deep class {value.decode()}, which neither head defines"
                )
            return members
        return frozenset({value})

    def letters(self, label: bytes) -> int:
        """How many code points a label spells at least: none for the edge, `#NA` or `ANY`, one for a boundary, a ligature's components, the fewest of a class's members."""
        cached = self._letters.get(label)
        if cached is not None:
            return cached
        if label in (EDGE, NA, ANY):
            count = 0
        elif label.startswith(CLASS_PREFIX):
            members = self.classes.get(label)
            count = min((self.letters(member) for member in members), default=1) if members else 1
        elif label in BOUNDARIES:
            count = 1
        else:
            count = label.split(b".", 1)[0].count(b"_") + 1
        self._letters[label] = count
        return count


def _slots(remainders: Iterable[bytes]) -> dict[tuple[bytes, bytes], bytes]:
    found: dict[tuple[bytes, bytes], bytes] = {}
    for remainder in remainders:
        right3, right4, outcome = remainder.rstrip(b"\n").split(b"\t")
        found[(right3, right4)] = outcome
    return found


def _lookup(
    rows: Mapping[tuple[bytes, bytes], bytes], tokens: Tokens, right3: bytes, right4: bytes
) -> bytes | None:
    """The outcome a group's rows give the concrete `right3` and `right4`: the row whose right3 names it, else the `#NA` row, and within those the same for right4; None where no row covers them."""
    level = [
        (slots, outcome)
        for slots, outcome in rows.items()
        if slots[0] != NA and tokens.names(slots[0], right3)
    ]
    if not level:
        level = [(slots, outcome) for slots, outcome in rows.items() if slots[0] == NA]
    for slots, outcome in level:
        if slots[1] != NA and tokens.names(slots[1], right4):
            return outcome
    for slots, outcome in level:
        if slots[1] == NA:
            return outcome
    return None


def compare_group(
    old: Mapping[tuple[bytes, bytes], bytes], new: Mapping[tuple[bytes, bytes], bytes], tokens: Tokens
) -> list[tuple[bytes, bytes, bytes, bytes]]:
    """Each concrete (right3, right4) that both outputs' rows of one group cover and settle differently, with the two outcomes, in token order. The concrete tokens are every token either side's slots name, and `ANY` for the rest; right4 is refined only below a right3 that is a token, since the edge, `#NA` and `ANY` end the window."""
    slots = (*old, *new)
    thirds = sorted({ANY}.union(*(tokens.concrete(slot[0]) for slot in slots)))
    fourths = sorted({ANY}.union(*(tokens.concrete(slot[1]) for slot in slots)))
    found: list[tuple[bytes, bytes, bytes, bytes]] = []
    for right3 in thirds:
        for right4 in fourths if right3 not in (EDGE, ANY) else (ANY,):
            before = _lookup(old, tokens, right3, right4)
            after = _lookup(new, tokens, right3, right4)
            if before is not None and after is not None and before != after:
                found.append((right3, right4, before, after))
    return found


class Witnesses:
    """The state graph the witnesses are paths through (the module docstring): label ids, and each (left, input, right1, outcome) the new rows hold, packed into one integer."""

    def __init__(self) -> None:
        self.ids: dict[bytes, int] = {}
        self.labels: list[bytes] = []
        self.edges: set[int] = set()
        self._distance: dict[int, int] | None = None
        self._parent: dict[int, tuple[int, int]] = {}
        self._starts: dict[int, int] = {}

    def id(self, label: bytes) -> int:
        found = self.ids.get(label)
        if found is None:
            found = self.ids[label] = len(self.labels)
            self.labels.append(label)
            if found > _ID_MASK:
                raise ValueError(f"more than {_ID_MASK + 1} labels in one windows output")
        return found

    def add(self, left: bytes, input_glyph: bytes, right1: bytes, outcomes: Iterable[bytes]) -> None:
        """Record that (left, input) is followed, once the input settles to one of `outcomes`, by right1. A right1 that is the edge or a boundary ends the prefix, so it records nothing."""
        if right1 == EDGE or right1 in BOUNDARIES:
            return
        head = ((self.id(left) << _ID_BITS | self.id(input_glyph)) << _ID_BITS | self.id(right1)) << _ID_BITS
        for outcome in outcomes:
            self.edges.add(head | self.id(outcome))

    def _state(self, cell: int, token: int) -> int:
        return cell << _ID_BITS | token

    def solve(self, tokens: Tokens) -> None:
        """Find the cheapest path to every state (Dijkstra over the edges from the start states), then let the edges go."""
        graph: dict[int, list[tuple[int, int]]] = defaultdict(list)
        weight = [tokens.letters(label) for label in self.labels]
        starts: dict[int, int] = {}
        edge_id = self.ids.get(EDGE)
        boundary_ids = {self.ids[label] for label in BOUNDARIES if label in self.ids}
        for packed in self.edges:
            outcome = packed & _ID_MASK
            right1 = (packed >> _ID_BITS) & _ID_MASK
            input_id = (packed >> 2 * _ID_BITS) & _ID_MASK
            left = packed >> 3 * _ID_BITS
            source = self._state(left, input_id)
            graph[source].append((self._state(outcome, right1), input_id))
            if left == edge_id:
                starts[source] = 0
            elif left in boundary_ids:
                starts[source] = 1
        self.edges = set()
        distance = dict(starts)
        queue = [(cost, state) for state, cost in starts.items()]
        heapq.heapify(queue)
        while queue:
            cost, state = heapq.heappop(queue)
            if cost > distance[state]:
                continue
            for target, input_id in graph.get(state, ()):
                reached = cost + weight[input_id]
                if reached < distance.get(target, reached + 1):
                    distance[target] = reached
                    self._parent[target] = (state, input_id)
                    heapq.heappush(queue, (reached, target))
        self._distance = distance
        self._starts = starts

    def prefix(self, left: bytes, input_glyph: bytes) -> tuple[int, list[bytes]] | None:
        """The cheapest prefix after which `input_glyph` follows a position settled to `left`, with its code points: none after the edge, the boundary itself after one, else the inputs of the path to (left, input); None when no path reaches it."""
        if left == EDGE:
            return 0, []
        if left in BOUNDARIES:
            return 1, [left]
        assert self._distance is not None
        if left not in self.ids or input_glyph not in self.ids:
            return None
        state = self._state(self.ids[left], self.ids[input_glyph])
        cost = self._distance.get(state)
        if cost is None:
            return None
        inputs: list[bytes] = []
        while state not in self._starts:
            state, input_id = self._parent[state]
            inputs.append(self.labels[input_id])
        start_left = self.labels[state >> _ID_BITS]
        if start_left in BOUNDARIES:
            inputs.append(start_left)
        inputs.reverse()
        return cost, inputs


def _witness(
    witnesses: Witnesses, tokens: Tokens, window: tuple[bytes, ...]
) -> tuple[int, tuple[str, ...]] | None:
    """The cheapest witness of one changed window, with the code points it spells at least, or None when no path reaches its left cell."""
    input_glyph, left, *rights = window
    found = witnesses.prefix(left, input_glyph)
    if found is None:
        return None
    cost, labels = found
    labels = [*labels, input_glyph]
    cost += tokens.letters(input_glyph)
    for value in rights:
        if value in (EDGE, NA, ANY):
            break
        labels.append(value)
        cost += tokens.letters(value)
    return cost, tuple(label.decode() for label in labels)


def diff_config(old_dir: Path, new_dir: Path, config: str) -> ConfigDiff:
    """Diff one configuration's windows output in `old_dir` (a snapshot's `windows` directory) against the one in `new_dir` (a build directory), and make the witnesses of each cell change (the module docstring). Raises what `table.materialized_windows` raises for an output that does not read."""
    started = time.perf_counter()
    old_head, old_rows = _rows(table.materialized_windows(Path(old_dir), config))
    new_head, new_rows = _rows(table.materialized_windows(Path(new_dir), config))
    tokens = Tokens({**_class_map(old_head), **_class_map(new_head)})
    del old_head, new_head
    witnesses = Witnesses()
    # Each changed window as its labels' ids, which a broad edit's millions of windows hold at a sixth of the bytes their labels would.
    changed: dict[tuple[int, int, int], list[tuple[int, ...]]] = defaultdict(list)
    groups = differing = one_sided = 0
    edge_key: bytes | None = None
    edge_fields: tuple[bytes, bytes, bytes] = (b"", b"", b"")
    outcomes: set[bytes] = set()

    def take_new(group: Group) -> None:
        nonlocal edge_key, edge_fields, outcomes
        prefix, remainders = group
        if edge_key is None or not prefix.startswith(edge_key):
            if edge_key is not None:
                witnesses.add(*edge_fields, outcomes)
            input_glyph, left, right1, _rest = prefix.split(b"\t", 3)
            edge_key = b"\t".join((input_glyph, left, right1)) + b"\t"
            edge_fields = (left, input_glyph, right1)
            outcomes = set()
        for remainder in remainders:
            outcomes.add(remainder[remainder.rindex(b"\t") + 1 : -1])

    old_groups, new_groups = _groups(old_rows), _groups(new_rows)
    old, new = next(old_groups, None), next(new_groups, None)
    while old is not None or new is not None:
        if old is None or (new is not None and new[0] < old[0]):
            assert new is not None
            take_new(new)
            new = next(new_groups, None)
            continue
        if new is None or old[0] < new[0]:
            one_sided += 1
            old = next(old_groups, None)
            continue
        groups += 1
        take_new(new)
        if old[1] != new[1]:
            differing += 1
            input_glyph, left, right1, right2, _empty = new[0].split(b"\t")
            slots = tuple(map(witnesses.id, (input_glyph, left, right1, right2)))
            for right3, right4, before, after in compare_group(_slots(old[1]), _slots(new[1]), tokens):
                key = (slots[0], witnesses.id(before), witnesses.id(after))
                changed[key].append((*slots, witnesses.id(right3), witnesses.id(right4)))
        old, new = next(old_groups, None), next(new_groups, None)
    if edge_key is not None:
        witnesses.add(*edge_fields, outcomes)
    witnesses.solve(tokens)

    labels = witnesses.labels
    cells: list[CellFind] = []
    total = 0
    for key, ids in sorted(changed.items(), key=lambda item: tuple(labels[i] for i in item[0])):
        total += len(ids)
        windows = [tuple(labels[i] for i in window) for window in ids]
        ranked = sorted(
            (found[0], found[1], window)
            for window in windows
            if (found := _witness(witnesses, tokens, window)) is not None
        )
        chosen = list(dict.fromkeys(spelled for _cost, spelled, _window in ranked))[:WITNESS_WINDOWS]
        example = ranked[0][2] if ranked else min(windows)
        input_glyph, before, after = (labels[i].decode() for i in key)
        cells.append(
            CellFind(
                input_glyph,
                before,
                after,
                len(windows),
                tuple(value.decode() for value in example),
                tuple(chosen),
            )
        )
    return ConfigDiff(
        config,
        groups,
        differing,
        one_sided,
        total,
        tuple(cells),
        round(time.perf_counter() - started, 1),
    )


def run_config(task: tuple[str, str, str]) -> ConfigDiff:
    """Run `diff_config` over (old directory, new directory, configuration) in this process, with the process's peak footprint, which is the diff's own in a pool that runs one a process."""
    old_dir, new_dir, config = task
    found = diff_config(Path(old_dir), Path(new_dir), config)
    return replace(found, peak_bytes=peak_rss.peak_footprint_self_bytes())


def spell(spec: ResolvedSpec, labels: Sequence[str]) -> str | None:
    """The text a witness's labels spell: a boundary label its boundary token, any other label its rune's letters (a ligature's components, a locked or `.noentry` input its letter's), or None for a label that spells nothing."""
    boundary = {
        table.BOUNDARY_LEFT_LABELS[name]: token.codepoint
        for name, token in spec.registry.boundary_tokens.items()
    }
    values: list[int] = []
    for label in labels:
        if label in boundary:
            values.append(boundary[label])
            continue
        base = label.split(".", 1)[0]
        rune = spec.runes.get(base)
        if rune is None:
            return None
        for part in rune.sequence or (base,):
            component = spec.runes.get(part)
            if component is None or component.codepoint is None:
                return None
            values.append(component.codepoint)
    return "".join(map(chr, values))
