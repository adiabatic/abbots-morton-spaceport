"""Tests `table.table_digest` over the one table's decision and join tables. Two builds of unchanged sources give the same digest. Dropping any one rule, window row, join row, reachable cell, or cited-provenance pointer, changing the identity-guard count, flipping a rule's joint flag, stripping a rule's provenance, or changing which combinations reach a join row, a rule or a beside cell, changes it."""

import dataclasses

import pytest

from engine.pipeline import fixtures
from engine.pipeline import table as table_module
from engine.pipeline.kernel_exec import build_every_set
from engine.pipeline.table import Combinations, DecisionTable, JoinRow, JoinTable, table_digest

SPEC = fixtures.mini_spec()


@pytest.fixture(scope="module")
def built():
    return build_every_set(SPEC)


def drop_a_rule(decision: DecisionTable, joins: JoinTable):
    assert decision.rules
    return dataclasses.replace(decision, rules=decision.rules[:-1]), joins


def drop_a_window_row(decision: DecisionTable, joins: JoinTable):
    assert decision.transitions
    return dataclasses.replace(decision, transitions=decision.transitions[:-1]), joins


def drop_a_join_row(decision: DecisionTable, joins: JoinTable):
    assert joins.rows
    return decision, dataclasses.replace(joins, rows=joins.rows[:-1])


def drop_a_reachable_cell(decision: DecisionTable, joins: JoinTable):
    cells = sorted(decision.reachable_cells(), key=table_module._cell_key)
    assert cells
    return dataclasses.replace(decision, _cells=frozenset(cells[:-1])), joins


def drop_a_cited_pointer(decision: DecisionTable, joins: JoinTable):
    pointers = sorted(decision.cited_provenance)
    assert pointers
    return dataclasses.replace(decision, cited_provenance=frozenset(pointers[:-1])), joins


def bump_the_identity_guards(decision: DecisionTable, joins: JoinTable):
    return dataclasses.replace(decision, identity_guard_rules=decision.identity_guard_rules + 1), joins


def flip_a_rules_joint(decision: DecisionTable, joins: JoinTable):
    assert decision.rules
    flipped = dataclasses.replace(decision.rules[0], joint=not decision.rules[0].joint)
    return dataclasses.replace(decision, rules=(flipped,) + decision.rules[1:]), joins


def strip_a_rules_provenance(decision: DecisionTable, joins: JoinTable):
    index, rule = next((i, r) for i, r in enumerate(decision.rules) if r.provenance)
    stripped = dataclasses.replace(rule, provenance=())
    return (
        dataclasses.replace(
            decision, rules=decision.rules[:index] + (stripped,) + decision.rules[index + 1 :]
        ),
        joins,
    )


def _flipped(mask: int) -> int:
    """Another nonzero mask: `mask` with combination 0's bit flipped, or combination 1's where that leaves none."""
    return mask ^ 1 or 2


def move_a_join_rows_combinations(decision: DecisionTable, joins: JoinTable):
    assert joins.rows
    moved = dataclasses.replace(joins.rows[0], under=_flipped(joins.rows[0].under))
    return decision, dataclasses.replace(joins, rows=(moved,) + joins.rows[1:])


def move_a_rules_combinations(decision: DecisionTable, joins: JoinTable):
    rules = decision.combinations.rules
    assert rules
    combinations = dataclasses.replace(decision.combinations, rules=(_flipped(rules[0]),) + rules[1:])
    return dataclasses.replace(decision, combinations=combinations), joins


def move_a_beside_mask(decision: DecisionTable, joins: JoinTable):
    key, masks = next((key, masks) for key, masks in decision.combinations.beside.items() if masks)
    beside = {**decision.combinations.beside, key: (_flipped(masks[0]),) + masks[1:]}
    return (
        dataclasses.replace(decision, combinations=dataclasses.replace(decision.combinations, beside=beside)),
        joins,
    )


class TestStability:
    def test_two_builds_of_the_table_digest_identically(self, built):
        assert table_digest(*build_every_set(SPEC)) == table_digest(*built)


class TestSensitivity:
    @pytest.mark.parametrize(
        "mutate",
        (
            drop_a_rule,
            drop_a_window_row,
            drop_a_join_row,
            drop_a_reachable_cell,
            drop_a_cited_pointer,
            bump_the_identity_guards,
            flip_a_rules_joint,
            strip_a_rules_provenance,
            move_a_join_rows_combinations,
            move_a_rules_combinations,
            move_a_beside_mask,
        ),
        ids=lambda mutate: mutate.__name__,
    )
    def test_every_hashed_channel_moves_the_digest(self, built, mutate):
        decision, joins = built
        assert table_digest(*mutate(dataclasses.replace(decision), dataclasses.replace(joins))) != (
            table_digest(decision, joins)
        )


def test_the_combinations_a_hand_made_table_reaches_under_move_its_digest():
    """The same check without a build: the bytes of `under`, of a rule's mask and of a beside mask each reach the hash."""
    combinations = Combinations(("ss03",), {"zwnj_before": (1,)}, (3,))
    decision = DecisionTable(table_module.TABLE, combinations=combinations)
    joins = JoinTable(table_module.TABLE, ("ss03",), (JoinRow("qsTea", "qsOy", "x", 0, 3),))
    base = table_digest(decision, joins)
    moved = [
        table_digest(
            decision, dataclasses.replace(joins, rows=(dataclasses.replace(joins.rows[0], under=1),))
        ),
        *(
            table_digest(
                dataclasses.replace(decision, combinations=dataclasses.replace(combinations, **change)), joins
            )
            for change in (
                {"rules": (1,)},
                {"beside": {"zwnj_before": (2,)}},
            )
        ),
    ]
    assert base not in moved and len(set(moved)) == len(moved)
