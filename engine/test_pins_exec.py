"""Tests for the pin checker's Python caller (`engine/tools/pins_exec.py`): the arguments `check_pins` refuses before it runs anything, an empty page list, and the decoders over answers the crate never writes. Each answer here is handed to the decoder in place of the binary's (`StandIn`), so no test builds or runs it; `engine/test_check_pins_parity.py` and the crate's own tests run the binary."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from engine.tools import pins_exec, sweep_binary

TOKEN: dict[str, Any] = {
    "base": "qsTea",
    "lig_base": None,
    "lig_mode": None,
    "variants": [],
    "neg_variants": [],
    "exact_glyph": False,
}
PIN: dict[str, Any] = {
    "page": "page.html",
    "line": 3,
    "text": "",
    "expect": "·Tea | ·Utter",
    "features": [],
    "runs": [{"font": "senior", "text": "", "features": []}],
    "pending": None,
    "status": "fail",
    "errors": ["[Senior-Regular.otf] No interpretation matched"],
    "vocabulary": [],
    "checked_runs": 1,
    "skipped_runs": [],
}
PARSE: dict[str, Any] = {
    "tokens": [TOKEN, {**TOKEN, "base": "qsUtter"}],
    "connections": [{"kind": "height", "y": 5}],
}


@dataclass
class StandIn:
    """The binary's place: each run is recorded in `calls` and answered with `answer`."""

    answer: str = ""
    calls: list[list[str]] = field(default_factory=list)

    def document(self, document: dict) -> None:
        self.answer = json.dumps(document) + "\n"


@pytest.fixture
def binary(monkeypatch) -> StandIn:
    stand_in = StandIn()
    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)

    def run(arguments, stdin=None, **_options):
        stand_in.calls.append(list(arguments))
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


def _parse(binary: StandIn, entry: dict) -> list:
    binary.document({"format": pins_exec.EXPECT_ANSWER_FORMAT, "parses": [entry]})
    return pins_exec.parse_expects(["·Tea ~x~ ·Utter"])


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
    def test_a_pin_the_crate_never_writes_is_refused(self, binary, pin):
        with pytest.raises(pins_exec.PinAnswerError):
            _pins(binary, pin)

    def test_an_answer_of_another_format_or_on_two_lines_is_refused(self, binary):
        binary.document({"format": "ams-pin-answer/0", "pins": []})
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.check_pins(Path("/repo"))
        binary.answer = json.dumps({"format": pins_exec.PIN_ANSWER_FORMAT, "pins": []}) + "\n\n"
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.check_pins(Path("/repo"))


class TestTheParseDecoder:
    def test_a_parse_and_an_error_decode(self, binary):
        assert _parse(binary, PARSE) == [(PARSE["tokens"], PARSE["connections"])]
        assert _parse(binary, {"error": "Unknown lozenge name: ◊tab"}) == ["Unknown lozenge name: ◊tab"]

    @pytest.mark.parametrize(
        "entry",
        [
            _with(PARSE, connections=[]),
            _with(PARSE, connections=[{"kind": "height", "y": 7}]),
            _with(PARSE, connections=[{"kind": "height", "y": False}]),
            _with(PARSE, connections=[{"kind": "height", "y": None}]),
            _with(PARSE, connections=[{"kind": "join", "y": 5}]),
            _with(PARSE, connections=[{"kind": "bridge", "y": None}]),
            _with(PARSE, tokens=[{**TOKEN, "exact_glyph": True, "variants": ["half"]}, TOKEN]),
            _with(PARSE, tokens=[{**TOKEN, "exact_glyph": True, "neg_variants": ["half"]}, TOKEN]),
            _with(PARSE, tokens=[{**TOKEN, "lig_mode": "maybe"}, TOKEN]),
            _with(PARSE, tokens=[{**TOKEN, "exact_glyph": 1}, TOKEN]),
            {"error": "x", "tokens": []},
        ],
    )
    def test_a_parse_the_crate_never_writes_is_refused(self, binary, entry):
        with pytest.raises(pins_exec.PinAnswerError):
            _parse(binary, entry)

    def test_a_count_of_parses_other_than_the_expressions_is_refused(self, binary):
        binary.document({"format": pins_exec.EXPECT_ANSWER_FORMAT, "parses": [PARSE, PARSE]})
        with pytest.raises(pins_exec.PinAnswerError):
            pins_exec.parse_expects(["·Tea ~x~ ·Utter"])
