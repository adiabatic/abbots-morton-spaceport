"""Run the build crate's emission, the `emit` part of an `ams-build glyph-chain` request (`engine/build-rs/src/emit.rs`, whose module docs specify the request's field, the texts, the plan and the answer), and decode what it answers. Nothing in a build runs it: the emission runs in Python (`emit_gsub`, `emit_gpos`, `run_build._run_glyph_chain`), and `engine/tools/emit_parity.py` holds the two equal.

`emit_field` writes the request's `emit`, which `glyph_chain_exec.request_document`'s request takes beside its own fields. `run` runs the binary as `glyph_chain_exec.run` does, parses its answer once (`glyph_chain_exec.parse_answer`), and returns the chain's part, decoded by `glyph_chain_exec.decode_answer`, beside the emission's (`Emission`). `decode_plan` reads the plan text into the objects read-back takes (`readback.verify_font`): the `emit_gsub.GsubPlan` without its feature text and class definitions, the cursive registrations (`emit_gpos.cursive_registrations`) and the `emit_gpos.KernPlan`. `raise_refusal` raises a refusal as the Python stage raises it (`emit_gsub.EmitError`, `emit_gpos.KernPlanError`).
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, emit_gpos, emit_gsub, glyph_chain_exec, kernel_exec
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

# The texts the emission writes or answers, in the order its `outputs` and `answered` list them.
EMITTED = ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")
PLAN_FORMAT = "ams-emit-plan/1"
EMITTED_KEYS = ("gsub_rule_count", "kern_rules", "texts", "contexts")
GSUB_KEYS = (
    "rule_count",
    "marker_glyphs",
    "locked_glyphs",
    "named_glyphs",
    "ss10_input",
    "formation_guarded_rows",
    "formation_plain",
    "marker_lines",
    "settle_rules",
    "namer_dot_stage",
    "namer_midword",
    "calt_stages",
    "cosmetic_lines",
)
REFUSALS = {"EmitError": emit_gsub.EmitError, "KernPlanError": emit_gpos.KernPlanError}


@dataclass(frozen=True)
class Emission:
    """The answer's `emission`: a refusal as `(exception name, message)`, or the two counts, the answered texts and the contexts asked for."""

    refused: tuple[str, str] | None = None
    gsub_rule_count: int = 0
    kern_rules: int = 0
    texts: dict[str, str] = field(default_factory=dict)
    contexts: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Ran:
    """One run: the chain's decoded answer, the emission's, the binary's stderr and its peaks."""

    chain: glyph_chain_exec.GlyphChain
    emission: Emission | None
    stderr: str
    peaks: ReapedPeaks


@dataclass(frozen=True)
class Plan:
    """A decoded plan: the GSUB plan with an empty feature text and no class definitions, the cursive registrations, and the kern plan."""

    gsub: emit_gsub.GsubPlan
    cursive: dict[int, dict[str, emit_gpos.Registration]]
    kern: emit_gpos.KernPlan


def emit_field(
    midword: Iterable[str],
    *,
    outputs: Mapping[str, str] | None = None,
    answered: Sequence[str] = EMITTED,
    contexts: bool = False,
) -> dict[str, Any]:
    """The request's `emit`: the namer dot's mid-word glyphs, the paths `outputs` names (every other text written nowhere), the texts the answer carries, and whether it carries the shipped-order contexts."""
    named = dict(outputs or {})
    return {
        "midword": list(midword),
        "outputs": {name: named.get(name) for name in EMITTED},
        "answered": list(answered),
        "contexts": contexts,
    }


def _refuse(what: str, value: object) -> build_exec.RunError:
    return glyph_chain_exec.GlyphChainAnswerError(
        f"glyph-chain answered {what} that is not what emit.rs specifies: {value!r:.200}"
    )


def decode_emission(
    value: object, answered: Sequence[str], contexts: bool, configs: Sequence[str]
) -> Emission:
    """Decode the answer's `emission` for a request whose `emit` answered `answered` and asked for the contexts or not, over `configs`, refusing anything emit.rs does not specify."""
    if not isinstance(value, dict):
        raise _refuse("an emission", value)
    if tuple(value) == ("refused",):
        refused = value["refused"]
        if (
            not isinstance(refused, list)
            or len(refused) != 2
            or refused[0] not in REFUSALS
            or not isinstance(refused[1], str)
        ):
            raise _refuse("a refusal", refused)
        return Emission(refused=(refused[0], refused[1]))
    if tuple(value) != EMITTED_KEYS:
        raise _refuse("an emission", list(value))
    counts = [value["gsub_rule_count"], value["kern_rules"]]
    if any(type(count) is not int for count in counts):
        raise _refuse("counts", counts)
    texts, held = value["texts"], value["contexts"]
    if not isinstance(texts, dict) or list(texts) != list(answered):
        raise _refuse(f"texts for other than {list(answered)}", texts)
    if not isinstance(held, dict) or list(held) != (list(configs) if contexts else []):
        raise _refuse("contexts", held)
    for text in (*texts.values(), *held.values()):
        if not isinstance(text, str):
            raise _refuse("a text", text)
    return Emission(None, counts[0], counts[1], dict(texts), dict(held))


def raise_refusal(emission: Emission) -> None:
    """Raise the emission's refusal as the Python stage raises it."""
    if emission.refused is not None:
        name, message = emission.refused
        raise REFUSALS[name](message)


def run(spec, request: Mapping[str, Any], *, timings: bool = False) -> Ran:
    """Run the binary on `spec` and `request`, as `glyph_chain_exec.run` does, parse its answer once and decode it: the chain's part through `glyph_chain_exec.decode_answer`, and the emission's through `decode_emission`. Raises what `glyph_chain_exec.run` raises."""
    build_exec.ensure_built()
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
        try:
            for reader in readers:
                reader.start()
            for reader in readers:
                reader.join()
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
    errors = drained["stderr"].decode(errors="replace")
    if process.returncode == 1:
        raise glyph_chain_exec.GlyphChainError(errors.strip().removeprefix("ams-build: "))
    if process.returncode != 0:
        raise glyph_chain_exec.GlyphChainAnswerError(
            f"the build binary exited {process.returncode} on glyph-chain: {errors.strip()}"
        )
    answer = glyph_chain_exec.parse_answer(drained.pop("stdout"))
    emitted = answer.pop("emission", None) if isinstance(answer, dict) else None
    chain = glyph_chain_exec.decode_answer(answer, request["answered"])
    emit = request.get("emit")
    emission = None
    if emit is not None:
        if emitted is None:
            raise _refuse("no emission", list(answer))
        emission = decode_emission(
            emitted, emit["answered"], emit["contexts"], [table["config"] for table in request["tables"]]
        )
    elif emitted is not None:
        raise _refuse("an emission no request asked for", emitted)
    return Ran(chain, emission, errors, peaks)


def _point(value: object) -> tuple[int, int] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2 or not all(type(part) is int for part in value):
        raise ValueError(f"not an anchor: {value!r:.100}")
    return (value[0], value[1])


def decode_plan(text: str) -> Plan:
    """Read the plan text emit.rs specifies into the objects read-back takes. Raises `ValueError` for a text of another shape."""
    document = json.loads(text)
    if not isinstance(document, dict) or tuple(document) != ("format", "classes", "gsub", "cursive", "kern"):
        raise ValueError("not an emission plan")
    if document["format"] != PLAN_FORMAT:
        raise ValueError(f"a plan of format {document['format']!r}")
    classes = [frozenset(members) for members in document["classes"]]
    gsub = document["gsub"]
    if tuple(gsub) != GSUB_KEYS:
        raise ValueError(f"a GSUB plan holding {list(gsub)}")
    stage = gsub["namer_dot_stage"]
    plan = emit_gsub.GsubPlan(
        fea_text="",
        class_definitions=[],
        rule_count=gsub["rule_count"],
        marker_glyphs=dict(gsub["marker_glyphs"]),
        locked_glyphs=dict(gsub["locked_glyphs"]),
        named_glyphs=frozenset(gsub["named_glyphs"]),
        ss10_input=dict(gsub["ss10_input"]),
        formation_guarded_rows=tuple(
            emit_gsub.FormationRow(tuple(sequence), tuple(frozenset(slot) for slot in lookahead), ligature)
            for sequence, lookahead, ligature in gsub["formation_guarded_rows"]
        ),
        formation_plain=tuple(
            (tuple(components), ligature) for components, ligature in gsub["formation_plain"]
        ),
        marker_lines={feature: dict(pairs) for feature, pairs in gsub["marker_lines"].items()},
        settle_rules=tuple(
            emit_gsub.SettleRule(
                input_glyph=input_glyph,
                backtrack=None if backtrack is None else classes[backtrack],
                lookahead=tuple(classes[slot] for slot in lookahead),
                outcome=outcome,
                sources=tuple((config, index) for config, index in sources),
            )
            for input_glyph, backtrack, lookahead, outcome, sources in gsub["settle_rules"]
        ),
        namer_dot_stage=None if stage is None else (stage[0], stage[1], frozenset(stage[2])),
        namer_midword=frozenset(gsub["namer_midword"]),
        calt_stages=tuple(gsub["calt_stages"]),
        cosmetic_lines={feature: dict(pairs) for feature, pairs in gsub["cosmetic_lines"].items()},
    )
    cursive = {
        y: {glyph: (_point(entry), _point(exit_)) for glyph, entry, exit_ in glyphs}
        for y, glyphs in document["cursive"]
    }
    kern = emit_gpos.KernPlan(
        rules=tuple(
            emit_gpos.KernRule(lead_class, tuple(lead), follow_class, tuple(follow), value)
            for lead_class, lead, follow_class, follow, value in document["kern"]
        )
    )
    return Plan(plan, cursive, kern)
