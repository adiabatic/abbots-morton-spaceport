"""Tests for the glyph-facts sidecar (`engine/pipeline/glyph_facts.py`): that the pin checker (`engine/sweep-rs/src/pin_check.rs`, through `pins_exec.check_texts`) reads what the build crate writes (`engine/build-rs/src/glyph_facts.rs`, whose unit tests hold what each entry records) under the format both give it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.pipeline import glyph_facts
from engine.tools import pins_exec, sweep_binary

ENGINE = Path(__file__).resolve().parent
MINI_FONT = ENGINE / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
# The sidecars the build crate writes over its two glyph-chain fixtures, which `cargo test` holds its output to (engine/build-rs/tests/glyph_chain.rs).
CRATE_SIDECARS = ENGINE / "build-rs" / "tests" / "golden" / "glyph-chain"


def _facts(glyphs: dict) -> dict:
    return {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": glyphs}


def _crate_sidecar(fixture: str) -> dict:
    return json.loads((CRATE_SIDECARS / fixture / "glyph-facts.json").read_text())


def test_the_checker_reads_what_the_build_crate_writes(tmp_path: Path):
    """The pin checker's reader (`read_glyph_facts` in `engine/sweep-rs/src/pin_check.rs`), which refuses a document of another format and an entry with a key or a value of a type it does not know, reads the sidecars the build crate writes, and each entry means to it what the crate means by it. The mini font's ·Pea and ·Tea, which it shapes alone as `qsPea.full` and `qsTea.full`, carry two of the crate's entries: the letters fixture's bare ·Tea, isolated with a trait, and the marked fixture's entered ·Day cell, with a bound bitmap. The binary reads a copy of the font the test makes, so the font is among the inputs the test reads."""
    letters, marked = _crate_sidecar("letters"), _crate_sidecar("marked")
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
