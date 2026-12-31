"""Tests for the pin checker's Python caller (`engine/tools/pins_exec.py`): the arguments and requests `check_pins` and `check_texts` refuse before they run anything, an empty page or request list, the decoders over answers the binary never writes, the any-of check's message, and the glyph-name map. Each answer here is handed to the decoder in place of the binary's (`StandIn`), so no test builds or runs it; the sweep package's own tests and the runs of the case folders `engine/sweep-blood/fixtures/runs/pins/` and `checks/` hold its answers (`engine/sweep-blood/check_pins_tests.blood`, `engine/test_program_runs_commands.py`), and engine/test_manual_pins.py, engine/test_glyph_facts.py and engine/test_glyph_name_parser.py run it through this module."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from engine.tools import ams_program, pins_exec, sweep_binary

PIN: dict[str, Any] = {
    "page": "page.html",
    "line": 3,
    "text": "\ue652\ue67a",
    "expect": "·Tea | ·Utter",
    "features": [],
    "runs": [{"font": "senior", "text": "\ue652\ue67a", "features": []}],
    "pending": None,
    "status": "fail",
    "errors": ["[Senior-Regular.otf] No interpretation matched"],
    "vocabulary": [],
    "checked_runs": 1,
    "skipped_runs": [],
}
GLYPH_NAME: dict[str, Any] = {
    "base": "qsTea",
    "stance": "full",
    "entry": 0,
    "exit": 5,
    "adjustments": ["ex-con-2"],
    "features": [],
    "locked": False,
}
TEXT: dict[str, Any] = {
    "names": ["qsTea.full.ex-y0", "qsUtter.mono.en-y0"],
    "clusters": [0, 1],
    "positions": [[0, 0, 300], [-50, 0, 250]],
    "junctions": ["y0"],
    "match": 1,
    "failures": ["[Senior-Regular.otf] No interpretation matched"],
}
FACTS: dict[str, Any] = {"traits": ["alt", "half"], "bitmap": None, "isolated": False}
GLYPHS: dict[str, Any] = {
    "qsTea.full.ex-y0": {"name": GLYPH_NAME, "facts": FACTS, "outline": 0},
    "qsUtter.mono.en-y0": {"name": {"error": "a message"}, "facts": FACTS, "outline": 0},
}
REQUEST = pins_exec.TextRequest("\ue652\ue67a", ("ss03",), True, ("·Tea | ·Utter", "·Tea ~b~ ·Utter"))


@dataclass
class StandIn:
    """The binary's place: each run is recorded in `calls`, with its standard input in `stdins`, and answered with `answer`."""

    answer: str = ""
    calls: list[list[str]] = field(default_factory=list)
    stdins: list[bytes | None] = field(default_factory=list)

    def document(self, document: dict) -> None:
        self.answer = json.dumps(document) + "\n"


@pytest.fixture
def binary(monkeypatch) -> StandIn:
    stand_in = StandIn()
    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)

    def run(arguments, stdin=None, **_options):
        stand_in.calls.append(list(arguments))
        stand_in.stdins.append(stdin)
        return stand_in.answer.encode()

    monkeypatch.setattr(sweep_binary, "run", run)
    return stand_in


def _with(base: dict, **changes) -> dict:
    changed = copy.deepcopy(base)
    changed.update(changes)
    return changed


def _pins(binary: StandIn, *pins: dict) -> list[pins_exec.CheckedPin]:
    binary.document({"format": pins_exec.PIN_ANSWER_FORMAT, "pins": list(pins)})
    return pins_exec.check_pins(Path("/repo"), senior=Path("Senior.otf"))


class TestTheArguments:
    def test_an_empty_page_list_checks_nothing_and_runs_nothing(self, binary):
        assert pins_exec.check_pins(Path("/repo"), pages=[], senior=Path("Senior.otf")) == []
        assert binary.calls == []

    @pytest.mark.parametrize(
        "options",
        [
            {"pages": ["a,b.html"]},
            {"pages": ["a.html", ""]},
            {"skip_reasons": {"mono": "why"}},
            {"skip_reasons": {"junior": ""}},
            {"senior": None, "glyph_facts": Path("facts.json")},
            {"senior": None, "glyphs_only": True},
        ],
    )
    def test_what_the_command_line_cannot_carry_is_refused_before_anything_runs(self, binary, options):
        arguments: dict[str, Any] = {"senior": Path("Senior.otf"), **options}
        with pytest.raises(ValueError, match="check-pins"):
            pins_exec.check_pins(Path("/repo"), **arguments)
        assert binary.calls == []

    def test_the_arguments_reach_the_binary_as_its_flags(self, binary):
        binary.document({"format": pins_exec.PIN_ANSWER_FORMAT, "pins": []})
        pins_exec.check_pins(
            Path("/repo"),
            pages=["a.html", "b.html"],
            senior=Path("S.otf"),
            glyph_facts=Path("f.json"),
            glyphs_only=True,
            junior=Path("J.otf"),
            skip_reasons={"junior": "not built: here"},
        )
        assert binary.calls == [
            [
                "check-pins",
                "/repo",
                f"--glyph-names={pins_exec.GLYPH_NAMES}",
                "--pages=a.html,b.html",
                "--senior=S.otf",
                "--glyph-facts=f.json",
                "--glyphs-only",
                "--junior=J.otf",
                "--skip-reason=junior:not built: here",
            ]
        ]


class TestThePinDecoder:
    def test_a_well_formed_pin_decodes(self, binary):
        (pin,) = _pins(binary, PIN)
        assert (pin.source, pin.status, pin.runs[0].font) == ("page.html:3", "fail", "senior")
        assert pin.message() == PIN["errors"][0]

    @pytest.mark.parametrize(
        "pin",
        [
            _with(PIN, runs=[]),
            _with(PIN, status="pass"),
            _with(PIN, status="pending"),
            _with(PIN, status="error", errors=["refused"], checked_runs=1),
            _with(PIN, checked_runs=2),
            _with(PIN, skipped_runs=["junior run 'x': no junior font"]),
            _with(PIN, line=0),
            _with(PIN, line=True),
            _with(PIN, runs=[{"font": "mono", "text": "x", "features": []}]),
            _with(PIN, status="unknown"),
            {key: value for key, value in PIN.items() if key != "pending"},
            {**PIN, "extra": 1},
        ],
    )
    def test_a_pin_the_binary_never_writes_is_refused(self, binary, pin):
        with pytest.raises(pins_exec.PinAnswerError):
            _pins(binary, pin)

    def test_an_answer_of_another_format_or_on_two_lines_is_refused(self, binary):
        binary.document({"format": "ams-pin-answer/0", "pins": []})
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.check_pins(Path("/repo"))
        binary.answer = json.dumps({"format": pins_exec.PIN_ANSWER_FORMAT, "pins": []}) + "\n\n"
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.check_pins(Path("/repo"))


def _names(binary: StandIn, *entries: dict) -> list:
    binary.document({"format": pins_exec.GLYPH_NAME_ANSWER_FORMAT, "names": list(entries)})
    return pins_exec.parse_glyph_names([f"name{index}" for index in range(len(entries))])


class TestTheGlyphNameDecoder:
    def test_a_parse_and_an_error_decode(self, binary):
        parsed, refused = _names(binary, GLYPH_NAME, {"error": "a message"})
        assert parsed == pins_exec.GlyphName("name0", "qsTea", "full", 0, 5, ("ex-con-2",), (), False)
        assert parsed.is_rune
        assert refused == "a message"
        assert binary.calls == [["parse-glyph-names", "-"]]
        assert binary.stdins == [b'"name0"\n"name1"\n']

    @pytest.mark.parametrize(
        "entry",
        [
            _with(GLYPH_NAME, stance=None),
            _with(GLYPH_NAME, entry=-1),
            _with(GLYPH_NAME, exit="5"),
            _with(GLYPH_NAME, locked=0),
            _with(GLYPH_NAME, adjustments="ex-con-2"),
            {key: value for key, value in GLYPH_NAME.items() if key != "locked"},
            {"error": "a message", "base": "qsTea"},
        ],
    )
    def test_a_parse_the_binary_never_writes_is_refused(self, binary, entry):
        with pytest.raises(pins_exec.PinAnswerError):
            _names(binary, entry)

    def test_a_count_of_parses_other_than_the_names_is_refused(self, binary):
        binary.document({"format": pins_exec.GLYPH_NAME_ANSWER_FORMAT, "names": [GLYPH_NAME]})
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.parse_glyph_names(["a", "b"])


def _texts(binary: StandIn, *texts: dict, glyphs: dict | None = None, facts: bool = True, **options):
    binary.document(
        {
            "format": pins_exec.TEXT_ANSWER_FORMAT,
            "texts": list(texts),
            "glyphs": GLYPHS if glyphs is None else glyphs,
        }
    )
    return pins_exec.check_texts(
        Path("Senior.otf"),
        [REQUEST] * len(texts),
        glyph_facts=Path("facts.json") if facts else None,
        **options,
    )


class TestTheTextDecoder:
    def test_a_well_formed_answer_decodes(self, binary):
        answer = _texts(binary, TEXT)
        (shaped,) = answer.texts
        assert (shaped.names, shaped.clusters, shaped.junctions, shaped.match) == (
            ("qsTea.full.ex-y0", "qsUtter.mono.en-y0"),
            (0, 1),
            ("y0",),
            1,
        )
        assert shaped.positions == ((0, 0, 300), (-50, 0, 250))
        assert shaped.any_of_failure() is None
        tea, utter = answer.glyphs.values()
        assert tea.facts == pins_exec.GlyphFacts(frozenset({"alt", "half"}), None, False)
        assert isinstance(tea.parse, pins_exec.GlyphName) and utter.parse == "a message"
        assert binary.calls == [
            [
                "check-texts",
                "Senior.otf",
                "-",
                f"--glyph-names={pins_exec.GLYPH_NAMES}",
                "--glyph-facts=facts.json",
            ]
        ]
        assert json.loads(binary.stdins[0] or b"") == {
            "text": REQUEST.text,
            "features": ["ss03"],
            "kern": True,
            "expects": list(REQUEST.expects),
        }

    def test_the_any_of_message_lists_every_attempt(self, binary):
        failures = ["first\n  Interpretation 1: a", "second"]
        (shaped,) = _texts(binary, _with(TEXT, match=None, failures=failures)).texts
        assert shaped.any_of_failure() == (
            "No candidate data-expect matched shaping of '\\ue652\\ue67a':\n"
            "  '·Tea | ·Utter': first\n  Interpretation 1: a\n"
            "  '·Tea ~b~ ·Utter': second"
        )

    def test_the_checker_raises_the_any_of_message(self, binary):
        binary.document(
            {
                "format": pins_exec.TEXT_ANSWER_FORMAT,
                "texts": [_with(TEXT, match=None, failures=["a", "b"])],
                "glyphs": GLYPHS,
            }
        )
        checker = pins_exec.TextChecker(Path("Senior.otf"), Path("facts.json"))
        with pytest.raises(AssertionError, match="No candidate data-expect matched"):
            checker.assert_expect_any(REQUEST.text, REQUEST.expects, ["ss03"])
        with pytest.raises(ValueError, match="at least one candidate"):
            checker.assert_expect_any(REQUEST.text, [])

    def test_a_glyph_is_read_as_its_side_of_a_junction(self):
        shaped = pins_exec.ShapedText(
            pins_exec.TextRequest("abcd"),
            ("A", "B1", "B2", "D"),
            (0, 1, 1, 3),
            ((0, 0, 0),) * 4,
            ("y0",) * 3,
            None,
            (),
        )
        assert (shaped.left_glyph(1), shaped.right_glyph(1), shaped.left_glyph(2), shaped.right_glyph(3)) == (
            "B2",
            "B1",
            "B2",
            "D",
        )

    @pytest.mark.parametrize(
        ("text", "glyphs", "options"),
        [
            (_with(TEXT, clusters=[0]), None, {}),
            (_with(TEXT, clusters=[1, 0]), None, {}),
            (_with(TEXT, clusters=[0, 2]), None, {}),
            (_with(TEXT, positions=[[0, 0], [0, 0, 0]]), None, {}),
            (_with(TEXT, junctions=[]), None, {}),
            (_with(TEXT, junctions=["joined"]), None, {}),
            (TEXT, None, {"glyphs_only": True}),
            (_with(TEXT, match=2), None, {}),
            (_with(TEXT, match=0), None, {}),
            (_with(TEXT, match=None), None, {}),
            (
                TEXT,
                {
                    "qsUtter.mono.en-y0": GLYPHS["qsUtter.mono.en-y0"],
                    "qsTea.full.ex-y0": GLYPHS["qsTea.full.ex-y0"],
                },
                {},
            ),
            (TEXT, {"qsTea.full.ex-y0": GLYPHS["qsTea.full.ex-y0"]}, {}),
            (TEXT, {**GLYPHS, "qsTea.full.ex-y0": {**GLYPHS["qsTea.full.ex-y0"], "outline": 1}}, {}),
            (TEXT, {**GLYPHS, "qsTea.full.ex-y0": {**GLYPHS["qsTea.full.ex-y0"], "facts": None}}, {}),
            (
                TEXT,
                {
                    **GLYPHS,
                    "qsTea.full.ex-y0": {
                        **GLYPHS["qsTea.full.ex-y0"],
                        "facts": {**FACTS, "traits": ["half", "alt"]},
                    },
                },
                {},
            ),
            (TEXT, None, {"facts": False}),
        ],
    )
    def test_an_answer_the_binary_never_writes_is_refused(self, binary, text, glyphs, options):
        with pytest.raises(pins_exec.PinAnswerError):
            _texts(binary, text, glyphs=glyphs, **options)

    @pytest.mark.parametrize(
        "request_",
        [
            pins_exec.TextRequest(""),
            pins_exec.TextRequest("a", ("ss03", "ss03")),
            pins_exec.TextRequest("a", (), False, ("·Pea",)),
            pins_exec.TextRequest("a", ("kern",), False),
        ],
    )
    def test_a_request_the_line_cannot_carry_is_refused_before_anything_runs(self, binary, request_):
        with pytest.raises(ValueError, match="check-texts"):
            pins_exec.check_texts(Path("Senior.otf"), [request_])
        assert binary.calls == []

    def test_no_requests_run_nothing(self, binary):
        assert pins_exec.check_texts(Path("Senior.otf"), []) == pins_exec.TextAnswer((), {})
        assert binary.calls == []


def test_the_glyph_name_map_gives_each_name_its_character():
    characters = pins_exec.glyph_characters()
    assert (characters["qsPea"], characters["space"]) == ("\ue650", " ")
    assert len(set(characters.values())) == len(characters)
