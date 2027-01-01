"""Tests of `ams kern-check` (`engine/build-blood/kern_check.blood`) as a process, over small trees (`engine/fixtures/kern_tree.py`): its usage, its exit statuses and its two streams."""

from __future__ import annotations

import json

import pytest

from engine.fixtures import kern_tree
from engine.tools import ams_program


@pytest.fixture(scope="module")
def marked(tmp_path_factory):
    return kern_tree.marked_tree(tmp_path_factory.mktemp("kern-check") / "checkout")


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    """The alphabet with ·Utter's entry row coverage-only, and records whose neighbors each stage refuses: ·Tea's two of one match set and one value, ·Day's near the schema's bound, and ·It's of 0 before ·Utter."""
    written = kern_tree.alphabet()
    written["qsUtter"]["stances"]["sole"]["surface"]["entries"]["baseline"]["selectable"] = False
    c = kern_tree
    rows = {
        "default": [
            (c.NO_LOOP, c.TEA_FULL, "break"),
            (c.IT, c.UTTER, "break"),
            (c.TEA_FULL, c.IT, "break"),
            (c.cell("qsDay", "sole"), c.IT, "break"),
        ]
    }
    kerns = {
        "qsTea": [
            {"right": {"family": "qsIt"}, "by": 1},
            {"right": {"family": "qsIt", "class": "can-enter-at-baseline"}, "by": 1},
        ],
        "qsDay": [{"right": {"family": "qsIt"}, "by": 62}],
        "qsIt": [{"right": {"family": "qsUtter"}, "by": 0}],
        "qsNo": [{"right": {"family": "qsTea"}, "by": -2}],
    }
    return c.write_tree(
        tmp_path_factory.mktemp("kern-check") / "checkout", rows, kerns=kerns, written=written
    )


def _ran(root, stdin: bytes, *arguments: str):
    ams_program.ensure_built()
    return ams_program.invoke("build", ["kern-check", f"--root={root}", *arguments], stdin=stdin)


class TestTheProcess:
    @pytest.mark.parametrize("arguments", [("spec.json",), ("--nope",), ("--runes",)])
    def test_a_command_line_it_does_not_take_is_a_usage_mistake(self, marked, arguments):
        ran = _ran(marked, json.dumps(kern_tree.request()).encode(), *arguments)
        assert ran.returncode == 2 and ran.stdout == b""
        assert "ams kern-check [--root=<checkout>]" in ran.stderr.decode()

    @pytest.mark.parametrize(
        "stdin, told",
        [
            (b"[]", "the request is a list, not an object"),
            (b"\xff", "the request is not UTF-8 text"),
            (
                json.dumps({**kern_tree.request(), "format": "other"}).encode(),
                "not an ams-kern-check-request/1",
            ),
            (
                json.dumps(
                    kern_tree.request(
                        [{"files": {"glyph_data/runes/qsPea.yaml": ""}, "check": "whole", "reach": []}]
                    )
                ).encode(),
                "names glyph_data/runes/qsPea.yaml, which is neither a rune file of the store",
            ),
        ],
    )
    def test_a_request_it_cannot_answer_exits_1_with_one_message(self, marked, stdin, told):
        ran = _ran(marked, stdin)
        assert ran.returncode == 1 and ran.stdout == b""
        (line,) = ran.stderr.decode().splitlines()
        assert line.startswith(ams_program.ERROR_PREFIX) and told in line

    def test_the_answer_is_one_line_and_only_the_timings_go_to_standard_error(self, marked):
        request = json.dumps(kern_tree.request()).encode()
        quiet = _ran(marked, request)
        assert quiet.returncode == 0 and quiet.stderr == b""
        assert quiet.stdout.endswith(b"\n") and quiet.stdout.count(b"\n") == 1
        timed = _ran(marked, request, "--timings")
        assert timed.returncode == 0 and timed.stdout.count(b"\n") == 1
        stages = [line.split()[1] for line in timed.stderr.decode().splitlines()]
        assert stages == ["kern_check_tables", "kern_check_load", "kern_check_base", "kern_check_total"]

    def test_a_tree_without_a_table_answers_why_and_has_no_base(self, staged, tmp_path):
        code, answer, _ = kern_tree.kern_check(staged, kern_tree.request(), f"--directory={tmp_path}")
        assert code == 0 and answer is not None
        assert answer["base"] is None and "windows-every-set.tsv.gz.head" in answer["tables"]["error"]
