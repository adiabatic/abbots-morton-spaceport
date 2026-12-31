"""Tests that the sweep's facts hold every cell of the one table, whichever configuration's texts reach it, with the anchors of each cell's glyph."""

import json

import pytest

from engine.fixtures import drawn_glyphs
from engine.pipeline import table
from engine.test_combined_sweep import STAMP, build
from engine.test_sweep_boundary import one_driver as one_driver
from engine.tools import sweep_facts_exec, sweep_run_exec


@pytest.mark.usefixtures("one_driver")
def test_the_facts_hold_every_cell_of_the_table_and_its_glyph_s_anchors(tmp_path):
    """The facts' cells are every cell the table reaches under any combination of its sets, each named as minting names its glyph, and a cell's glyph that has an entry or an exit has its anchors in the facts. A cell the facts leave out with its anchors fails units the sweep runs; one left out of `cells` alone changes no unit, as the sweep falls back to the label, which names the glyph."""
    built = build(tmp_path)
    _, decision = table.read_windows_head(built.out)
    minted = drawn_glyphs.mint_cell_glyphs(built.spec, decision)
    output = sweep_facts_exec.sweep_facts(
        tmp_path / "facts.json", built.out / sweep_run_exec.FONT_NAME, built.spec, built.out, STAMP, None
    )
    facts = json.loads(output.read_text())
    assert sorted(name for _, name in facts["cells"]) == sorted(record.name for record in minted.values())
    anchors = dict(zip(facts["glyphs"], facts["anchors"], strict=True))
    for record in minted.values():
        entry, exit_ = anchors[record.name]
        assert (entry is None, exit_ is None) == (record.entry is None, record.exit is None), record.name
