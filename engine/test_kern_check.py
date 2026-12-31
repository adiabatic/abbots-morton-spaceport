"""Tests of `ams kern-check` (`engine/build-blood/kern_check.blood`) as a process: its usage, its exit statuses and its two streams, and a sample of its answers over small trees (`engine/fixtures/kern_tree.py`) held to what the review server's kern routes answer over the same files: the base's pairs and records, one candidate for each kind of owner and each stage that refuses, one probe and one group's reach."""

from __future__ import annotations

import json
import warnings

import pytest

from engine.fixtures import kern_tree
from engine.pipeline import defects, kern
from engine.review import kern_routes, kern_writer
from engine.tools import ams_program


def _routes(root):
    return kern_routes.KernRoutes(root, root / kern_tree.BUILD, tables_inputs=lambda: kern_tree.TREE_STAMP)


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


def _bridge_pairs(root, resolution):
    return [
        [
            pair.leading.name,
            pair.following.name,
            pair.by,
            [
                [
                    str(decider.record.provenance.file).replace(f"{root}/", ""),
                    decider.record.provenance.path,
                    decider.inherited,
                ]
                for decider in pair.deciders
            ],
        ]
        for pair in resolution.pairs
    ]


def _command_pairs(outcome):
    records = outcome["records"]
    return [
        [
            lead,
            follow,
            by,
            [[records[at]["file"], records[at]["path"], inherited] for at, inherited in deciders],
        ]
        for lead, follow, by, deciders in outcome["pairs"]
    ]


def _edited(routes, spec, owner: str, index: int, by: int):
    """The label and the text of the file that holds `owner`'s block with its record `index` at `by`, as the editor writes it."""
    path, file, text, located = routes._block(owner, spec)
    newline = kern_writer.line_ending(text)
    records = kern_writer.parse_block(located.block, file, newline)
    records[index] = kern_writer.with_value(records[index], by, None)
    return str(path.relative_to(routes.repo_root)), located.with_block(
        kern_writer.render_block(records, newline), file
    )


def _bridge_check(routes, context, owner, text):
    """What the routes' check of one edited file comes to, in the command's terms, its files named under the root as the command names them."""
    try:
        routes.check(context, {owner: text})
    except kern_routes.Refused as refused:
        return (
            refused.message,
            [[code, text.replace(f"{routes.repo_root}/", "")] for code, text in refused.issues],
            [[one["lead"], one["follow"]] for one in refused.pairs or ()],
        )
    return None


def _command_check(outcome):
    refusal = outcome["refusal"]
    if refusal is None:
        return None
    messages = {
        "spec": "the spec loader refuses the result",
        "kern": "the kern stage refuses the result",
        "plan": "the kern lookup refuses the result",
    }
    if refusal["stage"] == "plan":
        return messages["plan"], [["KernPlanError", refusal["message"]]], []
    return messages.get(refusal["stage"], refusal["message"]), refusal["issues"], refusal["pairs"]


@pytest.mark.parametrize(
    "tree, owner, index, by, stage",
    [
        ("marked", "qsNo", 0, -5, "contact"),
        ("marked", "qsNo", 1, 0, None),
        ("marked", "period", 0, -1, None),
        ("marked", "group:pair", 0, -6, "contact"),
        ("staged", "qsTea", 0, 2, "kern"),
        ("staged", "qsDay", 0, 67, "spec"),
        ("staged", "qsIt", 0, -1, "plan"),
    ],
)
def test_a_candidate_comes_to_what_the_routes_check_comes_to(request, tree, owner, index, by, stage):
    """Each candidate is a record of the tree set to another value as the editor writes it, checked whole by both: refused at the stage named, or taken with the pairs the routes resolve it to."""
    root = request.getfixturevalue(tree)
    warnings.simplefilter("ignore")
    routes = _routes(root)
    context = routes.context()
    file, text = _edited(routes, context.spec, owner, index, by)
    code, answer, _ = kern_tree.kern_check(
        root, kern_tree.request([{"files": {file: text}, "check": "whole", "reach": []}])
    )
    assert code == 0 and answer is not None
    (outcome,) = answer["candidates"]
    assert (outcome["refusal"] or {}).get("stage") == stage
    assert _command_check(outcome) == _bridge_check(routes, context, owner, text)
    if stage is None:
        _spec, resolution = routes.check(context, {owner: text})
        assert _command_pairs(outcome) == _bridge_pairs(root, resolution)


@pytest.mark.parametrize("tree", ["marked", "staged"])
def test_the_base_s_pairs_and_records_are_the_routes(request, tree):
    root = request.getfixturevalue(tree)
    warnings.simplefilter("ignore")
    routes = _routes(root)
    context = routes.context()
    code, answer, _ = kern_tree.kern_check(root, kern_tree.request())
    assert code == 0 and answer is not None
    assert _command_pairs(answer["base"]) == _bridge_pairs(root, context.before)
    blocks = kern_routes.rune_blocks(context.spec, routes.runes_dir, routes.repo_root, routes.glyphs_path)
    groups = kern_routes.group_blocks(context.spec, routes.repo_root, routes.glyphs_path)
    expected = [
        [owner, one["path"], one["by"], one["text"], one["why"]]
        for owner, block in [
            *blocks.items(),
            *((kern_writer.group_owner(name), block) for name, block in groups.items()),
        ]
        for one in block["records"]
    ]
    assert [
        [one["owner"], one["path"], one["by"], one["text"], one["why"]] for one in answer["base"]["records"]
    ] == expected
    assert answer["base"]["spec"]["order"] == {
        name: list(kern.rune_order_key(context.spec, name))
        for name in [*context.spec.registry.families, *context.spec.kern_glyphs]
    }


def test_a_probe_and_a_group_s_reach_are_the_routes(marked):
    warnings.simplefilter("ignore")
    routes = _routes(marked)
    context = routes.context()
    assert context.before is not None
    scope = kern_writer.group_scope("all", "qsTea[full]").bound(context.spec.kern_glyphs)
    pair = next(
        one
        for one in context.before.pairs
        if (one.leading.name, one.following.name) == ("qsNo[loop]", "qsTea[full]")
    )
    code, answer, _ = kern_tree.kern_check(
        marked,
        kern_tree.request(
            reach=[{"group": "all", "right": [list(key) for key in scope.right]}],
            probes=[["qsNo[loop]", "qsTea[full]", -2], ["qsNo[loop]", "qsTea[full]", -1]],
        ),
    )
    assert code == 0 and answer is not None
    reports = defects.check_kerned_breaks(
        context.spec,
        routes._allow(),
        context.glyphs,
        [dict.fromkeys(pair.members, -2), dict.fromkeys(pair.members, -1)],
        context.table[1],
        build=False,
    )
    assert answer["probes"] == [not report.errors for report in reports] == [False, True]
    reached, exceptions = routes._group_reach(context.spec, context.before, scope)
    (reach,) = answer["base"]["reach"]
    assert reach["reached"] == reached
    assert reach["exceptions"] == [
        [one["lead"], one["follow"], one["by"], one["owner"], one["kind"]] for one in exceptions
    ]
    assert reach["exceptions"] and reach["reached"]
