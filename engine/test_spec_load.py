"""Tests of `spec_load`, the Python side of the spec loader (`engine/spec-blood`, whose own tests pin its rules case by case under `fixtures/cases/` and in the tests beside its modules): the checked-in store loads through the binary into a spec whose predicate classes, groups, records and ligature expansions match a re-derivation from its rune files, and whose configuration-blind facts hold; `spec_load`'s helpers over a spec; and what crosses the boundary to the binary, the alphabet switch, a refused store's `SpecError` with every issue, the warnings, the failures that are not a `SpecError`, the dump the explain and probe command lines hand on, the exit status and the streams of the binary, and the loader's YAML reader (`read_yaml`, and `read_glyph_files` for the files the font compile reads). The stores other tests write load through `load_tmp_spec` and `load_tmp_error` here."""

import itertools
import json
import os
import re
import subprocess
import textwrap
import warnings
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

import pytest

from engine.pipeline import conform, fixtures, geometry, kernel_io, model, spec_exec, spec_load
from engine.pipeline.model import Condition, PolicyRecord
from engine.pipeline.spec_load import SpecError, SpecWarning, load_default_spec, load_spec

MINI_SPEC = fixtures.mini_spec()

MINIMAL_REGISTRY = textwrap.dedent("""\
    heights: {baseline: 0, x-height: 5, y6: 6, top: 8}
    boundary_tokens:
      space: {codepoint: 0x0020, splits_runs: true}
    features:
      ss04: {kind: capability, description: "test capability"}
    predicate_classes:
      can-enter-at-baseline: {can_enter_at: baseline}
    families:
      qsDay: {codepoint: 0xE653}
      qsMay: {codepoint: 0xE665}
      qsIt: {codepoint: 0xE670}
    """)

MINIMAL_RUNE = textwrap.dedent("""\
    rune: qsIt
    codepoint: 0xE670
    ductus:
      sole: |
        A vertical stroke.
    stances:
      sole:
        motion: sole
        bitmap:
        - "#"
        - "#"
        - "#"
        - "#"
        - "#"
        - "#"
        surface:
          entries:
            baseline: {x: 0}
          exits:
            baseline: {x: 1, unjoined: safe}
    """)

# What makes `MINIMAL_RUNE`, with this after it, load with one warning.
PAIRING_WARNING = "      pairings:\n        never: [{entry: top, exit: baseline}]\n"


def write_spec(
    tmp_path: Path, rune_texts: dict[str, str], registry: str = MINIMAL_REGISTRY
) -> tuple[Path, Path]:
    runes_dir = tmp_path / "runes"
    runes_dir.mkdir(exist_ok=True)
    for name, text in rune_texts.items():
        (runes_dir / f"{name}.yaml").write_text(text)
    registry_path = tmp_path / "script.yaml"
    registry_path.write_text(registry)
    return runes_dir, registry_path


def load_tmp_spec(tmp_path: Path, rune_texts: dict[str, str], registry: str = MINIMAL_REGISTRY):
    runes_dir, registry_path = write_spec(tmp_path, rune_texts, registry)
    return load_spec(runes_dir, registry_path, spec_load.DEFAULT_SCHEMA_DIR)


def load_tmp_error(tmp_path: Path, rune_texts: dict[str, str], registry: str = MINIMAL_REGISTRY) -> SpecError:
    with pytest.raises(SpecError) as caught:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SpecWarning)
            load_tmp_spec(tmp_path, rune_texts, registry)
    return caught.value


def _as_tuple(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """A rune file's family or class atom as a tuple: one name, a list of names, or none."""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(value)


@pytest.fixture(scope="module")
def spec():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SpecWarning)
        return load_default_spec()


def test_loads_the_rune_files(spec):
    assert set(spec.runes) == {path.stem for path in spec_load.DEFAULT_RUNES_DIR.glob("*.yaml")}
    assert set(spec.runes["qsMay"].stances) == {"loop", "grounded-loop"}
    assert set(spec.runes["qsTea"].stances) == {"full", "half"}
    assert spec.runes["qsTea"].stances["half"].traits == ("half",)
    assert spec.runes["qsPea"].stances["half"].traits == ("half",)
    assert spec.runes["qsTea_qsOy"].sequence == ("qsTea", "qsOy")
    assert spec.runes["qsTea_qsOy"].codepoint is None
    assert spec.runes["qsIt"].mono is not None
    assert spec.runes["qsTea_qsOy"].notes is not None


def test_registry_contents(spec):
    registry = spec.registry
    assert registry.heights == {"baseline": 0, "x-height": 5, "y6": 6, "top": 8}
    assert registry.boundary_tokens["zwnj"].codepoint == 0x200C
    assert registry.boundary_tokens["namer-dot"].splits_runs is False
    assert registry.features["ss10"].kind == "taste"
    assert registry.interactions == (("ss03", "ss05"),)
    assert registry.families["qsOoze"].codepoint == 0xE67E
    assert registry.families["qsTea_qsOy"].sequence == ("qsTea", "qsOy")


def test_the_letters_are_the_whole_quikscript_alphabet(spec):
    """The runes with a code point are the 44 Quikscript letters, U+E650 to U+E66C and U+E670 to U+E67E, so the set of characters is complete and a rune file that goes missing fails here instead of narrowing the sweep alphabet."""
    letters = {*range(0xE650, 0xE66D), *range(0xE670, 0xE67F)}
    assert len(letters) == 44
    assert {rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None} == letters


def _resolved_stance_satisfies(expression: dict, rune: model.Rune, stance: model.Stance) -> bool:
    if "can_enter_at" in expression:
        row = stance.surface.entries.get(expression["can_enter_at"])
        return row is not None and row.selectable
    if "can_exit_at" in expression:
        return expression["can_exit_at"] in stance.surface.exits
    if "trait" in expression:
        return expression["trait"] in stance.traits
    if "height_class" in expression:
        if rune.sequence is not None:
            return False
        shapes = {"tall": (9, 0), "short": (6, 0), "deep": (9, -3)}
        return (len(stance.bitmap.rows), stance.bitmap.y_offset) == shapes[expression["height_class"]]
    if "kind" in expression:
        return expression["kind"] == ("letter" if rune.sequence is None else "ligature")
    if "stroke_at" in expression:
        for wanted, rows in (
            (expression["stroke_at"].get("entry"), stance.surface.entries),
            (expression["stroke_at"].get("exit"), stance.surface.exits),
        ):
            if wanted is not None and not any(row.stroke == wanted for row in rows.values()):
                return False
        return True
    if "all" in expression:
        return all(_resolved_stance_satisfies(sub, rune, stance) for sub in expression["all"])
    if "union" in expression:
        return any(_resolved_stance_satisfies(sub, rune, stance) for sub in expression["union"])
    raise ValueError(f"unsupported predicate-class expression {expression!r}")


def test_predicate_class_membership(spec):
    declared = spec_load.yaml_value(spec_load.DEFAULT_REGISTRY_PATH.read_text())["predicate_classes"]
    assert set(spec.registry.predicate_classes) == set(declared)
    for class_name, expression in declared.items():
        derived = {
            rune.name
            for rune in spec.runes.values()
            if any(_resolved_stance_satisfies(expression, rune, stance) for stance in rune.stances.values())
        }
        assert spec.registry.predicate_classes[class_name] == derived, class_name


def test_kind_classes_cover_the_whole_alphabet(spec):
    classes = spec.registry.predicate_classes
    assert classes["runes"] == frozenset(spec.runes)
    assert classes["ligatures"] == frozenset(name for name, rune in spec.runes.items() if rune.sequence)
    assert classes["ligatures"] and classes["ligatures"] < classes["runes"]


def test_group_resolution(spec):
    for path in sorted(spec_load.DEFAULT_RUNES_DIR.glob("*.yaml")):
        raw = spec_load.yaml_value(path.read_text())
        raw_groups = ((raw.get("policy") or {}).get("groups")) or {}
        resolved = spec.runes[raw["rune"]].policy.groups
        assert set(resolved) == set(raw_groups), raw["rune"]
        for group_name, group in raw_groups.items():
            members: set[str] = set()
            for atom in group.get("union") or ():
                families = _as_tuple(atom.get("family"))
                members.update(families)
                members.update(
                    name
                    for name, rune in spec.runes.items()
                    if rune.sequence and rune.sequence[-1] in families
                )
                for klass in _as_tuple(atom.get("class")):
                    members.update(spec.registry.predicate_classes[klass])
            for atom in group.get("minus") or ():
                if atom.get("trait") or atom.get("stance"):
                    continue
                members.difference_update(_as_tuple(atom.get("family")))
                for klass in _as_tuple(atom.get("class")):
                    members.difference_update(spec.registry.predicate_classes[klass])
            assert resolved[group_name] == members, f"{raw['rune']}.{group_name}"


def test_provenance_and_record_parsing(spec):
    index, refuse = next(
        (index, record)
        for index, record in enumerate(spec.runes["qsIt"].policy.refuse)
        if record.entry == "x-height" and record.when.left == Condition(family=("qsIt",))
    )
    assert refuse.kind == "refuse"
    assert refuse.provenance.file == "glyph_data/runes/qsIt.yaml"
    assert refuse.provenance.path == f"policy.refuse[{index}]"
    assert any(
        record.exit == "x-height" and record.by == 1 and record.when.self_entry == "live"
        for record in spec.runes["qsMay"].policy.extend
    )
    assert any(
        record.entry == "x-height"
        and record.by == 1
        and record.when.left
        == Condition(
            family=(
                "qsPea",
                "qsTea",
                "qsThey_qsUtter",
                "qsHe",
                "qsNo",
                "qsLow",
                "qsAt",
                "qsI",
                "qsFoot",
                "qsOut_qsTea",
            )
        )
        for record in spec.runes["qsJai"].policy.contract
    )


def test_scope_condition_parsing(spec):
    row = spec.runes["qsPea"].stances["half"].surface.exits["x-height"]
    assert row.ink_y == 6
    assert row.stub is not None and row.stub.cols == (3,) and row.stub.inks_when == "joined"
    excepted = {Condition(family=(name,)) for name in ("qsTea", "qsDay", "qsFee", "qsYe", "qsNo", "qsOwe")}
    assert any(
        cond.klass == ("can-enter-at-x-height",) and set(cond.except_) == excepted for cond in row.scope
    )
    top = spec.runes["qsTea"].stances["half"].surface.entries["top"]
    assert top.selectable is True
    grounded = spec.runes["qsMay"].stances["grounded-loop"].surface.entries["x-height"]
    assert grounded.joined is None and grounded.joined_x is None
    assert grounded.x == 2
    assert grounded.stub is not None and grounded.stub.cols == (3,) and grounded.stub.inks_when == "unjoined"


def test_unlock_parsing(spec):
    unlocks = spec.runes["qsIt"].stances["sole"].surface.unlocks
    baseline_ss04 = [
        unlock
        for unlock in unlocks
        if unlock.feature == "ss04"
        and unlock.pairing is not None
        and unlock.pairing.entry == "baseline"
        and unlock.pairing.exit == "baseline"
        and unlock.when is not None
        and unlock.when.left is not None
    ]
    assert any(
        not unlock.when.left.family and Condition(family=("qsCheer",)) in unlock.when.left.except_
        for unlock in baseline_ss04
    )
    assert any(
        unlock.when.left.family == ("qsCheer",)
        and unlock.when.right is not None
        and Condition(family=("qsThaw",)) in unlock.when.right.except_
        for unlock in baseline_ss04
    )


def test_the_rune_store_matches_its_ligature_omission_ledger():
    """Every right-facing ligature omission in the checked-in runes is a decision the checked-in ledger lists, and every entry it lists is still one."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SpecWarning)
        load_spec(
            spec_load.DEFAULT_RUNES_DIR,
            spec_load.DEFAULT_REGISTRY_PATH,
            spec_load.DEFAULT_SCHEMA_DIR,
            omissions_path=spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH,
        )


# The source of each language's build program that spells the heights a glyph can join at.
HEIGHT_TABLES = {"rust": "build-rs/src/emit_gpos.rs", "blood": "build-blood/emit_gpos.blood"}


@pytest.mark.parametrize("language", HEIGHT_TABLES)
def test_the_engines_height_tables_are_the_registrys(spec, language):
    """`geometry.HEIGHT_Y` and the build program's `CURS_HEIGHT_YS` copy the registry's `heights:` so they work without a spec; a height edited in one place and not the others fails here."""
    assert geometry.HEIGHT_Y == dict(spec.registry.heights)
    emission = Path(__file__).resolve().parent / HEIGHT_TABLES[language]
    held = re.search(
        r"^pub const CURS_HEIGHT_YS: \[i64; \d+\] = (\[.+?\]);?$", emission.read_text(), re.MULTILINE
    )
    assert held is not None
    assert json.loads(held[1]) == sorted(spec.registry.heights.values())


def test_ligature_transparency_expands_left_facing_family_lists(spec):
    """A family in an entry from-scope or a when.left also matches every registered ligature whose sequence ends in it. Toward-scopes, when.right, and except: lists stay literal, and a ligature's predicate-class membership comes from its own surface. `specificity.rs`'s `a_ligature_family_name_ranks_as_an_ordinary_family` tests that a literal ligature name still outranks an expanded list that contains it."""
    half_from = spec.runes["qsPea"].stances["half"].surface.entries["x-height"].scope
    utter_cond = next(cond for cond in half_from if "qsUtter" in cond.family)
    assert "qsDay_qsUtter" in utter_cond.family
    assert "qsSee_qsUtter" in utter_cond.family

    alt_from = spec.runes["qsUtter"].stances["alternate"].surface.entries["x-height"].scope
    alt_utter_cond = next(cond for cond in alt_from if "qsUtter" in cond.family)
    assert set(alt_utter_cond.family) >= {"qsUtter", "qsDay_qsUtter", "qsSee_qsUtter"}

    follower_prefer = next(
        record for record in spec.runes["qsIt"].policy.prefer if record.id == "withhold-before-no-after-oy"
    )
    assert follower_prefer.when.left is not None
    assert set(follower_prefer.when.left.family) == {"qsOy", "qsTea_qsOy"}
    assert follower_prefer.when.right is not None and follower_prefer.when.right.family == ("qsNo",)

    tea_half_from = spec.runes["qsTea"].stances["half"].surface.entries["x-height"].scope
    assert any(atom.family == ("qsDay_qsUtter",) for cond in tea_half_from for atom in cond.except_)

    assert any(
        record.when.right is not None
        and "qsZoo" in record.when.right.family
        and "qsThey_qsZoo" not in record.when.right.family
        for record in spec.runes["qsPea"].policy.refuse
    )

    classes = spec.registry.predicate_classes
    assert "qsSee_qsUtter" not in classes.get("can-exit-at-baseline", frozenset())
    assert "qsTea_qsOy" in classes.get("can-exit-at-baseline", frozenset())


def _policy_records(spec):
    for rune_name, rune in spec.runes.items():
        for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
            for index, record in enumerate(getattr(rune.policy, kind)):
                yield f"{rune_name}.{kind}[{index}]", record


def _except_entries(condition, found):
    """Appends to `found` every (parent, except entry) pair under one condition, through its then: hops and each entry's own chain."""
    if condition is None:
        return found
    for atom in condition.except_:
        found.append((condition, atom))
        _except_entries(atom, found)
    return _except_entries(condition.then, found)


def test_every_except_entry_names_only_its_parents_families(spec):
    """Checks that every except: entry anywhere in a live record's left or right condition, including one under a then: hop or inside another entry's chain, names only families from its parent's family list when the parent has one. An except: entry tests its parent's slot, so a family its parent does not name can never change what the record matches. engine.rs's `an_except_entry_carrying_a_chain_walks_the_same_tail` and `an_except_entry_carrying_a_four_hop_chain_walks_the_same_tail` test the matcher on entries that carry their own chain over synthetic specs, and `test_right_chain_hops_carried_by_except_count_toward_the_cap` tests that such a chain counts against RIGHT_CHAIN_CAP."""
    pairs = [
        (f"{name} {side}", parent, atom)
        for name, record in _policy_records(spec)
        for side, condition in (("left", record.when.left), ("right", record.when.right))
        for parent, atom in _except_entries(condition, [])
    ]
    assert any(
        parent.family for _name, parent, _atom in pairs
    ), "no live except: entry sits under a parent that names families, so this test checks nothing"
    for name, parent, atom in pairs:
        assert not parent.family or set(atom.family) <= set(parent.family), name


class TestStructureDigest:
    def test_stable_over_an_unchanged_spec(self):
        assert spec_load.spec_structure_digest(MINI_SPEC) == spec_load.spec_structure_digest(MINI_SPEC)

    def test_moves_when_the_alphabet_shrinks(self):
        smaller = replace(
            MINI_SPEC, runes={name: MINI_SPEC.runes[name] for name in list(MINI_SPEC.runes)[:-1]}
        )
        assert spec_load.spec_structure_digest(smaller) != spec_load.spec_structure_digest(MINI_SPEC)

    def test_moves_when_a_predicate_class_gains_a_member(self):
        classes = dict(MINI_SPEC.registry.predicate_classes)
        name, members = next(iter(classes.items()))
        classes[name] = frozenset(members | {"qsSole"})
        widened = replace(MINI_SPEC, registry=replace(MINI_SPEC.registry, predicate_classes=classes))
        assert spec_load.spec_structure_digest(widened) != spec_load.spec_structure_digest(MINI_SPEC)


class TestRuneClosure:
    def test_every_rune_closes_over_itself(self):
        closure = spec_load.rune_closure(MINI_SPEC)
        assert set(closure) == set(MINI_SPEC.runes)
        assert all(name in names for name, names in closure.items())

    def test_a_resolve_against_reference_joins_the_closure(self):
        target = sorted(MINI_SPEC.runes)[0]
        owner = sorted(MINI_SPEC.runes)[1]
        rune = MINI_SPEC.runes[owner]
        record = PolicyRecord(kind="resolve", against=(target, None))
        patched = replace(rune, policy=replace(rune.policy, resolve=(record,)))
        spec = replace(MINI_SPEC, runes={**MINI_SPEC.runes, owner: patched})
        baseline = spec_load.rune_closure(MINI_SPEC)
        assert spec_load.rune_closure(spec)[owner] == baseline[owner] | baseline[target]


def _unlocked(stance: model.Stance, features: frozenset[str]) -> model.Stance:
    """Returns the stance with every unlock whose feature is in `features` applied to its rows, as the engine reads them: an unlocked entry height becomes a selectable row whether or not one is declared, an unlocked exit height becomes a row where none is declared, and a pairing unlock changes no row."""
    entries = dict(stance.surface.entries)
    exits = dict(stance.surface.exits)
    for unlock in stance.surface.unlocks:
        if unlock.feature not in features:
            continue
        if unlock.entry is not None:
            declared = entries.get(unlock.entry)
            entries[unlock.entry] = (
                replace(declared, selectable=True)
                if declared is not None
                else model.SurfaceRow(height=unlock.entry, x=0)
            )
        if unlock.exit is not None and unlock.exit not in exits:
            exits[unlock.exit] = model.SurfaceRow(height=unlock.exit, x=0)
    return replace(stance, surface=replace(stance.surface, entries=entries, exits=exits))


def _capability_powerset(spec: model.ResolvedSpec) -> list[frozenset[str]]:
    features = spec_load.capability_features(spec)
    return [
        frozenset(subset)
        for size in range(len(features) + 1)
        for subset in itertools.combinations(features, size)
    ]


def _configurations(spec: model.ResolvedSpec) -> dict[str, frozenset[str]]:
    """Maps each acceptance configuration's token, and the token for each subset of the capability features, to its feature set."""
    configurations = {config: conform.features_for_config(config) for config in conform.ACCEPTANCE_CONFIGS}
    for subset in _capability_powerset(spec):
        configurations.setdefault("+".join(sorted(subset)) or "default", subset)
    return configurations


def _feature_conditioned_records(spec: model.ResolvedSpec) -> list[tuple[str, str, PolicyRecord]]:
    return [
        (rune.name, kind, record)
        for rune in spec.runes.values()
        for kind in ("refuse", "prefer", "extend", "contract", "resolve")
        for record in getattr(rune.policy, kind)
        if record.when.feature is not None
    ]


def _unlocking_runes(spec: model.ResolvedSpec) -> dict[str, frozenset[str]]:
    """Per feature, the runes some stance of which carries an unlock gated on it."""
    by_feature: dict[str, set[str]] = {}
    for rune in spec.runes.values():
        for stance in rune.stances.values():
            for unlock in stance.surface.unlocks:
                by_feature.setdefault(unlock.feature, set()).add(rune.name)
    return {feature: frozenset(runes) for feature, runes in by_feature.items()}


def _feature_scoped_runes(spec: model.ResolvedSpec) -> dict[str, frozenset[str]]:
    """Per feature, the runes a configuration that includes it can change: the runes that unlock it plus the runes that own a record conditioned on it. A window that contains none of a configuration's runes settles as it does under `default`."""
    scoped = {feature: set(runes) for feature, runes in _unlocking_runes(spec).items()}
    for rune_name, _kind, record in _feature_conditioned_records(spec):
        assert record.when.feature is not None
        scoped.setdefault(record.when.feature, set()).add(rune_name)
    return {feature: frozenset(runes) for feature, runes in scoped.items()}


def _scoped_under(spec: model.ResolvedSpec, features: frozenset[str]) -> frozenset[str]:
    """The runes one configuration can change: those with an unlock or a policy record whose feature is in `features`."""
    return frozenset(
        rune.name
        for rune in spec.runes.values()
        if any(
            unlock.feature in features
            for stance in rune.stances.values()
            for unlock in stance.surface.unlocks
        )
        or any(
            record.when.feature in features
            for kind in ("refuse", "prefer", "extend", "contract", "resolve")
            for record in getattr(rune.policy, kind)
        )
    )


class TestConfigurationBlindness:
    """Tests that a stylistic set can change only unlock rows and feature-conditioned policy records, so everything else the engine reads is identical under every configuration. A configuration-delta enumeration depends on this. `test_ss03_and_ss05_are_the_sets_the_guard_verdict_map_depends_on` in engine/test_settle.py tests the same property for the formation guard."""

    def test_predicate_class_membership_is_identical_under_every_configuration(self, spec):
        """The loader's predicate-class evaluation (`evaluate_predicate_classes` in `engine/spec-rs/src/resolve.rs`) reads only declared rows, never unlocks. This test checks that applying the active unlocks, under each acceptance configuration and each subset of the capability features, derives the same classes. A configuration can change one stance's surface (qsTea.full gains an x-height entry under ss03), but classes are sets of runes and qsTea.half already declares that row, so no rune's membership changes. The test fails if an unlock gives a rune a height that none of its stances declares."""
        declared = spec_load.yaml_value(spec_load.DEFAULT_REGISTRY_PATH.read_text())["predicate_classes"]
        everything = frozenset(spec_load.capability_features(spec))
        assert any(
            _unlocked(stance, everything) != stance
            for rune in spec.runes.values()
            for stance in rune.stances.values()
        ), "the fold has to move some stance for the pin to be able to fail"
        for label, features in _configurations(spec).items():
            for class_name, expression in declared.items():
                derived = {
                    rune.name
                    for rune in spec.runes.values()
                    if any(
                        _resolved_stance_satisfies(expression, rune, _unlocked(stance, features))
                        for stance in rune.stances.values()
                    )
                }
                assert derived == spec.registry.predicate_classes[class_name], (label, class_name)

    def test_feature_conditions_live_on_unlock_rows_and_on_refuse_and_extend_records_only(self, spec):
        """Checks that refuse and extend are the only record kinds that read a feature, so no prefer does, that an unlock's own `when:` never names one (its `feature` is the condition), and that every feature named anywhere is registered. The extend records are the by-1 x-height extensions toward ·Tea under ss03, such as ·Fee's, and the refuse is ·May's baseline exit toward ·Tea under ss03. `Condition` has no feature field, so a scope (`from:`, `toward:`) or a left or right condition cannot read one."""
        conditioned = _feature_conditioned_records(spec)
        assert {kind for _rune, kind, _record in conditioned} == {"refuse", "extend"}
        assert {record.when.feature for _rune, kind, record in conditioned if kind == "refuse"} == {"ss03"}
        extends = {
            (rune_name, record.exit, record.by, record.when.right.family if record.when.right else ())
            for rune_name, kind, record in conditioned
            if kind == "extend"
        }
        assert ("qsFee", "x-height", 1, ("qsTea",)) in extends
        assert {record.when.feature for _rune, kind, record in conditioned if kind == "extend"} == {"ss03"}
        assert not any(
            unlock.when is not None and unlock.when.feature is not None
            for rune in spec.runes.values()
            for stance in rune.stances.values()
            for unlock in stance.surface.unlocks
        )
        named = {record.when.feature for _rune, _kind, record in conditioned} | set(_unlocking_runes(spec))
        assert named <= set(spec.registry.features)
        assert not hasattr(Condition(), "feature")

    def test_every_feature_gated_record_is_confined_to_the_runes_its_feature_renames(self, spec):
        """`make conform-deep` shapes ss03, ss05 and ss03+ss05 only over the texts that name ·Tea, ss04 only over the texts that name ·It, and ss07 only over the texts that name ·Owe, the runes each renames (`deep_sweep.sweep_triggers`), because in a text without that rune they settle and shape as `default` does. That holds while every record gated on a feature belongs to a rune the feature renames or is confined to one by its right slot (`conform.unconfined_feature_records`). The sweep checks it at plan time and shapes every text of a configuration that fails it; this pins it on the real spec, so a record that breaks it fails here instead of slowing the sweep."""
        assert _feature_conditioned_records(spec)
        for config in conform.SETTLEMENT_CONFIGS:
            assert conform.unconfined_feature_records(spec, config) == (), config
        assert {config: conform.renamed_runes(spec, config) for config in conform.SETTLEMENT_CONFIGS} == {
            "default": frozenset(),
            "ss03": {"qsTea"},
            "ss04": {"qsIt"},
            "ss05": {"qsTea"},
            "ss03+ss05": {"qsTea"},
            "ss07": {"qsOwe"},
        }

    def test_a_feature_condition_names_one_feature(self):
        """A `when.feature` is one tag, not a list: the schema's `featureTag` is a string, so no record can apply only when two sets are both on. That is why the runes a joint configuration can change are the union of the runes its members can change."""
        schema = json.loads((spec_load.DEFAULT_SCHEMA_DIR / "rune.schema.json").read_text())
        assert schema["$defs"]["featureTag"]["type"] == "string"
        assert schema["$defs"]["when"]["properties"]["feature"] == {"$ref": "#/$defs/featureTag"}
        assert schema["$defs"]["unlock"]["properties"]["feature"]["$ref"] == "#/$defs/featureTag"

    def test_each_interaction_is_covered_by_the_union_of_its_members_unlocking_runes(self, spec):
        """`features.interactions` in glyph_data/script.yaml names the set combinations the acceptance matrix enumerates together. For each one, every member is a capability feature some rune unlocks, the joint token is an acceptance configuration, the runes the joint configuration can change are the union of the runes each member can change, and the members unlock at least one rune in common (qsTea's full stance has both the ss03 x-height entry and the ss05 both-baseline pairing). Conversely, every pair of capability features that unlock a rune in common must be a declared interaction, so the acceptance matrix covers every interacting pair."""
        unlocking = _unlocking_runes(spec)
        scoped = _feature_scoped_runes(spec)
        capability = [tag for tag, info in spec.registry.features.items() if info.kind == "capability"]
        assert set(unlocking) <= set(spec_load.capability_features(spec)) <= set(capability)
        assert spec.registry.interactions
        for group in spec.registry.interactions:
            assert all(member in unlocking for member in group), group
            token = "+".join(sorted(group))
            assert token in conform.ACCEPTANCE_CONFIGS
            assert conform.features_for_config(token) == frozenset(group)
            assert _scoped_under(spec, frozenset(group)) == frozenset().union(
                *(scoped[member] for member in group)
            )
            assert frozenset.intersection(*(unlocking[member] for member in group)), group
        for config in conform.ACCEPTANCE_CONFIGS:
            features = conform.features_for_config(config)
            assert _scoped_under(spec, features) == frozenset().union(
                *(scoped.get(feature, frozenset()) for feature in features)
            ), config
        interacting = {
            (first, second)
            for first, second in itertools.combinations(sorted(unlocking), 2)
            if unlocking[first] & unlocking[second]
        }
        assert {tuple(sorted(group)) for group in spec.registry.interactions} == interacting


def test_each_ligature_stance_records_the_trailing_stance_it_takes_kern_records_from(spec):
    assert dict(spec.runes["qsDay_qsUtter"].kern.inherits) == {"full": "mono", "half": "mono"}
    assert dict(spec.runes["qsThey_qsZoo"].kern.inherits) == {"sole": "half"}
    assert dict(spec.runes["qsOut_qsTea"].kern.inherits) == {}
    assert all(not rune.kern.inherits for rune in spec.runes.values() if rune.sequence is None)


def test_the_default_dump_is_the_dump_of_the_spec_the_loader_rebuilds(spec):
    """`default_dump`, the dump the explain and probe command lines hand `ams-build`, is byte for byte the dump `kernel_io` writes for the spec `load_spec` rebuilds from the same load, and the switch narrows it only when asked to."""
    assert spec_load.default_dump(switch=False) == kernel_io.spec_bytes(spec)


def test_the_switch_reaches_the_binary(spec, monkeypatch):
    """`load_default_spec` hands the alphabet switch to the binary as `--runes=`, which narrows the whole store's spec as `narrowed` does, and refuses a ligature without its components; `default_dump` follows the switch only with `switch` set."""
    monkeypatch.setenv(spec_load.RUNES_ENV, "qsTea, qsUtter,qsDay_qsUtter,qsDay")
    small = load_default_spec()
    expected = spec_load.narrowed(spec, ["qsDay", "qsDay_qsUtter", "qsTea", "qsUtter"])
    assert small.narrowed and list(small.runes) == list(expected.runes)
    assert small == expected
    assert spec_load.default_dump(switch=True) == kernel_io.spec_bytes(expected)
    assert spec_load.default_dump(switch=False) == kernel_io.spec_bytes(spec)
    monkeypatch.setenv(spec_load.RUNES_ENV, "qsDay,qsDay_qsUtter")
    with pytest.raises(SpecError, match="names ligatures without every component they name: qsDay_qsUtter"):
        load_default_spec()
    monkeypatch.setenv(spec_load.RUNES_ENV, " , ")
    with pytest.raises(SpecError, match="names no runes") as caught:
        load_default_spec()
    assert caught.value.issues == (spec_load.SpecIssue(spec_load.RUNES_ENV, "", "names no runes"),)


def test_a_refused_store_raises_every_issue_with_its_file_path_and_line(tmp_path):
    """A store the loader refuses raises `SpecError` with each issue's file, path, line and message, in the loader's order, and its text is the issues' lines."""
    it = MINIMAL_RUNE.replace("motion: sole", "motion: pole")
    may = MINIMAL_RUNE.replace("rune: qsIt", "rune: qsMay").replace("{x: 0}", "{x: 0, anchor: 3}")
    error = load_tmp_error(tmp_path, {"qsIt": it, "qsMay": may})
    assert len(error.issues) >= 2
    assert all(isinstance(issue, spec_load.SpecIssue) and issue.message for issue in error.issues)
    assert str(error) == "\n".join(str(issue) for issue in error.issues)
    assert {(Path(issue.file).name, issue.path) for issue in error.issues} >= {
        ("qsMay.yaml", "stances.sole.surface.entries.baseline.anchor")
    }
    anchor = next(issue for issue in error.issues if issue.path.endswith(".anchor"))
    assert anchor.line == may.splitlines().index("        baseline: {x: 0, anchor: 3}") + 1


def test_a_set_only_a_when_names_is_a_capability_feature(tmp_path):
    """The features a settlement reads are the sets an unlock is gated on and the ones a `when:` names, an unlock's or any policy record's, so the guard quantifies over a set that no unlock names."""
    spec = load_tmp_spec(tmp_path, {"qsIt": MINIMAL_RUNE})
    it = spec.runes["qsIt"]
    named = model.When(feature="ss04")

    def features(rune: model.Rune) -> list[str]:
        return spec_load.capability_features(replace(spec, runes={"qsIt": rune}))

    assert features(it) == []
    for kind in ("refuse", "prefer", "extend", "contract", "resolve"):
        record = model.PolicyRecord(kind=kind, when=named)
        assert features(replace(it, policy=replace(it.policy, **{kind: (record,)}))) == ["ss04"], kind
    sole = it.stances["sole"]
    unlock = model.Unlock(feature="ss05", exit="x-height", when=named)
    unlocking = replace(sole, surface=replace(sole.surface, unlocks=(unlock,)))
    assert features(replace(it, stances={"sole": unlocking})) == ["ss04", "ss05"]


def test_a_warning_comes_through_as_a_spec_warning(tmp_path):
    """Each warning the load gives is raised as a `SpecWarning` in the loader's order, beside a spec that loads."""
    with pytest.warns(SpecWarning) as caught:
        loaded = load_tmp_spec(tmp_path, {"qsIt": MINIMAL_RUNE + PAIRING_WARNING})
    assert list(loaded.runes) == ["qsIt"]
    assert [entry.category for entry in caught] == [SpecWarning] * len(caught)
    assert all(str(entry.message) for entry in caught)


def test_a_failure_other_than_a_spec_error_is_raised_as_python_raises_it(tmp_path):
    """A registry that is missing raises `FileNotFoundError`, and a rune file that is not UTF-8 a `ValueError`, each with the loader's text."""
    runes_dir, _registry = write_spec(tmp_path, {"qsIt": MINIMAL_RUNE})
    with pytest.raises(FileNotFoundError, match="No such file or directory"):
        load_spec(runes_dir, tmp_path / "missing.yaml", spec_load.DEFAULT_SCHEMA_DIR)
    (runes_dir / "qsIt.yaml").write_bytes(b"rune: qs\xffIt\n")
    with pytest.raises(ValueError):
        load_spec(runes_dir, tmp_path / "script.yaml", spec_load.DEFAULT_SCHEMA_DIR)


def test_a_binary_that_answers_otherwise_is_a_run_error(monkeypatch):
    """An answer that is not the loader's document, or an exit the loader never gives, is a `spec_exec.SpecRunError`, never a spec."""
    answers = iter(
        [
            spec_exec.Answer(0, json.dumps({"format": "other"}), ""),
            spec_exec.Answer(2, "", "ams-spec: usage"),
        ]
    )
    monkeypatch.setattr(spec_exec, "run", lambda *_arguments, **_rest: next(answers))
    monkeypatch.setattr(spec_exec, "ensure_built", lambda: None)
    with pytest.raises(spec_exec.SpecRunError, match="something other than"):
        load_default_spec()
    with pytest.raises(spec_exec.SpecRunError, match="exited 2"):
        load_default_spec()


def test_the_arguments_name_every_input_and_the_ledger_only_for_the_checkouts_store(tmp_path):
    """`load_arguments` names the store, the registry, the schemas, the glyph file and the root, holds the checkout's own store to its ledger when none is given and any other store to none, and narrows with `--runes=` only when asked to."""
    own = spec_load.load_arguments(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )
    assert own == [
        str(spec_load.DEFAULT_RUNES_DIR),
        str(spec_load.DEFAULT_REGISTRY_PATH),
        str(spec_load.DEFAULT_SCHEMA_DIR),
        f"--glyphs={spec_load.DEFAULT_KERN_GLYPHS_PATH}",
        f"--root={spec_load.REPO_ROOT}",
        f"--omissions={spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH}",
    ]
    other = spec_load.load_arguments(tmp_path, tmp_path / "script.yaml", tmp_path, runes="qsDay")
    assert other[-2:] == ["--no-omissions", "--runes=qsDay"]
    ledger = tmp_path / "ledger.yaml"
    assert (
        spec_load.load_arguments(tmp_path, tmp_path, tmp_path, omissions_path=ledger)[-1]
        == f"--omissions={ledger}"
    )


def _command_line(tmp_path: Path, command: str, rune: str) -> list[str]:
    """`command` over a store of the one rune ·It, as `rune` writes it."""
    runes_dir, registry = write_spec(tmp_path, {"qsIt": rune})
    schemas = str(spec_load.DEFAULT_SCHEMA_DIR)
    return [
        command,
        str(runes_dir),
        str(registry),
        schemas,
        "--glyphs=none.yaml",
        f"--root={tmp_path}",
        "--no-omissions",
    ]


def test_the_binary_ends_with_its_status_and_each_stream_holds_its_own_text(tmp_path):
    """A store that loads is its document on stdout and exit 0, with its warnings on stderr; a refused store is its issues on stderr and exit 1, or for `load` a document on stdout and nothing on stderr; a usage mistake is the mistake and the usage on stderr and exit 2."""
    spec_exec.ensure_built()
    dumped = spec_exec.run(_command_line(tmp_path, "dump", MINIMAL_RUNE + PAIRING_WARNING))
    assert dumped.returncode == 0
    assert list(json.loads(dumped.stdout)["runes"]) == ["qsIt"]
    assert re.fullmatch(r"warning: runes/qsIt\.yaml: .+ the pairing is vacuous\n", dumped.stderr)
    read = spec_exec.run(["read-yaml"], stdin=b'["a: 1\\n"]')
    assert read == spec_exec.Answer(0, '{"format":"ams-spec-yaml/1","texts":[{"documents":[{"a":1}]}]}\n', "")

    broken = MINIMAL_RUNE.replace("motion: sole", "motion: pole")
    refused = spec_exec.run(_command_line(tmp_path, "dump", broken))
    loaded = spec_exec.run(_command_line(tmp_path, "load", broken))
    assert (loaded.returncode, loaded.stderr) == (1, "")
    message = json.loads(loaded.stdout)["error"]["message"]
    assert message.startswith("runes/qsIt.yaml:")
    assert refused == spec_exec.Answer(1, "", f"{message}\n")

    for arguments, mistake in (
        ([], "no subcommand"),
        (["bogus"], 'unknown subcommand "bogus"'),
        (["read-yaml", "extra"], "read-yaml takes no arguments"),
        (_command_line(tmp_path, "dump", MINIMAL_RUNE)[:-1], "dump needs exactly one of --omissions="),
    ):
        answer = spec_exec.run(arguments)
        assert (answer.returncode, answer.stdout) == (2, "")
        assert answer.stderr.startswith(f"ams-spec: {mistake}")
        assert "\nusage: ams-spec " in answer.stderr


@pytest.mark.parametrize("command", ["dump", "kern", "extras", "load", "read-yaml", "read-glyph-files"])
def test_an_answer_that_cannot_be_written_is_a_failure(tmp_path, command):
    """A stdout that nothing reads ends the binary with exit 1, not with success and not by a signal."""
    spec_exec.ensure_built()
    arguments = [command] if command.startswith("read-") else _command_line(tmp_path, command, MINIMAL_RUNE)
    reader, writer = os.pipe()
    os.close(reader)
    try:
        ended = subprocess.run(
            [spec_exec.BINARY, *arguments], input=b"[]", stdout=writer, stderr=subprocess.PIPE
        )
    finally:
        os.close(writer)
    assert (ended.returncode, ended.stderr) == (1, b"")


def test_an_argument_that_is_not_unicode_is_a_usage_mistake():
    spec_exec.ensure_built()
    ended = subprocess.run([os.fsencode(spec_exec.BINARY), b"dump", b"runes\xff"], capture_output=True)
    assert (ended.returncode, ended.stdout) == (2, b"")
    assert ended.stderr.startswith(b"ams-spec: an argument is not valid Unicode\nusage: ")


def test_read_yaml_reads_as_the_loader_reads():
    """`read_yaml` gives each text's documents as the loader's reader reads them, YAML 1.2 forms as strings and keys as JSON writes them, or the reader's refusal with its line; `yaml_value` gives one text's value or raises the refusal."""
    read = spec_load.read_yaml(
        ["a: [1, 0x10, yes]\n", "", "a: 1\na: 2\n", "a: 010\n", "{1: a, 2: b}\n", "a: [1, 0x10, yes]\r\n"]
    )
    assert read[0] == [{"a": [1, 16, "yes"]}]
    assert read[1] == []
    assert isinstance(read[2], spec_load.YamlRefused) and read[2].line == 2
    assert isinstance(read[3], spec_load.YamlRefused) and "leading zero" in str(read[3])
    assert read[4] == [{"1": "a", "2": "b"}]
    assert read[5] is read[0]
    assert spec_load.yaml_value("a: b\r\n") == {"a": "b"}
    assert spec_load.yaml_value("# nothing\n") is None
    assert spec_load.yaml_values(["a: 1\n", "b: 2\n"]) == [{"a": 1}, {"b": 2}]
    with pytest.raises(spec_load.YamlRefused):
        spec_load.yaml_value("a: !!str 1\n")
    with pytest.raises(spec_load.YamlRefused):
        spec_load.yaml_values(["a: 1\n", "a: !!str 1\n"])


def test_read_glyph_files_reads_as_the_font_compile_reads():
    """`read_glyph_files` gives each text's documents, every float as it is written, and the glyph records that share a bitmap, or the reader's refusal with its line."""
    shared, version, twice, padded = spec_load.read_glyph_files(
        [
            "glyphs:\n  acute: {bitmap: &A ['#']}\n  grave: {bitmap: ['#']}\n  uni0301: {bitmap: *A}\n",
            "metadata: {version: 17.100}\n---\nmetadata: {}\n",
            "a: 1\na: 2\n",
            "a: 011\n",
        ]
    )
    rows = {"bitmap": ["#"]}
    assert shared == spec_load.GlyphFileRead(
        [{"glyphs": {"acute": rows, "grave": rows, "uni0301": rows}}], [[["acute", "uni0301"]]]
    )
    assert version == spec_load.GlyphFileRead(
        [{"metadata": {"version": [17.1, "17.100"]}}, {"metadata": {}}], [[], []]
    )
    assert isinstance(twice, spec_load.YamlRefused) and twice.line == 2
    assert isinstance(padded, spec_load.YamlRefused) and "leading zero" in str(padded)


def test_read_yaml_reads_the_texts_it_has_not_read_in_one_process(monkeypatch):
    """The texts a process has not read before are read in one run of the binary, and a text read before costs none; a text one reader has read is unread to the other."""
    runs: list[list[str]] = []
    run = spec_exec.run

    def counting(arguments, **rest):
        runs.append(list(arguments))
        return run(arguments, **rest)

    monkeypatch.setattr(spec_exec, "run", counting)
    fresh = [f"read_yaml_batch_{os.getpid()}_{index}: {index}\n" for index in range(3)]
    spec_load.read_yaml(fresh)
    assert runs == [["read-yaml"]]
    spec_load.read_yaml(fresh[1:])
    assert runs == [["read-yaml"]]
    spec_load.read_glyph_files(fresh)
    spec_load.read_glyph_files(fresh[:2])
    assert runs == [["read-yaml"], ["read-glyph-files"]]
