"""Glyph records drawn for the tests that hand the kern stage, the compile or a check cells of their own, through `ams draw` (`minting.draw`), and the names of a rune's marker copies."""

from __future__ import annotations

from collections.abc import Iterable

from engine.pipeline.minting import draw, reachable_cells
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, marker_glyph_name
from engine.pipeline.table import DecisionTable


def mint_cell_glyphs(spec: ResolvedSpec, decision: DecisionTable) -> dict[CellId, GlyphRecord]:
    """The glyph record of every settled cell the table reaches whose rune the spec models, named by its cell label, in label order (`draw`)."""
    return draw(spec, reachable_cells(spec, decision)).glyphs["cells"]


def realized(spec: ResolvedSpec, cells: Iterable[CellId]) -> dict[CellId, GlyphRecord]:
    """The glyph record of each of `cells`, drawn by its plan and named by its label, in label order (`draw`)."""
    return draw(spec, cells).glyphs["cells"]


def mint_raw_glyphs(
    spec: ResolvedSpec,
) -> tuple[dict[CellId, GlyphRecord], dict[CellId, GlyphRecord], dict[str, str]]:
    """The bare cmap glyphs, each keyed under the stance `cmap`, the marker, locked and ss10 copies, and each letter with its ss10 copy (`draw`)."""
    drawn = draw(spec)
    return drawn.glyphs["bare"], drawn.glyphs["copies"], drawn.ss10_copies


def marker_states(rune_name: str, features: tuple[str, ...]) -> dict[str, frozenset[str]]:
    """Each marker glyph name of the rune, mapped to the set of features it stands for: one entry per non-empty subset of `features`, as the font builder names the marker copies (`marker_states` in `engine/build-blood/markers.blood`)."""
    states: dict[str, frozenset[str]] = {}
    for mask in range(1, 1 << len(features)):
        active = frozenset(feature for index, feature in enumerate(features) if mask & (1 << index))
        states[marker_glyph_name(rune_name, active)] = active
    return states
