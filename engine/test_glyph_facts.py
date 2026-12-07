"""Tests for the glyph-facts sidecar (`engine/pipeline/glyph_facts.py`): what it records for the cells, the raw glyphs and the variation glyphs of the live spec, its coverage check, where it is written, and that the pin checker (`engine/sweep-rs/src/pin_check.rs`, through `pins_exec.check_texts`) reads what it writes under the format both give it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.pipeline import geometry, glyph_facts, run_build, surface
from engine.pipeline.model import CellId, GlyphRecord
from engine.pipeline.settle import cell_label
from engine.pipeline.spec_load import load_default_spec
from engine.tools import pins_exec, sweep_binary

MINI_FONT = Path(__file__).resolve().parent / "review" / "fixtures" / "mini" / "Senior-Regular.otf"


@pytest.fixture(scope="module")
def spec():
    return load_default_spec()


def _cells(spec, rune: str) -> dict[CellId, GlyphRecord]:
    features = surface._all_features(spec)
    return {
        cell: GlyphRecord(name=cell_label(spec, cell), bitmap=())
        for cell in surface.enumerate_cells(spec, rune, features)
    }


def _document(spec, runes=("qsUtter", "qsNo", "qsMay")) -> dict:
    cells: dict[CellId, GlyphRecord] = {}
    for rune in runes:
        cells.update(_cells(spec, rune))
    bare = {
        CellId(rune, run_build.RAW_STANCE, None, None, ()): GlyphRecord(name=rune, bitmap=())
        for rune in runes
    }
    locked = {
        CellId(rune, run_build.RAW_STANCE, None, None, ("locked", rune)): GlyphRecord(
            name=f"{rune}.noentry", bitmap=()
        )
        for rune in runes
    }
    return glyph_facts.document(spec, cells, {**bare, **locked}, {}, ("periodcentered",))


def test_the_sidecar_sits_beside_the_senior_where_the_pin_gate_reads_it(tmp_path):
    """The build writes the sidecar under `FILE_NAME` in the directory it writes the Senior to, and the pin gate reads it there beside the font it checks (`manual_pins.run_gate`); the font suite reads it beside the build (`suite_fonts.glyph_facts_path`, which engine/test_build_fonts.py holds to `FILE_NAME`)."""
    assert glyph_facts.write(tmp_path, {"format": glyph_facts.GLYPH_FACTS_FORMAT, "glyphs": {}}) == (
        tmp_path / glyph_facts.FILE_NAME
    )
    assert glyph_facts.FILE_NAME == "Senior.glyph-facts.json"


def test_a_stance_traits_reach_every_cell_and_the_bound_bitmap_the_entered_alternate(spec):
    glyphs = _document(spec)["glyphs"]
    for cell in _cells(spec, "qsNo"):
        traits = set(spec.runes["qsNo"].stances[cell.stance].traits)
        assert set(glyphs[cell_label(spec, cell)].get("traits", ())) == traits
    alternate = [name for name in glyphs if name.startswith("qsUtter.alternate.")]
    assert alternate
    for name in alternate:
        assert "alt" in glyphs[name]["traits"]
        entered = ".en-y" in name
        assert (glyphs[name].get("bitmap") == "reaches-way-back") == entered, name


def test_the_bare_glyph_and_the_isolated_cell_are_isolated_and_nothing_else_is(spec):
    glyphs = _document(spec)["glyphs"]
    for rune in ("qsUtter", "qsNo", "qsMay"):
        isolated = {rune, cell_label(spec, geometry.isolated_cell(spec, rune))}
        marked = {
            name for name, entry in glyphs.items() if entry.get("isolated") and name.split(".")[0] == rune
        }
        assert marked == isolated
        assert glyphs[f"{rune}.noentry"].get("traits", []) == glyphs[rune].get("traits", [])
    assert glyphs["periodcentered"] == {}


def test_coverage_names_a_rune_glyph_without_facts_and_facts_for_no_glyph(spec):
    facts = _document(spec)
    order = [*facts["glyphs"], "A", "qsAngleParenLeft"]
    glyph_facts.check_coverage(order, facts, spec.runes)
    with pytest.raises(glyph_facts.GlyphFactsError, match="no facts for 1 rune glyph"):
        glyph_facts.check_coverage([*order, "qsMay.loop.en-y9"], facts, spec.runes)
    with pytest.raises(glyph_facts.GlyphFactsError, match="facts for 1 glyph"):
        glyph_facts.check_coverage([name for name in order if name != "qsMay"], facts, spec.runes)


def test_the_checker_reads_what_the_build_writes(spec, tmp_path: Path):
    """The pin checker's reader (`read_glyph_facts` in `engine/sweep-rs/src/pin_check.rs`), which refuses a document of another format and an entry with a key or a value of a type it does not know, reads the document the build writes for the live spec, and each entry means to it what the build means by it. The mini font's ·Pea and ·Tea, which it shapes alone as `qsPea.full` and `qsTea.full`, carry two of the live document's entries: the bare ·May's, isolated, and an entered alternate ·Utter cell's, with a trait and a bound bitmap. The binary reads a copy of the font the test makes, so the font is among the inputs the test reads."""
    facts = _document(spec)
    path = glyph_facts.write(tmp_path, facts)
    inode = path.stat().st_ino
    glyph_facts.write(tmp_path, facts)
    assert path.stat().st_ino == inode
    alternate = next(
        entry
        for name, entry in facts["glyphs"].items()
        if name.startswith("qsUtter.alternate.") and ".en-y" in name
    )
    carried = {"qsPea.full": facts["glyphs"]["qsMay"], "qsTea.full": alternate}
    assert carried["qsPea.full"].get("isolated") and alternate.get("traits") and alternate.get("bitmap")
    (tmp_path / "mini").mkdir()
    path = glyph_facts.write(tmp_path / "mini", {**facts, "glyphs": {**facts["glyphs"], **carried}})
    font = tmp_path / "mini" / MINI_FONT.name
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
