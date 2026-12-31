"""The glyph records `ams draw` draws, for what works on glyphs outside a build: the review server's kern routes (`engine/review/kern_routes.py`), which try a kern edit over the build's tables before any build does, and the tests that hand the kern stage or the compile cells of their own. `draw` runs `ams draw` (`engine/build-blood/draw.blood`, whose opening comment specifies the request and the answer) over the spec's dump (`kernel_exec._spec_dump`) and decodes its glyphs strictly, so every glyph is drawn by the functions that draw a build's. A refusal, the program's exit 1, raises `DrawError` with its message, and an answer outside the specification `DrawAnswerError`; a program that is missing or does not answer raises `ams_program.RunError`, which both of those are."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, kernel_exec, kernel_io, table
from engine.pipeline.defects import Defect
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program

REQUEST_FORMAT = "ams-draw-request/1"
ANSWER_FORMAT = "ams-draw/1"
GLYPH_GROUPS = ("cells", "bare", "copies", "cosmetic", "variation", "dots", "realized")
RECORD_KEYS = (
    "name",
    "bitmap",
    "y_offset",
    "entry",
    "exit",
    "entry_curs_only",
    "advance_width",
    "exit_ink_y",
    "convention_exempt",
    "safety_checks",
    "provenance",
)
CONTACT_KEYS = ("errors", "blessed")

# What a contact check reads beside the cells: the allow-list's signatures, the join table (its path, the table, or None for none), and the checks, each a mapping from kerned break to value.
Contact = tuple[Iterable[str], Path | JoinTable | None, Sequence[Mapping[tuple[CellId, CellId], int]]]


class DrawError(ams_program.RunError):
    """The program refused the request or the spec, with its message."""


class DrawAnswerError(ams_program.RunError):
    """The program answered something other than what `engine/build-blood/draw.blood` specifies, or failed other than by refusing its input."""


@dataclass(frozen=True)
class Drawn:
    """A decoded answer: every glyph drawn by group, each a mapping from cell to record in minting order, `glyphs["realized"]` holding the isolated cell of each letter with an ss10 copy that the cells drawn do not hold; each letter's ss10 copy and each copy's source cell; each cosmetic set's substitutions and each cosmetic copy's source cell; each variation selector's sequences by code point; and each contact check's errors and blessed findings, or None where the request asked for no check."""

    glyphs: dict[str, dict[CellId, GlyphRecord]]
    ss10_copies: dict[str, str]
    ss10_sources: dict[str, CellId]
    cosmetic_sources: dict[str, CellId]
    cosmetic_substitutions: dict[str, dict[str, str]]
    variation_sequences: dict[int, dict[int, str]]
    contact: tuple[tuple[tuple[Defect, ...], tuple[Defect, ...]], ...] | None


def _cell_row(cell: CellId) -> list[Any]:
    return [cell.rune, cell.stance, cell.entry, cell.exit, list(cell.adjustments)]


def _refuse(what: str, value: object) -> DrawAnswerError:
    return DrawAnswerError(
        f"the build binary answered {what} that is not what draw.blood specifies: {value!r:.200}"
    )


def _object(value: object, keys: Sequence[str], what: str) -> dict[str, Any]:
    if not isinstance(value, dict) or tuple(value) != tuple(keys):
        raise _refuse(what, value)
    return value


def _string(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise _refuse(what, value)
    return value


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _refuse(what, value)
    return tuple(_string(item, what) for item in value)


def _integer(value: object, what: str) -> int:
    if type(value) is not int:
        raise _refuse(what, value)
    return value


def _optional_integer(value: object, what: str) -> int | None:
    return None if value is None else _integer(value, what)


def _point(value: object, what: str) -> tuple[int, int] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2:
        raise _refuse(what, value)
    return (_integer(value[0], what), _integer(value[1], what))


def _cell(value: object) -> CellId:
    if not isinstance(value, list) or len(value) != 5:
        raise _refuse("a cell", value)
    rune, stance, entry, exit_, adjustments = value
    return CellId(
        _string(rune, "a cell's rune"),
        _string(stance, "a cell's stance"),
        None if entry is None else _string(entry, "a cell's entry"),
        None if exit_ is None else _string(exit_, "a cell's exit"),
        _strings(adjustments, "a cell's adjustments"),
    )


def _record(value: object) -> GlyphRecord:
    fields = _object(value, RECORD_KEYS, "a glyph record")
    checks = fields["safety_checks"]
    if not isinstance(checks, list) or not all(
        isinstance(check, list) and len(check) == 2 for check in checks
    ):
        raise _refuse("safety checks", checks)
    return GlyphRecord(
        name=_string(fields["name"], "a glyph's name"),
        bitmap=_strings(fields["bitmap"], "a glyph's bitmap"),
        y_offset=_integer(fields["y_offset"], "a glyph's y_offset"),
        entry=_point(fields["entry"], "an entry anchor"),
        exit=_point(fields["exit"], "an exit anchor"),
        entry_curs_only=_point(fields["entry_curs_only"], "a coverage-only entry"),
        advance_width=_optional_integer(fields["advance_width"], "an advance width"),
        exit_ink_y=_optional_integer(fields["exit_ink_y"], "an exit ink row"),
        convention_exempt=_strings(fields["convention_exempt"], "the exempt sides"),
        safety_checks=tuple(
            (_string(side, "a safety check"), _string(height, "a safety check")) for side, height in checks
        ),
        provenance=_string(fields["provenance"], "a glyph's provenance"),
    )


def _records(value: object, group: str) -> dict[CellId, GlyphRecord]:
    if not isinstance(value, list):
        raise _refuse(f"the {group} glyphs", value)
    records: dict[CellId, GlyphRecord] = {}
    for item in value:
        entry = _object(item, ("cell", "record"), f"a glyph of {group}")
        cell = _cell(entry["cell"])
        if cell in records:
            raise _refuse(f"a cell twice among {group}", entry["cell"])
        records[cell] = _record(entry["record"])
    return records


def _defects(value: object, what: str) -> tuple[Defect, ...]:
    if not isinstance(value, list):
        raise _refuse(what, value)
    found: list[Defect] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 3:
            raise _refuse(what, item)
        code, signature, message = _strings(item, what)
        found.append(Defect(code, signature, message))
    return tuple(found)


def _string_map(value: object, what: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise _refuse(what, value)
    return {_string(key, what): _string(item, what) for key, item in value.items()}


def _sources(value: object, what: str) -> dict[str, CellId]:
    if not isinstance(value, dict):
        raise _refuse(what, value)
    return {_string(copy, what): _cell(cell) for copy, cell in value.items()}


def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object of an answer, from the pairs `json.loads` hands its `object_pairs_hook`. Raises ValueError for one that holds a key twice, of which a plain read keeps the last value alone."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("an object holds a key twice")
    return fields


def _report(value: object) -> tuple[tuple[Defect, ...], tuple[Defect, ...]]:
    if not isinstance(value, dict) or tuple(value) != CONTACT_KEYS:
        raise _refuse("a contact check", value)
    return _defects(value["errors"], "errors"), _defects(value["blessed"], "blessed findings")


def parse_answer(stdout: bytes) -> Any:
    """The answer's one line of JSON, parsed, or `DrawAnswerError` for text that is not one line of JSON, one with an object that holds a key twice among them."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        return json.loads(text, object_pairs_hook=unique_fields)
    except ValueError as error:
        raise DrawAnswerError(f"the build binary answered draw with text that is not JSON: {error}") from None


def decode_minted(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The glyph fields of an answer, `glyphs` to `variation_sequences`, as `Drawn`'s fields of the same names, which a glyph chain's answer has too (`engine/build-blood/glyph_chain.blood`), raising `DrawAnswerError` for any the specification does not allow, a code point that a selector maps twice among them."""
    groups = _object(fields["glyphs"], GLYPH_GROUPS, "the glyphs")
    glyphs = {group: _records(groups[group], group) for group in GLYPH_GROUPS}
    substitutions = fields["cosmetic_substitutions"]
    if not isinstance(substitutions, dict):
        raise _refuse("cosmetic substitutions", substitutions)
    sequences: dict[int, dict[int, str]] = {}
    if not isinstance(fields["variation_sequences"], list):
        raise _refuse("variation sequences", fields["variation_sequences"])
    for item in fields["variation_sequences"]:
        if not isinstance(item, list) or len(item) != 2 or not isinstance(item[1], list):
            raise _refuse("a variation selector", item)
        selector = _integer(item[0], "a selector")
        mapped: dict[int, str] = {}
        for pair in item[1]:
            if not isinstance(pair, list) or len(pair) != 2:
                raise _refuse("a variation sequence", pair)
            codepoint = _integer(pair[0], "a code point")
            if codepoint in mapped:
                raise _refuse("a code point twice in one selector", item)
            mapped[codepoint] = _string(pair[1], "a glyph")
        if selector in sequences:
            raise _refuse("a selector twice", item)
        sequences[selector] = mapped
    return {
        "glyphs": glyphs,
        "ss10_copies": _string_map(fields["ss10_copies"], "the ss10 copies"),
        "ss10_sources": _sources(fields["ss10_sources"], "the ss10 copies' sources"),
        "cosmetic_sources": _sources(fields["cosmetic_sources"], "the cosmetic copies' sources"),
        "cosmetic_substitutions": {
            _string(feature, "a cosmetic set"): _string_map(pairs, "a cosmetic set's substitutions")
            for feature, pairs in substitutions.items()
        },
        "variation_sequences": sequences,
    }


def spec_extras(spec: ResolvedSpec) -> dict[str, Any]:
    """The request fields `kern`, `cosmetic` and `variation_sequences`, which hold what the spec dump leaves out and minting reads: the kern records (`kernel_io.kern_payload`), each rune's cosmetic records, and the registry's variation selectors. A glyph chain's request holds them too."""
    return {
        "kern": kernel_io.kern_payload(spec),
        "cosmetic": {
            name: [
                {
                    "feature": record.feature,
                    "stance": record.stance,
                    "bitmap": list(record.bitmap.rows),
                    "y_offset": record.bitmap.y_offset,
                }
                for record in rune.cosmetic
            ]
            for name, rune in spec.runes.items()
            if rune.cosmetic
        },
        "variation_sequences": [
            {"selector": selector, "fonts": list(entry.fonts), "runes": dict(entry.runes)}
            for selector, entry in spec.registry.variation_sequences.items()
        ],
    }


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
                    [[_cell_row(left), _cell_row(right), by] for (left, right), by in check.items()]
                    for check in checks
                ],
            }
        request = {
            "format": REQUEST_FORMAT,
            **spec_extras(spec),
            "cells": [_cell_row(cell) for cell in cells],
            "contact": asked,
        }
        (directory / "request.json").write_text(json.dumps(request) + "\n")
        finished = build_exec.invoke(["draw", str(dump), str(directory / "request.json")])
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise DrawError(errors.strip().removeprefix(build_exec.ERROR_PREFIX))
    if finished.returncode != 0 or errors:
        raise DrawAnswerError(f"the build binary exited {finished.returncode} on draw: {errors.strip()}")
    answer = parse_answer(finished.stdout)
    if not isinstance(answer, dict) or answer.get("format") != ANSWER_FORMAT or "contact" not in answer:
        raise _refuse("an answer", answer)
    reports = answer["contact"]
    if (contact is None) != (reports is None) or reports is not None and not isinstance(reports, list):
        raise _refuse("contact checks", reports)
    fields = {key: value for key, value in answer.items() if key not in ("format", "contact")}
    return Drawn(
        **decode_minted(fields),
        contact=None if reports is None else tuple(_report(report) for report in reports),
    )


def reachable_cells(spec: ResolvedSpec, decision: DecisionTable) -> list[CellId]:
    """Every settled cell the table reaches whose rune the spec models."""
    return [cell for cell in decision.reachable_cells() if cell.rune in spec.runes]
