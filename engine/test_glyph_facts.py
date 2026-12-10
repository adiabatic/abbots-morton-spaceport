"""Tests for the glyph-facts sidecar's publish (`engine/pipeline/glyph_facts.py`): its coverage check, where it is written and when it is left in place, and that the pin checker (`engine/sweep-rs/src/pin_check.rs`, through `pins_exec.check_texts`) reads what the build crate writes (`engine/build-rs/src/glyph_facts.rs`, whose unit tests hold what each entry records) under the format both give it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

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


def _rune_glyphs(rune: str) -> list[str]:
    return [name for name in TTFont(str(MINI_FONT)).getGlyphOrder() if name.split(".", 1)[0] == rune]


def test_coverage_names_a_rune_glyph_without_facts_and_facts_for_no_glyph():
    facts = _facts({name: {} for name in ("qsMay", "qsMay.loop", "periodcentered")})
    order = [*facts["glyphs"], "A", "qsAngleParenLeft"]
    glyph_facts.check_coverage(order, facts, ("qsMay",))
    with pytest.raises(glyph_facts.GlyphFactsError, match="no facts for 1 rune glyph"):
        glyph_facts.check_coverage([*order, "qsMay.loop.en-y9"], facts, ("qsMay",))
    with pytest.raises(glyph_facts.GlyphFactsError, match="facts for 1 glyph"):
        glyph_facts.check_coverage([name for name in order if name != "qsMay"], facts, ("qsMay",))


def test_the_sidecar_is_published_beside_the_senior_where_the_pin_gate_reads_it(tmp_path):
    """The build publishes the crate's text under `FILE_NAME` in the directory it writes the Senior to, and the pin gate reads it there beside the font it checks (`manual_pins.run_gate`); the font suite reads it beside the build (`suite_fonts.glyph_facts_path`, which engine/test_build_fonts.py holds to `FILE_NAME`). A text that comes out the same leaves the file in place, and a text that does not cover the font is refused before anything is written."""
    text = json.dumps(_facts({name: {} for name in _rune_glyphs("qsBay")}), indent=1, sort_keys=True) + "\n"
    path = glyph_facts.publish(tmp_path, MINI_FONT, text, ("qsBay",))
    assert path == tmp_path / glyph_facts.FILE_NAME == tmp_path / "Senior.glyph-facts.json"
    assert path.read_text() == text
    inode = path.stat().st_ino
    glyph_facts.publish(tmp_path, MINI_FONT, text, ("qsBay",))
    assert path.stat().st_ino == inode
    refused = tmp_path / "refused"
    refused.mkdir()
    with pytest.raises(glyph_facts.GlyphFactsError, match="no facts for"):
        glyph_facts.publish(refused, MINI_FONT, text, ("qsBay", "qsTea"))
    assert not (refused / glyph_facts.FILE_NAME).exists()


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
