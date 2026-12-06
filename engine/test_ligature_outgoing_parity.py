"""Scenarios for the parity harness of the ligature outgoing check's port to the crate (`ligature_outgoing_parity`) where the check fails or tolerates a window: each scenario runs the Python check once and the crate's at several widths, and the two must raise the same error or return the same summary. The synthetic scenarios build on `fixtures.synthetic_spec`, as `engine/test_ligature_outgoing_check.py` does; the others edit a copy of the real alphabet in memory, so each failure is one the real rune files could produce."""

from dataclasses import replace

import pytest
import yaml

from engine.pipeline import fixtures, ligature_outgoing_parity, spec_load
from engine.pipeline.ligature_outgoing_check import LigatureOutgoingError
from engine.pipeline.model import (
    Condition,
    FamilyInfo,
    FeatureInfo,
    Policy,
    PolicyRecord,
    ResolvedSpec,
    Rune,
    Stance,
    Surface,
    When,
)
from engine.pipeline.settle import SettleError

WIDTHS = (1, 4, 16)
"""The crate's widths each scenario runs at: one unit at a time, a few, and more than most scenarios have units."""


def _compare(spec: ResolvedSpec, rune_raws: dict) -> dict:
    return ligature_outgoing_parity.compare(spec, rune_raws, widths=WIDTHS)


def _before(family: str, **extra) -> When:
    return When(right=Condition(family=(family,)), **extra)


def _synthetic(
    *, stances=("joined",), require=(), source_refuse=(), local_refuse=(), local_prefer=(), features=()
) -> tuple[ResolvedSpec, dict]:
    """The synthetic scenario: A, B and C as `fixtures.synthetic_spec` gives them, B's refusals `source_refuse`, and the ligature AB of A and B whose `stances` exit at B's baseline and require `require`, each mapped to `B.hook`, with the policy `local_refuse` and `local_prefer`; the registry registers `features` as capability sets."""
    spec = fixtures.synthetic_spec()
    source = spec.runes["B"]
    source = replace(source, policy=replace(source.policy, refuse=tuple(source_refuse)))
    exits = source.stances["hook"].surface.exits
    ligature = Rune(
        "AB",
        sequence=("A", "B"),
        stances={name: Stance(name, name, surface=Surface(exits=exits, require=require)) for name in stances},
        policy=Policy(order=stances, refuse=tuple(local_refuse), prefer=tuple(local_prefer)),
    )
    spec = replace(
        spec,
        runes={**spec.runes, "B": source, "AB": ligature},
        registry=replace(
            spec.registry,
            families={**spec.registry.families, "AB": FamilyInfo(sequence=("A", "B"))},
            features={feature: FeatureInfo("capability") for feature in features},
        ),
    )
    return spec, {"AB": {"stances": {name: {"outgoing": {"stance": "hook"}} for name in stances}}}


def _baseline_refusal(family: str = "C", **extra) -> PolicyRecord:
    stance = extra.pop("stance", None)
    return PolicyRecord("refuse", stance=stance, exit="baseline", when=_before(family, **extra))


def test_a_window_the_expected_projection_cannot_settle_is_skipped():
    """Where the source refuses the baseline exit before C, a ligature stance that requires an exit has no candidate in the expected projection, so the window is skipped and both checks pass; the same stance without the requirement yields there, which both report as a lost yield."""
    refusal = _baseline_refusal()
    spec, raw = _synthetic(require=("exit",), source_refuse=(refusal,))
    summary = _compare(spec, raw)
    assert summary["mappings"] == 1 and summary["windows"] > 0
    spec, raw = _synthetic(source_refuse=(refusal,))
    with pytest.raises(LigatureOutgoingError, match=r"lost outgoing yield.*right=\[C"):
        _compare(spec, raw)


def test_a_window_only_the_ligature_cannot_settle_has_no_junction():
    """Where the ligature itself refuses its required exit before C, it has no candidate there, which both checks count as no junction: a lost baseline junction."""
    spec, raw = _synthetic(require=("exit",), local_refuse=(_baseline_refusal(),))
    with pytest.raises(
        LigatureOutgoingError, match=r"lost baseline junction from B.hook under default; left=edge, right=\[C"
    ):
        _compare(spec, raw)


def test_a_refusal_outside_unreachable_fails_both_checks_alike():
    """Two of the ligature's prefers that demand different outcomes before C are E-AMBIGUOUS, which neither check tolerates: both raise `SettleError` with the engine's message and bucket."""
    prefer = lambda cell, over: PolicyRecord(  # noqa: E731
        "prefer", cell={"exit": cell}, over={"exit": over}, mode="absolute", when=_before("C")
    )
    spec, raw = _synthetic(local_prefer=(prefer("none", "baseline"), prefer("baseline", "none")))
    with pytest.raises(SettleError, match="^E-AMBIGUOUS: ") as error:
        _compare(spec, raw)
    assert error.value.bucket == "E-AMBIGUOUS"


def test_the_first_failure_is_the_same_at_every_width():
    """The first stance loses its join under `ss03` alone and the second under `default` too, so the first failure in the check's order is the first stance's under `ss03`, though the second stance's `default` unit fails as well; the crate reports it at every width."""
    spec, raw = _synthetic(
        stances=("joined", "second"),
        local_refuse=(
            _baseline_refusal(stance="joined", feature="ss03"),
            _baseline_refusal(stance="second"),
        ),
        features=("ss03",),
    )
    with pytest.raises(
        LigatureOutgoingError, match=r"^AB.stances.joined.outgoing: lost baseline junction .* under ss03;"
    ):
        _compare(spec, raw)


@pytest.fixture(scope="module")
def alphabet() -> tuple[ResolvedSpec, dict]:
    """The real alphabet and its rune files, as `run_build.run_ligature_outgoing` reads them."""
    spec = spec_load.load_default_spec()
    raws = {
        path.stem: yaml.safe_load(path.read_text())
        for path in sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml"))
    }
    return spec, raws


def _with_stance(spec: ResolvedSpec, rune: str, name: str, **surface) -> ResolvedSpec:
    held = spec.runes[rune]
    stance = held.stances[name]
    stance = replace(stance, surface=replace(stance.surface, **surface))
    return replace(spec, runes={**spec.runes, rune: replace(held, stances={**held.stances, name: stance})})


def _with_records(spec: ResolvedSpec, rune: str, **records) -> ResolvedSpec:
    held = spec.runes[rune]
    policy = replace(
        held.policy, **{kind: (*getattr(held.policy, kind), *added) for kind, added in records.items()}
    )
    return replace(spec, runes={**spec.runes, rune: replace(held, policy=policy)})


def _yield(family: str, **extra) -> PolicyRecord:
    return PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=_before(family),
        **extra,
    )


def test_the_real_alphabet_losing_a_junction_in_its_third_mapping(alphabet):
    """·Day·Utter's `full` stance without its exit row loses the x-height junction its source ·Utter makes, in the third mapping, after both ·Day·Eat stances have passed every configuration."""
    spec, raws = alphabet
    spec = _with_stance(spec, "qsDay_qsUtter", "full", exits={})
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsUtter.stances.full.outgoing: lost x-height junction from qsUtter.mono under default; left=edge, right=\[qsAwe qsAh edge edge\]$",
    ):
        _compare(spec, raws)


def test_the_real_alphabet_losing_a_yield(alphabet):
    """A yield before ·May that ·Eat gains, and ·Day·Eat does not, is a lost outgoing yield in the first mapping."""
    spec, raws = alphabet
    spec = _with_records(spec, "qsEat", prefer=(_yield("qsMay"),))
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsEat.stances.full.outgoing: lost outgoing yield from qsEat.sole under default; left=edge, right=\[qsMay qsAh edge edge\]$",
    ):
        _compare(spec, raws)


def test_the_real_alphabet_moving_a_junction(alphabet):
    """·Day·Eat's `full` stance given an x-height exit row beside its baseline one, and a prefer of it before ·Roe, which enters at both heights, moves the baseline junction its source makes to the x-height."""
    spec, raws = alphabet
    stance = spec.runes["qsDay_qsEat"].stances["full"]
    higher = replace(stance.surface.exits["baseline"], height="x-height", scope=())
    spec = _with_stance(spec, "qsDay_qsEat", "full", exits={**stance.surface.exits, "x-height": higher})
    prefer = PolicyRecord(
        "prefer",
        stance="full",
        cell={"exit": "x-height"},
        over={"exit": "baseline"},
        mode="absolute",
        when=_before("qsRoe"),
    )
    spec = _with_records(spec, "qsDay_qsEat", prefer=(prefer,))
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsEat.stances.full.outgoing: moved baseline junction to x-height from qsEat.sole under default; left=edge, right=\[qsRoe qsAwe edge edge\]$",
    ):
        _compare(spec, raws)


def test_the_real_alphabet_failing_first_under_a_later_configuration(alphabet):
    """·Day·Utter's `full` stance refuses its x-height exit before ·No under `ss03` alone and its `half` stance always, so the first failure in the check's order is the `full` stance's under `ss03`, though the `half` stance's `default` unit fails too; every width reports it."""
    spec, raws = alphabet
    spec = _with_records(
        spec,
        "qsDay_qsUtter",
        refuse=(
            PolicyRecord("refuse", stance="full", exit="x-height", when=_before("qsNo", feature="ss03")),
            PolicyRecord("refuse", stance="half", exit="x-height", when=_before("qsNo")),
        ),
    )
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsUtter.stances.full.outgoing: lost x-height junction from qsUtter.mono under ss03; left=edge, right=\[qsNo qsAh edge edge\]$",
    ):
        _compare(spec, raws)


def test_the_real_alphabet_refusing_a_window(alphabet):
    """Two prefers of ·Day·Eat's `half` stance that demand different outcomes before ·May are E-AMBIGUOUS in the second mapping, which both checks raise alike."""
    spec, raws = alphabet
    prefers = tuple(
        PolicyRecord(
            "prefer",
            stance="half",
            cell={"exit": cell},
            over={"exit": over},
            mode="absolute",
            when=_before("qsMay"),
        )
        for cell, over in (("none", "baseline"), ("baseline", "none"))
    )
    spec = _with_records(spec, "qsDay_qsEat", prefer=prefers)
    with pytest.raises(SettleError, match="^E-AMBIGUOUS: ") as error:
        _compare(spec, raws)
    assert error.value.bucket == "E-AMBIGUOUS"


def test_the_real_alphabet_skipping_what_the_expected_projection_cannot_settle(alphabet):
    """·Eat refusing its baseline exit before ·May leaves the three stances it is the source of no candidate there once each requires an exit, so both checks skip those windows: the first failure is the third mapping's, where ·Day·Utter's `full` stance has lost its exit row. Without the requirement, the first mapping fails on the yield instead."""
    spec, raws = alphabet
    spec = _with_records(spec, "qsEat", refuse=(_baseline_refusal("qsMay"),))
    required = spec
    for rune, stance in (("qsDay_qsEat", "full"), ("qsDay_qsEat", "half"), ("qsSee_qsEat", "sole")):
        required = _with_stance(required, rune, stance, require=("exit",))
    required = _with_stance(required, "qsDay_qsUtter", "full", exits={})
    with pytest.raises(
        LigatureOutgoingError, match=r"^qsDay_qsUtter.stances.full.outgoing: lost x-height junction"
    ):
        _compare(required, raws)
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsEat.stances.full.outgoing: lost outgoing yield from qsEat.sole under default; left=edge, right=\[qsMay",
    ):
        _compare(spec, raws)


def test_the_real_alphabet_with_a_window_only_the_ligature_cannot_settle(alphabet):
    """·Day·Eat's `full` stance requiring an exit and refusing its baseline exit before ·May has no candidate there, which both checks count as no junction: a lost baseline junction."""
    spec, raws = alphabet
    spec = _with_stance(spec, "qsDay_qsEat", "full", require=("exit",))
    spec = _with_records(spec, "qsDay_qsEat", refuse=(_baseline_refusal("qsMay", stance="full"),))
    with pytest.raises(
        LigatureOutgoingError,
        match=r"^qsDay_qsEat.stances.full.outgoing: lost baseline junction from qsEat.sole under default; left=edge, right=\[qsMay qsAh edge edge\]$",
    ):
        _compare(spec, raws)


@pytest.mark.slow
def test_the_real_alphabet_checks_the_same_both_ways(alphabet):
    """The real alphabet passes both checks with the same summary, windows and projections, at one thread and at one a core."""
    spec, raws = alphabet
    summary = ligature_outgoing_parity.compare(spec, raws, widths=(1, None))
    assert summary["mappings"] > 0 and summary["windows"] > 0
