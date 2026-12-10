"""The entries of the review corpus's row diff, which the sweep binary computes (`engine/sweep-rs/src/table_diff.rs` specifies the diff), and `engine/review/table_diff.py` decodes for the accept's sweep: a settlement or join row the build adds, removes or changes against the accepted snapshot, rows that share an input paired into one regrouped entry, and settlement changes that move only provenance in a `provenance-only` bucket of their own. A changed row is evidence: the corpus build turns the entries into the visible changes the corpus shows (`engine/sweep-rs/src/review_units.rs`), and the bucket names are the `kinds` its units carry. `open_table` reads a table as run_build writes it or gzipped, as a snapshot holds it (`engine/review/snapshot.py`), and `load_outcomes` reads a settlement table's outcomes."""

from __future__ import annotations

import gzip
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal, Self

# Restates `conform.SETTLEMENT_CONFIGS`, the configurations the build settles and writes tables for, because importing conform would pull the conformance sweep into the corpus build's import closure; `engine/test_review_tablediff.py` ties the two.
SETTLED_CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")

DIFF_BUCKETS = ("added", "removed", "regrouped", "changed", "provenance-only")


@dataclass(frozen=True)
class SettlementKey:
    config: str
    input: str
    backtrack: frozenset[str] | None
    look1: frozenset[str] | None
    look2: frozenset[str] | None
    look3: frozenset[str] | None = None
    look4: frozenset[str] | None = None

    def label(self) -> str:
        def part(value: frozenset[str] | None) -> str:
            return " ".join(sorted(value)) if value is not None else "-"

        label = f"{self.input} / {part(self.backtrack)} / {part(self.look1)} / {part(self.look2)}"
        if self.look3 is not None:
            label += f" / {part(self.look3)}"
        if self.look4 is not None:
            label += f" / {part(self.look4)}"
        return label


@dataclass(frozen=True)
class SettlementValue:
    outcome: str
    joint: bool
    provenance: str


@dataclass(frozen=True)
class JoinKey:
    config: str
    left: str
    right: str

    def label(self) -> str:
        return f"{self.left} + {self.right}"


@dataclass(frozen=True)
class JoinValue:
    junction: str
    extension: int


@dataclass(kw_only=True)
class _DiffEntryBase:
    bucket: str
    config: str
    paired: tuple[Self, ...] = ()


@dataclass(kw_only=True)
class SettlementDiffEntry(_DiffEntryBase):
    table: Literal["settlement"] = "settlement"
    key: SettlementKey
    old: SettlementValue | None
    new: SettlementValue | None


@dataclass(kw_only=True)
class JoinDiffEntry(_DiffEntryBase):
    table: Literal["join"] = "join"
    key: JoinKey
    old: JoinValue | None
    new: JoinValue | None


DiffEntry = SettlementDiffEntry | JoinDiffEntry


def open_table(path: Path) -> IO[str]:
    """Open a table for reading as text: gzipped when its name ends in `.gz`, as a snapshot holds it, and plain otherwise, as run_build writes it."""
    path = Path(path)
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8")
    return open(path, encoding="utf-8")


def load_outcomes(path: Path) -> list[str]:
    """Read only the outcome of each rule of a settlement table, in rule order: the cell its input settles to, the third column from the end."""
    outcomes: list[str] = []
    with open_table(path) as handle:
        for line in handle:
            if line.startswith("#") or line.startswith("input\t") or not line.strip():
                continue
            outcomes.append(line.rstrip("\n").split("\t")[-3])
    return outcomes
