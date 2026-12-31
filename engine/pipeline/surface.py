"""Cell enumeration, for the tests that hold the rune files to what a stance offers. Each side's options are its declared rows plus `none`, filtered by pairings, `require`, and unlocks. Pairings constrain two-sided cells only. One-sided and isolated cells always exist unless `require` removes them. `check_cell_bindings` warns about a `cells:` row that no enumerable cell matches. The plan a cell is drawn by is the font builder's (`resolve_cell` in `engine/build-blood/surface.blood`)."""

from __future__ import annotations

import warnings

from engine.pipeline.model import (
    CellId,
    Height,
    ResolvedSpec,
    Stance,
    SurfaceRow,
    Unlock,
)
from engine.pipeline.spec_load import SpecError, SpecWarning


def _all_features(spec: ResolvedSpec) -> frozenset[str]:
    return frozenset(spec.registry.features)


def effective_rows(
    spec: ResolvedSpec, rune: str, stance: str, features: frozenset[str] | None = None
) -> tuple[dict[str, SurfaceRow], dict[str, SurfaceRow], dict[tuple[str, Height | None], tuple[Unlock, ...]]]:
    """Return the declared rows plus the unlock-added rows active under `features` (None means every registered feature), as (entries, exits, granted). `granted` maps ("entry" or "exit", height) to the unlock records that gate that row. Its height may be None, so a caller can look up a side the cell does not use and get no records."""
    if features is None:
        features = _all_features(spec)
    stance_obj = spec.runes[rune].stances[stance]
    entries = dict(stance_obj.surface.entries)
    exits = dict(stance_obj.surface.exits)
    granted: dict[tuple[str, Height | None], list[Unlock]] = {}
    for unlock in stance_obj.surface.unlocks:
        if unlock.feature not in features:
            continue
        for side, height, rows in (("entry", unlock.entry, entries), ("exit", unlock.exit, exits)):
            if height is None:
                continue
            if height not in rows:
                rows[height] = _synthesized_row(spec, stance_obj, side, height, unlock)
            granted.setdefault((side, height), []).append(unlock)
    return entries, exits, {key: tuple(records) for key, records in granted.items()}


def _synthesized_row(
    spec: ResolvedSpec, stance: Stance, side: str, height: str, unlock: Unlock
) -> SurfaceRow:
    y = spec.registry.heights[height]
    row = stance.bitmap.row_for_y(y)
    ink = _ink_columns(row or "")
    if not ink:
        raise SpecError(
            unlock.provenance.file if unlock.provenance else "<unknown>",
            unlock.provenance.path if unlock.provenance else "",
            f"unlock adds a {side} at {height!r} but the base bitmap has no ink at y={y}, so no anchor x can be derived by convention",
        )
    x = min(ink) if side == "entry" else max(ink) + 1
    return SurfaceRow(height=height, x=x, provenance=unlock.provenance)


def enumerate_cells_with_unlocks(
    spec: ResolvedSpec, rune: str, features: frozenset[str] = frozenset()
) -> tuple[tuple[CellId, tuple[Unlock, ...]], ...]:
    rune_obj = spec.runes[rune]
    out: list[tuple[CellId, tuple[Unlock, ...]]] = []
    for stance_name, stance in rune_obj.stances.items():
        entries, exits, granted = effective_rows(spec, rune, stance_name, features)
        pairing_grants: dict[tuple[str, str], list[Unlock]] = {}
        for unlock in stance.surface.unlocks:
            if unlock.pairing is not None and unlock.feature in features:
                key = (unlock.pairing.entry, unlock.pairing.exit)
                pairing_grants.setdefault(key, []).append(unlock)
        entry_options = [height for height, row in entries.items() if row.selectable] + [None]
        exit_options = list(exits) + [None]
        require = stance.surface.require
        for entry in entry_options:
            if entry is None and "entry" in require:
                continue
            for exit_ in exit_options:
                if exit_ is None and "exit" in require:
                    continue
                tags: list[Unlock] = []
                if entry is not None and exit_ is not None:
                    grants = pairing_grants.get((entry, exit_), [])
                    if grants:
                        tags.extend(grants)
                    else:
                        pairings = stance.surface.pairings
                        if pairings.only is not None and not any(
                            pair.entry == entry and pair.exit == exit_ for pair in pairings.only
                        ):
                            continue
                        if any(pair.entry == entry and pair.exit == exit_ for pair in pairings.never):
                            continue
                row_tags = granted.get(("entry", entry), ()) + granted.get(("exit", exit_), ())
                out.append((CellId(rune, stance_name, entry, exit_, ()), tuple(row_tags) + tuple(tags)))
    return tuple(out)


def enumerate_cells(
    spec: ResolvedSpec, rune: str, features: frozenset[str] = frozenset()
) -> tuple[CellId, ...]:
    return tuple(cell for cell, _tags in enumerate_cells_with_unlocks(spec, rune, features))


def _matches_state(token: str, side: str | None, declared: dict[str, SurfaceRow]) -> bool:
    if token == "none":
        return side is None
    if token.endswith("-unjoined"):
        return side is None and token.removesuffix("-unjoined") in declared
    return side == token


def _ink_columns(row: str) -> list[int]:
    return [column for column, pixel in enumerate(row) if pixel == "#"]


def check_cell_bindings(spec: ResolvedSpec) -> None:
    """Warns about explicit cells: rows matching no enumerable cell under any feature configuration. Tests are its users: one holds the live rune files to it, which nothing else checks."""
    for rune_name, rune_obj in spec.runes.items():
        cells = set()
        for cell in enumerate_cells(spec, rune_name, _all_features(spec)):
            cells.add((cell.stance, cell.entry, cell.exit))
        for stance_name, stance in rune_obj.stances.items():
            entries, exits, _granted = effective_rows(spec, rune_name, stance_name, None)
            for binding in stance.surface.cells:
                matched = any(
                    stance_key == stance_name
                    and _matches_state(binding.entry, entry, entries)
                    and _matches_state(binding.exit, exit_, exits)
                    for stance_key, entry, exit_ in cells
                )
                if not matched:
                    where = binding.provenance or rune_name
                    warnings.warn(
                        f"{where}: explicit cells: row ({binding.entry}, {binding.exit}) matches no enumerable cell",
                        SpecWarning,
                        stacklevel=2,
                    )
