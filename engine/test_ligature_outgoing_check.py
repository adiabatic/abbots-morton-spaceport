"""Tests for the ligature outgoing check (`ams ligature-outgoing`, `engine/build-blood/outgoing.blood`), which fails the build when a ligature stance loses a join its trailing component's source stance makes, moves that join to another height, or joins where the source stance yields. The settling is the kernel's (`engine/kernel-blood/ligature_outgoing.blood`, whose tests cover the projections, the windows and the order of the verdict), and the build package's tests cover the mappings, the configurations, the messages and the run over a stand-in for the kernel. These tests run the real program and its kernel, on synthetic specs and on copies of the real alphabet edited in memory (`check`)."""

import json
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import yaml

from engine.fixtures import kernel_runs, whole_runs
from engine.pipeline import build_exec, fixtures, spec_load
from engine.pipeline.model import (
    Condition,
    FamilyInfo,
    FeatureInfo,
    Policy,
    PolicyRecord,
    Provenance,
    ResolvedSpec,
    Rune,
    Stance,
    Surface,
    SurfaceRow,
    When,
)
from engine.fixtures.settlement import EDGE, RightToken
from engine.tools import ams_program

WIDTHS = (1, 4, 16)
"""The widths `_checked` runs a scenario at: one unit at a time, a few, and more than most scenarios have units."""

OutgoingAnswers = Sequence[Sequence[tuple[Sequence[str] | None, Sequence[str] | None]]]
"""The canned answers of a check (`parse_outgoing_answers` in `engine/kernel-blood/outgoing_request.blood`): for each mapping and each configuration, the case results of the windows in the check's order under the actual projection and under the expected one, each list None where it answers nothing. A case result is a settled record as seven tab-separated fields (rune, stance, entry, exit, comma-joined adjustments, junction, extension, with an empty field for a missing height) or a refusal object `{"raise": bucket, "message": text}`."""


class LigatureOutgoingError(ValueError):
    """What the check answers of the first window whose junctions differ."""


class SettleError(ValueError):
    """What the check answers of the first window the engine refuses with anything but `E-UNREACHABLE`."""

    def __init__(self, message: str, bucket: str):
        super().__init__(message)
        self.bucket = bucket


@dataclass(frozen=True)
class Checked:
    """What a check that passed counted, and the configurations it visited and left out under the isolated overlay."""

    mappings: int
    windows: int
    configurations: tuple[str, ...]
    overlay_configurations: tuple[str, ...]


def check(
    spec: ResolvedSpec,
    runes: dict | Path,
    *,
    threads: int | None = None,
    answers: OutgoingAnswers | None = None,
) -> Checked:
    """Run the check over `spec` and the rune files `runes`, a directory of them or each one's document by its rune's name, at `threads` units at once, and return what it counted or raise what it found. With `answers` the kernel reads each window's result from those instead of settling it."""
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        if isinstance(runes, dict):
            for name, document in runes.items():
                (directory / f"{name}.yaml").write_text(yaml.safe_dump(document, sort_keys=False))
        request = whole_runs.outgoing_request(
            spec, directory if isinstance(runes, dict) else runes, threads=threads
        )
        path = directory / "request.json"
        path.write_text(json.dumps(request))
        arguments = ["ligature-outgoing", str(path)]
        if answers is not None:
            canned = directory / "answers.json"
            canned.write_text(json.dumps({"format": "ams-outgoing-answers/1", "answers": answers}))
            arguments.append(f"--settle-answers={canned}")
        lines: list[str] = []
        ran = build_exec.follow(arguments, say=lines.append, timeout=900, grace=60)
    assert (ran.status, ran.message, lines) == (0, "", [])
    answer = json.loads(ran.stdout)
    refused = answer["refused"]
    if refused is None:
        return Checked(
            answer["mappings"],
            answer["windows"],
            tuple(answer["configurations"]),
            tuple(answer["overlay_configurations"]),
        )
    if refused["class"] == "SettleError":
        raise SettleError(refused["message"], refused["bucket"])
    assert (refused["class"], refused["bucket"]) == ("LigatureOutgoingError", None)
    raise LigatureOutgoingError(refused["message"])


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
    require=(),
    features=None,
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
        stances={name: Stance(name, name, surface=Surface(exits=exits, require=require)) for name in stances},
        policy=Policy(order=stances, refuse=local_refuse, prefer=local_prefer),
    )
    registry = replace(
        spec.registry, families={**spec.registry.families, "AB": FamilyInfo(sequence=("A", "B"))}
    )
    if features is not None:
        registry = replace(registry, features=features)
    spec = replace(spec, runes={**spec.runes, "B": source, "AB": ligature}, registry=registry)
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
    stance = when.pop("stance", None)
    family = when.pop("family", "C")
    return PolicyRecord(
        "refuse", stance=stance, exit="baseline", when=When(right=Condition(family=(family,)), **when)
    )


def _yield(family, **extra):
    return PolicyRecord(
        "prefer",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=When(right=Condition(family=(family,))),
        **extra,
    )


def _conflicting(family: str, file: str, **extra) -> tuple[PolicyRecord, PolicyRecord]:
    """Two absolute prefers before `family` that demand different outcomes, no exit over the baseline exit and the baseline exit over none, which the engine refuses as E-AMBIGUOUS; each carries the provenance the spec loader gives the first and second prefer of the rune file `file`."""

    def prefer(position: int, cell: str, over: str) -> PolicyRecord:
        return PolicyRecord(
            "prefer",
            cell={"exit": cell},
            over={"exit": over},
            mode="absolute",
            when=When(right=Condition(family=(family,))),
            provenance=Provenance(file, f"policy.prefer[{position}]"),
            **extra,
        )

    return prefer(0, "none", "baseline"), prefer(1, "baseline", "none")


def _checked(spec: ResolvedSpec, runes: dict | Path) -> Checked:
    """Run the check at each of `WIDTHS`, require the same outcome at each (the counts, or an exception of one type, message and bucket), and return or raise it."""
    outcomes: list[Checked | BaseException] = []
    for threads in WIDTHS:
        try:
            outcomes.append(check(spec, runes, threads=threads))
        except (LigatureOutgoingError, SettleError) as error:
            outcomes.append(error)

    def key(outcome):
        if isinstance(outcome, Checked):
            return outcome
        return (type(outcome), str(outcome), getattr(outcome, "bucket", None))

    assert len({repr(key(outcome)) for outcome in outcomes}) == 1, outcomes
    if isinstance(outcomes[0], BaseException):
        raise outcomes[0]
    return outcomes[0]


def _windows(spec: ResolvedSpec) -> int:
    """How many windows one mapping settles under one configuration and one projection when no record of the spec has a right `then:` chain: every pair of the runes and the four boundaries, after each of the four boundaries."""
    return (len(spec.runes) + 4) ** 2 * 4


def test_mapped_outgoing_contract_covers_boundaries_and_the_isolated_overlay():
    spec, raw = _scenario(features={"ss10": FeatureInfo("taste", overlay="isolated")})
    summary = check(spec, raw)
    assert summary.mappings == 1
    assert summary.configurations == ("default",)
    assert summary.overlay_configurations == ("ss10",)
    assert summary.windows == _windows(spec)


def test_unformed_component_internal_left_refusal_cannot_hide_a_lost_join():
    internal = _refusal(left=Condition(family=("A",)))
    spec, raw = _scenario(source_refuse=(internal,), local_refuse=(_refusal(),))
    assert kernel_runs.guard_sweep(spec)[("AB", RightToken("letter", "C"), EDGE)] is False
    with pytest.raises(
        LigatureOutgoingError, match=r"AB.stances.joined.outgoing: lost baseline.*B.hook.*right=\[C"
    ):
        check(spec, raw)


def test_guard_yielding_does_not_excuse_a_missing_mapped_exit():
    spec, raw = _scenario(missing=True)
    assert kernel_runs.guard_sweep(spec)[("AB", RightToken("letter", "C"), EDGE)] is True
    with pytest.raises(LigatureOutgoingError, match="lost baseline"):
        check(spec, raw)


def test_explicit_surface_exception_accepts_an_intentionally_absent_exit():
    spec, raw = _scenario(
        missing=True,
        outgoing={
            "stance": "hook",
            "exceptions": {"surface.exits.baseline": "The composite does not carry this stroke."},
        },
    )
    assert check(spec, raw).mappings == 1


def test_blanket_outgoing_exception_skips_the_mapping():
    spec, raw = _scenario(missing=True, outgoing={"exception": "The trailing component is redrawn."})
    summary = check(spec, raw)
    assert (summary.mappings, summary.windows) == (0, 0)


def test_lost_join_is_checked_under_capability_features():
    spec, raw = _scenario(
        local_refuse=(_refusal(feature="ss03"),), features={"ss03": FeatureInfo("capability")}
    )
    with pytest.raises(LigatureOutgoingError, match="under ss03"):
        check(spec, raw)


def test_matching_source_yield_is_preserved():
    spec, raw = _scenario(source_prefer=(_yield("C"),), local_prefer=(_yield("C", stance="joined"),))
    assert check(spec, raw).windows == _windows(spec)


def test_lost_source_yield_is_reported_when_the_ligature_joins():
    spec, raw = _scenario(source_prefer=(_yield("C"),))
    with pytest.raises(LigatureOutgoingError, match=r"lost outgoing yield.*right=\[C"):
        check(spec, raw)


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
        check(spec, raw)


def test_a_boundary_sensitive_local_refusal_is_reported_at_that_boundary():
    spec, raw = _scenario(local_refuse=(_refusal(left=Condition(is_token="zwnj")),))
    with pytest.raises(LigatureOutgoingError, match="left=zwnj"):
        check(spec, raw)


def test_explicit_policy_replacement_preserves_the_local_yield():
    source = replace(_yield("A"), id="source-rule")
    local = replace(_yield("C"), id="local-rule")
    declaration = {
        "stance": "hook",
        "exceptions": {"policy.prefer.source-rule": "The ligature yields before another follower."},
        "replacements": {"policy.prefer.source-rule": "policy.prefer.local-rule"},
    }
    spec, raw = _scenario(source_prefer=(source,), local_prefer=(local,), outgoing=declaration)
    assert check(spec, raw).mappings == 1
    spec, raw = _scenario(source_prefer=(source,), local_prefer=(local,))
    with pytest.raises(LigatureOutgoingError, match=r"lost baseline junction.*right=\[C"):
        check(spec, raw)


def test_replacement_local_groups_are_distinct_from_inherited_source_groups():
    condition = When(right=Condition(klass=("followers",)))
    preference = PolicyRecord(
        "prefer",
        id="yields-to-followers",
        cell={"exit": "none"},
        over={"exit": "baseline"},
        mode="absolute",
        when=condition,
    )
    refusal = PolicyRecord("refuse", exit="baseline", when=condition)
    declaration = {
        "stance": "hook",
        "exceptions": {
            "policy.prefer.yields-to-followers": "The ligature yields to its local follower group."
        },
        "replacements": {"policy.prefer.yields-to-followers": "policy.prefer.yields-to-followers"},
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
    assert check(spec, raw).mappings == 1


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
        check(spec, raw)


def test_every_ligature_stance_is_held_to_its_own_inherited_records():
    both = tuple(_yield("C", stance=name) for name in ("joined", "second"))
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(_yield("C"),), local_prefer=both)
    assert check(spec, raw).mappings == 2
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(_yield("C"),), local_prefer=both[:1])
    with pytest.raises(LigatureOutgoingError, match=r"AB.stances.second.outgoing: lost outgoing yield"):
        check(spec, raw)


def _canned(spec: ResolvedSpec, result: str) -> list:
    """Canned answers for `_scenario`'s one mapping under `default` that answer every window under both projections with `result`."""
    every = [result] * _windows(spec)
    return [[(every, every)]]


@pytest.mark.parametrize("bucket", ["E-INCOMPARABLE", "E-AMBIGUOUS"])
def test_ranking_errors_cannot_pass_as_missing_capability(bucket):
    """A stand-in settler that refuses every window with a ranking error makes the check raise `SettleError` with that bucket, and with a message that names the first window, after the edge, refused as authored, ahead of the settler's message."""
    spec, raw = _scenario()
    refusal = f'{{"raise":"{bucket}","message":"Synthetic ranking fault"}}'
    with pytest.raises(SettleError) as error:
        check(spec, raw, answers=_canned(spec, refusal))
    assert (
        str(error.value)
        == "AB.stances.joined.outgoing: refused as authored under default; left=edge, right=[A A edge edge]: Synthetic ranking fault"
    )
    assert error.value.bucket == bucket


def test_an_unreachable_window_is_tolerated():
    """A stand-in settler that refuses every window as unreachable leaves nothing to compare, and the check passes over every window."""
    spec, raw = _scenario()
    refusal = '{"raise":"E-UNREACHABLE","message":"Nothing to settle into"}'
    summary = check(spec, raw, answers=_canned(spec, refusal))
    assert summary.windows == _windows(spec)


def test_a_window_the_expected_projection_cannot_settle_is_skipped():
    """Where the source refuses the baseline exit before C, a ligature stance that requires an exit has no candidate in the expected projection, so the window is skipped and the check passes; the same stance without the requirement yields there, which the check reports as a lost yield."""
    spec, raw = _scenario(require=("exit",), source_refuse=(_refusal(),))
    assert _checked(spec, raw).mappings == 1
    spec, raw = _scenario(source_refuse=(_refusal(),))
    with pytest.raises(LigatureOutgoingError, match=r"lost outgoing yield.*right=\[C"):
        _checked(spec, raw)


def test_a_window_only_the_ligature_cannot_settle_has_no_junction():
    """Where the ligature itself refuses its required exit before C, it has no candidate there, which the check counts as no junction: a lost baseline junction."""
    spec, raw = _scenario(require=("exit",), local_refuse=(_refusal(),))
    with pytest.raises(
        LigatureOutgoingError, match=r"lost baseline junction from B.hook under default; left=edge, right=\[C"
    ):
        _checked(spec, raw)


def test_a_refusal_outside_unreachable_fails_the_check():
    """Two of the ligature's prefers that demand different outcomes before C are E-AMBIGUOUS in the engine, which the check does not tolerate: it raises `SettleError` with the engine's bucket, and with a message that names the stance, the ligature as authored, the configuration and the first window that starts with C, ahead of the engine's message, which names the two records in the ligature's file."""
    spec, raw = _scenario(local_prefer=_conflicting("C", "AB.yaml"))
    with pytest.raises(SettleError) as error:
        _checked(spec, raw)
    assert (
        str(error.value)
        == "AB.stances.joined.outgoing: refused as authored under default; left=edge, right=[C A edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: AB.yaml:policy.prefer[0] vs AB.yaml:policy.prefer[1]; example window: AB C A; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
    )
    assert error.value.bucket == "E-AMBIGUOUS"


def test_a_refusal_with_the_sources_stroke_names_that_settlement():
    """Two prefers of the source B that demand different outcomes before C project onto the ligature stance, where they are E-AMBIGUOUS, while the ligature as authored has neither: the check raises `SettleError` naming the settlement with B.hook's outgoing stroke, and the engine's message names the two records in the source's file."""
    spec, raw = _scenario(source_prefer=_conflicting("C", "B.yaml"))
    with pytest.raises(SettleError) as error:
        _checked(spec, raw)
    assert (
        str(error.value)
        == "AB.stances.joined.outgoing: refused with B.hook's outgoing stroke under default; left=edge, right=[C A edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: B.yaml:policy.prefer[0] vs B.yaml:policy.prefer[1]; example window: AB C A; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
    )
    assert error.value.bucket == "E-AMBIGUOUS"


def test_the_first_failure_is_the_same_at_every_width():
    """The first stance loses its join under `ss03` alone and the second under `default` too, so the first failure in the check's order is the first stance's under `ss03`, though the second stance's `default` unit fails as well."""
    spec, raw = _scenario(
        stances=("joined", "second"),
        local_refuse=(_refusal(stance="joined", feature="ss03"), _refusal(stance="second")),
        features={"ss03": FeatureInfo("capability")},
    )
    with pytest.raises(
        LigatureOutgoingError, match=r"^AB.stances.joined.outgoing: lost baseline junction .* under ss03;"
    ):
        _checked(spec, raw)


@pytest.fixture(scope="module")
def alphabet() -> tuple[ResolvedSpec, Path]:
    """The real alphabet and its rune files, as a build checks them."""
    return spec_load.load_default_spec(), spec_load.DEFAULT_RUNES_DIR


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


def _before(family: str, **extra) -> When:
    return When(right=Condition(family=(family,)), **extra)


class TestTheRealAlphabet:
    """The check over the real alphabet and over copies of it edited in memory, so each failure is one the real rune files could produce. The real alphabet passes once, at the width a build runs it at, the cores; each edited copy fails at every width of `WIDTHS`."""

    def test_the_real_alphabet_passes(self, alphabet):
        spec, raws = alphabet
        summary = check(spec, raws)
        assert summary.mappings > 0
        assert summary.windows > 0 and "ss10" in summary.overlay_configurations

    def test_losing_a_junction_in_the_third_mapping(self, alphabet):
        """·Day·Utter's `full` stance without its exit row loses the x-height junction its source ·Utter makes, in the third mapping, after both ·Day·Eat stances have passed every configuration."""
        spec, raws = alphabet
        spec = _with_stance(spec, "qsDay_qsUtter", "full", exits={})
        with pytest.raises(
            LigatureOutgoingError,
            match=r"^qsDay_qsUtter.stances.full.outgoing: lost x-height junction from qsUtter.mono under default; left=edge, right=\[qsAwe qsAh edge edge\]$",
        ):
            _checked(spec, raws)

    def test_losing_a_yield(self, alphabet):
        """A yield before ·May that ·Eat gains, and ·Day·Eat does not, is a lost outgoing yield in the first mapping."""
        spec, raws = alphabet
        spec = _with_records(spec, "qsEat", prefer=(_yield("qsMay"),))
        with pytest.raises(
            LigatureOutgoingError,
            match=r"^qsDay_qsEat.stances.full.outgoing: lost outgoing yield from qsEat.sole under default; left=edge, right=\[qsMay qsAh edge edge\]$",
        ):
            _checked(spec, raws)

    def test_moving_a_junction(self, alphabet):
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
            _checked(spec, raws)

    def test_failing_first_under_a_later_configuration(self, alphabet):
        """·Day·Utter's `full` stance refuses its x-height exit before ·No under `ss03` alone and its `half` stance always, so the first failure in the check's order is the `full` stance's under `ss03`, though the `half` stance's `default` unit fails too."""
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
            _checked(spec, raws)

    def test_refusing_a_window(self, alphabet):
        """Two prefers of ·Day·Eat's `half` stance that demand different outcomes before ·May are E-AMBIGUOUS in the second mapping, as authored. Each carries the provenance the spec loader gives the first and second prefer of ·Day·Eat's rune file, which authors none, so the engine's part of the message names them there."""
        spec, raws = alphabet
        prefers = _conflicting("qsMay", "glyph_data/runes/qsDay_qsEat.yaml", stance="half")
        spec = _with_records(spec, "qsDay_qsEat", prefer=prefers)
        with pytest.raises(SettleError) as error:
            _checked(spec, raws)
        assert (
            str(error.value)
            == "qsDay_qsEat.stances.half.outgoing: refused as authored under default; left=edge, right=[qsMay qsAh edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: glyph_data/runes/qsDay_qsEat.yaml:policy.prefer[0] vs glyph_data/runes/qsDay_qsEat.yaml:policy.prefer[1]; example window: qsDay_qsEat qsMay qsAh; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
        )
        assert error.value.bucket == "E-AMBIGUOUS"

    def test_refusing_a_window_with_the_sources_stroke(self, alphabet):
        """Two prefers that ·Eat gains, and ·Day·Eat does not, that demand different outcomes before ·May are E-AMBIGUOUS in the first mapping once ·Day·Eat carries ·Eat's outgoing stroke, and the engine's part of the message names them in ·Eat's rune file, which authors no prefer, rather than ·Day·Eat's."""
        spec, raws = alphabet
        spec = _with_records(spec, "qsEat", prefer=_conflicting("qsMay", "glyph_data/runes/qsEat.yaml"))
        with pytest.raises(SettleError) as error:
            _checked(spec, raws)
        assert (
            str(error.value)
            == "qsDay_qsEat.stances.full.outgoing: refused with qsEat.sole's outgoing stroke under default; left=edge, right=[qsMay qsAh edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: glyph_data/runes/qsEat.yaml:policy.prefer[0] vs glyph_data/runes/qsEat.yaml:policy.prefer[1]; example window: qsDay_qsEat qsMay qsAh; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
        )
        assert error.value.bucket == "E-AMBIGUOUS"

    def test_skipping_what_the_expected_projection_cannot_settle(self, alphabet):
        """·Eat refusing its baseline exit before ·May leaves the three stances it is the source of no candidate there once each requires an exit, so the check skips those windows: the first failure is the third mapping's, where ·Day·Utter's `full` stance has lost its exit row. Without the requirement, the first mapping fails on the yield instead."""
        spec, raws = alphabet
        spec = _with_records(spec, "qsEat", refuse=(_refusal(family="qsMay"),))
        required = spec
        for rune, stance in (("qsDay_qsEat", "full"), ("qsDay_qsEat", "half"), ("qsSee_qsEat", "sole")):
            required = _with_stance(required, rune, stance, require=("exit",))
        required = _with_stance(required, "qsDay_qsUtter", "full", exits={})
        with pytest.raises(
            LigatureOutgoingError, match=r"^qsDay_qsUtter.stances.full.outgoing: lost x-height junction"
        ):
            _checked(required, raws)
        with pytest.raises(
            LigatureOutgoingError,
            match=r"^qsDay_qsEat.stances.full.outgoing: lost outgoing yield from qsEat.sole under default; left=edge, right=\[qsMay",
        ):
            _checked(spec, raws)

    def test_a_window_only_the_ligature_cannot_settle(self, alphabet):
        """·Day·Eat's `full` stance requiring an exit and refusing its baseline exit before ·May has no candidate there, which the check counts as no junction: a lost baseline junction."""
        spec, raws = alphabet
        spec = _with_stance(spec, "qsDay_qsEat", "full", require=("exit",))
        spec = _with_records(spec, "qsDay_qsEat", refuse=(_refusal(family="qsMay", stance="full"),))
        with pytest.raises(
            LigatureOutgoingError,
            match=r"^qsDay_qsEat.stances.full.outgoing: lost baseline junction from qsEat.sole under default; left=edge, right=\[qsMay qsAh edge edge\]$",
        ):
            _checked(spec, raws)
