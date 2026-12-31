"""Tests for how `minting.draw` decodes what `ams draw` answers (`engine/build-blood/draw.blood`), whose glyph fields a glyph chain's answer has too: what it answers for no cell, and each answer outside the specification refused. What a draw gives over a spec is held to the glyph chain's by engine/test_glyph_chain_exec.py."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from engine.pipeline import fixtures, minting
from engine.tools import ams_program

ANSWER: dict[str, Any] = {
    "format": minting.ANSWER_FORMAT,
    "glyphs": {group: [] for group in minting.GLYPH_GROUPS},
    "ss10_copies": {},
    "ss10_sources": {},
    "cosmetic_substitutions": {},
    "cosmetic_sources": {},
    "variation_sequences": [],
    "contact": None,
}
IT = ["qsIt", "sole", None, None, []]
RECORD = {
    "name": "qsIt.sole",
    "bitmap": ["#"],
    "y_offset": 0,
    "entry": None,
    "exit": [1, 0],
    "entry_curs_only": None,
    "advance_width": None,
    "exit_ink_y": None,
    "convention_exempt": [],
    "safety_checks": [["exit", "x-height"]],
    "provenance": "",
}


@pytest.fixture
def drawn(monkeypatch):
    """What `draw` makes of an answer in place of the program's, given as an object or as bytes."""

    def draw(answer: dict[str, Any] | bytes) -> minting.Drawn:
        said = answer if isinstance(answer, bytes) else f"{json.dumps(answer)}\n".encode()
        monkeypatch.setattr(
            ams_program,
            "invoke",
            lambda _group, arguments: subprocess.CompletedProcess(arguments, 0, said, b""),
        )
        return minting.draw(fixtures.mini_spec())

    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
    return draw


def _cells(*entries: tuple[list, dict]) -> dict[str, Any]:
    glyphs = {**ANSWER["glyphs"], "cells": [{"cell": cell, "record": record} for cell, record in entries]}
    return {**ANSWER, "glyphs": glyphs}


def test_an_answer_decodes_into_its_glyphs(drawn):
    assert drawn(ANSWER).glyphs["cells"] == {} and drawn(ANSWER).contact is None
    ((cell, record),) = drawn(_cells((IT, RECORD))).glyphs["cells"].items()
    assert (cell.rune, cell.stance, cell.adjustments) == ("qsIt", "sole", ())
    assert (record.name, record.exit, record.safety_checks) == ("qsIt.sole", (1, 0), (("exit", "x-height"),))


@pytest.mark.parametrize(
    "answer",
    [
        {**ANSWER, "format": "ams-draw/0"},
        {**ANSWER, "contact": []},
        _cells((IT, {**RECORD, "provenance": None})),
        _cells((IT, {key: value for key, value in RECORD.items() if key != "exit"})),
        _cells((IT, {**RECORD, "y_offset": True})),
        _cells((IT, RECORD), (IT, RECORD)),
        _cells((["qsIt", "sole"], RECORD)),
        {**ANSWER, "ss10_sources": {"qsIt.ss10": ["qsIt", "sole"]}},
        {**ANSWER, "variation_sequences": [[0xFE00, [[0xE650, "qsPea.full"], [0xE650, "qsPea.half"]]]]},
        b"no\n",
        json.dumps(ANSWER).encode(),
        json.dumps(ANSWER)
        .replace('"ss10_copies": {}', '"ss10_copies": {"a": "b"}, "ss10_copies": {}')
        .encode()
        + b"\n",
    ],
    ids=[
        "another format",
        "a check no one asked for",
        "a field of another type",
        "a field missing",
        "a boolean for a number",
        "a cell twice",
        "a cell of two fields",
        "a source that is no cell",
        "a code point twice in one selector",
        "not JSON",
        "no line",
        "a field twice",
    ],
)
def test_an_answer_outside_the_specification_is_refused(drawn, answer):
    """A field given twice would hide its first value from a plain read."""
    with pytest.raises(minting.DrawAnswerError):
        drawn(answer)
