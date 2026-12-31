"""What the tests read of a table that no build reads back: the labels a window's slots hold where no letter stands, the ids of the deep-slot classes, the view of one configuration, the settlement TSV's place, a rule as a windows head writes it, and the digest of the settlement rows alone, which is narrower than `table.table_digest`: it leaves out the join rows, the cells, the cited provenance and the guard count."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from engine.pipeline.table import TABLE, Combinations, DecisionTable, JoinRow, JoinTable, Rule

EDGE_LABEL = "#EDGE"
NA_LABEL = "#NA"
BOUNDARYISH = {EDGE_LABEL, NA_LABEL, "space", "uni200C", "periodcentered"}
BOUNDARY_LOOKAHEAD_CLASS = ("uni200C", "space", "periodcentered")
DEEP_CLASS_PREFIX = "#C"


def settlement_path(out_dir: Path) -> Path:
    """The table's settlement TSV."""
    return Path(out_dir) / f"settlement-{TABLE}.tsv"


def deep_class_id(members: tuple[str, ...]) -> str:
    """Return the content-addressed id for a deep-slot member set: `#C` plus the first 12 hex digits of the SHA-256 of the tab-joined members, which the caller passes sorted. Identical member sets therefore share one id across contexts, configurations, and builds, which keeps cross-configuration artifact comparison meaningful. The `#` prefix keeps ids out of the glyph namespace, and no id is in `BOUNDARYISH`. The kernel mints the ids (`class_label` in `engine/kernel-blood/product.blood`), and `engine/test_table.py` checks a kernel-built table's tokens against this function."""
    digest = hashlib.sha256("\t".join(members).encode()).hexdigest()
    return f"{DEEP_CLASS_PREFIX}{digest[:12]}"


def joins_under(joins: JoinTable, config: str) -> tuple[JoinRow, ...]:
    """The join rows a configuration's texts reach, in the table's order: those whose `under` holds its combination's bit."""
    bit = 1 << Combinations(joins.sets).number(config)
    return tuple(row for row in joins.rows if row.under & bit)


def rule_row(rule: Rule) -> list:
    slots = (rule.backtrack, rule.look1, rule.look2, rule.look3, rule.look4)
    return [
        rule.input_glyph,
        *(list(slot) if slot is not None else None for slot in slots),
        rule.outcome,
        list(rule.provenance),
        rule.joint,
    ]


def windows_digest(decision: DecisionTable) -> str:
    """Return a hash of a table's settlement rows: the ordered rules, the deep-class map, and the enumerated windows, in the forms the windows artifact stores them, without the inputs stamp. The stamp changes on any hashed source edit, but this digest changes only when settlement does, so it answers whether an ink-only rune edit changed any window. The class map is hashed because a token's member set is part of what a row says."""
    digest = hashlib.sha256()
    digest.update(decision.config.encode())
    digest.update(json.dumps([rule_row(rule) for rule in decision.rules], separators=(",", ":")).encode())
    digest.update(
        json.dumps(
            [[token, list(members)] for token, members in sorted(decision.deep_classes.items())],
            separators=(",", ":"),
        ).encode()
    )
    for row in decision.transitions:
        digest.update(
            "\t".join(
                (row.input_glyph, row.left, row.right1, row.right2, row.right3, row.right4, row.outcome)
            ).encode()
        )
        digest.update(b"\n")
    return digest.hexdigest()
