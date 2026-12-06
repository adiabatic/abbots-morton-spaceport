"""Serialization at the kernel interface between the Python pipeline and the Rust kernel (`engine/kernel-rs/`): the resolved-spec dump the kernel reads, and the kern request its kern break collection reads beside it.

The resolved-spec dump (`spec_json` / `spec_of`, the bytes `spec_bytes` hands `build-tables` through a pipe, and the file wrappers `write_spec` / `read_spec`) carries a whole `model.ResolvedSpec` through canonical JSON and back. What the kernel writes back, the tables and the windows artifact, `table` reads.

Canonical means byte-reproducible. Every dataclass field is written, defaults included and `None` as `null`. Separators are compact and the output is ASCII. Mappings keep their iteration order and are never key-sorted, because collection order in a resolved spec affects settlement: stance declaration order ranks the stances `policy.order` omits, exit declaration order is the final tiebreak's last key, and a rune's policy lists are gathered in declaration order. The resolved membership sets (the values of `Policy.groups` and `ScriptRegistry.predicate_classes`) are `frozenset`s and have no order, so they are written sorted to keep the dump stable across runs.

The codec walks `dataclasses.fields` and the resolved type hints, so a field added to `model.py` enters the dump with no edit here. A type the codec has no rule for, or a value whose runtime type does not match its declared type, raises at dump time instead of being dropped. `Provenance` is the one type written by hand, as `[file, path]`. A field whose metadata sets `model.KERNEL_FIELD` to False is the one kind the codec skips (`_kernel_fields`): the dump leaves it out and a parsed dump gives it its default. Those are the fields `model.py` marks with `KERNEL_FIELD: False`, which its module docstring lists, so none of them reaches a byte the crate reads.

The dump includes the prose fields (`ductus`, `notes`, `why`) verbatim even though settlement does not read them, so a dump read back through this module reproduces the spec `spec_load` built, less the fields the codec skips.

The kern request (`kern_request_json`, format `KERN_REQUEST_FORMAT`) is the second document: what the kern stage hands the crate's `resolve-kern` beside the dump (`kernel_exec.resolve_kern`). It carries the kern records the dump leaves out (`kern_payload`), the cells the stage meets with their glyph records, each configuration's join table path and the cells its windows head lists beside a boundary, the letters' ss10 copies, and for the crate's `kern-inventory` (`kernel_exec.kern_inventory`) the inventory section (`inventory_section`); `engine/kernel-rs/src/kern_input.rs` lays it out and parses it, and its `kern-echo` must reproduce this text byte for byte (`engine/test_kernel_io.py`). Its records go through the same codec, in the same canonical form. No table hash, reuse key or stamp reads it, so a kern edit still changes no byte the table build reads.

The canned-answer document (`settle_answers_json`, format `SETTLE_ANSWERS_FORMAT`) is what `kern-inventory` settles texts from in place of the kernel when a test hands it a stand-in settler's answers.

The ligature outgoing request (`outgoing_request_json`, format `OUTGOING_REQUEST_FORMAT`) is what the crate's `ligature-outgoing` reads beside the dump (`kernel_exec.ligature_outgoing`): each mapped ligature stance's `outgoing:` declaration as its rune file states it (`OutgoingMapping`), which the dump does not carry, and the configurations to check. `engine/kernel-rs/src/outgoing_request.rs` lays it out and parses it, and the same module reads the canned-answer document `ligature-outgoing` settles windows from in place of the kernel (`outgoing_answers_json`, format `OUTGOING_ANSWERS_FORMAT`).
"""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from engine.pipeline.model import (
    KERNEL_FIELD,
    CellId,
    GlyphRecord,
    KernBlock,
    KernGlyph,
    KernGroup,
    Provenance,
    ResolvedSpec,
    ScriptRegistry,
)

SPEC_FORMAT = "ams-spec/1"
KERN_REQUEST_FORMAT = "ams-kern-request/1"

_NONE_TYPE = type(None)
_HINTS: dict[Any, dict[str, Any]] = {}


def _hints(cls: Any) -> dict[str, Any]:
    cached = _HINTS.get(cls)
    if cached is None:
        cached = typing.get_type_hints(cls)
        _HINTS[cls] = cached
    return cached


def _kernel_fields(cls: Any) -> list[dataclasses.Field]:
    """Returns the dataclass's fields the dump carries, in declaration order: every field but one whose metadata sets `KERNEL_FIELD` to False."""
    return [field for field in dataclasses.fields(cls) if field.metadata.get(KERNEL_FIELD, True)]


def _optional_member(hint: Any) -> Any:
    """Returns the non-None member of an optional hint, or None when the hint is not a union. Raises TypeError for any other union, because the codec has no rule for choosing which member a value belongs to."""
    if typing.get_origin(hint) not in (types.UnionType, typing.Union):
        return None
    members = typing.get_args(hint)
    named = [member for member in members if member is not _NONE_TYPE]
    if len(named) != 1 or len(named) != len(members) - 1:
        raise TypeError(f"kernel_io has no rule for the union {hint!r}")
    return named[0]


def _mismatch(hint: Any, value: Any) -> TypeError:
    return TypeError(f"kernel_io: a {type(value).__name__} does not fit the declared {hint!r}")


def _unserializable(hint: Any) -> TypeError:
    return TypeError(f"kernel_io has no rule for the type {hint!r}")


def _encode(hint: Any, value: Any) -> Any:
    member = _optional_member(hint)
    if member is not None:
        return None if value is None else _encode(member, value)
    origin = typing.get_origin(hint)
    if origin is None:
        if dataclasses.is_dataclass(hint):
            cls: Any = hint
            if not isinstance(value, cls):
                raise _mismatch(hint, value)
            if hint is Provenance:
                return [value.file, value.path]
            hints = _hints(hint)
            return {
                field.name: _encode(hints[field.name], getattr(value, field.name))
                for field in _kernel_fields(hint)
            }
        if hint is bool or hint is str:
            if not isinstance(value, hint):
                raise _mismatch(hint, value)
            return value
        if hint is int:
            if not isinstance(value, int) or isinstance(value, bool):
                raise _mismatch(hint, value)
            return value
        raise _unserializable(hint)
    args = typing.get_args(hint)
    if origin is tuple:
        if not isinstance(value, tuple):
            raise _mismatch(hint, value)
        if len(args) == 2 and args[1] is Ellipsis:
            return [_encode(args[0], item) for item in value]
        if len(args) != len(value):
            raise _mismatch(hint, value)
        return [_encode(arg, item) for arg, item in zip(args, value)]
    if origin is frozenset:
        if not isinstance(value, frozenset):
            raise _mismatch(hint, value)
        return sorted(_encode(args[0], item) for item in value)
    if origin is Mapping or origin is dict:
        if not isinstance(value, Mapping):
            raise _mismatch(hint, value)
        if args[0] is not str:
            raise _unserializable(hint)
        for key in value:
            if not isinstance(key, str):
                raise _mismatch(hint, key)
        return {key: _encode(args[1], item) for key, item in value.items()}
    raise _unserializable(hint)


def _decode(hint: Any, value: Any) -> Any:
    member = _optional_member(hint)
    if member is not None:
        return None if value is None else _decode(member, value)
    origin = typing.get_origin(hint)
    if origin is None:
        if dataclasses.is_dataclass(hint):
            cls: Any = hint
            if hint is Provenance:
                if not isinstance(value, list) or len(value) != 2:
                    raise ValueError(f"kernel_io: a provenance is a [file, path] pair, not {value!r}")
                return Provenance(_decode(str, value[0]), _decode(str, value[1]))
            if not isinstance(value, dict):
                raise ValueError(
                    f"kernel_io: a {cls.__name__} is a JSON object, not a {type(value).__name__}"
                )
            hints = _hints(hint)
            names = [field.name for field in _kernel_fields(hint)]
            if set(value) != set(names):
                raise ValueError(f"kernel_io: a {cls.__name__} carries exactly the fields {sorted(names)}")
            return cls(**{name: _decode(hints[name], value[name]) for name in names})
        if hint is bool or hint is str:
            if not isinstance(value, hint):
                raise ValueError(f"kernel_io: expected {hint.__name__}, got {type(value).__name__}")
            return value
        if hint is int:
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"kernel_io: expected int, got {type(value).__name__}")
            return value
        raise _unserializable(hint)
    args = typing.get_args(hint)
    if origin is tuple:
        if not isinstance(value, list):
            raise ValueError(f"kernel_io: expected a JSON array for {hint!r}, got {type(value).__name__}")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(args[0], item) for item in value)
        if len(args) != len(value):
            raise ValueError(f"kernel_io: {hint!r} takes {len(args)} entries, got {len(value)}")
        return tuple(_decode(arg, item) for arg, item in zip(args, value))
    if origin is frozenset:
        if not isinstance(value, list):
            raise ValueError(f"kernel_io: expected a JSON array for {hint!r}, got {type(value).__name__}")
        return frozenset(_decode(args[0], item) for item in value)
    if origin is Mapping or origin is dict:
        if not isinstance(value, dict):
            raise ValueError(f"kernel_io: expected a JSON object for {hint!r}, got {type(value).__name__}")
        if args[0] is not str:
            raise _unserializable(hint)
        return {key: _decode(args[1], item) for key, item in value.items()}
    raise _unserializable(hint)


def registry_payload(registry: ScriptRegistry) -> Any:
    """Returns the script registry in the dump's form, for hashing what the crate reads of it (`run_build.memo_structure_stamp`)."""
    return _encode(ScriptRegistry, registry)


def spec_json(spec: ResolvedSpec) -> str:
    """Returns the canonical dump of a resolved spec, `{"format": SPEC_FORMAT, "runes": ..., "registry": ...}`. Two calls on one spec return identical text, and a spec read back through `spec_of` dumps to the same text. The crate's `spec-echo` must reproduce this text byte for byte (`engine/test_kernel_io.py`). Raises TypeError when a field's declared type or runtime value has no codec rule, so a `model.py` change the codec cannot handle fails here instead of producing a dump with a field missing."""
    return json.dumps({"format": SPEC_FORMAT, **_encode(ResolvedSpec, spec)}, separators=(",", ":"))


def spec_of(text: str) -> ResolvedSpec:
    """Parses a `spec_json` dump back into the dataclass tree, with the container types `model.py` declares: tuples, frozensets, and dicts in the dump's key order. Raises ValueError when the format marker is missing or wrong, or when a record's fields are not exactly its dataclass's fields, so a dump from an older `model.py` fails instead of loading partially."""
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError(f"not an {SPEC_FORMAT} dump: the text is not a JSON object")
    if payload.get("format") != SPEC_FORMAT:
        raise ValueError(f"not an {SPEC_FORMAT} dump: format marker is {payload.get('format')!r}")
    return _decode(ResolvedSpec, {key: item for key, item in payload.items() if key != "format"})


def spec_bytes(spec: ResolvedSpec) -> bytes:
    """Returns the canonical dump with a trailing newline as UTF-8 bytes: what `write_spec` writes and what `kernel_exec.build_table_files` hands `build-tables` through an inherited pipe. The dump is ASCII, so the encoding changes no byte."""
    return (spec_json(spec) + "\n").encode("utf-8")


def write_spec(spec: ResolvedSpec, path: Path) -> None:
    """Writes `spec_bytes`, the canonical dump as plain text with a trailing newline, so a file holds exactly what `build-tables` reads through its pipe. It is not gzipped like the artifacts under `engine/out/`, so it can be read with grep and diff."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(spec_bytes(spec))


def read_spec(path: Path) -> ResolvedSpec:
    """The `write_spec` inverse. Raises OSError when the file is absent and ValueError when its contents are not a dump this build understands."""
    return spec_of(path.read_text())


def kern_payload(spec: ResolvedSpec) -> dict[str, Any]:
    """Returns the kern records the dump leaves out, the kern request's `kern`: whether the spec is narrowed, each rune's `KernBlock` in the spec's rune order, each kern glyph (`KernGlyph`) in the registry's order and each kern group (`KernGroup`) in the glyph file's order, through the dump's codec."""
    return {
        "narrowed": spec.narrowed,
        "runes": {name: _encode(KernBlock, rune.kern) for name, rune in spec.runes.items()},
        "kern_glyphs": {name: _encode(KernGlyph, glyph) for name, glyph in spec.kern_glyphs.items()},
        "kern_groups": {name: _encode(KernGroup, group) for name, group in spec.kern_groups.items()},
    }


def _cell_glyph(cell: CellId, record: GlyphRecord) -> dict[str, Any]:
    return {
        "cell": [cell.rune, cell.stance, cell.entry, cell.exit, list(cell.adjustments)],
        "record": _encode(GlyphRecord, record),
    }


def inventory_section(
    words: Sequence[Sequence[int]], marks: Mapping[str, int], stamp: Mapping[str, str]
) -> dict[str, Any]:
    """Returns the kern request's inventory section, what `kern-inventory` reads beside the kern stage's inputs: the Manual's words as code point lists (`kern_inventory.manual_words`), each kern glyph's code point in the order of `marks`, which the crate requires to be the spec's kern glyphs in their order (`kern_inventory.glyph_codepoints`), and the stamp the document carries, its `tables` and `manual` (`kern_inventory.inventory_stamp`)."""
    return {
        "words": [list(word) for word in words],
        "marks": dict(marks),
        "stamp": {"tables": stamp["tables"], "manual": stamp["manual"]},
    }


def kern_request_json(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[tuple[str, str, Mapping[str, Collection[str] | None] | None]],
    ss10: Sequence[tuple[str, int]],
    inventory: Mapping[str, Any] | None = None,
) -> str:
    """Returns the kern request, `{"format": KERN_REQUEST_FORMAT, "kern": ..., "cells": ..., "realized": ..., "tables": ..., "ss10": ..., "inventory": ...}`, in the dump's canonical form: the spec's kern records (`kern_payload`); each minted cell with its glyph record, in the order of the stage's glyph mapping, and each overlay source cell the stage realized; each configuration as `(config, joins, beside)`, its join table's path and the label sets of its windows head by key, each written sorted and None as `null`, or None for a configuration handed a join table alone; each ss10 copy as `(copy, cell index)`; and the inventory section (`inventory_section`), None for a resolution. `engine/kernel-rs/src/kern_input.rs` gives the layout."""
    return json.dumps(
        {
            "format": KERN_REQUEST_FORMAT,
            "kern": kern_payload(spec),
            "cells": [_cell_glyph(cell, record) for cell, record in cells],
            "realized": [_cell_glyph(cell, record) for cell, record in realized],
            "tables": [
                {
                    "config": config,
                    "joins": joins,
                    "beside": (
                        None
                        if beside is None
                        else {
                            key: None if labels is None else sorted(labels) for key, labels in beside.items()
                        }
                    ),
                }
                for config, joins, beside in tables
            ],
            "ss10": [[copy, index] for copy, index in ss10],
            "inventory": inventory,
        },
        separators=(",", ":"),
    )


def kern_request_bytes(
    spec: ResolvedSpec,
    cells: Sequence[tuple[CellId, GlyphRecord]],
    realized: Sequence[tuple[CellId, GlyphRecord]],
    tables: Sequence[tuple[str, str, Mapping[str, Collection[str] | None] | None]],
    ss10: Sequence[tuple[str, int]],
    inventory: Mapping[str, Any] | None = None,
) -> bytes:
    """Returns `kern_request_json` with a trailing newline as UTF-8 bytes, what `kernel_exec.resolve_kern` and `kernel_exec.kern_inventory` hand the crate on its standard input. The request is ASCII, so the encoding changes no byte."""
    return (kern_request_json(spec, cells, realized, tables, ss10, inventory) + "\n").encode("utf-8")


SETTLE_ANSWERS_FORMAT = "ams-settle-answers/1"
SETTLE_UNLISTED = ("refused", "error")
"""What a canned-answer document answers for a text it does not list: a refusal, as a test's stand-in settler does, or an error that fails the run, as a recorded settlement wants."""

SettleAnswer = tuple[str | None, Sequence[int], Sequence[CellId | str] | None]
"""One canned answer: the configuration it answers under (None for every one), the text's code points, and its slots (a letter's cell or a boundary's label), or None for a refusal."""


def settle_answers_json(answers: Iterable[SettleAnswer], *, unlisted: str) -> str:
    """Returns the canned-answer document `kern-inventory --settle-answers=` reads in place of settling texts (`engine/kernel-rs/src/kern_input.rs`, `parse_settle_answers`): `{"format": SETTLE_ANSWERS_FORMAT, "unlisted": ..., "answers": [[config, [codepoint, ...], slots], ...]}`, a cell written `[rune, stance, entry, exit, [adjustments]]` and a boundary as its label. Raises ValueError for an `unlisted` outside `SETTLE_UNLISTED`."""
    if unlisted not in SETTLE_UNLISTED:
        raise ValueError(f"unlisted is {unlisted!r}, not one of {SETTLE_UNLISTED}")

    def slot(value: CellId | str) -> Any:
        if isinstance(value, str):
            return value
        return [value.rune, value.stance, value.entry, value.exit, list(value.adjustments)]

    return json.dumps(
        {
            "format": SETTLE_ANSWERS_FORMAT,
            "unlisted": unlisted,
            "answers": [
                [config, list(text), None if slots is None else [slot(one) for one in slots]]
                for config, text, slots in answers
            ],
        },
        separators=(",", ":"),
    )


OUTGOING_REQUEST_FORMAT = "ams-outgoing-request/1"
OUTGOING_ANSWERS_FORMAT = "ams-outgoing-answers/1"


@dataclasses.dataclass(frozen=True)
class OutgoingMapping:
    """One mapped ligature stance as the ligature outgoing request carries it: the ligature and the stance, by the spec's rune and stance keys; `source`, the trailing component's stance its `outgoing:` declaration names, or None where it names none, which the crate reads as the trailing component's first stance; the declaration's `exceptions` keys, in its order; and its `replacements`, each excepted source policy path with the local record that stands for it."""

    ligature: str
    stance: str
    source: str | None = None
    exceptions: tuple[str, ...] = ()
    replacements: tuple[tuple[str, str], ...] = ()


def outgoing_request_json(mappings: Sequence[OutgoingMapping], configs: Sequence[str]) -> str:
    """Returns the ligature outgoing request, `{"format": OUTGOING_REQUEST_FORMAT, "configs": [...], "mappings": [...]}`, in the dump's canonical form: the configurations to check, each a token in `--configs=` form, in the order the check visits them, and each mapping (`OutgoingMapping`) as `{"ligature":…,"stance":…,"source":…,"exceptions":[…],"replacements":{…}}`, in the spec's rune and stance order. `engine/kernel-rs/src/outgoing_request.rs` gives the layout."""
    return json.dumps(
        {
            "format": OUTGOING_REQUEST_FORMAT,
            "configs": list(configs),
            "mappings": [
                {
                    "ligature": mapping.ligature,
                    "stance": mapping.stance,
                    "source": mapping.source,
                    "exceptions": list(mapping.exceptions),
                    "replacements": dict(mapping.replacements),
                }
                for mapping in mappings
            ],
        },
        separators=(",", ":"),
    )


OutgoingAnswers = Sequence[Sequence[tuple[Sequence[str] | None, Sequence[str] | None]]]
"""The canned answers of a ligature outgoing check: for each mapping and each configuration, the case results of the windows in the check's order under the actual projection and under the expected one, each list None where it answers nothing."""


def outgoing_answers_json(answers: OutgoingAnswers) -> str:
    """Returns the canned-answer document `ligature-outgoing --settle-answers=` reads in place of settling windows (`engine/kernel-rs/src/outgoing_request.rs`, `parse_answers`): `{"format": OUTGOING_ANSWERS_FORMAT, "answers": [[[actual, expected], …], …]}`, each half a list of case results or null. A case result, in the document's own format, is a settled record as seven tab-separated fields (rune, stance, entry, exit, comma-joined adjustments, junction, extension, with an empty field for a missing height) or a refusal object `{"raise": bucket, "message": text}`, which that file's `case_outcome` reads."""
    return json.dumps(
        {
            "format": OUTGOING_ANSWERS_FORMAT,
            "answers": [
                [[None if half is None else list(half) for half in pair] for pair in configs]
                for configs in answers
            ],
        },
        separators=(",", ":"),
    )
