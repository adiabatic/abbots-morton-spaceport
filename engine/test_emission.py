"""Tests of what the font builder emits for a font of the pipeline's mini fixture (`engine/build-blood/emit.blood`, run through `chain_runs.emission`), which hold for any alphabet and which no golden text states: every rule of the table ships as one row and no other row ships, each row's outcome is in a lookup of its own kind defined ahead of the settlement lookup, the isolated copies stay out of the join pipeline, and the table's windows settle by the shipped rows as the table settles them. The texts themselves, the refusals and the shapes of single rules are the build package's tests' (engine/build-blood/emit_build_tests.blood, which holds the texts to parts written by hand and to the answer's counts, `emit_gsub_tests.blood`, which holds a hand-made table's code to `fixtures/emit/golden/units/hand.json`, and `emit_gpos_tests.blood`), and that a font compiled from them holds the plan is read-back's (engine/test_mini_fonts.py)."""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.fixtures import chain_runs, drawn_glyphs, spec_facts, table_readings, table_runs
from engine.pipeline import labels, model, row_delta
from engine.pipeline import table as table_module
from engine.test_glyph_chain_exec import kernable_spec
from engine.tools import ams_program

STAMP = "emission"


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> SimpleNamespace:
    """The mini fixture (`kernable_spec`), its table on disk and as its head reads, and what the font builder emits for it."""
    spec, directory = kernable_spec(), tmp_path_factory.mktemp("emission")
    table_runs.build_tables(spec, directory, inputs=STAMP)
    decision = table_module.read_windows_head(directory)[1]
    emission = chain_runs.emission(spec, directory, inputs=STAMP)
    return SimpleNamespace(spec=spec, directory=directory, decision=decision, emission=emission)


def walked(directory: Path, order: str, context: str, scratch: Path) -> subprocess.CompletedProcess[str]:
    """The kernel's walk (`ams kernel replay-emitted`) of the table's window rows and settlement table under `directory` against the shipped order `order`, with the labels read by `context`, as a build's table gates run it (`engine/build-blood/table_gates.blood`)."""
    head = row_delta.read_head(directory, table_module.WINDOWS_OUTPUT)
    assert head is not None
    (base,) = head.parts
    (scratch / "windows.tsv").write_bytes(gzip.decompress((directory / base.name).read_bytes()))
    (scratch / "order.tsv").write_text(order)
    (scratch / "context.tsv").write_text(context)
    ams_program.ensure_built()
    return subprocess.run(
        [
            *ams_program.command("kernel"),
            "replay-emitted",
            str(scratch / "windows.tsv"),
            f"--table={table_readings.settlement_path(directory)}",
            f"--order={scratch / 'order.tsv'}",
            f"--order-rules={len(order.splitlines()) - 2}",
            f"--context={scratch / 'context.tsv'}",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def edit_head(build: Path, edit: Callable[[dict[str, Any]], object]) -> None:
    """Rewrite the table's head line under `build` through `edit`, and stamp its windows head with the new head file's size and sha256, so the edited table reads as a committed one."""
    head_path = table_module.windows_head_path(build)
    head = json.loads(head_path.read_text())
    head_file = build / head["stamps"][table_module.HEAD_FILE_STAMP]["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    edit(document)
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode())
    head_file.write_bytes(packed)
    head["stamps"][table_module.HEAD_FILE_STAMP] = {
        "name": head_file.name,
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    head_path.write_text(json.dumps(head))


def copy_label(rune: str, sets: tuple[str, ...]) -> str:
    """The label the table names a rune's marker copy by: the rune, `@`, and its sets in the order the rune's copies list them, joined by `_` (`copy_label` in engine/kernel-blood/every_set.blood)."""
    return f"{rune}@{'_'.join(sets)}"


def context_of(spec: model.ResolvedSpec, deep_classes: dict[str, tuple[str, ...]]) -> str:
    """How the labels of the table's rows read in the text a font shapes, as the walk's context lists them (`emitted_context_tsv` in engine/build-blood/emit_gsub.blood), written from the spec alone: each copy label with the marker copy it reads as, locked and unlocked, and each letter class the rows name with its members as the table lists them."""
    renames: list[tuple[str, str]] = []
    for rune in spec.runes:
        relevant = model.relevant_marker_features(spec, rune)
        for glyph, state in drawn_glyphs.marker_states(rune, relevant).items():
            label = copy_label(rune, tuple(name for name in relevant if name in state))
            renames += [(model.locked_glyph_name(label), model.locked_glyph_name(glyph)), (label, glyph)]
    lines = [f"rename\t{label}\t{name}" for label, name in sorted(renames)]
    lines += [f"class\t{name}\t{' '.join(members)}" for name, members in sorted(deep_classes.items())]
    return "".join(f"{line}\n" for line in lines)


def combination_context_of(
    spec: model.ResolvedSpec, config: str, deep_classes: dict[str, tuple[str, ...]]
) -> str:
    """How the labels of one combination's own rows, built alone (`build-tables --alone=`), read in the text a font shapes under that combination, as the walk's context lists them, written from the spec alone: each raw label the combination's sets rename with the copy it reads as, each letter class the rows name with its members as the table lists them, and each copy of a letter the text cannot hold under it. The rows name only raw labels, and the shipped rules name the copies, so a walk without the renames reads ·Tea as bare `qsTea` under ss03 and misses every rule that names its copy."""
    features = labels.features_for_config(config)
    renames = spec_facts.raw_rename_map(spec, features)
    lines = [f"rename\t{label}\t{name}" for label, name in sorted(renames.items())]
    lines += [f"class\t{name}\t{' '.join(members)}" for name, members in sorted(deep_classes.items())]
    foreign: set[str] = set()
    for rune in spec.runes:
        relevant = model.relevant_marker_features(spec, rune)
        if relevant:
            states = {rune: frozenset(), **drawn_glyphs.marker_states(rune, relevant)}
            for glyph, state in states.items():
                if state != frozenset(relevant) & features:
                    foreign |= {glyph, model.locked_glyph_name(glyph)}
    lines += [f"foreign\t{label}" for label in sorted(foreign)]
    return "".join(f"{line}\n" for line in lines)


def test_every_rule_of_the_table_is_the_source_of_one_emitted_row(built):
    """Every row the fold ships names its sources among the table's rules, and every rule is the source of exactly one row, so a font has neither dropped nor doubled a rule the build's witness stage certified."""
    rows = built.emission.settle_rules()
    assert rows and len(rows) == built.emission.gsub_rule_count and all(row.sources for row in rows)
    sourced = Counter(source for row in rows for source in row.sources)
    assert set(sourced.values()) == {1}
    assert set(sourced) == {(table_module.TABLE, index) for index in range(len(built.decision.rules))}


def _substitution(emission: chain_runs.Emission) -> list[Any]:
    return json.loads(emission.texts["substitution"])


def _lookups(code: list[Any]) -> dict[str, list[Any]]:
    """Each lookup's statements by its name, in definition order."""
    return {statement["lookup"]: statement["statements"] for statement in code if "lookup" in statement}


def test_each_row_names_the_lookup_that_holds_its_outcome(built):
    """The outcome lookups hold every distinct pair of an input glyph and an outcome once, the outcomes of one input in as many lookups in the order its rows first take them, and each row of the settlement lookup names the one that holds its own. All of them are defined ahead of the settlement lookup, and none is a stage of `calt`."""
    code = _substitution(built.emission)
    rules = built.emission.settle_rules()
    lookups = _lookups(code)
    names = list(lookups)
    # The outcome lookups are those between the ZWNJ lock and the settlement lookup.
    blocks = {
        name: [(*rule["sub"], rule["by"]) for rule in lookups[name]]
        for name in names[names.index("qs_zwnj") + 1 : names.index("qs_settle")]
    }
    first_seen: dict[str, list[str]] = {}
    for rule in rules:
        outcomes = first_seen.setdefault(rule.input_glyph, [])
        if rule.outcome not in outcomes:
            outcomes.append(rule.outcome)
    assert list(blocks) == [
        f"qs_settle_outcome_{at}" for at in range(max(len(outcomes) for outcomes in first_seen.values()))
    ]
    held = [dict(pairs) for pairs in blocks.values()]
    assert [len(pairs) for pairs in held] == [len(pairs) for pairs in blocks.values()]
    for glyph, outcomes in first_seen.items():
        padded = [*outcomes, *[None] * (len(held) - len(outcomes))]
        assert [pairs.get(glyph) for pairs in held] == padded, glyph
    rows = [statement for statement in lookups["qs_settle"] if statement != "subtable"]
    for row, rule in zip(rows, rules, strict=True):
        assert row["chain"] == "sub" and "by" not in row
        ((glyph, name),) = row["at"]
        assert glyph == rule.input_glyph
        assert dict(blocks[name])[glyph] == rule.outcome, row
    (calt,) = [statement["statements"] for statement in code if statement.get("feature") == "calt"]
    stages = [statement["use"] for statement in calt]
    assert stages == built.emission.plan["gsub"]["calt_stages"]
    assert not any("qs_settle_" in stage for stage in stages)


def test_the_isolated_copies_stay_out_of_the_join_pipeline(built):
    """ss10 swaps every letter for its isolated copy ahead of everything else, and no later lookup takes one: not a ligature's formation, a set's marker lookup, the ZWNJ lock, nor a settlement row. The namer dot alone reads them, so it lowers before a Short letter there too."""
    code = _substitution(built.emission)
    copies = built.emission.chain.ss10_copies
    assert set(copies) == {name for name, rune in built.spec.runes.items() if not rune.sequence}
    lookups = _lookups(code)
    names = list(lookups)
    swap = names.index("qs_ss10_isolated_input")
    assert {rule["sub"][0]: rule["by"] for rule in lookups[names[swap]]} == copies
    assert not any(name.startswith("qs_formation") for name in names[:swap])
    readers = [
        statement.get("lookup") or statement
        for statement in code
        if ".ss10" in json.dumps(statement) and statement.get("lookup") != names[swap]
    ]
    assert readers == ["qs_namer_dot_word_start"]
    for rule in lookups["qs_namer_dot_word_start"]:
        assert ".ss10" not in json.dumps({**rule, "after": []})


def test_every_label_after_a_zwnj_is_a_locked_copy(built):
    """The ZWNJ lock replaces every spelling of every letter that can stand in the text, the ligatures and each set's copies among them, with the locked copy of the same spelling."""
    (lock,) = _lookups(_substitution(built.emission))["qs_zwnj"]
    ((inputs,),) = lock["at"]
    outputs = lock["by"]
    assert lock["before"] == ["uni200C"] and lock["after"] == []
    spelled = set(built.spec.runes)
    for rune in built.spec.runes:
        spelled |= set(drawn_glyphs.marker_states(rune, model.relevant_marker_features(built.spec, rune)))
    assert set(inputs) == spelled
    assert outputs == [model.locked_glyph_name(name) for name in inputs]
    assert built.emission.plan["gsub"]["locked_glyphs"] == dict(sorted(zip(outputs, inputs)))


def test_the_context_is_the_one_the_spec_gives(built):
    """The table's label context is the one `context_of` writes from the spec and the table's letter classes."""
    assert built.emission.context == context_of(built.spec, dict(built.decision.deep_classes))


def test_a_rule_put_ahead_of_another_reaches_the_walk(built, tmp_path):
    """The path from the table through the shipped order to the kernel's walk of it. A copy of one of the table's rules whose lookahead names a set's copy of a letter, put first, folds into that rule as one shipped row, which the walk passes; with another of the input's outcomes and one of the backtrack's glyphs, it ships ahead of the rule and the walk names it."""
    head = json.loads(
        gzip.decompress(table_module.windows_head_file(built.directory).read_bytes())
        .decode()
        .split("\t", 1)[1]
    )
    index, rule = next(
        (index, rule)
        for index, rule in enumerate(head["rules"])
        if rule[1] and "@" not in rule[0] and rule[2] and any("@" in label for label in rule[2])
    )
    other = next(row[6] for row in head["rules"] if row[0] == rule[0] and row[6] != rule[6])
    wrong = [rule[0], rule[1][:1], *rule[2:6], other, *rule[7:]]

    def leading(extra: list, name: str) -> chain_runs.Emission:
        directory = tmp_path / name
        shutil.copytree(built.directory, directory)

        def ahead(document: dict[str, Any]) -> None:
            document["rules"].insert(0, extra)
            document["combinations"]["rules"].insert(0, head["combinations"]["rules"][index])

        edit_head(directory, ahead)
        emission = chain_runs.emission(built.spec, directory, inputs=STAMP)
        assert emission.refused is None, emission.refused
        assert emission.context is not None
        return emission

    folded = leading(list(rule), "folded")
    row = next(row for row in folded.settle_rules() if (table_module.TABLE, 0) in row.sources)
    assert (table_module.TABLE, index + 1) in row.sources
    assert folded.context is not None
    clean = walked(built.directory, folded.texts["emitted_order"], folded.context, tmp_path)
    assert clean.returncode == 0, clean.stderr
    perturbed = leading(wrong, "perturbed")
    assert perturbed.context is not None
    refused = walked(built.directory, perturbed.texts["emitted_order"], perturbed.context, tmp_path)
    assert refused.returncode == 3 and "shipped-order disagreement" in refused.stderr
    assert other in refused.stderr
