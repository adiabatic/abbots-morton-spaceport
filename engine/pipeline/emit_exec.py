"""Run the build crate's emission, the `emit` part of an `ams-build glyph-chain` request (`engine/build-rs/src/emit.rs`, whose module docs specify the request's field, the texts, the plan and the answer), and decode what it answers. Every build and `--kern-only` pass runs it (`run_build._run_glyph_chain`, through `run_build.crate_glyph_chain`).

`emit_field` writes the request's `emit`, which `glyph_chain_exec.request_document`'s request takes beside its own fields. `run` runs the binary through `glyph_chain_exec.run`, which parses its answer once, and returns the chain's part, decoded by `glyph_chain_exec.decode_answer`, beside the emission's (`Emission`) and, for a request with a `compile`, the compile's (`compile_exec.decode_chain_compile`). A text `run` is asked to pipe reaches this process through a pipe of its own, which the binary inherits and writes the text into at the output path the request names for it, `/dev/fd/<number>`: it arrives as bytes, neither through the disk nor as a string inside the answer's JSON; the build hands the plan's bytes to read-back as they came (`readback_exec.verify`). `raise_refusal` raises a refusal as the Python emitters raise it (`emit_gsub.EmitError`, `emit_gpos.KernPlanError`).
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from engine.pipeline import build_exec, compile_exec, emit_gpos, emit_gsub, glyph_chain_exec
from engine.tools.peak_rss import ReapedPeaks

# The texts the emission writes or answers, in the order its `outputs` and `answered` list them.
EMITTED = ("substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan")
EMITTED_KEYS = ("gsub_rule_count", "kern_rules", "texts", "contexts")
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
    """One run: the chain's decoded answer, the emission's (None for a request without `emit`), the binary's stderr and its peaks, and the compile's (None for a request without `compile`)."""

    chain: glyph_chain_exec.GlyphChain
    emission: Emission | None
    stderr: str
    peaks: ReapedPeaks
    compiled: compile_exec.ChainCompile | None = None


def emit_field(
    midword: Iterable[str] | None,
    *,
    outputs: Mapping[str, str] | None = None,
    answered: Sequence[str] = EMITTED,
    contexts: bool = False,
) -> dict[str, Any]:
    """The request's `emit`: the namer dot's mid-word glyphs, or None for those the glyph files of the request's `compile` give, the paths `outputs` names (every other text written nowhere unless `run` pipes it), the texts the answer carries, and whether it carries the shipped-order contexts."""
    named = dict(outputs or {})
    return {
        "midword": None if midword is None else list(midword),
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
    """Run the binary on `spec` and `request`, whose `emit` names no path for a text of `piped`, through `glyph_chain_exec.run`, with each text `piped` names written into a pipe of its own, and decode the emission's part of the answer (`decode_emission`) and, for a request with a `compile`, the compile's (`compile_exec.decode_chain_compile`) beside the chain's. Raises what `glyph_chain_exec.run` raises, and `GlyphChainAnswerError` for an answer without the emission the request asked for."""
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
    compiled = None
    if "compile" in request:
        try:
            compiled = compile_exec.decode_chain_compile(ran.compiled)
        except build_exec.RunError as error:
            raise glyph_chain_exec.GlyphChainAnswerError(str(error)) from None
    return Ran(ran.chain, emission, ran.stderr, ran.peaks, compiled)
