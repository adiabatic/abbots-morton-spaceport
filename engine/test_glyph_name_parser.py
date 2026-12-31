"""The pin checker's glyph-name parser (`GlyphName.parse` in `engine/sweep-blood/glyph_name.blood`, run through `ams sweep parse-glyph-names`) against the names the build mints for the live spec: every cell label (`settlement.cell_label`) with each of `ADJUSTMENTS`, the raw glyphs and their locked, ss10 and marker copies, and a cosmetic copy. The sweep package's own tests hold the parser to fixed names; these hold it to the naming functions of `engine/pipeline`, which the package does not import."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.fixtures import drawn_glyphs, surface
from engine.fixtures.inventory_check import ss10_copy_name
from engine.pipeline.model import CellId, cosmetic_copy_name, locked_glyph_name
from engine.fixtures.settlement import cell_label
from engine.pipeline.spec_load import load_default_spec
from engine.tools import ams_program

ADJUSTMENTS = (
    (),
    ("en-ext-1",),
    ("locked",),
    ("ex-con-2", "locked", "ex-ext-1"),
    ("ex-bind-padded-left-1",),
    ("en-bind-low-bend", "en-con-1"),
)


@pytest.fixture(scope="module")
def spec():
    return load_default_spec()


def _parsed(names: list[str]) -> list[SimpleNamespace]:
    """Each name's parse, in one run of `ams sweep parse-glyph-names`; a name the parser refuses fails the test with its message."""
    ams_program.ensure_built()
    lines = "".join(json.dumps(name) + "\n" for name in names).encode()
    parses = json.loads(ams_program.output("sweep", ["parse-glyph-names", "-"], stdin=lines))["names"]
    assert len(parses) == len(names)
    assert [parse["error"] for parse in parses if "error" in parse] == []
    return [SimpleNamespace(**parse) for parse in parses]


def test_every_cell_label_parses_back_to_its_cell(spec):
    features = surface._all_features(spec)
    cells = [
        (rune, cell, adjustments)
        for rune in spec.runes
        for cell in surface.enumerate_cells(spec, rune, features)
        for adjustments in ADJUSTMENTS
    ]
    names = [
        cell_label(spec, CellId(cell.rune, cell.stance, cell.entry, cell.exit, adjustments))
        for _rune, cell, adjustments in cells
    ]
    assert len(names) > 1000
    for (rune, cell, adjustments), name in zip(cells, _parsed(names)):
        assert name.base == rune
        assert name.stance == cell.stance
        assert name.entry == (None if cell.entry is None else spec.registry.y_of(cell.entry))
        assert name.exit == (None if cell.exit is None else spec.registry.y_of(cell.exit))
        assert tuple(name.adjustments) == adjustments
        assert name.locked == ("locked" in adjustments)
        assert name.features == []


def test_raw_glyphs_and_their_copies_parse_as_raw(spec):
    expected: list[tuple[str, str, bool, frozenset[str] | None]] = []
    for rune in spec.runes:
        for name, locked in ((rune, False), (locked_glyph_name(rune), True), (ss10_copy_name(rune), False)):
            expected.append((name, rune, locked, None))
        for marker, active in drawn_glyphs.marker_states(rune, ("ss03", "ss05")).items():
            for name, locked in ((marker, False), (locked_glyph_name(marker), True)):
                expected.append((name, rune, locked, frozenset(active)))
    for (name, rune, locked, active), parsed in zip(expected, _parsed([name for name, *_ in expected])):
        assert (parsed.base, parsed.stance, parsed.locked) == (rune, None, locked), name
        if active is not None:
            assert set(parsed.features) == active, name


def test_a_cosmetic_copy_parses_as_its_cell_with_the_set():
    (parsed,) = _parsed([cosmetic_copy_name("qsOwe.sole.locked", "ss06")])
    assert (parsed.base, parsed.stance, parsed.adjustments, parsed.features, parsed.locked) == (
        "qsOwe",
        "sole",
        ["locked"],
        ["ss06"],
        True,
    )
