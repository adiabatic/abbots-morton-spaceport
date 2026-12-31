"""Tests for `POST /kern/answer`, the route that writes one answer of the kerning feed whole (`engine/review/kern_routes.py`, **An answer**): the values an answer is made on and leaves behind, a write that fails partway, a running pass, a repeated `id`, the undo, and what `GET /kern` says of the answer's values and holds. The trees are engine/test_review_kern_routes.py's, with ·Utter and the ligature ·Day+Utter, which takes ·Utter's records, before ·Tea, and engine/test_kern_glyphs.py's for the marks and their groups."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from engine.fixtures import kern_payloads
from engine.pipeline import kern, minting
from engine.review import kern_routes, kern_writer, store_lock
from engine.test_kern import (
    LIGATURE_FULL,
    NO_FLIPPED,
    NO_LOOP,
    TEA_FULL,
    TEA_HALF,
    UTTER,
    load,
    realized,
    roomy_alphabet,
)
from engine.test_kern_glyphs import CELLS, MarkedTree, with_groups
from engine.test_review_autosave import REPO, free_port
from engine.test_review_kern_routes import REAL_SERVER_CHILD, Tree, block, facing, get, letters, post, reached

ROWS = [
    (LIGATURE_FULL, TEA_FULL, "break"),
    (UTTER, TEA_FULL, "break"),
    (NO_LOOP, TEA_FULL, "break"),
    (NO_FLIPPED, TEA_HALF, "break"),
]
UTTER_TEA = ("qsUtter", "qsTea[full]")
LIGATURE_TEA = ("qsDay_qsUtter", "qsTea[full]")
LOOP_TEA = ("qsNo[loop]", "qsTea[full]")
FLIPPED_TEA = ("qsNo[flipped]", "qsTea[half]")
IT_TEA = ("qsIt", "qsTea[full]")
TOUCHES = [{"lead": LOOP_TEA[0], "follow": LOOP_TEA[1], "reason": "contact", "want": -3, "value": 0}]
GROUPS = """\
    every:  # both marks
      glyphs: [period, quotedblleft]
      kern: []
    one:
      glyphs: [period]
      kern: []
    """


@pytest.fixture(autouse=True)
def minted(monkeypatch):
    """Mint the test's cells the way engine/test_kern.py realizes them, since the handed tables have no decision table to read reachable cells from."""
    monkeypatch.setattr(minting, "reachable_cells", reached)


def pair(names: tuple[str, str], was: int, to: int) -> dict:
    return {"lead": names[0], "follow": names[1], "from": was, "to": to}


def one_set(names: tuple[str, str], by: int | None, scope: str = "facing", **extra) -> dict:
    return {"scope": scope, "lead": names[0], "follow": names[1], "by": by, **extra}


def keep(names: tuple[str, str], by: int, suggested: int) -> dict:
    return {"lead": names[0], "follow": names[1], "by": by, "suggested": suggested}


def answer(name: str, pairs: list[dict], sets: list[dict], kept: list[dict] | None = None) -> dict:
    return {"id": name, "pairs": pairs, "sets": sets, "keep": kept or []}


def four(name: str = "four") -> dict:
    """An answer of four records in four files: three pairs move, and a hold keeps the ligature, which would take ·Utter's value, where it is. It keeps a fourth pair's value too."""
    return answer(
        name,
        [pair(UTTER_TEA, 0, 1), pair(LOOP_TEA, 0, 2), pair(IT_TEA, 0, 1)],
        [
            one_set(UTTER_TEA, 1),
            one_set(LOOP_TEA, 2),
            one_set(IT_TEA, 1),
            one_set(LIGATURE_TEA, 0, hold=True),
        ],
        [keep(FLIPPED_TEA, 0, -1)],
    )


def key(names: tuple[str, str]) -> str:
    return "|".join(names)


def disk(tree) -> dict[str, bytes]:
    """Every file an answer can change, and the journal, by its path."""
    held = [*tree.routes.runes_dir.iterdir(), tree.routes.glyphs_path, tree.routes.feed_path]
    return {str(path): path.read_bytes() for path in [*held, tree.routes.journal.path] if path.exists()}


def sources(tree) -> dict[str, bytes]:
    journal = str(tree.routes.journal.path)
    return {path: body for path, body in disk(tree).items() if path != journal}


def values(tree) -> dict[str, int]:
    """Every facing pair's live value, 0 among them, by its key, from the files on disk alone."""
    fresh = kern_routes.KernRoutes(
        tree.root,
        tree.build_out,
        tables_inputs=lambda: "the-stamp",
        runes_dir=tree.routes.runes_dir,
        glyphs_path=tree.routes.glyphs_path,
    )
    fresh.registry, fresh.schema_dir = tree.routes.registry, tree.routes.schema_dir
    fresh.table = tree.routes.table  # pyright: ignore[reportAttributeAccessIssue]
    before = fresh.context().before
    assert before is not None
    return {key(names): by for names, by in kern_routes._pair_values(before).items()}


def events(tree) -> list[dict]:
    return [json.loads(line) for line in tree.routes.journal.path.read_text().splitlines()]


@pytest.fixture
def tree(tmp_path) -> Tree:
    return Tree(tmp_path, rows=ROWS)


class TestTheWhole:
    def test_an_answer_of_several_files_is_one_event_and_one_undo(self, tree):
        """The answer moves its three pairs and no other of the build's, and its undo gives every file back byte for byte, the ligature nobody chose never moving on the way."""
        files, before = sources(tree), values(tree)
        status, reply = tree.routes.post_answer(four())
        assert (status, reply["status"], reply["id"]) == (200, "applied", "four"), reply
        moved = {name: by for name, by in values(tree).items() if by != before[name]}
        assert moved == {key(UTTER_TEA): 1, key(LOOP_TEA): 2, key(IT_TEA): 1}
        assert [change["hold"] for change in reply["changes"]] == [False, False, False, True]
        assert reply["changes"][3]["after"] == "- {right: {family: qsTea, stance: full}, by: 0}"
        assert len(reply["files"]) == 4 and reply["kept"] == [key(FLIPPED_TEA)]
        assert [entry["suggested"] for entry in reply["values"]["feed"]["kept"]] == [-1]
        assert kern_payloads.check_values_payload(reply["values"]) == []
        (event,) = events(tree)
        assert (event["event"], event["seq"], len(event["blocks"])) == ("applied", reply["seq"], 4)
        status, undone = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, undone["status"], undone["answer"]) == (200, "undone", four()), undone
        after = sources(tree)
        assert json.loads(after.pop(str(tree.routes.feed_path)))["kept"] == []
        assert after == files and values(tree) == before
        assert [one["event"] for one in events(tree)] == ["applied", "undo"]
        assert undone["values"]["live"]["values"] == []

    def test_the_reply_s_values_are_the_ones_the_disk_gives(self, tree):
        reply = tree.routes.post_answer(four())[1]
        shown = {f"{one['lead']}|{one['follow']}": one["by"] for one in reply["values"]["live"]["values"]}
        assert {name: by for name, by in values(tree).items() if by} == {
            name: by for name, by in shown.items() if by
        }

    def test_an_undo_is_refused_whole_when_one_block_changed_since(self, tree):
        reply = tree.routes.post_answer(four())[1]
        rune = tree.routes.runes_dir / "qsIt.yaml"
        rune.write_text(rune.read_text().replace("by: 1}", "by: 3}"))
        held = disk(tree)
        status, undone = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, undone["status"]) == (409, "conflict") and "nothing was changed" in undone["message"]
        assert disk(tree) == held

    def test_an_undo_after_a_later_edit_to_one_of_the_blocks_changes_nothing_until_that_one_is_undone(
        self, tree
    ):
        files = sources(tree)
        seq = tree.routes.post_answer({**four(), "keep": []})[1]["seq"]
        later = facing(tree, IT_TEA, 3)[1]["seq"]
        held = disk(tree)
        status, undone = tree.routes.post_undo({"undoes": seq})
        assert (status, undone["status"]) == (409, "conflict") and disk(tree) == held
        assert tree.routes.post_undo({"undoes": later})[1]["status"] == "undone"
        assert tree.routes.post_undo({"undoes": seq})[1]["status"] == "undone"
        assert sources(tree) == files

    def test_an_answer_that_only_keeps_is_undone_to_the_answer_it_replaced(self, tree):
        first = {"pairs": [keep(LOOP_TEA, 0, -2)], "kept": True}
        entry = tree.routes.post_feed(first)[1]["values"]["feed"]["kept"][0]
        body = answer("keep", [], [], [keep(LOOP_TEA, 0, -1), keep(IT_TEA, 0, 1)])
        status, reply = tree.routes.post_answer(body)
        assert (status, reply["status"], reply["changes"], reply["files"]) == (200, "applied", [], [])
        assert reply["kept"] == [key(IT_TEA), key(LOOP_TEA)]
        assert [one["suggested"] for one in reply["values"]["feed"]["kept"]] == [1, -1]
        status, undone = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, undone["status"]) == (200, "undone"), undone
        assert undone["values"]["feed"]["kept"] == [entry]

    def test_an_undo_is_refused_whole_when_a_kept_answer_changed_since(self, tree):
        seq = tree.routes.post_answer(four())[1]["seq"]
        tree.routes.post_feed({"pairs": [keep(FLIPPED_TEA, 0, 2)], "kept": True})
        held = disk(tree)
        status, undone = tree.routes.post_undo({"undoes": seq})
        assert (status, undone["status"]) == (409, "conflict") and disk(tree) == held

    def test_a_record_the_pairs_would_inherit_goes_and_the_answer_is_journaled_all_the_same(self, tree):
        """A set that restates what stands leaves no record, and one that a wider record of the same answer makes needless goes with it, so the answer changes one block or none; it has a `seq`, and the value is decided."""
        status, reply = tree.routes.post_answer(
            answer("as-it-was", [pair(LOOP_TEA, 0, 0)], [one_set(LOOP_TEA, 0)])
        )
        assert (status, reply["status"], reply["files"]) == (200, "applied", [])
        assert reply["changes"][0]["after"] is None and block(tree) == ""
        assert reply["values"]["decided"]["facing"] == {key(LOOP_TEA): 0}
        pairs = [pair(UTTER_TEA, 0, 1), pair(LIGATURE_TEA, 0, 1)]
        status, reply = tree.routes.post_answer(
            answer("both", pairs, [one_set(UTTER_TEA, 1), one_set(LIGATURE_TEA, 1)])
        )
        assert status == 200, reply
        assert block(tree, "qsUtter") != "" and block(tree, "qsDay_qsUtter") == ""
        assert reply["values"]["decided"]["facing"] == {
            key(LOOP_TEA): 0,
            key(UTTER_TEA): 1,
            key(LIGATURE_TEA): 1,
        }

    def test_a_note_on_a_record_that_goes_is_refused(self, tree):
        body = answer("note", [pair(LOOP_TEA, 0, 0)], [one_set(LOOP_TEA, 0, why="As it was")])
        status, reply = tree.routes.post_answer(body)
        assert status == 422 and "no record to hold the note" in reply["message"]


class TestTheRefusals:
    def test_a_pair_that_would_move_unnamed_refuses_the_answer(self, tree):
        """·Utter's record reaches the ligature that ends in it, whose letters the answer never names."""
        held = disk(tree)
        status, reply = tree.routes.post_answer(
            answer("utter", [pair(UTTER_TEA, 0, 1)], [one_set(UTTER_TEA, 1)])
        )
        assert (status, reply["status"]) == (422, "refused")
        assert reply["pairs"] == [
            {"lead": LIGATURE_TEA[0], "follow": LIGATURE_TEA[1], "reason": "moved", "want": 0, "value": 1}
        ]
        assert "qsDay_qsUtter | qsTea[full] would move too" in reply["message"]
        assert disk(tree) == held

    def test_a_pair_that_would_miss_its_value_refuses_the_answer(self, tree):
        assert facing(tree, LOOP_TEA, 1)[0] == 200
        held = disk(tree)
        status, reply = tree.routes.post_answer(
            answer(
                "letters",
                [pair(LOOP_TEA, 1, 2), pair(FLIPPED_TEA, 0, 2)],
                [one_set(("qsNo", "qsTea"), 2, "letters")],
            )
        )
        assert (status, reply["pairs"]) == (
            422,
            [{"lead": LOOP_TEA[0], "follow": LOOP_TEA[1], "reason": "missed", "want": 2, "value": 1}],
        )
        assert disk(tree) == held

    @pytest.mark.parametrize("part", ["pairs", "keep"])
    def test_a_newer_value_from_another_tab_is_never_overwritten(self, tree, part):
        """Another tab sets the value after the card was drawn: the answer is a conflict that names the pair and the value it has, and nothing changes, its kept values among it."""
        assert facing(tree, LOOP_TEA, 3)[0] == 200
        held = disk(tree)
        body = {
            "pairs": answer("late", [pair(LOOP_TEA, 0, 2)], [one_set(LOOP_TEA, 2)], [keep(IT_TEA, 0, 1)]),
            "keep": answer("late", [pair(IT_TEA, 0, 1)], [one_set(IT_TEA, 1)], [keep(LOOP_TEA, 0, 1)]),
        }[part]
        status, reply = tree.routes.post_answer(body)
        assert (status, reply["status"]) == (409, "conflict")
        assert reply["pairs"] == [
            {"lead": LOOP_TEA[0], "follow": LOOP_TEA[1], "reason": "changed", "want": 0, "value": 3}
        ]
        assert disk(tree) == held

    def test_contact_refuses_the_whole_answer(self, tree):
        held = disk(tree)
        pairs = [pair(IT_TEA, 0, 1), pair(LOOP_TEA, 0, -3)]
        status, reply = tree.routes.post_answer(
            answer("touch", pairs, [one_set(IT_TEA, 1), one_set(LOOP_TEA, -3)])
        )
        assert status == 422 and reply["issues"][0][0] == "E-CONTACT"
        assert reply["pairs"] == TOUCHES
        assert disk(tree) == held

    def test_a_pair_the_build_does_not_have_is_named(self, tree):
        body = answer("none", [pair(("qsNo", "qsTea"), 0, 1)], [one_set(LOOP_TEA, 1)])
        status, reply = tree.routes.post_answer(body)
        assert (status, [one["reason"] for one in reply["pairs"]]) == (422, ["unknown"])

    @pytest.mark.parametrize(
        "change",
        [
            {"id": None},
            {"id": ""},
            {"id": "two words"},
            {"id": "x" * 129},
            {"sets": [], "keep": []},
            {"sets": "no"},
            {"pairs": [{"lead": "qsNo", "follow": "qsTea", "to": 1}]},
            {"pairs": [pair(LOOP_TEA, 0, 1), pair(LOOP_TEA, 0, 2)]},
            {"sets": [one_set(LOOP_TEA, 1), one_set(LOOP_TEA, 2)]},
            {"sets": [one_set(("qsNo", "qsTea"), 1), one_set(("qsNo", "qsTea"), 1, "letters")]},
            {"sets": [one_set(LOOP_TEA, None, hold=True)]},
            {"sets": [one_set(LOOP_TEA, 1, hold="yes")]},
            {"keep": [{"lead": "qsNo", "follow": "qsTea", "by": 1}]},
            {"keep": [keep(LOOP_TEA, 0, 1), keep(LOOP_TEA, 0, 2)]},
        ],
    )
    def test_a_body_that_is_not_an_answer_is_answered_400(self, tree, change):
        held = disk(tree)
        status, reply = tree.routes.post_answer({**four(), **change})
        assert (status, reply["status"]) == (400, "invalid") and "values" in reply
        assert disk(tree) == held

    def test_a_rune_file_saved_while_an_answer_is_checked_keeps_what_was_saved(self, tree, monkeypatch):
        """Even one the answer does not write: the values it was checked over came from that file too."""
        rune = tree.routes.runes_dir / "qsDay.yaml"
        check = tree.routes.check

        def saved_meanwhile(*arguments):
            checked = check(*arguments)
            rune.write_text("# saved in an editor\n" + rune.read_text())
            return checked

        monkeypatch.setattr(tree.routes, "check", saved_meanwhile)
        status, reply = tree.routes.post_answer(four())
        assert (status, reply["status"]) == (409, "conflict") and "try again" in reply["message"]
        assert rune.read_text().startswith("# saved in an editor\n")
        assert not tree.routes.journal.path.exists() and block(tree) == ""


class TestAWriteThatFails:
    @pytest.mark.parametrize("fails", ["second file", "kept answers", "journal"])
    @pytest.mark.parametrize("undoing", [False, True])
    def test_everything_is_put_back(self, tree, monkeypatch, fails, undoing):
        seq = tree.routes.post_answer(four())[1]["seq"] if undoing else None
        held, refused = disk(tree), []
        with monkeypatch.context() as patch:
            if fails == "second file":
                real, written = tree.routes._replace, []

                def replaces(path, text):
                    written.append(path)
                    if len(written) == 2:
                        raise OSError(28, "No space left on device")
                    real(path, text)

                patch.setattr(tree.routes, "_replace", replaces)
            else:
                owner, name = {
                    "kept answers": (tree.routes, "_write_marks"),
                    "journal": (os, "fsync"),
                }[fails]
                real_fsync = os.fsync

                def journal_inode() -> int | None:
                    journal = tree.routes.journal.path
                    return journal.stat().st_ino if journal.exists() else None

                def refuse(*arguments):
                    if owner is os and os.fstat(arguments[0]).st_ino != journal_inode():
                        return real_fsync(*arguments)
                    refused.append(1)
                    raise OSError(28, "No space left on device")

                patch.setattr(owner, name, refuse)
            if undoing:
                status, reply = tree.routes.post_undo({"undoes": seq})
            else:
                status, reply = tree.routes.post_answer(four())
        assert fails == "second file" or refused == [1]
        assert (status, reply["status"]) == (500, "error")
        assert not tree.routes.unfinished_path.exists()
        assert "No space left" in reply["message"] and "everything was put back" in reply["message"]
        after = disk(tree)
        if not undoing:
            assert after.pop(str(tree.routes.journal.path), b"") == b""
        assert after == held
        assert (reply["values"]["feed"]["kept"] == []) != undoing
        if undoing:
            assert tree.routes.post_undo({"undoes": seq})[1]["status"] == "undone"
        else:
            assert tree.routes.post_answer(four())[1]["status"] == "applied"

    def test_a_file_that_cannot_be_put_back_is_named_and_put_back_before_the_next_change(
        self, tree, monkeypatch
    ):
        held = sources(tree)
        real, written = tree.routes._replace, []

        def replaces(path, text):
            written.append(path)
            if len(written) > 1:
                raise OSError(5, "Input/output error")
            real(path, text)

        monkeypatch.setattr(tree.routes, "_replace", replaces)
        status, reply = tree.routes.post_answer(four())
        assert status == 500 and f"{written[0]} could not be put back" in reply["message"]
        assert tree.routes.unfinished_path.exists() and sources(tree) != held
        assert tree.routes.post_delta({"sets": []})[1]["status"] == "refused"
        monkeypatch.setattr(tree.routes, "_replace", real)
        assert tree.routes.post_delta({"sets": []})[1]["status"] == "invalid"
        assert sources(tree) == held and not tree.routes.unfinished_path.exists()

    def test_nothing_is_written_when_the_change_cannot_be_recorded_first(self, tree, monkeypatch):
        held = disk(tree)

        def refuse(*_arguments):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(kern_writer, "replace_text", refuse)
        status, reply = tree.routes.post_answer(four())
        assert status == 500 and "could not be recorded first" in reply["message"]
        assert disk(tree) == held


HELD_SERVER_CHILD = """
import sys, time
from pathlib import Path
from engine import test_review_kern_answer, test_review_kern_routes
from engine.review import kern_routes, kern_writer
test_review_kern_routes.ROWS = test_review_kern_routes.RowDecision.rows = test_review_kern_answer.ROWS
point, marker = int(sys.argv[3]), Path(sys.argv[4])
steps, committing = [], []
def holding(owner, name):
    real = getattr(owner, name)
    def held(*args, **kwargs):
        result = real(*args, **kwargs)
        if committing:
            steps.append(name)
            if len(steps) == point:
                marker.write_text(name)
                time.sleep(600)
        return result
    setattr(owner, name, held)
for owner, name in (
    (kern_routes.KernRoutes, "_record_unfinished"),
    (kern_routes.KernRoutes, "_replace"),
    (kern_routes.KernRoutes, "_write_marks"),
    (kern_writer.Journal, "append"),
):
    holding(owner, name)
commit = kern_routes.KernRoutes._commit
def committed(*args, **kwargs):
    committing.append(1)
    return commit(*args, **kwargs)
kern_routes.KernRoutes._commit = committed
"""
POINTS = ["_record_unfinished", "_replace", "_replace", "_replace", "_replace", "_write_marks", "append"]


ODD_RECORDS = [
    "no JSON",
    "a list",
    "another format",
    "mode 000",
    "a directory",
    "an id that is a list",
    "a path that is a directory",
    "a path with a null byte",
    "a text that is a number",
    "deep nesting",
]


def spoil(record: Path, odd: str, root: Path) -> None:
    """Put an unreadable record, `odd`, at `record`."""
    record.unlink(missing_ok=True)
    if odd == "a directory":
        record.mkdir()
        return
    one = {"path": str(root / "none.yaml"), "before": None, "after": "x"}
    document: dict = {
        "format": kern_routes.UNFINISHED_FORMAT,
        "event": "applied",
        "of": "none",
        "files": [one],
    }
    if odd == "another format":
        document["format"] = "ams-kern-unfinished/2"
    elif odd == "an id that is a list":
        document["of"] = ["none"]
    elif odd == "a path that is a directory":
        one["path"] = str(root)
    elif odd == "a path with a null byte":
        one["path"] = "/none\0.yaml"
    elif odd == "a text that is a number":
        document["files"] = [{**one, "after": 1}]
    texts = {"no JSON": "{", "a list": "[]", "deep nesting": "[" * 200_000}
    record.write_text(texts.get(odd, json.dumps(document)))
    if odd == "mode 000":
        record.chmod(0)


def served(root: Path) -> None:
    """Make the tree a real server runs over: a corpus manifest, a build directory and the test alphabet's runes."""
    corpus = root / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    (corpus / "manifest.json").write_text(
        json.dumps({"generated_at": "2026-11-20T00:00:00Z", "human_unit_ids": []})
    )
    (root / "engine" / "out" / "build").mkdir(parents=True)
    (root / "alphabet").mkdir()
    load(root / "alphabet", alphabet=roomy_alphabet())


class HeldServer:
    """A review server of the test's own over the tree at `root`, which stops for good after the write number `point` of a change, for the test to kill it there."""

    def __init__(self, root: Path, point: int):
        self.port, self.marker = free_port(), root / f"held-{point}"
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                HELD_SERVER_CHILD + REAL_SERVER_CHILD,
                str(root),
                str(self.port),
                str(point),
                str(self.marker),
            ],
            cwd=REPO,
            env={**os.environ, "PYTHONPATH": str(REPO)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def wait(self, ready) -> None:
        deadline = time.monotonic() + 60
        while not ready():
            assert (
                self.process.poll() is None and time.monotonic() < deadline
            ), "the review server is not ready"
            time.sleep(0.05)

    def answers(self) -> bool:
        try:
            return get(self.port, "/kern")[0] == 200
        except OSError:
            return False

    def stop(self) -> None:
        self.process.kill()
        self.process.wait(timeout=30)


class TestAServerThatIsKilled:
    @pytest.mark.parametrize("undoing", [False, True])
    def test_the_next_server_puts_the_change_back_or_finishes_it(self, tmp_path, undoing):
        """Kill a server after each write of a change in turn, each server started over what the one before it left, and look at the files as soon as the next one answers."""
        served(tmp_path)
        kept = tmp_path / "var" / "kern"

        def files() -> dict[str, bytes]:
            held = [*(tmp_path / "alphabet" / "runes").iterdir(), kept / "feed.json"]
            return {path.name: path.read_bytes() for path in held if path.exists()}

        def journaled() -> list[str]:
            journal = kept / "journal.ndjson"
            return [json.loads(line)["event"] for line in journal.read_text().splitlines()]

        original = files()
        route, body, first = "/kern/answer", four(), []
        server = HeldServer(tmp_path, 0 if undoing else 1)
        try:
            server.wait(server.answers)
            if undoing:
                reply = post(server.port, route, body)[1]
                assert reply["status"] == "applied", reply["message"]
                route, body, first = "/kern/undo", {"undoes": 1}, ["applied"]
                server.stop()
                server = HeldServer(tmp_path, 1)
                server.wait(server.answers)
            before = files()
            assert (before == original) != undoing
            for point, name in enumerate(POINTS, start=1):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    sent = pool.submit(post, server.port, route, body)
                    server.wait(server.marker.exists)
                    server.stop()
                    with pytest.raises(OSError):
                        sent.result()
                assert server.marker.read_text() == name and (kept / "unfinished.json").exists()
                assert (files() == before) == (name == "_record_unfinished")
                by_hand = tmp_path / "alphabet" / "runes" / "qsNo.yaml"
                written = by_hand.read_bytes()
                if name == "append":
                    # The change is written, so a file put back by hand since is the author's to keep.
                    by_hand.write_bytes(before["qsNo.yaml"])
                server = HeldServer(tmp_path, point + 1)
                server.wait(server.answers)
                if name == "append":
                    assert by_hand.read_bytes() == before["qsNo.yaml"] != written
                    by_hand.write_bytes(written)
                assert not (kept / "unfinished.json").exists()
                assert not list(kept.glob("*partial"))
                if name != "append":
                    assert files() == before
                    assert not first and not (kept / "journal.ndjson").exists() or journaled() == first
            assert journaled() == [*first, "undo" if undoing else "applied"]
            after = files()
            assert after != before
            if undoing:
                feed = json.loads(after.pop("feed.json"))
                assert after == original and feed["kept"] == []
                assert post(server.port, route, body)[1]["status"] == "nothing"
            else:
                status, reply, _seconds = post(server.port, route, body)
                assert (status, reply["status"], reply["repeated"]) == (200, "applied", True)
                assert post(server.port, "/kern/undo", {"undoes": 1})[1]["status"] == "undone"
        finally:
            server.stop()


class TestAWriteCutShort:
    @pytest.fixture
    def cut(self, tree, monkeypatch):
        """A tree whose answer stopped after its second file, as a killed server leaves it, with the files as they were before it."""
        held = sources(tree)
        with monkeypatch.context() as patch:
            real, written = tree.routes._replace, []

            def replaces(path, text):
                if len(written) == 2:
                    raise KeyboardInterrupt
                written.append(path)
                real(path, text)

            settle = tree.routes._settle_unfinished

            def settles():
                if not written:
                    return settle()
                raise KeyboardInterrupt

            patch.setattr(tree.routes, "_replace", replaces)
            patch.setattr(tree.routes, "_settle_unfinished", settles)
            with pytest.raises(KeyboardInterrupt):
                tree.routes.post_answer(four())
        return tree, held, written

    def posts(self, tree) -> list[tuple[int, dict]]:
        pairs = [{"lead": UTTER_TEA[0], "follow": UTTER_TEA[1]}]
        return [
            tree.routes.post_delta({"sets": [facing(tree, UTTER_TEA, 1)]}),
            tree.routes.post_answer(four("another")),
            tree.routes.post_undo({"undoes": 1}),
            tree.routes.post_feed({"pairs": pairs, "kept": False}),
            tree.routes.post_apart({"pairs": pairs, "apart": True}),
        ]

    @pytest.mark.parametrize("edited", ["written", "unwritten"])
    def test_a_file_edited_by_hand_refuses_every_change_until_the_record_goes(self, cut, edited):
        tree, _held, written = cut
        path = (
            written[0]
            if edited == "written"
            else next(
                Path(one["path"])
                for one in json.loads(tree.routes.unfinished_path.read_text())["files"]
                if Path(one["path"]) not in written
            )
        )
        path.write_text(path.read_text() + "# by hand\n")
        stands, record = disk(tree), tree.routes.unfinished_path.read_bytes()
        for status, reply in self.posts(tree):
            assert (status, reply["status"]) == (409, "refused")
            assert str(path) in reply["message"]
            assert f"delete {tree.routes.unfinished_path}" in reply["message"]
        tree.routes.drain()
        assert disk(tree) == stands and tree.routes.unfinished_path.read_bytes() == record
        tree.routes.unfinished_path.unlink()
        assert tree.routes.post_feed({"pairs": [keep(UTTER_TEA, 0, 1)], "kept": True})[0] == 200

    def test_a_file_given_back_its_text_lets_the_change_be_put_back(self, cut):
        tree, held, written = cut
        text = written[0].read_text()
        written[0].write_text(text + "# by hand\n")
        assert tree.routes.post_answer(four())[0] == 409
        written[0].write_text(text)
        tree.routes.drain()
        assert sources(tree) == held and not tree.routes.unfinished_path.exists()
        assert tree.routes.post_answer(four())[1]["status"] == "applied"

    @pytest.mark.parametrize("odd", ODD_RECORDS)
    def test_a_record_that_cannot_be_read_refuses_every_change(self, cut, odd):
        tree, _held, _written = cut
        spoil(tree.routes.unfinished_path, odd, tree.root)
        stands = disk(tree)
        for status, reply in self.posts(tree):
            assert (status, reply["status"]) == (409, "refused") and "cannot be read" in reply["message"]
            assert f"delete {tree.routes.unfinished_path}" in reply["message"]
        tree.routes.drain()
        assert disk(tree) == stands and os.path.lexists(tree.routes.unfinished_path)

    def test_a_server_starts_over_a_record_that_cannot_be_read(self, tmp_path):
        """One real server for each odd record: it answers `GET /kern`, refuses a change with the record's name, and takes changes again once the record is gone."""
        served(tmp_path)
        record = tmp_path / "var" / "kern" / "unfinished.json"
        record.parent.mkdir(parents=True)
        for odd in ODD_RECORDS:
            spoil(record, odd, tmp_path)
            server = HeldServer(tmp_path, 0)
            try:
                server.wait(server.answers)
                status, reply, _seconds = post(server.port, "/kern/answer", four(odd.replace(" ", "-")))
                assert (status, reply["status"]) == (409, "refused") and str(record) in reply["message"], odd
                if record.is_dir():
                    record.rmdir()
                else:
                    record.unlink()
                assert post(server.port, "/kern/undo", {"undoes": 1})[1]["status"] == "nothing", odd
            finally:
                server.stop()

    @pytest.mark.parametrize("undoing", [False, True])
    def test_a_change_the_journal_has_is_left_as_the_files_stand(self, tree, monkeypatch, undoing):
        """The record outlives the journal's event, and the author then puts one file back and edits another by hand: only the record goes."""
        before = sources(tree)
        if undoing:
            assert tree.routes.post_answer(four())[0] == 200
            before = sources(tree)
        with monkeypatch.context() as patch:
            unlink = Path.unlink

            def unlinks(path, *args, **kwargs):
                if path == tree.routes.unfinished_path:
                    raise OSError(5, "Input/output error")
                unlink(path, *args, **kwargs)

            patch.setattr(Path, "unlink", unlinks)
            status = tree.routes.post_undo({"undoes": 1}) if undoing else tree.routes.post_answer(four())
            assert status[0] == 200
        assert tree.routes.unfinished_path.exists()
        back, edited = [
            path for path, body in sources(tree).items() if path.endswith(".yaml") and before[path] != body
        ][:2]
        Path(back).write_bytes(before[back])
        Path(edited).write_text(Path(edited).read_text() + "# by hand\n")
        stands = disk(tree)
        tree.routes.drain()
        assert disk(tree) == stands and not tree.routes.unfinished_path.exists()

    def test_a_running_pass_is_waited_for(self, cut):
        tree, held, _written = cut
        stands = disk(tree)
        with tree.routes.hold_pass_lock():
            for status, reply in self.posts(tree):
                assert (status, reply["status"]) == (409, "refused") and "try again" in reply["message"]
            tree.routes.drain()
            assert disk(tree) == stands
        tree.routes.drain()
        assert sources(tree) == held

    @pytest.mark.parametrize("whole", [False, True])
    def test_an_event_cut_short_in_the_journal_counts_only_when_it_is_whole(self, tree, whole):
        held = sources(tree)
        assert tree.routes.post_answer(four())[0] == 200
        after, line = sources(tree), tree.routes.journal.path.read_bytes().rstrip(b"\n")
        writes = [
            {
                "path": path,
                "before": held[path].decode() if path in held else None,
                "after": body.decode(),
            }
            for path, body in after.items()
            if held.get(path) != body
        ]
        tree.routes.unfinished_path.write_text(
            json.dumps(
                {"format": kern_routes.UNFINISHED_FORMAT, "event": "applied", "of": "four", "files": writes}
            )
        )
        tree.routes.journal.path.write_bytes(line if whole else line[:-9])
        tree.routes.drain()
        assert sources(tree) == (after if whole else held)
        status, reply = tree.routes.post_answer(four())
        assert (status, reply["status"], reply.get("repeated", False)) == (200, "applied", whole)
        assert tree.routes.journal.summary()["seq"] == 1


class TestARunningPass:
    def test_the_answer_waits_whole_and_is_written_whole(self, tree):
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, reply = tree.routes.post_answer(four())
            assert (status, reply["status"], reply["values"]["feed"]["kept"]) == (202, "pending", [])
            assert reply["values"]["decided"]["facing"] == {}
        tree.routes.drain()
        payload = tree.routes.values_payload()
        assert (payload["journal"]["pending"], payload["journal"]["dropped"]) == (0, [])
        assert payload["decided"]["facing"] == {key(UTTER_TEA): 1, key(LOOP_TEA): 2, key(IT_TEA): 1}
        assert len(payload["feed"]["kept"]) == 1
        assert tree.routes.post_undo({"undoes": reply["seq"]})[1]["status"] == "undone"
        assert not any(values(tree).values())

    def test_a_grid_edit_queued_before_it_stands_and_the_answer_is_dropped_whole(self, tree):
        """The answer was planned on the values before the grid's edit, which is written first: the answer no longer fits, so none of its four records is written, none of its values is kept, and the drop names the pair and gives the answer back."""
        with store_lock.hold_flock(tree.routes.pass_lock):
            assert facing(tree, LOOP_TEA, 3)[0] == 202
            seq = tree.routes.post_answer(four())[1]["seq"]
        tree.routes.drain()
        assert {name: by for name, by in values(tree).items() if by} == {key(LOOP_TEA): 3}
        payload = tree.routes.values_payload()
        assert payload["feed"]["kept"] == [] and payload["decided"]["facing"] == {key(LOOP_TEA): 3}
        (dropped,) = payload["journal"]["dropped"]
        assert (dropped["pending"], dropped["request"]) == (seq, {"kind": "answer", "answer": four()})
        assert dropped["pairs"] == [
            {"lead": LOOP_TEA[0], "follow": LOOP_TEA[1], "reason": "changed", "want": 0, "value": 3}
        ]
        status, reply = tree.routes.post_answer(four())
        assert (status, reply["status"], reply["repeated"]) == (409, "dropped", True)
        assert reply["pairs"] == dropped["pairs"] and reply["message"] == dropped["reason"]

    def test_an_answer_dropped_for_contact_names_the_pairs_that_would_touch(self, tree):
        body = answer(
            "touch", [pair(IT_TEA, 0, 1), pair(LOOP_TEA, 0, -3)], [one_set(IT_TEA, 1), one_set(LOOP_TEA, -3)]
        )
        with store_lock.hold_flock(tree.routes.pass_lock):
            assert tree.routes.post_answer(body)[0] == 202
        tree.routes.drain()
        (dropped,) = tree.routes.values_payload()["journal"]["dropped"]
        assert dropped["pairs"] == TOUCHES and "E-CONTACT" in dropped["reason"]
        assert tree.routes.post_answer(body)[1]["pairs"] == TOUCHES

    def test_a_grid_edit_queued_after_it_is_written_over_it(self, tree):
        with store_lock.hold_flock(tree.routes.pass_lock):
            assert tree.routes.post_answer(four())[0] == 202
            assert facing(tree, LOOP_TEA, 3)[0] == 202
        tree.routes.drain()
        assert values(tree)[key(LOOP_TEA)] == 3 and values(tree)[key(IT_TEA)] == 1
        assert tree.routes.values_payload()["journal"]["dropped"] == []

    def test_an_answer_that_waits_is_cancelled_by_its_undo(self, tree):
        with store_lock.hold_flock(tree.routes.pass_lock):
            seq = tree.routes.post_answer(four())[1]["seq"]
            assert tree.routes.post_undo({"undoes": seq})[1]["status"] == "cancelled"
        tree.routes.drain()
        assert not any(values(tree).values())
        assert tree.routes.post_answer(four())[1]["status"] == "cancelled"

    def test_an_undo_waits_for_the_pass_too(self, tree):
        seq = tree.routes.post_answer(four())[1]["seq"]
        with store_lock.hold_flock(tree.routes.pass_lock):
            assert tree.routes.post_undo({"undoes": seq})[0] == 202
            assert values(tree)[key(LOOP_TEA)] == 2
        tree.routes.drain()
        assert not any(values(tree).values())


class TestARepeatedId:
    def test_an_answer_whose_reply_was_lost_is_written_once(self, tree):
        first = tree.routes.post_answer(four())[1]
        held = disk(tree)
        status, again = tree.routes.post_answer(four())
        assert (status, again["repeated"], again["undone"]) == (200, True, False)
        named = ("status", "seq", "id", "changes", "files", "kept")
        assert [again[name] for name in named] == [first[name] for name in named]
        assert disk(tree) == held
        tree.routes.post_undo({"undoes": first["seq"]})
        held = disk(tree)
        assert tree.routes.post_answer(four())[1]["undone"] is True
        assert disk(tree) == held

    def test_another_server_on_the_same_tree_knows_the_id(self, tree):
        seq = tree.routes.post_answer(four())[1]["seq"]
        tree.routes.journal = kern_writer.Journal(tree.routes.journal.path.parent)
        assert tree.routes.post_answer(four())[1]["seq"] == seq
        assert len(events(tree)) == 1

    @pytest.mark.parametrize("queued", ["while the other writes it", "twice while a pass runs"])
    def test_an_id_two_servers_took_at_once_is_answered_as_written(self, tree, monkeypatch, queued):
        other = kern_routes.KernRoutes(
            tree.root, tree.build_out, tables_inputs=lambda: "the-stamp", runes_dir=tree.routes.runes_dir
        )
        if queued == "while the other writes it":
            record = tree.routes._record_unfinished

            def records(writes, event):
                # The other server took the request before this one's record was there, and finds the lock held.
                assert other._queue({"kind": "answer", "answer": four()}, None, "")[0] == 202
                record(writes, event)

            monkeypatch.setattr(tree.routes, "_record_unfinished", records)
            assert tree.routes.post_answer(four())[0] == 200
        else:
            for one in (tree.routes, other):
                assert one._queue({"kind": "answer", "answer": four()}, None, "")[0] == 202
            tree.routes.drain()
        for routes in (tree.routes, other):
            status, reply = routes.post_answer(four())
            assert (status, reply["status"], reply["repeated"], reply["undone"]) == (
                200,
                "applied",
                True,
                False,
            )
        tree.routes.drain()
        assert [one["event"] for one in events(tree)].count("applied") == 1
        assert tree.routes.values_payload()["journal"]["dropped"] == []
        seq = tree.routes.post_answer(four())[1]["seq"]
        assert tree.routes.post_undo({"undoes": seq})[1]["status"] == "undone"
        assert other.post_answer(four())[1]["undone"] is True

    def test_an_id_another_server_wrote_since_the_journal_was_asked_is_answered_as_written(
        self, tree, monkeypatch
    ):
        assert tree.routes.post_answer(four())[0] == 200
        repeated, asked = tree.routes._repeated, []

        def repeats(one):
            asked.append(1)
            return None if len(asked) == 1 else repeated(one)

        monkeypatch.setattr(tree.routes, "_repeated", repeats)
        status, reply = tree.routes.post_answer(four())
        assert (status, reply["status"], reply["repeated"]) == (200, "applied", True)

    def test_an_answer_that_waits_is_queued_once_and_then_answered_as_written(self, tree):
        with store_lock.hold_flock(tree.routes.pass_lock):
            seq = tree.routes.post_answer(four())[1]["seq"]
            status, again = tree.routes.post_answer(four())
            assert (status, again["status"], again["seq"]) == (202, "pending", seq)
            assert again["values"]["journal"]["pending"] == 1
        tree.routes.drain()
        status, again = tree.routes.post_answer(four())
        assert (status, again["status"], again["repeated"]) == (200, "applied", True)
        assert [one["event"] for one in events(tree)] == ["pending", "applied"]

    def test_the_id_of_another_answer_is_refused(self, tree):
        tree.routes.post_answer(four())
        held = disk(tree)
        status, reply = tree.routes.post_answer(
            answer("four", [pair(LOOP_TEA, 2, 1)], [one_set(LOOP_TEA, 1)])
        )
        assert (status, reply["status"]) == (400, "invalid") and disk(tree) == held

    def test_a_refused_answer_s_id_is_taken_afresh(self, tree):
        seq = facing(tree, LOOP_TEA, 3)[1]["seq"]
        assert tree.routes.post_answer(four())[0] == 409
        tree.routes.post_undo({"undoes": seq})
        assert tree.routes.post_answer(four())[1]["status"] == "applied"


class TestWhatTheAuthorSet:
    def test_a_hold_is_never_decided_and_never_tried(self, tree):
        """A hold on the ligature stays out of `decided` and `tried` while it stands, once the answer is undone, and once another answer drops it."""
        reply = tree.routes.post_answer(four())[1]
        payload = reply["values"]
        assert payload["holds"] == [key(LIGATURE_TEA)]
        assert key(LIGATURE_TEA) not in payload["decided"]["facing"]
        assert payload["tried"] == {"facing": {}, "letters": {}}
        payload = tree.routes.post_undo({"undoes": reply["seq"]})[1]["values"]
        assert (payload["holds"], payload["decided"]) == ([], {"facing": {}, "letters": {}})
        assert payload["tried"] == {
            "facing": {key(UTTER_TEA): [1], key(LOOP_TEA): [2], key(IT_TEA): [1]},
            "letters": {},
        }
        assert tree.routes.post_answer(four("again"))[1]["status"] == "applied"
        payload = tree.routes.post_answer(
            answer("let-go", [pair(LIGATURE_TEA, 0, 1)], [one_set(LIGATURE_TEA, None)])
        )[1]["values"]
        assert payload["holds"] == [] and payload["decided"]["facing"][key(LIGATURE_TEA)] == 1
        assert key(LIGATURE_TEA) not in payload["tried"]["facing"]

    def test_a_value_set_by_hand_and_then_held_there_is_still_decided(self, tree):
        letters(tree, "qsNo", "qsTea", 1)
        body = answer(
            "loop",
            [pair(LOOP_TEA, 1, 2)],
            [one_set(("qsNo", "qsTea"), 2, "letters"), one_set(FLIPPED_TEA, 1, hold=True)],
        )
        status, reply = tree.routes.post_answer(body)
        assert status == 200, reply
        assert reply["values"]["decided"] == {"facing": {key(LOOP_TEA): 2}, "letters": {"qsNo|qsTea": 1}}
        assert reply["values"]["holds"] == []

    def test_a_pair_beside_the_answer_s_is_not_decided_by_its_letters_record(self, tree):
        """The two letters' record moves one pair of theirs, and a hold keeps the other: only the first is the author's."""
        body = answer(
            "loop",
            [pair(LOOP_TEA, 0, 2)],
            [one_set(("qsNo", "qsTea"), 2, "letters"), one_set(FLIPPED_TEA, 0, hold=True)],
        )
        payload = tree.routes.post_answer(body)[1]["values"]
        assert payload["decided"] == {"facing": {key(LOOP_TEA): 2}, "letters": {}}
        assert payload["holds"] == [key(FLIPPED_TEA)]
        payload = facing(tree, FLIPPED_TEA, 1)[1]["values"]
        assert payload["holds"] == [] and payload["decided"]["facing"][key(FLIPPED_TEA)] == 1
        assert payload["tried"] == {"facing": {}, "letters": {}}

    def test_tried_lists_each_scope_s_other_values_oldest_first_the_undone_ones_too(self, tree):
        for by in (1, 2, 1, 3):
            facing(tree, LOOP_TEA, by)
        seq = facing(tree, LOOP_TEA, 4)[1]["seq"]
        payload = tree.routes.post_undo({"undoes": seq})[1]["values"]
        assert payload["decided"]["facing"] == {key(LOOP_TEA): 3}
        assert payload["tried"] == {"facing": {key(LOOP_TEA): [1, 2, 4]}, "letters": {}}
        letters(tree, "qsNo", "qsTea", 1)
        payload = letters(tree, "qsNo", "qsTea", None)[1]["values"]
        assert payload["decided"]["letters"] == {} and payload["tried"]["letters"] == {"qsNo|qsTea": [1]}
        assert kern_payloads.check_values_payload(payload) == []

    def test_a_journal_from_before_answers_reads_as_it_did(self, tmp_path):
        def grid(seq: int, by: int, **fields) -> dict:
            sets = [{**one_set(LOOP_TEA, by), "base": "0" * 64}]
            return {"seq": seq, "event": "applied", "delta": {"sets": sets}, **fields}

        path = tmp_path / "journal.ndjson"
        lines = [grid(1, 1), grid(2, 2, pending=9, marked=[]), {"seq": 3, "event": "undo", "undoes": 2}]
        broken = [{"seq": 4 + at, "event": "applied", "answer": one} for at, one in enumerate(({}, None, 3))]
        path.write_text("".join(json.dumps(line) + "\n" for line in [*lines, *broken]))
        decisions = kern_routes.Decisions(path)
        assert decisions.payload() == {"facing": {key(LOOP_TEA): 1}, "letters": {}}
        assert decisions.tried() == {"facing": {key(LOOP_TEA): [2]}, "letters": {}}
        assert decisions.holds() == []
        journal = kern_writer.Journal(tmp_path)
        assert journal.answer("any") is None and journal.summary()["seq"] == 6


class TestTheMarks:
    """Answers over marks, whose own lists and whose groups' lists lie in one file."""

    @pytest.fixture
    def marked(self, tmp_path, monkeypatch) -> MarkedTree:
        monkeypatch.setattr(minting, "reachable_cells", lambda spec, _built: list(CELLS))
        return MarkedTree(tmp_path, punctuation=with_groups(GROUPS))

    def test_a_group_s_record_and_a_mark_s_hold_go_into_one_file_together(self, marked):
        files = sources(marked)
        body = answer(
            "marks",
            [pair(("period", "qsTea"), 0, 1), pair(("qsNo", "period"), 0, 1)],
            [
                one_set(("every", "qsTea"), 1, "group"),
                one_set(("quotedblleft", "qsTea"), 0, hold=True),
                one_set(("qsNo", "period"), 1, "letters"),
            ],
        )
        status, reply = marked.routes.post_answer(body)
        assert (status, reply["status"], len(reply["files"])) == (200, "applied", 2), reply
        text = marked.glyphs_path.read_text()
        assert "- {right: {family: qsTea}, by: 1}" in kern_writer.locate_group(text, "every", "f").block
        assert (
            "- {right: {family: qsTea}, by: 0}" in kern_writer.locate_glyph(text, "quotedblleft", "f").block
        )
        assert reply["values"]["decided"] == {"facing": {"period|qsTea": 1, "qsNo|period": 1}, "letters": {}}
        assert reply["values"]["holds"] == ["quotedblleft|qsTea"]
        payload = marked.routes.post_undo({"undoes": reply["seq"]})[1]["values"]
        assert sources(marked) == files
        assert payload["tried"]["facing"] == {"period|qsTea": [1], "qsNo|period": [1]}

    def test_a_group_s_set_counts_as_tried_for_each_pair_it_reached(self, marked):
        both = [pair((mark, "qsTea"), 0, 1) for mark in ("period", "quotedblleft")]
        marked.routes.post_answer(answer("one", both, [one_set(("every", "qsTea"), 1, "group")]))
        reply = marked.set("every", "qsTea", 2, "group")[1]
        assert reply["values"]["decided"]["facing"] == {"period|qsTea": 2, "quotedblleft|qsTea": 2}
        assert reply["values"]["tried"]["facing"] == {"period|qsTea": [1], "quotedblleft|qsTea": [1]}

    def test_an_answer_that_leaves_the_other_mark_unnamed_is_refused(self, marked):
        body = answer("alone", [pair(("period", "qsTea"), 0, 1)], [one_set(("every", "qsTea"), 1, "group")])
        status, reply = marked.routes.post_answer(body)
        assert (status, [(one["lead"], one["reason"]) for one in reply["pairs"]]) == (
            422,
            [("quotedblleft", "moved")],
        )


def test_the_records_an_answer_does_not_need_go_and_the_ones_it_needs_stay(tree, monkeypatch):
    """The records are taken out together and put back by what moves without them, so the resolutions do not grow with the sets."""
    resolved: list[int] = []
    real = kern.resolve
    monkeypatch.setattr(
        kern, "resolve", lambda *args, **options: resolved.append(1) or real(*args, **options)
    )
    tree.routes.values_payload()
    resolved.clear()
    assert tree.routes.post_answer(four())[0] == 200
    assert len(resolved) <= 4


def test_an_answer_on_a_real_server_is_written_once_however_often_it_is_sent(tmp_path):
    """Four requests with one `id` at once, on a server of the test's own over a copy of the test alphabet's runes, write one answer; the undo gives the file back."""
    served(tmp_path)
    rune = tmp_path / "alphabet" / "runes" / "qsNo.yaml"
    original = rune.read_bytes()
    port = free_port()
    server = subprocess.Popen(
        [sys.executable, "-c", REAL_SERVER_CHILD, str(tmp_path), str(port)],
        cwd=REPO,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if get(port, "/kern")[0] == 200:
                    break
            except OSError:
                pass
            assert server.poll() is None and time.monotonic() < deadline, "the review server did not start"
            time.sleep(0.1)
        body = answer("a-1", [pair(LOOP_TEA, 0, 1)], [one_set(LOOP_TEA, 1)], [keep(FLIPPED_TEA, 0, 1)])
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _at: post(port, "/kern/answer", body), range(4)))
        assert {(status, reply["status"], reply["seq"]) for status, reply, _seconds in replies} == {
            (200, "applied", 1)
        }
        assert sum("repeated" not in reply for _status, reply, _seconds in replies) == 1
        payload = json.loads(get(port, "/kern")[2])
        assert payload["journal"]["seq"] == 1 and len(payload["feed"]["kept"]) == 1
        status, reply, _seconds = post(port, "/kern/undo", {"undoes": 1})
        assert (status, reply["status"], rune.read_bytes()) == (200, "undone", original)
        assert reply["values"]["feed"]["kept"] == []
    finally:
        server.send_signal(signal.SIGTERM)
        server.wait(timeout=30)
