"""Tests for `ligature_outgoing_check`, which fails the build when a ligature stance loses a join its trailing component's source stance makes, moves that join to another height, or joins where the source stance yields. They run on a synthetic spec, and each check also runs in the crate (`ligature_outgoing_parity`), which must agree."""

import json
import sys
from dataclasses import replace

import pytest

from engine.pipeline import fixtures, kernel_exec, ligature_outgoing_parity
from engine.pipeline.ligature_outgoing_check import (
    LigatureOutgoingError,
    _projection_pair,
    _right_windows,
    validate_ligature_outgoing,
)
from engine.pipeline.model import (
    Condition,
    FamilyInfo,
    FeatureInfo,
    Policy,
    PolicyRecord,
    Rune,
    Stance,
    Surface,
    SurfaceRow,
    When,
)
from engine.pipeline.settle import EDGE, RightToken, SettleError


@pytest.fixture(autouse=True, scope="module")
def _outgoing_parity():
    """Run every check this module runs in the crate too and hold the two equal (`ligature_outgoing_parity.checking`), so a scenario also fails where the crate's check disagrees with Python's. Where a test puts a stand-in for the kernel process, the crate reads the stand-in's answers."""
    with ligature_outgoing_parity.checking(sys.modules[__name__]):
        yield


def _scenario(
    *,
    outgoing=None,
    source_refuse=(),
    source_prefer=(),
    local_refuse=(),
    local_prefer=(),
    missing=False,
    stances=("joined",),
    source_exits=None,
):
    spec = fixtures.synthetic_spec()
    source = spec.runes["B"]
    source = replace(source, policy=replace(source.policy, refuse=source_refuse, prefer=source_prefer))
    if source_exits is not None:
        hook = source.stances["hook"]
        source = replace(
            source, stances={"hook": replace(hook, surface=replace(hook.surface, exits=source_exits))}
        )
    exits = {} if missing else source.stances["hook"].surface.exits
    ligature = Rune(
        "AB",
        sequence=("A", "B"),
        stances={name: Stance(name, name, surface=Surface(exits=exits)) for name in stances},
        policy=Policy(order=stances, refuse=local_refuse, prefer=local_prefer),
    )
    spec = replace(
        spec,
        runes={**spec.runes, "B": source, "AB": ligature},
        registry=replace(
            spec.registry, families={**spec.registry.families, "AB": FamilyInfo(sequence=("A", "B"))}
        ),
    )
    declaration = {"stance": "hook"} if outgoing is None else outgoing
    return spec, {"AB": {"stances": {name: {"outgoing": declaration} for name in stances}}}


def _with_two_height_follower(spec):
    follower = Rune(
        "D",
        codepoint=0xE004,
        ductus={"base": "synthetic"},
        stances={
            "base": Stance(
                "base",
                "base",
                surface=Surface(
                    entries={"baseline": SurfaceRow("baseline", x=0), "x-height": SurfaceRow("x-height", x=0)}
                ),
            )
        },
        policy=Policy(order=("base",)),
    )
    return replace(
        spec,
        runes={**spec.runes, "D": follower},
        registry=replace(
            spec.registry, families={**spec.registry.families, "D": FamilyInfo(codepoint=0xE004)}
        ),
    )


def _refusal(**when):
    return PolicyRecord("refuse", exit="baseline", when=When(right=Condition(family=("C",)), **when))


def test_mapped_outgoing_contract_covers_boundaries_and_the_isolated_overlay():
    spec, raw = _scenario()
    spec = replace(
        spec, registry=replace(spec.registry, features={"ss10": FeatureInfo("taste", overlay="isolated")})
    )
    summary = validate_ligature_outgoing(spec, raw)
    assert summary["mappings"] == 1
    assert summary["configurations"] == ["default"]
    assert summary["overlay_configurations"] == ["ss10"]
    assert summary["windows"] == (len(spec.runes) + 4) ** 2 * 4


def test_unformed_component_internal_left_refusal_cannot_hide_a_lost_join():
    internal = _refusal(left=Condition(family=("A",)))
    spec, raw = _scenario(source_refuse=(internal,), local_refuse=(_refusal(),))
    assert kernel_exec.guard_sweep(spec)[("AB", RightToken("letter", "C"), EDGE)] is False
    with pytest.raises(
        LigatureOutgoingError, match=r"AB.stances.joined.outgoing: lost baseline.*B.hook.*right=\[C"
    ):
        validate_ligature_outgoing(spec, raw)


def test_guard_yielding_does_not_excuse_a_missing_mapped_exit():
    spec, raw = _scenario(missing=True)
    assert kernel_exec.guard_sweep(spec)[("AB", RightToken("letter", "C"), EDGE)] is True
    with pytest.raises(LigatureOutgoingError, match="lost baseline"):
        validate_ligature_outgoing(spec, raw)


def test_explicit_surface_exception_accepts_an_intentionally_absent_exit():
    spec, raw = _scenario(
        missing=True,
        outgoing={
            "stance": "hook",
            "exceptions": {"surface.exits.baseline": "The composite does not carry this stroke."},
        },
    )
    assert validate_ligature_outgoing(spec, raw)["mappings"] == 1


def test_blanket_outgoing_exception_skips_the_mapping():
    spec, raw = _scenario(missing=True, outgoing={"exception": "The trailing component is redrawn."})
    assert validate_ligature_outgoing(spec, raw)["mappings"] == 0


def test_lost_join_is_checked_under_capability_features():
    spec, raw = _scenario(local_refuse=(_refusal(feature="ss03"),))
    spec = replace(spec, registry=replace(spec.registry, features={"ss03": FeatureInfo("capability")}))
    with pytest.raises(LigatureOutgoingError, match="under ss03"):
        validate_ligature_outgoing(spec, raw)


def test_matching_source_yield_is_preserved():
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=("C",))),
    )
    spec, raw = _scenario(source_prefer=(preference,), local_prefer=(replace(preference, stance="joined"),))
    assert validate_ligature_outgoing(spec, raw)["windows"] > 0


def test_lost_source_yield_is_reported_when_the_ligature_joins():
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=("C",))),
    )
    spec, raw = _scenario(source_prefer=(preference,))
    with pytest.raises(LigatureOutgoingError, match=r"lost outgoing yield.*right=\[C"):
        validate_ligature_outgoing(spec, raw)


def test_deeper_authored_chain_is_in_the_probe_domain():
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(
            right=Condition(family=("C",), then=Condition(family=("A",), then=Condition(family=("C",))))
        ),
    )
    spec, raw = _scenario(local_prefer=(preference,))
    with pytest.raises(LigatureOutgoingError, match=r"right=\[C A C edge\]"):
        validate_ligature_outgoing(spec, raw)


def test_a_boundary_sensitive_local_refusal_is_reported_at_that_boundary():
    spec, raw = _scenario(local_refuse=(_refusal(left=Condition(is_token="zwnj")),))
    with pytest.raises(LigatureOutgoingError, match="left=zwnj"):
        validate_ligature_outgoing(spec, raw)


def test_explicit_policy_replacement_preserves_the_local_yield():
    source = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=("A",))),
    )
    local = replace(source, when=When(right=Condition(family=("C",))))
    declaration = {
        "stance": "hook",
        "exceptions": {"policy.prefer[0]": "The ligature yields before another follower."},
        "replacements": {"policy.prefer[0]": "policy.prefer[0]"},
    }
    spec, raw = _scenario(source_prefer=(source,), local_prefer=(local,), outgoing=declaration)
    assert validate_ligature_outgoing(spec, raw)["mappings"] == 1


def test_replacement_local_groups_are_distinct_from_inherited_source_groups():
    condition = When(right=Condition(klass=("followers",)))
    preference = PolicyRecord(
        "prefer", cell={"exit": "none"}, over={"exit": "baseline"}, mode="absolute", when=condition
    )
    refusal = PolicyRecord("refuse", exit="baseline", when=condition)
    declaration = {
        "stance": "hook",
        "exceptions": {"policy.prefer[0]": "The ligature yields to its local follower group."},
        "replacements": {"policy.prefer[0]": "policy.prefer[0]"},
    }
    inherited_refusal = replace(refusal, stance="joined", when=When(right=Condition(klass=("B.followers",))))
    spec, raw = _scenario(
        source_refuse=(refusal,),
        source_prefer=(preference,),
        local_refuse=(inherited_refusal,),
        local_prefer=(preference,),
        outgoing=declaration,
    )
    source = spec.runes["B"]
    source = replace(source, policy=replace(source.policy, groups={"followers": frozenset({"A"})}))
    ligature = spec.runes["AB"]
    ligature = replace(
        ligature,
        policy=replace(
            ligature.policy, groups={"followers": frozenset({"C"}), "B.followers": frozenset({"A"})}
        ),
    )
    spec = replace(spec, runes={**spec.runes, "B": source, "AB": ligature})
    _actual, expected = _projection_pair(spec, ligature, ligature.stances["joined"], declaration)
    assert expected.runes["AB"].policy.groups["followers"] == {"C"}
    assert expected.runes["AB"].policy.groups["B.followers"] == {"A"}
    assert validate_ligature_outgoing(spec, raw)["mappings"] == 1


def test_follower_policy_chains_are_shifted_into_the_probe_window():
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        when=When(
            right=Condition(family=("A",), then=Condition(family=("C",), then=Condition(family=("B",))))
        ),
    )
    spec, _raw = _scenario(source_prefer=(preference,))
    windows = set(_right_windows(spec))
    letter = lambda name: RightToken("letter", name)
    assert (letter("B"), letter("A"), letter("C"), EDGE) in windows
    assert (letter("B"), letter("A"), letter("C"), letter("B")) in windows


def _refusing_kernel(monkeypatch, bucket):
    refusal = json.dumps({"raise": bucket, "message": "Synthetic ranking fault"}, separators=(",", ":"))

    class Finished:
        returncode = 0
        stderr = b""

        def __init__(self, stdin: bytes):
            case_lines = stdin.decode().splitlines()
            self.stdout = "".join(f"{line}\t{refusal}\n" for line in case_lines).encode()

    monkeypatch.setattr(kernel_exec, "_run_kernel", lambda arguments, verb, stdin, **rest: Finished(stdin))


@pytest.mark.parametrize("bucket", ["E-INCOMPARABLE", "E-AMBIGUOUS"])
def test_ranking_errors_cannot_pass_as_missing_capability(monkeypatch, bucket):
    spec, raw = _scenario()
    _refusing_kernel(monkeypatch, bucket)
    with pytest.raises(SettleError) as error:
        validate_ligature_outgoing(spec, raw)
    assert error.value.bucket == bucket


def test_an_unreachable_window_is_tolerated(monkeypatch):
    spec, raw = _scenario()
    _refusing_kernel(monkeypatch, "E-UNREACHABLE")
    assert validate_ligature_outgoing(spec, raw)["windows"] > 0


def test_windows_are_settled_as_settled_records_in_window_batches(monkeypatch):
    calls = []
    original = kernel_exec._settle_cases

    def recording(spec_path, cases, features, modes=None, decode=None, settled_only=False):
        calls.append((len(cases), settled_only))
        return original(spec_path, cases, features, modes, decode, settled_only)

    monkeypatch.setattr(kernel_exec, "_settle_cases", recording)
    monkeypatch.setattr(kernel_exec, "SETTLE_WINDOW_BATCH", 100)
    spec, raw = _scenario()
    windows = validate_ligature_outgoing(spec, raw)["windows"]
    assert all(settled_only for _size, settled_only in calls)
    assert max(size for size, _settled_only in calls) == 100
    assert sum(size for size, _settled_only in calls) == 2 * windows


def test_a_join_that_survives_at_another_height_is_reported_as_moved():
    exits = {
        "baseline": SurfaceRow("baseline", x=1, unjoined="safe"),
        "x-height": SurfaceRow("x-height", x=1, unjoined="safe"),
    }
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "x-height"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=("D",))),
    )
    local_refusal = PolicyRecord("refuse", exit="x-height", when=When(right=Condition(family=("D",))))
    spec, raw = _scenario(
        source_exits=exits,
        source_prefer=(preference,),
        local_prefer=(replace(preference, stance="joined"),),
        local_refuse=(local_refusal,),
    )
    spec = _with_two_height_follower(spec)
    with pytest.raises(LigatureOutgoingError, match=r"moved x-height junction to baseline.*right=\[D"):
        validate_ligature_outgoing(spec, raw)


def test_every_ligature_stance_is_held_to_its_own_inherited_records():
    preference = PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=("C",))),
    )
    both = tuple(replace(preference, stance=name) for name in ("joined", "second"))
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(preference,), local_prefer=both)
    assert validate_ligature_outgoing(spec, raw)["mappings"] == 2
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(preference,), local_prefer=both[:1])
    with pytest.raises(LigatureOutgoingError, match=r"AB.stances.second.outgoing: lost outgoing yield"):
        validate_ligature_outgoing(spec, raw)
