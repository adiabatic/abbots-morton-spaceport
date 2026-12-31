"""The tracked pointer to the accepted snapshot (`engine/review-snapshot.json`) as the accept writes it (`engine/sweep-blood/accept_apply.blood`), for the tests that start from one."""

from __future__ import annotations

import json
from pathlib import Path

from engine.review.snapshot import POINTER_FORMAT, Snapshot


def pointer_record(snapshot: Snapshot) -> dict:
    """The pointer's record for `snapshot`: the pointer's format, the snapshot's format, its digest, when it was taken and under which Python."""
    return {
        "format": POINTER_FORMAT,
        "snapshot_format": snapshot.record.get("format"),
        "digest": snapshot.digest,
        "taken_at": snapshot.taken_at,
        "python": snapshot.python,
    }


def write_pointer(snapshot: Snapshot, path: Path) -> dict:
    """Write the pointer naming `snapshot` to `path`, and return its record."""
    record = pointer_record(snapshot)
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record
