"""Tests for the glyph-facts sidecar (`engine/pipeline/glyph_facts.py`): that the pin checker (`engine/sweep-blood/check_font.blood`, through `pins_exec.check_texts`) reads entries of each kind the build binary writes (`engine/build-blood/glyph_facts.blood`, whose tests hold what each entry records) under the format both give it. The sidecars here are frozen ones; `test_the_pin_checker_reads_the_sidecar_the_chain_writes` in `engine/test_glyph_chain_exec.py` reads the one the binary writes as it stands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.pipeline import glyph_facts
from engine.tools import pins_exec, sweep_binary

ENGINE = Path(__file__).resolve().parent
MINI_FONT = ENGINE / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
# The read-back fixtures, whose requests carry, under `coverage`, the sidecar the build binary wrote beside each font when the fixtures were made (engine/build-blood/readback_cases_tests.blood). Nothing writes them again, so a change to how the binary writes an entry does not reach them.
SIDECARS = ENGINE / "build-blood" / "fixtures" / "readback"


def _facts(glyphs: dict) -> dict:
    return {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": glyphs}


def _built_sidecar(fixture: str) -> dict:
    return json.loads(json.loads((SIDECARS / fixture / "request.json").read_text())["coverage"]["facts"])


def test_the_checker_reads_each_kind_of_entry_the_build_writes(tmp_path: Path):
    """The pin checker's reader (`read_glyph_facts` in `engine/sweep-blood/check_font.blood`), which refuses a document of another format and an entry with a key or a value of a type it does not know, reads the frozen sidecars the build binary wrote for the read-back fixtures, and each entry means to it what the build means by it. The mini font's ·Pea and ·Tea, which it shapes alone as `qsPea.full` and `qsTea.full`, carry two of the entries: the letters fixture's bare ·Tea, isolated with a trait, and the marked fixture's entered ·Day cell, with a bound bitmap. The binary reads a copy of the font the test makes, so the font is among the inputs the test reads."""
    letters, marked = _built_sidecar("letters"), _built_sidecar("marked")
    carried = {"qsPea.full": letters["glyphs"]["qsTea"], "qsTea.full": marked["glyphs"]["qsDay.sole.en-y0"]}
    assert carried["qsPea.full"].get("isolated") and carried["qsPea.full"].get("traits")
    assert carried["qsTea.full"].get("bitmap")
    facts = {**letters, "glyphs": {**letters["glyphs"], **carried}}
    path = tmp_path / glyph_facts.FILE_NAME
    path.write_text(json.dumps(facts, indent=1, sort_keys=True) + "\n")
    font = tmp_path / MINI_FONT.name
    font.write_bytes(MINI_FONT.read_bytes())
    answer = pins_exec.check_texts(
        font, [pins_exec.TextRequest("\ue650"), pins_exec.TextRequest("\ue652")], glyph_facts=path
    )
    for name, entry in carried.items():
        assert answer.glyphs[name].facts == pins_exec.GlyphFacts(
            traits=frozenset(entry.get("traits", ())),
            bitmap=entry.get("bitmap"),
            isolated=entry.get("isolated", False),
        )
    path.write_text(json.dumps({**facts, "format": "ams-glyph-facts/0"}))
    with pytest.raises(sweep_binary.SweepRunError, match="is not an ams-glyph-facts/1 document"):
        pins_exec.check_texts(font, [pins_exec.TextRequest("\ue650")], glyph_facts=path)
