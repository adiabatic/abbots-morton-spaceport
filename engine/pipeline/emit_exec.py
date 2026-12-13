"""Run the build crate's emission, the `emit` part of an `ams-build glyph-chain` request (`engine/build-rs/src/emit.rs`, whose module docs specify the request's field, the texts, the plan and the answer), and decode what it answers. Every build and `--kern-only` pass runs it (`run_build._run_glyph_chain`, through `run_build.crate_glyph_chain`).

`emit_field` writes the request's `emit`, which `glyph_chain_exec.request_document`'s request takes beside its own fields. `run` runs the binary through `glyph_chain_exec.run`, which parses its answer once, and returns the chain's part, decoded by `glyph_chain_exec.decode_answer`, beside the emission's (`Emission`). A text `run` is asked to pipe reaches this process through a pipe of its own, which the binary inherits and writes the text into at the output path the request names for it, `/dev/fd/<number>`: it arrives as bytes, neither through the disk nor as a string inside the answer's JSON. `decode_plan` reads the plan text into the objects read-back takes (`readback.verify_font`): the `emit_gsub.GsubPlan` without its feature text and class definitions, the cursive registrations (`emit_gpos.cursive_registrations`) and the `emit_gpos.KernPlan`. `raise_refusal` raises a refusal as the Python emitters raise it (`emit_gsub.EmitError`, `emit_gpos.KernPlanError`).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from engine.pipeline import build_exec, emit_gpos, emit_gsub, glyph_chain_exec
from engine.tools.peak_rss import ReapedPeaks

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
    """The answer's `emission`: a refusal as `(exception name, message)`, or the two counts, the answered texts, the contexts asked for, and the texts that came through pipes, as the bytes the binary wrote."""

    refused: tuple[str, str] | None = None
    gsub_rule_count: int = 0
    kern_rules: int = 0
    texts: dict[str, str] = field(default_factory=dict)
    contexts: dict[str, str] = field(default_factory=dict)
    piped: dict[str, bytes] = field(default_factory=dict)


@dataclass(frozen=True)
class Ran:
    """One run: the chain's decoded answer, the emission's (None for a request without `emit`), the binary's stderr and its peaks."""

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
    """The request's `emit`: the namer dot's mid-word glyphs, the paths `outputs` names (every other text written nowhere unless `run` pipes it), the texts the answer carries, and whether it carries the shipped-order contexts."""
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
    value: object,
    answered: Sequence[str],
    contexts: bool,
    configs: Sequence[str],
    piped: Mapping[str, bytes] | None = None,
) -> Emission:
    """Decode the answer's `emission` for a request whose `emit` answered `answered` and asked for the contexts or not, over `configs`, refusing anything emit.rs does not specify, with `piped`, the bytes each piped text's pipe carried, beside it unless the emission refused."""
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
    return Emission(None, counts[0], counts[1], dict(texts), dict(held), dict(piped or {}))


def raise_refusal(emission: Emission) -> None:
    """Raise the emission's refusal as the Python emitters raise it."""
    if emission.refused is not None:
        name, message = emission.refused
        raise REFUSALS[name](message)


def run(spec, request: Mapping[str, Any], *, timings: bool = False, piped: Sequence[str] = ()) -> Ran:
    """Run the binary on `spec` and `request`, whose `emit` names no path for a text of `piped`, through `glyph_chain_exec.run`, with each text `piped` names written into a pipe of its own, and decode the emission's part of the answer (`decode_emission`) beside the chain's. Raises what `glyph_chain_exec.run` raises, and `GlyphChainAnswerError` for an answer without the emission the request asked for."""
    emit = request["emit"]
    pipes: dict[str, tuple[int, int]] = {}
    try:
        for name in piped:
            pipes[name] = os.pipe()
        outputs = {**emit["outputs"], **{name: f"/dev/fd/{write}" for name, (_read, write) in pipes.items()}}
        asked = {**request, "emit": {**emit, "outputs": outputs}}
    except BaseException:
        for read, write in pipes.values():
            os.close(read)
            os.close(write)
        raise
    ran = glyph_chain_exec.run(spec, asked, timings=timings, pipes=pipes)
    if ran.emitted is None:
        raise _refuse("no emission", None)
    emission = decode_emission(
        ran.emitted,
        emit["answered"],
        emit["contexts"],
        [table["config"] for table in request["tables"]],
        ran.piped,
    )
    return Ran(ran.chain, emission, ran.stderr, ran.peaks)


def _point(value: object) -> tuple[int, int] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2 or not all(type(part) is int for part in value):
        raise ValueError(f"not an anchor: {value!r:.100}")
    return (value[0], value[1])


def decode_plan(text: str | bytes) -> Plan:
    """Read the plan text emit.rs specifies, as text or as the bytes a pipe carried, into the objects read-back takes. Raises `ValueError` for a text of another shape."""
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
