"""Tests of the kern values that differ from the accepted build's and the approvals of them (`engine/review/kern_changes.py`): how a kern table and a snapshot are read, which changes there are and which are approved, and the sentence the checklist and the accept print. `write_accepted` makes a snapshot home the other suites use too."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from engine.review import kern_changes, snapshot

DEFAULT_NAME = "0123456789ab"
THEN = "2026-12-01T00:00:00Z"


def kern_table(values: dict[tuple[str, str], int]) -> str:
    """Return a kern table's text with a row for each facing pair of `values`."""
    rows = []
    for (lead, follow), by in values.items():
        cells = dict.fromkeys(kern_changes.TSV_COLUMNS, "")
        cells |= {"leading_side": lead, "following_side": follow, "by": str(by)}
        rows.append("\t".join(cells[column] for column in kern_changes.TSV_COLUMNS))
    return "\n".join(["# a kern table", "\t".join(kern_changes.TSV_COLUMNS), *rows]) + "\n"


def write_accepted(home: Path, values: dict[tuple[str, str], int], name: str = DEFAULT_NAME) -> Path:
    """Write a snapshot with only what the kern changes read of one under `home`, make it the current one, and return its directory."""
    directory = home / name
    directory.mkdir(parents=True)
    (directory / snapshot.RECORD_NAME).write_text(json.dumps({"taken_at": THEN}))
    (directory / snapshot.KERN_NAME).write_bytes(gzip.compress(kern_table(values).encode()))
    (home / snapshot.CURRENT_NAME).write_text(f"{name}\n")
    return directory


def approval(lead: str, follow: str, was: int, by: int) -> dict:
    return {"lead": lead, "follow": follow, "by": by, "was": was, "time": THEN}


# A gzip file whose compressed stream is damaged inside a sound frame.
_WHOLE = gzip.compress(kern_table({("a", "b"): 1}).encode())
TORN = _WHOLE[:10] + b"\xff" * 8 + _WHOLE[18:]


class TestTheAcceptedBuild:
    def test_the_current_snapshot_s_values_are_read_by_their_sides(self, tmp_path):
        write_accepted(tmp_path, {("a", "b[full]"): -2, ("a", "c"): 0})
        assert kern_changes.accepted(tmp_path) == kern_changes.Accepted(
            present=True, taken_at=THEN, values={"a|b[full]": -2, "a|c": 0}
        )

    def test_a_machine_without_a_snapshot_has_no_accepted_build_and_no_error(self, tmp_path):
        assert kern_changes.accepted(tmp_path / "none") == kern_changes.Accepted(present=False)

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            (snapshot.KERN_NAME, b"not gzip"),
            (snapshot.KERN_NAME, gzip.compress(b"# a comment\nother\tcolumns\n")),
            (snapshot.KERN_NAME, gzip.compress(kern_table({("a", "b"): 1}).encode() + b"short\trow\n")),
            (snapshot.KERN_NAME, TORN),
            (snapshot.KERN_NAME, None),
            (snapshot.RECORD_NAME, b"{"),
        ],
    )
    def test_a_snapshot_that_does_not_read_is_an_error_and_has_no_values(self, tmp_path, name, content):
        path = write_accepted(tmp_path, {("a", "b"): 1}) / name
        path.unlink()
        if content is not None:
            path.write_bytes(content)
        found = kern_changes.accepted(tmp_path)
        assert not found.present and found.values == {}
        assert found.error is not None and "cannot be read" in found.error

    def test_a_current_that_names_nothing_is_an_error(self, tmp_path):
        (tmp_path / snapshot.CURRENT_NAME).write_text("not a name")
        assert "names no snapshot directory" in str(kern_changes.accepted(tmp_path).error)


def test_a_pair_the_accepted_build_lacks_counts_as_0_and_one_only_it_has_is_no_change():
    before = {"a|b": -1, "a|c": 0, "a|gone": -3}
    now = {"a|b": -1, "a|c": -2, "a|new": 1, "a|new too": 0}
    assert kern_changes.changes(before, now) == {"a|c": (0, -2), "a|new": (0, 1)}


class TestTheStanding:
    @staticmethod
    def _tree(tmp_path: Path, approvals: list[dict] | None = None) -> Path:
        """Write an accepted build and a build that differs from it at two pairs, with `approvals`, and return the build's folder."""
        write_accepted(tmp_path / kern_changes.SNAPSHOT_HOME, {("a", "b"): 0, ("a", "c"): -1, ("a", "d"): 2})
        build_out = tmp_path / "build"
        build_out.mkdir()
        (build_out / kern_changes.KERN_TSV).write_text(
            kern_table({("a", "b"): -1, ("a", "c"): 0, ("a", "d"): 2})
        )
        if approvals is not None:
            path = tmp_path / kern_changes.APPROVED_RELATIVE
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"format": kern_changes.APPROVED_FORMAT, "approved": approvals}))
        return build_out

    @pytest.mark.parametrize(
        ("approvals", "waiting", "text"),
        [
            (None, 2, "2 kerning changes, 2 not approved"),
            ([approval("a", "b", 0, -1)], 1, "2 kerning changes, 1 not approved"),
            ([approval("a", "b", 0, -1), approval("a", "c", -1, 0)], 0, "2 kerning changes, all approved"),
            # An approval of another value, or over another accepted one, is spent.
            ([approval("a", "b", 0, -2), approval("a", "c", 0, 0)], 2, "2 kerning changes, 2 not approved"),
        ],
    )
    def test_a_change_waits_until_it_is_approved_as_it_is(self, tmp_path, approvals, waiting, text):
        build_out = self._tree(tmp_path, approvals)
        found = kern_changes.standing(tmp_path, build_out)
        assert found == kern_changes.Standing(changed=2, waiting=waiting)
        assert kern_changes.standing_text(found) == text

    def test_a_build_with_the_accepted_values_has_no_change(self, tmp_path):
        build_out = self._tree(tmp_path)
        (build_out / kern_changes.KERN_TSV).write_text(kern_table({("a", "b"): 0, ("a", "c"): -1}))
        found = kern_changes.standing(tmp_path, build_out)
        assert found == kern_changes.Standing()
        assert kern_changes.standing_text(found) == "No kern value differs from the accepted build's"

    def test_whatever_keeps_the_changes_from_being_counted_is_said(self, tmp_path):
        build_out = self._tree(tmp_path, [{"lead": "a"}])
        assert "not a list of approved kern changes" in str(kern_changes.standing(tmp_path, build_out).error)
        (tmp_path / kern_changes.APPROVED_RELATIVE).unlink()
        (build_out / kern_changes.KERN_TSV).unlink()
        assert kern_changes.standing(tmp_path, build_out).error
        missing = kern_changes.standing(tmp_path, build_out, tmp_path / "none")
        assert kern_changes.standing_text(missing) == (
            "The kerning changes were not counted: this machine has no snapshot of the accepted build"
        )
