"""The parity harness between Python's spec loader (`engine/pipeline/spec_load.py` with `engine/pipeline/kernel_io.py`) and the Rust one (`engine/spec-rs`, run through `engine/tools/spec_exec.py`), which `engine/test_spec_parity.py` drives.

A load is compared by `classify`, Python's outcome (`python_outcome`, `outcome_from`) against the binary's `ams-spec load` document. On a load both accept, the dump, the kern payload and the extras must be byte for byte the same and the warnings the same list. On a load both refuse, the error's class and each issue's file, path, line and message must be equal, issue by issue in order. Anything else is a difference unless it falls under one of the named classes (`CLASSES`), which hold the cases the Rust loader deliberately reads otherwise, and each class must show its evidence:

- The YAML constructs the two readers read differently, which `file_facts` finds in each input's text: a plain scalar YAML 1.1 types otherwise than the YAML 1.2 core schema, a `<<` merge key, and the constructs the Rust reader refuses (a plain integer with a leading zero or outside 64 bits, a tag, a `%` directive, a key its mapping already holds). Each is rewritten in a scratch copy of the inputs to a text both readers read alike, and both loaders load the copy (`_normalized`): the difference is the constructs' only when the two outcomes on the copy are the same (or the same issues in an order Python's string hash decides, as for `python-hash-order` below), and, where the Rust reader read every rewritten construct, when the binary's outcome on the copy is its outcome on the original; where it refused one, each file holding one must be refused by a reader's issue with its evidence (below), and every other issue the binary reports on the original must be an issue on the copy too.
- An issue the binary marks as its YAML reader's (`reader`) must name a file holding the construct its message names, at its line: in PyYAML's reading of the file, or, past the line where PyYAML's parse of a text it refuses stops, in the text of the line (`_READER_REFUSALS`). When no rewrite settles the load, every issue that differs must then be in a file the reader refused, except where Python raised a YAML error.
- A YAML error Python raises must be the error PyYAML raises on the file Python was reading (`yaml-syntax`).
- A Python error other than a `SpecError` or a YAML error (`python-crash`) must have been raised while Python held a file the binary names in one of its issues (`Outcome.crash_files`).
- The same issues in another order (`python-hash-order`) are accepted only once Python, rerun under other `PYTHONHASHSEED`s, is seen to order them differently itself. Python walks a `set` of strings in four places whose order follows the hash: the extra keys an `additionalProperties` subschema visits, an outgoing declaration's unused exceptions (`spec_load.py:2259`), the members of a `!!set` printed in a type message, and families with equal sort keys in the "add X, Y to …" suggestion of `_lint_one_record_per_shape`.

`RecordingPlugin`, loaded into a pytest run of the loader's own test modules with `-p engine.tools.spec_parity` and `RECORD_ENV` naming a directory, wraps `spec_load.load_spec` so every load those tests make, the failing ones included, is classified on the spot and written to that directory as one JSON line. The wrapper hands the test Python's own result, warnings and exception unchanged.

`mutate_text`, `mutate_data` and `mutate_gently` are the fuzzing mutations: edits to a YAML text that break or bend its syntax, edits to its parsed document (a key deleted or renamed, a scalar's type changed, a list entry repeated or moved), and edits a schema most likely still accepts (a rune name for another, a height for another), so the load reaches the lints and the resolution.

Run as `python -m engine.tools.spec_parity <json arguments>`, the module prints Python's outcome for one load as JSON, which `classify` reads under another hash seed.
"""

from __future__ import annotations

import collections
import datetime
import functools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml

from engine.pipeline import kernel_io, model, spec_load
from engine.tools import spec_exec

RECORD_ENV = "AMS_SPEC_PARITY_RECORD"
SAME = "same"
DIFFER = "differ"
CLASSES = {
    "yaml-syntax": "a text PyYAML refuses, with the error PyYAML raises on the file Python was reading (the Rust reader words its own error, and reads some texts PyYAML refuses, such as one holding U+0007)",
    "yaml-strictness": "a text PyYAML reads and the Rust reader refuses: a plain integer with a leading zero or outside 64 bits, a tag, a `%` directive, an alias to a collection that holds it, or a text the parser holds to the YAML 1.2 rules PyYAML relaxes, such as a multi-line quoted scalar whose closing line is indented no deeper than its key, which PyYAML's own emitter writes",
    "yaml-1.1-typing": "a plain scalar YAML 1.1 types otherwise than the YAML 1.2 core schema (`yes`, `on`, `1_000`, `1:30`, `2001-12-14`, `0o17`, `1e3`, `=`), which can turn an accepted value into a refused one or the reverse",
    "yaml-merge-key": "a `<<` merge key, which PyYAML merges and the Rust reader keeps as a key named `<<`",
    "yaml-duplicate-key": "a mapping that holds a key twice, where PyYAML keeps the last value and the Rust reader refuses the file",
    "python-crash": "a Python error the Python loader lets escape on an unexpected shape, where the Rust loader reports an issue in the file Python was reading",
    "python-hash-order": "the same issues in another order, where Python's own order changes with the string hash",
}
# The seeds Python is rerun under, stopping at the first that orders the issues otherwise: a set of two keys can keep one order under many seeds in a row.
HASH_SEEDS = tuple(range(1, 17))


def _error_names(error: type) -> set[str]:
    return {error.__name__}.union(*(_error_names(subclass) for subclass in error.__subclasses__()))


# The class names of PyYAML's errors, `ParserError` and `ScannerError` among them, which its package namespace does not export.
YAML_ERRORS = frozenset(_error_names(yaml.YAMLError))


class LoadInputs(NamedTuple):
    """The files one load reads, in the order `spec_load.load_spec` takes them."""

    runes_dir: Path
    registry_path: Path
    schema_dir: Path
    glyphs_path: Path
    omissions_path: Path | None = None

    def files(self) -> list[Path]:
        """Every YAML file the load can read."""
        paths = [
            *sorted(Path(self.runes_dir).glob("*.yaml")),
            Path(self.registry_path),
            Path(self.glyphs_path),
        ]
        if self.omissions_path is not None:
            paths.append(Path(self.omissions_path))
        return [path for path in paths if path.is_file()]


@dataclass
class Outcome:
    """One load's outcome as the comparison reads it: the warnings, the three documents' texts for a load, or the error (`{"kind", "message", "issues"}`, `issues` a list of `{"file", "path", "line", "message"}` for a `SpecError` and None otherwise), and for an error other than a `SpecError`, the labels of the files Python held where it was raised."""

    warnings: list[str]
    texts: list[str] | None = None
    error: dict | None = None
    crash_files: list[str] | None = None


def extras(spec: model.ResolvedSpec) -> dict[str, Any]:
    """The fields the dump leaves out that the kern payload does not carry, through the dump's codec: each rune's cosmetic records, the registry's variation sequences as `[selector, VariationSelector]` pairs, and its kern glyph names."""
    return {
        "cosmetic": {
            name: [kernel_io._encode(model.CosmeticRecord, record) for record in rune.cosmetic]
            for name, rune in spec.runes.items()
        },
        "variation_sequences": [
            [selector, kernel_io._encode(model.VariationSelector, sequences)]
            for selector, sequences in spec.registry.variation_sequences.items()
        ],
        "kern_glyphs": list(spec.registry.kern_glyphs),
    }


def _crash_files(error: BaseException) -> list[str]:
    """The labels of the files (`spec_load._FileContext`) the innermost frame of the error's traceback that holds any holds."""
    files: list[str] = []
    trace = error.__traceback__
    while trace is not None:
        held = sorted(
            {
                value.file
                for value in trace.tb_frame.f_locals.values()
                if isinstance(value, spec_load._FileContext) and hasattr(value, "file")
            }
        )
        if held:
            files = held
        trace = trace.tb_next
    return files


def outcome_from(
    spec: model.ResolvedSpec | None, error: BaseException | None, caught: Sequence[warnings.WarningMessage]
) -> Outcome:
    """The outcome of a load that returned `spec` or raised `error`, with the warnings it raised."""
    warned = [str(entry.message) for entry in caught if issubclass(entry.category, spec_load.SpecWarning)]
    if spec is not None:
        try:
            texts = [
                kernel_io.spec_bytes(spec).decode("utf-8").rstrip("\n"),
                json.dumps(kernel_io.kern_payload(spec), separators=(",", ":")),
                json.dumps(extras(spec), separators=(",", ":")),
            ]
            return Outcome(warned, texts=texts)
        except Exception as failure:
            error = failure
    issues = None
    crash_files = None
    if isinstance(error, spec_load.SpecError):
        issues = [
            {"file": issue.file, "path": issue.path, "line": issue.line, "message": issue.message}
            for issue in error.issues
        ]
    elif error is not None:
        crash_files = _crash_files(error)
    return Outcome(
        warned,
        error={"kind": type(error).__name__, "message": str(error), "issues": issues},
        crash_files=crash_files,
    )


def python_outcome(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path | None = None,
    omissions_path: Path | None = None,
    runes: str | None = None,
    load: Callable[..., model.ResolvedSpec] | None = None,
) -> Outcome:
    """Python's outcome for the load `spec_exec.load_arguments` describes, made by `load` (`spec_load.load_spec` when None)."""
    spec: model.ResolvedSpec | None = None
    error: BaseException | None = None
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            spec = (load or spec_load.load_spec)(
                runes_dir,
                registry_path,
                schema_dir,
                spec_load.DEFAULT_KERN_GLYPHS_PATH if glyphs_path is None else glyphs_path,
                omissions_path,
            )
            if runes is not None:
                spec = spec_load.narrowed(
                    spec, sorted({name.strip() for name in runes.split(",") if name.strip()})
                )
        except Exception as failure:
            spec, error = None, failure
    return outcome_from(spec, error, caught)


def rerun_under_seed(arguments: Mapping[str, str | None], seed: int) -> Outcome:
    """Python's outcome for one load in a process of its own under `PYTHONHASHSEED=seed`."""
    environment = {**os.environ, "PYTHONHASHSEED": str(seed)}
    finished = subprocess.run(
        [sys.executable, "-m", "engine.tools.spec_parity", json.dumps(arguments)],
        cwd=spec_load.REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if finished.returncode != 0:
        raise RuntimeError(f"the seeded rerun failed: {finished.stderr[-2000:]}")
    return Outcome(**json.loads(finished.stdout))


_INT_12 = re.compile(r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+")
_FLOAT_12 = re.compile(
    r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?|[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN)"
)
_LEADING_ZERO = re.compile(r"[-+]?0[0-9]+")
_TAG = re.compile(r"(?:&[^\s,\[\]{}]+\s+)?(![^\s,\[\]{}]*)")
_INT_64 = range(-(2**63), 2**63)


def core_12(text: str) -> Any:
    """A plain scalar as the YAML 1.2 core schema reads it, close enough to classify a difference: the binary's outcome on a copy written from it is held to its outcome on the original."""
    if text in ("", "~", "null", "Null", "NULL"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if _INT_12.fullmatch(text):
        if text.startswith(("0x", "0o")):
            return int(text[2:], 16 if text[1] == "x" else 8)
        return int(text)
    if _FLOAT_12.fullmatch(text):
        if text.lstrip("+-") in (".inf", ".Inf", ".INF"):
            return float("-inf") if text.startswith("-") else float("inf")
        if text in (".nan", ".NaN", ".NAN"):
            return float("nan")
        return float(text)
    return text


def _quoted(text: str) -> str:
    """A double-quoted YAML scalar both readers read as `text`."""
    out = ['"']
    for character in text:
        code = ord(character)
        if character in '"\\':
            out.append("\\" + character)
        elif character == "\n":
            out.append("\\n")
        elif character == "\t":
            out.append("\\t")
        elif (
            code < 0x20
            or 0x7F <= code <= 0x9F
            or code in (0x2028, 0x2029, 0xFEFF, 0xFFFE, 0xFFFF)
            or 0xD800 <= code <= 0xDFFF
        ):
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
        else:
            out.append(character)
    out.append('"')
    return "".join(out)


def _written(value: Any) -> str | None:
    """A YAML scalar both readers read as `value`, or None for a value they cannot both read."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value) if value in _INT_64 else None
    if isinstance(value, float):
        if value != value:
            return ".nan"
        if value in (float("inf"), float("-inf")):
            return ".inf" if value > 0 else "-.inf"
        text = repr(value)
        mantissa, _, exponent = text.partition("e")
        if "." not in mantissa:
            mantissa += ".0"
        return f"{mantissa}e{exponent}" if exponent else mantissa
    if isinstance(value, str):
        return _quoted(value)
    return None


def _keeping_lines(old: str, new: str) -> str:
    """`new` in the place of `old`, followed by as many line breaks as `old` holds and by its trailing blanks, so every later line keeps its number and indentation."""
    body = old.rstrip(" \t\r\n")
    return new + "\n" * body.count("\n") + old[len(body) :]


def _blank(old: str) -> str:
    return "".join(character if character in "\r\n" else " " for character in old)


@dataclass
class FileFacts:
    """What `file_facts` finds in one file: the error the Python loader's YAML reading raises on it (`(kind, message)`), the rewrites to a text both readers read alike (`(start, end, replacement, kind)`, in characters), and the evidence for each refusal the Rust reader can make (`(kind, line)` or `(kind, line, text)`, and the nesting depth, the alias expansion and whether an alias encloses itself), found in PyYAML's reading of the text up to `parsed_to`, the line PyYAML's parse stops at when it does."""

    error: tuple[str, str] | None = None
    rewrites: list[tuple[int, int, str, str]] = field(default_factory=list)
    evidence: set[tuple] = field(default_factory=set)
    depth: int = 0
    expansion: int = 0
    cyclic: bool = False
    parsed_to: int | None = None


def _children(node: yaml.Node) -> list[yaml.Node]:
    if isinstance(node, yaml.MappingNode):
        return [child for pair in node.value for child in pair]
    if isinstance(node, yaml.SequenceNode):
        return list(node.value)
    return []


def _cyclic(root: yaml.Node | None) -> bool:
    """Whether a composed document holds a node inside itself, through an alias to a collection that encloses it; an alias to any other node only shares it."""
    if root is None:
        return False
    state = {id(root): 1}
    stack = [(root, iter(_children(root)))]
    while stack:
        node, children = stack[-1]
        child = next(children, None)
        if child is None:
            state[id(node)] = 2
            stack.pop()
            continue
        mark = state.get(id(child))
        if mark == 1:
            return True
        if mark is None:
            state[id(child)] = 1
            stack.append((child, iter(_children(child))))
    return False


def _expansion(root: yaml.Node) -> int:
    """The nodes a document expands to through its aliases, a key counted as a node, as the Rust reader counts them; a value past any budget is enough."""
    sizes: dict[int, int] = {}
    stack = [(root, False)]
    while stack:
        node, done = stack.pop()
        if id(node) in sizes:
            continue
        if not done:
            stack.append((node, True))
            stack.extend((child, False) for child in _children(node) if id(child) not in sizes)
            continue
        if isinstance(node, yaml.MappingNode):
            sizes[id(node)] = 1 + sum(1 + sizes[id(value)] for _, value in node.value)
        elif isinstance(node, yaml.SequenceNode):
            sizes[id(node)] = 1 + sum(sizes[id(item)] for item in node.value)
        else:
            sizes[id(node)] = 1
    return sizes[id(root)]


def _rust_key(node: yaml.Node, tagged: bool) -> Any:
    if not isinstance(node, yaml.ScalarNode):
        return None
    return core_12(node.value) if node.style is None and not tagged else node.value


@functools.lru_cache(maxsize=1024)
def file_facts(text: str) -> FileFacts:
    """The constructs of one text the two readers read differently (`FileFacts`), which no caller changes: a store's unedited files are read once."""
    facts = FileFacts()
    try:
        yaml.load(text, Loader=spec_load._SAFE_LOADER)
    except Exception as error:
        facts.error = (type(error).__name__, str(error))
    events: list[yaml.Event] = []
    root: yaml.Node | None = None
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            events.append(event)
        root = yaml.compose(text, Loader=yaml.SafeLoader)
        composed = True
    except yaml.YAMLError as error:
        composed = False
        mark = getattr(error, "problem_mark", None)
        facts.parsed_to = mark.line + 1 if mark is not None else 1
    tags: dict[tuple[int, type], tuple[int, int, str | None]] = {}
    depth = 0
    # The open collections, each `[is a mapping, its keys as the Rust reader reads them, whether a key comes next]`.
    frames: list[list] = []
    for event in events:
        if isinstance(
            event, (yaml.ScalarEvent, yaml.AliasEvent, yaml.SequenceStartEvent, yaml.MappingStartEvent)
        ):
            parent = frames[-1] if frames else None
            if isinstance(event, yaml.ScalarEvent) and event.style is None and not event.tag:
                line = event.start_mark.line + 1
                if _LEADING_ZERO.fullmatch(event.value):
                    facts.evidence.add(("leading-zero", line, event.value))
                elif _INT_12.fullmatch(event.value) and core_12(event.value) not in _INT_64:
                    facts.evidence.add(("range", line, event.value))
            if parent is not None and parent[0] and parent[2] and isinstance(event, yaml.ScalarEvent):
                key = core_12(event.value) if event.style is None and not event.tag else event.value
                if key in parent[1]:
                    facts.evidence.add(("duplicate", event.start_mark.line + 1))
                parent[1][key] = True
            if isinstance(event, (yaml.SequenceStartEvent, yaml.MappingStartEvent)):
                frames.append([isinstance(event, yaml.MappingStartEvent), {}, True])
            elif parent is not None and parent[0]:
                parent[2] = not parent[2]
        elif isinstance(event, (yaml.SequenceEndEvent, yaml.MappingEndEvent)) and frames:
            frames.pop()
            if frames and frames[-1][0]:
                frames[-1][2] = not frames[-1][2]
        if isinstance(event, yaml.DocumentStartEvent) and event.explicit:
            offset = 0
            for number, line in enumerate(text[: event.end_mark.index].split("\n"), 1):
                bare = line.lstrip("﻿")
                if bare.startswith("%"):
                    start = offset + len(line) - len(bare)
                    facts.evidence.add(("directive", number))
                    facts.rewrites.append((start, start + 1, "#", "directive"))
                offset += len(line) + 1
        if isinstance(event, (yaml.SequenceStartEvent, yaml.MappingStartEvent)):
            depth += 1
            facts.depth = max(facts.depth, depth)
        elif isinstance(event, (yaml.SequenceEndEvent, yaml.MappingEndEvent)):
            depth -= 1
        if (
            isinstance(event, (yaml.ScalarEvent, yaml.SequenceStartEvent, yaml.MappingStartEvent))
            and event.tag
        ):
            facts.evidence.add(("tag", event.start_mark.line + 1))
            match = _TAG.match(text, event.start_mark.index)
            kind = yaml.ScalarNode if isinstance(event, yaml.ScalarEvent) else yaml.CollectionNode
            if match:
                tags[(event.start_mark.index, kind)] = (match.start(1), match.end(1), event.anchor)
    if not composed:
        facts.rewrites.clear()
    if root is None:
        return facts
    facts.cyclic = _cyclic(root)
    if not facts.cyclic:
        facts.expansion = _expansion(root)
    constructor = yaml.SafeLoader("")
    seen: set[int] = set()
    pending = [root]
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        start, end = node.start_mark.index, node.end_mark.index
        old = text[start:end]
        if isinstance(node, yaml.ScalarNode):
            tag = tags.get((start, yaml.ScalarNode))
            if tag is not None:
                try:
                    written = _written(constructor.construct_object(node))
                except Exception:
                    written = None
                anchor = f"&{tag[2]} " if tag[2] else ""
                facts.rewrites.append(
                    (start, end, _keeping_lines(old, anchor + (written or _quoted(node.value))), "tag")
                )
                continue
            if node.style is not None:
                continue
            try:
                old_value: Any = constructor.construct_object(node)
                constructed = True
            except Exception:
                old_value, constructed = None, False
            if _LEADING_ZERO.fullmatch(node.value):
                written = _written(old_value) if constructed else None
                facts.rewrites.append(
                    (start, end, _keeping_lines(old, written or _quoted(node.value)), "leading-zero")
                )
                continue
            new_value = core_12(node.value)
            if _INT_12.fullmatch(node.value) and new_value not in _INT_64:
                facts.rewrites.append((start, end, _keeping_lines(old, _quoted(node.value)), "range"))
                continue
            if node.tag.endswith(":merge"):
                facts.rewrites.append((start, end, _keeping_lines(old, _quoted(node.value)), "merge"))
                continue
            nan = isinstance(old_value, float) and isinstance(new_value, float) and old_value != old_value
            if (
                not constructed
                or (type(old_value) is not type(new_value) or old_value != new_value)
                and not nan
            ):
                written = _written(new_value)
                facts.rewrites.append(
                    (start, end, _keeping_lines(old, written or _quoted(node.value)), "typing")
                )
            continue
        tag = tags.get((start, yaml.CollectionNode))
        if tag is not None:
            facts.rewrites.append((tag[0], tag[1], " " * (tag[1] - tag[0]), "tag"))
        if isinstance(node, yaml.MappingNode):
            keys: dict[Any, tuple[yaml.Node, yaml.Node]] = {}
            for key_node, value_node in node.value:
                pending.extend((key_node, value_node))
                key = _rust_key(key_node, (key_node.start_mark.index, yaml.ScalarNode) in tags)
                if not isinstance(key_node, yaml.ScalarNode):
                    continue
                earlier = keys.get(key)
                if earlier is not None:
                    first, last = earlier[0].start_mark.index, earlier[1].end_mark.index
                    after = re.compile(r"\s*,").match(text, last) if node.flow_style else None
                    if after:
                        last = after.end()
                    facts.rewrites.append((first, last, _blank(text[first:last]), "duplicate"))
                keys[key] = (key_node, value_node)
        elif isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)
    return facts


def _apply(text: str, rewrites: Sequence[tuple[int, int, str, str]]) -> tuple[str, set[str]]:
    """The text with the rewrites made, each inside an earlier-starting one left out, and the kinds made."""
    kept: list[tuple[int, int, str, str]] = []
    for rewrite in sorted(rewrites, key=lambda rewrite: (rewrite[0], -rewrite[1])):
        if kept and rewrite[0] < kept[-1][1]:
            continue
        kept.append(rewrite)
    for start, end, replacement, _ in reversed(kept):
        text = text[:start] + replacement + text[end:]
    return text, {kind for *_, kind in kept}


def label(path: Path) -> str:
    """A file's label in an issue, as `spec_load._FileContext` writes it."""
    try:
        return str(Path(path).relative_to(spec_load.REPO_ROOT))
    except ValueError:
        return str(path)


def facts_of(inputs: LoadInputs) -> dict[str, tuple[Path, FileFacts]]:
    """Each input file's path and facts, by its label."""
    return {
        label(path): (path, file_facts(path.read_bytes().decode("utf-8", errors="replace")))
        for path in inputs.files()
    }


_DUPLICATE = re.compile(r"the key (.*) is already in this mapping, at line \d+$")


def _token(match: re.Match[str], line: str) -> bool:
    return re.search(rf"(?:^|[\s\[{{,:]){re.escape(match[1])}(?:$|[\s,\]}}#])", line) is not None


def _key(match: re.Match[str], line: str) -> bool:
    written = match[1][1:-1] if match[1][:1] in "'\"" else match[1]
    return written in line


# The Rust reader's own refusals: for each, its message, the evidence it must have in PyYAML's reading of the file it names, and, past the line PyYAML's parse stops at, the evidence it must have in the text of its line.
_READER_REFUSALS: tuple[
    tuple[
        re.Pattern[str], Callable[[FileFacts, int, re.Match[str]], bool], Callable[[re.Match[str], str], bool]
    ],
    ...,
] = (
    (
        re.compile(r"the integer (\S+) has a leading zero: "),
        lambda facts, line, match: ("leading-zero", line, match[1]) in facts.evidence,
        _token,
    ),
    (
        re.compile(r"the integer (\S+) is outside the 64-bit range$"),
        lambda facts, line, match: ("range", line, match[1]) in facts.evidence,
        _token,
    ),
    (
        re.compile(r"the tag (\S+) is not allowed: "),
        lambda facts, line, match: ("tag", line) in facts.evidence,
        lambda match, line: "!" in line,
    ),
    (
        re.compile(r"the directive .* is not allowed: "),
        lambda facts, line, match: ("directive", line) in facts.evidence,
        lambda match, line: line.lstrip("\ufeff").startswith("%"),
    ),
    (_DUPLICATE, lambda facts, line, match: ("duplicate", line) in facts.evidence, _key),
    (
        re.compile(r"an alias names a collection that holds it$"),
        lambda facts, line, match: facts.cyclic,
        lambda match, line: "*" in line,
    ),
    (
        re.compile(r"the document nests deeper than (\d+) levels$"),
        lambda facts, line, match: facts.depth > int(match[1]),
        lambda match, line: False,
    ),
    (
        re.compile(r"the document's aliases expand it past (\d+) nodes$"),
        lambda facts, line, match: facts.cyclic or facts.expansion > int(match[1]),
        lambda match, line: False,
    ),
)


def _evidenced(issue: dict, facts: Mapping[str, tuple[Path, FileFacts]]) -> bool:
    """Whether a reader's issue names a file holding the construct its message names, at its line; a message of the parser's own is evidenced by the file alone."""
    found = facts.get(issue["file"])
    if found is None:
        return False
    path, file = found
    line = issue["line"]
    for pattern, holds, written in _READER_REFUSALS:
        match = pattern.match(issue["message"])
        if not match:
            continue
        if line is None:
            return False
        if holds(file, line, match):
            return True
        if file.parsed_to is None or line < file.parsed_to:
            return False
        lines = path.read_bytes().decode("utf-8", errors="replace").split("\n")
        return line <= len(lines) and written(match, lines[line - 1])
    return True


def _rust_outcome(loaded: spec_exec.Loaded) -> Outcome:
    error = loaded.document.get("error")
    if error and error.get("issues") is not None:
        issues = [
            {key: value for key, value in issue.items() if key != "reader"} for issue in error["issues"]
        ]
        error = {**error, "issues": issues}
    return Outcome(list(loaded.document.get("warnings", [])), error=error)


def _reader_issues(loaded: spec_exec.Loaded) -> list[dict]:
    return [
        issue for issue in (loaded.document.get("error") or {}).get("issues") or [] if issue.get("reader")
    ]


def same(python: Outcome, loaded: spec_exec.Loaded) -> bool:
    """Whether the binary's document holds exactly Python's outcome."""
    rust = _rust_outcome(loaded)
    if python.warnings != rust.warnings:
        return False
    if python.texts is not None:
        spec_text, kern_text, extras_text = python.texts
        return loaded.returncode == 0 and loaded.text.rstrip("\n").endswith(
            f'"spec":{spec_text},"kern":{kern_text},"extras":{extras_text},"error":null}}'
        )
    return loaded.returncode == 1 and rust.error == python.error


def _issue_key(issue: dict) -> tuple:
    return (
        issue["file"],
        issue["path"],
        issue["line"] if issue["line"] is not None else -1,
        issue["message"],
    )


def _differing(python: Outcome, rust: Outcome) -> list[tuple]:
    """The issues one side reports and the other does not, as `_issue_key`s."""
    ours = collections.Counter(map(_issue_key, (python.error or {}).get("issues") or []))
    theirs = collections.Counter(map(_issue_key, (rust.error or {}).get("issues") or []))
    return [*(ours - theirs).elements(), *(theirs - ours).elements()]


def _hash_ordered(python: Outcome, rust: Outcome, rerun: Callable[[int], Outcome]) -> bool:
    """Whether two refusals hold the same issues in another order, which Python, rerun under other `PYTHONHASHSEED`s, is seen to change itself."""
    ours = (python.error or {}).get("issues")
    theirs = (rust.error or {}).get("issues")
    if not (ours and theirs) or python.warnings != rust.warnings:
        return False
    if (python.error or {}).get("kind") != (rust.error or {}).get("kind"):
        return False
    if sorted(map(_issue_key, ours)) != sorted(map(_issue_key, theirs)):
        return False
    first = tuple(map(_issue_key, ours))
    for seed in HASH_SEEDS:
        again = (rerun(seed).error or {}).get("issues")
        if again and tuple(map(_issue_key, again)) != first:
            return True
    return False


def _arguments(inputs: LoadInputs) -> dict[str, str | None]:
    """The inputs as `rerun_under_seed` takes them."""
    return {key: None if value is None else str(value) for key, value in inputs._asdict().items()}


def _normalized(
    loaded: spec_exec.Loaded,
    inputs: LoadInputs,
    facts: Mapping[str, tuple[Path, FileFacts]],
    python_load: Callable[[LoadInputs], Outcome],
    reruns: bool,
) -> str | None:
    """Load a copy of the inputs with every rewrite made in both loaders, and return the class the rewrites settle the difference under, or None when they do not. With `reruns`, two refusals of the copy that differ only in an order Python's string hash decides are the same."""
    refused = {"leading-zero", "range", "tag", "directive", "duplicate"}
    with tempfile.TemporaryDirectory(prefix="spec-parity-") as scratch:
        root = Path(scratch)
        (root / "runes").mkdir()
        copies: dict[Path, Path] = {}
        for place, path in (
            ("registry", inputs.registry_path),
            ("glyphs", inputs.glyphs_path),
            ("ledger", inputs.omissions_path),
        ):
            if path is not None:
                (root / place).mkdir()
                copies[Path(path)] = root / place / Path(path).name
        kinds: set[str] = set()
        rewritten: set[str] = set()
        for name, (path, found) in facts.items():
            copy = copies.get(path, root / "runes" / path.name)
            text = path.read_bytes().decode("utf-8", errors="replace")
            if found.rewrites:
                text, made = _apply(text, found.rewrites)
                kinds |= made
                if made & refused:
                    rewritten.add(name)
            copy.write_text(text, encoding="utf-8")
        copied = LoadInputs(
            root / "runes",
            copies[Path(inputs.registry_path)],
            Path(inputs.schema_dir),
            copies[Path(inputs.glyphs_path)],
            None if inputs.omissions_path is None else copies[Path(inputs.omissions_path)],
        )
        python = python_load(copied)
        rust = spec_exec.load(spec_exec.load_arguments(*copied))
        if not same(python, rust) and not (
            reruns
            and _hash_ordered(
                python, _rust_outcome(rust), lambda seed: rerun_under_seed(_arguments(copied), seed)
            )
        ):
            return None
        pairs = [(str(copied.runes_dir), label(Path(inputs.runes_dir)))]
        pairs += [(str(copy), label(original)) for original, copy in copies.items()]
        pairs += [
            (str(copied.runes_dir / path.name), label(path)) for path in inputs.files() if path not in copies
        ]
        text = rust.text
        for copy_label, original in sorted(pairs, key=lambda pair: -len(pair[0])):
            text = text.replace(json.dumps(copy_label)[1:-1], json.dumps(original)[1:-1])
        if kinds & refused:
            reader = _reader_issues(loaded)
            if not all(_evidenced(issue, facts) for issue in reader):
                return None
            if not rewritten <= {issue["file"] for issue in reader}:
                return None
            # Each other issue the binary reports beside its reader's refusals, it reports on the copy too.
            others = collections.Counter(
                _issue_key(issue)
                for issue in (loaded.document.get("error") or {}).get("issues") or []
                if not issue.get("reader")
            )
            on_copy = collections.Counter(
                map(_issue_key, (json.loads(text).get("error") or {}).get("issues") or [])
            )
            if others - on_copy:
                return None
        elif (rust.returncode, text) != (loaded.returncode, loaded.text):
            return None
    for kind, name in (
        ("duplicate", "yaml-duplicate-key"),
        ("merge", "yaml-merge-key"),
        ("typing", "yaml-1.1-typing"),
    ):
        if kind in kinds:
            return name
    return "yaml-strictness"


def classify(
    python: Outcome,
    loaded: spec_exec.Loaded,
    inputs: LoadInputs,
    rerun: Callable[[int], Outcome] | None = None,
    python_load: Callable[[LoadInputs], Outcome] | None = None,
) -> tuple[str, str | None]:
    """Return the class of one comparison, `SAME`, a name from `CLASSES` or `DIFFER`, and a description of the difference when the class is not `SAME`. `python_load` makes Python's outcome for a rewritten copy of the inputs (`python_outcome` when None)."""
    if same(python, loaded):
        return SAME, None
    rust = _rust_outcome(loaded)
    detail = describe(python, loaded)
    facts = facts_of(inputs)
    if any(found.rewrites for _, found in facts.values()):
        settled = _normalized(
            loaded, inputs, facts, python_load or (lambda copied: python_outcome(*copied)), rerun is not None
        )
        if settled is not None:
            return settled, detail
    reader = _reader_issues(loaded)
    unfounded = [issue for issue in reader if not _evidenced(issue, facts)]
    if unfounded:
        return DIFFER, f"{detail}\n  no evidence for the reader's issue {_issue_key(unfounded[0])}"
    python_kind = (python.error or {}).get("kind")
    crash_files = set(python.crash_files or ())
    if python_kind in YAML_ERRORS:
        message = (python.error or {}).get("message")
        if any(facts[name][1].error == (python_kind, message) for name in crash_files if name in facts):
            return "yaml-syntax", detail
        return DIFFER, detail
    if reader:
        refused = {issue["file"] for issue in reader}
        if all(issue[0] in refused for issue in _differing(python, rust)):
            if any(_DUPLICATE.match(issue["message"]) for issue in reader):
                return "yaml-duplicate-key", detail
            if any(facts[issue["file"]][1].error is not None for issue in reader):
                return "yaml-syntax", detail
            return "yaml-strictness", detail
        return DIFFER, detail
    rust_files = {issue["file"] for issue in (rust.error or {}).get("issues") or []}
    if python_kind not in (None, "SpecError") and loaded.returncode == 1 and crash_files & rust_files:
        return "python-crash", detail
    if rerun is not None and _hash_ordered(python, rust, rerun):
        return "python-hash-order", detail
    return DIFFER, detail


def describe(python: Outcome, loaded: spec_exec.Loaded) -> str:
    """Both sides of a comparison, briefly."""
    rust = _rust_outcome(loaded)

    def side(outcome: Outcome, accepted: bool) -> str:
        if accepted:
            return f"loads (warnings {outcome.warnings})"
        error = outcome.error or {}
        issues = error.get("issues")
        if issues:
            shown = "; ".join(
                f"{issue['file']}:{issue['line']} at {issue['path']}: {issue['message']}" for issue in issues
            )
            return f"{error.get('kind')}: {shown}"
        return f"{error.get('kind')}: {error.get('message')}"

    return f"Python {side(python, python.texts is not None)}\n  Rust {side(rust, loaded.returncode == 0)}"


class RecordingPlugin:
    """Wraps `spec_load.load_spec` in a pytest run so each load is classified against the binary and recorded in `directory`, one JSON line per load in a file per process."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.original = spec_load.load_spec
        spec_load.load_spec = self.load_spec

    def load_spec(
        self,
        runes_dir: Path,
        registry_path: Path,
        schema_dir: Path,
        glyphs_path: Path = spec_load.DEFAULT_KERN_GLYPHS_PATH,
        omissions_path: Path | None = None,
    ) -> model.ResolvedSpec:
        spec: model.ResolvedSpec | None = None
        error: BaseException | None = None
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                spec = self.original(runes_dir, registry_path, schema_dir, glyphs_path, omissions_path)
            except Exception as failure:
                error = failure
        record: dict[str, Any] = {"test": os.environ.get("PYTEST_CURRENT_TEST", "")}
        try:
            if omissions_path is None and Path(runes_dir).resolve() == spec_load.DEFAULT_RUNES_DIR.resolve():
                omissions_path = spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH
            python = outcome_from(spec, error, caught)
            inputs = LoadInputs(
                Path(runes_dir),
                Path(registry_path),
                Path(schema_dir),
                Path(glyphs_path),
                None if omissions_path is None else Path(omissions_path),
            )
            arguments = {
                "runes_dir": str(runes_dir),
                "registry_path": str(registry_path),
                "schema_dir": str(schema_dir),
                "glyphs_path": str(glyphs_path),
                "omissions_path": None if omissions_path is None else str(omissions_path),
            }
            loaded = spec_exec.load(spec_exec.load_arguments(*inputs))
            kind, detail = classify(
                python,
                loaded,
                inputs,
                lambda seed: rerun_under_seed(arguments, seed),
                lambda copied: python_outcome(*copied, load=self.original),
            )
            record.update({"class": kind, "detail": detail, "accepted": python.texts is not None})
        except Exception as failure:
            record["harness_error"] = repr(failure)
        with (self.directory / f"records-{os.getpid()}.jsonl").open("a") as handle:
            handle.write(json.dumps(record) + "\n")
        for entry in caught:
            warnings.warn_explicit(entry.message, entry.category, entry.filename, entry.lineno)
        if error is not None:
            raise error
        assert spec is not None
        return spec


def pytest_configure(config: pytest.Config) -> None:
    directory = os.environ.get(RECORD_ENV)
    if directory:
        spec_exec.ensure_built()
        config.pluginmanager.register(RecordingPlugin(Path(directory)), "spec-parity-recorder")


EDGE_SCALARS = (
    "yes", "No", "on", "OFF", "~", "null", "0o17", "017", "09", "0x1F", "0b101", "1_000", "1:30",
    "190:20:30.15", ".inf", "-.Inf", ".NaN", "1.", "1e3", "6.8523015e+5", "2001-12-14",
    "2001-12-14t21:59:43.10-05:00", "2001-13-01", "!!binary aGVsbG8=", "!!int abc", "!!float x",
    "!!set {a}", "!!omap [a: 1]", "!foo x", "'it''s'", '"esc\\x"', "[a, b]", "{a: 1}", "[]", "{}",
    "''", '""', "-1", "+5", "1.5", "true", "qsBogus", "x-height", "sole", "baseline", "none", "qsDay",
    "&a x", "*a", "*missing", "|", ">-", "{", "[", "]", ": x", "- ", "? complex",
    "99999999999999999999", "-0x10", "!!str 7",
)  # fmt: skip
JUNK_LINES = ("%YAML 1.1", "---", "...", "\t- x", "? complex", ": x", "{", "[", "]", "\x07", "﻿", "<<: *a")
VALUE_LINE = re.compile(r"^(\s*(?:- )?[\w.-]+:\s)(.+)$")
ITEM_LINE = re.compile(r"^(\s*- )(.+)$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def mutate_text(text: str, rng: random.Random) -> str:
    """One random edit to a YAML text's lines: a line or a key's block deleted, a line repeated, a line re-indented, a value or a list item replaced by an edge scalar, two lines swapped, an anchor and an alias added, or a stray line inserted."""
    lines = text.split("\n")
    if len(lines) < 2:
        return text + "\n" + rng.choice(JUNK_LINES)
    index = rng.randrange(len(lines))
    line = lines[index]
    operation = rng.choice(
        ("delete", "block", "repeat", "indent", "value", "item", "swap", "alias", "junk", "value", "value")
    )
    if operation == "delete":
        del lines[index]
    elif operation == "block":
        end = index + 1
        while end < len(lines) and lines[end].strip() and _indent(lines[end]) > _indent(line):
            end += 1
        del lines[index:end]
    elif operation == "repeat":
        lines.insert(index, line)
    elif operation == "indent":
        shift = rng.choice((-2, -1, 1, 2))
        lines[index] = " " * max(0, _indent(line) + shift) + line.lstrip(" ")
    elif operation in ("value", "item"):
        pattern = VALUE_LINE if operation == "value" else ITEM_LINE
        candidates = [position for position, other in enumerate(lines) if pattern.match(other)]
        if candidates:
            position = rng.choice(candidates)
            lines[position] = pattern.sub(
                lambda match: match.group(1) + rng.choice(EDGE_SCALARS), lines[position]
            )
    elif operation == "swap":
        other = rng.randrange(len(lines))
        lines[index], lines[other] = lines[other], lines[index]
    elif operation == "alias":
        candidates = [position for position, other in enumerate(lines) if VALUE_LINE.match(other)]
        if len(candidates) >= 2:
            first, second = sorted(rng.sample(candidates, 2))
            lines[first] = VALUE_LINE.sub(lambda match: match.group(1) + "&a " + match.group(2), lines[first])
            lines[second] = VALUE_LINE.sub(lambda match: match.group(1) + "*a", lines[second])
    else:
        lines.insert(index, " " * _indent(line) + rng.choice(JUNK_LINES))
    return "\n".join(lines)


NEW_KEYS = (
    "then", "except", "family", "class", "stance", "bitmap", "why", "word", "x", "unknown", "trait", "is",
    "entry", "exit", "by", "when", "left", "right", "self", "feature", "outgoing", "exceptions", "kern",
    "joined", "unjoined", "selectable", "toward", "from", "bitmaps", "glyph", "pick", "against", "id",
)  # fmt: skip
NEW_VALUES: tuple[Callable[[Any, random.Random], Any], ...] = (
    lambda old, rng: True,
    lambda old, rng: 1,
    lambda old, rng: 1.5,
    lambda old, rng: None,
    lambda old, rng: "x",
    lambda old, rng: [],
    lambda old, rng: {},
    lambda old, rng: [old],
    lambda old, rng: {"k": old},
    lambda old, rng: datetime.date(2001, 12, 14),
    lambda old, rng: rng.choice(("qsDay", "qsUtter", "qsBogus", "qsDay_qsUtter", "qsTea", "qsIt", "qsMay")),
    lambda old, rng: rng.choice(("baseline", "x-height", "top", "y6", "none", "bottom")),
    lambda old, rng: rng.choice(("sole", "half", "full", "before-day", "ss04", "ss06", "ss99")),
    lambda old, rng: rng.choice((0, -3, 2, 65, -65, 6, 9)),
    lambda old, rng: {"family": rng.choice(("qsDay", "qsTea")), "then": {"family": "qsIt"}},
    lambda old, rng: {"word": "initial"},
    lambda old, rng: [rng.choice(("qsTea", "qsPea")), rng.choice(("qsDay", "qsPea", "qsTea"))],
)


def _nodes(value: Any, path: tuple = (), seen: set[int] | None = None) -> list[tuple[tuple, Any]]:
    """Every node of a document with its key path, each container once: an alias can make a document hold itself."""
    seen = set() if seen is None else seen
    found = [(path, value)]
    if isinstance(value, (dict, list)):
        if id(value) in seen:
            return found
        seen.add(id(value))
    if isinstance(value, dict):
        for key, item in value.items():
            found.extend(_nodes(item, (*path, key), seen))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_nodes(item, (*path, index), seen))
    return found


def mutate_data(data: Any, rng: random.Random) -> Any:
    """One random edit to a parsed document, in place where it can be: a key deleted or renamed, a scalar or collection replaced by a value of another type or another plausible name, a key added, a list entry repeated, or a list reversed."""
    containers = [(path, node) for path, node in _nodes(data) if isinstance(node, (dict, list)) and node]
    if not containers:
        return data
    _path, node = rng.choice(containers)
    operation = rng.choice(("delete", "rename", "replace", "replace", "replace", "add", "repeat", "reverse"))
    if isinstance(node, dict):
        key = rng.choice(list(node))
        if operation == "delete":
            del node[key]
        elif operation == "rename":
            node[rng.choice(NEW_KEYS)] = node.pop(key)
        elif operation == "add":
            node[rng.choice(NEW_KEYS)] = rng.choice(NEW_VALUES)(node[key], rng)
        else:
            node[key] = rng.choice(NEW_VALUES)(node[key], rng)
    else:
        index = rng.randrange(len(node))
        if operation == "repeat":
            node.insert(index, node[index])
        elif operation == "reverse":
            node.reverse()
        elif operation == "delete":
            del node[index]
        else:
            node[index] = rng.choice(NEW_VALUES)(node[index], rng)
    return data


HEIGHTS = ("baseline", "x-height", "y6", "top", "none")


def mutate_gently(data: Any, rng: random.Random, names: tuple[str, ...]) -> Any:
    """One random edit to a parsed document that its schema most likely still accepts, so the load reaches the lints and the resolution: a rune name swapped for another of `names`, a height for another height, another of the document's strings put in a string's place, a flag flipped, an integer moved by one, a list entry deleted, repeated or swapped, a list reversed, or a key deleted."""
    nodes = [(path, node) for path, node in _nodes(data) if path]
    if not nodes:
        return data
    path, node = rng.choice(nodes)
    parent = data
    for step in path[:-1]:
        parent = parent[step]
    key = path[-1]
    strings = [value for _, value in nodes if isinstance(value, str)]
    if isinstance(node, bool):
        parent[key] = not node
    elif isinstance(node, int):
        parent[key] = node + rng.choice((-1, 1))
    elif isinstance(node, str):
        if node in names:
            parent[key] = rng.choice(names)
        elif node in HEIGHTS:
            parent[key] = rng.choice(HEIGHTS)
        else:
            parent[key] = rng.choice(strings)
    elif isinstance(node, list) and node:
        index = rng.randrange(len(node))
        operation = rng.choice(("delete", "repeat", "swap", "reverse"))
        if operation == "delete":
            del node[index]
        elif operation == "repeat":
            node.insert(index, node[index])
        elif operation == "swap":
            other = rng.randrange(len(node))
            node[index], node[other] = node[other], node[index]
        else:
            node.reverse()
    elif isinstance(node, dict) and node:
        del node[rng.choice(list(node))]
    return data


def mutate_document(text: str, rng: random.Random, names: tuple[str, ...] = ()) -> str:
    """One to three edits to a YAML text: to its lines (`mutate_text`), or to its parsed document (`mutate_data`, or `mutate_gently` given the store's rune `names`), dumped back with `yaml.safe_dump`."""
    for _ in range(rng.randint(1, 3)):
        roll = rng.random()
        if roll < (0.35 if names else 0.5):
            text = mutate_text(text, rng)
            continue
        try:
            data = yaml.safe_load(text)
        except Exception:
            text = mutate_text(text, rng)
            continue
        mutated = mutate_gently(data, rng, names) if names and roll > 0.65 else mutate_data(data, rng)
        text = yaml.safe_dump(mutated, sort_keys=False, allow_unicode=True, width=1_000_000)
    return text


def main() -> int:
    """Print Python's outcome for the load the JSON argument describes."""
    arguments = json.loads(sys.argv[1])
    outcome = python_outcome(
        Path(arguments["runes_dir"]),
        Path(arguments["registry_path"]),
        Path(arguments["schema_dir"]),
        Path(arguments["glyphs_path"]),
        None if arguments["omissions_path"] is None else Path(arguments["omissions_path"]),
    )
    print(json.dumps(asdict(outcome)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
