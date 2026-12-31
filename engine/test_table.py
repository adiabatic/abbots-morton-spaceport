"""Tests the decision and join tables the kernel builds from the mini fixture spec, each configuration's built alone (`table_runs.build_alone`, through `build_tables` here) and the table `every-set` (`table_runs.build_every_set`): the enumeration's shape, rule ordering, joint flags, per-configuration differences, the deep-class collapse, stable TSV output, that every-set's rules answer its own rows, and that rewording a refusal's `why` changes no table. A refusal's `why` is the only rune prose the kernel reads, and only the ranking shows it.

The kernel builds every table here, and every check is an independent Python reading of it. `replay` implements first-match-wins separately from the kernel, so it can catch a fold mistake that the fold's own replay (`replay_rows` in `engine/kernel-blood/first_rows.blood`) shares. Claims that need the enumerated rows the artifacts drop, or a fold to mutate, are tested in the kernel's package, in `engine/kernel-blood/first_rows_tests.blood`, `enumerate_tests.blood`, `grain_tests.blood`, `fold_tests.blood`, `rulefold_tests.blood` and `table_replay_tests.blood`, and for E-UNACCEPTED-EXIT in `engine_commit_tests.blood`.

The depth-3 and depth-4 classes run over synthetic ·Tea chains that `tea_chain_spec` adds to the mini spec, because the fixture has no chain of its own. The kernel checks the live alphabet's own chain records at every table build.
"""

import dataclasses

import pytest

from engine.fixtures import builder_runs, table_readings, table_runs
from engine.fixtures.table_readings import BOUNDARYISH, BOUNDARY_LOOKAHEAD_CLASS, NA_LABEL
from engine.pipeline import fixtures, kernel_io, model, table
from engine.pipeline.model import feature_config_token
from engine.pipeline.table import JoinRow
from engine.tools import ams_program

SPEC = fixtures.mini_spec()


def build_tables(
    spec: model.ResolvedSpec, features: frozenset[str]
) -> tuple[table.DecisionTable, table.JoinTable]:
    """The decision and join tables of the configuration `features` turn on, built alone (`table_runs.build_alone`)."""
    config = feature_config_token(features)
    return table_runs.build_alone(spec, [config])[config]


def tea_chain_spec(reach):
    """Returns the mini spec with a synthetic `then:` chain added to ·Tea, because the fixture has none of its own (see the `fixtures.py` docstring). ·Tea gets an absolute-mode prefer for its `half` stance whose right condition reads ·May in the first `reach` lookahead slots and ·It in the next one. So ·Tea's outcome depends on the raw token `reach + 1` slots to the right. `TestDepthThreeTablesSynthetic` uses `reach=2` and `TestDepthFourTablesSynthetic` uses `reach=3`."""
    spec = fixtures.mini_spec()
    tea = spec.runes["qsTea"]
    chain = model.Condition(family=("qsIt",))
    for _ in range(reach):
        chain = model.Condition(family=("qsMay",), then=chain)
    record = model.PolicyRecord(kind="prefer", stance="half", mode="absolute", when=model.When(right=chain))
    runes = dict(spec.runes)
    runes["qsTea"] = dataclasses.replace(tea, policy=dataclasses.replace(tea.policy, prefer=(record,)))
    return dataclasses.replace(spec, runes=runes)


@pytest.fixture(scope="module")
def default_tables():
    return build_tables(SPEC, frozenset())


@pytest.fixture(scope="module")
def ss03_tables():
    return build_tables(SPEC, frozenset({"ss03"}))


def test_every_set_rules_answer_its_own_rows():
    """The table `every-set`'s rules answer each of its rows under first-match-wins, and each rule is the first match for some row (`replay`), as each configuration's table built alone does below."""
    decision, joins = table_runs.build_every_set(SPEC)
    replay(decision)
    assert joins.config == table.TABLE and decision.combinations.sets == joins.sets
    assert all(row.under for row in joins.rows)


def replay(decision):
    """Replays every expanded row against the kernel's ordered rules under first-match-wins, and asserts that the rules predict each row's outcome and that every rule is the first match for some row. The kernel checks the same two claims as it folds (`replay_rows` and `check_reached` in `engine/kernel-blood/first_rows.blood`, over one left per block). This implementation is independent, so a fold that derived wrong rules and replayed them with the same mistake would pass its own check and fail this one. It replays the whole table at label grain, which a fixture can afford and a live configuration cannot. The kernel replays a subset of these rows, so a rule it found first for some row is first here too."""
    rules_by_input: dict[str, list] = {}
    for position, rule in enumerate(decision.rules):
        rules_by_input.setdefault(rule.input_glyph, []).append((position, rule))
    failures = []
    first: set[int] = set()
    for row in decision.expanded_transitions():
        predicted = row.input_glyph
        for position, rule in rules_by_input.get(row.input_glyph, ()):
            if rule.backtrack is not None and row.left not in rule.backtrack:
                continue
            if rule.look1 is not None and row.right1 not in rule.look1:
                continue
            if rule.look2 is not None and row.right2 not in rule.look2:
                continue
            if rule.look3 is not None and row.right3 not in rule.look3:
                continue
            if rule.look4 is not None and row.right4 not in rule.look4:
                continue
            predicted = rule.outcome
            first.add(position)
            break
        if predicted != row.outcome:
            failures.append((row.key, row.outcome, predicted))
    assert not failures, "; ".join(
        f"{key}: settlement says {expected}, rules say {predicted}"
        for key, expected, predicted in failures[:5]
    )
    unreachable = [position for position in range(len(decision.rules)) if position not in first]
    assert first == set(range(len(decision.rules))), "; ".join(
        f"no replayed row first-matches {rule.input_glyph} "
        f"{(rule.backtrack, rule.look1, rule.look2, rule.look3, rule.look4)} -> {rule.outcome}"
        for rule in (decision.rules[position] for position in unreachable[:5])
    )


def test_the_ordered_rules_predict_every_enumerated_row(default_tables):
    decision, _joins = default_tables
    replay(decision)
    assert decision.rules
    assert decision.transitions


def test_reachable_cells_cover_the_known_settlements(default_tables):
    decision, _joins = default_tables
    labels = {
        f"{cell.rune}.{cell.stance}" + ("." + ".".join(cell.adjustments) if cell.adjustments else "")
        for cell in decision.reachable_cells()
    }
    assert any(label.startswith("qsTea.half") for label in labels)
    assert any(label.startswith("qsPea.half") for label in labels)
    assert any("locked" in label for label in labels)


def test_transition_outcomes_match_settlement_examples(default_tables):
    decision, _joins = default_tables
    by_key = {row.key: row for row in decision.transitions}
    row = by_key[("qsIt", "#EDGE", "qsMay", "#EDGE", "#NA", "#NA")]
    assert row.outcome == "qsIt.sole.ex-y0"
    row = by_key[("qsTea", "#EDGE", "qsIt", "#EDGE", "#NA", "#NA")]
    assert row.outcome == "qsTea.half.ex-y5"
    row = by_key[("qsTea.noentry", "uni200C", "qsIt", "#EDGE", "#NA", "#NA")]
    assert row.outcome == "qsTea.half.ex-y5.locked"


def test_every_input_after_a_zwnj_is_its_lock_output(default_tables):
    """The ZWNJ lock replaces every rune, so a row whose left is the ZWNJ has a lock output as its input and no other row does, and a lock output's rules carry no backtrack. Only a rune with an entry settles there to a `locked` cell: the ligature without one settles from its lock output to the cell it takes at the start of a text."""
    decision, _joins = default_tables
    after = {row.input_glyph for row in decision.transitions if row.left == "uni200C"}
    assert after == {f"{name}.noentry" for name in SPEC.runes}
    assert all(row.left == "uni200C" for row in decision.transitions if row.input_glyph.endswith(".noentry"))
    assert all(rule.backtrack is None for rule in decision.rules if rule.input_glyph.endswith(".noentry"))
    assert not any("uni200C" in (rule.backtrack or ()) for rule in decision.rules)
    by_key = {row.key: row for row in decision.transitions}
    assert not any(stance.surface.entries for stance in SPEC.runes["qsTea_qsOy"].stances.values())
    for rights in {row.key[2:] for row in decision.transitions if row.input_glyph == "qsTea_qsOy.noentry"}:
        locked = by_key[("qsTea_qsOy.noentry", "uni200C", *rights)]
        assert "locked" not in locked.outcome.split(".")
        assert locked.outcome == by_key[("qsTea_qsOy", "#EDGE", *rights)].outcome


def test_formation_impossible_windows_are_excluded(default_tables):
    decision, _joins = default_tables
    for row in decision.transitions:
        assert not (row.input_glyph.split(".")[0] == "qsTea" and row.right1 == "qsOy")
        assert not (row.right1 == "qsTea" and row.right2 == "qsOy")


def test_boundary_rows_lead_their_groups(default_tables):
    # Within one (input, backtrack) group, a boundary rule (uni200C explicit in its first lookahead class) precedes every letter-lookahead rule, and the fallback with no lookahead comes last.
    decision, _joins = default_tables
    groups: dict[tuple, list] = {}
    for rule in decision.rules:
        groups.setdefault((rule.input_glyph, rule.backtrack), []).append(rule)
    for rules in groups.values():
        boundary_positions = [
            i for i, rule in enumerate(rules) if rule.look1 == BOUNDARY_LOOKAHEAD_CLASS and rule.look2 is None
        ]
        letter_positions = [
            i
            for i, rule in enumerate(rules)
            if rule.look1 is not None and rule.look1 != BOUNDARY_LOOKAHEAD_CLASS
        ]
        fallback_positions = [i for i, rule in enumerate(rules) if rule.look1 is None and rule.look2 is None]
        if boundary_positions and letter_positions:
            assert boundary_positions[0] < letter_positions[0]
        if fallback_positions:
            assert fallback_positions[-1] == len(rules) - 1


def test_ss04_joins_it_at_the_baseline_on_both_sides_after_day(default_tables):
    """·It's ss04 unlock of the baseline/baseline pairing requires `left: qsDay`, so it takes effect only in a spec that has ·Day, which the fixture spec does. The test reads `expanded_transitions`, so it compares window rows however deep classes group them. With ss04 on, every row whose outcome changes is an ·It row after a ·Day cell and changes to the ·It joined at the baseline on both sides, every row the table gains has that ·It as its left, no row or outcome is lost, and the deep classes are unchanged."""
    decision, _joins = default_tables
    ss04_decision, _ss04_joins = build_tables(SPEC, frozenset({"ss04"}))
    replay(ss04_decision)
    both_sides_baseline = "qsIt.sole.en-y0.ex-y0.ex-ext-1"
    default_outcomes = {row.outcome for row in decision.transitions}
    assert {row.outcome for row in ss04_decision.transitions} - default_outcomes == {both_sides_baseline}
    assert not default_outcomes - {row.outcome for row in ss04_decision.transitions}
    base = {row.key: row.outcome for row in decision.expanded_transitions()}
    rows = list(ss04_decision.expanded_transitions())
    moved = [row for row in rows if row.key in base and base[row.key] != row.outcome]
    gained = [row for row in rows if row.key not in base]
    assert moved and gained
    assert {row.input_glyph for row in moved} == {"qsIt"}
    assert all(row.left.startswith("qsDay.") for row in moved)
    assert {row.outcome for row in moved} == {both_sides_baseline}
    assert {row.left for row in gained} == {both_sides_baseline}
    assert not set(base) - {row.key for row in rows}
    assert ss04_decision.deep_classes == decision.deep_classes


def test_ss03_table_differs_and_validates(ss03_tables):
    decision, _joins = ss03_tables
    replay(decision)
    outcomes = {row.outcome for row in decision.transitions}
    assert "qsTea.half.en-y5" in outcomes


def test_join_rows_carry_junction_and_summed_extension(default_tables):
    _decision, joins = default_tables
    assert (
        JoinRow(
            left="qsMay.loop.ex-y5.ex-ext-1",
            right="qsIt.sole.en-y5",
            junction="x-height",
            extension=1,
            under=1,
        )
        in joins.rows
    )
    assert (
        JoinRow(
            left="qsTea.full.ex-y0",
            right="qsMay.loop.en-y0.en-ext-1",
            junction="baseline",
            extension=1,
            under=1,
        )
        in joins.rows
    )
    assert any(row.junction == "break" and row.extension == 0 for row in joins.rows)


def test_tsv_artifacts_are_diff_stable(default_tables, tmp_path):
    decision, joins = default_tables
    first = tmp_path / "settlement-a.tsv"
    second = tmp_path / "settlement-b.tsv"
    decision.write_tsv(first)
    decision.write_tsv(second)
    assert first.read_text() == second.read_text()
    joins_path = tmp_path / "joins.tsv"
    joins.write_tsv(joins_path)
    lines = joins_path.read_text().splitlines()
    assert lines[1] == "left\tright\tjunction\textension\tunder"
    assert lines[2:] == sorted(lines[2:])


def test_joint_rows_accessor(default_tables):
    decision, _joins = default_tables
    joints = decision.joint_rows()
    assert isinstance(joints, frozenset)
    for index in joints:
        assert decision.rules[index].joint


def test_cited_provenance_records_demonstrably_firing_policy(default_tables, ss03_tables):
    decision, _joins = default_tables
    # qsTea's refusal of a baseline entry into full ·Tea fires only inside the lookahead closure (it keeps an entered ·It·Tea broken), so its citation shows that firings inside the closure are recorded as well as direct-window ones.
    assert "glyph_data/runes/qsTea.yaml:policy.refuse[0]" in decision.cited_provenance
    # qsMay's first exit extension produces ex-ext-1 on ·May·It in the default configuration; qsIt's entry extension after halves produces en-ext-1 on ·Tea·It.
    assert "glyph_data/runes/qsMay.yaml:policy.extend[0]" in decision.cited_provenance
    assert "glyph_data/runes/qsIt.yaml:policy.extend[0]" in decision.cited_provenance
    ss03_decision, _ss03_joins = ss03_tables
    # The ss03-gated reach toward half-·Tea and the half-·Tea entry unlock fire only under ss03.
    assert "glyph_data/runes/qsMay.yaml:policy.extend[1]" in ss03_decision.cited_provenance
    assert "glyph_data/runes/qsMay.yaml:policy.extend[1]" not in decision.cited_provenance
    assert "glyph_data/runes/qsTea.yaml:stances.half.surface.unlocks[0]" in ss03_decision.cited_provenance


def test_cap_and_slot_arity_are_tied():
    table._assert_window_arity(model.RIGHT_WINDOW_SLOTS)
    with pytest.raises(AssertionError):
        table._assert_window_arity(model.RIGHT_WINDOW_SLOTS + 1)


class TestDepthThreeTablesSynthetic:
    """Tests the lazily enumerated third lookahead slot over the reach-2 chain from `tea_chain_spec`: ·Tea's windows split the third slot only where the chain reads it, the split rows compile to three-slot rules ordered ahead of their shallower fallbacks, and `replay` passes with the extra slot. The live alphabet's own depth-3 and depth-4 chain records are checked in the kernel at every `run_build` table build: a prefer conflict raises E-INCOMPARABLE or E-AMBIGUOUS, `replay_rows` checks first-match-wins, and either failure reaches Python as a `KernelRunError`."""

    @pytest.fixture(scope="class")
    def synthetic_spec(self):
        return tea_chain_spec(2)

    @pytest.fixture(scope="class")
    def synthetic_decision(self, synthetic_spec):
        decision, _joins = build_tables(synthetic_spec, frozenset())
        return decision

    def test_look3_enumerated_lazily(self, synthetic_decision):
        """The third slot is split only behind two letters, and some of ·Tea's windows split it."""
        saw_enumerated = False
        for row in synthetic_decision.transitions:
            if row.right1 in BOUNDARYISH or row.right2 in BOUNDARYISH:
                assert row.right3 == NA_LABEL, row.key
            elif row.input_glyph.split(".")[0] == "qsTea" and row.right3 != NA_LABEL:
                saw_enumerated = True
        assert saw_enumerated

    def test_the_split_windows_are_the_chains_own(self, synthetic_decision):
        """The chain reads ·May in the first two lookahead slots, so only ·Tea windows with ·May in both should split the third slot. This checks that the enumeration is lazy as well as correct."""
        for row in synthetic_decision.transitions:
            if row.input_glyph.split(".")[0] != "qsTea":
                continue
            if row.right3 != NA_LABEL:
                assert (row.right1, row.right2) == ("qsMay", "qsMay"), row.key

    def test_hard_invariants_hold_with_the_third_slot(self, synthetic_decision):
        replay(synthetic_decision)

    def test_it_window_rule_and_ordering(self, synthetic_decision):
        rules = [rule for rule in synthetic_decision.rules if rule.input_glyph == "qsTea"]
        it_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 == ("qsIt",)
        )
        assert rules[it_index].outcome == "qsTea.half"
        boundary3_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 == BOUNDARY_LOOKAHEAD_CLASS
        )
        fallback_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 is None
        )
        assert rules[boundary3_index].outcome == "qsTea.full.ex-y0"
        assert rules[fallback_index].outcome == "qsTea.full.ex-y0"
        assert "uni200C" in rules[boundary3_index].look3
        assert boundary3_index < it_index < fallback_index

    def test_tsv_carries_the_lookahead3_column(self, synthetic_decision, tmp_path):
        path = tmp_path / "settlement-synthetic.tsv"
        synthetic_decision.write_tsv(path)
        lines = path.read_text().splitlines()
        assert (
            lines[1]
            == "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance"
        )
        assert any(line.split("\t")[4] == "qsIt" for line in lines[2:])


class TestDepthFourTablesSynthetic:
    """Tests the lazily enumerated fourth lookahead slot over the reach-3 chain from `tea_chain_spec`, whose innermost hop reads the fourth raw token: ·Tea's windows split the fourth slot only where the chain reads it, the split rows hold a deep class and compile to four-slot rules ordered ahead of their three-slot fallbacks, and `replay` passes with the extra slot."""

    @pytest.fixture(scope="class")
    def synthetic_spec(self):
        return tea_chain_spec(3)

    @pytest.fixture(scope="class")
    def synthetic_decision(self, synthetic_spec):
        decision, _joins = build_tables(synthetic_spec, frozenset())
        return decision

    def test_look4_enumerated_lazily(self, synthetic_decision):
        """The fourth slot is split only behind three letters, and some of ·Tea's windows split it."""
        saw_enumerated = False
        for row in synthetic_decision.transitions:
            if row.right1 in BOUNDARYISH or row.right2 in BOUNDARYISH or row.right3 in BOUNDARYISH:
                assert row.right4 == NA_LABEL, row.key
            elif row.input_glyph.split(".")[0] == "qsTea" and row.right4 != NA_LABEL:
                saw_enumerated = True
        assert saw_enumerated

    def test_the_split_windows_are_the_chains_own(self, synthetic_decision):
        """The chain reads ·May in the first three lookahead slots, so only ·Tea windows with ·May in every slot before a split slot should split it. This checks that the enumeration is lazy as well as correct."""
        for row in synthetic_decision.transitions:
            if row.input_glyph.split(".")[0] != "qsTea":
                continue
            if row.right3 != NA_LABEL:
                assert (row.right1, row.right2) == ("qsMay", "qsMay"), row.key
            if row.right4 != NA_LABEL:
                assert (row.right1, row.right2, row.right3) == ("qsMay", "qsMay", "qsMay"), row.key

    def test_the_fourth_slot_holds_a_deep_class(self, synthetic_decision):
        assert any(
            row.right4 in synthetic_decision.deep_classes for row in synthetic_decision.transitions
        ), "the synthetic reach-3 chain should mint an r4 class"

    def test_hard_invariants_hold_with_the_fourth_slot(self, synthetic_decision):
        replay(synthetic_decision)

    def test_may_window_rule_and_ordering(self, synthetic_decision):
        rules = [rule for rule in synthetic_decision.rules if rule.input_glyph == "qsTea"]
        it_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 == ("qsMay",)
            and rule.look4 == ("qsIt",)
        )
        assert rules[it_index].outcome == "qsTea.half"
        boundary4_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 == ("qsMay",)
            and rule.look4 == BOUNDARY_LOOKAHEAD_CLASS
        )
        fallback_index = next(
            index
            for index, rule in enumerate(rules)
            if rule.backtrack is None
            and rule.look1 == ("qsMay",)
            and rule.look2 == ("qsMay",)
            and rule.look3 == ("qsMay",)
            and rule.look4 is None
        )
        assert rules[boundary4_index].outcome == "qsTea.full.ex-y0"
        assert rules[fallback_index].outcome == "qsTea.full.ex-y0"
        assert "uni200C" in rules[boundary4_index].look4
        assert boundary4_index < it_index < fallback_index

    def test_tsv_carries_the_lookahead4_column(self, synthetic_decision, tmp_path):
        path = tmp_path / "settlement-synthetic.tsv"
        synthetic_decision.write_tsv(path)
        lines = path.read_text().splitlines()
        assert (
            lines[1]
            == "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance"
        )
        assert any(line.split("\t")[5] == "qsIt" for line in lines[2:])


def test_rule_provenance_carries_yaml_pointers(default_tables):
    decision, _joins = default_tables
    pointers = {
        item for rule in decision.rules for item in rule.provenance if item.startswith("glyph_data/runes/")
    }
    assert any("policy.extend" in pointer for pointer in pointers)
    assert any("policy.refuse" in pointer for pointer in pointers)


class TestProspectLiveSlots:
    """Tests the prospect case of deep-slot enumeration: a window where a raw deep token changes the input's own outcome through the follower's simulated settlement enumerates that slot, and only that token's rows settle differently. The kernel decides which slots are live; these tests check the table that results."""

    @pytest.fixture()
    def prospect_spec(self):
        return fixtures.prospect_spec()

    def test_the_prospect_opens_exactly_the_sensitive_window(self, prospect_spec):
        decision, _joins = build_tables(prospect_spec, frozenset())
        replay(decision)
        split = {
            row.right3: row.outcome
            for row in decision.transitions
            if row.input_glyph == "A" and row.left == "#EDGE" and row.right1 == "B" and row.right2 == "C"
        }
        assert split["D"] == "A.stroke.ex-y5"
        assert split["#EDGE"] == "A.stroke.ex-y0"
        assert all(outcome == "A.stroke.ex-y0" for right3, outcome in split.items() if right3 != "D")
        assert any(rule.look3 == ("D",) for rule in decision.rules if rule.input_glyph == "A")


class TestDeepClasses:
    """Tests the deep classes, the outcome fibers a deep slot holds, which `expanded_transitions` expands back to labels. The kernel's own tests settle every window of a table one by one against its expanded rows (`check_rows` in `engine/kernel-blood/enumerate_tests.blood`), and it settles a second member of every class row at the row's own left and refuses one that settles differently (`emit_classes` in `engine/kernel-blood/enumerate.blood`)."""

    def test_class_ids_are_content_addressed(self, default_tables):
        decision, _joins = default_tables
        for token, members in decision.deep_classes.items():
            assert token == table_readings.deep_class_id(members)
            assert members == tuple(sorted(members))
            assert len(members) > 1
            assert token not in BOUNDARYISH


REFUSE_WHY_MARKER = "Two adjacent verticals"
REWORDED_WHY = "Two adjacent verticals joined at the baseline blot into one fat stroke."
REFUSAL_WINDOW = "qsSee:qsIt:qsIt"


def refuse_reworded_spec(spec, rune_name, marker):
    """Returns `spec` with `REWORDED_WHY` as the `why` of each of `rune_name`'s refuse records whose `why` starts with `marker`, and nothing else changed. The test uses ·It's "Two adjacent verticals" refusal because it fires on `REFUSAL_WINDOW`."""
    rune = spec.runes[rune_name]
    refuse = tuple(
        dataclasses.replace(record, why=REWORDED_WHY) if (record.why or "").startswith(marker) else record
        for record in rune.policy.refuse
    )
    assert any(record.why == REWORDED_WHY for record in refuse), f"{rune_name} lost its {marker!r} refusal"
    runes = dict(spec.runes)
    runes[rune_name] = dataclasses.replace(rune, policy=dataclasses.replace(rune.policy, refuse=refuse))
    return dataclasses.replace(spec, runes=runes)


def refusal_sentences(spec, window, scratch):
    """The refusal lines of `ams explain`'s report for `window` over `spec`'s dump, each the text after its `(refuse)` stage: the elimination's description and the pointer to the record."""
    dump = scratch / f"{len(list(scratch.iterdir()))}.json"
    kernel_io.write_spec(spec, dump)
    ams_program.ensure_built()
    report = builder_runs.run(["explain", str(dump), window]).decode()
    return [
        line.split("(refuse) ", 1)[1] for line in report.splitlines() if line.startswith("    - (refuse) ")
    ]


def test_a_refuse_why_rewording_leaves_the_tables_byte_identical_and_reaches_the_explain(tmp_path):
    """Checks the assumption behind a rune's data digest (`engine/spec-blood/digests.blood`) leaving out the text of a refusal's `why`: the kernel reads that text only when it builds a ranking. Rewording it leaves the decision TSV, the join TSV, and `table.table_digest` unchanged, while the explain output's refusal message shows the new words and not the old ones. The test compares the TSV bytes as well as the digest, because the artifacts are what a stamp describes."""
    spec = fixtures.mini_spec()
    reworded = refuse_reworded_spec(spec, "qsIt", REFUSE_WHY_MARKER)
    tables = {"before": table_runs.build_every_set(spec), "after": table_runs.build_every_set(reworded)}
    for name, (decision, joins) in tables.items():
        decision.write_tsv(tmp_path / f"{name}-decision.tsv")
        joins.write_tsv(tmp_path / f"{name}-joins.tsv")
    for artifact in ("decision", "joins"):
        assert (tmp_path / f"before-{artifact}.tsv").read_bytes() == (
            tmp_path / f"after-{artifact}.tsv"
        ).read_bytes()
    assert table.table_digest(*tables["before"]) == table.table_digest(*tables["after"])

    scratch = tmp_path / "dumps"
    scratch.mkdir()
    original = refusal_sentences(spec, REFUSAL_WINDOW, scratch)
    assert any("extra-thick stroke" in sentence for sentence in original)
    assert not any(REWORDED_WHY in sentence for sentence in original)
    after = refusal_sentences(reworded, REFUSAL_WINDOW, scratch)
    assert any(REWORDED_WHY in sentence for sentence in after)
    assert not any("extra-thick stroke" in sentence for sentence in after)
