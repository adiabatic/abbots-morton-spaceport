"""The glyph records a build compiles, minted in Python for what works on them outside a build: the review server's kern routes (`engine/review/kern_routes.py`), which try a kern edit over the build's tables before any build does, and the tests that compile a fixture. A build mints them in the build crate (`engine/build-rs/src/mint.rs`), which engine/test_glyph_chain_exec.py holds these functions to."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from engine.pipeline import geometry, surface
from engine.pipeline.glyph_chain_exec import RAW_STANCE
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    ResolvedSpec,
    locked_glyph_name,
    marker_glyph_name,
    relevant_marker_features,
    ss10_copy_name,
)
from engine.pipeline.settle import cell_label
from engine.pipeline.table import DecisionTable


def marker_states(rune_name: str, features: tuple[str, ...]) -> dict[str, frozenset[str]]:
    """Each marker glyph name of the rune, mapped to the set of features it stands for: one entry per non-empty subset of `features`."""
    states: dict[str, frozenset[str]] = {}
    for mask in range(1, 1 << len(features)):
        active = frozenset(feature for index, feature in enumerate(features) if mask & (1 << index))
        states[marker_glyph_name(rune_name, active)] = active
    return states


def mint_cell_glyphs(
    spec: ResolvedSpec, tables: Mapping[str, DecisionTable | tuple[DecisionTable, ...]]
) -> dict[CellId, GlyphRecord]:
    """Return the glyph record of every settled cell the tables reach whose rune the spec models, named by its cell label, in label order, as the build crate mints them for the build (`engine/build-rs/src/mint.rs`, which engine/test_glyph_chain_exec.py holds these minting functions to)."""
    cells: set[CellId] = set()
    for entry in tables.values():
        decision = entry[0] if isinstance(entry, (tuple, list)) else entry
        cells.update(cell for cell in decision.reachable_cells() if cell.rune in spec.runes)
    glyphs: dict[CellId, GlyphRecord] = {}
    for cell in sorted(cells, key=lambda c: cell_label(spec, c)):
        plan = surface.resolve_cell(spec, cell)
        name = cell_label(spec, cell)
        if len(name.encode()) > geometry.MAX_GLYPH_NAME_BYTES:
            raise RuntimeError(f"cell label {name!r} exceeds {geometry.MAX_GLYPH_NAME_BYTES} bytes")
        glyphs[cell] = geometry.realize(spec, plan, name=name)
    return glyphs


def mint_raw_glyphs(
    spec: ResolvedSpec,
) -> tuple[dict[CellId, GlyphRecord], dict[CellId, GlyphRecord], dict[str, str]]:
    """Return the bare cmap glyphs, the marker, locked and ss10 copies, and the map from raw name to ss10 copy name for the ss10 input substitution lookup. Raw glyphs are keyed under the synthetic `RAW_STANCE` so they never collide with a reachable settled cell that happens to be the isolated cell. Only letter runes with a code point get ss10 copies: ligature runes never appear in a cmap buffer, and boundary tokens are not runes. Every rune and every marker copy gets a locked copy, the ZWNJ lock's output for it, whether or not the rune has an entry."""
    bare: dict[CellId, GlyphRecord] = {}
    copies: dict[CellId, GlyphRecord] = {}
    ss10_copies: dict[str, str] = {}
    for rune_name, rune in spec.runes.items():
        isolated = geometry.isolated_cell(spec, rune_name)
        record = geometry.realize(spec, surface.resolve_cell(spec, isolated), name=rune_name)
        stripped = replace(record, entry=None, exit=None, entry_curs_only=None, safety_checks=())
        key = CellId(rune_name, RAW_STANCE, None, None, ())
        bare[key] = stripped

        if not rune.sequence and rune.codepoint is not None:
            copy_name = ss10_copy_name(rune_name)
            copies[CellId(rune_name, RAW_STANCE, None, None, ("ss10",))] = replace(stripped, name=copy_name)
            ss10_copies[rune_name] = copy_name

        live_names = [rune_name]
        for marker_name in marker_states(rune_name, relevant_marker_features(spec, rune_name)):
            copies[CellId(marker_name, RAW_STANCE, None, None, ())] = replace(stripped, name=marker_name)
            live_names.append(marker_name)
        for raw_name in live_names:
            copy_name = locked_glyph_name(raw_name)
            copies[CellId(rune_name, RAW_STANCE, None, None, ("locked", raw_name))] = replace(
                stripped, name=copy_name
            )
    return bare, copies, ss10_copies
