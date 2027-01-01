"""The kern values that differ between the accepted build and the rune files, and the ones of them the author has approved. The review app's kerning changes (`#view=kern&changes=`, `static/kern-changes.js`) show each changed facing pair as the accepted build has it and as it is, and `POST /kern/approve` (`engine/review/kern_routes.py`) records an approval; `make verdict-ready`, the end of an artifact-cycle pass and `make review-accept` say how many are not approved, and none of them refuses for one, since a kern change takes no verdict.

The accepted build is the snapshot that `current` names (`engine/review/snapshot.py`), whose `kern.tsv.gz` gives every facing pair's value by its two sides' names. A facing pair the snapshot lacks counts as 0 there, as the corpus build counts it (`ReviewBook.kern_moves` in `engine/sweep-blood/review_glyphs.blood`), and one the current build lacks is no change here, since there is nothing of it to draw or to set.

An approval, in `var/kern/approved.json`, is of one facing pair at one value (`by`) in place of the accepted one (`was`). It holds only while the pair has the one value and the accepted build the other, so a later change of the value, or another accepted build, asks again, and nothing takes an approval off when a value moves.
"""

from __future__ import annotations

import gzip
import json
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from engine.review import snapshot

APPROVED_FORMAT = "ams-kern-approved/1"
APPROVED_NAME = "approved.json"
APPROVED_RELATIVE = Path("var") / "kern" / APPROVED_NAME
# Where a checkout keeps its snapshots, under its root.
SNAPSHOT_HOME = snapshot.DEFAULT_HOME.relative_to(snapshot.REPO_ROOT)
CHANGES_URL = "http://localhost:7294/#view=kern&changes=all"
# The build's kern table, beside its fonts, and its columns (`engine/build-blood/kern_stage.blood`).
KERN_TSV = "kern.tsv"
TSV_COLUMNS = ("leading", "leading_side", "following", "following_side", "by", "record", "configs", "mixed")


class TableUnreadable(ValueError):
    """A kern table that is not one a build wrote (`engine/build-blood/kern_stage.blood`)."""


def pair_values(text: str, name: str) -> dict[str, int]:
    """Return every facing pair's value in a kern table's text, by its `lead|follow` key. Raises `TableUnreadable`, naming the table `name`, for a text that is no kern table."""
    lines = text.splitlines()
    if len(lines) < 2 or tuple(lines[1].split("\t")) != TSV_COLUMNS:
        raise TableUnreadable(f"{name} is not a kern table")
    lead, follow, by = (TSV_COLUMNS.index(column) for column in ("leading_side", "following_side", "by"))
    values: dict[str, int] = {}
    for number, line in enumerate(lines[2:], start=3):
        cells = line.split("\t")
        try:
            values[f"{cells[lead]}|{cells[follow]}"] = int(cells[by])
        except IndexError, ValueError:
            raise TableUnreadable(f"{name} line {number} is not a facing pair's row") from None
    return values


@dataclass(frozen=True)
class Accepted:
    """The accepted build's kern values by `lead|follow` key, the time its snapshot was taken, and why they cannot be read (`error`), in which case there are none. `present` is false when this machine has no current snapshot, which is no error."""

    present: bool
    taken_at: str | None = None
    values: Mapping[str, int] = field(default_factory=dict)
    error: str | None = None


def accepted(home: Path) -> Accepted:
    """Return the kern values of the snapshot that `current` names under `home`."""
    try:
        directory = snapshot.current(home)
        if directory is None:
            return Accepted(present=False)
        record = json.loads((directory / snapshot.RECORD_NAME).read_text(encoding="utf-8"))
        table = directory / snapshot.KERN_NAME
        values = pair_values(gzip.decompress(table.read_bytes()).decode("utf-8"), str(table))
    except (snapshot.SnapshotError, OSError, EOFError, ValueError, zlib.error) as error:
        return Accepted(present=False, error=f"the accepted build's kern values cannot be read: {error}")
    taken_at = record.get("taken_at") if isinstance(record, dict) else None
    return Accepted(present=True, taken_at=taken_at if isinstance(taken_at, str) else None, values=values)


def changes(before: Mapping[str, int], now: Mapping[str, int]) -> dict[str, tuple[int, int]]:
    """Return each facing pair of `now` whose value is not the one `before` gives it, as `(before, now)`."""
    return {key: (before.get(key, 0), by) for key, by in now.items() if before.get(key, 0) != by}


def approves(entry: Mapping[str, object] | None, was: int, by: int) -> bool:
    """Return whether an approval, or None, is of the change from `was` to `by`."""
    return entry is not None and entry["was"] == was and entry["by"] == by


@dataclass(frozen=True)
class Standing:
    """How many facing pairs' kern values differ from the accepted build's, and how many of those are not approved; or why that is not known (`error`)."""

    changed: int = 0
    waiting: int = 0
    error: str | None = None


def approved_pairs(path: Path) -> dict[str, dict]:
    """Return the approvals in the file at `path` by their `lead|follow` keys, none when it is missing. Raises `ValueError` for one that does not read."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    entries = document.get("approved") if isinstance(document, dict) else None
    if (
        not isinstance(document, dict)
        or document.get("format") != APPROVED_FORMAT
        or not isinstance(entries, list)
        or not all(is_approval(entry) for entry in entries)
    ):
        raise ValueError(f"{path} is not a list of approved kern changes")
    return {f"{entry['lead']}|{entry['follow']}": entry for entry in entries}


def is_approval(entry: object) -> bool:
    """Return whether `entry` is an approval as `approved.json` holds it: two sides, the value approved, the accepted one it takes the place of, and the time."""
    return (
        isinstance(entry, dict)
        and all(isinstance(entry.get(name), str) for name in ("lead", "follow", "time"))
        and all(
            isinstance(entry.get(name), int) and not isinstance(entry.get(name), bool)
            for name in ("by", "was")
        )
    )


def standing(repo_root: Path, build_out: Path, home: Path | None = None) -> Standing:
    """Return how the kern values of the build under `build_out` stand against the accepted build's, whose snapshot `home` holds, by default the checkout's own. Whatever keeps it from being known is its `error`, never a raise, since a caller only reports it."""
    root = Path(repo_root)
    held = accepted(Path(home) if home is not None else root / SNAPSHOT_HOME)
    if held.error is not None:
        return Standing(error=held.error)
    if not held.present:
        return Standing(error="this machine has no snapshot of the accepted build")
    try:
        table = Path(build_out) / KERN_TSV
        moved = changes(held.values, pair_values(table.read_text(encoding="utf-8"), str(table)))
        approvals = approved_pairs(root / APPROVED_RELATIVE)
    except (OSError, ValueError) as error:
        return Standing(error=str(error))
    waiting = sum(1 for key, (was, by) in moved.items() if not approves(approvals.get(key), was, by))
    return Standing(changed=len(moved), waiting=waiting)


def standing_text(found: Standing) -> str:
    """Return `found` as a sentence for a terminal, without its period."""
    if found.error is not None:
        return f"The kerning changes were not counted: {found.error}"
    if found.changed == 0:
        return "No kern value differs from the accepted build's"
    changed = f"{found.changed:,} kerning change{'' if found.changed == 1 else 's'}"
    if found.waiting == 0:
        return f"{changed}, {'and it is' if found.changed == 1 else 'all'} approved"
    return f"{changed}, {found.waiting:,} not approved"
