"""Run read-back, the check that a compiled font holds exactly what its emission planned, in the build crate (`ams-build readback`, `engine/build-rs/src/readback.rs`, whose module docs say what it checks and specify the request and the answer), and decode what it answers. Every build and `--kern-only` pass runs it after the compile (`run_build._run_glyph_chain`), and so does a scratch build (`engine/tools/scratch_build.py`).

`verify` writes the plan's bytes and the request to a scratch directory, runs the binary over them (`run`) and returns the answer (`Answer`): the text of `readback_summary.json`, the report it holds, the coverage check's `glyph_facts.GlyphFactsError` message or None, and the binary's peaks. `request_document` writes the request: the compiled Regular, the Bold beside it or none, the plan file (`ams-emit-plan/1`), the glyph chain's variation sequences, for the glyph-facts sidecar's coverage check the sidecar's text and the spec's runes, and the build's intent for the font's glyphs, advances, cmap and GDEF glyph classes (`font_intent.FontIntent`), or None for a read-back that checks none of them, as the tests that compile a font of their own read back. In the intent's place a request may carry what the crate computes it from itself (`IntentSources`, `engine/build-rs/src/readback_intent/senior.rs`), and its answer then holds the intent the crate computed (`Answer.intent`), which `run` and `verify` hold the answer to (`answer_to`): an answer with an intent the request did not ask for, or without the one it did, is an answer outside the specification and raises `build_exec.RunError`; a build's request carries the intent, and `engine/tools/intent_parity.py` holds the crate's computation to `font_intent`'s. A request, a plan or a font the binary refuses raises `ReadbackRunError` with the binary's message; any other failure of the binary, one that has not answered and exited within `TIMEOUT` among them, its pipes closed or not, raises `build_exec.RunError`. A report that does not pass is an answer, not an error: the caller writes the summary and then raises `readback.ReadbackError`. When the binary gives no report, the caller writes `failure_summary` in its place, so a summary left by an earlier build never stands beside a font it did not read.

`plan_text` writes the plan from the Python emitters' objects (`emit_gsub.GsubPlan`, the cursive registrations, `emit_gpos.KernPlan`), byte for byte what the crate's emission writes for the same plan, so a scratch build, which runs the Python emitters, reads back through the same check.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, compile_exec
from engine.pipeline.font_intent import FontIntent
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

FORMAT = "ams-readback/2"
ANSWER_KEYS = ("format", "summary", "coverage")
# The key the answer to a request that carries `intent_sources` holds after them: the intent the crate computed, a mapping of `INTENT_KEYS`.
ANSWER_INTENT_KEY = "intent"
INTENT_KEYS = ("advances", "cmap", "glyph_classes")
PLAN_FORMAT = "ams-emit-plan/1"
# How long one read-back is waited for before `_run_file` kills it. It reads the shipped font and Bold in under a second (the `[t] readback` line), so the limit stops a binary that has hung, not a slow one, with room for a loaded machine.
TIMEOUT = 300


class ReadbackRunError(build_exec.RunError):
    """The binary refused the request, the plan or the font, with the message it gave."""


@dataclass(frozen=True)
class Answer:
    """One run's answer: the summary text, the report decoded from it, the coverage check's message, the binary's peaks, and, for a request that carried `intent_sources`, the intent the crate computed from them, in `FontIntent.document`'s form."""

    summary: str
    report: dict[str, Any]
    coverage: str | None
    peaks: ReapedPeaks
    intent: dict[str, Any] | None = None


@dataclass(frozen=True)
class IntentSources:
    """What the crate computes the build's intent from (the request's `intent_sources`, which readback.rs's module docs specify): the glyph records the glyph chain minted, as a compile request carries them (`compile_exec.glyph_entries`), each modeled rune's code point, None for a rune of none, the glyph files in the order they merge, or None for a font of runes alone, the glyph-name map, and the checkout the glyph files lie under, which a refusal names them relative to."""

    glyphs: tuple[Mapping[str, Any], ...]
    rune_codepoints: Mapping[str, int | None]
    glyph_files: tuple[Path, ...] | None
    glyph_names: Path
    root: Path

    def document(self) -> dict[str, Any]:
        """The request's `intent_sources`."""
        return {
            "glyphs": [dict(entry) for entry in self.glyphs],
            "rune_codepoints": dict(self.rune_codepoints),
            "glyph_files": None if self.glyph_files is None else [str(path) for path in self.glyph_files],
            "glyph_names": str(self.glyph_names),
            "root": str(self.root),
        }


def intent_sources(
    records: Iterable[Any],
    rune_codepoints: Mapping[str, int | None],
    *,
    whole: bool,
    root: Path = compile_exec.REPO_ROOT,
) -> IntentSources:
    """The sources of the intent for the Senior Regular compiled from the glyph records `records` (`model.GlyphRecord`) under the checkout `root`: with `whole`, the whole font, with the glyph files `compile_exec.font_data` names there, as `font_intent.senior` takes `font_intent.load_sources(root)`; without, a font of runes alone, as it takes no sources. Either reads the glyph-name map under `root`."""
    glyph_files, names = compile_exec.font_data(root)
    return IntentSources(
        glyphs=tuple(compile_exec.glyph_entries(records)),
        rune_codepoints=dict(rune_codepoints),
        glyph_files=tuple(glyph_files) if whole else None,
        glyph_names=names,
        root=Path(root),
    )


def request_document(
    font: Path | str,
    plan: Path | str,
    *,
    bold: Path | str | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
    intent: FontIntent | None = None,
    intent_sources: IntentSources | None = None,
) -> dict[str, Any]:
    """The request over `font`, `plan` (a plan file's path), `bold`, the variation sequences in their order, `coverage`, the sidecar's text and the runes, or None for no coverage check, and `intent`, or None for no check of it, or in its place `intent_sources`, from which the crate computes the intent it checks. Raises `ValueError` for a request with both."""
    if intent is not None and intent_sources is not None:
        raise ValueError("a read-back request carries the intent or its sources, not both")
    carried = (
        {"intent": None if intent is None else intent.document()}
        if intent_sources is None
        else {"intent_sources": intent_sources.document()}
    )
    return {
        "format": FORMAT,
        "font": str(font),
        "bold": None if bold is None else str(bold),
        "plan": str(plan),
        "variation_sequences": [
            [selector, [[base, glyph] for base, glyph in mapping.items()]]
            for selector, mapping in (variation_sequences or {}).items()
        ],
        "coverage": None if coverage is None else {"facts": coverage[0], "runes": list(coverage[1])},
        **carried,
    }


def _is_intent(value: Any) -> bool:
    """Whether `value` is an intent as `FontIntent.document` writes one: `INTENT_KEYS` in their order, `advances` and `glyph_classes` mappings of glyph names to integers, and `cmap` a list of `[code point, glyph]` pairs."""

    def whole(number: Any) -> bool:
        return isinstance(number, int) and not isinstance(number, bool)

    if not isinstance(value, dict) or tuple(value) != INTENT_KEYS:
        return False
    advances, cmap, glyph_classes = (value[key] for key in INTENT_KEYS)
    return (
        all(
            isinstance(mapping, dict) and all(map(whole, mapping.values()))
            for mapping in (advances, glyph_classes)
        )
        and isinstance(cmap, list)
        and all(
            isinstance(pair, list) and len(pair) == 2 and whole(pair[0]) and isinstance(pair[1], str)
            for pair in cmap
        )
    )


def decode(stdout: bytes, peaks: ReapedPeaks) -> Answer:
    """Read the answer line, raising `build_exec.RunError` for one of another shape, a line or a summary that is not JSON among them. The answer holds `ANSWER_KEYS`, and after them, for a request that carried `intent_sources`, the computed intent (`ANSWER_INTENT_KEY`, of the shape `_is_intent` states)."""
    try:
        answer = json.loads(stdout)
    except ValueError:
        answer = None
    if (
        not isinstance(answer, dict)
        or tuple(answer) not in (ANSWER_KEYS, (*ANSWER_KEYS, ANSWER_INTENT_KEY))
        or answer["format"] != FORMAT
    ):
        raise build_exec.RunError(f"readback answered what readback.rs does not specify: {stdout[:200]!r}")
    summary, coverage, intent = answer["summary"], answer["coverage"], answer.get(ANSWER_INTENT_KEY)
    if not isinstance(summary, str) or not (coverage is None or isinstance(coverage, str)):
        raise build_exec.RunError(
            f"readback answered a summary or coverage of another shape: {stdout[:200]!r}"
        )
    if ANSWER_INTENT_KEY in answer and not _is_intent(intent):
        raise build_exec.RunError(f"readback answered an intent of another shape: {stdout[:200]!r}")
    try:
        report = json.loads(summary)
    except ValueError:
        report = None
    if not isinstance(report, dict):
        raise build_exec.RunError(f"readback answered a summary that is no report: {summary[:200]!r}")
    return Answer(summary, report, coverage, peaks, intent)


def answer_to(request: Mapping[str, Any], answer: Answer) -> Answer:
    """Hold `answer` to what `request` asked and return it: a request that carried `intent_sources` is answered the intent the crate computed, and any other is answered none. Raises `build_exec.RunError`, as `decode` does for an answer of another shape, for an answer with an intent the request did not ask for, or without the one it did: the binary answered wrongly, and refused nothing."""
    asked = "intent_sources" in request
    if asked and answer.intent is None:
        raise build_exec.RunError(
            "readback answered no intent to a request that carried the intent's sources, where readback.rs answers the intent it computed"
        )
    if not asked and answer.intent is not None:
        raise build_exec.RunError(
            "readback answered an intent to a request that carried no sources of one, where readback.rs answers none"
        )
    return answer


def run(request: Mapping[str, Any]) -> Answer:
    """Run the binary over `request` and decode its answer, held to the request (`answer_to`). Raises `ReadbackRunError` for a refusal (exit 1), and `build_exec.RunError` for any other failure, an answer the request did not ask for among them."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        return answer_to(request, _run_file(path))


def _run_file(path: Path) -> Answer:
    process = build_exec.spawn(["readback", str(path)], stdin=subprocess.DEVNULL)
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
            raise build_exec.RunError(f"the build binary gave no answer within {TIMEOUT} seconds on readback")
        peaks = reap_peaks_bytes(process)
        if process.returncode is None:
            process.wait()
    except BaseException:
        process.kill()
        process.wait()
        raise
    errors = drained["stderr"].decode(errors="replace").strip()
    if process.returncode == 1:
        raise ReadbackRunError(errors.removeprefix("ams-build: "))
    if process.returncode != 0:
        raise build_exec.RunError(f"the build binary exited {process.returncode} on readback: {errors}")
    return decode(drained["stdout"], peaks)


def verify(
    font: Path,
    plan: bytes,
    *,
    bold: Path | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
    intent: FontIntent | None = None,
    intent_sources: IntentSources | None = None,
) -> Answer:
    """Read back `font`, and `bold` beside it, against `plan`, the plan's bytes as the emission wrote them, and against `intent`, or the intent the crate computes from `intent_sources`, through `run`: the plan and the request are written to a scratch directory the call removes. Raises what `run` raises, and what `request_document` does."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        plan_path = Path(scratch) / "plan.json"
        plan_path.write_bytes(plan)
        request = request_document(
            font,
            plan_path,
            bold=bold,
            variation_sequences=variation_sequences,
            coverage=coverage,
            intent=intent,
            intent_sources=intent_sources,
        )
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        return answer_to(request, _run_file(path))


def failure_summary(font: Path | str, error: build_exec.RunError) -> str:
    """The text a caller writes to `readback_summary.json` when the binary gives no report: a report that does not pass, naming the font, with the binary's refusal under `refused` (a `ReadbackRunError`) or its failure under `error`, no check and no divergence, indented as the binary indents a summary."""
    key = "refused" if isinstance(error, ReadbackRunError) else "error"
    report = {
        "pass": False,
        "font": str(font),
        key: str(error),
        "checked": {},
        "divergences": [],
        "divergence_count": 0,
    }
    return json.dumps(report, indent=2) + "\n"


def plan_text(gsub: Any, cursive: Mapping[int, Mapping[str, Any]], kern: Any | None) -> str:
    """The plan `engine/build-rs/src/emit.rs` specifies, written from the Python emitters' objects: `gsub` an `emit_gsub.GsubPlan`, `cursive` the registrations `emit_gpos.cursive_registrations` gives, and `kern` an `emit_gpos.KernPlan`, None for a plan with no kern rule. Every mapping is in key order and every glyph set a sorted list, and the classes are the settlement rows' sets in the order the rows first name them, as the crate writes them."""
    classes: list[list[str]] = []
    positions: dict[tuple[str, ...], int] = {}

    def class_of(members: Iterable[str]) -> int:
        key = tuple(sorted(members))
        if key not in positions:
            positions[key] = len(classes)
            classes.append(list(key))
        return positions[key]

    def mapping(pairs: Mapping[str, str]) -> dict[str, str]:
        return dict(sorted(pairs.items()))

    rows = [
        [
            rule.input_glyph,
            None if rule.backtrack is None else class_of(rule.backtrack),
            [class_of(slot) for slot in rule.lookahead],
            rule.outcome,
            [[name, index] for name, index in rule.sources],
        ]
        for rule in gsub.settle_rules
    ]
    stage = gsub.namer_dot_stage
    document = {
        "format": PLAN_FORMAT,
        "classes": classes,
        "gsub": {
            "rule_count": gsub.rule_count,
            "marker_glyphs": mapping(gsub.marker_glyphs),
            "locked_glyphs": mapping(gsub.locked_glyphs),
            "named_glyphs": sorted(gsub.named_glyphs),
            "ss10_input": mapping(gsub.ss10_input),
            "formation_guarded_rows": [
                [list(row.sequence), [sorted(slot) for slot in row.lookahead], row.ligature]
                for row in gsub.formation_guarded_rows
            ],
            "formation_plain": [
                [list(components), ligature] for components, ligature in gsub.formation_plain
            ],
            "marker_lines": {feature: mapping(pairs) for feature, pairs in sorted(gsub.marker_lines.items())},
            "settle_rules": rows,
            "namer_dot_stage": None if stage is None else [stage[0], stage[1], sorted(stage[2])],
            "namer_midword": sorted(gsub.namer_midword),
            "calt_stages": list(gsub.calt_stages),
            "cosmetic_lines": {
                feature: mapping(pairs) for feature, pairs in sorted(gsub.cosmetic_lines.items())
            },
        },
        "cursive": [
            [
                y,
                [
                    [name, None if entry is None else list(entry), None if exit_ is None else list(exit_)]
                    for name, (entry, exit_) in sorted(glyphs.items())
                ],
            ]
            for y, glyphs in sorted(cursive.items())
        ],
        "kern": [
            [rule.lead_class, list(rule.lead), rule.follow_class, list(rule.follow), rule.value]
            for rule in (kern.rules if kern is not None else ())
        ],
    }
    return json.dumps(document, separators=(",", ":")) + "\n"
