"""Tests, on synthetic runes, for how `spec_load` gives a ligature its trailing component's outgoing stroke (exit rows, exit policy, and exit unlocks) while the ligature keeps its own geometry. Every spec a test loads also goes through the build binary's ligature outgoing check (`_checked_by_the_binary`), which may find a mismatch or a refusal in it but must not fault on it."""

import warnings
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from engine.pipeline import model, spec_load
from engine.test_ligature_outgoing_check import LigatureOutgoingError, SettleError, check
from engine.test_spec_load import MINIMAL_REGISTRY, MINIMAL_RUNE, load_tmp_error, load_tmp_spec


@pytest.fixture
def runes() -> dict:
    source = yaml.safe_load(MINIMAL_RUNE)
    ligature = deepcopy(source)
    ligature["rune"] = "qsDay_qsIt"
    del ligature["codepoint"]
    ligature["sequence"] = ["qsDay", "qsIt"]
    stance = ligature["stances"]["sole"]
    stance["bitmap"] = ["###"] * 6
    stance["surface"]["exits"]["baseline"]["x"] = 3
    return {"qsIt": source, "qsDay_qsIt": ligature}


def _texts(runes: dict) -> dict[str, str]:
    return {name: yaml.safe_dump(raw, sort_keys=False) for name, raw in runes.items()}


def _registry(runes: dict) -> str:
    registry = yaml.safe_load(MINIMAL_REGISTRY)
    for name, raw in runes.items():
        if "sequence" in raw:
            registry["families"][name] = {"sequence": raw["sequence"]}
    return yaml.safe_dump(registry, sort_keys=False)


def _load(tmp_path: Path, runes: dict) -> model.ResolvedSpec:
    """Load the runes, then run the build binary's ligature outgoing check over what loaded (`_checked_by_the_binary`)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = load_tmp_spec(tmp_path, _texts(runes), _registry(runes))
    _checked_by_the_binary(spec, runes)
    return spec


def _checked_by_the_binary(spec: model.ResolvedSpec, runes: dict) -> None:
    """Run the check over a spec this module loaded, so every shape of declaration these tests load reaches the check. A mismatch or a refusal is a verdict the check may give on these synthetic runes, so either passes; a run that ends in any other way fails the test."""
    try:
        check(spec, runes)
    except LigatureOutgoingError, SettleError:
        pass


def _error(tmp_path: Path, runes: dict, text: str) -> None:
    error = load_tmp_error(tmp_path, _texts(runes), _registry(runes))
    assert any(text in issue.message for issue in error.issues), str(error)


def test_implicit_single_stance_inherits_scope_and_tracks_component_edits(tmp_path, runes):
    source_row = runes["qsIt"]["stances"]["sole"]["surface"]["exits"]["baseline"]
    for family in ("qsDay", "qsMay"):
        source_row["toward"] = [{"family": family}]
        spec = _load(tmp_path, runes)
        assert spec.runes["qsDay_qsIt"].stances["sole"].surface.exits["baseline"].scope == (
            model.Condition(family=(family,)),
        )


def test_outgoing_inheritance_preserves_ligature_geometry_and_incoming_state(tmp_path, runes):
    source = runes["qsIt"]["stances"]["sole"]
    source["surface"]["entries"]["baseline"]["from"] = [{"family": "qsMay"}]
    source["surface"]["pairings"] = {"never": [{"entry": "baseline", "exit": "baseline"}]}
    source["surface"]["require"] = ["exit"]
    source["bitmaps"] = {"unjoined": {"bitmap": [" "] * 6}}
    source["surface"]["exits"]["baseline"]["unjoined"] = "unjoined"
    source["surface"]["exits"]["baseline"]["stroke"] = "vertical"
    spec = _load(tmp_path, runes)
    local = spec.runes["qsDay_qsIt"].stances["sole"]
    assert local.bitmap.rows == ("###",) * 6
    assert local.bitmaps == {}
    assert local.surface.entries["baseline"].scope == ()
    assert local.surface.pairings == model.Pairings()
    assert local.surface.require == ()
    assert local.surface.exits["baseline"].x == 3
    assert local.surface.exits["baseline"].unjoined == "safe"
    assert local.surface.exits["baseline"].stroke is None


def _multiple_stances(runes: dict) -> None:
    source = runes["qsIt"]
    stance = source["stances"].pop("sole")
    source["stances"] = {"full": deepcopy(stance), "half": deepcopy(stance)}
    source["stances"]["full"]["surface"]["exits"]["baseline"]["toward"] = [{"family": "qsDay"}]
    source["stances"]["half"]["surface"]["exits"]["baseline"]["toward"] = [{"family": "qsMay"}]


def test_multiple_component_stances_require_an_explicit_mapping(tmp_path, runes):
    _multiple_stances(runes)
    _error(tmp_path, runes, "multiple stances")


def test_mapping_inherits_only_the_selected_stances_policy(tmp_path, runes):
    _multiple_stances(runes)
    runes["qsIt"]["policy"] = {
        "refuse": [
            {"stance": stance, "exit": "baseline", "when": {"right": {"family": family}}}
            for stance, family in (("full", "qsDay"), ("half", "qsMay"))
        ]
    }
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = {"stance": "half"}
    spec = _load(tmp_path, runes)
    ligature = spec.runes["qsDay_qsIt"]
    assert ligature.stances["sole"].surface.exits["baseline"].scope == (model.Condition(family=("qsMay",)),)
    assert ligature.policy.refuse == (replace(spec.runes["qsIt"].policy.refuse[1], stance="sole"),)


@pytest.mark.parametrize(
    ("kind", "record"),
    [
        ("refuse", {"entry": "baseline", "when": {"right": {"family": "qsDay"}}}),
        ("refuse", {"exit": "baseline", "when": {"left": {"family": "qsDay"}}}),
        ("refuse", {"exit": "baseline", "when": {"self": {"entry": "none"}}}),
        ("refuse", {"exit": "baseline", "when": {"word": "initial"}, "why": "The Manual mandates it."}),
        ("prefer", {"stance": "sole", "when": {"right": {"family": "qsDay"}}}),
        ("prefer", {"cell": {"exit": "baseline"}, "over": {"entry": "baseline"}}),
        ("prefer", {"cell": {"entry": "none", "exit": "baseline"}}),
        ("extend", {"entry": "baseline", "by": 1, "when": {"right": {"family": "qsDay"}}}),
    ],
)
def test_incoming_and_placement_policy_does_not_inherit(tmp_path, runes, kind, record):
    runes["qsIt"]["policy"] = {kind: [record]}
    spec = _load(tmp_path, runes)
    assert getattr(spec.runes["qsDay_qsIt"].policy, kind) == ()


def test_a_refusal_naming_neither_side_inherits_as_an_outgoing_veto(tmp_path, runes):
    runes["qsIt"]["policy"] = {"refuse": [{"id": "source-rule", "when": {"right": {"family": "qsDay"}}}]}
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].policy.refuse == (
        replace(spec.runes["qsIt"].policy.refuse[0], stance="sole"),
    )
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = {
        "exceptions": {"policy.refuse.source-rule": "The combined stroke still reaches this follower."}
    }
    assert _load(tmp_path, runes).runes["qsDay_qsIt"].policy.refuse == ()


def test_every_ligature_stance_inherits_the_exit_yield_scoped_to_itself(tmp_path, runes):
    runes["qsIt"]["policy"] = {
        "prefer": [
            {"cell": {"exit": "none"}, "over": {"exit": "baseline"}, "when": {"right": {"family": "qsDay"}}}
        ]
    }
    stance = runes["qsDay_qsIt"]["stances"].pop("sole")
    runes["qsDay_qsIt"]["stances"] = {name: {**deepcopy(stance), "motion": name} for name in ("full", "half")}
    runes["qsDay_qsIt"]["ductus"] = {"full": "A full stroke.", "half": "A half stroke."}
    spec = _load(tmp_path, runes)
    source = spec.runes["qsIt"].policy.prefer[0]
    assert spec.runes["qsDay_qsIt"].policy.prefer == (
        replace(source, stance="full"),
        replace(source, stance="half"),
    )


def test_exit_yield_inherits_its_right_chain_and_mode(tmp_path, runes):
    runes["qsIt"]["policy"] = {
        "prefer": [
            {
                "cell": {"exit": "none"},
                "over": {"exit": "baseline"},
                "mode": "yields-to-joins",
                "when": {
                    "right": {"family": "qsDay", "except": [{"family": "qsDay", "then": {"family": "qsMay"}}]}
                },
            }
        ]
    }
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].policy.prefer == (
        replace(spec.runes["qsIt"].policy.prefer[0], stance="sole"),
    )


@pytest.mark.parametrize("kind", ["refuse", "extend", "contract"])
def test_exit_policy_keeps_feature_and_adjustment_terms(tmp_path, runes, kind):
    record: dict = {"exit": "baseline", "when": {"feature": "ss04", "right": {"family": "qsDay"}}}
    if kind in ("extend", "contract"):
        record["by"] = 1
    if kind == "extend":
        record["ok"] = [1, 2]
    runes["qsIt"]["policy"] = {kind: [record]}
    spec = _load(tmp_path, runes)
    assert getattr(spec.runes["qsDay_qsIt"].policy, kind) == (
        replace(getattr(spec.runes["qsIt"].policy, kind)[0], stance="sole"),
    )


def test_only_exit_unlocks_without_incoming_context_inherit(tmp_path, runes):
    runes["qsIt"]["stances"]["sole"]["surface"]["unlocks"] = [
        {"feature": "ss04", "exit": "baseline", "when": {"right": {"family": "qsDay"}}},
        {"feature": "ss04", "entry": "baseline"},
        {"feature": "ss04", "pairing": {"entry": "baseline", "exit": "baseline"}},
        {"feature": "ss04", "exit": "baseline", "when": {"self": {"entry": "none"}}},
        {"feature": "ss04", "exit": "baseline", "when": {"left": {"family": "qsDay"}}},
        {
            "feature": "ss04",
            "exit": "baseline",
            "when": {"word": "initial"},
            "why": "The Manual mandates it.",
        },
    ]
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].stances["sole"].surface.unlocks == (
        spec.runes["qsIt"].stances["sole"].surface.unlocks[0],
    )


def test_named_unlock_exception_drops_only_that_grant(tmp_path, runes):
    runes["qsIt"]["stances"]["sole"]["surface"]["unlocks"] = [
        {"feature": "ss04", "exit": "baseline"},
    ]
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = {
        "exceptions": {"surface.unlocks.ss04.baseline": "This drawing keeps the exit without a feature."}
    }
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].stances["sole"].surface.unlocks == ()
    assert "baseline" in spec.runes["qsDay_qsIt"].stances["sole"].surface.exits


@pytest.mark.parametrize("missing", [True, False])
def test_missing_exit_or_changed_scope_needs_a_named_exception(tmp_path, runes, missing):
    local = runes["qsDay_qsIt"]["stances"]["sole"]
    if missing:
        local["surface"]["exits"] = {}
    else:
        local["surface"]["exits"]["baseline"]["toward"] = [{"family": "qsMay"}]
    _error(tmp_path, runes, "surface.exits.baseline")
    local["outgoing"] = {"exceptions": {"surface.exits.baseline": "The ligature has its own exit."}}
    spec = _load(tmp_path, runes)
    exits = spec.runes["qsDay_qsIt"].stances["sole"].surface.exits
    if missing:
        assert exits == {}
    else:
        assert exits["baseline"].scope == (model.Condition(family=("qsMay",)),)


def test_bitmap_policy_requires_exception_and_local_binding(tmp_path, runes):
    source = runes["qsIt"]
    source["stances"]["sole"]["bitmaps"] = {"shortened": {"bitmap": [" "] * 6}}
    source["policy"] = {
        "contract": [
            {
                "id": "source-rule",
                "exit": "baseline",
                "bind": "shortened",
                "when": {"right": {"family": "qsDay"}},
            }
        ]
    }
    _error(tmp_path, runes, "binds a component bitmap")
    local = runes["qsDay_qsIt"]
    local["stances"]["sole"]["outgoing"] = {
        "exceptions": {"policy.contract.source-rule": "The combined drawing uses its own binding."}
    }
    local["stances"]["sole"]["bitmaps"] = {"shortened": {"bitmap": ["## "] * 6}}
    local["policy"] = deepcopy(source["policy"])
    _error(tmp_path, runes, "needs a replacements entry")
    local["stances"]["sole"]["outgoing"]["replacements"] = {
        "policy.contract.source-rule": "policy.contract.source-rule"
    }
    spec = _load(tmp_path, runes)
    assert len(spec.runes["qsDay_qsIt"].policy.contract) == 1
    assert spec.runes["qsDay_qsIt"].stances["sole"].bitmaps["shortened"].rows == ("## ",) * 6


def _replacement(runes: dict) -> dict:
    runes["qsIt"]["policy"] = {
        "refuse": [{"id": "source-rule", "exit": "baseline", "when": {"right": {"family": "qsDay"}}}]
    }
    runes["qsDay_qsIt"]["policy"] = {
        "refuse": [{"id": "local-rule", "exit": "baseline", "when": {"right": {"family": "qsMay"}}}],
        "prefer": [{"id": "local-yield", "cell": {"exit": "none"}, "over": {"exit": "baseline"}}],
    }
    declaration = {
        "exceptions": {"policy.refuse.source-rule": "The combined stroke refuses a different follower."},
        "replacements": {"policy.refuse.source-rule": "policy.refuse.local-rule"},
    }
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = declaration
    return declaration


def test_explicit_policy_replacement_can_change_the_follower_condition(tmp_path, runes):
    _replacement(runes)
    spec = _load(tmp_path, runes)
    (refusal,) = spec.runes["qsDay_qsIt"].policy.refuse
    assert refusal.when.right == model.Condition(family=("qsMay",))


def test_policy_replacement_requires_a_source_exception(tmp_path, runes):
    declaration = _replacement(runes)
    del declaration["exceptions"]
    _error(tmp_path, runes, "excepted source policy")


@pytest.mark.parametrize("replacement", ["policy.refuse.missing", "policy.prefer.local-yield"])
def test_policy_replacement_must_name_an_existing_local_record_of_the_same_kind(tmp_path, runes, replacement):
    declaration = _replacement(runes)
    declaration["replacements"]["policy.refuse.source-rule"] = replacement
    _error(tmp_path, runes, "local record of the same kind")


def test_a_non_ascii_index_in_a_replacement_is_refused_at_load(tmp_path, runes):
    declaration = _replacement(runes)
    declaration["replacements"]["policy.refuse.source-rule"] = "policy.refuse[\u0660]"
    _error(tmp_path, runes, "does not match required pattern")


def _insert_first(runes: dict, family: str) -> None:
    """Put a record ahead of each rune's refuse records, which moves the place of every one after it."""
    for name in ("qsIt", "qsDay_qsIt"):
        runes[name]["policy"]["refuse"].insert(
            0, {"id": "inserted", "exit": "baseline", "when": {"right": {"family": family}}}
        )


def test_a_record_added_above_a_named_one_moves_no_exception_or_replacement(tmp_path, runes):
    """The exception still drops the source record it names and the replacement still names its local one, wherever each stands in its list; the inserted source record inherits."""
    _replacement(runes)
    _insert_first(runes, "qsIt")
    spec = _load(tmp_path, runes)
    assert [record.id for record in spec.runes["qsDay_qsIt"].policy.refuse] == [
        "inserted",
        "local-rule",
        "inserted",
    ]


def test_a_kind_alone_names_no_replacement(tmp_path, runes):
    """`policy.refuse` with no id would take whatever refuse record the ligature has, so it is refused even where there is only one."""
    declaration = _replacement(runes)
    declaration["replacements"]["policy.refuse.source-rule"] = "policy.refuse"
    _error(tmp_path, runes, "does not match required pattern")


@pytest.mark.parametrize(
    ("written", "instead"),
    [
        ("policy.refuse[0]", "write policy.refuse.source-rule"),
        ("policy.refuse[1]", "give that record of qsIt an id: and write policy.refuse.<id>"),
        ("policy.refuse[9]", "qsIt has no such record"),
        ("surface.unlocks[0]", "write surface.unlocks.ss04.baseline"),
        ("surface.unlocks[1]", "qsIt.sole unlocks no exit there"),
    ],
)
def test_an_exception_that_names_a_record_by_its_place_is_refused(tmp_path, runes, written, instead):
    declaration = _replacement(runes)
    runes["qsIt"]["policy"]["refuse"].append({"exit": "baseline", "when": {"right": {"family": "qsMay"}}})
    runes["qsIt"]["stances"]["sole"]["surface"]["unlocks"] = [
        {"feature": "ss04", "exit": "baseline"},
        {"feature": "ss04", "entry": "baseline"},
    ]
    declaration["exceptions"] = {written: "A reason."}
    del declaration["replacements"]
    _error(tmp_path, runes, f"{written} names a record by its place in the list")
    _error(tmp_path, runes, instead)


def test_a_replacement_that_names_a_record_by_its_place_is_refused(tmp_path, runes):
    declaration = _replacement(runes)
    declaration["replacements"]["policy.refuse.source-rule"] = "policy.refuse[0]"
    _error(tmp_path, runes, "write policy.refuse.local-rule")


@pytest.mark.parametrize(
    "declaration",
    [
        {"stance": "missing"},
        {"exception": "   "},
        {"exception": "A replacement stroke.", "stance": "sole"},
        {"exceptions": {"policy.refuse.missing": "A stale reference."}},
        {"exceptions": {"surface.entries.baseline": "An incoming row."}},
        {"exceptions": {"surface.exits.baseline": "   "}},
    ],
)
def test_invalid_or_stale_outgoing_declaration_is_rejected(tmp_path, runes, declaration):
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = declaration
    load_tmp_error(tmp_path, _texts(runes), _registry(runes))


def test_exception_cannot_name_a_policy_that_does_not_apply_to_the_outgoing_stroke(tmp_path, runes):
    runes["qsIt"]["policy"] = {
        "refuse": [{"id": "source-rule", "entry": "baseline", "when": {"right": {"family": "qsDay"}}}]
    }
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = {
        "exceptions": {"policy.refuse.source-rule": "This is an incoming policy."}
    }
    _error(tmp_path, runes, "does not name an applicable inherited")


def test_an_absent_trailing_component_requires_a_full_stance_exception(tmp_path, runes):
    del runes["qsIt"]
    _error(tmp_path, runes, "trailing component has no rune in the spec")
    runes["qsDay_qsIt"]["stances"]["sole"]["outgoing"] = {
        "exception": "The complete local drawing defines this stroke."
    }
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].stances["sole"].surface.exits["baseline"].x == 3


RESOLVE = {"against": {"rune": "qsIt", "id": "yields"}, "pick": {"exit": "none"}, "why": "A reason."}


def _local_record(runes: dict, kind: str, record: dict) -> dict:
    """Give the ligature one record of its own, before ·Day and whatever `record` adds, and return its stance."""
    local = {**record, "when": {"right": {"family": "qsDay"}, **record.get("when", {})}}
    runes["qsDay_qsIt"]["policy"] = {kind: [local]}
    runes["qsIt"]["policy"] = {
        "prefer": [{"id": "yields", "cell": {"entry": "baseline"}, "over": {"entry": "none"}}]
    }
    return runes["qsDay_qsIt"]["stances"]["sole"]


@pytest.mark.parametrize(
    ("kind", "record"),
    [
        ("refuse", {"exit": "baseline", "when": {"left": {"family": "qsMay"}}}),
        ("refuse", {"when": {"left": {"family": "qsMay"}}}),
        ("refuse", {"exit": "baseline", "when": {"self": {"entry": "live"}}}),
        ("refuse", {"entry": "baseline", "exit": "baseline"}),
        (
            "prefer",
            {
                "cell": {"exit": "none"},
                "over": {"exit": "baseline"},
                "when": {"left": {"class": "can-enter-at-baseline"}},
            },
        ),
        ("prefer", {"cell": {"entry": "baseline", "exit": "none"}}),
        ("resolve", {**RESOLVE, "when": {"left": {"family": "qsMay"}, "right": {"family": "qsIt"}}}),
        ("resolve", {**RESOLVE, "pick": {"entry": "baseline"}, "when": {"right": {"family": "qsIt"}}}),
    ],
)
def test_a_local_record_that_moves_an_inherited_join_only_after_a_letter_is_refused(
    tmp_path, runes, kind, record
):
    stance = _local_record(runes, kind, record)
    _error(tmp_path, runes, "name surface.exits.baseline under stances.sole.outgoing.exceptions")
    stance["outgoing"] = {"exceptions": {"surface.exits.baseline": "The ligature has its own exit."}}
    _load(tmp_path, runes)


@pytest.mark.parametrize(
    ("kind", "record"),
    [
        ("refuse", {"exit": "baseline", "when": {"left": {"is": "boundary"}}}),
        ("refuse", {"exit": "baseline", "when": {"self": {"entry": "none"}}}),
        ("refuse", {"entry": "baseline", "when": {"left": {"family": "qsMay"}}}),
        ("prefer", {"cell": {"exit": "none"}, "over": {"entry": "x-height", "exit": "baseline"}}),
        ("contract", {"exit": "baseline", "by": 1, "when": {"left": {"family": "qsMay"}}}),
        ("resolve", {**RESOLVE, "when": {"left": {"is": "boundary"}, "right": {"family": "qsIt"}}}),
    ],
)
def test_a_local_record_the_check_sees_or_that_moves_no_exit_loads(tmp_path, runes, kind, record):
    """A record that applies after a boundary is one the ligature outgoing check settles; a refused entry and a shorter join change no exit's height, and a preference over an entry the stance lacks never applies to it."""
    _local_record(runes, kind, record)
    _load(tmp_path, runes)


def _letter_before(runes: dict, right: dict) -> None:
    """Give ·Day+It a resolve against ·May's prefer that waits for a letter before it, with `right` as its condition on the next letter."""
    may = deepcopy(runes["qsIt"])
    may.update(
        rune="qsMay", codepoint=0xE665, policy={"prefer": [{"id": "yields", "cell": {"exit": "none"}}]}
    )
    runes["qsMay"] = may
    resolve = {**RESOLVE, "against": {"rune": "qsMay", "id": "yields"}}
    runes["qsDay_qsIt"]["policy"] = {
        "groups": {"me": {"union": [{"family": "qsDay_qsIt"}]}, "mays": {"union": [{"family": "qsMay"}]}},
        "resolve": [{**resolve, "when": {"left": {"family": "qsIt"}, "right": right}}],
    }


@pytest.mark.parametrize(
    ("right", "loads"),
    [
        ({"family": "qsDay_qsIt"}, True),
        ({"class": "me"}, True),
        ({"except": [{"family": "qsMay"}]}, True),
        ({"family": ["qsDay_qsIt", "qsMay"]}, False),
        ({"class": "mays"}, False),
        ({"except": [{"family": "qsMay", "then": {"family": "qsIt"}}]}, False),
    ],
)
def test_a_resolve_for_the_letter_before_the_ligature_loads(tmp_path, runes, right, loads):
    """A resolve whose `right:` rules out the letter it is against settles a conflict at the letter before the ligature and picks that letter's exit, so it moves no exit of the ligature's; one that admits that letter can apply where the ligature comes first."""
    _letter_before(runes, right)
    if loads:
        _load(tmp_path, runes)
    else:
        _error(tmp_path, runes, "this record can change where qsDay_qsIt.sole joins the next letter")


def test_a_record_is_not_held_to_a_stance_that_lacks_its_entry(tmp_path, runes):
    """The refusal names no stance and only ·Day+It's `half` has the entry it names, so it is judged for `half`, whose exit is excepted, and not for `full`, which keeps its exit."""
    ligature = runes["qsDay_qsIt"]
    half = _local_record(runes, "refuse", {"entry": "baseline", "exit": "baseline"})
    full = deepcopy(half)
    full["surface"]["entries"] = {}
    ligature["stances"] = {"full": full, "half": half}
    _error(tmp_path, runes, "where qsDay_qsIt.half joins the next letter")
    half["outgoing"] = {"exceptions": {"surface.exits.baseline": "The ligature has its own exit."}}
    _load(tmp_path, runes)
    full["surface"]["unlocks"] = [{"feature": "ss04", "entry": "baseline"}]
    _error(tmp_path, runes, "where qsDay_qsIt.full joins the next letter")


def test_a_declared_replacement_may_wait_for_a_letter(tmp_path, runes):
    """The check holds the ligature to its declared replacement, so one that applies only after some letter is in both versions it compares; the same record without the declaration is refused."""
    declaration = _replacement(runes)
    (local,) = runes["qsDay_qsIt"]["policy"]["refuse"]
    local["when"]["left"] = {"family": "qsMay"}
    _load(tmp_path, runes)
    del declaration["replacements"]
    _error(tmp_path, runes, "name surface.exits.baseline under stances.sole.outgoing.exceptions")


def test_the_refusal_says_what_an_exception_drops(tmp_path, runes):
    """An excepted exit loses its last letter's `toward:` and an excepted unlock goes altogether, so the message says to copy them; a stance that copies the list joins the letters it did."""
    source = runes["qsIt"]["stances"]["sole"]["surface"]
    source["exits"]["baseline"]["toward"] = [{"family": "qsMay"}]
    source["unlocks"] = [{"feature": "ss04", "exit": "baseline"}]
    stance = _local_record(runes, "refuse", {"exit": "baseline", "when": {"left": {"family": "qsMay"}}})
    _error(
        tmp_path,
        runes,
        "name surface.exits.baseline and surface.unlocks.ss04.baseline under stances.sole.outgoing.exceptions with the reason. The exception also drops what the stance takes from qsIt.sole there, so other joins can change unless you copy its toward: list into stances.sole.surface.exits.baseline and its ss04 unlock of baseline into stances.sole.surface.unlocks",
    )
    stance["outgoing"] = {
        "exceptions": {
            "surface.exits.baseline": "The ligature has its own exit.",
            "surface.unlocks.ss04.baseline": "The ligature has its own unlock.",
        }
    }
    stance["surface"]["unlocks"] = deepcopy(source["unlocks"])
    stance["surface"]["exits"]["baseline"]["toward"] = deepcopy(source["exits"]["baseline"]["toward"])
    surface = _load(tmp_path, runes).runes["qsDay_qsIt"].stances["sole"].surface
    assert surface.exits["baseline"].scope == (model.Condition(family=("qsMay",)),)
    assert len(surface.unlocks) == 1


def test_full_stance_exception_keeps_local_policy_and_scope(tmp_path, runes):
    runes["qsIt"]["policy"] = {"refuse": [{"exit": "baseline", "when": {"right": {"family": "qsDay"}}}]}
    local = runes["qsDay_qsIt"]["stances"]["sole"]
    local["outgoing"] = {"exception": "The combined drawing ends in a different stroke."}
    local["surface"]["exits"] = {}
    spec = _load(tmp_path, runes)
    assert spec.runes["qsDay_qsIt"].policy.refuse == ()
    assert spec.runes["qsDay_qsIt"].stances["sole"].surface.exits == {}
    assert spec_load.rune_closure(spec)["qsDay_qsIt"] == {"qsDay_qsIt", "qsIt"}


def test_source_groups_keep_membership_despite_a_local_name_collision(tmp_path, runes):
    for name, family in (("qsIt", "qsDay"), ("qsDay_qsIt", "qsMay")):
        runes[name]["policy"] = {
            "groups": {"followers": {"union": [{"family": family}]}},
            "refuse": [{"exit": "baseline", "when": {"right": {"class": "followers"}}}],
        }
    runes["qsIt"]["stances"]["sole"]["surface"]["exits"]["baseline"]["toward"] = [{"class": "followers"}]
    spec = _load(tmp_path, runes)
    ligature = spec.runes["qsDay_qsIt"]
    local, inherited = ligature.policy.refuse
    assert local.when.right is not None and inherited.when.right is not None
    assert ligature.policy.groups[local.when.right.klass[0]] == {"qsMay"}
    assert ligature.policy.groups[inherited.when.right.klass[0]] == {"qsDay"}
    scope = ligature.stances["sole"].surface.exits["baseline"].scope[0]
    assert ligature.policy.groups[scope.klass[0]] == {"qsDay"}


def test_trailing_dependencies_are_transitive(tmp_path, runes):
    outer = deepcopy(runes["qsDay_qsIt"])
    outer["rune"] = "qsMay_qsDay_qsIt"
    outer["sequence"] = ["qsMay", "qsDay_qsIt"]
    runes[outer["rune"]] = outer
    spec = _load(tmp_path, runes)
    assert spec_load.rune_closure(spec)[outer["rune"]] == {"qsMay_qsDay_qsIt", "qsDay_qsIt", "qsIt"}
