"""Tests for `ligature_outgoing_check`, which fails the build when a ligature stance loses a join its trailing component's source stance makes, moves that join to another height, or joins where the source stance yields. The check runs in the crate (`engine/kernel-rs/src/ligature_outgoing.rs`, whose unit tests cover the projections, the windows and the order of the verdict); these tests run it through `validate_ligature_outgoing` on synthetic specs and on copies of the real alphabet edited in memory, and test the Python side: the mappings read from the rune files, the configurations picked, the width, the messages, and the build's timing line."""

import re
from dataclasses import replace

import pytest
import yaml

from engine.pipeline import fixtures, kernel_exec, ligature_outgoing_check, run_build, spec_load
from engine.pipeline.ligature_outgoing_check import (
    LigatureOutgoingError,
    OutgoingSummary,
    checked_configurations,
    mismatch_message,
    outgoing_mappings,
    outgoing_threads,
    refusal_message,
    validate_ligature_outgoing,
)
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
from engine.pipeline.settle import EDGE, RightToken, SettleError
from engine.tools import console, cycle_timings, memory_budget

WIDTHS = (1, 4, 16)
"""The crate's widths `_checked` runs a scenario at: one unit at a time, a few, and more than most scenarios have units."""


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


def _checked(spec: ResolvedSpec, rune_raws: dict) -> OutgoingSummary:
    """Run the check at each of `WIDTHS`, require the same outcome at each (the summary less the process's peak, or an exception of one type, message and bucket), and return or raise it."""
    outcomes: list[OutgoingSummary | BaseException] = []
    for threads in WIDTHS:
        try:
            outcomes.append(
                replace(validate_ligature_outgoing(spec, rune_raws, threads=threads), resident=None)
            )
        except (LigatureOutgoingError, SettleError) as error:
            outcomes.append(error)

    def key(outcome):
        if isinstance(outcome, OutgoingSummary):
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
    summary = validate_ligature_outgoing(spec, raw)
    assert summary.mappings == 1
    assert summary.configurations == ("default",)
    assert summary.overlay_configurations == ("ss10",)
    assert summary.windows == _windows(spec)
    assert summary.resident is None or summary.resident > 0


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
    assert validate_ligature_outgoing(spec, raw).mappings == 1


def test_blanket_outgoing_exception_skips_the_mapping():
    spec, raw = _scenario(missing=True, outgoing={"exception": "The trailing component is redrawn."})
    summary = validate_ligature_outgoing(spec, raw)
    assert (summary.mappings, summary.windows) == (0, 0)


def test_lost_join_is_checked_under_capability_features():
    spec, raw = _scenario(
        local_refuse=(_refusal(feature="ss03"),), features={"ss03": FeatureInfo("capability")}
    )
    with pytest.raises(LigatureOutgoingError, match="under ss03"):
        validate_ligature_outgoing(spec, raw)


def test_matching_source_yield_is_preserved():
    spec, raw = _scenario(source_prefer=(_yield("C"),), local_prefer=(_yield("C", stance="joined"),))
    assert validate_ligature_outgoing(spec, raw).windows == _windows(spec)


def test_lost_source_yield_is_reported_when_the_ligature_joins():
    spec, raw = _scenario(source_prefer=(_yield("C"),))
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
    source = _yield("A")
    local = _yield("C")
    declaration = {
        "stance": "hook",
        "exceptions": {"policy.prefer[0]": "The ligature yields before another follower."},
        "replacements": {"policy.prefer[0]": "policy.prefer[0]"},
    }
    spec, raw = _scenario(source_prefer=(source,), local_prefer=(local,), outgoing=declaration)
    assert validate_ligature_outgoing(spec, raw).mappings == 1
    spec, raw = _scenario(source_prefer=(source,), local_prefer=(local,))
    with pytest.raises(LigatureOutgoingError, match=r"lost baseline junction.*right=\[C"):
        validate_ligature_outgoing(spec, raw)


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
    assert validate_ligature_outgoing(spec, raw).mappings == 1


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
    both = tuple(_yield("C", stance=name) for name in ("joined", "second"))
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(_yield("C"),), local_prefer=both)
    assert validate_ligature_outgoing(spec, raw).mappings == 2
    spec, raw = _scenario(stances=("joined", "second"), source_prefer=(_yield("C"),), local_prefer=both[:1])
    with pytest.raises(LigatureOutgoingError, match=r"AB.stances.second.outgoing: lost outgoing yield"):
        validate_ligature_outgoing(spec, raw)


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
        validate_ligature_outgoing(spec, raw, answers=_canned(spec, refusal))
    assert (
        str(error.value)
        == "AB.stances.joined.outgoing: refused as authored under default; left=edge, right=[A A edge edge]: Synthetic ranking fault"
    )
    assert error.value.bucket == bucket


def test_an_unreachable_window_is_tolerated():
    """A stand-in settler that refuses every window as unreachable leaves nothing to compare, and the check passes over every window."""
    spec, raw = _scenario()
    refusal = '{"raise":"E-UNREACHABLE","message":"Nothing to settle into"}'
    summary = validate_ligature_outgoing(spec, raw, answers=_canned(spec, refusal))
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
        == "AB.stances.joined.outgoing: refused as authored under default; left=edge, right=[C A edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: AB.yaml:policy.prefer[0] vs AB.yaml:policy.prefer[1]"
    )
    assert error.value.bucket == "E-AMBIGUOUS"


def test_a_refusal_with_the_sources_stroke_names_that_settlement():
    """Two prefers of the source B that demand different outcomes before C project onto the ligature stance, where they are E-AMBIGUOUS, while the ligature as authored has neither: the check raises `SettleError` naming the settlement with B.hook's outgoing stroke, and the engine's message names the two records in the source's file."""
    spec, raw = _scenario(source_prefer=_conflicting("C", "B.yaml"))
    with pytest.raises(SettleError) as error:
        _checked(spec, raw)
    assert (
        str(error.value)
        == "AB.stances.joined.outgoing: refused with B.hook's outgoing stroke under default; left=edge, right=[C A edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: B.yaml:policy.prefer[0] vs B.yaml:policy.prefer[1]"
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


class TestThePythonSide:
    """What this module does around the crate: the mappings it reads from the rune files, the configurations it picks, the width, the messages, and the build's timing line."""

    def test_the_mappings_are_each_ligature_stance_without_a_blanket_exception(self):
        """Every stance of every ligature maps, in the spec's rune and stance order, but one whose declaration is a blanket `exception`; a declaration without a `stance` maps with no source, and the exceptions' keys and the replacements come over as the file states them. Letters map nothing."""
        spec, _raw = _scenario(stances=("joined", "second", "third"))
        raw = {
            "AB": {
                "stances": {
                    "joined": {},
                    "second": {
                        "outgoing": {
                            "stance": "hook",
                            "exceptions": {"surface.exits.baseline": "why", "policy.prefer[0]": "why"},
                            "replacements": {"policy.prefer[0]": "policy.prefer[1]"},
                        }
                    },
                    "third": {"outgoing": {"exception": "The stroke is redrawn."}},
                }
            }
        }
        assert outgoing_mappings(spec, raw) == [
            ligature_outgoing_check.kernel_io.OutgoingMapping("AB", "joined"),
            ligature_outgoing_check.kernel_io.OutgoingMapping(
                "AB",
                "second",
                source="hook",
                exceptions=("surface.exits.baseline", "policy.prefer[0]"),
                replacements=(("policy.prefer[0]", "policy.prefer[1]"),),
            ),
        ]

    def test_the_configurations_leave_out_unregistered_cosmetic_and_isolated_ones(self):
        """Of `conform.ACCEPTANCE_CONFIGS`, the check visits the configurations whose features the spec registers, in that order, less any holding a cosmetic set, and lists those under the isolated overlay apart."""
        spec, _raw = _scenario(
            features={
                "ss03": FeatureInfo("capability"),
                "ss05": FeatureInfo("capability"),
                "ss06": FeatureInfo("taste", overlay="cosmetic"),
                "ss07": FeatureInfo("capability"),
                "ss10": FeatureInfo("taste", overlay="isolated"),
            }
        )
        assert checked_configurations(spec) == (["default", "ss03", "ss05", "ss03+ss05", "ss07"], ["ss10"])

    def test_each_kind_of_mismatch_has_its_message(self):
        """A lost yield, a lost junction and a moved junction each name the stance, the source, the configuration, the left and the window."""
        mismatch = kernel_exec.OutgoingMismatch(
            "AB", "joined", "B", "hook", "ss03", "zwnj", ("C", "A", "edge", "edge"), None, "baseline"
        )
        assert (
            mismatch_message(mismatch)
            == "AB.stances.joined.outgoing: lost outgoing yield from B.hook under ss03; left=zwnj, right=[C A edge edge]"
        )
        assert mismatch_message(replace(mismatch, expected="baseline", actual=None)).startswith(
            "AB.stances.joined.outgoing: lost baseline junction from B.hook"
        )
        assert mismatch_message(replace(mismatch, expected="x-height", actual="baseline")).startswith(
            "AB.stances.joined.outgoing: moved x-height junction to baseline from B.hook"
        )

    def test_each_settlement_has_its_refusal_message(self):
        """A refusal names the stance, the settlement that refused (the ligature as authored, or with the source stance's outgoing stroke), the configuration, the left and the window, then the engine's message unchanged."""
        refusal = kernel_exec.OutgoingRefusal(
            "qsDay_qsEat",
            "full",
            "qsEat",
            "sole",
            "default",
            "edge",
            ("qsAh", "qsAh", "qsAh", "edge"),
            "actual",
            "E-AMBIGUOUS",
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: a vs b",
        )
        assert (
            refusal_message(refusal)
            == "qsDay_qsEat.stances.full.outgoing: refused as authored under default; left=edge, right=[qsAh qsAh qsAh edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: a vs b"
        )
        assert (
            refusal_message(replace(refusal, projection="expected", config="ss03+ss05", left="namer-dot"))
            == "qsDay_qsEat.stances.full.outgoing: refused with qsEat.sole's outgoing stroke under ss03+ss05; left=namer-dot, right=[qsAh qsAh qsAh edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: a vs b"
        )

    def test_the_width_is_the_cores_the_memory_and_the_units_allow_or_the_stated_one(self, monkeypatch):
        """Unstated, the width is as many workers as the memory left after the reserve books at `LIGATURE_OUTGOING_WORKER_BYTES`, capped at the units and the cores; stated, it is the stated count floored at one, and a value that is not a count raises. Room for three and a half workers past the reserve gives three, below both caps, which a divisor an eighth or more under the constant, or more than a sixth over it, would not."""
        monkeypatch.delenv("AMS_LIGATURE_OUTGOING_THREADS", raising=False)
        monkeypatch.setattr(memory_budget, "usable_cores", lambda: 8)
        roomy = 64_000_000_000
        assert outgoing_threads(78, total_bytes=roomy) == 8
        assert outgoing_threads(3, total_bytes=roomy) == 3
        worker = ligature_outgoing_check.LIGATURE_OUTGOING_WORKER_BYTES
        floor = memory_budget.RESERVE_FLOOR_BYTES
        three_and_a_half = floor + 3 * worker + worker // 2
        assert memory_budget.os_reserve_bytes(total_bytes=three_and_a_half) == floor
        assert outgoing_threads(78, total_bytes=three_and_a_half) == 3
        assert outgoing_threads(78, total_bytes=floor + worker - 1) == 1
        assert outgoing_threads(78, total_bytes=floor) == 1
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "40")
        assert outgoing_threads(3) == 40
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "0")
        assert outgoing_threads(3) == 1
        monkeypatch.setenv("AMS_LIGATURE_OUTGOING_THREADS", "4 GB")
        with pytest.raises(RuntimeError, match="AMS_LIGATURE_OUTGOING_THREADS"):
            outgoing_threads(3)

    def test_the_build_logs_the_mappings_the_windows_and_the_process_peak(
        self, monkeypatch, tmp_path, capsys
    ):
        """`run_build.run_ligature_outgoing` checks the spec against the rune files under `spec_load.DEFAULT_RUNES_DIR` and ends its `[t] ligature_outgoing` line with the mappings, the windows and the crate process's peak (`rss_gb=`), which the timings journal reads; with no peak read, the line ends at the windows."""
        (tmp_path / "AB.yaml").write_text(yaml.safe_dump({"stances": {"joined": {}}}))
        monkeypatch.setattr(spec_load, "DEFAULT_RUNES_DIR", tmp_path)
        handed = []

        def validate(spec, rune_raws, **rest):
            handed.append(rune_raws)
            return OutgoingSummary(13, 1206816, ("default",), ("ss10",), resident=130_000_000)

        monkeypatch.setattr(ligature_outgoing_check, "validate_ligature_outgoing", validate)
        spec, _raw = _scenario()
        run_build.run_ligature_outgoing(spec)
        assert handed == [{"AB": {"stances": {"joined": {}}}}]
        lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith(console.TIMING)]
        assert len(lines) == 1
        assert re.fullmatch(
            r"\[t\] ligature_outgoing \d+\.\ds mappings=13 windows=1206816 rss_gb=0\.13", lines[0]
        )
        (entry,) = cycle_timings.parse_inner_timings(lines[0])
        assert entry["label"] == "ligature_outgoing" and entry["rss_gb"] == 0.13
        assert OutgoingSummary(1, 2, (), ()).tokens() == "mappings=1 windows=2"


@pytest.fixture(scope="module")
def alphabet() -> tuple[ResolvedSpec, dict]:
    """The real alphabet and its rune files, as `run_build.run_ligature_outgoing` reads them."""
    spec = spec_load.load_default_spec()
    paths = sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml"))
    values = spec_load.yaml_values([path.read_text() for path in paths])
    return spec, {path.stem: value for path, value in zip(paths, values)}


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
    """The check over the real alphabet and over copies of it edited in memory, so each failure is one the real rune files could produce. The real alphabet passes once, at the width a build runs it at (`outgoing_threads`); each edited copy fails at every width of `WIDTHS`."""

    def test_the_real_alphabet_passes(self, alphabet):
        spec, raws = alphabet
        summary = validate_ligature_outgoing(spec, raws)
        assert summary.mappings == len(outgoing_mappings(spec, raws)) > 0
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
            == "qsDay_qsEat.stances.half.outgoing: refused as authored under default; left=edge, right=[qsMay qsAh edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: glyph_data/runes/qsDay_qsEat.yaml:policy.prefer[0] vs glyph_data/runes/qsDay_qsEat.yaml:policy.prefer[1]"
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
            == "qsDay_qsEat.stances.full.outgoing: refused with qsEat.sole's outgoing stroke under default; left=edge, right=[qsMay qsAh edge edge]: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: glyph_data/runes/qsEat.yaml:policy.prefer[0] vs glyph_data/runes/qsEat.yaml:policy.prefer[1]"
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
