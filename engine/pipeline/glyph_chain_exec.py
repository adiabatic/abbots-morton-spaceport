"""Run `ams glyph-chain` (`engine/build-blood/glyph_chain.blood`, whose opening comment specifies the request, the files and the answer): glyph minting, the kern stage, the defect gates and the glyph-facts sidecar over a build directory's tables. A build and a `--kern-only` pass run the chain inside the after-tables run (`engine/pipeline/after_tables_exec.py`), whose request holds the one `request_document` writes.

`request_document` writes the request: the windows head, head file and join table of the table under a build directory, named as `table.windows_head_path`, `table.windows_head_file` and `table.joins_path` name them, the stamp they carry, the combinations kern.tsv's `configs` column and the inventory name (`conform.SETTLEMENT_CONFIGS`), and the inputs the spec dump leaves out, each from the spec as `spec_load` built it (`kernel_io.kern_payload`, each rune's `cosmetic:` records, the registry's variation sequences), with the two the stages read from YAML beside the spec: the namer dot's drawings (`namer_dot_glyphs`) and the contact allow-list's signatures (`defects.read_allow`), and the emission's `emit` and the compile's `compile` for the after-tables run, which alone asks for them. `run` hands the binary the spec's dump (`kernel_io.write_spec`, once a spec, `kernel_exec._spec_dump`) and the request, written into a scratch directory it removes when it ends, through `build_exec.spawn`, drains the binary's stdout and stderr at once, reaps the process with its resident peak (`peak_rss.reap_peaks_bytes`), and decodes its answer strictly into `GlyphChain`.

The kern stage's refusals come back as `kern.resolve` raises them: `kern.KernError` with the authoring errors and `kern.KernInternalError` with an invariant's message. A refusal of the request or the tables, the binary's exit 1, raises `GlyphChainError` with its message; an answer outside the specification, a usage error, a binary that has not answered and exited within `TIMEOUT`, which is killed, and any other failure raise `GlyphChainAnswerError`.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.pipeline import build_exec, conform, kern, kernel_exec, kernel_io, table
from engine.pipeline.defects import Defect
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import ams_program, console
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REQUEST_FORMAT = "ams-glyph-chain-request/2"
ANSWER_FORMAT = "ams-glyph-chain/2"
PUNCTUATION_YAML = ams_program.REPO_ROOT / "glyph_data" / "punctuation.yaml"
# The stance every raw glyph is keyed under, the namer dot's among them.
RAW_STANCE = "cmap"
# How long one run is waited for before it is killed: the chain over the shipped font's tables takes a few seconds, so the limit stops a binary that has hung, not a slow one, with room for a loaded machine.
TIMEOUT = 300
# The files the binary can write at a path the request names. The requests here name none.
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
# The files whose text the answer carries when the request names them in `answered`, in that order.
ANSWERABLE = ("kern_tsv", "kern_classes", "glyph_facts")
SUMMARY_KEYS = (
    "rules",
    "settled_cell_glyphs",
    "total_glyphs",
    "kern_facing_pairs",
    "defect_errors",
    "defect_flags",
    "unused_records",
    "waiting_on_absent_family",
    "unmatched_allows",
    "notes",
    "variation_sequences",
)
# The `pipeline_summary.json` fields the defect gates own, in that file's order.
DEFECT_SUMMARY_KEYS = (
    "defect_errors",
    "defect_flags",
    "unused_records",
    "waiting_on_absent_family",
    "unmatched_allows",
    "notes",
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


class GlyphChainError(ams_program.RunError):
    """The binary refused the request or a table it names (its exit 1), with its message."""


class GlyphChainAnswerError(ams_program.RunError):
    """The binary answered something other than what `engine/build-blood/glyph_chain.blood` specifies, or failed other than by refusing its input."""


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


@dataclass(frozen=True)
class Ran:
    """One run of the binary: its decoded answer, what it wrote on stderr (its `[t]` lines when asked for them, nothing otherwise), and its peaks as `peak_rss.reap_peaks_bytes` read them."""

    chain: GlyphChain
    stderr: str
    peaks: ReapedPeaks


def namer_dot_glyphs() -> dict[CellId, GlyphRecord]:
    """The namer dot's two drawings, from `PUNCTUATION_YAML`, which the request carries (`namer_dots`) and which both Seniors draw. They are made here, and not where a run is asked for, because this module is in the conformance sweeps' key (`skip_keys.COMPILE_CODE_FILES`) and an edit here can change the font's bytes."""
    raw = yaml.safe_load(PUNCTUATION_YAML.read_text())["glyphs"]
    records: dict[CellId, GlyphRecord] = {}
    for name in NAMER_DOTS:
        definition = raw[f"{name}.prop"]
        records[CellId(name, RAW_STANCE, None, None, ())] = GlyphRecord(
            name=name,
            bitmap=tuple(definition["bitmap"]),
            y_offset=definition.get("y_offset", 0),
        )
    return records


def spec_extras(spec: ResolvedSpec) -> dict[str, Any]:
    """The request fields `kern`, `cosmetic` and `variation_sequences`, which hold what the spec dump leaves out and minting reads: the kern records (`kernel_io.kern_payload`), each rune's cosmetic records, and the registry's variation selectors. A family request (`build_family`) carries them too."""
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


def request_document(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    allow: Collection[str],
    configs: Sequence[str] | None = None,
    answered: Sequence[str] = (),
    joins: Path | None = None,
    emit: Mapping[str, Any] | None = None,
    compile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The request over the table under `out_dir`, stamped `inputs`, as the module docstring says, naming no path for the binary to write a chain file at. `configs` names the combinations kern.tsv and the inventory report, each a combination of the table's sets, and is the spec's (`conform.reported_configs` of `conform.table_sets`) when None; `answered` names the files of `ANSWERABLE` whose text the answer carries, `joins` a join table in place of the build's, `emit` the emission's field, which a request without it leaves out, so the binary emits nothing, and `compile` the compile's, which needs an emission, and which a request without it leaves out, so the binary compiles nothing (`after_tables_exec.request_document` writes both)."""
    out_dir = Path(out_dir)
    dots = {record.name: record for record in namer_dots.values()}
    document: dict[str, Any] = {
        "format": REQUEST_FORMAT,
        "inputs": inputs,
        "table": table_paths(out_dir, joins),
        "configs": list(conform.reported_configs(conform.table_sets(spec)) if configs is None else configs),
        **spec_extras(spec),
        "namer_dots": [
            {"name": name, "bitmap": list(dots[name].bitmap), "y_offset": dots[name].y_offset}
            for name in NAMER_DOTS
        ],
        "allow": sorted(set(allow)),
        "outputs": {key: None for key in OUTPUT_KEYS},
        "answered": list(answered),
    }
    if emit is not None:
        document["emit"] = dict(emit)
    if compile is not None:
        document["compile"] = dict(compile)
    return document


def table_paths(out_dir: Path, joins: Path | None = None) -> dict[str, str]:
    """The paths of the table under `out_dir` as a request names them: its windows head, its head file and its join table, or `joins` in place of the last."""
    return {
        "head": str(table.windows_head_path(out_dir)),
        "head_file": str(table.windows_head_file(out_dir)),
        "joins": str(table.joins_path(out_dir) if joins is None else joins),
    }


def _refuse(what: str, value: object) -> GlyphChainAnswerError:
    return GlyphChainAnswerError(
        f"glyph-chain answered {what} that is not what glyph_chain.blood specifies: {value!r:.200}"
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


def _count(value: object, what: str) -> int:
    count = _integer(value, what)
    if count < 0:
        raise _refuse(what, value)
    return count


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


def decode_summary(value: object) -> dict[str, Any]:
    """The `pipeline_summary.json` fields the chain decides, held to `SUMMARY_KEYS` and to each one's type."""
    fields = _object(value, SUMMARY_KEYS, "a summary")
    for key in ("rules", "settled_cell_glyphs", "total_glyphs", "kern_facing_pairs"):
        _count(fields[key], key)
    for key in DEFECT_SUMMARY_KEYS:
        _strings(fields[key], key)
    if not isinstance(fields["variation_sequences"], list):
        raise _refuse("the variation sequences' report", fields["variation_sequences"])
    for entry in fields["variation_sequences"]:
        for key in VARIATION_REPORT_KEYS:
            _string(_object(entry, VARIATION_REPORT_KEYS, "a variation sequence's report")[key], key)
    return fields


def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object of an answer, from the pairs `json.loads` hands its `object_pairs_hook`. Raises ValueError for one that holds a key twice, of which a plain read keeps the last value alone."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("an object holds a key twice")
    return fields


def parse_answer(stdout: bytes) -> Any:
    """The answer's one line of JSON, parsed, or `GlyphChainAnswerError` for text that is not one line of JSON, one with an object that holds a key twice among them."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        return json.loads(text, object_pairs_hook=unique_fields)
    except ValueError as error:
        raise GlyphChainAnswerError(f"glyph-chain answered text that is not JSON: {error}") from None


def decode_minted(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The glyph fields of an answer, `glyphs` to `variation_sequences`, as `GlyphChain`'s fields of the same names, which a draw's answer has too (`engine/build-blood/draw.blood`), raising `GlyphChainAnswerError` for any the specification does not allow, a code point that a selector maps twice among them."""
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


def decode_answer(answer: Any, answered: Sequence[str] = ()) -> GlyphChain:
    """Decode one answer, parsed (`parse_answer`), to a request whose `answered` names the files of `ANSWERABLE` it asked for, raising `kern.KernError` or `kern.KernInternalError` for the kern stage's refusals and `GlyphChainAnswerError` for anything the specification does not allow: among them an issue that is not `[code, message]`, a code point a selector maps twice, texts for other files than `answered` names, and an `emission` beside the chain's fields."""
    if not isinstance(answer, dict) or answer.get("format") != ANSWER_FORMAT:
        raise _refuse("a document of another format", f"{answer!r:.200}")
    if tuple(answer) == ("format", "kern_issues"):
        issues = answer["kern_issues"]
        if not isinstance(issues, list) or not issues:
            raise _refuse("kern issues", issues)
        pairs = [_strings(item, "an issue") for item in issues]
        if any(len(pair) != 2 for pair in pairs):
            raise _refuse("an issue that is not [code, message]", issues)
        raise kern.KernError([(code, message) for code, message in pairs])
    if tuple(answer) == ("format", "kern_internal"):
        raise kern.KernInternalError(_string(answer["kern_internal"], "an internal message"))
    fields = _object(answer, ANSWER_KEYS, "an answer")
    found = _object(fields["defects"], DEFECT_KEYS, "the defects")
    resolution = _object(fields["resolution"], RESOLUTION_KEYS, "the resolution")
    texts = _string_map(fields["texts"], "the answered texts")
    if any(file not in ANSWERABLE for file in texts) or list(texts) != sorted(texts, key=ANSWERABLE.index):
        raise _refuse("answered texts", list(texts))
    if list(texts) != list(answered):
        raise _refuse(f"texts for other files than the request's {list(answered)}", list(texts))
    return GlyphChain(
        **decode_minted(fields),
        texts=texts,
        summary=decode_summary(fields["summary"]),
        errors=_defects(found["errors"], "errors"),
        flags=_defects(found["flags"], "flags"),
        blessed=_defects(found["blessed"], "blessed findings"),
        unused_records=_strings(found["unused_records"], "unused records"),
        waiting_on_absent_family=_strings(
            found["waiting_on_absent_family"], "records waiting on an absent family"
        ),
        resolution=resolution,
    )


def run(spec: ResolvedSpec, request: Mapping[str, Any], *, timings: bool = False) -> Ran:
    """Run the binary on `spec` and `request`, which asks for no emission, and return what it did (`Ran`): the decoded answer with the texts of the files the request asked for (`decode_answer`), its `[t]` lines when `timings` asks for them, which are also copied to this process's stdout (`console.say`) before the answer is decoded, so a run whose kern stage refuses still shows the stages it timed, and its peaks. Raises as the module docstring says."""
    ams_program.ensure_built()
    dump = kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory() as scratch:
        request_path = Path(scratch) / "request.json"
        request_path.write_text(json.dumps(request) + "\n")
        arguments = ["glyph-chain", str(dump), str(request_path), *(["--timings"] if timings else [])]
        process = build_exec.spawn(arguments, stdin=subprocess.DEVNULL)
        drained: dict[str, bytes] = {}

        def drain(name: str, stream) -> None:
            drained[name] = stream.read()

        readers = [
            threading.Thread(target=drain, args=(name, stream), daemon=True)
            for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
        ]
        deadline = time.monotonic() + TIMEOUT
        try:
            for reader in readers:
                reader.start()
            for reader in readers:
                reader.join(max(0.0, deadline - time.monotonic()))
            if any(reader.is_alive() for reader in readers) or not build_exec.exited_by(process, deadline):
                raise GlyphChainAnswerError(
                    f"the build binary gave no answer within {TIMEOUT:g} seconds on glyph-chain"
                )
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
    errors = drained["stderr"].decode(errors="replace")
    if process.returncode == 1:
        raise GlyphChainError(errors.strip().removeprefix("ams: "))
    if process.returncode != 0:
        raise GlyphChainAnswerError(
            f"the build binary exited {process.returncode} on glyph-chain: {errors.strip()}"
        )
    if errors and not timings:
        raise GlyphChainAnswerError(
            f"the build binary wrote to stderr on a clean glyph-chain exit: {errors.strip()}"
        )
    if timings:
        for line in errors.splitlines():
            console.say(line)
    answer = parse_answer(drained["stdout"])
    return Ran(decode_answer(answer, request["answered"]), errors, peaks)
