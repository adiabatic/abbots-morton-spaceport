"""Tests for the review server's kerning routes, `engine/review/kern_routes.py`: `GET /kern`'s answer over a small checkout of the kern tests' alphabet (`engine/fixtures/kern_tree.py`) whose table holds the join rows a test names, the `kern:` block each rune file reports, the shape `check_values_payload` holds the answer and the app's fixture to, that answering runs the program a build left (`ams kern-check`) and builds nothing, and both routes on a real server (`engine/test_review_autosave.py`'s harness) on a port of its own, over a tree under `tmp_path`."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

from engine.fixtures import kern_payloads, kern_tree
from engine.review import kern_changes, kern_routes, store_lock
from engine.test_review_autosave import REPO, free_port, start_server
from engine.test_review_kern_changes import write_accepted
from engine.tools import ams_program

FIXTURES = Path(__file__).resolve().parent / "review" / "fixtures"
FLIPPED_HALF = [{"stance": "flipped", "right": {"family": "qsTea", "stance": "half"}, "by": -1}]
ROWS = [(kern_tree.NO_LOOP, kern_tree.TEA_FULL, "break"), (kern_tree.NO_FLIPPED, kern_tree.TEA_HALF, "break")]
REAL_BINARY = ams_program.BINARY


def write_runes(runes_dir: Path, kerns: dict | None = None, alphabet: dict | None = None) -> None:
    """Write each rune file of `alphabet`, the one with room after ·No by default (`kern_tree.roomy_alphabet`), with each named rune's `kern:` block set to the records `kerns` gives it, the whole file as PyYAML writes it, so a block is not in the editor's form until the editor writes it."""
    runes_dir.mkdir(parents=True, exist_ok=True)
    for name, document in (alphabet or kern_tree.roomy_alphabet()).items():
        records = (kerns or {}).get(name)
        body = {**document, "kern": records} if records else document
        (runes_dir / f"{name}.yaml").write_text(yaml.safe_dump(body, sort_keys=False))


class Tree:
    """A checkout under `tmp_path` of the kern tests' alphabet with room after ·No (`kern_tree.roomy_alphabet`), with `kerns`, whose build's table holds the join rows `rows` gives (`ROWS` by default) under the default configuration, or those `tables` gives under each configuration it names, and the routes over it. The routes' journal and pass lock lie under the tree's `var/`."""

    def __init__(
        self,
        tmp_path: Path,
        kerns: dict | None = None,
        rows: list | None = None,
        alphabet: dict | None = None,
        registry: str = kern_tree.REGISTRY,
        tables: dict | None = None,
    ) -> None:
        self.root = tmp_path
        self.alphabet = alphabet or kern_tree.roomy_alphabet()
        kern_tree.write_tree(
            tmp_path, tables or {"default": rows or ROWS}, written=self.alphabet, registry=registry
        )
        self.runes_dir = tmp_path / kern_routes.RUNES
        self.registry = tmp_path / "glyph_data" / "script.yaml"
        self.allow_path = tmp_path / "engine" / "contact-allow.yaml"
        write_runes(self.runes_dir, kerns, self.alphabet)
        self.build_out = tmp_path / kern_tree.BUILD
        self.routes = kern_routes.KernRoutes(
            tmp_path, self.build_out, tables_inputs=lambda: kern_tree.TREE_STAMP
        )

    def rewrite(self, kerns: dict | None = None) -> None:
        """Write the rune files again, with `kerns`."""
        write_runes(self.runes_dir, kerns, self.alphabet)

    def classes(self, values: list) -> None:
        (self.build_out / kern_routes.KERN_CLASSES_JSON).write_text(
            json.dumps(
                {"format": kern_routes.KERN_CLASSES_FORMAT, "leading": {}, "following": {}, "values": values}
            )
        )


@pytest.fixture
def no_kernel(monkeypatch):
    """Fail the test if anything builds the program while the routes answer. The routes run the program a build left (`ams kern-check`), so it is built first, as a build would have left it."""
    ams_program.ensure_built()

    def refuse(*_args, **_kwargs):
        raise AssertionError("the kern routes built the program")

    monkeypatch.setattr(ams_program, "build_binary", refuse)


def stand_in(directory: Path, body: str) -> Path:
    """Write a stand-in for the program under `directory`, a Python script whose `body` runs with `real`, the path of the program a build left, `arguments` and `request`, the text of its standard input, and return its path, for a test to put at `ams_program.BINARY`. A body that calls `run()` gets the real program's exit status, standard output and standard error over the same arguments and request."""
    path = directory / "stand-in-ams"
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, subprocess, sys\n"
        f"real = {str(REAL_BINARY)!r}\n"
        "arguments = sys.argv[1:]\n"
        "request = sys.stdin.read()\n"
        "def run(text=None):\n"
        "    return subprocess.run([real, *arguments], input=(request if text is None else text).encode(), capture_output=True)\n"
        + body
    )
    path.chmod(0o755)
    return path


def stand_in_answers(directory: Path, change: str) -> Path:
    """A stand-in (`stand_in`) that runs the real program and changes the answer of a round of `ams kern-check`, `answer`, a dict, by `change`, Python statements, before writing it, and passes every other command's through."""
    return stand_in(
        directory,
        "ran = run()\n"
        "if arguments[:1] != ['kern-check'] or ran.returncode != 0:\n"
        "    sys.stdout.buffer.write(ran.stdout)\n"
        "    sys.stderr.buffer.write(ran.stderr)\n"
        "    sys.exit(ran.returncode)\n"
        "answer = json.loads(ran.stdout)\n" + change + "\nsys.stdout.write(json.dumps(answer) + '\\n')\n",
    )


class TestTheBlocks:
    def test_a_block_runs_from_its_kern_line_to_the_end_of_the_file(self):
        assert kern_routes.kern_block_text(
            "rune: qsNo\npolicy: {}\nkern:\n- {right: {family: qsTea}, by: -1}\n"
        ) == ("kern:\n- {right: {family: qsTea}, by: -1}\n")
        assert kern_routes.kern_block_text("rune: qsNo\n  kern: nested\n") == ""

    def test_each_rune_reports_its_block_its_digest_and_its_records(self, tmp_path):
        tree = Tree(tmp_path, {"qsNo": FLIPPED_HALF})
        context = tree.routes.context()
        blocks = kern_routes.rune_blocks(context.base, tmp_path)
        assert set(blocks) == set(context.spec["runes"])
        no = blocks["qsNo"]
        assert (
            no["text"].startswith("kern:\n")
            and no["sha256"] == hashlib.sha256(no["text"].encode()).hexdigest()
        )
        assert no["records"] == [
            {
                "path": "kern[0]",
                "by": -1,
                "text": "{stance: flipped, right: {family: qsTea, stance: half}, by: -1}",
                "why": None,
                "line": None,
                "sides": ["qsNo[flipped]", "qsTea[half]"],
                "narrow": True,
            }
        ]
        assert "one flow-style record per line" in no["refusal"]
        assert blocks["qsTea"] == {
            "file": "glyph_data/runes/qsTea.yaml",
            "sha256": hashlib.sha256(b"").hexdigest(),
            "text": "",
            "refusal": None,
            "records": [],
        }


class TestTheValues:
    def test_the_answer_holds_the_live_values_with_their_deciders_the_built_ones_and_the_staleness(
        self, tmp_path, no_kernel
    ):
        tree = Tree(tmp_path, {"qsNo": FLIPPED_HALF})
        tree.classes([["qsNo[loop]", "qsTea[full]", -1], ["qsNo[flipped]", "qsTea[half]", 0]])
        payload = tree.routes.values_payload()
        assert kern_payloads.check_values_payload(payload) == []
        assert payload["live"]["error"] is None
        (value,) = payload["live"]["values"]
        assert (value["lead"], value["follow"], value["by"]) == ("qsNo[flipped]", "qsTea[half]", -1)
        assert value["deciders"] == [
            {"file": "glyph_data/runes/qsNo.yaml", "path": "kern[0]", "inherited": False}
        ]
        assert payload["built"] == {"present": True, "values": [["qsNo[loop]", "qsTea[full]", -1]]}
        assert payload["tables"] == {"inputs": kern_tree.TREE_STAMP, "current": True}
        assert payload["inventory"] == {
            "present": False,
            "stamp": None,
            "tables_current": None,
            "manual_current": None,
        }
        assert payload["pass"] is None
        assert payload["runes"]["qsNo"]["records"][0]["path"] == "kern[0]"

    def test_a_kern_error_is_reported_with_its_issues(self, tmp_path, no_kernel):
        tree = Tree(tmp_path, {"qsIt": [{"right": {"family": "qsDay_qsUtter"}, "by": -1}]})
        payload = tree.routes.values_payload()
        assert payload["live"]["values"] == []
        assert [code for code, _message in payload["live"]["error"]["issues"]] == ["E-KERN-UNMATCHED"]
        assert kern_payloads.check_values_payload(payload) == []

    def test_the_inventory_s_stamp_is_checked_against_the_tables_the_manual_pages_and_the_glyph_name_map(
        self, tmp_path, no_kernel
    ):
        """`manual_current` holds the stamp's `manual` half, the digest of the Manual pages and the glyph-name map (the program's `manual`), to the files on disk, so an edit to either reads as stale; `tables_current` holds its tables' stamp to the sources'."""
        tree = Tree(tmp_path)
        glyph_names = tmp_path / "postscript_glyph_names.yaml"

        def current() -> dict:
            return {
                "tables": kern_tree.TREE_STAMP,
                "manual": tree.routes.ask(kern_routes.kern_request())["manual"],
            }

        stamp = current()
        path = tree.build_out / kern_routes.KERN_INVENTORY_JSON
        path.write_text(json.dumps({"format": "ams-kern-inventory/1", "stamp": stamp}))
        assert tree.routes.values_payload()["inventory"] == {
            "present": True,
            "stamp": stamp,
            "tables_current": True,
            "manual_current": True,
        }
        glyph_names.write_text("period: 0x2E\n")
        inventory = tree.routes.values_payload()["inventory"]
        assert (inventory["tables_current"], inventory["manual_current"]) == (True, False)
        stamp = current()
        path.write_text(json.dumps({"format": "ams-kern-inventory/1", "stamp": stamp}))
        assert tree.routes.values_payload()["inventory"]["manual_current"] is True
        (tmp_path / "site").mkdir()
        (tmp_path / "site" / "the-manual.html").write_text("")
        path.write_text(json.dumps({"format": "ams-kern-inventory/1", "stamp": {**stamp, "tables": "older"}}))
        inventory = tree.routes.values_payload()["inventory"]
        assert (inventory["tables_current"], inventory["manual_current"]) == (False, False)
        assert tree.routes.inventory_bytes() == path.read_bytes()

    def test_a_missing_kernel_binary_is_the_live_values_error_and_builds_nothing(
        self, tmp_path, no_kernel, monkeypatch
    ):
        """The routes run the binary a build left and build none, so with no binary the live values of a loaded spec are the error that names it, and the fixture sees no build."""
        tree = Tree(tmp_path, {"qsNo": FLIPPED_HALF})
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "no-such-program")
        live = tree.routes.live()
        assert live["values"] == []
        message = live["error"]["message"]
        assert "StaleError" in message and "no-such-program" in message, message

    def test_a_running_pass_is_named_by_its_pid(self, tmp_path, no_kernel):
        tree = Tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock) as handle:
            os.pwrite(handle, b"4242\n", 0)
            assert tree.routes.values_payload()["pass"] == {"pid": "4242"}
        assert tree.routes.values_payload()["pass"] is None

    def test_the_answer_is_kept_until_a_rune_file_moves(self, tmp_path, no_kernel, monkeypatch):
        tree = Tree(tmp_path, {"qsNo": FLIPPED_HALF})
        resolved: list = []
        real = tree.routes.ask
        monkeypatch.setattr(
            tree.routes, "ask", lambda *args, **options: resolved.append(1) or real(*args, **options)
        )
        tree.routes.values_payload()
        tree.routes.values_payload()
        assert resolved == [1]
        rune = tree.runes_dir / "qsNo.yaml"
        rune.write_text(rune.read_text().replace("by: -1", "by: -2"))
        os.utime(rune, ns=(rune.stat().st_atime_ns, rune.stat().st_mtime_ns + 1_000_000))
        assert tree.routes.values_payload()["live"]["values"][0]["by"] == -2
        assert resolved == [1, 1]


class TestTheShape:
    def test_the_app_fixture_is_an_answer(self):
        assert (
            kern_payloads.check_values_payload(
                json.loads((FIXTURES / "kern-values.json").read_text(encoding="utf-8"))
            )
            == []
        )

    @pytest.mark.parametrize(
        "broken",
        [
            {"format": "other"},
            {"live": {"values": [{"lead": "a"}], "error": None}},
            {"runes": {"qsNo": {"file": "f", "sha256": "0", "text": "kern:\n", "records": []}}},
            {"inventory": {"present": True, "stamp": None}},
            {"decided": None},
            {"decided": {"facing": {}}},
            {"decided": {"facing": {"qsNo|qsTea": None}, "letters": {}}},
            {"feed": None},
            {"feed": {"kept": [{"lead": "qsNo", "follow": "qsTea", "by": 0}], "stale": [], "error": None}},
            {"feed": {"kept": [], "stale": [1], "error": None}},
            {"feed": {"kept": [], "stale": [], "error": 1}},
            {"accepted": None},
            {"accepted": {"present": 1, "taken_at": None, "values": [], "error": None}},
            {"accepted": {"present": True, "taken_at": None, "values": [["qsNo", "qsTea"]], "error": None}},
            {"accepted": {"present": True, "taken_at": None, "values": [["a", "b", True]], "error": None}},
            {"approved": None},
            {
                "approved": {
                    "pairs": [{"lead": "qsNo", "follow": "qsTea", "by": 0}],
                    "stale": [],
                    "error": None,
                }
            },
            {"approved": {"pairs": [], "stale": [], "error": 1}},
        ],
    )
    def test_a_broken_answer_is_named(self, broken):
        payload = {**json.loads((FIXTURES / "kern-values.json").read_text(encoding="utf-8")), **broken}
        assert kern_payloads.check_values_payload(payload)


def get(port: int, path: str) -> tuple[int, dict, bytes]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=60) as reply:
            return reply.status, dict(reply.headers), reply.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def test_both_routes_answer_on_a_real_server_with_no_store(tmp_path):
    """A server over a tree with a corpus but no tables answers `GET /kern/inventory` with the inventory's bytes, a 404 once it is gone, and `GET /kern` with an answer whose live part says the tables cannot be read, each with `Cache-Control: no-store`."""
    corpus = tmp_path / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    (corpus / "manifest.json").write_text(
        json.dumps({"generated_at": "2026-11-20T00:00:00Z", "human_unit_ids": []})
    )
    build_out = tmp_path / "engine" / "out" / "build"
    build_out.mkdir(parents=True)
    inventory = (FIXTURES / "kern-inventory.json").read_bytes()
    (build_out / kern_routes.KERN_INVENTORY_JSON).write_bytes(inventory)
    server, port = start_server(tmp_path)
    try:
        status, headers, body = get(port, "/kern/inventory")
        assert (status, headers.get("Cache-Control"), body) == (200, "no-store", inventory)
        status, headers, body = get(port, "/kern")
        payload = json.loads(body)
        assert (status, headers.get("Cache-Control")) == (200, "no-store")
        assert kern_payloads.check_values_payload(payload) == []
        assert (
            "cannot be read" in payload["live"]["error"]["message"]
            or "do not load" in payload["live"]["error"]["message"]
        )
        assert payload["inventory"]["present"] is True
        (build_out / kern_routes.KERN_INVENTORY_JSON).unlink()
        status, headers, body = get(port, "/kern/inventory")
        assert (status, headers.get("Cache-Control")) == (404, "no-store")
        assert "build" in json.loads(body)["error"]
    finally:
        server.send_signal(signal.SIGTERM)
        server.wait(timeout=30)


class TestTheTable:
    """The editor reads the build's one table, `every-set`, and resolves the records over it as the build does."""

    def test_the_editor_resolves_over_the_table_and_refuses_one_without_its_join_table(self, tmp_path):
        """The editor resolves the pairs the table's join rows reach; a build directory without the join table is refused by the table's name, never read as if it had no pairs, and read once the file is there."""
        tree = Tree(tmp_path, {"qsNo": FLIPPED_HALF})
        joins = tree.build_out / f"joins-{kern_routes.TABLE}.tsv"
        live = tree.routes.live()
        assert live["error"] is None and live["values"]
        kept = joins.read_bytes()
        waiting = Tree(tmp_path / "waiting", {"qsNo": FLIPPED_HALF})
        (waiting.build_out / joins.name).unlink()
        refused = waiting.routes.live()
        assert (
            "cannot be read" in refused["error"]["message"]
            and kern_routes.TABLE in refused["error"]["message"]
        )
        (waiting.build_out / joins.name).write_bytes(kept)
        assert waiting.routes.live() == live

    def test_the_editor_resolves_over_a_join_row_no_configuration_names(self, tmp_path):
        """A join row reached only under a combination of sets that no configuration names is in the table, and a record that reaches it kerns it."""
        half = [{"right": {"family": "qsTea", "stance": "half"}, "by": -1}]
        tree = Tree(
            tmp_path,
            {"qsNo": half},
            tables={"default": ROWS, "ss03+ss04": [(kern_tree.NO_LOOP, kern_tree.TEA_HALF, "break")]},
        )
        assert {(value["lead"], value["follow"], value["by"]) for value in tree.routes.live()["values"]} == {
            ("qsNo[flipped]", "qsTea[half]", -1),
            ("qsNo[loop]", "qsTea[half]", -1),
        }


class TestFailures:
    def test_an_exception_while_answering_comes_back_as_the_error_answer(self, tmp_path, no_kernel):
        tree = Tree(tmp_path)

        def broken():
            raise RuntimeError("the disk went away")

        tree.routes.live = broken  # pyright: ignore[reportAttributeAccessIssue]
        payload = tree.routes.values_payload()
        assert kern_payloads.check_values_payload(payload) == []
        assert "RuntimeError: the disk went away" in payload["live"]["error"]["message"]

    def test_a_spec_that_does_not_load_is_not_loaded_again_until_a_file_moves(
        self, tmp_path, no_kernel, monkeypatch
    ):
        """A rune file the loader refuses gives an error answer, and the next polls answer from that, asking the program nothing until a file moves."""
        tree = Tree(tmp_path)
        (tree.runes_dir / "qsNo.yaml").write_text("rune: qsNo\n")
        calls: list = []
        real = tree.routes.ask
        monkeypatch.setattr(
            tree.routes, "ask", lambda *args, **options: calls.append(1) or real(*args, **options)
        )
        first = tree.routes.values_payload()
        second = tree.routes.values_payload()
        assert calls == [1]
        assert "do not load (SpecError" in first["live"]["error"]["message"] and second == first
        assert kern_payloads.check_values_payload(first) == []


LOOP_FULL = ("qsNo[loop]", "qsTea[full]")
FLIPPED_HALF_PAIR = ("qsNo[flipped]", "qsTea[half]")


def base_of(tree: Tree, rune: str = "qsNo") -> str:
    return kern_routes.kern_writer.block_sha(
        kern_routes.kern_block_text(kern_routes.kern_writer.read_text(tree.runes_dir / f"{rune}.yaml"))
    )


def facing(tree: Tree, pair: tuple[str, str], by: int | None, **extra) -> tuple[int, dict]:
    return tree.routes.post_delta(
        {
            "sets": [
                {
                    "scope": "facing",
                    "lead": pair[0],
                    "follow": pair[1],
                    "by": by,
                    "base": base_of(tree, pair[0].split("[")[0]),
                    **extra,
                }
            ]
        }
    )


def letters(tree: Tree, lead: str, follow: str, by: int | None, **extra) -> tuple[int, dict]:
    return tree.routes.post_delta(
        {
            "sets": [
                {
                    "scope": "letters",
                    "lead": lead,
                    "follow": follow,
                    "by": by,
                    "base": base_of(tree, lead),
                    **extra,
                }
            ]
        }
    )


def block(tree: Tree, rune: str = "qsNo") -> str:
    return kern_routes.kern_block_text(kern_routes.kern_writer.read_text(tree.runes_dir / f"{rune}.yaml"))


def live(reply: dict) -> dict[tuple[str, str], int]:
    return {(value["lead"], value["follow"]): value["by"] for value in reply["values"]["live"]["values"]}


def over_utter() -> tuple[dict, list]:
    """Return the alphabet and the join rows where half ·Tea joins ·Utter at the x-height and ·Utter reaches back under it toward ·No, so ·Tea's `kern_apart` shape over ·Utter is kerned by itself."""
    alphabet = kern_tree.roomy_alphabet()
    alphabet["qsUtter"]["stances"]["sole"]["surface"]["entries"]["x-height"] = {"x": 2}
    alphabet["qsTea"]["policy"] = {
        "kern_apart": [
            {
                "stance": "half",
                "exit": "x-height",
                "when": {"right": {"family": "qsUtter"}},
            },
        ]
    }
    over = kern_tree.cell("qsTea", "half", None, "x-height", "ex-bind-over-next")
    rows = [
        (kern_tree.NO_LOOP, kern_tree.TEA_HALF, "break"),
        (kern_tree.NO_LOOP, over, "break"),
        (over, kern_tree.cell("qsUtter", "sole", "x-height"), "x-height"),
    ]
    return alphabet, rows


@pytest.mark.usefixtures("no_kernel")
class TestTheWrites:
    def test_an_edit_with_no_program_is_refused_and_writes_nothing(self, tmp_path, monkeypatch):
        """The routes run the binary a build left and build none, so with no binary an edit cannot be checked: the reply is a refusal naming the binary, the rune file keeps its bytes, and the fixture sees no build."""
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        before = rune.read_bytes()
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "no-such-program")
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (422, "refused")
        assert "StaleError" in reply["message"] and "no-such-program" in reply["message"]
        assert rune.read_bytes() == before

    def test_an_edit_writes_its_scope_s_record_journals_it_and_answers_with_the_new_values(self, tmp_path):
        tree = Tree(tmp_path)
        before = (tree.runes_dir / "qsNo.yaml").read_text()
        (tree.runes_dir / "qsNo.yaml").chmod(0o640)
        listing = sorted(path.name for path in tree.runes_dir.iterdir())
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (200, "applied")
        assert sorted(path.name for path in tree.runes_dir.iterdir()) == listing
        assert (tree.runes_dir / "qsNo.yaml").stat().st_mode & 0o777 == 0o640
        assert sorted(path.name for path in tree.routes.journal.path.parent.iterdir()) == [
            "journal.lock",
            "journal.ndjson",
        ]
        assert block(tree) == "kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: -1}\n"
        assert (tree.runes_dir / "qsNo.yaml").read_text() == before + block(tree)
        assert live(reply)[LOOP_FULL] == -1
        assert reply["changes"] == [
            {
                "scope": "qsNo[loop] | qsTea[full]",
                "before": None,
                "after": "- {stance: loop, right: {family: qsTea, stance: full}, by: -1}",
            }
        ]
        assert kern_payloads.check_values_payload(reply["values"]) == []
        (event,) = [json.loads(line) for line in tree.routes.journal.path.read_text().splitlines()]
        assert event["event"] == "applied" and event["seq"] == reply["seq"]
        assert (event["before"], event["after"]) == ("", block(tree))
        assert event["after_sha256"] == hashlib.sha256(block(tree).encode()).hexdigest()
        assert event["delta"]["sets"][0]["by"] == -1
        assert tree.routes.values_payload()["live"] == reply["values"]["live"]

    def test_a_value_set_on_the_letters_applies_to_every_facing_pair_without_a_record_of_its_own(
        self, tmp_path
    ):
        tree = Tree(tmp_path)
        assert facing(tree, FLIPPED_HALF_PAIR, 2)[0] == 200
        status, reply = letters(tree, "qsNo", "qsTea", -1)
        assert status == 200
        assert block(tree) == (
            "kern:\n- {right: {family: qsTea}, by: -1}\n- {stance: flipped, right: {family: qsTea, stance: half}, by: 2}\n"
        )
        assert live(reply)[LOOP_FULL] == -1 and live(reply)[FLIPPED_HALF_PAIR] == 2

    def test_a_record_equal_to_what_it_would_inherit_goes_and_the_last_takes_the_key(self, tmp_path):
        tree = Tree(tmp_path)
        original = (tree.runes_dir / "qsNo.yaml").read_bytes()
        assert letters(tree, "qsNo", "qsTea", -1)[0] == 200
        assert facing(tree, FLIPPED_HALF_PAIR, 2)[0] == 200
        status, reply = facing(tree, FLIPPED_HALF_PAIR, -1)
        assert (status, reply["changes"][0]["after"]) == (200, None)
        assert block(tree) == "kern:\n- {right: {family: qsTea}, by: -1}\n"
        status, reply = letters(tree, "qsNo", "qsTea", 0)
        assert (status, reply["status"]) == (200, "applied"), reply
        assert (tree.runes_dir / "qsNo.yaml").read_bytes() == original
        status, reply = facing(tree, LOOP_FULL, 0)
        assert (status, reply["status"]) == (200, "unchanged")

    def test_setting_a_record_to_the_value_it_has_drops_it_once_it_is_what_it_would_inherit(self, tmp_path):
        tree = Tree(tmp_path)
        assert facing(tree, LOOP_FULL, -1)[0] == 200
        assert letters(tree, "qsNo", "qsTea", -1)[0] == 200
        assert block(tree).count("\n- ") == 2
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (200, "applied")
        assert block(tree) == "kern:\n- {right: {family: qsTea}, by: -1}\n"
        assert facing(tree, FLIPPED_HALF_PAIR, -1)[1]["status"] == "unchanged"

    def test_a_ligature_s_record_lives_in_its_own_file_and_one_it_would_inherit_goes(self, tmp_path):
        """A ligature that keeps ·Utter's outgoing stroke takes ·Utter's record for ·Tea; a value set on the ligature's letters lands in its own file, and the inherited value is no record at all."""
        rows = [
            (kern_tree.LIGATURE_FULL, kern_tree.TEA_FULL, "break"),
            (kern_tree.UTTER, kern_tree.TEA_FULL, "break"),
        ]
        tree = Tree(tmp_path, rows=rows)
        assert letters(tree, "qsUtter", "qsTea", 1)[0] == 200
        status, reply = letters(tree, "qsDay_qsUtter", "qsTea", 2)
        assert (status, block(tree, "qsDay_qsUtter")) == (200, "kern:\n- {right: {family: qsTea}, by: 2}\n")
        status, reply = letters(tree, "qsDay_qsUtter", "qsTea", 1)
        assert (status, reply["status"], block(tree, "qsDay_qsUtter")) == (200, "applied", "")
        assert live(reply)[("qsDay_qsUtter", "qsTea")] == 1

    def test_a_note_is_stored_verbatim_kept_through_a_value_change_and_removed_when_empty(self, tmp_path):
        tree = Tree(tmp_path)
        facing(tree, LOOP_FULL, -1, why="yes: the loop sits, close")
        assert (
            block(tree)
            == 'kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: -1, why: "yes: the loop sits, close"}\n'
        )
        assert (
            tree.routes.values_payload()["runes"]["qsNo"]["records"][0]["why"] == "yes: the loop sits, close"
        )
        facing(tree, LOOP_FULL, 1)
        assert block(tree).endswith('by: 1, why: "yes: the loop sits, close"}\n')
        facing(tree, LOOP_FULL, 1, why="")
        assert block(tree) == "kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: 1}\n"

    def test_a_note_on_a_scope_with_no_record_of_its_own_is_refused(self, tmp_path):
        tree = Tree(tmp_path)
        status, reply = facing(tree, LOOP_FULL, 0, why="never collides")
        assert (status, reply["status"]) == (422, "refused") and "no record to hold the note" in reply[
            "message"
        ]
        assert block(tree) == ""

    def test_a_hand_written_broad_record_is_never_rewritten(self, tmp_path):
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        hand = "kern:\n- {right: {class: can-enter-at-baseline}, by: 1, why: 'by hand'}\n"
        rune.write_text(rune.read_text() + hand)
        status, reply = facing(tree, LOOP_FULL, -1)
        assert status == 200
        assert block(tree) == hand + "- {stance: loop, right: {family: qsTea, stance: full}, by: -1}\n"
        assert live(reply)[LOOP_FULL] == -1 and live(reply)[("qsNo[loop]", "qsIt")] == 1

    def test_a_block_the_writer_cannot_write_back_refuses_every_edit_and_says_what_to_fix(self, tmp_path):
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        rune.write_text(rune.read_text() + "kern:\n# kept by hand\n- {right: {family: qsTea}, by: -1}\n")
        written = rune.read_bytes()
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (422, "refused") and "comment" in reply["message"]
        assert rune.read_bytes() == written
        assert "comment" in reply["values"]["runes"]["qsNo"]["refusal"]

    def test_a_stale_base_is_a_conflict_that_changes_nothing(self, tmp_path):
        tree = Tree(tmp_path)
        stale = base_of(tree)
        facing(tree, LOOP_FULL, -1)
        written = block(tree)
        status, reply = tree.routes.post_delta(
            {"sets": [{"scope": "letters", "lead": "qsNo", "follow": "qsTea", "by": -1, "base": stale}]}
        )
        assert (status, reply["status"]) == (409, "conflict")
        assert reply["block"] == {
            "file": "glyph_data/runes/qsNo.yaml",
            "sha256": base_of(tree),
            "text": written,
        }
        assert block(tree) == written

    def test_a_rune_file_saved_while_a_change_is_checked_keeps_what_was_saved(self, tmp_path, monkeypatch):
        """The checks take seconds on the real alphabet, and the owner may save the rune file in an editor meanwhile: the change is a conflict over the file as saved, and neither the file nor the journal gets it."""
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        ask = tree.routes.ask

        def saved_meanwhile(request, **options):
            answer = ask(request, **options)
            if request["candidates"]:
                rune.write_text("# saved in an editor\n" + rune.read_text(encoding="utf-8"), encoding="utf-8")
            return answer

        monkeypatch.setattr(tree.routes, "ask", saved_meanwhile)
        original = rune.read_text(encoding="utf-8")
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (409, "conflict")
        assert "changed while the change was checked; try again" in reply["message"]
        assert rune.read_text(encoding="utf-8") == "# saved in an editor\n" + original
        assert not tree.routes.journal.path.exists() or "applied" not in journal_events(tree)

    def test_another_rune_file_saved_while_a_change_is_checked_is_in_the_reply_and_the_next_read(
        self, tmp_path, monkeypatch
    ):
        """A rune file the change does not write, saved in an editor while the change is checked, gives its value to the reply and to the next `GET /kern`, which asks the program no further round."""
        tree = Tree(
            tmp_path,
            {"qsTea": [{"right": {"family": "qsIt"}, "by": -1}]},
            rows=[*ROWS, (kern_tree.TEA_FULL, kern_tree.IT, "break")],
        )
        tea = tree.runes_dir / "qsTea.yaml"
        ask = tree.routes.ask
        requests: list = []

        def saved_meanwhile(request, **options):
            requests.append(request)
            answer = ask(request, **options)
            if request["candidates"] and "by: -1" in tea.read_text(encoding="utf-8"):
                tea.write_text(tea.read_text(encoding="utf-8").replace("by: -1", "by: -2"), encoding="utf-8")
            return answer

        monkeypatch.setattr(tree.routes, "ask", saved_meanwhile)
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (200, "applied")
        assert live(reply) == {("qsTea", "qsIt"): -2, LOOP_FULL: -1}
        rounds = len(requests)
        assert {
            (value["lead"], value["follow"]): value["by"]
            for value in tree.routes.values_payload()["live"]["values"]
        } == live(reply)
        assert len(requests) == rounds

    def test_a_write_s_reply_and_the_next_read_answer_from_the_round_that_checked_it(
        self, tmp_path, monkeypatch
    ):
        tree = Tree(tmp_path)
        tree.routes.values_payload()
        requests: list = []
        ask = tree.routes.ask
        monkeypatch.setattr(
            tree.routes, "ask", lambda request, **options: requests.append(request) or ask(request, **options)
        )
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, live(reply)) == (200, {LOOP_FULL: -1})
        assert tree.routes.values_payload()["live"]["values"][0]["by"] == -1
        assert len(requests) == 1 and requests[0]["candidates"]

    def test_a_written_file_saved_again_before_its_outcome_is_kept_is_read_again(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        append = tree.routes.journal.append

        def saved_meanwhile(event):
            written = append(event)
            rune.write_text(rune.read_text(encoding="utf-8").replace("by: -1", "by: -2"), encoding="utf-8")
            return written

        monkeypatch.setattr(tree.routes.journal, "append", saved_meanwhile)
        assert facing(tree, LOOP_FULL, -1)[0] == 200
        assert tree.routes.values_payload()["live"]["values"][0]["by"] == -2

    def test_a_rune_file_added_while_a_change_is_checked_is_read_after_the_write(self, tmp_path, monkeypatch):
        """A rune file that appears beside the written one while the change is checked is not hidden by the checked outcome: the next `GET /kern` reads the store as it is, here refused."""
        tree = Tree(tmp_path)
        tree.routes.values_payload()
        ask = tree.routes.ask

        def added_meanwhile(request, **options):
            answer = ask(request, **options)
            if request["candidates"]:
                (tree.runes_dir / "qsZzz.yaml").write_bytes((tree.runes_dir / "qsTea.yaml").read_bytes())
            return answer

        monkeypatch.setattr(tree.routes, "ask", added_meanwhile)
        assert facing(tree, LOOP_FULL, -1)[0] == 200
        assert "qsZzz.yaml" in tree.routes.values_payload()["live"]["error"]["message"]

    def test_an_edit_under_the_alphabet_switch_checks_only_the_runes_it_names(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)
        monkeypatch.setenv(ams_program.RUNES_ENV, "qsNo,qsTea")
        status, reply = letters(tree, "qsIt", "qsTea", -1)
        assert (status, reply["status"]) == (422, "refused")
        assert reply["message"].startswith("qsIt is no rune of the alphabet the server loads")

    def test_a_rune_file_that_is_not_utf_8_refuses_an_edit_as_a_value_error(self, tmp_path):
        tree = Tree(tmp_path)
        (tree.runes_dir / "qsIt.yaml").write_bytes(b"rune: qsIt\n\xff\n")
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (422, "refused")
        assert "the rune files do not load (ValueError: 'utf-8' codec can't decode" in reply["message"]
        assert block(tree) == ""

    @pytest.mark.parametrize(
        ("pair", "by", "code", "says"),
        [
            (LOOP_FULL, -2, "E-CONTACT", "contact:qsNo.loop:qsTea.full:touch:edges6:kern-2"),
            (LOOP_FULL, -3, "E-CONTACT", "contact:qsNo.loop:qsTea.full:overlap:px6:kern-3"),
            (("qsNo[loop]", "qsTea[half]"), -1, "E-KERN-UNMATCHED", "matches no break"),
            (("qsNo[curl]", "qsTea[full]"), -1, "spec", "unknown stance"),
        ],
    )
    def test_an_edit_the_build_would_refuse_is_refused_with_the_build_s_message(
        self, tmp_path, pair, by, code, says
    ):
        tree = Tree(tmp_path)
        status, reply = facing(tree, pair, by)
        assert (status, reply["status"]) == (422, "refused")
        assert [issue[0] for issue in reply["issues"]] == [code] and says in reply["issues"][0][1]
        assert code != "E-CONTACT" or "touch, overlap or pass" in reply["message"]
        assert "glyph_data/runes/qsNo.yaml" in reply["issues"][0][1] or code == "E-CONTACT"
        assert block(tree) == "" and not tree.routes.journal.path.exists()

    def test_an_edit_that_overlaps_a_cosmetic_copy_alone_is_refused(self, tmp_path):
        """·Day+Utter's bare stance has its ink at the left of a wide drawing, so a deep kern leaves it clear of ·Tea; its cosmetic copy fills the drawing, so the same kern overlaps it under the set."""
        rows = [(kern_tree.LIGATURE_BARE, kern_tree.TEA_FULL, "break")]
        pair = ("qsDay_qsUtter[bare]", "qsTea[full]")
        for name, cosmetic in (("plain", False), ("redrawn", True)):
            (tmp_path / name).mkdir()
            registry = kern_tree.REGISTRY.replace(
                "features:\n",
                "features:\n  ss06: {kind: taste, description: test cosmetic, overlay: cosmetic}\n",
            )
            tree = Tree(tmp_path / name, rows=rows, registry=registry if cosmetic else kern_tree.REGISTRY)
            if cosmetic:
                rune = tree.runes_dir / "qsDay_qsUtter.yaml"
                drawing = json.dumps(["####"] * 6)
                rune.write_text(
                    f"{rune.read_text()}cosmetic:\n- {{feature: ss06, stance: bare, bitmap: {drawing}}}\n"
                )
            status, reply = facing(tree, pair, -3)
            if not cosmetic:
                assert (status, list(live(reply).values())) == (200, [-3])
                continue
            assert (status, reply["status"]) == (422, "refused")
            assert [issue[0] for issue in reply["issues"]] == ["E-CONTACT"]
            assert "contact:qsDay_qsUtter.bare.ss06:qsTea.full:overlap:px6:kern-3" in reply["issues"][0][1]

    def test_an_edit_leaves_a_shape_kerned_by_itself_where_its_letter_has_room(self, tmp_path):
        """Half ·Tea joins ·Utter at the x-height, and ·Utter reaches back under it toward ·No: a kern of -1 suits the plain half ·Tea and would make ·No and ·Utter touch. An edit that reaches both writes a second record that leaves the one over ·Utter at 0, and an edit of that one itself is refused."""
        alphabet, rows = over_utter()
        plain = ("qsNo", "qsTea[half]")
        apart = ("qsNo", "qsTea[half exit=x-height bitmap=over-next]")
        for name, edit in (
            ("facing", lambda tree: facing(tree, plain, -1)),
            ("letters", lambda tree: letters(tree, "qsNo", "qsTea", -1)),
        ):
            (tmp_path / name).mkdir()
            tree = Tree(tmp_path / name, rows=rows, alphabet=alphabet)
            status, reply = edit(tree)
            assert (status, reply["status"]) == (200, "applied"), reply
            values = live(reply)
            assert (values.get(plain), values.get(apart, 0)) == (-1, 0)
            assert [change.get("hold", False) for change in reply["changes"]] == [
                False,
                True,
            ], reply["changes"]
            status, reply = facing(tree, apart, -1)
            assert (status, reply["status"]) == (422, "refused")
            assert "contact:qsNo.loop:qsTea.half" in reply["issues"][0][1]
            assert block(tree).count("over-next") == 1
            answer = tree.routes.values_payload()
            assert answer["holds"] == ["|".join(apart)]
            assert answer["decided"][name] == {"|".join(plain) if name == "facing" else "qsNo|qsTea": -1}

    def test_a_shape_s_hold_is_the_passing_value_nearest_the_wanted_one(self, tmp_path, monkeypatch):
        """With the letters at 2, an edit to -1 tries the values between the two for the shape over ·Utter and holds it at the nearest that passes, 0."""
        alphabet, rows = over_utter()
        tree = Tree(tmp_path, rows=rows, alphabet=alphabet)
        apart = ("qsNo", "qsTea[half exit=x-height bitmap=over-next]")
        assert letters(tree, "qsNo", "qsTea", 2)[0] == 200
        requests: list = []
        ask = tree.routes.ask
        monkeypatch.setattr(
            tree.routes, "ask", lambda request, **options: requests.append(request) or ask(request, **options)
        )
        status, reply = letters(tree, "qsNo", "qsTea", -1)
        assert (status, reply["status"]) == (200, "applied")
        assert live(reply) == {("qsNo", "qsTea[full]"): -1, ("qsNo", "qsTea[half]"): -1, apart: 0}
        assert [request["probes"] for request in requests if request["probes"]] == [
            [[*apart, 0], [*apart, 1]]
        ]

    @pytest.mark.parametrize(("by", "found"), [(-2, "touch:edges6"), (-3, "overlap:px6")])
    def test_a_blessed_contact_is_written(self, tmp_path, by, found):
        tree = Tree(tmp_path)
        tree.allow_path.parent.mkdir(parents=True, exist_ok=True)
        tree.allow_path.write_text(
            f"- {{signature: 'contact:qsNo.loop:qsTea.full:{found}:kern{by}', why: x}}\n"
        )
        status, reply = facing(tree, LOOP_FULL, by)
        assert (status, live(reply)[LOOP_FULL]) == (200, by)

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"sets": []},
            {
                "sets": [
                    {"scope": "letters", "lead": "qsNo[loop]", "follow": "qsTea", "by": -1, "base": "0" * 64}
                ]
            },
            {
                "sets": [
                    {
                        "scope": "facing",
                        "lead": "qsNo[exit=none]",
                        "follow": "qsTea",
                        "by": -1,
                        "base": "0" * 64,
                    }
                ]
            },
            {"sets": [{"scope": "letters", "lead": "qsNo", "follow": "qsTea", "by": True, "base": "0" * 64}]},
            {"sets": [{"scope": "letters", "lead": "qsNo", "follow": "qsTea", "by": -1, "base": "short"}]},
            {
                "sets": [
                    {
                        "scope": "letters",
                        "lead": "qsNo",
                        "follow": "qsTea",
                        "by": -1,
                        "base": "0" * 64,
                        "why": "two\nlines",
                    }
                ]
            },
            {
                "sets": [
                    {
                        "scope": "letters",
                        "lead": "qsNo",
                        "follow": "qsTea",
                        "by": None,
                        "base": "0" * 64,
                        "why": "a note",
                    }
                ]
            },
            {
                "sets": [
                    {"scope": "letters", "lead": "qsNo", "follow": "qsTea", "by": -1, "base": "0" * 64},
                    {"scope": "letters", "lead": "qsIt", "follow": "qsTea", "by": -1, "base": "0" * 64},
                ]
            },
        ],
    )
    def test_a_body_that_is_not_a_delta_is_answered_400(self, tmp_path, body):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_delta(body)
        assert (status, reply["status"]) == (400, "invalid")


@pytest.mark.usefixtures("no_kernel")
class TestUndoAndPending:
    def test_undo_reverts_the_newest_change_then_the_one_before_and_is_journaled(self, tmp_path):
        tree = Tree(tmp_path)
        original = (tree.runes_dir / "qsNo.yaml").read_bytes()
        older = facing(tree, LOOP_FULL, -1)[1]["seq"]
        first = block(tree)
        newer = facing(tree, FLIPPED_HALF_PAIR, -1)[1]["seq"]
        status, reply = tree.routes.post_undo({"undoes": newer})
        assert (status, reply["status"], block(tree)) == (200, "undone", first)
        assert live(reply).get(FLIPPED_HALF_PAIR, 0) == 0
        status, reply = tree.routes.post_undo({"undoes": older})
        assert (tree.runes_dir / "qsNo.yaml").read_bytes() == original
        assert (status, reply["undoes"]) == (200, older)
        status, reply = tree.routes.post_undo({"undoes": older})
        assert (status, reply["status"]) == (200, "nothing") and "already undone" in reply["message"]
        events = [json.loads(line)["event"] for line in tree.routes.journal.path.read_text().splitlines()]
        assert events == ["applied", "applied", "undo", "undo"]

    def test_undo_of_a_block_changed_since_is_a_conflict(self, tmp_path):
        tree = Tree(tmp_path)
        seq = facing(tree, LOOP_FULL, -1)[1]["seq"]
        rune = tree.runes_dir / "qsNo.yaml"
        rune.write_text(rune.read_text().replace("by: -1", "by: 1"))
        status, reply = tree.routes.post_undo({"undoes": seq})
        assert (status, reply["status"]) == (409, "conflict") and "by: 1" in block(tree)

    def test_a_running_pass_holds_the_writes_which_apply_in_order_when_it_ends(self, tmp_path):
        """While a pass holds the lock, two presses' deltas made against the same block wait in the journal, and an undo of a third cancels it; once the pass ends the two apply in order, the second over the first, and the third never does."""
        tree = Tree(tmp_path)
        base = base_of(tree)
        sets = lambda by: {
            "sets": [
                {"scope": "facing", "lead": LOOP_FULL[0], "follow": LOOP_FULL[1], "by": by, "base": base}
            ]
        }  # noqa: E731
        with store_lock.hold_flock(tree.routes.pass_lock) as handle:
            os.pwrite(handle, b"4242\n", 0)
            status, reply = tree.routes.post_delta(sets(1))
            assert (status, reply["status"]) == (202, "pending") and "4242" in reply["message"]
            status, reply = tree.routes.post_delta(sets(2))
            assert (status, reply["status"]) == (202, "pending")
            status, cancelled = tree.routes.post_delta(
                {
                    "sets": [
                        {
                            "scope": "facing",
                            "lead": FLIPPED_HALF_PAIR[0],
                            "follow": FLIPPED_HALF_PAIR[1],
                            "by": -1,
                            "base": base,
                        }
                    ]
                }
            )
            status, reply = tree.routes.post_undo({"undoes": cancelled["seq"]})
            assert (status, reply["status"]) == (200, "cancelled")
            assert block(tree) == ""
            assert tree.routes.values_payload()["journal"]["pending"] == 2
            tree.routes.drain()
            assert block(tree) == ""
        tree.routes.drain()
        assert block(tree) == "kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: 2}\n"
        journal = tree.routes.values_payload()["journal"]
        assert (journal["pending"], journal["dropped"]) == (0, [])

    def test_a_pending_change_the_file_no_longer_takes_is_dropped_and_reported(self, tmp_path):
        tree = Tree(tmp_path)
        base = base_of(tree)
        with store_lock.hold_flock(tree.routes.pass_lock):
            tree.routes.post_delta(
                {"sets": [{"scope": "letters", "lead": "qsNo", "follow": "qsTea", "by": -1, "base": base}]}
            )
            rune = tree.runes_dir / "qsNo.yaml"
            rune.write_text(rune.read_text() + "kern:\n- {right: {family: qsTea}, by: 1}\n")
        status, reply = facing(tree, LOOP_FULL, -1)
        assert status == 200
        (dropped,) = reply["values"]["journal"]["dropped"]
        assert "not the one this change was made against" in dropped["reason"]
        assert dropped["request"]["delta"]["sets"][0]["by"] == -1
        assert (
            block(tree)
            == "kern:\n- {right: {family: qsTea}, by: 1}\n- {stance: loop, right: {family: qsTea, stance: full}, by: -1}\n"
        )


REAL_SERVER_CHILD = """
import sys
from pathlib import Path
from engine.fixtures import kern_tree
from engine.review import kern_routes, serve
root = Path(sys.argv[1])
kern_routes.KernRoutes._source_inputs = lambda self: kern_tree.TREE_STAMP
serve.REPO_ROOT = root
serve.REVIEW_DIR = root / "engine" / "out" / "review"
serve.BUILD_OUT = root / "engine" / "out" / "build"
serve.CYCLE_SUMMARY_PATH = root / "engine" / "out" / "cycle_summary.json"
serve.AUTOSAVE_PATH = root / "verdicts-autosave.json"
serve.PORT = int(sys.argv[2])
serve.main()
"""


def post(port: int, path: str, body: object) -> tuple[int, dict, float]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            return reply.status, json.loads(reply.read()), time.perf_counter() - started
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read()), time.perf_counter() - started


def test_a_real_server_writes_a_copy_of_the_runes_journals_the_change_and_undoes_it(tmp_path):
    """A server whose routes write into a checkout of the test alphabet under `tmp_path` takes an edit, answers with its values and the block's new digest, keeps the journal under the tree's `var/kern/`, and undoes the edit, leaving the file byte for byte as it began."""
    Tree(tmp_path)
    corpus = tmp_path / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    (corpus / "manifest.json").write_text(
        json.dumps({"generated_at": "2026-11-20T00:00:00Z", "human_unit_ids": []})
    )
    rune = tmp_path / "glyph_data" / "runes" / "qsNo.yaml"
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
                status, _headers, body = get(port, "/kern")
                if status == 200:
                    break
            except OSError:
                pass
            assert server.poll() is None and time.monotonic() < deadline, "the review server did not start"
            time.sleep(0.1)
        values = json.loads(body)
        assert values["live"]["error"] is None
        base = values["runes"]["qsNo"]["sha256"]
        status, reply, _seconds = post(
            port,
            "/kern",
            {
                "sets": [
                    {"scope": "facing", "lead": "qsNo[loop]", "follow": "qsTea[full]", "by": -1, "base": base}
                ]
            },
        )
        assert (status, reply["status"]) == (200, "applied")
        seq = reply["seq"]
        assert rune.read_text().endswith(
            "kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: -1}\n"
        )
        assert reply["values"]["runes"]["qsNo"]["sha256"] != base
        assert json.loads(get(port, "/kern")[2])["live"] == reply["values"]["live"]
        assert (tmp_path / "var" / "kern" / "journal.ndjson").is_file()
        status, reply, _seconds = post(port, "/kern", {"sets": "no"})
        assert (status, reply["status"]) == (400, "invalid")
        status, invalid, _seconds = post(port, "/kern/undo", {})
        assert (status, invalid["status"]) == (400, "invalid")
        status, apart, _seconds = post(
            port, "/kern/apart", {"pairs": [{"lead": "qsNo[loop]", "follow": "qsTea[full]"}], "apart": True}
        )
        assert (status, apart["status"]) == (200, "apart")
        assert apart["values"]["apart"]["pairs"] == ["qsNo[loop]|qsTea[full]"]
        assert apart["values"]["decided"]["facing"] == {"qsNo[loop]|qsTea[full]": -1}
        both = [
            {"lead": lead, "follow": follow, "by": -1, "suggested": 0}
            for lead, follow in (LOOP_FULL, FLIPPED_HALF_PAIR)
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(
                pool.map(lambda pair: post(port, "/kern/feed", {"pairs": [pair], "kept": True}), both)
            )
        assert [(status, kept["status"]) for status, kept, _seconds in replies] == [(200, "kept")] * 2
        feed = json.loads(get(port, "/kern")[2])["feed"]
        assert [(entry["lead"], entry["follow"]) for entry in feed["kept"]] == [FLIPPED_HALF_PAIR, LOOP_FULL]
        status, invalid, _seconds = post(port, "/kern/feed", {"pairs": both})
        assert (status, invalid["status"]) == (400, "invalid")
        status, reply, _seconds = post(port, "/kern/undo", {"undoes": seq})
        assert (status, reply["status"]) == (200, "undone")
        assert rune.read_bytes() == original
        assert reply["values"]["decided"] == {"facing": {}, "letters": {}}
    finally:
        server.send_signal(signal.SIGTERM)
        server.wait(timeout=30)


def journal_events(tree: Tree) -> list[str]:
    return [json.loads(line)["event"] for line in tree.routes.journal.path.read_text().splitlines()]


@pytest.mark.usefixtures("no_kernel")
class TestUndoNamesItsChange:
    def test_an_undo_of_a_change_that_is_not_the_newest_is_refused(self, tmp_path):
        tree = Tree(tmp_path)
        older = facing(tree, LOOP_FULL, -1)[1]["seq"]
        newer = facing(tree, FLIPPED_HALF_PAIR, 1)[1]["seq"]
        written = block(tree)
        status, reply = tree.routes.post_undo({"undoes": older})
        assert (status, reply["status"]) == (409, "conflict") and f"change {newer} is" in reply["message"]
        assert block(tree) == written
        assert tree.routes.post_undo({"undoes": newer})[1]["status"] == "undone"
        assert tree.routes.post_undo({"undoes": older})[1]["status"] == "undone"

    def test_a_queued_change_dropped_at_the_drain_leaves_the_change_before_it_alone(self, tmp_path):
        """The reviewed failure: A is written; during a pass B is queued and then undone. B's undo cancels B while it waits, so the drain neither writes B nor reverts A."""
        tree = Tree(tmp_path)
        assert facing(tree, FLIPPED_HALF_PAIR, 1)[0] == 200
        written = block(tree)
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, queued = facing(tree, LOOP_FULL, -2)
            assert (status, queued["status"]) == (202, "pending")
            status, reply = tree.routes.post_undo({"undoes": queued["seq"]})
            assert (status, reply["status"], reply["cancels"]) == (200, "cancelled", queued["seq"])
        tree.routes.drain()
        assert block(tree) == written
        assert journal_events(tree) == ["applied", "pending", "cancelled"]
        assert tree.routes.values_payload()["journal"]["pending"] == 0

    def test_an_undo_of_a_queued_change_the_drain_dropped_reverts_nothing(self, tmp_path):
        tree = Tree(tmp_path)
        assert facing(tree, FLIPPED_HALF_PAIR, 1)[0] == 200
        written = block(tree)
        with store_lock.hold_flock(tree.routes.pass_lock):
            queued = facing(tree, LOOP_FULL, -2)[1]
        tree.routes.drain()
        assert journal_events(tree)[-1] == "dropped"
        status, reply = tree.routes.post_undo({"undoes": queued["seq"]})
        assert (status, reply["status"]) == (200, "nothing") and "E-CONTACT" in reply["message"]
        assert block(tree) == written

    def test_an_undo_of_a_queued_change_the_drain_wrote_reverts_what_it_wrote(self, tmp_path):
        tree = Tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock):
            queued = facing(tree, LOOP_FULL, 1)[1]
        tree.routes.drain()
        assert block(tree) != ""
        status, reply = tree.routes.post_undo({"undoes": queued["seq"]})
        assert (status, reply["status"]) == (200, "undone") and block(tree) == ""

    def test_a_queued_undo_names_its_change_too(self, tmp_path):
        tree = Tree(tmp_path)
        older = facing(tree, LOOP_FULL, 1)[1]["seq"]
        newer = facing(tree, FLIPPED_HALF_PAIR, 1)[1]["seq"]
        written = block(tree)
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, reply = tree.routes.post_undo({"undoes": older})
            assert (status, reply["status"]) == (202, "pending")
        tree.routes.drain()
        (dropped,) = tree.routes.values_payload()["journal"]["dropped"]
        assert f"change {newer} is" in dropped["reason"]
        assert block(tree) == written
        assert journal_events(tree)[-1] == "dropped"

    @pytest.mark.parametrize("body", [{}, None, {"undoes": "3"}, {"undoes": True}])
    def test_an_undo_that_names_no_change_is_answered_400(self, tmp_path, body):
        tree = Tree(tmp_path)
        assert tree.routes.post_undo(body)[0] == 400


@pytest.mark.usefixtures("no_kernel")
class TestNamesAndBounds:
    @pytest.mark.parametrize(
        ("scope", "lead", "follow"),
        [
            ("facing", "qsno[loop]", "qsTea[full]"),
            ("facing", "qsNo[loop]", "qstea[full]"),
            ("letters", "QSNO", "qsTea"),
        ],
    )
    def test_a_rune_named_in_another_case_is_refused_whatever_the_value(self, tmp_path, scope, lead, follow):
        tree = Tree(tmp_path)
        assert facing(tree, LOOP_FULL, -1)[0] == 200
        written = (tree.runes_dir / "qsNo.yaml").read_bytes()
        for by in (None, 0, -1):
            status, reply = tree.routes.post_delta(
                {"sets": [{"scope": scope, "lead": lead, "follow": follow, "by": by, "base": base_of(tree)}]}
            )
            assert (status, reply["status"]) == (422, "refused") and "case-sensitive" in reply["message"]
        assert (tree.runes_dir / "qsNo.yaml").read_bytes() == written
        assert live(reply)[LOOP_FULL] == -1

    def test_a_check_that_replaced_no_file_refuses(self, tmp_path):
        tree = Tree(tmp_path)
        context = tree.routes.context()
        with pytest.raises(kern_routes.Refused, match="no file named exactly"):
            tree.routes._validate(context, "qsno", (tree.runes_dir / "qsNo.yaml").read_text())

    @pytest.mark.parametrize("by", [65, -65, 1000])
    def test_a_value_past_the_bound_is_answered_400(self, tmp_path, by):
        tree = Tree(tmp_path)
        status, reply = facing(tree, LOOP_FULL, by)
        assert (status, reply["status"]) == (400, "invalid") and "64" in reply["message"]

    def test_the_bound_is_the_schema_s(self, tmp_path):
        schema = json.loads((REPO / "engine" / "schema" / "rune.schema.json").read_text())
        by = schema["$defs"]["kernRecord"]["properties"]["by"]
        assert (by["minimum"], by["not"]) == (-kern_routes.BY_LIMIT, {"minimum": kern_routes.BY_LIMIT + 1})
        tree = Tree(tmp_path)

        def loaded(value: int) -> dict:
            tree.rewrite({"qsNo": [{"right": {"family": "qsTea"}, "by": value}]})
            return tree.routes.ask(kern_routes.kern_request())["base"]

        assert loaded(64)["records"][0]["by"] == 64
        for value, says in ((65, "forbidden form"), (-65, ">= -64")):
            refusal = loaded(value)["refusal"]
            assert refusal["kind"] == "SpecError" and says in refusal["issues"][0][1]

    def test_a_result_the_kern_lookup_refuses_is_refused(self, tmp_path):
        """·Utter's entry at the baseline is coverage-only, so a kern value before it could move the join, and the kern lookup's plan refuses one."""
        alphabet = kern_tree.roomy_alphabet()
        alphabet["qsUtter"]["stances"]["sole"]["surface"]["entries"]["baseline"]["selectable"] = False
        tree = Tree(tmp_path, rows=[(kern_tree.IT, kern_tree.UTTER, "break")], alphabet=alphabet)
        status, reply = letters(tree, "qsIt", "qsUtter", -1)
        assert (status, reply["status"]) == (422, "refused")
        assert [code for code, _text in reply["issues"]] == ["KernPlanError"] and "qsUtter" in reply[
            "issues"
        ][0][1]
        assert block(tree, "qsIt") == ""

    def test_an_edit_with_no_build_binary_is_an_error_reply_that_writes_nothing(self, tmp_path, monkeypatch):
        """The program a build left draws the glyphs and checks the kerned breaks an edit moves, and the routes build none, so with no binary an edit cannot be checked: the reply is the JSON error reply naming the binary, and the rune file keeps its bytes."""
        tree = Tree(tmp_path)
        tree.routes.values_payload()
        rune = tree.runes_dir / "qsNo.yaml"
        before = rune.read_bytes()
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "no-such-program")
        status, reply = facing(tree, LOOP_FULL, -1)
        assert (status, reply["status"]) == (500, "error")
        assert "no-such-program" in reply["message"]
        assert rune.read_bytes() == before

    @pytest.mark.parametrize("fault", ["missing", "other sources"])
    def test_a_failure_of_the_build_binary_is_not_kept(self, tmp_path, monkeypatch, fault):
        """With no program, or one that is not what its sources make, the live values are an error that names it, and an edit is refused. Once the binary is back, the next read and the next edit work, with no rune file or table moved."""
        tree = Tree(tmp_path)
        with monkeypatch.context() as patched:
            if fault == "missing":
                patched.setattr(ams_program, "BINARY", tmp_path / "no-such-program")
            else:
                patched.setattr(ams_program, "is_current", lambda: False)
            assert str(ams_program.BINARY) in tree.routes.live()["error"]["message"]
            assert facing(tree, LOOP_FULL, -1)[0] == 422
            assert block(tree) == ""
        assert tree.routes.live()["error"] is None
        assert facing(tree, LOOP_FULL, -1)[0] == 200


@pytest.mark.usefixtures("no_kernel")
class TestLineEndingsOnDisk:
    def test_a_crlf_rune_keeps_its_bytes_through_an_edit_and_its_undo(self, tmp_path):
        tree = Tree(tmp_path)
        rune = tree.runes_dir / "qsNo.yaml"
        rune.write_bytes(rune.read_bytes().replace(b"\n", b"\r\n"))
        original = rune.read_bytes()
        status, reply = letters(tree, "qsNo", "qsTea", -1)
        assert (status, reply["status"]) == (200, "applied")
        written = rune.read_bytes()
        assert written == original + b"kern:\r\n- {right: {family: qsTea}, by: -1}\r\n"
        assert (
            reply["values"]["runes"]["qsNo"]["sha256"] == hashlib.sha256(written[len(original) :]).hexdigest()
        )
        status, reply = facing(tree, LOOP_FULL, 1)
        assert status == 200 and rune.read_bytes().count(b"\r\n") == original.count(b"\r\n") + 3
        assert b"\n" not in rune.read_bytes().replace(b"\r\n", b"")
        assert letters(tree, "qsNo", "qsTea", None)[0] == 200
        assert facing(tree, LOOP_FULL, None)[0] == 200
        assert rune.read_bytes() == original


@pytest.mark.usefixtures("no_kernel")
class TestTheDrainNeverSticks:
    def test_a_queued_change_whose_check_raises_is_dropped_with_the_reason(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock):
            facing(tree, LOOP_FULL, 1)
        tree.routes.values_payload()
        internal = {
            "stage": "internal",
            "kind": "KernInternalError",
            "message": "a join row breaks while a facing side is live",
            "issues": [],
            "pairs": [],
        }
        broken = stand_in_answers(
            tmp_path,
            f"for one in answer['candidates']:\n    one.update(refusal={internal!r}, pairs=[], reach=[])",
        )
        monkeypatch.setattr(ams_program, "BINARY", broken)
        tree.routes.drain()
        journal = tree.routes.values_payload()["journal"]
        assert journal["pending"] == 0 and "KernInternalError" in journal["dropped"][0]["reason"]
        monkeypatch.undo()
        status, reply = facing(tree, LOOP_FULL, 1)
        assert (status, reply["status"]) == (200, "applied")

    def test_a_busy_journal_keeps_a_queued_change_for_a_bounded_number_of_tries(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock):
            facing(tree, LOOP_FULL, 1)
        real = tree.routes.journal.append

        def busy(event):
            if event["event"] == "applied":
                raise kern_routes.kern_writer.JournalBusy("another process holds the journal's lock")
            return real(event)

        monkeypatch.setattr(tree.routes.journal, "append", busy)
        for _ in range(kern_routes.JOURNAL_BUSY_TRIES - 1):
            tree.routes.drain()
            assert tree.routes.journal.pending_count() == 1 and block(tree) == ""
        tree.routes.drain()
        assert tree.routes.journal.pending_count() == 0 and block(tree) == ""
        assert "stayed busy" in tree.routes.values_payload()["journal"]["dropped"][0]["reason"]

    def test_a_busy_journal_while_a_pass_runs_is_a_json_503(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)

        def busy(event):
            raise kern_routes.kern_writer.JournalBusy("another process holds the journal's lock")

        monkeypatch.setattr(tree.routes.journal, "append", busy)
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, reply = facing(tree, LOOP_FULL, 1)
        assert (status, reply["status"]) == (503, "error") and "journal" in reply["message"]


def test_a_refusal_is_kept_only_when_it_is_the_parser_s_verdict(monkeypatch):
    kern_routes.block_refusal.cache_clear()
    calls: list[int] = []
    real = kern_routes.kern_writer.parse_block

    def flaky(block, file, newline="\n"):
        calls.append(1)
        if len(calls) == 1:
            raise KeyError("an emitter's state")
        return real(block, file, newline)

    monkeypatch.setattr(kern_routes.kern_writer, "parse_block", flaky)
    block_text = "kern:\n- {right: {family: qsTea}, by: -1}\n"
    with pytest.raises(KeyError):
        kern_routes.block_refusal(block_text, "f")
    assert kern_routes.block_refusal(block_text, "f") is None
    assert kern_routes.block_refusal(block_text, "f") is None and len(calls) == 2
    kern_routes.block_refusal.cache_clear()


@pytest.mark.usefixtures("no_kernel")
class TestApartMarks:
    def test_the_answer_lists_the_marks_and_a_mark_is_made_and_taken_off(self, tmp_path):
        tree = Tree(tmp_path)
        assert tree.routes.values_payload()["apart"] == {"pairs": [], "stale": [], "error": None}
        both = [{"lead": lead, "follow": follow} for lead, follow in (LOOP_FULL, FLIPPED_HALF_PAIR)]
        status, reply = tree.routes.post_apart({"pairs": both, "apart": True})
        assert (status, reply["status"]) == (200, "apart")
        assert reply["pairs"] == ["qsNo[flipped]|qsTea[half]", "qsNo[loop]|qsTea[full]"]
        assert reply["values"]["apart"]["pairs"] == reply["pairs"]
        assert kern_payloads.check_values_payload(reply["values"]) == []
        assert json.loads(tree.routes.apart_path.read_text())["format"] == kern_routes.APART_FORMAT
        status, reply = tree.routes.post_apart({"pairs": both[:1], "apart": False})
        assert (status, reply["status"]) == (200, "together")
        assert reply["values"]["apart"]["pairs"] == ["qsNo[flipped]|qsTea[half]"]

    def test_a_mark_changes_no_rune_file_and_is_not_journaled(self, tmp_path):
        tree = Tree(tmp_path)
        before = block(tree)
        tree.routes.post_apart({"pairs": [{"lead": LOOP_FULL[0], "follow": LOOP_FULL[1]}], "apart": True})
        assert block(tree) == before
        assert not tree.routes.journal.path.exists()

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"pairs": [{"lead": "qsNo[loop]", "follow": "qsTea[full]"}]},
            {"pairs": [], "apart": True},
            {"pairs": [{"lead": "qsNo[loop]"}], "apart": True},
            {"pairs": "qsNo[loop]|qsTea[full]", "apart": True},
            {"lead": "qsNo[loop]", "follow": "qsTea[full]", "apart": True},
        ],
    )
    def test_a_body_that_is_not_a_mark_is_answered_400(self, tmp_path, body):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_apart(body)
        assert (status, reply["status"]) == (400, "invalid") and "values" in reply

    @pytest.mark.parametrize(("lead", "follow"), [("qsNo", "qsTea"), ("qsno[loop]", "qsTea[full]")])
    def test_a_mark_of_a_pair_the_build_does_not_have_refuses_the_whole_request(self, tmp_path, lead, follow):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_apart(
            {
                "pairs": [{"lead": LOOP_FULL[0], "follow": LOOP_FULL[1]}, {"lead": lead, "follow": follow}],
                "apart": True,
            }
        )
        assert (status, reply["status"]) == (422, "refused")
        assert not tree.routes.apart_path.exists()

    def test_marks_that_cannot_be_read_are_reported_and_never_replaced(self, tmp_path):
        tree = Tree(tmp_path)
        tree.routes.apart_path.parent.mkdir(parents=True, exist_ok=True)
        tree.routes.apart_path.write_text("[not json")
        assert "is not JSON" in tree.routes.values_payload()["apart"]["error"]
        status, reply = tree.routes.post_apart(
            {"pairs": [{"lead": LOOP_FULL[0], "follow": LOOP_FULL[1]}], "apart": True}
        )
        assert (status, reply["status"]) == (409, "refused")
        assert tree.routes.apart_path.read_text() == "[not json"

    def test_a_marked_pair_the_build_lost_is_reported(self, tmp_path):
        tree = Tree(tmp_path)
        tree.routes.apart_path.parent.mkdir(parents=True, exist_ok=True)
        tree.routes.apart_path.write_text(
            json.dumps(
                {"format": kern_routes.APART_FORMAT, "apart": ["qsNo|qsTea", "qsNo[loop]|qsTea[full]"]}
            )
        )
        assert tree.routes.values_payload()["apart"] == {
            "pairs": ["qsNo[loop]|qsTea[full]", "qsNo|qsTea"],
            "stale": ["qsNo|qsTea"],
            "error": None,
        }


def kept(pair: tuple[str, str], by: int, suggested: int) -> dict:
    return {"lead": pair[0], "follow": pair[1], "by": by, "suggested": suggested}


@pytest.mark.usefixtures("no_kernel")
class TestKeptAnswers:
    def test_the_answer_lists_the_kept_values_and_one_is_replaced_and_taken_off(self, tmp_path, monkeypatch):
        tree = Tree(tmp_path)
        times = iter(["first", "second"])
        monkeypatch.setattr(kern_routes.kern_writer, "now_stamp", lambda: next(times))
        assert tree.routes.values_payload()["feed"] == {"kept": [], "stale": [], "error": None}
        both = [kept(LOOP_FULL, 0, -1), {**kept(FLIPPED_HALF_PAIR, -1, 2), "time": "the client's"}]
        status, reply = tree.routes.post_feed({"pairs": both, "kept": True})
        assert (status, reply["status"]) == (200, "kept")
        assert reply["pairs"] == ["qsNo[flipped]|qsTea[half]", "qsNo[loop]|qsTea[full]"]
        flipped = {**kept(FLIPPED_HALF_PAIR, -1, 2), "time": "first"}
        assert reply["values"]["feed"]["kept"] == [flipped, {**kept(LOOP_FULL, 0, -1), "time": "first"}]
        assert kern_payloads.check_values_payload(reply["values"]) == []
        assert json.loads(tree.routes.feed_path.read_text())["format"] == kern_routes.FEED_FORMAT
        status, reply = tree.routes.post_feed({"pairs": [kept(LOOP_FULL, 0, -2)], "kept": True})
        again = {**kept(LOOP_FULL, 0, -2), "time": "second"}
        assert reply["values"]["feed"]["kept"] == [flipped, again]
        sides = {"lead": FLIPPED_HALF_PAIR[0], "follow": FLIPPED_HALF_PAIR[1]}
        status, reply = tree.routes.post_feed({"pairs": [sides], "kept": False})
        assert (status, reply["status"], reply["values"]["feed"]["kept"]) == (200, "removed", [again])

    def test_an_answer_changes_no_rune_file_and_is_not_journaled(self, tmp_path):
        tree = Tree(tmp_path)
        before = block(tree)
        reply = tree.routes.post_feed({"pairs": [kept(LOOP_FULL, 0, -1)], "kept": True})[1]
        assert block(tree) == before
        assert not tree.routes.journal.path.exists()
        assert reply["values"]["decided"] == {"facing": {}, "letters": {}}

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"pairs": [kept(LOOP_FULL, 0, -1)]},
            {"pairs": [], "kept": True},
            {"pairs": [kept(LOOP_FULL, 0, -1)] * (kern_routes.PAIRS_LIMIT + 1), "kept": True},
            {"pairs": [{"lead": "qsNo[loop]", "by": 0, "suggested": -1}], "kept": False},
            {"pairs": [{"lead": "qsNo[loop]", "follow": "qsTea[full]", "by": 0}], "kept": True},
            {"pairs": [{**kept(LOOP_FULL, 0, -1), "by": True}], "kept": True},
            {"pairs": [{**kept(LOOP_FULL, 0, -1), "suggested": -0.5}], "kept": True},
            {"pairs": [kept(LOOP_FULL, 0, kern_routes.BY_LIMIT + 1)], "kept": True},
        ],
    )
    def test_a_body_that_is_not_an_answer_is_answered_400(self, tmp_path, body):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_feed(body)
        assert (status, reply["status"]) == (400, "invalid") and "values" in reply
        assert not tree.routes.feed_path.exists()

    @pytest.mark.parametrize("pair", [("qsNo", "qsTea"), ("qsno[loop]", "qsTea[full]")])
    def test_an_answer_for_a_pair_the_build_does_not_have_refuses_the_whole_request(self, tmp_path, pair):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_feed(
            {"pairs": [kept(LOOP_FULL, 0, -1), kept(pair, 0, -1)], "kept": True}
        )
        assert (status, reply["status"]) == (422, "refused")
        assert not tree.routes.feed_path.exists()

    @pytest.mark.parametrize(
        ("written", "says"),
        [
            (b"[not json", "is not JSON"),
            (b"\xff", "is not UTF-8"),
            (b'{"format": "ams-kern-feed/1", "kept": [{"lead": "qsNo"}]}', "is not a list of kept answers"),
            (b'{"format": "other", "kept": []}', "is not a list of kept answers"),
        ],
    )
    def test_answers_that_cannot_be_read_are_reported_and_never_replaced(self, tmp_path, written, says):
        tree = Tree(tmp_path)
        tree.routes.feed_path.parent.mkdir(parents=True, exist_ok=True)
        tree.routes.feed_path.write_bytes(written)
        payload = tree.routes.values_payload()
        assert says in payload["feed"]["error"] and payload["live"]["error"] is None
        assert kern_payloads.check_values_payload(payload) == []
        status, reply = tree.routes.post_feed({"pairs": [kept(LOOP_FULL, 0, -1)], "kept": True})
        assert (status, reply["status"]) == (409, "refused")
        assert tree.routes.feed_path.read_bytes() == written

    def test_a_kept_pair_the_build_lost_is_reported(self, tmp_path):
        tree = Tree(tmp_path)
        entries = [{**kept(pair, 0, -1), "time": "then"} for pair in (LOOP_FULL, ("qsNo", "qsTea"))]
        tree.routes.feed_path.parent.mkdir(parents=True, exist_ok=True)
        tree.routes.feed_path.write_text(json.dumps({"format": kern_routes.FEED_FORMAT, "kept": entries}))
        assert tree.routes.values_payload()["feed"] == {
            "kept": entries,
            "stale": ["qsNo|qsTea"],
            "error": None,
        }


def change(pair: tuple[str, str], was: int, by: int) -> dict:
    return {"lead": pair[0], "follow": pair[1], "was": was, "by": by}


@pytest.mark.usefixtures("no_kernel")
class TestApprovedChanges:
    @staticmethod
    def _tree(tmp_path: Path) -> Tree:
        """Return a tree whose accepted build has full ·Tea after loop ·No at -2 and nothing else kerned."""
        tree = Tree(tmp_path)
        write_accepted(tree.routes.snapshot_home, {LOOP_FULL: -2, FLIPPED_HALF_PAIR: 0})
        return tree

    def test_the_answer_gives_the_accepted_build_s_values_that_are_not_0(self, tmp_path):
        tree = Tree(tmp_path)
        assert tree.routes.values_payload()["accepted"] == {
            "present": False,
            "taken_at": None,
            "values": [],
            "error": None,
        }
        write_accepted(tree.routes.snapshot_home, {LOOP_FULL: -2, FLIPPED_HALF_PAIR: 0})
        payload = tree.routes.values_payload()
        assert payload["accepted"]["present"] and payload["accepted"]["values"] == [[*LOOP_FULL, -2]]
        assert kern_payloads.check_values_payload(payload) == []

    def test_another_accepted_build_is_read_at_once_and_the_same_one_only_once(self, tmp_path, monkeypatch):
        tree = self._tree(tmp_path)
        read = []
        found = kern_changes.accepted
        monkeypatch.setattr(kern_changes, "accepted", lambda home: (read.append(home), found(home))[1])
        for _ in range(2):
            assert tree.routes.values_payload()["accepted"]["values"] == [[*LOOP_FULL, -2]]
        assert len(read) == 1
        write_accepted(tree.routes.snapshot_home, {LOOP_FULL: -1}, name="ba9876543210")
        assert tree.routes.values_payload()["accepted"]["values"] == [[*LOOP_FULL, -1]]

    def test_an_approval_is_recorded_replaced_and_taken_off(self, tmp_path, monkeypatch):
        tree = self._tree(tmp_path)
        times = iter(["first", "second"])
        monkeypatch.setattr(kern_routes.kern_writer, "now_stamp", lambda: next(times))
        before = block(tree)
        both = [change(LOOP_FULL, -2, 0), {**change(FLIPPED_HALF_PAIR, 0, -1), "time": "the client's"}]
        status, reply = tree.routes.post_approve({"pairs": both, "approved": True})
        assert (status, reply["status"]) == (200, "approved")
        flipped = {**change(FLIPPED_HALF_PAIR, 0, -1), "time": "first"}
        assert reply["values"]["approved"] == {
            "pairs": [flipped, {**change(LOOP_FULL, -2, 0), "time": "first"}],
            "stale": [],
            "error": None,
        }
        assert kern_payloads.check_values_payload(reply["values"]) == []
        reply = tree.routes.post_approve({"pairs": [change(LOOP_FULL, -2, -1)], "approved": True})[1]
        again = {**change(LOOP_FULL, -2, -1), "time": "second"}
        assert reply["values"]["approved"]["pairs"] == [flipped, again]
        assert kern_changes.approved_pairs(tree.routes.approved_path)["|".join(LOOP_FULL)] == again
        sides = {"lead": FLIPPED_HALF_PAIR[0], "follow": FLIPPED_HALF_PAIR[1]}
        status, reply = tree.routes.post_approve({"pairs": [sides], "approved": False})
        assert (status, reply["status"], reply["values"]["approved"]["pairs"]) == (200, "removed", [again])
        assert block(tree) == before and not tree.routes.journal.path.exists()

    def test_a_change_from_another_value_than_the_accepted_one_approves_nothing(self, tmp_path):
        tree = self._tree(tmp_path)
        pairs = [change(FLIPPED_HALF_PAIR, 0, -1), change(LOOP_FULL, 0, -1)]
        status, reply = tree.routes.post_approve({"pairs": pairs, "approved": True})
        assert (status, reply["status"]) == (409, "conflict") and "at -2, not 0" in reply["message"]
        assert not tree.routes.approved_path.exists()

    def test_with_no_accepted_build_there_is_nothing_to_approve(self, tmp_path):
        tree = Tree(tmp_path)
        status, reply = tree.routes.post_approve({"pairs": [change(LOOP_FULL, 0, -1)], "approved": True})
        assert (status, reply["status"]) == (409, "refused") and "no snapshot" in reply["message"]

    def test_the_next_approval_drops_those_over_another_accepted_value(self, tmp_path):
        tree = self._tree(tmp_path)
        tree.routes.post_approve({"pairs": [change(LOOP_FULL, -2, 0)], "approved": True})
        write_accepted(tree.routes.snapshot_home, {LOOP_FULL: 0}, name="ba9876543210")
        assert len(tree.routes.values_payload()["approved"]["pairs"]) == 1
        reply = tree.routes.post_approve({"pairs": [change(FLIPPED_HALF_PAIR, 0, -1)], "approved": True})[1]
        assert [one["lead"] for one in reply["values"]["approved"]["pairs"]] == [FLIPPED_HALF_PAIR[0]]

    @pytest.mark.parametrize(
        "body",
        [
            None,
            {"pairs": [change(LOOP_FULL, -2, 0)]},
            {"pairs": [], "approved": True},
            {"pairs": [change(LOOP_FULL, -2, 0)] * (kern_routes.PAIRS_LIMIT + 1), "approved": True},
            {"pairs": [{"lead": "qsNo[loop]", "was": -2, "by": 0}], "approved": False},
            {"pairs": [{"lead": "qsNo[loop]", "follow": "qsTea[full]", "by": 0}], "approved": True},
            {"pairs": [{**change(LOOP_FULL, -2, 0), "by": True}], "approved": True},
            {"pairs": [change(LOOP_FULL, -2, kern_routes.BY_LIMIT + 1)], "approved": True},
        ],
    )
    def test_a_body_that_is_not_an_approval_is_answered_400(self, tmp_path, body):
        tree = self._tree(tmp_path)
        status, reply = tree.routes.post_approve(body)
        assert (status, reply["status"]) == (400, "invalid") and "values" in reply
        assert not tree.routes.approved_path.exists()

    def test_a_pair_the_build_does_not_have_refuses_the_whole_request(self, tmp_path):
        tree = self._tree(tmp_path)
        pairs = [change(LOOP_FULL, -2, 0), change(("qsNo", "qsTea"), 0, -1)]
        status, reply = tree.routes.post_approve({"pairs": pairs, "approved": True})
        assert (status, reply["status"]) == (422, "refused")
        assert not tree.routes.approved_path.exists()

    def test_approvals_that_cannot_be_read_are_reported_and_never_replaced(self, tmp_path):
        tree = self._tree(tmp_path)
        written = b'{"format": "ams-kern-approved/1", "approved": [{"lead": "qsNo"}]}'
        tree.routes.approved_path.parent.mkdir(parents=True, exist_ok=True)
        tree.routes.approved_path.write_bytes(written)
        payload = tree.routes.values_payload()
        assert "is not a list of approved changes" in payload["approved"]["error"]
        assert payload["live"]["error"] is None and kern_payloads.check_values_payload(payload) == []
        status, reply = tree.routes.post_approve({"pairs": [change(LOOP_FULL, -2, 0)], "approved": True})
        assert (status, reply["status"]) == (409, "refused")
        assert tree.routes.approved_path.read_bytes() == written


def applied(seq: int, *sets: tuple[str, str, str, int | None]) -> dict:
    """An `applied` event of the journal whose delta sets each `(scope, lead, follow, by)`."""
    delta = [
        {"scope": scope, "lead": lead, "follow": follow, "by": by, "base": "0" * 64}
        for scope, lead, follow, by in sets
    ]
    return {"seq": seq, "event": "applied", "delta": {"sets": delta}}


class TestDecided:
    @staticmethod
    def _append(path: Path, *events: dict | bytes) -> None:
        with path.open("ab") as handle:
            for event in events:
                handle.write(event if isinstance(event, bytes) else json.dumps(event).encode() + b"\n")

    @pytest.mark.usefixtures("no_kernel")
    def test_an_edit_is_decided_until_its_undo_and_the_value_before_it_counts_again(self, tmp_path):
        tree = Tree(tmp_path)
        key = "qsNo[loop]|qsTea[full]"
        assert facing(tree, LOOP_FULL, -1)[1]["values"]["decided"] == {"facing": {key: -1}, "letters": {}}
        assert letters(tree, "qsNo", "qsTea", 1)[1]["values"]["decided"]["letters"] == {"qsNo|qsTea": 1}
        status, reply = facing(tree, LOOP_FULL, 2)
        assert (status, reply["values"]["decided"]["facing"]) == (200, {key: 2})
        status, reply = tree.routes.post_undo({"undoes": reply["seq"]})
        assert (status, reply["values"]["decided"]["facing"]) == (200, {key: -1})
        status, reply = facing(tree, LOOP_FULL, None)
        assert reply["values"]["decided"] == {"facing": {}, "letters": {"qsNo|qsTea": 1}}
        assert tree.routes.post_undo({"undoes": reply["seq"]})[1]["values"]["decided"]["facing"] == {key: -1}

    @pytest.mark.usefixtures("no_kernel")
    def test_a_value_set_by_hand_to_0_is_decided_though_no_record_holds_it(self, tmp_path):
        tree = Tree(tmp_path)
        assert facing(tree, LOOP_FULL, -1)[0] == 200
        reply = facing(tree, LOOP_FULL, 0)[1]
        assert block(tree) == ""
        assert reply["values"]["decided"]["facing"] == {"qsNo[loop]|qsTea[full]": 0}

    @pytest.mark.usefixtures("no_kernel")
    def test_a_request_that_waits_for_a_pass_is_decided_once_it_is_written(self, tmp_path):
        tree = Tree(tmp_path)
        with store_lock.hold_flock(tree.routes.pass_lock):
            status, reply = facing(tree, LOOP_FULL, -1)
            assert (status, reply["values"]["decided"]["facing"]) == (202, {})
        tree.routes.drain()
        assert tree.routes.values_payload()["decided"]["facing"] == {"qsNo[loop]|qsTea[full]": -1}

    def test_an_undo_takes_back_only_the_event_it_names_wherever_it_lies(self, tmp_path):
        path = tmp_path / "journal.ndjson"
        self._append(
            path,
            applied(1, ("facing", "qsNo[loop]", "qsTea[full]", -1), ("letters", "qsNo", "qsTea", 1)),
            applied(2, ("facing", "qsNo[loop]", "qsTea[full]", -2)),
            {"seq": 3, "event": "undo", "undoes": 1},
        )
        decisions = kern_routes.Decisions(path)
        assert decisions.payload() == {"facing": {"qsNo[loop]|qsTea[full]": -2}, "letters": {}}
        self._append(path, {"seq": 4, "event": "undo", "undoes": 1}, {"seq": 5, "event": "undo", "undoes": 9})
        assert decisions.payload()["facing"] == {"qsNo[loop]|qsTea[full]": -2}
        self._append(path, {"seq": 6, "event": "undo", "undoes": 2})
        assert decisions.payload() == {"facing": {}, "letters": {}}

    def test_requests_that_wrote_nothing_decide_nothing(self, tmp_path):
        path = tmp_path / "journal.ndjson"
        request = {"kind": "delta", "delta": applied(1, ("letters", "qsNo", "qsTea", 1))["delta"]}
        self._append(
            path,
            {"seq": 1, "event": "pending", "request": request},
            {"seq": 2, "event": "dropped", "pending": 1, "reason": "no", "request": request},
            {"seq": 3, "event": "pending", "request": request},
            {"seq": 4, "event": "cancelled", "pending": 3},
            {"seq": 5, "event": "pending", "request": request},
            {"seq": 6, "event": "unchanged", "pending": 5},
        )
        assert kern_routes.Decisions(path).payload() == {"facing": {}, "letters": {}}

    def test_two_whole_runes_facing_scope_and_their_letters_are_one_record(self, tmp_path):
        path = tmp_path / "journal.ndjson"
        self._append(path, applied(1, ("facing", "qsGay", "qsTea", -1)))
        decisions = kern_routes.Decisions(path)
        assert decisions.payload() == {"facing": {"qsGay|qsTea": -1}, "letters": {}}
        self._append(path, applied(2, ("letters", "qsGay", "qsTea", -2)))
        assert decisions.payload() == {"facing": {}, "letters": {"qsGay|qsTea": -2}}
        self._append(path, applied(3, ("facing", "qsGay", "qsTea", None)))
        assert decisions.payload() == {"facing": {}, "letters": {}}

    @pytest.mark.usefixtures("no_kernel")
    def test_a_line_that_cannot_be_read_loses_only_itself(self, tmp_path):
        tree = Tree(tmp_path)
        path = tree.routes.journal.path
        path.parent.mkdir(parents=True)
        whole = json.dumps(applied(2, ("letters", "qsNo", "qsTea", 1))).encode()
        self._append(
            path,
            b"\xff\xfe\n",
            b'{"seq": 1, "event": "app\n',
            b"[1]\n",
            {"seq": 1, "event": "applied"},
            {"seq": 1, "event": "applied", "delta": {"sets": [{"scope": "letters"}]}},
            whole[:40],
        )
        payload = tree.routes.values_payload()
        assert payload["live"]["error"] is None
        assert payload["decided"] == {"facing": {}, "letters": {}}
        self._append(path, whole[40:] + b"\n")
        assert tree.routes.values_payload()["decided"]["letters"] == {"qsNo|qsTea": 1}

    def test_the_journal_is_read_only_when_it_moves_and_then_only_what_it_gained(self, tmp_path, monkeypatch):
        path = tmp_path / "journal.ndjson"
        decisions = kern_routes.Decisions(path)
        assert decisions.payload() == {"facing": {}, "letters": {}}
        self._append(path, applied(1, ("letters", "qsNo", "qsTea", 1)))
        folded: list[int] = []
        real = kern_routes.Decisions._fold
        monkeypatch.setattr(
            kern_routes.Decisions,
            "_fold",
            lambda self, event: folded.append(event["seq"]) or real(self, event),
        )
        assert decisions.payload() == decisions.payload() == {"facing": {}, "letters": {"qsNo|qsTea": 1}}
        assert folded == [1]
        self._append(path, applied(2, ("letters", "qsNo", "qsIt", 2)))
        assert decisions.payload()["letters"] == {"qsNo|qsTea": 1, "qsNo|qsIt": 2}
        assert folded == [1, 2]
        path.unlink()
        assert decisions.payload() == {"facing": {}, "letters": {}}
        self._append(path, applied(1, ("letters", "qsNo", "qsIt", -1)))
        assert decisions.payload()["letters"] == {"qsNo|qsIt": -1}


def preview_stand_in(directory: Path, fails: int = 0) -> tuple[Path, Path]:
    """A stand-in (`stand_in_answers`) whose preview round writes the source's bytes with `|live` after them in place of the font the program would recompile, as if the source were a font the base's kern values go into, and refuses its first `fails` preview rounds with the program's exit 1. Return it and the file each preview round adds a line to."""
    calls = directory / "preview-rounds"
    change = f"""
font = json.loads(request)["font"]
if font is not None:
    with open({str(calls)!r}, "a") as rounds:
        rounds.write("round\\n")
    if len(open({str(calls)!r}).read().splitlines()) <= {fails}:
        sys.stderr.write("ams: the preview could not be written\\n")
        sys.exit(1)
    with open(font["output"], "wb") as made:
        made.write(open(font["source"], "rb").read() + b"|live")
    answer["font"] = {{"written": True}}
"""
    return stand_in_answers(directory, change), calls


def rounds(calls: Path) -> int:
    return len(calls.read_text().splitlines()) if calls.exists() else 0


class TestTheLiveKernFont:
    def test_the_live_font_is_built_once_per_font_and_kern_values_and_says_when_it_holds_the_built_ones(
        self, tmp_path, no_kernel, monkeypatch
    ):
        tree = Tree(tmp_path / "tree", {"qsNo": FLIPPED_HALF})
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        binary, calls = preview_stand_in(tmp_path)
        monkeypatch.setattr(ams_program, "BINARY", binary)
        prepare = lambda body: body + b"|prepared"  # noqa: E731
        font = tree.routes.live_font(source, prepare)
        assert (font.body, font.values, font.reason) == (b"font|live|prepared", "live", None)
        assert tree.routes.live_font(source, prepare) is font and rounds(calls) == 1
        tree.rewrite({"qsNo": [{**FLIPPED_HALF[0], "by": -2}]})
        tree.routes.live_font(source, prepare)
        assert rounds(calls) == 2
        source.write_bytes(b"other font")
        assert (
            tree.routes.live_font(source, prepare).body == b"other font|live|prepared" and rounds(calls) == 3
        )

    def test_values_that_do_not_resolve_or_do_not_fit_leave_the_after_font_as_it_is(
        self, tmp_path, no_kernel
    ):
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        unresolved = Tree(
            tmp_path / "unresolved", {"qsIt": [{"right": {"family": "qsDay_qsUtter"}, "by": -1}]}
        )
        font = unresolved.routes.live_font(source)
        assert (font.body, font.values) == (b"font", "built")
        assert font.reason is not None and font.reason.startswith("the live kern values do not resolve")
        font = Tree(tmp_path / "unfit").routes.live_font(source)
        assert (font.body, font.values) == (b"font", "built")
        assert font.reason is not None
        assert font.reason.startswith(
            "the live kern values cannot go into the After font (FontCompileError: "
        )

    def test_a_failure_of_the_binary_or_its_run_is_answered_and_not_kept(
        self, tmp_path, no_kernel, monkeypatch
    ):
        """A program that is missing, killed or slow, or refuses its run (`ams_program.RunError`), gives the After font as it is, with why, and the next request tries again, so the preview recovers once the program is back without a rune edit, a land or a restart."""
        tree = Tree(tmp_path / "tree", {"qsNo": FLIPPED_HALF})
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        binary, calls = preview_stand_in(tmp_path, fails=1)
        monkeypatch.setattr(ams_program, "BINARY", binary)
        failed = tree.routes.live_font(source)
        assert (failed.body, failed.values) == (b"font", "built")
        assert failed.reason == (
            "the program could not recompile the kern lookups (RunError: ams kern-check exited 1: ams: the preview could not be written)"
        )
        recovered = tree.routes.live_font(source)
        assert (recovered.body, recovered.values, recovered.reason) == (b"font|live", "live", None)
        assert tree.routes.live_font(source) is recovered and rounds(calls) == 2

    def test_a_refusal_the_inputs_give_is_kept(self, tmp_path, no_kernel, monkeypatch):
        """The program's refusal of the kern code or of the font's shape follows from the inputs, so it is kept until they move."""
        tree = Tree(tmp_path / "tree", {"qsNo": FLIPPED_HALF})
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        asked: list = []
        real = tree.routes.ask
        monkeypatch.setattr(
            tree.routes, "ask", lambda *args, **options: asked.append(1) or real(*args, **options)
        )
        for _ in range(2):
            font = tree.routes.live_font(source)
            assert (font.body, font.values) == (b"font", "built")
            assert font.reason is not None and "FontCompileError" in font.reason
        assert len(asked) == 1

    def test_the_preview_is_refused_by_a_binary_its_sources_do_not_build(self, tmp_path, monkeypatch):
        """The preview builds nothing, so a binary that does not say it is what the sources on disk make is refused, naming the recipe that makes it, and is not asked for a font."""
        tree = Tree(tmp_path / "tree")
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        binary = tmp_path / "ams"
        binary.write_bytes(b"built from other sources")
        binary.chmod(0o755)
        monkeypatch.setattr(ams_program, "BINARY", binary)
        monkeypatch.setattr(ams_program, "spawn", lambda *_a, **_k: pytest.fail("the binary ran"))
        font = tree.routes.live_font(source)
        assert (font.body, font.values) == (b"font", "built")
        assert font.reason is not None and "StaleError" in font.reason and "make ams" in font.reason

    def test_the_preview_gives_up_after_its_own_bound(self, tmp_path, monkeypatch):
        """A preview round that does not answer within `PREVIEW_TIMEOUT_S` is killed and refused, so the preview never waits on the build's long bound."""
        tree = Tree(tmp_path / "tree")
        source = tmp_path / "after.otf"
        source.write_bytes(b"font")
        binary = tmp_path / "ams"
        binary.write_text("#!/bin/sh\nexec sleep 30\n")
        binary.chmod(0o755)
        monkeypatch.setattr(ams_program, "BINARY", binary)
        monkeypatch.setattr(ams_program, "require_current", lambda: None)
        monkeypatch.setattr(kern_routes, "PREVIEW_TIMEOUT_S", 0.3)
        start = time.monotonic()
        font = tree.routes.live_font(source)
        assert font.values == "built" and font.reason is not None and "gave no answer within" in font.reason
        assert time.monotonic() - start < 5
