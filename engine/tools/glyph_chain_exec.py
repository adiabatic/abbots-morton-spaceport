"""Run `ams-build glyph-chain` (`engine/build-rs/src/glyph_chain.rs`, whose module docs specify the request, the files and the answer), the first half of the build's glyph chain in the build crate: glyph minting, the kern stage, the defect gates and the glyph-facts sidecar over a build directory's tables. The build does not call it: `run_build._run_glyph_chain` runs the Python stages it ports, and `engine/tools/glyph_chain_parity.py` holds the two equal.

`request_document` writes the request: the windows heads, head files and join tables of the configurations under a build directory, named as `table.windows_head_path`, `table.windows_head_file` and `run_build` name them, the stamp they carry, and the inputs the spec dump leaves out, each from the spec as `spec_load` built it (`kernel_io.kern_payload`, each rune's `cosmetic:` records, the registry's variation sequences), with the two the stages read from YAML beside the spec: the namer dot's drawings (`run_build.namer_dot_glyphs`) and the contact allow-list's signatures (`defects.read_allow`). `run` writes the spec's dump (`kernel_io.write_spec`) and the request into a scratch directory it removes when it ends, runs the binary through `engine/tools/build_exec.py`, and decodes its answer strictly into `GlyphChain`.

The kern stage's refusals come back as the Python stage raises them: `kern.KernError` with the authoring errors and `kern.KernInternalError` with an invariant's message. A refusal of the request or the tables, the binary's exit 1, raises `GlyphChainError` with its message; an answer outside the specification, a usage error and any other failure raise `GlyphChainAnswerError`.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import kern, kernel_io, table
from engine.pipeline.defects import Defect
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import build_exec

REQUEST_FORMAT = "ams-glyph-chain-request/1"
ANSWER_FORMAT = "ams-glyph-chain/1"
OUTPUT_KEYS = ("kern_tsv", "kern_classes", "glyph_facts", "summary")
GLYPH_GROUPS = ("cells", "bare", "copies", "cosmetic", "variation", "dots", "realized")
ANSWER_KEYS = (
    "format",
    "glyphs",
    "ss10_copies",
    "ss10_sources",
    "cosmetic_substitutions",
    "cosmetic_sources",
    "variation_sequences",
    "summary",
    "defects",
    "texts",
    "resolution",
)
# The files whose text the answer carries when the request names them in `answered`, in that order: the two a build publishes only once read-back and the coverage check have passed.
ANSWERABLE = ("kern_classes", "glyph_facts")
SUMMARY_KEYS = (
    "configs",
    "rules_per_config",
    "settled_cell_glyphs",
    "total_glyphs",
    "kern_facing_pairs",
    "defect_errors",
    "defect_flags",
    "unused_records",
    "waiting_on_absent_family",
    "notes",
    "variation_sequences",
)
DEFECT_KEYS = ("errors", "flags", "blessed", "unused_records", "waiting_on_absent_family")
VARIATION_REPORT_KEYS = ("selector", "rune", "stance", "glyph", "drawn")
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
# The keys of the kern stage's resolution, `kernel_exec.RESOLVE_KERN_KEYS`, in the order `resolve-kern` writes them.
RESOLUTION_KEYS = ("configs", "sets", "breaks", "sides", "leading", "following", "pairs")
NAMER_DOTS = ("periodcentered", "periodcentered.lowered")


class GlyphChainError(build_exec.RunError):
    """The binary refused the request or a table it names (its exit 1), with its message."""


class GlyphChainAnswerError(build_exec.RunError):
    """The binary answered something other than what `glyph_chain.rs` specifies, or failed other than by refusing its input."""


@dataclass(frozen=True)
class Outputs:
    """Where the binary writes each file, or None for a file it does not write."""

    kern_tsv: Path | None = None
    kern_classes: Path | None = None
    glyph_facts: Path | None = None
    summary: Path | None = None


@dataclass(frozen=True)
class GlyphChain:
    """A decoded answer: every minted glyph by group, each a mapping from cell to record in minting order; each letter's ss10 copy and each copy's source cell; each cosmetic set's substitutions and each cosmetic copy's source cell; each variation selector's sequences by code point; the `pipeline_summary.json` fields the chain decides; the defect gates' findings in report order; the texts of the files the request asked the answer for; and the kern stage's resolution as `resolve-kern` answers it. Every mapping keeps the answer's order."""

    glyphs: dict[str, dict[CellId, GlyphRecord]]
    ss10_copies: dict[str, str]
    ss10_sources: dict[str, CellId]
    cosmetic_sources: dict[str, CellId]
    texts: dict[str, str]
    cosmetic_substitutions: dict[str, dict[str, str]]
    variation_sequences: dict[int, dict[int, str]]
    summary: dict[str, Any]
    errors: tuple[Defect, ...]
    flags: tuple[Defect, ...]
    blessed: tuple[Defect, ...]
    unused_records: tuple[str, ...]
    waiting_on_absent_family: tuple[str, ...]
    resolution: dict[str, Any]


def request_document(
    spec: ResolvedSpec,
    out_dir: Path,
    configs: Sequence[str],
    inputs: str,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    outputs: Outputs = Outputs(),
    answered: Sequence[str] = (),
    joins: Mapping[str, Path] | None = None,
) -> dict[str, Any]:
    """The request over `configs`' tables under `out_dir`, stamped `inputs`, as the module docstring says. `answered` names the files of `ANSWERABLE` whose text the answer carries, and `joins` a join table in place of the build's for a configuration it holds."""
    out_dir = Path(out_dir)
    named = {**(joins or {})}
    dots = {record.name: record for record in namer_dots.values()}
    return {
        "format": REQUEST_FORMAT,
        "inputs": inputs,
        "tables": [
            {
                "config": config,
                "head": str(table.windows_head_path(out_dir, config)),
                "head_file": str(table.windows_head_file(out_dir, config)),
                "joins": str(named.get(config, out_dir / f"joins-{config}.tsv")),
            }
            for config in configs
        ],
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
        "namer_dots": [
            {"name": name, "bitmap": list(dots[name].bitmap), "y_offset": dots[name].y_offset}
            for name in NAMER_DOTS
        ],
        "allow": sorted(set(allow)),
        "outputs": {key: None if path is None else str(path) for key, path in vars(outputs).items()},
        "answered": list(answered),
    }


def _refuse(what: str, value: object) -> GlyphChainAnswerError:
    return GlyphChainAnswerError(
        f"glyph-chain answered {what} that is not what glyph_chain.rs specifies: {value!r:.200}"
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


def _summary(value: object) -> dict[str, Any]:
    fields = _object(value, SUMMARY_KEYS, "a summary")
    _strings(fields["configs"], "the configurations")
    if not isinstance(fields["rules_per_config"], dict) or list(fields["rules_per_config"]) != list(
        fields["configs"]
    ):
        raise _refuse("rule counts", fields["rules_per_config"])
    for count in fields["rules_per_config"].values():
        _integer(count, "a rule count")
    for key in ("settled_cell_glyphs", "total_glyphs", "kern_facing_pairs"):
        _integer(fields[key], key)
    for key in ("defect_errors", "defect_flags", "unused_records", "waiting_on_absent_family", "notes"):
        _strings(fields[key], key)
    if not isinstance(fields["variation_sequences"], list):
        raise _refuse("the variation sequences' report", fields["variation_sequences"])
    for entry in fields["variation_sequences"]:
        for key in VARIATION_REPORT_KEYS:
            _string(_object(entry, VARIATION_REPORT_KEYS, "a variation sequence's report")[key], key)
    return fields


def decode(stdout: bytes) -> GlyphChain:
    """Decode one answer, raising `kern.KernError` or `kern.KernInternalError` for the kern stage's refusals and `GlyphChainAnswerError` for anything the specification does not allow."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as error:
        raise GlyphChainAnswerError(f"glyph-chain answered text that is not JSON: {error}") from None
    if not isinstance(answer, dict) or answer.get("format") != ANSWER_FORMAT:
        raise _refuse("a document of another format", text[:200])
    if tuple(answer) == ("format", "kern_issues"):
        issues = answer["kern_issues"]
        if not isinstance(issues, list) or not issues:
            raise _refuse("kern issues", issues)
        raise kern.KernError(
            [(code, message) for code, message in (_strings(item, "an issue") for item in issues)]
        )
    if tuple(answer) == ("format", "kern_internal"):
        raise kern.KernInternalError(_string(answer["kern_internal"], "an internal message"))
    fields = _object(answer, ANSWER_KEYS, "an answer")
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
            mapped[_integer(pair[0], "a code point")] = _string(pair[1], "a glyph")
        if selector in sequences:
            raise _refuse("a selector twice", item)
        sequences[selector] = mapped
    found = _object(fields["defects"], DEFECT_KEYS, "the defects")
    resolution = _object(fields["resolution"], RESOLUTION_KEYS, "the resolution")
    texts = _string_map(fields["texts"], "the answered texts")
    if any(file not in ANSWERABLE for file in texts) or list(texts) != sorted(texts, key=ANSWERABLE.index):
        raise _refuse("answered texts", list(texts))
    return GlyphChain(
        glyphs=glyphs,
        ss10_copies=_string_map(fields["ss10_copies"], "the ss10 copies"),
        ss10_sources=_sources(fields["ss10_sources"], "the ss10 copies' sources"),
        cosmetic_sources=_sources(fields["cosmetic_sources"], "the cosmetic copies' sources"),
        texts=texts,
        cosmetic_substitutions={
            _string(feature, "a cosmetic set"): _string_map(pairs, "a cosmetic set's substitutions")
            for feature, pairs in substitutions.items()
        },
        variation_sequences=sequences,
        summary=_summary(fields["summary"]),
        errors=_defects(found["errors"], "errors"),
        flags=_defects(found["flags"], "flags"),
        blessed=_defects(found["blessed"], "blessed findings"),
        unused_records=_strings(found["unused_records"], "unused records"),
        waiting_on_absent_family=_strings(
            found["waiting_on_absent_family"], "records waiting on an absent family"
        ),
        resolution=resolution,
    )


def run(spec: ResolvedSpec, request: Mapping[str, Any], *, timings: bool = False) -> tuple[GlyphChain, str]:
    """Run the binary on `spec` and `request` and return the decoded answer beside what it wrote on stderr, its `[t]` lines when `timings` asks for them. Raises as the module docstring says."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        dump = Path(scratch) / "spec.json"
        kernel_io.write_spec(spec, dump)
        request_path = Path(scratch) / "request.json"
        request_path.write_text(json.dumps(request) + "\n")
        arguments = ["glyph-chain", str(dump), str(request_path), *(["--timings"] if timings else [])]
        finished = build_exec.invoke(arguments)
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise GlyphChainError(errors.strip().removeprefix("ams-build: "))
    if finished.returncode != 0:
        raise GlyphChainAnswerError(
            f"the build binary exited {finished.returncode} on glyph-chain: {errors.strip()}"
        )
    if errors and not timings:
        raise GlyphChainAnswerError(
            f"the build binary wrote to stderr on a clean glyph-chain exit: {errors.strip()}"
        )
    return decode(finished.stdout), errors
