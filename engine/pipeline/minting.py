"""The glyph records `ams draw` draws, for what works on glyphs outside a build: the review server's kern routes (`engine/review/kern_routes.py`), which try a kern edit over the build's tables before any build does, and the tests that hand the kern stage or the compile cells of their own. `draw` runs `ams draw` (`engine/build-blood/draw.blood`, whose opening comment specifies the request and the answer) over the spec's dump (`kernel_exec._spec_dump`) and decodes its glyphs as a glyph chain's are decoded (`glyph_chain_exec.decode_minted`), so every glyph is drawn by the functions that draw a build's. A refusal, the binary's exit 1, raises `glyph_chain_exec.GlyphChainError` with its message, and an answer outside the specification `glyph_chain_exec.GlyphChainAnswerError`; a binary that is missing or does not answer raises `ams_program.RunError`."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, glyph_chain_exec, kernel_exec, table
from engine.pipeline.defects import Defect
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec, marker_glyph_name
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program

REQUEST_FORMAT = "ams-draw-request/1"
ANSWER_FORMAT = "ams-draw/1"
CONTACT_KEYS = ("errors", "blessed")

# What a contact check reads beside the cells: the allow-list's signatures, the join table (its path, the table, or None for none), and the checks, each a mapping from kerned break to value.
Contact = tuple[Iterable[str], Path | JoinTable | None, Sequence[Mapping[tuple[CellId, CellId], int]]]


@dataclass(frozen=True)
class Drawn:
    """A decoded answer: the glyph fields `glyph_chain_exec.GlyphChain` has, `glyphs["realized"]` holding the isolated cell of each letter with an ss10 copy that the cells drawn do not hold, and each contact check's errors and blessed findings, or None where the request asked for no check."""

    glyphs: dict[str, dict[CellId, GlyphRecord]]
    ss10_copies: dict[str, str]
    ss10_sources: dict[str, CellId]
    cosmetic_sources: dict[str, CellId]
    cosmetic_substitutions: dict[str, dict[str, str]]
    variation_sequences: dict[int, dict[int, str]]
    contact: tuple[tuple[tuple[Defect, ...], tuple[Defect, ...]], ...] | None


def _cell(cell: CellId) -> list[Any]:
    return [cell.rune, cell.stance, cell.entry, cell.exit, list(cell.adjustments)]


def _refuse(what: str, value: object) -> glyph_chain_exec.GlyphChainAnswerError:
    return glyph_chain_exec.GlyphChainAnswerError(
        f"the build binary answered {what} that is not what draw.blood specifies: {value!r:.200}"
    )


def _report(value: object) -> tuple[tuple[Defect, ...], tuple[Defect, ...]]:
    if not isinstance(value, dict) or tuple(value) != CONTACT_KEYS:
        raise _refuse("a contact check", value)
    return glyph_chain_exec._defects(value["errors"], "errors"), glyph_chain_exec._defects(
        value["blessed"], "blessed findings"
    )


def draw(
    spec: ResolvedSpec, cells: Iterable[CellId] = (), *, contact: Contact | None = None, build: bool = True
) -> Drawn:
    """Draw `cells` as settled cells, with the bare glyphs, their copies, the cosmetic copies and the glyphs the variation sequences select, as a glyph chain mints them over a table that reaches exactly those cells, and make the contact checks `contact` asks for as the defect gates check a build's kerned breaks. With `build` false the binary a build left runs and no compiler does, as the review server's kern routes ask, and one its sources no longer build is refused (`ams_program.require_same_code`)."""
    if build:
        ams_program.ensure_built()
    else:
        ams_program.require_same_code()
    dump = kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        asked = None
        if contact is not None:
            allow, joins, checks = contact
            if isinstance(joins, JoinTable):
                (directory / "joins.tsv").write_text(table.join_tsv(joins))
                joins = directory / "joins.tsv"
            asked = {
                "allow": sorted(allow),
                "joins": None if joins is None else str(joins),
                "checks": [
                    [[_cell(left), _cell(right), by] for (left, right), by in check.items()]
                    for check in checks
                ],
            }
        request = {
            "format": REQUEST_FORMAT,
            **glyph_chain_exec.spec_extras(spec),
            "cells": [_cell(cell) for cell in cells],
            "contact": asked,
        }
        (directory / "request.json").write_text(json.dumps(request) + "\n")
        finished = build_exec.invoke(["draw", str(dump), str(directory / "request.json")])
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise glyph_chain_exec.GlyphChainError(errors.strip().removeprefix(build_exec.ERROR_PREFIX))
    if finished.returncode != 0 or errors:
        raise glyph_chain_exec.GlyphChainAnswerError(
            f"the build binary exited {finished.returncode} on draw: {errors.strip()}"
        )
    answer = glyph_chain_exec.parse_answer(finished.stdout)
    if not isinstance(answer, dict) or answer.get("format") != ANSWER_FORMAT or "contact" not in answer:
        raise _refuse("an answer", answer)
    reports = answer["contact"]
    if (contact is None) != (reports is None) or reports is not None and not isinstance(reports, list):
        raise _refuse("contact checks", reports)
    fields = {key: value for key, value in answer.items() if key not in ("format", "contact")}
    return Drawn(
        **glyph_chain_exec.decode_minted(fields),
        contact=None if reports is None else tuple(_report(report) for report in reports),
    )


def reachable_cells(spec: ResolvedSpec, decision: DecisionTable) -> list[CellId]:
    """Every settled cell the table reaches whose rune the spec models."""
    return [cell for cell in decision.reachable_cells() if cell.rune in spec.runes]


def mint_cell_glyphs(spec: ResolvedSpec, decision: DecisionTable) -> dict[CellId, GlyphRecord]:
    """The glyph record of every settled cell the table reaches whose rune the spec models, named by its cell label, in label order (`draw`)."""
    return draw(spec, reachable_cells(spec, decision)).glyphs["cells"]


def realized(spec: ResolvedSpec, cells: Iterable[CellId]) -> dict[CellId, GlyphRecord]:
    """The glyph record of each of `cells`, drawn by its plan and named by its label, in label order (`draw`)."""
    return draw(spec, cells).glyphs["cells"]


def mint_raw_glyphs(
    spec: ResolvedSpec,
) -> tuple[dict[CellId, GlyphRecord], dict[CellId, GlyphRecord], dict[str, str]]:
    """The bare cmap glyphs, keyed under `glyph_chain_exec.RAW_STANCE`, the marker, locked and ss10 copies, and each letter with its ss10 copy (`draw`)."""
    drawn = draw(spec)
    return drawn.glyphs["bare"], drawn.glyphs["copies"], drawn.ss10_copies


def marker_states(rune_name: str, features: tuple[str, ...]) -> dict[str, frozenset[str]]:
    """Each marker glyph name of the rune, mapped to the set of features it stands for: one entry per non-empty subset of `features`, as the font builder names the marker copies (`marker_states` in `engine/build-blood/markers.blood`)."""
    states: dict[str, frozenset[str]] = {}
    for mask in range(1, 1 << len(features)):
        active = frozenset(feature for index, feature in enumerate(features) if mask & (1 << index))
        states[marker_glyph_name(rune_name, active)] = active
    return states
