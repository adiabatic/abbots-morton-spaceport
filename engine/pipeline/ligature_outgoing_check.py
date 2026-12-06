"""Build-time check that each ligature stance keeps the outgoing joins of the trailing-component stance it maps to (`outgoing.stance`).

For each mapped stance, the check settles two single-stance versions of the ligature in the Rust engine: the ligature as authored, and the same ligature carrying the source stance's outgoing exits, unlocks, and applicable policy (with declared replacements standing in for excepted records). Both drop the stance's entry requirement and are settled after a boundary, so incoming requirements and the unformed trailing component's internal left neighbor do not affect the result. A formation guard that leaves the ligature unformed to keep an exit the ligature omits does not satisfy this check. The conformance sweep checks the built font's full contextual stream; this check checks each stance's outgoing declaration before the tables are built.

The right-hand windows cover every modeled letter and boundary token in the first two slots, plus windows that satisfy each authored right-side condition chain, including each rune's chains shifted one slot right with that rune as the follower. The junction and its height must match, and a yield must stay a yield, so a local record that drops a join, moves it to another height, or joins where the source yields fails the build. Windows are settled through `kernel_exec.settle_windows`, which asks the crate for each window's settled record alone rather than its trace, in batches of `kernel_exec.SETTLE_WINDOW_BATCH`, with one pair of projected specs in memory at a time. A window the source projection refuses as `E-UNREACHABLE` is skipped, one only the ligature as authored refuses that way counts as having no junction, and any other refusal fails the check. Under the isolated overlay the ss10 input substitution runs before formation, so those configurations are not checked and are listed in the returned `overlay_configurations`.

`validate_by_crate` runs the same check in one crate process, `ligature-outgoing` (`engine/kernel-rs/src/ligature_outgoing.rs`), which builds the projections and settles the windows in process across threads, and raises and returns what `validate_ligature_outgoing` does. No build step calls it; `engine/pipeline/ligature_outgoing_parity.py` holds the two equal.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import batched, product
from typing import Iterable, Mapping

from engine.pipeline import conform, kernel_exec, kernel_io, spec_load
from engine.pipeline.model import (
    Condition,
    Policy,
    PolicyRecord,
    ResolvedSpec,
    Rune,
    Stance,
    When,
    isolated_overlay_active,
    settlement_features,
)
from engine.pipeline.settle import EDGE, NAMER_DOT, SPACE, ZWNJ, LeftContext, RightToken, SettleError
from engine.tools import console, memory_budget

_BOUNDARIES = (EDGE, SPACE, ZWNJ, NAMER_DOT)
_TOLERATED = frozenset({"E-UNREACHABLE"})


class LigatureOutgoingError(ValueError):
    """A formed ligature loses or moves a join, or loses a yield, from its declared outgoing source."""


def _records(policy: Policy) -> Iterable[PolicyRecord]:
    for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
        yield from getattr(policy, kind)


def _single_stance(rune: Rune, stance: Stance, policy: Policy) -> Rune:
    surface = replace(
        stance.surface, require=tuple(side for side in stance.surface.require if side != "entry")
    )
    return replace(
        rune,
        stances={stance.name: replace(stance, surface=surface)},
        policy=replace(policy, order=(stance.name,)),
    )


def _projected_policy(policy: Policy, stance_name: str) -> Policy:
    def applies(record: PolicyRecord) -> bool:
        if record.stance not in (None, stance_name):
            return False
        return all(
            pattern is None or pattern.get("stance", stance_name) == stance_name
            for pattern in (record.cell, record.over, record.pick)
        )

    return replace(
        policy,
        **{
            kind: tuple(record for record in getattr(policy, kind) if applies(record))
            for kind in ("refuse", "prefer", "extend", "contract", "resolve")
        },
    )


def _projection_pair(
    spec: ResolvedSpec, rune: Rune, stance: Stance, declaration: Mapping
) -> tuple[ResolvedSpec, ResolvedSpec]:
    assert rune.sequence
    source_rune = spec.runes[rune.sequence[-1]]
    source = source_rune.stances[declaration["stance"]]
    exceptions = declaration.get("exceptions", {})
    expected_groups = dict(rune.policy.groups)

    def condition(value: Condition) -> Condition:
        groups = []
        for group in value.klass:
            if group in source_rune.policy.groups:
                key = f"{source_rune.name}.{group}"
                expected_groups[key] = source_rune.policy.groups[group]
                groups.append(key)
            else:
                groups.append(group)
        return replace(
            value,
            klass=tuple(groups),
            except_=tuple(condition(item) for item in value.except_),
            then=condition(value.then) if value.then else None,
        )

    def when(value: When) -> When:
        return replace(value, right=condition(value.right) if value.right else None)

    expected_exits = dict(stance.surface.exits)
    for height, row in source.surface.exits.items():
        if f"surface.exits.{height}" in exceptions:
            continue
        local = expected_exits.get(height, row)
        expected_exits[height] = replace(local, scope=tuple(condition(item) for item in row.scope))
    policies: dict[str, tuple[PolicyRecord, ...]] = {}
    for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
        inherited = []
        for index, record in enumerate(getattr(source_rune.policy, kind)):
            path = f"policy.{kind}[{index}]"
            if path in exceptions:
                replacement = declaration.get("replacements", {}).get(path)
                if replacement is not None:
                    local_index = int(replacement.split("[")[1][:-1])
                    inherited.append(getattr(rune.policy, kind)[local_index])
                continue
            projected = spec_load.outgoing_policy_record(record, source, stance.name)
            if projected is not None:
                inherited.append(replace(projected, when=when(projected.when)))
        policies[kind] = tuple(inherited)
    actual_rune = _single_stance(rune, stance, _projected_policy(rune.policy, stance.name))
    expected_unlocks = list(stance.surface.unlocks)
    for index, unlock in enumerate(source.surface.unlocks):
        if unlock.exit is None or unlock.entry is not None or unlock.pairing is not None:
            continue
        if unlock.when and (
            unlock.when.left is not None or unlock.when.self_entry is not None or unlock.when.word is not None
        ):
            continue
        inherited_unlock = replace(unlock, when=when(unlock.when) if unlock.when else None)
        if f"surface.unlocks[{index}]" not in exceptions and inherited_unlock not in expected_unlocks:
            expected_unlocks.append(inherited_unlock)
    expected_stance = replace(
        stance, surface=replace(stance.surface, exits=expected_exits, unlocks=tuple(expected_unlocks))
    )
    expected_policy = replace(Policy(order=(stance.name,), groups=expected_groups), **policies)
    expected_rune = _single_stance(rune, expected_stance, expected_policy)
    return (
        replace(spec, runes={**spec.runes, rune.name: actual_rune}),
        replace(spec, runes={**spec.runes, rune.name: expected_rune}),
    )


def _condition_paths(condition: Condition) -> Iterable[tuple[Condition, ...]]:
    if condition.then is not None:
        yield (condition, condition.then)
        for tail in _condition_paths(condition.then):
            yield (condition, *tail)
    for exclusion in condition.except_:
        yield from _condition_paths(exclusion)


def _condition_tokens(
    spec: ResolvedSpec, rune: Rune, condition: Condition, tokens: tuple[RightToken, ...]
) -> tuple[RightToken, ...]:
    families = set(condition.family)
    for klass in condition.klass:
        families.update(rune.policy.groups.get(klass, spec.registry.predicate_classes.get(klass, ())))
    if families:
        return tuple(token for token in tokens if token.kind == "letter" and token.letter in families)
    if condition.is_token is not None:
        return tuple(
            token
            for token in tokens
            if token.kind != "letter"
            and (condition.is_token == "boundary" or token.kind == condition.is_token)
        )
    return tokens


def _right_windows(spec: ResolvedSpec) -> Iterable[tuple[RightToken, ...]]:
    tokens = tuple(RightToken("letter", name) for name in spec.runes) + _BOUNDARIES
    yield from ((first, second, EDGE, EDGE) for first, second in product(tokens, repeat=2))
    deep: set[tuple[RightToken, ...]] = set()
    for rune in spec.runes.values():
        for record in _records(rune.policy):
            if record.when.right is None:
                continue
            for path in _condition_paths(record.when.right):
                for window in product(
                    *(_condition_tokens(spec, rune, condition, tokens) for condition in path)
                ):
                    candidates = []
                    if len(window) >= 3:
                        candidates.append(window)
                    if len(window) <= 3:
                        candidates.append((RightToken("letter", rune.name), *window))
                    for candidate in candidates:
                        padded = candidate + (EDGE,) * (4 - len(candidate))
                        if padded not in deep:
                            deep.add(padded)
                            yield padded


def validate_ligature_outgoing(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> dict:
    """Checks every mapped ligature stance in each configuration of `conform.ACCEPTANCE_CONFIGS` that the spec supports, skipping configurations under the isolated overlay and the cosmetic ones, which settle as their settlement configuration does. Raises `LigatureOutgoingError` naming the stance, configuration, and window of the first window whose junction differs from the source's, after the declared exceptions are applied. Returns the `mappings` and `windows` counts, which `run_build.run_ligature_outgoing` logs on its `[t] ligature_outgoing` line, and the configurations checked (`configurations`) and skipped under the isolated overlay (`overlay_configurations`)."""
    mappings = []
    for name, rune in spec.runes.items():
        if not rune.sequence:
            continue
        for stance_name, stance in rune.stances.items():
            declaration = dict(rune_raws[name]["stances"][stance_name].get("outgoing", {}))
            if "exception" not in declaration:
                if "stance" not in declaration:
                    declaration["stance"] = next(iter(spec.runes[rune.sequence[-1]].stances))
                mappings.append((rune, stance, declaration))
    configs = []
    overlays = []
    for config in conform.ACCEPTANCE_CONFIGS:
        features = frozenset() if config == "default" else frozenset(config.split("+"))
        if not features.issubset(spec.registry.features):
            continue
        if settlement_features(spec, features) != features:
            continue
        if isolated_overlay_active(spec, features):
            overlays.append(config)
        else:
            configs.append((config, features))
    checked = 0
    completed = 0
    for rune, stance, declaration in mappings:
        actual_spec, expected_spec = _projection_pair(spec, rune, stance, declaration)
        for config, features in configs:
            windows = ((left, right) for right in _right_windows(spec) for left in _BOUNDARIES)
            for batch in batched(windows, kernel_exec.SETTLE_WINDOW_BATCH):
                cases = [
                    kernel_exec.case_line(LeftContext(left.kind), RightToken("letter", rune.name), right)
                    for left, right in batch
                ]
                actual = kernel_exec.settle_windows(actual_spec, cases, features, tolerate=_TOLERATED)
                expected = kernel_exec.settle_windows(expected_spec, cases, features, tolerate=_TOLERATED)
                for (left, right), got, wanted in zip(batch, actual, expected, strict=True):
                    checked += 1
                    if wanted is None:
                        continue
                    actual_junction = None if got is None else got.junction
                    if wanted.junction == actual_junction:
                        continue
                    following = " ".join(token.rune or token.kind for token in right)
                    if wanted.junction is None:
                        mismatch = "lost outgoing yield"
                    elif actual_junction is None:
                        mismatch = f"lost {wanted.junction} junction"
                    else:
                        mismatch = f"moved {wanted.junction} junction to {actual_junction}"
                    raise LigatureOutgoingError(
                        f"{rune.name}.stances.{stance.name}.outgoing: {mismatch} from {rune.sequence[-1]}.{declaration['stance']} under {config}; left={left.kind}, right=[{following}]"
                    )
            completed += 1
            console.progress(
                completed, len(mappings) * len(configs), f"outgoing {rune.name}.{stance.name} [{config}]"
            )
    return {
        "mappings": len(mappings),
        "windows": checked,
        "configurations": [name for name, _features in configs],
        "overlay_configurations": overlays,
    }


def outgoing_mappings(spec: ResolvedSpec, rune_raws: Mapping[str, dict]) -> list[kernel_io.OutgoingMapping]:
    """Each ligature stance whose `outgoing:` declaration in its rune file declares no blanket `exception`, in the spec's rune and stance order, with the declaration as the file states it (`kernel_io.OutgoingMapping`): the source stance it names or None, its exceptions' keys and its replacements."""
    mappings = []
    for name, rune in spec.runes.items():
        if not rune.sequence:
            continue
        for stance_name in rune.stances:
            declaration = dict(rune_raws[name]["stances"][stance_name].get("outgoing", {}))
            if "exception" in declaration:
                continue
            mappings.append(
                kernel_io.OutgoingMapping(
                    ligature=name,
                    stance=stance_name,
                    source=declaration.get("stance"),
                    exceptions=tuple(declaration.get("exceptions", {})),
                    replacements=tuple(dict(declaration.get("replacements", {})).items()),
                )
            )
    return mappings


def checked_configurations(spec: ResolvedSpec) -> tuple[list[str], list[str]]:
    """The configurations of `conform.ACCEPTANCE_CONFIGS` the check visits, in that order: those whose features the spec registers and that settle as themselves, less the ones under the isolated overlay, which come second."""
    configs: list[str] = []
    overlays: list[str] = []
    for config in conform.ACCEPTANCE_CONFIGS:
        features = frozenset() if config == "default" else frozenset(config.split("+"))
        if not features.issubset(spec.registry.features) or settlement_features(spec, features) != features:
            continue
        (overlays if isolated_overlay_active(spec, features) else configs).append(config)
    return configs, overlays


def mismatch_message(mismatch: kernel_exec.OutgoingMismatch) -> str:
    """The `LigatureOutgoingError` message for one mismatch the crate answers: the stance, the kind of mismatch, the source, the configuration and the window."""
    if mismatch.expected is None:
        kind = "lost outgoing yield"
    elif mismatch.actual is None:
        kind = f"lost {mismatch.expected} junction"
    else:
        kind = f"moved {mismatch.expected} junction to {mismatch.actual}"
    return f"{mismatch.ligature}.stances.{mismatch.stance}.outgoing: {kind} from {mismatch.source}.{mismatch.source_stance} under {mismatch.config}; left={mismatch.left}, right=[{' '.join(mismatch.right)}]"


def outgoing_threads(units: int) -> int:
    """How many of the crate's units (one mapping under one configuration) `validate_by_crate` runs at once: one a core this process may run on (`memory_budget.usable_cores`), capped at the unit count, and at least one."""
    return max(1, min(units, memory_budget.usable_cores()))


def validate_by_crate(
    spec: ResolvedSpec,
    rune_raws: Mapping[str, dict],
    *,
    threads: int | None = None,
    answers: kernel_io.OutgoingAnswers | None = None,
    timings: bool = False,
) -> dict:
    """`validate_ligature_outgoing` through the crate: one `ligature-outgoing` process (`kernel_exec.ligature_outgoing`) builds the projections, settles every window and compares them, `threads` units at once (`outgoing_threads` when None), over the mappings (`outgoing_mappings`) and the configurations (`checked_configurations`) the Python check visits. It raises `LigatureOutgoingError` with the message the Python check raises for the same first mismatch, and `settle.SettleError` for a refusal outside `E-UNREACHABLE` with the crate's message and bucket, and returns the same summary. With `answers` the crate reads each window's case result from those canned answers instead of settling it. With `timings`, the crate's `[t]` lines are copied to stderr."""
    mappings = outgoing_mappings(spec, rune_raws)
    configs, overlays = checked_configurations(spec)
    answer = kernel_exec.ligature_outgoing(
        spec,
        mappings,
        configs,
        threads=outgoing_threads(len(mappings) * len(configs)) if threads is None else threads,
        answers=answers,
        timings=timings,
    )
    if answer.refusal is not None:
        bucket, message = answer.refusal
        raise SettleError(message, bucket)
    if answer.mismatch is not None:
        raise LigatureOutgoingError(mismatch_message(answer.mismatch))
    return {
        "mappings": answer.mappings,
        "windows": answer.windows,
        "configurations": configs,
        "overlay_configurations": overlays,
    }
