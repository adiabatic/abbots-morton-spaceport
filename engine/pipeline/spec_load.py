"""Load the rune files and the script registry into a `ResolvedSpec`. Loading runs schema validation, the Python lints (stance and motion naming, the reserved `sole` name, ductus parity, no `right.then` on refusals, no prefer `over:` without a `cell:`, the right-side `then:` chain depth cap, `kern:` as the file's last key, every drawing in a height class, families in code-point order, one extend or contract record per shape, no `word:` condition without a `why:`, registry and reference checks), left-condition `bitmap:` resolution, predicate-class evaluation, rune-local group resolution, the right-facing ligature omissions held to their ledger (`_check_ligature_omissions`), the kern records' reference checks (`_check_kern`), ligature outgoing inheritance, and left-facing ligature expansion.

A rune's `kern:` block becomes its `Rune.kern` (`model.KernBlock`), which the kernel's spec dump leaves out. Ligature outgoing inheritance records which trailing stance each ligature stance takes its kern records from (`KernBlock.inherits`); `engine/pipeline/kern.py` applies them.

Schema validation uses a cached Draft 2020-12 validator over the JSON Schema files under engine/schema/, with strict YAML integers and a closed schema vocabulary. Every error carries the YAML file, key path, and line. Errors are collected within each loading stage, and a stage that found any raises them together as one SpecError.

The alphabet switch, `AMS_RUNES` (`RUNES_ENV`), narrows `load_default_spec` to a small alphabet for the fault kit (`narrowed`). Everything that reads the alphabet reads it from the spec, `alphabet.ALPHABET` included, every stamp over a build carries the switch's token while it is set (`alphabet_token`), and the entry points that write the live tree refuse it outside the kit (`small_alphabet_refusal`). A spec the switch narrows to fewer runes than the store holds carries `model.ResolvedSpec.narrowed`, which the kern stage reads and no dump or stamp does, so the kern stage leaves stale records to the whole alphabet's build (`engine/pipeline/kern.py`'s **Errors.** paragraph).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import warnings
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping, NoReturn, Sequence
from urllib.parse import quote, unquote

import yaml
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry
from referencing.exceptions import NoSuchResource

from engine.pipeline.model import (
    RIGHT_CHAIN_CAP,
    Bitmap,
    BoundaryToken,
    COSMETIC_OVERLAY,
    CellBinding,
    Condition,
    CosmeticRecord,
    FamilyInfo,
    FeatureInfo,
    GlyphRecord,
    KernBlock,
    KernFollower,
    KernGlyph,
    KernGroup,
    KernRecord,
    Pairing,
    Pairings,
    Policy,
    PolicyRecord,
    Provenance,
    ResolvedSpec,
    Rune,
    ScriptRegistry,
    Stance,
    Stub,
    Surface,
    SurfaceRow,
    Unlock,
    VariationSelector,
    When,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
DEFAULT_RUNES_DIR = REPO_ROOT / "glyph_data" / "runes"
DEFAULT_REGISTRY_PATH = REPO_ROOT / "glyph_data" / "script.yaml"
DEFAULT_SCHEMA_DIR = REPO_ROOT / "engine" / "schema"
# The glyph file the registry's kern glyphs are drawn in and keep their `kern:` lists in (`_load_kern_glyphs`).
DEFAULT_KERN_GLYPHS_PATH = REPO_ROOT / "glyph_data" / "punctuation.yaml"
# The ledger of right-facing ligature omissions the checkout's own rune store is held to (`_check_ligature_omissions`), and the keys of each entry.
DEFAULT_LIGATURE_OMISSIONS_PATH = REPO_ROOT / "engine" / "ligature-omissions.yaml"
_OMISSION_KEYS = ("rune", "record", "selector", "lead", "ligature")
# The keys a kern glyph's record may carry: its drawing, its kern records, and the Latin kern rules' tags. An `advance_width`, a composite's parts or a mark's keys would give it an advance or an ink position `_load_kern_glyphs` does not compute.
_KERN_GLYPH_KEYS = frozenset({"bitmap", "y_offset", "kern", "kerning"})
# The top-level key of that glyph file that holds the kern groups (`_load_kern_groups`).
KERN_GROUPS_KEY = "kern_groups"
# The namer dot's two glyphs (`labels.BOUNDARY_GLYPH_NAMES`), which the registry lists as kern glyphs together.
_NAMER_DOT_GLYPHS = frozenset({"periodcentered", "periodcentered.lowered"})
RUNES_ENV = "AMS_RUNES"
CYCLE_RUN_ENV = "AMS_CYCLE_RUN"
FAULT_KIT_RUN = "fault-kit"
ALPHABET_LABEL = "alphabet"

FORBIDDEN_ID_PATTERN = re.compile(r"(before|after|noentry|noexit|nonjoining|ss[0-9])")

SOLE_NAME = "sole"
_KEY_TYPE_ERROR = "keys must be strings"
# Past every code point, so a family the registry lacks sorts after every family it has (`_Linter._family_order_key`).
_NO_CODEPOINT = 0x110000
# Each height class's drawing: its row count and `y_offset`. A Short letter spans y 0 to 5, a Tall one y 0 to 8, and a Deep one y -3 to 5. The `height_class` predicate classes read it, and `_Linter._lint_height_class` holds each drawing a rune authors to one of them.
HEIGHT_CLASSES = {"short": (6, 0), "tall": (9, 0), "deep": (9, -3)}

_NAMING_RULE = "stance IDs and motion names describe pen motions, never neighbors, boundaries, or features, except that a single-stance rune names its only stance and only motion 'sole' (a reserved name; the pen-motion label lives in the ductus prose)"
_WORD_RULE = "a join is decided by the two letters that bound it, never by where a letter sits in its word: name the neighbors in left: and right: instead. A word: condition stands only where The Manual mandates word-position treatment, and then the record carries the user's why: citing it"
_WINDOW_RULE = "refuse and require records must be decidable one position to the left of the rune they constrain, so right.then is forbidden on them"
_OVER_RULE = "a prefer's over: names the candidates its cell: outranks, so over: takes effect only beside a cell: and needs one"
_CAP_WORDS = {1: "one", 2: "two", 3: "three", 4: "four"}
_KERN_LAST_RULE = "kern: is the last key of a rune file, so the kern editor can rewrite the block from its first line to the end of the file without touching anything before it"
_CHAIN_RULE = f"a right-side then: chain may reach at most {_CAP_WORDS[RIGHT_CHAIN_CAP]} letters past the immediate right neighbor — the depth-{RIGHT_CHAIN_CAP + 1} window edge, counting hops carried by except: entries"


@dataclass(frozen=True)
class SpecIssue:
    file: str
    path: str
    message: str
    line: int | None = None

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}" if self.line is not None else self.file
        at = f" at {self.path}" if self.path else ""
        return f"{where}{at}: {self.message}"


class SpecError(Exception):
    def __init__(
        self,
        file: str,
        path: str,
        message: str,
        line: int | None = None,
        issues: tuple[SpecIssue, ...] | None = None,
    ):
        if issues is None:
            issues = (SpecIssue(file, path, message, line),)
        self.issues = tuple(issues)
        super().__init__("\n".join(str(issue) for issue in self.issues))

    @classmethod
    def from_issues(cls, issues: list[SpecIssue] | tuple[SpecIssue, ...]) -> "SpecError":
        ordered = tuple(issues)
        first = ordered[0]
        return cls(first.file, first.path, first.message, first.line, issues=ordered)


class SpecWarning(UserWarning):
    pass


def _strict_integer(_checker: object, value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _deny_schema_retrieval(uri: str) -> NoReturn:
    raise NoSuchResource(ref=uri)


_STRICT_VALIDATOR = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _strict_integer),
)


def _schema_path(parts: Iterable[str | int]) -> str:
    path = ""
    for part in parts:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{part}" if path else part
    return path


class _SchemaValidator:
    """Adapt Draft 2020-12 errors to YAML paths while checking the project's closed schema vocabulary and root-local references before any record is validated."""

    VALIDATOR = _STRICT_VALIDATOR

    _KEYWORDS = frozenset(
        {
            "type",
            "enum",
            "const",
            "pattern",
            "minimum",
            "items",
            "minItems",
            "maxItems",
            "minProperties",
            "properties",
            "patternProperties",
            "additionalProperties",
            "required",
            "propertyNames",
            "allOf",
            "anyOf",
            "oneOf",
            "not",
            "if",
            "then",
            "$ref",
            "$defs",
        }
    )
    _ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
    _IGNORED = _ANNOTATIONS
    _TYPES = frozenset({"object", "array", "string", "integer", "boolean"})
    _SCHEMA_MAPS = frozenset({"$defs", "properties", "patternProperties"})
    _SCHEMA_ARRAYS = frozenset({"allOf", "anyOf", "oneOf"})
    _SCHEMA_VALUES = frozenset({"items", "additionalProperties", "propertyNames", "not", "if", "then"})

    def __init__(self, schema: dict, schema_name: str):
        self.schema = schema
        self.schema_name = schema_name
        self._root_schema = schema
        self._definitions: dict[str, _SchemaValidator] = {}
        self._check_schema_contract()
        # A referenced root keeps this validator's integer type checker when it carries no dialect annotation.
        runtime_schema = {key: value for key, value in schema.items() if key != "$schema"}
        self._validator = self.VALIDATOR(runtime_schema, registry=Registry(retrieve=_deny_schema_retrieval))

    def _check_schema_contract(self) -> None:
        schema_paths: set[tuple[str | int, ...]] = set()
        references: list[str] = []

        def walk(schema: object, path: tuple[str | int, ...]) -> None:
            if not isinstance(schema, (dict, bool)):
                return
            schema_paths.add(path)
            if isinstance(schema, bool):
                return
            for keyword, value in schema.items():
                if keyword not in self._KEYWORDS and keyword not in self._IGNORED:
                    raise ValueError(f"{self.schema_name}: unsupported JSON Schema keyword {keyword!r}")
                if keyword == "type" and (not isinstance(value, str) or value not in self._TYPES):
                    raise ValueError(f"{self.schema_name}: unsupported type {value!r}")
                if keyword in {"$id", "$schema"} and path:
                    raise ValueError(f"{self.schema_name}: {keyword} is supported only at the schema root")
                if keyword == "$schema" and value != Draft202012Validator.META_SCHEMA["$id"]:
                    raise ValueError(f"{self.schema_name}: $schema must name JSON Schema Draft 2020-12")
                if keyword == "$ref" and isinstance(value, str):
                    references.append(value)
                elif keyword in self._SCHEMA_MAPS and isinstance(value, dict):
                    for name, child in value.items():
                        walk(child, (*path, keyword, name))
                elif keyword in self._SCHEMA_ARRAYS and isinstance(value, list):
                    for index, child in enumerate(value):
                        walk(child, (*path, keyword, index))
                elif keyword in self._SCHEMA_VALUES:
                    walk(value, (*path, keyword))

        walk(self.schema, ())
        try:
            self.VALIDATOR.check_schema(self.schema)
        except SchemaError as error:
            raise ValueError(f"{self.schema_name}: invalid JSON Schema: {error.message}") from error
        for reference in references:
            if reference != "#" and not reference.startswith("#/"):
                raise ValueError(
                    f"{self.schema_name}: only root-local JSON Pointer $refs are supported: {reference!r}"
                )
            target: object = self.schema
            target_path: list[str | int] = []
            fragment = unquote(reference[1:])
            for token in fragment[1:].split("/") if fragment else ():
                token = token.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict) and token in target:
                    target = target[token]
                    target_path.append(token)
                elif isinstance(target, list) and token.isdigit() and int(token) < len(target):
                    index = int(token)
                    target = target[index]
                    target_path.append(index)
                else:
                    raise ValueError(f"{self.schema_name}: dangling $ref {reference!r}")
            if tuple(target_path) not in schema_paths:
                raise ValueError(f"{self.schema_name}: $ref {reference!r} does not name a schema")

    def for_definition(self, name: str) -> "_SchemaValidator":
        if name not in self._root_schema.get("$defs", {}):
            raise ValueError(f"{self.schema_name}: unknown schema definition {name!r}")
        if name not in self._definitions:
            pointer = quote(name.replace("~", "~0").replace("/", "~1"), safe="")
            selected = object.__new__(_SchemaValidator)
            selected.schema = {"$ref": f"#/$defs/{pointer}"}
            selected.schema_name = self.schema_name
            selected._root_schema = self._root_schema
            selected._definitions = self._definitions
            selected._validator = self._validator.evolve(schema=selected.schema)
            self._definitions[name] = selected
        return self._definitions[name]

    def check(self, value: object) -> list[tuple[str, str]]:
        errors: list[tuple[str, str]] = []

        def check_keys(item: object, path: str) -> None:
            if isinstance(item, dict):
                for key, child in item.items():
                    key_path = f"{path}.{key}" if path else str(key)
                    if not isinstance(key, str):
                        errors.append((key_path, f"{_KEY_TYPE_ERROR}, got {key!r}"))
                    check_keys(child, key_path)
            elif isinstance(item, list):
                for index, child in enumerate(item):
                    check_keys(child, f"{path}[{index}]")

        check_keys(value, "")
        if errors:
            return errors
        for error in self._validator.iter_errors(value):
            errors.extend(self._diagnostics(error, value))
        return list(dict.fromkeys(errors))

    def _diagnostics(self, error: ValidationError, value: object) -> list[tuple[str, str]]:
        parts = list(error.absolute_path)
        instance = error.instance
        document_value = value
        for part in parts:
            if isinstance(document_value, dict):
                document_value = document_value[part]
            elif isinstance(document_value, list) and isinstance(part, int):
                document_value = document_value[part]
        if isinstance(document_value, dict) and isinstance(instance, str) and instance in document_value:
            parts.append(instance)
        path = _schema_path(parts)
        keyword = error.validator
        limit = error.validator_value
        if keyword == "required" and isinstance(instance, dict) and isinstance(limit, list):
            return [
                (_schema_path((*parts, key)), f"missing required key {key!r}")
                for key in limit
                if key not in instance
            ]
        if (
            keyword == "additionalProperties"
            and limit is False
            and isinstance(instance, dict)
            and isinstance(error.schema, dict)
        ):
            properties = error.schema.get("properties", {})
            patterns = error.schema.get("patternProperties", {})
            known = sorted(set(properties) | set(patterns))
            return [
                (
                    _schema_path((*parts, key)),
                    f"unknown key {key!r} (closed vocabulary; expected one of {known})",
                )
                for key in instance
                if key not in properties and not any(re.search(pattern, key) for pattern in patterns)
            ]
        if keyword == "type":
            message = f"expected {limit}, got {type(instance).__name__} ({instance!r})"
        elif keyword == "const":
            message = f"must be {limit!r}, got {instance!r}"
        elif keyword == "enum":
            message = f"must be one of {limit}, got {instance!r}"
        elif keyword == "pattern":
            message = f"{instance!r} does not match required pattern {limit!r}"
        elif keyword == "minimum":
            message = f"must be >= {limit}, got {instance}"
        elif keyword == "minItems":
            message = f"must have at least {limit} items"
        elif keyword == "maxItems":
            message = f"must have at most {limit} items"
        elif keyword == "minProperties":
            message = f"must have at least {limit} keys"
        elif keyword == "anyOf":
            message = "does not satisfy any permitted alternative"
        elif keyword == "oneOf" and isinstance(limit, list):
            matched = sum(self._validator.evolve(schema=child).is_valid(instance) for child in limit)
            message = f"must satisfy exactly one of {len(limit)} alternatives, matched {matched}"
        elif keyword == "not":
            message = "matches a forbidden form"
        else:
            message = error.message
        return [(path, message)]


def _line_index(
    text: str,
    key_paths: dict[str, str] | None = None,
    key_errors: list[tuple[str, str]] | None = None,
) -> dict[str, int]:
    loader = _SAFE_LOADER(text)
    try:
        root = loader.get_single_node()
    except yaml.YAMLError:
        loader.dispose()
        return {}
    index: dict[str, int] = {}

    def walk(node: yaml.Node, path: str, check_path: str) -> None:
        index.setdefault(path, node.start_mark.line + 1)
        if key_paths is not None and check_path != path:
            key_paths[check_path] = path
        if isinstance(node, yaml.MappingNode):
            for key_node, value_node in node.value:
                if isinstance(key_node, yaml.ScalarNode):
                    spelling = key_node.value
                    key = (
                        spelling
                        if key_node.tag in {"tag:yaml.org,2002:merge", "tag:yaml.org,2002:value"}
                        else loader.construct_object(key_node)
                    )
                else:
                    spelling = text[key_node.start_mark.index : key_node.end_mark.index].strip()
                    key = spelling
                    if key_errors is not None:
                        key_path = f"{path}.{spelling}" if path else spelling
                        key_errors.append((key_path, f"{_KEY_TYPE_ERROR}, got collection key {spelling!r}"))
                child = f"{path}.{spelling}" if path else spelling
                check_child = f"{check_path}.{key}" if check_path else str(key)
                index[child] = key_node.start_mark.line + 1
                walk(value_node, child, check_child)
        elif isinstance(node, yaml.SequenceNode):
            for position, item in enumerate(node.value):
                walk(item, f"{path}[{position}]", f"{check_path}[{position}]")

    try:
        if root is not None:
            walk(root, "", "")
    finally:
        loader.dispose()
    return index


def _line_for(lines: dict[str, int], path: str) -> int | None:
    candidate = path
    while candidate:
        if candidate in lines:
            return lines[candidate]
        trimmed = re.sub(r"(\.[^.\[\]]+|\[\d+\])$", "", candidate)
        if trimmed == candidate:
            break
        candidate = trimmed
    return lines.get("")


class _FileContext:
    def __init__(self, path: Path, issues: list[SpecIssue]):
        try:
            self.file = str(path.relative_to(REPO_ROOT))
        except ValueError:
            self.file = str(path)
        self.issues = issues
        text = path.read_text()
        self.key_paths: dict[str, str] = {}
        key_errors: list[tuple[str, str]] = []
        self.lines = _line_index(text, self.key_paths, key_errors)
        self.data: Any
        if key_errors:
            for key_path, message in key_errors:
                self.error(key_path, message)
            self.data = None
        else:
            self.data = yaml.load(text, Loader=_SAFE_LOADER)

    def error(self, path: str, message: str) -> None:
        path = self.key_paths.get(path, path)
        self.issues.append(SpecIssue(self.file, path, message, _line_for(self.lines, path)))

    def provenance(self, path: str) -> Provenance:
        return Provenance(file=self.file, path=path)


def _as_tuple(value: str | Iterable[str] | None) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(value)


def _condition(raw: dict) -> Condition:
    return Condition(
        family=_as_tuple(raw.get("family")),
        klass=_as_tuple(raw.get("class")),
        stance=_as_tuple(raw.get("stance")),
        joined_at=raw.get("joined_at"),
        stroke=raw.get("stroke"),
        is_token=raw.get("is"),
        except_=tuple(_condition(item) for item in raw.get("except", ())),
        then=_condition(raw["then"]) if raw.get("then") is not None else None,
    )


def _when(raw: dict | None) -> When:
    if not raw:
        return When()
    self_state = raw.get("self") or {}
    return When(
        left=_condition(raw["left"]) if "left" in raw else None,
        right=_condition(raw["right"]) if "right" in raw else None,
        self_entry=self_state.get("entry"),
        self_exit=self_state.get("exit"),
        word=raw.get("word"),
        feature=raw.get("feature"),
    )


def _stub(raw: dict | None) -> Stub | None:
    if raw is None:
        return None
    return Stub(cols=tuple(raw["cols"]), inks_when=raw["inks_when"])


def _bitmap(raw: dict) -> Bitmap:
    return Bitmap(rows=tuple(raw["bitmap"]), y_offset=raw.get("y_offset", 0))


def _cosmetic_steer_message(feature: str) -> str:
    return f"feature {feature!r} is a cosmetic set (`overlay: cosmetic`), which redraws unjoined shapes after joining has settled and never steers a join, so no `when:` condition or unlock may name it"


def _cosmetic_block(rune_name: str, raw: dict, context: _FileContext) -> tuple[CosmeticRecord, ...]:
    """Build a rune's `cosmetic:` records, each with its `cosmetic[index]` provenance."""
    return tuple(
        CosmeticRecord(
            rune=rune_name,
            feature=item["feature"],
            stance=item["stance"],
            bitmap=_bitmap(item),
            provenance=context.provenance(f"cosmetic[{index}]"),
        )
        for index, item in enumerate(raw.get("cosmetic") or ())
    )


def _entry_row(height: str, raw: dict, provenance: Provenance) -> SurfaceRow:
    return SurfaceRow(
        height=height,
        x=raw["x"],
        stroke=raw.get("stroke"),
        joined=raw.get("joined"),
        joined_x=raw.get("joined_x"),
        stub=_stub(raw.get("stub")),
        scope=tuple(_condition(item) for item in raw.get("from", ())),
        selectable=raw.get("selectable", True),
        x_off_convention=raw.get("x_off_convention", False),
        provenance=provenance,
    )


def _exit_row(height: str, raw: dict, provenance: Provenance) -> SurfaceRow:
    return SurfaceRow(
        height=height,
        x=raw["x"],
        stroke=raw.get("stroke"),
        unjoined=raw.get("unjoined"),
        stub=_stub(raw.get("stub")),
        scope=tuple(_condition(item) for item in raw.get("toward", ())),
        ink_y=raw.get("ink_y"),
        x_off_convention=raw.get("x_off_convention", False),
        provenance=provenance,
    )


def _pairing(raw: dict) -> Pairing:
    return Pairing(entry=raw["entry"], exit=raw["exit"])


def _surface(raw: dict | None, context: _FileContext, base_path: str) -> Surface:
    if not raw:
        return Surface()
    pairings_raw = raw.get("pairings") or {}
    return Surface(
        entries={
            height: _entry_row(height, row, context.provenance(f"{base_path}.entries.{height}"))
            for height, row in (raw.get("entries") or {}).items()
        },
        exits={
            height: _exit_row(height, row, context.provenance(f"{base_path}.exits.{height}"))
            for height, row in (raw.get("exits") or {}).items()
        },
        pairings=Pairings(
            never=tuple(_pairing(item) for item in pairings_raw.get("never", ())),
            only=tuple(_pairing(item) for item in pairings_raw["only"]) if "only" in pairings_raw else None,
        ),
        cells=tuple(
            CellBinding(
                entry=item["entry"],
                exit=item["exit"],
                bitmap=item["bitmap"],
                entry_x=item.get("entry_x"),
                exit_x=item.get("exit_x"),
                provenance=context.provenance(f"{base_path}.cells[{index}]"),
            )
            for index, item in enumerate(raw.get("cells", ()))
        ),
        unlocks=tuple(
            Unlock(
                feature=item["feature"],
                entry=item.get("entry"),
                exit=item.get("exit"),
                pairing=_pairing(item["pairing"]) if "pairing" in item else None,
                when=_when(item.get("when")) if item.get("when") else None,
                why=item.get("why"),
                provenance=context.provenance(f"{base_path}.unlocks[{index}]"),
            )
            for index, item in enumerate(raw.get("unlocks", ()))
        ),
        require=tuple(raw.get("require", ())),
    )


_RECORD_KINDS = ("refuse", "prefer", "extend", "contract")
_PAD_LEFT_ROW_KEYS = ("stub", "joined_x", "selectable", "ink_y", "x_off_convention")


def _stance_rows(raw: dict) -> dict[str, dict[str, set[str]]]:
    """Return each stance's entry and exit heights, unlock rows included."""
    rows: dict[str, dict[str, set[str]]] = {}
    for stance_name, stance_raw in (raw.get("stances") or {}).items():
        surface = stance_raw.get("surface") or {}
        entries = set(surface.get("entries") or {})
        exits = set(surface.get("exits") or {})
        for unlock in surface.get("unlocks", ()):
            if unlock.get("entry"):
                entries.add(unlock["entry"])
            if unlock.get("exit"):
                exits.add(unlock["exit"])
        rows[stance_name] = {"entry": entries, "exit": exits}
    return rows


def _policy_record(kind: str, raw: dict, provenance: Provenance) -> PolicyRecord:
    ok = raw.get("ok")
    return PolicyRecord(
        kind=kind,
        when=_when(raw.get("when")),
        id=raw.get("id"),
        stance=raw.get("stance"),
        entry=raw.get("entry"),
        exit=raw.get("exit"),
        cell=raw.get("cell"),
        over=raw.get("over"),
        mode=raw.get("mode"),
        by=raw.get("by"),
        ok=(ok[0], ok[1]) if ok else None,
        bind=raw.get("bind"),
        trim=raw.get("trim"),
        why=raw.get("why"),
        provenance=provenance,
    )


def _resolve_record(context: _FileContext, raw: dict, path: str, provenance: Provenance) -> PolicyRecord:
    """Build a resolve record in the against-a-named-record form, `{against: {rune, id}, when, pick, why}`. The tiebreak form (`at:`) and grouped resolves are designed but not implemented. A resolve's `when:` may not carry `self:`, because the record is consulted where two prefers collided, before any cell at that position is chosen, so there is no self state to read."""
    against_raw = raw.get("against")
    if "at" in raw or against_raw is None:
        context.error(
            path,
            "resolve tiebreak form (at:) and grouped resolves are not yet implemented; only against-a-named-record resolves ({against: {rune, id}, when, pick, why}) are supported",
        )
    if isinstance(raw.get("when"), dict) and "self" in raw["when"]:
        context.error(
            path,
            "self: conditions on a resolve are not yet implemented (a resolve is consulted before any cell at its position is chosen)",
        )
    against = (against_raw["rune"], against_raw.get("id")) if against_raw else None
    return PolicyRecord(
        kind="resolve",
        when=_when(raw.get("when")),
        id=raw.get("id"),
        against=against,
        pick=raw.get("pick"),
        why=raw.get("why"),
        provenance=provenance,
    )


def _kern_follower(raw: dict) -> KernFollower:
    return KernFollower(
        family=_as_tuple(raw.get("family")),
        klass=raw.get("class"),
        stance=raw.get("stance"),
        exit=raw.get("exit"),
        bitmap=raw.get("bitmap"),
        except_=tuple(_kern_follower(item) for item in raw.get("except", ())),
        glyph=_as_tuple(raw.get("glyph")),
    )


def _kern_block(rune_name: str, raw: dict, context: _FileContext) -> KernBlock:
    """Build a rune's `kern:` records, each carrying the rune that holds it and its `kern[index]` provenance. The inheritance map is filled in later, by `_inherit_ligature_outgoing`."""
    return KernBlock(
        records=tuple(
            KernRecord(
                rune=rune_name,
                right=_kern_follower(item["right"]),
                by=item["by"],
                stance=item.get("stance"),
                entry=item.get("entry"),
                bitmap=item.get("bitmap"),
                why=item.get("why"),
                provenance=context.provenance(f"kern[{index}]"),
            )
            for index, item in enumerate(raw.get("kern") or ())
        )
    )


@lru_cache(maxsize=16)
def _schema_from_text(name: str, text: str) -> _SchemaValidator:
    return _SchemaValidator(json.loads(text), name)


def _load_schema(schema_dir: Path, name: str) -> _SchemaValidator:
    path = schema_dir / name
    return _schema_from_text(name, path.read_text())


def _walk_conditions(raw: object, path: str):
    """Yields (path, condition_dict) for every condition object reachable from a when:/scope structure, except: atoms and then: hops included."""
    if isinstance(raw, dict):
        yield path, raw
        for atom_index, atom in enumerate(raw.get("except", ()) or ()):
            yield from _walk_conditions(atom, f"{path}.except[{atom_index}]")
        if isinstance(raw.get("then"), dict):
            yield from _walk_conditions(raw["then"], f"{path}.then")


def _right_chain_reach(raw: dict) -> int:
    """Return how many raw slots past its own slot a right condition's `then:` chains read. A `then:` hop advances one slot. An `except:` entry tests its parent's slot, so its hops count from there."""
    reach = 0
    if isinstance(raw.get("then"), dict):
        reach = max(reach, 1 + _right_chain_reach(raw["then"]))
    for atom in raw.get("except", ()) or ():
        if isinstance(atom, dict):
            reach = max(reach, _right_chain_reach(atom))
    return reach


def _when_conditions(raw: dict | None, path: str):
    if not raw:
        return
    for side in ("left", "right"):
        if isinstance(raw.get(side), dict):
            yield from _walk_conditions(raw[side], f"{path}.{side}")


class _Linter:
    def __init__(
        self,
        context: _FileContext,
        registry_families: dict,
        registry_classes: dict,
        registry_features: set[str],
        cosmetic_features: frozenset[str] = frozenset(),
    ):
        self.context = context
        self.raw = context.data
        self.families = registry_families
        self.classes = registry_classes
        self.features = registry_features
        self.cosmetic_features = cosmetic_features
        policy = self.raw.get("policy")
        self.group_names = set(policy.get("groups") or {}) if isinstance(policy, dict) else set()
        self.stance_rows: dict[str, dict[str, set[str]]] = {}

    def run_shallow(self) -> None:
        """Run the lints that are safe on any document shape. They run even when schema validation already failed, so the design-rule messages always appear beside the schema errors."""
        self._lint_identifiers()
        self._lint_single_stance_name()
        self._lint_single_motion_name()
        self._lint_ductus_parity()
        self._lint_refuse_window_rule()
        self._lint_prefer_over_needs_cell()
        self._lint_right_chain_depth()
        self._lint_kern_is_last()

    def run_deep(self) -> None:
        self.stance_rows = _stance_rows(self.raw)
        self._lint_registry_consistency()
        self._lint_stances()
        self._lint_policy()
        self._lint_cosmetic()
        self._lint_family_order(self.raw, "")
        self._lint_height_class()

    def _lint_height_class(self) -> None:
        """Check that every drawing of the rune, its `mono:` and each stance's `bitmap`, has a height class's row count and `y_offset` (`HEIGHT_CLASSES`), and that each named sibling in a stance's `bitmaps:` has the stance's own, as `_lint_cosmetic` holds a cosmetic drawing to its stance's."""
        named = {shape: name.capitalize() for name, shape in HEIGHT_CLASSES.items()}

        def shape(drawing: dict) -> tuple[int, int]:
            return len(drawing.get("bitmap") or ()), drawing.get("y_offset", 0)

        drawings = [(f"stances.{name}", stance) for name, stance in self._stances().items()]
        if isinstance(self.raw.get("mono"), dict):
            drawings.insert(0, ("mono", self.raw["mono"]))
        for path, drawing in drawings:
            rows, y_offset = shape(drawing)
            if (rows, y_offset) not in named:
                self.context.error(
                    f"{path}.bitmap",
                    f"a drawing of {rows} rows at y_offset {y_offset} has no height class: draw it Short (6 rows), Tall (9 rows) or Deep (9 rows with y_offset: -3)",
                )
        for stance_name, stance_raw in self._stances().items():
            for bitmap_name, drawing in (stance_raw.get("bitmaps") or {}).items():
                if shape(drawing) != shape(stance_raw):
                    rows, y_offset = shape(stance_raw)
                    self.context.error(
                        f"stances.{stance_name}.bitmaps.{bitmap_name}.bitmap",
                        f"a sibling drawing redraws stance {stance_name!r} and keeps its {rows} rows and y_offset {y_offset}; this one has {shape(drawing)[0]} rows at y_offset {shape(drawing)[1]}",
                    )

    def _family_order_key(self, name: object) -> tuple[int, ...]:
        """Return the registry code points of a family's letters, so families sort in code-point order with each ligature right after its lead letter. A name the registry lacks sorts last; `_check_family` reports it."""
        info = self.families.get(name) if isinstance(name, str) else None
        if not isinstance(info, dict):
            return (_NO_CODEPOINT,)
        parts = info.get("sequence") or [name]
        return tuple(int((self.families.get(part) or {}).get("codepoint", _NO_CODEPOINT)) for part in parts)

    def _out_of_order(self, names: Sequence[object]) -> tuple[object, object] | None:
        """Return the first adjacent pair of `names` in descending code-point order, or None when they are in order."""
        for earlier, later in itertools.pairwise(names):
            if self._family_order_key(later) < self._family_order_key(earlier):
                return earlier, later
        return None

    def _lint_family_order(self, node: object, path: str) -> None:
        """Check that every family list is in code-point order, each ligature right after its lead letter, and that every list of conditions orders the entries that name a family by their first family. `sequence:` spells a ligature and keeps its letters' order."""
        if isinstance(node, dict):
            for key, value in node.items():
                child = f"{path}.{key}" if path else str(key)
                if key == "sequence":
                    continue
                if key == "family" and isinstance(value, list):
                    pair = self._out_of_order(value)
                    if pair is not None:
                        ordered = sorted(value, key=self._family_order_key)
                        self.context.error(
                            child,
                            f"family list out of code-point order: {pair[1]} belongs before {pair[0]}; write [{', '.join(map(str, ordered))}], each ligature right after its lead letter",
                        )
                    continue
                self._lint_family_order(value, child)
        elif isinstance(node, list):
            leads = [
                item["family"] if isinstance(item["family"], str) else item["family"][0]
                for item in node
                if isinstance(item, dict) and item.get("family")
            ]
            pair = self._out_of_order(leads)
            if pair is not None:
                self.context.error(
                    path,
                    f"entries out of code-point order: the entry naming {pair[1]} belongs before the one naming {pair[0]}; order the entries that name a family by their first family, each ligature right after its lead letter",
                )
            for index, item in enumerate(node):
                self._lint_family_order(item, f"{path}[{index}]")

    def _stances(self) -> dict[str, dict]:
        stances = self.raw.get("stances")
        if not isinstance(stances, dict):
            return {}
        return {name: value for name, value in stances.items() if isinstance(value, dict)}

    def _lint_identifiers(self) -> None:
        for stance_name, stance_raw in self._stances().items():
            if FORBIDDEN_ID_PATTERN.search(stance_name):
                self.context.error(
                    f"stances.{stance_name}",
                    f"stance ID {stance_name!r} matches the forbidden pattern {FORBIDDEN_ID_PATTERN.pattern}; {_NAMING_RULE}",
                )
            motion = stance_raw.get("motion")
            if isinstance(motion, str) and FORBIDDEN_ID_PATTERN.search(motion):
                self.context.error(
                    f"stances.{stance_name}.motion",
                    f"motion name {motion!r} matches the forbidden pattern {FORBIDDEN_ID_PATTERN.pattern}; {_NAMING_RULE}",
                )
        ductus = self.raw.get("ductus")
        for motion_name in ductus if isinstance(ductus, dict) else ():
            if FORBIDDEN_ID_PATTERN.search(str(motion_name)):
                self.context.error(
                    f"ductus.{motion_name}",
                    f"motion name {motion_name!r} matches the forbidden pattern {FORBIDDEN_ID_PATTERN.pattern}; {_NAMING_RULE}",
                )

    def _lint_single_stance_name(self) -> None:
        keys = list(self._stances())
        if len(keys) == 1 and keys[0] != SOLE_NAME:
            self.context.error(
                f"stances.{keys[0]}",
                f"single-stance rune must name its only stance {SOLE_NAME!r} (the reserved name for one-stance runes; the pen-motion label lives in the ductus prose), not {keys[0]!r}",
            )
        elif len(keys) > 1 and SOLE_NAME in keys:
            self.context.error(
                f"stances.{SOLE_NAME}",
                f"{SOLE_NAME!r} is reserved for the only stance of a single-stance rune; a rune with multiple stances may not use it",
            )

    def _lint_single_motion_name(self) -> None:
        ductus = self.raw.get("ductus")
        keys = list(ductus) if isinstance(ductus, dict) else []
        if len(keys) == 1 and keys[0] != SOLE_NAME:
            self.context.error(
                f"ductus.{keys[0]}",
                f"single-motion ductus must name its only motion {SOLE_NAME!r} (the reserved name for one-motion runes; the pen-motion label lives in the ductus prose), not {keys[0]!r}",
            )
        elif len(keys) > 1 and SOLE_NAME in keys:
            self.context.error(
                f"ductus.{SOLE_NAME}",
                f"{SOLE_NAME!r} is reserved for the only motion of a single-motion ductus; a rune with multiple motions may not use it",
            )

    def _lint_refuse_window_rule(self) -> None:
        policy = self.raw.get("policy")
        refuse = policy.get("refuse") if isinstance(policy, dict) else None
        for index, record in enumerate(refuse if isinstance(refuse, list) else ()):
            if not isinstance(record, dict):
                continue
            when = record.get("when")
            right = when.get("right") if isinstance(when, dict) else None
            if isinstance(right, dict) and "then" in right:
                self.context.error(f"policy.refuse[{index}].when.right.then", _WINDOW_RULE)

    def _lint_prefer_over_needs_cell(self) -> None:
        policy = self.raw.get("policy")
        prefer = policy.get("prefer") if isinstance(policy, dict) else None
        for index, record in enumerate(prefer if isinstance(prefer, list) else ()):
            if isinstance(record, dict) and "over" in record and "cell" not in record:
                self.context.error(f"policy.prefer[{index}].over", _OVER_RULE)

    def _lint_right_chain_depth(self) -> None:
        policy = self.raw.get("policy")
        for kind in ("prefer", "resolve", "extend", "contract", "pad_left"):
            records = policy.get(kind) if isinstance(policy, dict) else None
            for index, record in enumerate(records if isinstance(records, list) else ()):
                if not isinstance(record, dict):
                    continue
                when = record.get("when")
                right = when.get("right") if isinstance(when, dict) else None
                if isinstance(right, dict) and _right_chain_reach(right) > RIGHT_CHAIN_CAP:
                    self.context.error(f"policy.{kind}[{index}].when.right", _CHAIN_RULE)
        for stance_name, stance_raw in self._stances().items():
            surface = stance_raw.get("surface")
            unlocks = surface.get("unlocks") if isinstance(surface, dict) else None
            for index, unlock in enumerate(unlocks if isinstance(unlocks, list) else ()):
                if not isinstance(unlock, dict):
                    continue
                when = unlock.get("when")
                right = when.get("right") if isinstance(when, dict) else None
                if isinstance(right, dict) and _right_chain_reach(right) > RIGHT_CHAIN_CAP:
                    self.context.error(
                        f"stances.{stance_name}.surface.unlocks[{index}].when.right", _CHAIN_RULE
                    )

    def _lint_cosmetic(self) -> None:
        """Check each `cosmetic:` record: its feature is a registered cosmetic set, its stance exists, no other record redraws that stance, and its drawing has the stance's row count, width and `y_offset`, so the cosmetic copy takes the unjoined glyph's place, advance and kerning unchanged."""
        stances = self._stances()
        seen: dict[str, str] = {}
        for index, record in enumerate(self.raw.get("cosmetic") or ()):
            path = f"cosmetic[{index}]"
            feature = record.get("feature")
            if feature not in self.features:
                self.context.error(f"{path}.feature", f"feature {feature!r} is not registered in script.yaml")
            elif feature not in self.cosmetic_features:
                self.context.error(
                    f"{path}.feature",
                    f"feature {feature!r} is not a cosmetic set: only a set the registry marks `overlay: cosmetic` can redraw an unjoined shape",
                )
            stance_name = record.get("stance")
            stance = stances.get(stance_name)
            if stance is None:
                self.context.error(f"{path}.stance", f"cosmetic record names unknown stance {stance_name!r}")
                continue
            if stance_name in seen:
                self.context.error(
                    f"{path}.stance", f"stance {stance_name!r} is already redrawn by {seen[stance_name]}"
                )
            seen.setdefault(stance_name, path)
            rows = tuple(record.get("bitmap") or ())
            base = tuple(stance.get("bitmap") or ())
            width = max((len(row) for row in rows), default=0)
            base_width = max((len(row) for row in base), default=0)
            if len(rows) != len(base) or width != base_width:
                self.context.error(
                    f"{path}.bitmap",
                    f"the cosmetic drawing is {width}x{len(rows)} but stance {stance_name!r} is {base_width}x{len(base)}: a cosmetic drawing keeps its stance's size, so the letter takes the same space",
                )
            if record.get("y_offset", 0) != stance.get("y_offset", 0):
                self.context.error(
                    f"{path}.y_offset",
                    f"the cosmetic drawing's y_offset {record.get('y_offset', 0)} differs from stance {stance_name!r}'s {stance.get('y_offset', 0)}",
                )

    def _lint_kern_is_last(self) -> None:
        keys = list(self.raw)
        if "kern" in keys and keys[-1] != "kern":
            self.context.error("kern", _KERN_LAST_RULE)

    def _lint_ductus_parity(self) -> None:
        ductus = self.raw.get("ductus")
        if not isinstance(ductus, dict):
            ductus = {}
        realized = set(ductus)
        used: set[str | None] = set()
        for stance_name, stance_raw in self._stances().items():
            motion = stance_raw.get("motion")
            used.add(motion)
            if motion not in ductus:
                self.context.error(
                    f"stances.{stance_name}.motion",
                    f"stance {stance_name!r} names motion {motion!r}, which is not in the ductus",
                )
        for motion in sorted(realized - used):
            self.context.error(
                f"ductus.{motion}",
                f"motion {motion!r} is realized in the ductus but no stance names it (ductus parity): name it in the motion: of the stance that draws it, or delete it from the ductus",
            )

    def _lint_registry_consistency(self) -> None:
        rune_name = self.raw.get("rune")
        stem = Path(self.context.file).stem
        if rune_name != stem:
            self.context.error("rune", f"rune {rune_name!r} does not match its file name {stem!r}")
        info = self.families.get(rune_name)
        if info is None:
            self.context.error("rune", f"rune {rune_name!r} is not in the registry's families table")
            return
        codepoint = self.raw.get("codepoint")
        if codepoint is not None and info.get("codepoint") != codepoint:
            self.context.error(
                "codepoint",
                f"codepoint 0x{codepoint:04X} disagrees with the registry's 0x{info.get('codepoint', 0):04X} for {rune_name}",
            )
        sequence = self.raw.get("sequence")
        if sequence is not None and tuple(info.get("sequence") or ()) != tuple(sequence):
            self.context.error(
                "sequence", f"sequence {sequence} disagrees with the registry's {info.get('sequence')}"
            )
        for position, member in enumerate(sequence or ()):
            self._check_family(member, f"sequence[{position}]")

    def _check_family(self, name: str, path: str) -> None:
        if name not in self.families:
            self.context.error(
                path, f"unknown family {name!r}; every family reference must resolve against the registry"
            )

    def _check_class(self, name: str, path: str) -> None:
        if name not in self.classes and name not in self.group_names:
            self.context.error(
                path,
                f"unknown class {name!r}; not a registry predicate class and not a rune-local group of this rune",
            )

    def _check_condition_atom(self, condition: dict, condition_path: str) -> None:
        for family in _as_tuple(condition.get("family")):
            self._check_family(family, f"{condition_path}.family")
        for klass in _as_tuple(condition.get("class")):
            self._check_class(klass, f"{condition_path}.class")
        if "trait" in condition:
            self.context.error(
                f"{condition_path}.trait",
                "trait qualifiers in conditions are not representable in the frozen model contract (Condition has no trait axis); use a predicate class or a rune-local group",
            )

    def _check_condition_refs(self, raw: dict, path: str) -> None:
        for condition_path, condition in _walk_conditions(raw, path):
            self._check_condition_atom(condition, condition_path)

    def _check_when_refs(self, raw: dict | None, path: str) -> None:
        if not raw:
            return
        for condition_path, condition in _when_conditions(raw, path):
            self._check_condition_atom(condition, condition_path)
        feature = raw.get("feature")
        if feature is not None and feature not in self.features:
            self.context.error(f"{path}.feature", f"feature {feature!r} is not registered in script.yaml")
        elif feature in self.cosmetic_features:
            self.context.error(f"{path}.feature", _cosmetic_steer_message(feature))

    def _lint_stances(self) -> None:
        for stance_name, stance_raw in (self.raw.get("stances") or {}).items():
            base = f"stances.{stance_name}"
            bitmaps = set(stance_raw.get("bitmaps") or {})
            surface = stance_raw.get("surface") or {}
            for height, row in (surface.get("entries") or {}).items():
                row_path = f"{base}.surface.entries.{height}"
                self._check_condition_refs_list(row.get("from"), f"{row_path}.from")
                joined = row.get("joined")
                if joined is not None and joined not in bitmaps:
                    self.context.error(
                        f"{row_path}.joined", f"joined binding {joined!r} names no bitmaps: sibling"
                    )
            for height, row in (surface.get("exits") or {}).items():
                row_path = f"{base}.surface.exits.{height}"
                self._check_condition_refs_list(row.get("toward"), f"{row_path}.toward")
                unjoined = row.get("unjoined")
                if unjoined not in (None, "safe") and unjoined not in bitmaps:
                    self.context.error(
                        f"{row_path}.unjoined",
                        f"unjoined binding {unjoined!r} names no bitmaps: sibling",
                    )
            entries = self.stance_rows[stance_name]["entry"]
            exits = self.stance_rows[stance_name]["exit"]
            pairings = surface.get("pairings") or {}
            for group_key in ("never", "only"):
                for index, pair in enumerate(pairings.get(group_key, ()) or ()):
                    for side, declared in (("entry", entries), ("exit", exits)):
                        height = pair.get(side)
                        if height not in (None, "none") and height not in declared:
                            warnings.warn(
                                f"{self.context.file}: {base}.surface.pairings.{group_key}[{index}] names {side} {height!r}, which {stance_name!r} never declares; the pairing is vacuous",
                                SpecWarning,
                                stacklevel=2,
                            )
            for index, cell in enumerate(surface.get("cells", ())):
                cell_path = f"{base}.surface.cells[{index}]"
                if cell.get("bitmap") not in bitmaps:
                    self.context.error(
                        f"{cell_path}.bitmap",
                        f"cell binding {cell.get('bitmap')!r} names no bitmaps: sibling",
                    )
                for side, declared in (("entry", entries), ("exit", exits)):
                    state = cell.get(side)
                    height = state.removesuffix("-unjoined") if isinstance(state, str) else state
                    if height not in (None, "none") and height not in declared:
                        self.context.error(
                            f"{cell_path}.{side}",
                            f"cell binding references {side} {state!r}, but {stance_name!r} declares no {side} row at {height!r}",
                        )
            for index, unlock in enumerate(surface.get("unlocks", ())):
                unlock_path = f"{base}.surface.unlocks[{index}]"
                feature = unlock.get("feature")
                if feature not in self.features:
                    self.context.error(
                        f"{unlock_path}.feature", f"feature {feature!r} is not registered in script.yaml"
                    )
                elif feature in self.cosmetic_features:
                    self.context.error(f"{unlock_path}.feature", _cosmetic_steer_message(feature))
                self._check_when_refs(unlock.get("when"), f"{unlock_path}.when")
                self._lint_word_position(unlock, unlock_path)
                pairing = unlock.get("pairing")
                if pairing:
                    for side, declared in (("entry", entries), ("exit", exits)):
                        height = pairing.get(side)
                        if height not in (None, "none") and height not in declared:
                            self.context.error(
                                f"{unlock_path}.pairing.{side}",
                                f"unlock pairing references {side} {height!r}, but {stance_name!r} declares no {side} row there",
                            )

    def _check_condition_refs_list(self, scope: list | None, path: str) -> None:
        for index, condition in enumerate(scope or ()):
            self._check_condition_refs(condition, f"{path}[{index}]")

    def _lint_policy(self) -> None:
        policy = self.raw.get("policy") or {}
        stances = set(self.raw.get("stances") or {})
        for position, stance_name in enumerate(policy.get("order", ())):
            if stance_name not in stances:
                self.context.error(f"policy.order[{position}]", f"order names unknown stance {stance_name!r}")
        for kind in _RECORD_KINDS:
            for index, record in enumerate(policy.get(kind, ())):
                record_path = f"policy.{kind}[{index}]"
                self._lint_record(kind, record, record_path, stances)
        for kind in ("extend", "contract"):
            self._lint_one_record_per_shape(kind, policy.get(kind) or ())
        for index, record in enumerate(policy.get("pad_left", ())):
            record_path = f"policy.pad_left[{index}]"
            self._lint_record("pad_left", record, record_path, stances)
            self._lint_pad_left(record, record_path, stances)
        for index, record in enumerate(policy.get("resolve", ())):
            record_path = f"policy.resolve[{index}]"
            if not (record.get("why") or "").strip():
                self.context.error(record_path, "a resolve is a judgment call and its why: is mandatory")
            against = record.get("against")
            if isinstance(against, dict):
                self._check_family(against.get("rune", ""), f"{record_path}.against.rune")
            self._check_when_refs(record.get("when"), f"{record_path}.when")
        for group_name, group in (policy.get("groups") or {}).items():
            group_path = f"policy.groups.{group_name}"
            if group_name in self.classes:
                self.context.error(group_path, f"group {group_name!r} shadows a registry predicate class")
            for part in ("union", "minus"):
                for index, atom in enumerate(group.get(part, ()) or ()):
                    atom_path = f"{group_path}.{part}[{index}]"
                    for family in _as_tuple(atom.get("family")):
                        self._check_family(family, f"{atom_path}.family")
                    for klass in _as_tuple(atom.get("class")):
                        if klass not in self.classes:
                            self.context.error(
                                f"{atom_path}.class",
                                f"group atom class {klass!r} is not a registry predicate class",
                            )

    def _lint_word_position(self, record: dict, record_path: str) -> None:
        when = record.get("when")
        if isinstance(when, dict) and "word" in when and not (record.get("why") or "").strip():
            self.context.error(f"{record_path}.when.word", _WORD_RULE)

    def _lint_one_record_per_shape(self, kind: str, records: Sequence[dict]) -> None:
        """Refuse a record that repeats an earlier one of its kind, or repeats it but for the families at one place outside an `except:`. The two match the windows one record naming both lists' families would, so the rune keeps that one record."""
        seen: list[tuple[int, dict[tuple[str | int, ...], frozenset[str]], object]] = []
        for index, record in enumerate(records):
            slots = dict(_family_slots(record))
            shape = _without_families(record)
            for earlier, earlier_slots, earlier_shape in seen:
                if shape != earlier_shape or slots.keys() != earlier_slots.keys():
                    continue
                differing = [slot for slot in slots if slots[slot] != earlier_slots[slot]]
                if len(differing) > 1:
                    continue
                path = f"policy.{kind}[{index}]"
                if not differing:
                    self.context.error(path, f"{path} repeats policy.{kind}[{earlier}]; delete it")
                    break
                where = ".".join(str(part) for part in differing[0])
                added = sorted(slots[differing[0]] - earlier_slots[differing[0]], key=self._family_order_key)
                self.context.error(
                    f"{path}.{where}",
                    f"{path} repeats policy.{kind}[{earlier}] but for its {where}: a rune keeps one record per shape, so add {', '.join(added)} to policy.{kind}[{earlier}].{where} and delete this record",
                )
                break
            seen.append((index, slots, shape))

    def _lint_record(self, kind: str, record: dict, record_path: str, stances: set[str]) -> None:
        when = record.get("when") or {}
        self._check_when_refs(when, f"{record_path}.when")
        self._lint_word_position(record, record_path)
        stance_name = record.get("stance")
        if stance_name is not None and stance_name not in stances:
            self.context.error(f"{record_path}.stance", f"record names unknown stance {stance_name!r}")
        for side in ("entry", "exit"):
            height = record.get(side)
            if height is None:
                continue
            offering = [name for name, rows in self.stance_rows.items() if height in rows[side]]
            if stance_name is not None:
                if stance_name in stances and height not in self.stance_rows[stance_name][side]:
                    self.context.error(
                        f"{record_path}.{side}",
                        f"stance {stance_name!r} declares no {side} row at {height!r} (unlock rows included)",
                    )
            elif not offering:
                self.context.error(f"{record_path}.{side}", f"no stance declares a {side} row at {height!r}")
            elif len(offering) > 1 and kind in ("extend", "contract"):
                self.context.error(
                    f"{record_path}.{side}",
                    f"{kind} target is ambiguous: stances {sorted(offering)} all offer {side} {height!r}; declare stance: explicitly (refuse-to-guess)",
                )
        bind = record.get("bind")
        if bind is not None:
            owners = [stance_name] if stance_name else sorted(stances)
            stance_bitmaps = {
                name: set(((self.raw.get("stances") or {}).get(name) or {}).get("bitmaps") or {})
                for name in owners
            }
            if not any(bind in named for named in stance_bitmaps.values()):
                self.context.error(
                    f"{record_path}.bind", f"bind {bind!r} names no bitmaps: sibling of the targeted stance"
                )

    def _lint_pad_left(self, record: dict, record_path: str, stances: set[str]) -> None:
        stance_name = record.get("stance")
        if stance_name is None and len(stances) > 1:
            self.context.error(
                record_path,
                f"pad_left target is ambiguous: stances {sorted(stances)}; declare stance: explicitly",
            )
            return
        stance_name = stance_name or next(iter(stances), None)
        if stance_name not in stances:
            return
        stance_raw = (self.raw.get("stances") or {})[stance_name]
        exits = self.stance_rows[stance_name]["exit"]
        if len(exits) != 1:
            self.context.error(
                record_path,
                f"pad_left binds its padded bitmap on the stance's one exit, but {stance_name!r} has exits {sorted(exits)}",
            )
        surface = stance_raw.get("surface") or {}
        rows = [*(surface.get("entries") or {}).values(), *(surface.get("exits") or {}).values()]
        keys = sorted({key for row in rows for key in _PAD_LEFT_ROW_KEYS if key in (row or {})})
        if stance_raw.get("bitmaps"):
            self.context.error(
                record_path,
                f"pad_left pads {stance_name!r}'s one bitmap, so the stance may not declare bitmaps:",
            )
        if keys:
            self.context.error(
                record_path,
                f"pad_left re-places {stance_name!r}'s anchors by convention, so its rows may not set {', '.join(keys)}",
            )


def _family_slots(
    node: object, path: tuple[str | int, ...] = ()
) -> Iterable[tuple[tuple[str | int, ...], frozenset[str]]]:
    """Yield the key path and the families of each `family:` a record names outside an `except:`, where a wider family list widens the record's match."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "family":
                yield (*path, key), frozenset(_as_tuple(value))
            elif key != "except":
                yield from _family_slots(value, (*path, key))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _family_slots(item, (*path, index))


def _without_families(node: object) -> object:
    """Return a copy of a record with the families `_family_slots` yields blanked, so two records that differ only there compare equal."""
    if isinstance(node, dict):
        return {
            key: None if key == "family" else value if key == "except" else _without_families(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_without_families(item) for item in node]
    return node


def _left_facing_conditions(raw: dict):
    """Yields (path, condition_dict) for every top-level left-facing condition a rune authors: each policy record's and unlock's `when.left`, and each entry row's `from:` scope entries. The `except:` atoms beneath them are not visited, since the schema gives those no `bitmap` key."""
    policy = raw.get("policy") or {}
    for kind in _RECORD_KINDS + ("pad_left", "resolve"):
        for index, record in enumerate(policy.get(kind, ()) or ()):
            left = (record.get("when") or {}).get("left") if isinstance(record, dict) else None
            if isinstance(left, dict):
                yield f"policy.{kind}[{index}].when.left", left
    for stance_name, stance_raw in (raw.get("stances") or {}).items():
        surface = stance_raw.get("surface") or {}
        for index, unlock in enumerate(surface.get("unlocks", ()) or ()):
            left = (unlock.get("when") or {}).get("left") if isinstance(unlock, dict) else None
            if isinstance(left, dict):
                yield f"stances.{stance_name}.surface.unlocks[{index}].when.left", left
        for height, row in (surface.get("entries") or {}).items():
            for index, condition in enumerate(row.get("from", ()) or ()):
                if isinstance(condition, dict):
                    yield f"stances.{stance_name}.surface.entries.{height}.from[{index}]", condition


def _resolve_left_bitmaps(contexts: list[_FileContext], rune_raws: dict[str, dict]) -> None:
    """Rewrite the `bitmap:` axis of each left condition to the `stance:` it stands for. The engine remembers a settled left as its rune, stance, and junction, not which of a stance's sibling drawings the cell used. So a drawing is addressable only when it is its stance's only drawing: the name must be a stance of every family the condition names, and that stance must have no `bitmaps:` siblings. The rewrite happens in place on the raw record before `_condition` reads it, so the kernel's spec never has the axis and a rune written with `stance:` hashes the same."""
    for context in contexts:
        for path, condition in _left_facing_conditions(context.data):
            bitmap = condition.get("bitmap")
            if bitmap is None:
                continue
            families = _as_tuple(condition.get("family"))
            if not families:
                context.error(
                    f"{path}.bitmap",
                    "bitmap: needs family: beside it, naming the runes whose drawing this is",
                )
                continue
            if condition.get("stance") is not None:
                context.error(
                    f"{path}.bitmap", "bitmap: and stance: name the same axis; write one or the other"
                )
                continue
            resolved = True
            for family in families:
                stances = (rune_raws.get(family) or {}).get("stances") or {}
                stance_raw = stances.get(bitmap)
                if family not in rune_raws:
                    context.error(f"{path}.bitmap", f"bitmap {bitmap!r}: {family} is not a modeled rune")
                    resolved = False
                elif stance_raw is None:
                    context.error(
                        f"{path}.bitmap",
                        f"bitmap {bitmap!r} names no stance of {family}: a bitmap is addressed by the stance whose base drawing it is",
                    )
                    resolved = False
                elif stance_raw.get("bitmaps"):
                    siblings = sorted(stance_raw["bitmaps"])
                    context.error(
                        f"{path}.bitmap",
                        f"bitmap {bitmap!r} is one of several drawings {family}.{bitmap} renders (siblings {siblings}); the settled left carries stance and junction only, so a bitmap condition can name only a stance's sole drawing",
                    )
                    resolved = False
            if not resolved:
                continue
            condition["stance"] = condition.pop("bitmap")


def _stance_satisfies(expression: dict, rune_raw: dict, stance_raw: dict, is_ligature: bool) -> bool:
    if "can_enter_at" in expression:
        entries = ((stance_raw.get("surface") or {}).get("entries")) or {}
        row = entries.get(expression["can_enter_at"])
        return row is not None and row.get("selectable", True)
    if "can_exit_at" in expression:
        exits = ((stance_raw.get("surface") or {}).get("exits")) or {}
        return expression["can_exit_at"] in exits
    if "trait" in expression:
        return expression["trait"] in (stance_raw.get("traits") or ())
    if "height_class" in expression:
        if is_ligature:
            return False
        shape = (len(stance_raw.get("bitmap") or ()), stance_raw.get("y_offset", 0))
        return shape == HEIGHT_CLASSES[expression["height_class"]]
    if "kind" in expression:
        return expression["kind"] == ("ligature" if is_ligature else "letter")
    if "stroke_at" in expression:
        surface = stance_raw.get("surface") or {}
        for side, key in (("entry", "entries"), ("exit", "exits")):
            wanted = expression["stroke_at"].get(side)
            if wanted is None:
                continue
            if not any(row.get("stroke") == wanted for row in (surface.get(key) or {}).values()):
                return False
        return True
    if "all" in expression:
        return all(_stance_satisfies(sub, rune_raw, stance_raw, is_ligature) for sub in expression["all"])
    if "union" in expression:
        return any(_stance_satisfies(sub, rune_raw, stance_raw, is_ligature) for sub in expression["union"])
    raise ValueError(f"unsupported predicate-class expression {expression!r}")


def _evaluate_predicate_classes(registry_raw: dict, rune_raws: dict[str, dict]) -> dict[str, frozenset[str]]:
    members: dict[str, frozenset[str]] = {}
    for class_name, expression in (registry_raw.get("predicate_classes") or {}).items():
        matched = set()
        for rune_name, rune_raw in rune_raws.items():
            is_ligature = "sequence" in rune_raw
            for stance_raw in (rune_raw.get("stances") or {}).values():
                if _stance_satisfies(expression, rune_raw, stance_raw, is_ligature):
                    matched.add(rune_name)
                    break
        members[class_name] = frozenset(matched)
    return members


def _check_kern(
    runes: dict[str, Rune],
    contexts: dict[str, _FileContext],
    classes: dict[str, frozenset[str]],
    kern_glyphs: frozenset[str] = frozenset(),
) -> None:
    """Check each kern record's references against the built runes: its `stance` is one of the rune's stances, its `bitmap` is a bound drawing of that stance (of any stance when it names none), a `bitmaps:` sibling or a `padded-left-N` copy a `pad_left` record makes, and its `right:` names only runes that have a rune file, and classes that are predicate classes or the rune's own groups. A `right.stance` must be a stance of at least one follower the record names, and a `right.bitmap` a bound drawing of one of them; an `except:` entry that names no follower of its own is checked against its parent's. Class membership is the loader's own: `classes` and the rune's resolved `policy.groups`. A `right.glyph` names only the registry's kern glyphs (`kern_glyphs`) and stands alone."""
    for name, rune in runes.items():
        context = contexts[name]
        for index, record in enumerate(rune.kern.records):
            path = f"kern[{index}]"
            if record.stance is not None and record.stance not in rune.stances:
                context.error(
                    f"{path}.stance", f"kern record names unknown stance {record.stance!r} of {name}"
                )
            if record.bitmap is not None and (record.stance is None or record.stance in rune.stances):
                owners = [rune.stances[record.stance]] if record.stance else list(rune.stances.values())
                if not any(record.bitmap in stance.bitmaps for stance in owners):
                    context.error(
                        f"{path}.bitmap",
                        f"bitmap {record.bitmap!r} is not a bound drawing of {name}{'.' + record.stance if record.stance else ''}: name a bitmaps: sibling or a padded-left-N copy a pad_left record makes",
                    )
            _check_kern_follower(
                record.right, f"{path}.right", rune, runes, classes, context, frozenset(runes), kern_glyphs
            )


def _check_kern_follower(
    follower: KernFollower,
    path: str,
    rune: Rune,
    runes: dict[str, Rune],
    classes: dict[str, frozenset[str]],
    context: _FileContext,
    parent: frozenset[str],
    kern_glyphs: frozenset[str] = frozenset(),
) -> None:
    if follower.glyph:
        for glyph in follower.glyph:
            if glyph not in kern_glyphs:
                context.error(
                    f"{path}.glyph",
                    f"kern follower {glyph!r} is not one of the registry's kern_glyphs; a kern record names a punctuation mark only once the registry lists it",
                )
        beside = [
            key
            for key, value in (
                ("family", follower.family),
                ("class", follower.klass),
                ("stance", follower.stance),
                ("exit", follower.exit),
                ("bitmap", follower.bitmap),
                ("except", follower.except_),
            )
            if value
        ]
        if beside:
            context.error(
                path,
                f"`glyph` stands alone in a kern follower, and this one also sets {', '.join(beside)}: a punctuation mark has one shape, and a record that kerns letters too is a second record",
            )
        return
    followers = parent
    if follower.family:
        for family in follower.family:
            if family not in runes:
                context.error(
                    f"{path}.family",
                    f"kern follower {family!r} has no rune file; a kern record names only loaded runes",
                )
        followers = frozenset(follower.family) & frozenset(runes)
    if follower.klass is not None:
        members = classes.get(follower.klass)
        if members is None:
            members = rune.policy.groups.get(follower.klass)
        if members is None:
            context.error(
                f"{path}.class",
                f"unknown class {follower.klass!r}; not a registry predicate class and not a rune-local group of this rune",
            )
            members = frozenset()
        followers = (followers if follower.family else frozenset(runes)) & members
    if follower.stance is not None and not any(follower.stance in runes[name].stances for name in followers):
        context.error(
            f"{path}.stance",
            f"no follower this record names ({', '.join(sorted(followers)) or 'none'}) has a stance {follower.stance!r}",
        )
    if follower.bitmap is not None:
        stances = [
            stance
            for name in followers
            for stance_name, stance in runes[name].stances.items()
            if follower.stance in (None, stance_name)
        ]
        if not any(follower.bitmap in stance.bitmaps for stance in stances):
            context.error(
                f"{path}.bitmap",
                f"bitmap {follower.bitmap!r} is not a bound drawing of any follower this record names ({', '.join(sorted(followers)) or 'none'})",
            )
    for index, atom in enumerate(follower.except_):
        _check_kern_follower(atom, f"{path}.except[{index}]", rune, runes, classes, context, followers)


def kern_glyph_key(glyphs: Mapping[str, object], name: str) -> str | None:
    """Return the key of the record a kern glyph is drawn from in a glyph file's `glyphs:` map: `<name>.prop`, the record the proportional fonts compile under `name` (`glyph_records.prepare_proportional_glyphs`), or `name` itself where no `.prop` record takes it, and None when the file holds neither."""
    for key in (f"{name}.prop", name):
        if key in glyphs:
            return key
    return None


def _load_kern_glyphs(
    names: Sequence[str],
    glyphs_path: Path,
    registry_context: _FileContext,
    issues: list[SpecIssue],
    rune_checker: _SchemaValidator,
    runes: dict[str, Rune],
    classes: dict[str, frozenset[str]],
) -> tuple[dict[str, KernGlyph], dict[str, KernGroup]]:
    """Build the registry's kern glyphs (`model.KernGlyph`) from the glyph file at `glyphs_path`, in the registry's order, and the file's kern groups (`_load_kern_groups`).

    Each name must be listed once, be no rune, and have a record in the file (`kern_glyph_key`) that is a plain drawing: rows of one width with ink, and no key but `_KERN_GLYPH_KEYS`. Such a record compiles in Senior at its width plus one blank pixel on each side, less the Senior tightening's pixel when its name marks it as a Quikscript glyph (`font_assembly.build_font` trims those alone), and its `GlyphRecord` carries that advance, which the kern inventory checks against the compiled font (`kern_inventory.check_positions`).

    A record's `kern:` list becomes its records (`_glyph_kern_records`), whose `glyph` followers name marks of `names`. A `kern:` list anywhere else in the file is an error: on a glyph the registry does not list, or on the plain record of a glyph whose `.prop` record the proportional fonts draw. A registry that lists no kern glyph never opens the file, so a test registry without them loads beside any glyph file.
    """
    seen: set[str] = set()
    for index, name in enumerate(names):
        path = f"kern_glyphs[{index}]"
        if name in seen:
            registry_context.error(path, f"lists {name!r} twice")
        seen.add(name)
        if name in runes:
            registry_context.error(
                path, f"{name!r} is a rune; a kern record names a rune with `family:`, not as a kern glyph"
            )
    dots = seen & _NAMER_DOT_GLYPHS
    if dots and dots != _NAMER_DOT_GLYPHS:
        registry_context.error(
            "kern_glyphs",
            f"lists {', '.join(sorted(dots))} without {', '.join(sorted(_NAMER_DOT_GLYPHS - dots))}; the font draws the namer dot as either glyph, so the two are kern glyphs together or not at all",
        )
    if not names:
        return {}, {}
    if not glyphs_path.is_file():
        registry_context.error(
            "kern_glyphs",
            f"lists kern glyphs, but the glyph file they are drawn in, {glyphs_path}, does not exist",
        )
        return {}, {}
    context = _FileContext(glyphs_path, issues)
    glyphs = context.data.get("glyphs") if isinstance(context.data, dict) else None
    if not isinstance(glyphs, dict):
        context.error("", "the file the kern glyphs are drawn in must hold a `glyphs:` mapping")
        return {}, {}
    checker = rune_checker.for_definition("glyphKernBlock")
    keys = {name: kern_glyph_key(glyphs, name) for name in seen}
    owners = {key: name for name, key in keys.items() if key is not None}
    for key, definition in glyphs.items():
        if isinstance(definition, dict) and "kern" in definition and key not in owners:
            taken = f"{key}.prop" in owners
            context.error(
                f"glyphs.{key}.kern",
                (
                    f"the proportional fonts draw {key!r} from its `.prop` record, so its `kern:` list goes there"
                    if taken
                    else f"{key!r} carries a `kern:` list, but the registry's kern_glyphs does not list it"
                ),
            )
    kern_glyphs: dict[str, KernGlyph] = {}
    for index, name in enumerate(names):
        if name in kern_glyphs or name in runes:
            continue
        key = keys[name]
        if key is None:
            registry_context.error(
                f"kern_glyphs[{index}]",
                f"{name!r} is no glyph of {context.file}; a kern glyph is a punctuation mark drawn there",
            )
            continue
        definition = glyphs[key]
        where = f"glyphs.{key}"
        rows = definition.get("bitmap") if isinstance(definition, dict) else None
        if (
            not isinstance(rows, list)
            or not rows
            or not all(isinstance(row, str) for row in rows)
            or len({len(row) for row in rows}) != 1
            or not any("#" in row for row in rows)
        ):
            context.error(
                where, f"the kern glyph {name!r} needs a drawing: bitmap rows of one width with ink"
            )
            continue
        extra = sorted(set(definition) - _KERN_GLYPH_KEYS)
        if extra:
            context.error(
                where,
                f"the kern glyph {name!r} carries {', '.join(extra)}; a kern glyph takes its advance and its ink position from its drawing alone",
            )
            continue
        tightened = name.split(".")[0].startswith(("qs", "uniE6"))
        record = GlyphRecord(
            name=name,
            bitmap=tuple(rows),
            y_offset=definition.get("y_offset", 0),
            advance_width=len(rows[0]) + 2 - (1 if tightened else 0),
            provenance=f"{context.file}:{where}",
        )
        records = _glyph_kern_records(
            definition.get("kern") or [], f"{where}.kern", name, checker, context, runes, classes, seen
        )
        kern_glyphs[name] = KernGlyph(name=name, record=record, kern=KernBlock(records=records))
    groups = _load_kern_groups(
        context.data.get(KERN_GROUPS_KEY), kern_glyphs, seen, glyphs, rune_checker, context, runes, classes
    )
    return kern_glyphs, groups


def _glyph_kern_records(
    raw_records: object,
    where: str,
    owner_name: str,
    checker: _SchemaValidator,
    context: _FileContext,
    runes: dict[str, Rune],
    classes: dict[str, frozenset[str]],
    kern_glyphs: Collection[str],
) -> tuple[KernRecord, ...]:
    """Build the records of one kern list of the glyph file, a kern glyph's own or a kern group's, at the key path `where`: each is checked against the rune schema's `glyphKernBlock` and its follower as a rune's is (`_check_kern_follower`), with no rune-local group to resolve a `class` against, and a `glyph` follower naming one of the registry's kern glyphs (`kern_glyphs`). `owner_name` is the kern glyph or the group that holds the list. A list the schema refuses gives no record."""
    problems = checker.check(raw_records)
    for problem_path, message in problems:
        joiner = "" if problem_path.startswith("[") or not problem_path else "."
        context.error(f"{where}{joiner}{problem_path}", message)
    records: list[KernRecord] = []
    if problems or not isinstance(raw_records, list):
        return ()
    owner = Rune(name=owner_name)
    for record_index, item in enumerate(raw_records):
        record_path = f"{where}[{record_index}]"
        right = _kern_follower(item["right"])
        _check_kern_follower(
            right,
            f"{record_path}.right",
            owner,
            runes,
            classes,
            context,
            frozenset(runes),
            frozenset(kern_glyphs),
        )
        records.append(
            KernRecord(
                rune=owner_name,
                right=right,
                by=item["by"],
                why=item.get("why"),
                provenance=context.provenance(record_path),
            )
        )
    return tuple(records)


def _load_kern_groups(
    raw: object,
    kern_glyphs: Mapping[str, KernGlyph],
    listed: Collection[str],
    glyph_keys: Collection[str],
    rune_checker: _SchemaValidator,
    context: _FileContext,
    runes: dict[str, Rune],
    classes: dict[str, frozenset[str]],
) -> dict[str, KernGroup]:
    """Build the glyph file's kern groups (`model.KernGroup`) from its `kern_groups` key, in the file's order; none for a file without the key.

    The key is checked against the rune schema's `glyphKernGroups`. A group is named unlike every record of the file's `glyphs:` map (`glyph_keys`), so the kern editor, which finds a mark's entry by its key (`kern_writer.locate_glyph`), never takes a group for one. A group names its members with `glyphs`, or with `except`, which makes it every kern glyph of the registry but the ones listed; either way each name is one the registry lists (`listed`), and a group holds at least one. Two groups that share a member must nest, one's members strictly inside the other's, because a mark reads its groups from the narrowest out (`engine/pipeline/kern.py`). A group's records are built as a kern glyph's are (`_glyph_kern_records`).
    """
    if raw is None:
        return {}
    problems = rune_checker.for_definition("glyphKernGroups").check(raw)
    for problem_path, message in problems:
        context.error(f"{KERN_GROUPS_KEY}{'.' if problem_path else ''}{problem_path}", message)
    if problems or not isinstance(raw, dict):
        return {}
    checker = rune_checker.for_definition("glyphKernBlock")
    groups: dict[str, KernGroup] = {}
    for name, definition in raw.items():
        where = f"{KERN_GROUPS_KEY}.{name}"
        if name in glyph_keys:
            context.error(where, f"{name!r} is a glyph of this file; name the group something else")
            continue
        key = "glyphs" if "glyphs" in definition else "except"
        named = list(definition[key])
        unknown = [glyph for glyph in named if glyph not in listed]
        if unknown:
            context.error(
                f"{where}.{key}",
                f"names {', '.join(map(repr, unknown))}, which the registry's kern_glyphs does not list; a kern group holds kern glyphs",
            )
            continue
        members = tuple(glyph for glyph in kern_glyphs if (glyph in named) == (key == "glyphs"))
        if not members and all(glyph in kern_glyphs for glyph in named):
            context.error(f"{where}.{key}", "leaves the group no kern glyph to hold")
            continue
        groups[name] = KernGroup(
            name=name,
            glyphs=members,
            kern=KernBlock(
                records=_glyph_kern_records(
                    definition.get("kern") or [],
                    f"{where}.kern",
                    name,
                    checker,
                    context,
                    runes,
                    classes,
                    listed,
                )
            ),
        )
    for (first_name, first), (second_name, second) in itertools.combinations(groups.items(), 2):
        one, other = set(first.glyphs), set(second.glyphs)
        if one & other and not (one < other or other < one):
            context.error(
                f"{KERN_GROUPS_KEY}.{second_name}",
                f"shares {', '.join(sorted(one & other))} with the group {first_name!r}, and neither group's marks lie strictly inside the other's; a mark reads its groups from the narrowest out, so two groups that share a mark nest",
            )
    return groups


def _ligatures_by_trailing(rune_raws: dict[str, dict]) -> dict[str, tuple[str, ...]]:
    """Return the modeled ligature runes keyed by trailing component, for left-facing family transparency (`_expand_ligature_lefts`). A registry family with a sequence but no rune file is not included."""
    by_trailing: dict[str, list[str]] = {}
    for name in sorted(rune_raws):
        sequence = rune_raws[name].get("sequence") or ()
        if sequence:
            by_trailing.setdefault(sequence[-1], []).append(name)
    return {family: tuple(names) for family, names in by_trailing.items()}


def _expanded_family(family: tuple[str, ...], by_trailing: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    additions = [
        ligature for name in family for ligature in by_trailing.get(name, ()) if ligature not in family
    ]
    if not additions:
        return family
    return family + tuple(dict.fromkeys(additions))


def _expanded_left_condition(cond: Condition, by_trailing: dict[str, tuple[str, ...]]) -> Condition:
    family = _expanded_family(cond.family, by_trailing)
    if family is cond.family:
        return cond
    return replace(cond, family=family)


def _expanded_when(when: When | None, by_trailing: dict[str, tuple[str, ...]]) -> When | None:
    if when is None or when.left is None:
        return when
    left = _expanded_left_condition(when.left, by_trailing)
    if left is when.left:
        return when
    return replace(when, left=left)


def _expanded_surface(surface: Surface, by_trailing: dict[str, tuple[str, ...]]) -> Surface:
    entries = {
        height: (
            replace(row, scope=tuple(_expanded_left_condition(cond, by_trailing) for cond in row.scope))
            if row.scope
            else row
        )
        for height, row in surface.entries.items()
    }
    unlocks = tuple(
        replace(unlock, when=_expanded_when(unlock.when, by_trailing)) for unlock in surface.unlocks
    )
    return replace(surface, entries=entries, unlocks=unlocks)


def _expanded_records(
    records: tuple[PolicyRecord, ...], by_trailing: dict[str, tuple[str, ...]]
) -> tuple[PolicyRecord, ...]:
    return tuple(replace(record, when=_expanded_when(record.when, by_trailing)) for record in records)


def _expand_ligature_lefts(
    runes: dict[str, Rune], by_trailing: dict[str, tuple[str, ...]]
) -> dict[str, Rune]:
    """Apply left-facing family transparency: a family named in an entry `from:` scope or a `when.left` also matches every modeled ligature rune whose sequence ends in that family. A new ligature therefore gets its trailing component's treatment from every follower without an edit to each follower's rune. `_resolve_groups` applies the same expansion to the family atoms of rune-local group unions, where the raw atoms are still available so `minus` stays literal. The expansion only adds: `except:` entries and group `minus` atoms stay literal, so excluding a ligature means naming it. Right-facing lists (`toward:` scopes, `when.right` chains) are not expanded; lead-side semantics is an open design question, and `_check_ligature_omissions` holds every right-facing list that names a letter and leaves out a ligature beginning with it to a ledger. Naming a ligature explicitly in a list is still legal and harmless. Specificity stays consistent because the expansion runs before any records are compared."""
    if not by_trailing:
        return runes
    expanded: dict[str, Rune] = {}
    for name, rune in runes.items():
        stances = {
            stance_name: replace(stance, surface=_expanded_surface(stance.surface, by_trailing))
            for stance_name, stance in rune.stances.items()
        }
        policy = replace(
            rune.policy,
            refuse=_expanded_records(rune.policy.refuse, by_trailing),
            prefer=_expanded_records(rune.policy.prefer, by_trailing),
            extend=_expanded_records(rune.policy.extend, by_trailing),
            contract=_expanded_records(rune.policy.contract, by_trailing),
            resolve=_expanded_records(rune.policy.resolve, by_trailing),
        )
        expanded[name] = replace(rune, stances=stances, policy=policy)
    return expanded


@dataclass(frozen=True)
class _Omission:
    """A right-facing selector that names a letter and leaves out a ligature that begins with it. `rune`, `record` (`_right_facing_selectors`), `selector`, `lead` and `ligature` are its ledger entry. `path` is where the selector names the lead, for the message's line, and `dropped` says the selector is an `except:` list, which leaves the ligature matched where it drops the letter."""

    rune: str
    record: dict
    selector: str
    lead: str
    ligature: str
    path: str
    dropped: bool

    def key(self) -> str:
        return _omission_key(self.rune, self.record, self.selector, self.lead, self.ligature)

    def line(self) -> str:
        entry = {
            "rune": self.rune,
            "record": self.record,
            "selector": self.selector,
            "lead": self.lead,
            "ligature": self.ligature,
        }
        return f"- {_flow(entry)}"


def _omission_key(*parts: object) -> str:
    return json.dumps(parts, sort_keys=True, default=str)


def _flow(value: object) -> str:
    """Render a ledger value as one line of flow YAML, a string plain wherever YAML reads it back as the same string."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key}: {_flow(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_flow(item) for item in value) + "]"
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][\w.-]*", value) and yaml.safe_load(value) == value:
        return value
    return json.dumps(value)


def _entry_heights(raw: dict) -> frozenset[str]:
    """Return every height some stance of a rune can be joined into from its left: its selectable entry rows and the entries its unlocks grant."""
    heights: set[str] = set()
    for stance_raw in (raw.get("stances") or {}).values():
        surface = stance_raw.get("surface") or {}
        heights.update(
            height for height, row in (surface.get("entries") or {}).items() if row.get("selectable", True)
        )
        for unlock in surface.get("unlocks", ()) or ():
            pairing = unlock.get("pairing") or {}
            heights.update(
                height
                for height in (unlock.get("entry"), pairing.get("entry"))
                if height not in (None, "none")
            )
    return frozenset(heights)


def _right_facing_selectors(
    raw: dict,
) -> Iterable[tuple[dict, str, str, list[dict], frozenset[str] | None]]:
    """Yield (record, path, selector, conditions, heights) for every right-facing selector a rune authors: each exit row's `toward:` list and each unlock's and policy record's `when.right`. `record` describes the record for the ledger, by its kind and every key outside `when:` and `why:` (a `toward:` by its stance and exit), so it stays put when a record is inserted before it. `conditions` are the alternatives that match the right neighbor, at `path`. `heights` are the heights the right neighbor joins this letter at for the record to apply (a `toward:` row's, the record's `exit:`, the exits a prefer's `cell:` and `over:` or a resolve's `pick:` name, a `pad_left` stance's exit), or None where the record names none."""
    stances = raw.get("stances") or {}
    rows = _stance_rows(raw)
    for stance_name, stance_raw in stances.items():
        surface = stance_raw.get("surface") or {}
        for height, row in (surface.get("exits") or {}).items():
            if row.get("toward"):
                path = f"stances.{stance_name}.surface.exits.{height}.toward"
                record = {"kind": "toward", "stance": stance_name, "exit": height}
                yield record, path, "toward", list(row["toward"]), frozenset({height})
        for index, unlock in enumerate(surface.get("unlocks", ()) or ()):
            right = (unlock.get("when") or {}).get("right")
            if not isinstance(right, dict):
                continue
            exit_height = unlock.get("exit") or (unlock.get("pairing") or {}).get("exit")
            record = {"kind": "unlock", "stance": stance_name, **_record_keys(unlock)}
            path = f"stances.{stance_name}.surface.unlocks[{index}].when.right"
            yield record, path, "when.right", [right], _named_heights(exit_height)
    policy = raw.get("policy") or {}
    for kind in _RECORD_KINDS + ("pad_left", "resolve"):
        for index, item in enumerate(policy.get(kind, ()) or ()):
            right = (item.get("when") or {}).get("right")
            if not isinstance(right, dict):
                continue
            if kind == "prefer":
                heights = _named_heights(*((item.get(key) or {}).get("exit") for key in ("cell", "over")))
            elif kind == "resolve":
                heights = _named_heights((item.get("pick") or {}).get("exit"))
            elif kind == "pad_left":
                padded = rows.get(item.get("stance") or next(iter(stances), ""), {})
                heights = frozenset(padded.get("exit", ())) or None
            else:
                heights = _named_heights(item.get("exit"))
            record = {"kind": kind, **_record_keys(item)}
            yield record, f"policy.{kind}[{index}].when.right", "when.right", [right], heights


def _record_keys(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in ("when", "why")}


def _named_heights(*values: object) -> frozenset[str] | None:
    heights = frozenset(value for value in values if isinstance(value, str) and value != "none")
    return heights or None


def _ligature_omissions(
    rune_raws: dict[str, dict], classes: dict[str, frozenset[str]], runes: dict[str, Rune]
) -> list[_Omission]:
    """Return every place a right-facing selector names a letter and leaves out a ligature that begins with it, in rune and selector order. A family list, a `toward:` list's alternatives together, and a `then:` hop leave a ligature out when none of their conditions can match it; an `except:` list leaves it out when it drops the letter and the condition it narrows still matches the ligature. A condition matches by `family:` and `class:` (a predicate class or the rune's own group), less what its unconditional `except:` entries drop.

    Only a ligature that can join into that place counts: one with an entry at a height the record joins the right neighbor at (`_right_facing_selectors`), or, where the record names no height or the selector reads past the immediate neighbor, one with an entry at any height (`_entry_heights`). A ligature no letter can join into stands at a letter's right only unjoined.
    """
    by_lead: dict[str, list[str]] = {}
    for name in sorted(rune_raws):
        sequence = rune_raws[name].get("sequence") or ()
        if sequence:
            by_lead.setdefault(sequence[0], []).append(name)
    if not by_lead:
        return []
    entries = {name: _entry_heights(rune_raws[name]) for names in by_lead.values() for name in names}
    found: dict[str, _Omission] = {}
    for rune_name, raw in rune_raws.items():
        groups = runes[rune_name].policy.groups

        def matches(condition: dict, ligature: str) -> bool:
            if condition.get("is") is not None:
                return False
            families = _as_tuple(condition.get("family"))
            if families and ligature not in families:
                return False
            for klass in _as_tuple(condition.get("class")):
                if ligature not in (groups[klass] if klass in groups else classes.get(klass, frozenset())):
                    return False
            return not any(
                set(atom) <= {"family", "class"} and matches(atom, ligature)
                for atom in condition.get("except", ()) or ()
            )

        def walk(
            record: dict,
            conditions: list[dict],
            paths: list[str],
            selector: str,
            hop: int,
            heights: frozenset[str] | None,
        ) -> None:
            def joins(ligature: str) -> bool:
                if hop == 0 and heights is not None:
                    return bool(entries[ligature] & heights)
                return bool(entries[ligature])

            def note(lead: str, ligature: str, path: str, where: str, dropped: bool) -> None:
                omission = _Omission(rune_name, record, where, lead, ligature, path, dropped)
                found.setdefault(omission.key(), omission)

            for condition, path in zip(conditions, paths):
                for lead in _as_tuple(condition.get("family")):
                    for ligature in by_lead.get(lead, ()):
                        if joins(ligature) and not any(matches(other, ligature) for other in conditions):
                            note(lead, ligature, f"{path}.family", f"{selector}.family", False)
            for condition, path in zip(conditions, paths):
                for index, atom in enumerate(condition.get("except", ()) or ()):
                    atom_path = f"{path}.except[{index}]"
                    for lead in _as_tuple(atom.get("family")):
                        for ligature in by_lead.get(lead, ()):
                            if joins(ligature) and matches(condition, ligature):
                                note(lead, ligature, f"{atom_path}.family", f"{selector}.except", True)
                    if isinstance(atom.get("then"), dict):
                        walk(
                            record,
                            [atom["then"]],
                            [f"{atom_path}.then"],
                            f"{selector}.except.then",
                            hop + 1,
                            None,
                        )
                if isinstance(condition.get("then"), dict):
                    walk(record, [condition["then"]], [f"{path}.then"], f"{selector}.then", hop + 1, None)

        for record, path, selector, conditions, heights in _right_facing_selectors(raw):
            paths = (
                [f"{path}[{index}]" for index in range(len(conditions))] if selector == "toward" else [path]
            )
            walk(record, conditions, paths, selector, 0, heights)
    return list(found.values())


def _word_list(names: Sequence[str], conjunction: str) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {conjunction} {names[-1]}"


def _omission_message(omissions: Sequence[_Omission], ledger: str) -> str:
    """Say what one selector leaves out and the two ways out, so the message alone is enough to fix it."""
    first = omissions[0]
    lead = first.lead
    names = [omission.ligature for omission in omissions]
    one = len(names) == 1
    them = "it" if one else "them"
    noun = "the ligature that begins" if one else "the ligatures that begin"
    usual = f"as it usually does for a ligature that enters with {lead}'s own stroke at that height"
    lines = "\n".join(omission.line() for omission in omissions)
    paste = f"add {'this line' if one else 'these lines'} to {ledger}:\n{lines}"
    if first.dropped:
        return (
            f"this except: drops {lead} but not {_word_list(names, 'or')}, {noun} with it, so the record still applies to {them}: an except: entry drops only the families it names, and the condition it narrows still matches {them}. "
            f"If the exclusion belongs on {them} too, {usual}, add an entry for {'it' if one else 'each'} right after the one naming {lead}. "
            f"If keeping {them} is the author's decision, {paste}"
        )
    return (
        f"this right-facing selector names {lead} but leaves out {_word_list(names, 'and')}, {noun} with it: a toward:, when.right or then: matches only the families it names, so the record does not reach {them}. "
        f"If the change belongs on {them} too, {usual}, add {them} to this list right after {lead}. "
        f"If leaving {them} out is the author's decision, {paste}"
    )


def _check_ligature_omissions(
    contexts: dict[str, _FileContext],
    classes: dict[str, frozenset[str]],
    runes: dict[str, Rune],
    ledger_path: Path,
    issues: list[SpecIssue],
) -> None:
    """Hold every right-facing ligature omission (`_ligature_omissions`) to the ledger at `ledger_path`. A right-facing selector is never expanded to the ligatures that begin with a letter it names (`_expand_ligature_lefts`), so leaving one out is either the author's decision or a record that missed it, and the ledger lists the decisions. An omission the ledger does not list is refused at the selector, with the line that would list it, and a ledger entry that matches no omission is refused at the entry, so the ledger never outlives the records it vouches for. A missing ledger lists nothing."""
    ledger = _FileContext(ledger_path, issues) if ledger_path.is_file() else None
    listed = _ledger_entries(ledger) if ledger is not None else {}
    omissions = _ligature_omissions(
        {name: context.data for name, context in contexts.items()}, classes, runes
    )
    grouped: dict[tuple[str, str, str], list[_Omission]] = {}
    for omission in omissions:
        if omission.key() not in listed:
            grouped.setdefault((omission.rune, omission.path, omission.lead), []).append(omission)
    label = ledger.file if ledger is not None else str(ledger_path)
    for (rune_name, path, _lead), group in grouped.items():
        contexts[rune_name].error(path, _omission_message(group, label))
    found = {omission.key() for omission in omissions}
    for key, (index, entry) in listed.items():
        if key not in found and ledger is not None:
            ledger.error(
                f"[{index}]",
                f"this entry matches no omission: no {_flow(entry['record'])} record of {entry['rune']} names {entry['lead']} at {entry['selector']} and leaves out {entry['ligature']}. The ligature was added there, the letter dropped, the record changed, or the ligature can no longer join in that place; delete this entry. A changed record that still leaves the ligature out is reported again with its new line.",
            )


def _ledger_entries(ledger: _FileContext) -> dict[str, tuple[int, dict]]:
    """Return the ligature-omission ledger's entries by `_Omission.key`, each with its index, reporting a ledger that is not a list, an entry of the wrong shape and a repeated entry."""
    entries = ledger.data if ledger.data is not None else []
    if not isinstance(entries, list):
        ledger.error("", "the ligature-omission ledger is a YAML list of entries")
        return {}
    listed: dict[str, tuple[int, dict]] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) != set(_OMISSION_KEYS):
            ledger.error(
                f"[{index}]",
                f"an entry is a mapping of exactly {', '.join(_OMISSION_KEYS)}, as the loader prints it: - {{rune: qsShe, record: {{kind: contract, exit: baseline, by: 1}}, selector: when.right.family, lead: qsDay, ligature: qsDay_qsEat}}",
            )
            continue
        key = _omission_key(*(entry[name] for name in _OMISSION_KEYS))
        if key in listed:
            ledger.error(f"[{index}]", f"this entry repeats [{listed[key][0]}]; delete it")
            continue
        listed[key] = (index, entry)
    return listed


def outgoing_policy_record(record: PolicyRecord, source: Stance, target_stance: str) -> PolicyRecord | None:
    """Return a trailing component's exit-side policy record projected onto a ligature stance, or None when it does not apply. It applies when it is an extend or contract naming one of the source's exits, a prefer whose `cell` (and `over`, if present) name only the exit side, or a refuse naming one of the source's exits or neither side. A refusal naming neither side vetoes the only junction an entryless ligature has. Records that name an entry or another stance, or read the left neighbor, word position, or self entry, stay with the component. The caller handles bitmap bindings, which need an explicit exception and a ligature-local replacement."""
    if record.stance not in (None, source.name) or record.entry is not None:
        return None
    when = record.when
    if when.left is not None or when.word is not None or when.self_entry is not None:
        return None
    heights = set(source.surface.exits) | {
        unlock.exit for unlock in source.surface.unlocks if unlock.exit is not None
    }
    if record.kind == "prefer":
        if not record.cell or set(record.cell) != {"exit"}:
            return None
        if record.over is not None and set(record.over) != {"exit"}:
            return None
        if any(
            pattern["exit"] not in heights | {"none"} for pattern in (record.cell, record.over) if pattern
        ):
            return None
    elif record.kind == "refuse":
        if record.exit is not None and record.exit not in heights:
            return None
    elif record.kind not in ("extend", "contract") or record.exit not in heights:
        return None
    return replace(record, stance=target_stance)


def _inherit_ligature_outgoing(runes: dict[str, Rune], contexts: dict[str, _FileContext]) -> dict[str, Rune]:
    """Give each ligature stance the outgoing stroke it preserves from its trailing component (the stance's `outgoing:` declaration): the exit scopes, the exit-only unlocks with no left, word-position, or self-entry condition, and the applicable policy records (`outgoing_policy_record`). It also records the trailing stance each such ligature stance takes its kern records from (`KernBlock.inherits`); `engine/pipeline/kern.py` decides which of them apply, and a stance that opts out with `outgoing: {exception: …}` takes none. This runs before left-family transparency. The ligature keeps its own drawings. A missing exit row, a `toward:` override without an exception, an exception that matches nothing, and an inherited policy that binds a component bitmap are errors. These checks do not depend on the formation guard's probe of the unformed components."""
    resolved: dict[str, Rune] = {}
    visiting: set[str] = set()

    def inherit(name: str) -> Rune:
        if name in resolved:
            return resolved[name]
        rune = runes[name]
        context = contexts[name]
        if name in visiting:
            context.error("sequence", "cyclic outgoing inheritance")
            return rune
        visiting.add(name)
        stances = dict(rune.stances)
        kern_sources: dict[str, str] = {}
        records = {kind: list(getattr(rune.policy, kind)) for kind in _RECORD_KINDS}
        groups = dict(rune.policy.groups)
        source_rune = inherit(rune.sequence[-1]) if rune.sequence and rune.sequence[-1] in runes else None
        for stance_name, stance in rune.stances.items():
            raw = context.data["stances"][stance_name]
            declaration = raw.get("outgoing", {})
            path = f"stances.{stance_name}.outgoing"
            if not rune.sequence:
                if "outgoing" in raw:
                    context.error(path, "outgoing is only valid on a ligature stance")
                continue
            if "exception" in declaration:
                if not declaration["exception"].strip():
                    context.error(path, "an outgoing exception needs a reason")
                continue
            if source_rune is None:
                context.error(
                    path,
                    "the trailing component has no rune in the spec, so the stance must declare an outgoing exception",
                )
                continue
            source_name = declaration.get("stance")
            if source_name is None:
                if len(source_rune.stances) == 1:
                    source_name = next(iter(source_rune.stances))
                else:
                    context.error(
                        path,
                        "the trailing component has multiple stances; declare outgoing.stance explicitly",
                    )
                    continue
            source = source_rune.stances.get(source_name)
            if source is None:
                context.error(path, f"unknown trailing stance {source_name!r} on {source_rune.name}")
                continue
            kern_sources[stance_name] = source_name
            exceptions = declaration.get("exceptions", {})
            used: set[str] = set()

            def excepted(key: str) -> bool:
                if key not in exceptions:
                    return False
                used.add(key)
                if not exceptions[key].strip():
                    context.error(f"{path}.exceptions", f"{key} needs an exception reason")
                return True

            def condition(cond: Condition) -> Condition:
                renamed = []
                for group in cond.klass:
                    if group in source_rune.policy.groups:
                        key = f"{source_rune.name}.{group}"
                        groups[key] = source_rune.policy.groups[group]
                        renamed.append(key)
                    else:
                        renamed.append(group)
                return replace(
                    cond,
                    klass=tuple(renamed),
                    except_=tuple(condition(item) for item in cond.except_),
                    then=condition(cond.then) if cond.then else None,
                )

            def when(value: When) -> When:
                return replace(value, right=condition(value.right) if value.right else None)

            exits = dict(stance.surface.exits)
            raw_exits = (raw.get("surface") or {}).get("exits") or {}
            for height, row in source.surface.exits.items():
                key = f"surface.exits.{height}"
                if excepted(key):
                    continue
                local = exits.get(height)
                if local is None:
                    context.error(
                        path,
                        f"preserved outgoing join loses {key}; declare ligature-local geometry or an explicit exception",
                    )
                    continue
                scope = tuple(condition(item) for item in row.scope)
                if "toward" in raw_exits.get(height, {}) and local.scope != row.scope:
                    context.error(
                        path, f"{key}.toward overrides the trailing component; declare an explicit exception"
                    )
                exits[height] = replace(local, scope=scope)
            unlocks = list(stance.surface.unlocks)
            for index, unlock in enumerate(source.surface.unlocks):
                if unlock.exit is None or unlock.entry is not None or unlock.pairing is not None:
                    continue
                if unlock.when and (
                    unlock.when.left is not None
                    or unlock.when.self_entry is not None
                    or unlock.when.word is not None
                ):
                    continue
                key = f"surface.unlocks[{index}]"
                if not excepted(key):
                    unlocks.append(replace(unlock, when=when(unlock.when) if unlock.when else None))
            for kind in _RECORD_KINDS:
                for index, record in enumerate(getattr(source_rune.policy, kind)):
                    projected = outgoing_policy_record(record, source, stance_name)
                    if projected is None:
                        continue
                    key = f"policy.{kind}[{index}]"
                    if excepted(key):
                        if projected.bind is not None and key not in declaration.get("replacements", {}):
                            context.error(
                                f"{path}.replacements",
                                f"{key} binds a component bitmap; its exception needs a replacements entry naming the ligature-local policy",
                            )
                        continue
                    if projected.bind is not None:
                        context.error(
                            path,
                            f"{key} binds a component bitmap; declare an exception and a ligature-local policy",
                        )
                        continue
                    records[kind].append(replace(projected, when=when(projected.when)))
            for key in exceptions.keys() - used:
                context.error(
                    f"{path}.exceptions",
                    f"{key!r} does not name an applicable inherited exit, unlock, or policy",
                )
            for key, replacement in declaration.get("replacements", {}).items():
                match = re.fullmatch(r"policy\.(refuse|prefer|extend|contract)\[(\d+)\]", replacement)
                if key not in used or not key.startswith("policy.") or match is None:
                    context.error(
                        f"{path}.replacements",
                        f"{key!r} must name an excepted source policy and point to a local policy record",
                    )
                    continue
                kind, index_text = match.groups()
                local_records = getattr(rune.policy, kind)
                index = int(index_text)
                if (
                    not key.startswith(f"policy.{kind}[")
                    or index >= len(local_records)
                    or local_records[index].stance not in (None, stance_name)
                ):
                    context.error(
                        f"{path}.replacements",
                        f"{replacement!r} must name a local record of the same kind applicable to {stance_name}",
                    )
            stances[stance_name] = replace(
                stance, surface=replace(stance.surface, exits=exits, unlocks=tuple(unlocks))
            )
        visiting.remove(name)
        resolved[name] = replace(
            rune,
            stances=stances,
            policy=replace(
                rune.policy, groups=groups, **{kind: tuple(items) for kind, items in records.items()}
            ),
            kern=replace(rune.kern, inherits=kern_sources),
        )
        return resolved[name]

    for name in runes:
        inherit(name)
    return {name: resolved[name] for name in runes}


def _resolve_groups(
    context: _FileContext,
    policy_raw: dict,
    classes: dict[str, frozenset[str]],
    by_trailing: dict[str, tuple[str, ...]],
) -> dict[str, frozenset[str]]:
    resolved: dict[str, frozenset[str]] = {}
    for group_name, group in (policy_raw.get("groups") or {}).items():
        members: set[str] = set()
        for atom in group.get("union", ()) or ():
            if atom.get("trait") or atom.get("stance"):
                warnings.warn(
                    f"{context.file}: policy.groups.{group_name} carries a trait/stance qualifier; the frozen model resolves groups at family grain, so the qualifier is widened away",
                    SpecWarning,
                    stacklevel=2,
                )
            members.update(_expanded_family(_as_tuple(atom.get("family")), by_trailing))
            for klass in _as_tuple(atom.get("class")):
                members.update(classes.get(klass, frozenset()))
        for atom in group.get("minus", ()) or ():
            removed = set(_as_tuple(atom.get("family")))
            for klass in _as_tuple(atom.get("class")):
                removed.update(classes.get(klass, frozenset()))
            if not (atom.get("trait") or atom.get("stance")):
                members -= removed
            else:
                warnings.warn(
                    f"{context.file}: policy.groups.{group_name} subtracts a qualified atom; family-grain resolution keeps the families (the qualifier cannot be honored)",
                    SpecWarning,
                    stacklevel=2,
                )
        resolved[group_name] = frozenset(members)
    return resolved


def _pad_left_targets(raw: dict) -> list[tuple[str, str, str, Bitmap]]:
    """Return each `policy.pad_left` record's stance, that stance's one exit height, and the name and rows of its padded bitmap: the stance's own rows with `by` blank columns in front, which the record binds on that exit."""
    stances = raw.get("stances") or {}
    rows = _stance_rows(raw)
    targets = []
    for record in (raw.get("policy") or {}).get("pad_left", ()):
        stance_name = record.get("stance") or next(iter(stances))
        stance_raw = stances[stance_name]
        (exit_height,) = rows[stance_name]["exit"]
        padded = Bitmap(
            rows=tuple(" " * record["by"] + row for row in stance_raw["bitmap"]),
            y_offset=stance_raw.get("y_offset", 0),
        )
        targets.append((stance_name, exit_height, f"padded-left-{record['by']}", padded))
    return targets


def _build_rune(
    context: _FileContext,
    classes: dict[str, frozenset[str]],
    by_trailing: dict[str, tuple[str, ...]],
) -> Rune:
    raw = context.data
    ductus = dict(raw.get("ductus") or {})
    pads = _pad_left_targets(raw)
    stances = {}
    for stance_name, stance_raw in (raw.get("stances") or {}).items():
        base_path = f"stances.{stance_name}"
        stances[stance_name] = Stance(
            name=stance_name,
            motion=stance_raw["motion"],
            traits=tuple(stance_raw.get("traits") or ()),
            bitmap=Bitmap(rows=tuple(stance_raw["bitmap"]), y_offset=stance_raw.get("y_offset", 0)),
            bitmaps={
                **{name: _bitmap(drawing) for name, drawing in (stance_raw.get("bitmaps") or {}).items()},
                **{name: padded for target, _height, name, padded in pads if target == stance_name},
            },
            surface=_surface(stance_raw.get("surface"), context, f"{base_path}.surface"),
        )
    policy_raw = raw.get("policy") or {}
    policy = Policy(
        order=tuple(policy_raw.get("order") or ()),
        refuse=tuple(
            _policy_record("refuse", record, context.provenance(f"policy.refuse[{index}]"))
            for index, record in enumerate(policy_raw.get("refuse", ()))
        ),
        prefer=tuple(
            _policy_record("prefer", record, context.provenance(f"policy.prefer[{index}]"))
            for index, record in enumerate(policy_raw.get("prefer", ()))
        ),
        extend=tuple(
            _policy_record("extend", record, context.provenance(f"policy.extend[{index}]"))
            for index, record in enumerate(policy_raw.get("extend", ()))
        ),
        contract=(
            *(
                _policy_record("contract", record, context.provenance(f"policy.contract[{index}]"))
                for index, record in enumerate(policy_raw.get("contract", ()))
            ),
            *(
                _policy_record(
                    "contract",
                    {**record, "by": None, "stance": stance_name, "exit": height, "bind": name},
                    context.provenance(f"policy.pad_left[{index}]"),
                )
                for index, (record, (stance_name, height, name, _padded)) in enumerate(
                    zip(policy_raw.get("pad_left", ()), pads)
                )
            ),
        ),
        resolve=tuple(
            _resolve_record(
                context, record, f"policy.resolve[{index}]", context.provenance(f"policy.resolve[{index}]")
            )
            for index, record in enumerate(policy_raw.get("resolve", ()))
        ),
        groups=_resolve_groups(context, policy_raw, classes, by_trailing),
    )
    seen_ids: dict[str, str] = {}
    for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
        for record in getattr(policy, kind):
            if record.id is None:
                continue
            if record.id in seen_ids:
                context.error(
                    str(record.provenance.path) if record.provenance else f"policy.{kind}",
                    f"record id {record.id!r} is already used by {seen_ids[record.id]} — ids are unique within a rune",
                )
            elif record.provenance is not None:
                seen_ids[record.id] = record.provenance.path
    return Rune(
        name=raw["rune"],
        codepoint=raw.get("codepoint"),
        sequence=tuple(raw["sequence"]) if raw.get("sequence") else None,
        ductus=ductus,
        notes=raw.get("notes"),
        mono=_bitmap(raw["mono"]) if raw.get("mono") else None,
        stances=stances,
        policy=policy,
        cosmetic=_cosmetic_block(raw["rune"], raw, context),
        kern=_kern_block(raw["rune"], raw, context),
    )


def _check_variation_sequences(
    registry_context: _FileContext, raw: dict, contexts: list[_FileContext]
) -> None:
    """Report a selector outside the two variation-selector blocks (U+FE00–U+FE0F and U+E0100–U+E01EF) or given two records, a font named twice, and a variation sequence whose rune is not a registered letter with a code point, since a sequence starts from a code point, or whose stance the rune's file does not declare. A rune whose file this store does not hold is checked against the registry alone, as a fixture store holds only some runes."""
    families = raw.get("families") or {}
    stances_by_rune = {
        context.data["rune"]: set((context.data.get("stances") or {}))
        for context in contexts
        if isinstance(context.data, dict) and isinstance(context.data.get("rune"), str)
    }
    seen: set[int] = set()
    entries: list[dict] = raw.get("variation_sequences") or []
    for index, entry in enumerate(entries):
        selector = entry["selector"]
        if not (0xFE00 <= selector <= 0xFE0F or 0xE0100 <= selector <= 0xE01EF):
            registry_context.error(
                f"variation_sequences[{index}].selector", f"U+{selector:04X} is not a variation selector"
            )
        if selector in seen:
            registry_context.error(
                f"variation_sequences[{index}].selector", f"U+{selector:04X} has another record"
            )
        seen.add(selector)
        fonts = list(entry["fonts"])
        if len(set(fonts)) != len(fonts):
            registry_context.error(f"variation_sequences[{index}].fonts", f"names a font twice: {fonts}")
        for rune_name, stance in entry["runes"].items():
            path = f"variation_sequences[{index}].runes.{rune_name}"
            info = families.get(rune_name)
            if not isinstance(info, dict) or info.get("codepoint") is None:
                registry_context.error(
                    path, f"{rune_name!r} is not a registered letter with a code point to start a sequence"
                )
                continue
            stances = stances_by_rune.get(rune_name)
            if stances is not None and stance not in stances:
                registry_context.error(path, f"{rune_name} declares no stance {stance!r}")


def _build_registry(raw: dict, classes: dict[str, frozenset[str]]) -> ScriptRegistry:
    features_raw = dict(raw.get("features") or {})
    interactions = tuple(tuple(group) for group in features_raw.pop("interactions", ()))
    return ScriptRegistry(
        heights=dict(raw["heights"]),
        boundary_tokens={
            name: BoundaryToken(codepoint=token["codepoint"], splits_runs=token["splits_runs"])
            for name, token in (raw.get("boundary_tokens") or {}).items()
        },
        features={
            tag: FeatureInfo(
                kind=info["kind"], description=info.get("description", ""), overlay=info.get("overlay")
            )
            for tag, info in features_raw.items()
        },
        interactions=interactions,
        predicate_classes=classes,
        families={
            name: FamilyInfo(
                codepoint=info.get("codepoint"),
                sequence=tuple(info["sequence"]) if info.get("sequence") else None,
            )
            for name, info in (raw.get("families") or {}).items()
        },
        kern_glyphs=tuple(raw.get("kern_glyphs") or ()),
        variation_sequences={
            entry["selector"]: VariationSelector(fonts=tuple(entry["fonts"]), runes=dict(entry["runes"]))
            for entry in raw.get("variation_sequences") or ()
        },
    )


def _flag_duplicate_groups(contexts: list[_FileContext], runes: dict[str, Rune]) -> None:
    seen: dict[frozenset[str], list[tuple[str, str]]] = {}
    for rune in runes.values():
        for group_name, members in rune.policy.groups.items():
            seen.setdefault(members, []).append((rune.name, group_name))
    for members, owners in seen.items():
        if len(owners) > 1:
            described = ", ".join(f"{rune}.{group}" for rune, group in owners)
            warnings.warn(
                f"rune-local groups with identical membership across files: {described}; candidates for one predicate class in glyph_data/script.yaml, which holds the only sets shared across runes",
                SpecWarning,
                stacklevel=2,
            )


def load_spec(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path = DEFAULT_KERN_GLYPHS_PATH,
    omissions_path: Path | None = None,
) -> ResolvedSpec:
    """Load the rune files under `runes_dir` and the registry at `registry_path` into a `ResolvedSpec`, with the registry's kern glyphs read from the glyph file at `glyphs_path` (`_load_kern_glyphs`), which a registry that lists none never opens. The right-facing ligature omissions are held to the ledger at `omissions_path` (`_check_ligature_omissions`): the checkout's own store to `DEFAULT_LIGATURE_OMISSIONS_PATH` when none is given, and any other store, such as a fixture's or an accepted snapshot's, only when one is."""
    issues: list[SpecIssue] = []
    rune_checker = _load_schema(schema_dir, "rune.schema.json")
    script_checker = _load_schema(schema_dir, "script.schema.json")

    registry_context = _FileContext(registry_path, issues)
    if not isinstance(registry_context.data, dict):
        registry_context.error("", "the registry must be a YAML mapping")
        raise SpecError.from_issues(issues)
    for path, message in script_checker.check(registry_context.data):
        registry_context.error(path, message)
    registry_clean = not issues

    rune_paths = sorted(runes_dir.glob("*.yaml"))
    if not rune_paths:
        raise SpecError(str(runes_dir), "", f"no rune files found under {runes_dir}")
    contexts: list[_FileContext] = []
    schema_clean: dict[int, bool] = {}
    shallow_safe: set[int] = set()
    for path in rune_paths:
        context = _FileContext(path, issues)
        if not isinstance(context.data, dict):
            context.error("", "a rune file must be a YAML mapping")
            continue
        schema_errors = rune_checker.check(context.data)
        for error_path, message in schema_errors:
            context.error(error_path, message)
        schema_clean[id(context)] = not schema_errors
        if not any(message.startswith(_KEY_TYPE_ERROR) for _, message in schema_errors):
            shallow_safe.add(id(context))
        contexts.append(context)
    if not registry_clean:
        raise SpecError.from_issues(issues)

    registry_raw = registry_context.data
    registry_families = registry_raw.get("families") or {}
    registry_classes = registry_raw.get("predicate_classes") or {}
    registry_features = {tag for tag in (registry_raw.get("features") or {}) if tag != "interactions"}
    cosmetic_features = frozenset(
        tag
        for tag, info in (registry_raw.get("features") or {}).items()
        if tag != "interactions" and isinstance(info, dict) and info.get("overlay") == COSMETIC_OVERLAY
    )
    for group in (registry_raw.get("features") or {}).get("interactions", ()):
        for tag in group:
            if tag not in registry_features:
                registry_context.error(
                    "features.interactions", f"interaction names unregistered feature {tag!r}"
                )
    for family_name, info in registry_families.items():
        for position, member in enumerate(info.get("sequence") or ()):
            if member not in registry_families:
                registry_context.error(
                    f"families.{family_name}.sequence[{position}]",
                    f"unknown family {member!r} in ligature sequence",
                )
    _check_variation_sequences(registry_context, registry_raw, contexts)

    for context in contexts:
        linter = _Linter(context, registry_families, registry_classes, registry_features, cosmetic_features)
        if id(context) in shallow_safe:
            linter.run_shallow()
        if schema_clean[id(context)]:
            linter.run_deep()
    if issues:
        raise SpecError.from_issues(issues)

    rune_raws = {context.data["rune"]: context.data for context in contexts}
    if len(rune_raws) != len(contexts):
        names = [context.data["rune"] for context in contexts]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        raise SpecError(str(runes_dir), "", f"duplicate rune files for {duplicates}")

    _resolve_left_bitmaps(contexts, rune_raws)
    if issues:
        raise SpecError.from_issues(issues)
    classes = _evaluate_predicate_classes(registry_raw, rune_raws)
    by_trailing = _ligatures_by_trailing(rune_raws)
    runes = {context.data["rune"]: _build_rune(context, classes, by_trailing) for context in contexts}
    if issues:
        raise SpecError.from_issues(issues)
    context_by_rune = {context.data["rune"]: context for context in contexts}
    if omissions_path is None and runes_dir.resolve() == DEFAULT_RUNES_DIR.resolve():
        omissions_path = DEFAULT_LIGATURE_OMISSIONS_PATH
    if omissions_path is not None:
        _check_ligature_omissions(context_by_rune, classes, runes, omissions_path, issues)
        if issues:
            raise SpecError.from_issues(issues)
    kern_glyph_names = tuple(registry_raw.get("kern_glyphs") or ())
    _check_kern(runes, context_by_rune, classes, frozenset(kern_glyph_names))
    if issues:
        raise SpecError.from_issues(issues)
    runes = _inherit_ligature_outgoing(runes, context_by_rune)
    if issues:
        raise SpecError.from_issues(issues)
    runes = _expand_ligature_lefts(runes, by_trailing)
    for rune in runes.values():
        for record in rune.policy.resolve:
            if record.against is None:
                continue
            target_name, target_id = record.against
            path = record.provenance.path if record.provenance else "policy.resolve"
            target = runes.get(target_name)
            if target is None:
                context_by_rune[rune.name].error(
                    path, f"resolve names unknown rune {target_name!r} in against:"
                )
                continue
            if target_id is not None:
                target_ids = {
                    r.id
                    for kind in ("refuse", "prefer", "extend", "contract", "resolve")
                    for r in getattr(target.policy, kind)
                    if r.id is not None
                }
                if target_id not in target_ids:
                    context_by_rune[rune.name].error(
                        path,
                        f"resolve's against: names no record — {target_name} has no record with id {target_id!r}",
                    )
    if issues:
        raise SpecError.from_issues(issues)
    _flag_duplicate_groups(contexts, runes)
    kern_glyphs, kern_groups = _load_kern_glyphs(
        kern_glyph_names, glyphs_path, registry_context, issues, rune_checker, runes, classes
    )
    if issues:
        raise SpecError.from_issues(issues)
    registry = _build_registry(registry_raw, classes)
    return ResolvedSpec(runes=runes, registry=registry, kern_glyphs=kern_glyphs, kern_groups=kern_groups)


def switch_runes() -> tuple[str, ...] | None:
    """Return the rune names the alphabet switch (`RUNES_ENV`) lists, sorted and without repeats, or None when it is unset. The value is a comma-separated list of rune names, and blanks around a name are dropped. A set value that names nothing gives an empty tuple, which `narrowed` refuses."""
    value = os.environ.get(RUNES_ENV)
    if value is None:
        return None
    return tuple(sorted({name.strip() for name in value.split(",") if name.strip()}))


def alphabet_token() -> str | None:
    """Return the alphabet token, the switch's rune names (`switch_runes`) joined by commas, or None when the switch is unset. While the switch is set, the token joins every stamp over a build's enumeration or the artifacts beside it: the tables' stamp (`run_build.tables_inputs`), the run_build skip key (`artifact_cycle.run_build_skip_lines`), the Stage A record (`fingerprint.stage_a`) and the settle memo's stamp (`settle_memo_keys.settle_memo_stamp`), so an enumeration or record made over the whole alphabet never reads current to a process on a small one, nor the reverse. While it is unset, no stamp carries anything for it."""
    runes = switch_runes()
    return None if runes is None else ",".join(runes)


def alphabet_lines() -> list[str]:
    """Return the `label\\tvalue` line a stamp built from such lines appends while the switch is set, `ALPHABET_LABEL` and `alphabet_token`, or no line while it is unset."""
    token = alphabet_token()
    return [] if token is None else [f"{ALPHABET_LABEL}\t{token}"]


def narrowed(spec: ResolvedSpec, names: Iterable[str]) -> ResolvedSpec:
    """Return `spec` holding only the runes `names` lists, in its own rune order, with its registry, predicate classes and every rune's resolved records as the whole store left them. A ligature is kept only when it is named, and naming one is refused unless every component it names is named too, as is naming no rune or a rune the store does not hold, so the alphabet a build runs on is exactly the one named. The result carries `narrowed` (`model.ResolvedSpec.narrowed`) when it holds fewer runes than `spec`, or `spec` is already narrowed, so naming every rune of the store gives a spec the kern stage treats as the whole alphabet."""
    wanted = frozenset(names)
    if not wanted:
        raise SpecError(RUNES_ENV, "", "names no runes")
    unknown = sorted(wanted - spec.runes.keys())
    if unknown:
        raise SpecError(RUNES_ENV, "", f"names runes the store does not hold: {', '.join(unknown)}")
    stranded = sorted(
        name for name in wanted if (sequence := spec.runes[name].sequence) and not set(sequence) <= wanted
    )
    if stranded:
        raise SpecError(
            RUNES_ENV, "", f"names ligatures without every component they name: {', '.join(stranded)}"
        )
    runes = {name: rune for name, rune in spec.runes.items() if name in wanted}
    return replace(spec, runes=runes, narrowed=spec.narrowed or len(runes) < len(spec.runes))


def small_alphabet_refusal(what: str) -> str | None:
    """Return why `what`, an entry point that writes the live tree's builds, corpus or verdict store, refuses to run, or None when it may. It refuses while the alphabet switch (`RUNES_ENV`) is set, unless `CYCLE_RUN_ENV` says the fault kit started it (`FAULT_KIT_RUN`), so a shell that leaks the switch cannot build a small alphabet into the live tree. The artifact cycle, run_build's command line, the review build and the land each call it first. `CYCLE_RUN_ENV` restates `cycle_timings.CYCLE_RUN_ENV` and `FAULT_KIT_RUN` `fault_kit.CYCLE_RUN_VALUE`, because this module is in the settle memo's code closure (`settle_memo_keys.SETTLE_MEMO_CODE_PATHS`), whose walk stops only at modules that import nothing outside its stop-set, and cycle_timings does."""
    if RUNES_ENV not in os.environ or os.environ.get(CYCLE_RUN_ENV) == FAULT_KIT_RUN:
        return None
    return (
        f"{what} refuses: {RUNES_ENV} is set ({os.environ[RUNES_ENV]!r}), which narrows the alphabet, "
        f"and only the fault kit ({CYCLE_RUN_ENV}={FAULT_KIT_RUN}) builds a small alphabet, in a tree of its own; "
        f"unset {RUNES_ENV} to run {what} on the whole alphabet"
    )


def load_default_spec() -> ResolvedSpec:
    """Load the rune files, the registry and the schemas this checkout holds. When the alphabet switch (`RUNES_ENV`) is set, the whole store loads and resolves first, so `against:` targets and the predicate classes resolve against every rune, and the result is `narrowed` to the runes the switch names (`switch_runes`)."""
    spec = load_spec(DEFAULT_RUNES_DIR, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR)
    runes = switch_runes()
    return spec if runes is None else narrowed(spec, runes)


def spec_structure_digest(spec: ResolvedSpec) -> str:
    """Return a hash of the resolved-spec facts that cross rune boundaries, which can change a result even when none of the rune files it names changed: the alphabet and its ligature sequences (which determine formation pairs, the enumeration set, and `_expand_ligature_lefts`' rewrite of other runes' left conditions), the registry predicate classes (whose membership depends on every rune's surface), and the resolved rune-local groups (whose membership can change through class atoms and ligature expansion). A change to any of these invalidates everything stamped with it: the settle memo's stamp, `run_build.locality_lines`, and the deep replay's structure stamp (`artifact_cycle.deep_replay_structure_stamp`)."""
    payload = {
        "runes": {name: list(rune.sequence) if rune.sequence else None for name, rune in spec.runes.items()},
        "classes": {name: sorted(members) for name, members in spec.registry.predicate_classes.items()},
        "groups": {
            name: {group: sorted(members) for group, members in rune.policy.groups.items()}
            for name, rune in spec.runes.items()
            if rune.policy.groups
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def capability_features(spec: ResolvedSpec) -> list[str]:
    """Return every feature tag any stance unlocks, sorted: all the capability routes a settlement can take. No single rune's digest covers this set, so the stamps that depend on it hash it whole."""
    return sorted(
        {
            unlock.feature
            for rune in spec.runes.values()
            for stance in rune.stances.values()
            for unlock in stance.surface.unlocks
        }
    )


def rune_closure(spec: ResolvedSpec) -> dict[str, frozenset[str]]:
    """Return, for each rune, itself plus its trailing component and `resolve.against` targets, followed transitively. Ligature outgoing inheritance reads the trailing component's policy and permissions even in windows that contain only the formed glyph, and a stance that opts out with an exception keeps the dependency too, which can only cause extra invalidation. Other cross-rune dependencies go through the resolved spec structure, which is stamped whole-store (`spec_structure_digest`)."""
    edges: dict[str, set[str]] = {}
    for name, rune in spec.runes.items():
        targets = set()
        if rune.sequence and rune.sequence[-1] in spec.runes:
            targets.add(rune.sequence[-1])
        for records in (
            rune.policy.refuse,
            rune.policy.prefer,
            rune.policy.extend,
            rune.policy.contract,
            rune.policy.resolve,
        ):
            for record in records:
                if record.against is not None and record.against[0] in spec.runes:
                    targets.add(record.against[0])
        edges[name] = targets
    closure: dict[str, frozenset[str]] = {}
    for name in spec.runes:
        seen = {name}
        frontier = [name]
        while frontier:
            for target in edges.get(frontier.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    frontier.append(target)
        closure[name] = frozenset(seen)
    return closure
