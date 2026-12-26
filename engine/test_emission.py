"""Tests of what the build binary emits for a font of the pipeline's mini fixture (`engine/build-blood/emit.blood`, run through `fixtures.emission`), which hold for any alphabet and which no golden text states: every rule of every table ships as one row and no other row ships, each row's outcome is in a lookup of its own kind defined ahead of the settlement lookup, the isolated copies stay out of the join pipeline, and every configuration's windows settle by the shipped rows as their tables settle them. The texts themselves, the refusals and the shapes of single rules are the build package's tests' (engine/build-blood/emit_build_tests.blood over its goldens, and `emit_gsub_tests.blood` and `emit_gpos_tests.blood`), and that a font compiled from them holds the plan is read-back's (engine/test_mini_fonts.py)."""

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

from engine.pipeline import conform, fixtures, kernel_exec, minting, model, row_delta, table_build_exec
from engine.pipeline import table as table_module
from engine.test_glyph_chain_exec import kernable_spec

STAMP = "emission"
CONFIGS = conform.SETTLEMENT_CONFIGS


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> SimpleNamespace:
    """The mini fixture (`kernable_spec`), its tables under every settlement configuration on disk and as read, and what the build binary emits for them."""
    spec, directory = kernable_spec(), tmp_path_factory.mktemp("emission")
    tables, _digests = table_build_exec.build_tables(spec, directory, inputs=STAMP)
    emission = fixtures.emission(spec, directory, CONFIGS, inputs=STAMP)
    return SimpleNamespace(spec=spec, directory=directory, tables=tables, emission=emission)


def walked(
    directory: Path, config: str, order: str, context: str, scratch: Path
) -> subprocess.CompletedProcess[str]:
    """The kernel's walk (`ams-kernel replay-emitted`) of `config`'s window rows and settlement table under `directory` against the shipped order `order`, with the labels read by `context`, as a build's table gates run it (`engine/build-blood/table_gates.blood`)."""
    head = row_delta.read_head(directory, table_module.windows_output(config))
    assert head is not None
    (base,) = head.parts
    (scratch / "windows.tsv").write_bytes(gzip.decompress((directory / base.name).read_bytes()))
    (scratch / "order.tsv").write_text(order)
    (scratch / "context.tsv").write_text(context)
    kernel_exec.ensure_built()
    return subprocess.run(
        [
            str(kernel_exec.BINARY),
            "replay-emitted",
            str(scratch / "windows.tsv"),
            f"--config={config}",
            f"--table={directory / f'settlement-{config}.tsv'}",
            f"--order={scratch / 'order.tsv'}",
            f"--order-rules={len(order.splitlines()) - 2}",
            f"--context={scratch / 'context.tsv'}",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )


def edit_head(build: Path, config: str, edit: Callable[[dict[str, Any]], object]) -> None:
    """Rewrite configuration `config`'s head line under `build` through `edit`, and stamp its windows head with the new head file's size and sha256, so the edited table reads as a committed one."""
    head_path = table_module.windows_head_path(build, config)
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


def context_of(spec: model.ResolvedSpec, config: str, deep_classes: dict[str, list[str]]) -> str:
    """How the labels of `config`'s rows read in the text a font shapes under it, as the walk's context lists them (`emitted_context_tsv` in engine/build-blood/emit_gsub.blood), written from the spec alone: each raw label the configuration's sets rename with the copy it reads as, each letter class the rows name with its members as the table lists them, and each copy of a letter the text cannot hold under it."""
    features = conform.features_for_config(config)
    renames = model.raw_rename_map(spec, features)
    lines = [f"rename\t{label}\t{name}" for label, name in sorted(renames.items())]
    lines += [f"class\t{name}\t{' '.join(members)}" for name, members in sorted(deep_classes.items())]
    foreign = set()
    for rune in spec.runes:
        relevant = model.relevant_marker_features(spec, rune)
        if relevant:
            states = {rune: frozenset(), **minting.marker_states(rune, relevant)}
            for glyph, state in states.items():
                if state != frozenset(relevant) & features:
                    foreign |= {glyph, model.locked_glyph_name(glyph)}
    lines += [f"foreign\t{label}" for label in sorted(foreign)]
    return "".join(f"{line}\n" for line in lines)


@pytest.mark.parametrize(
    "configs", [CONFIGS, ("default",), ("ss03", "ss03+ss05"), ("ss07", "ss04", "default")], ids="/".join
)
def test_every_rule_of_every_table_is_the_source_of_one_emitted_row(built, configs):
    """Every row the fold ships names its sources among the tables' rules, and every rule of every configuration folded is the source of exactly one row, so a font has neither dropped nor doubled a rule the build's witness stage certified."""
    emission = built.emission
    if configs != CONFIGS:
        emission = fixtures.emission(built.spec, built.directory, configs, inputs=STAMP)
    rows = emission.settle_rules()
    assert rows and len(rows) == emission.gsub_rule_count and all(row.sources for row in rows)
    sourced = Counter(source for row in rows for source in row.sources)
    assert set(sourced.values()) == {1}
    assert set(sourced) == {
        (config, index) for config in configs for index in range(len(built.tables[config][0].rules))
    }


def _substitution(emission: fixtures.Emission) -> list[Any]:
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
        spelled |= set(minting.marker_states(rune, model.relevant_marker_features(built.spec, rune)))
    assert set(inputs) == spelled
    assert outputs == [model.locked_glyph_name(name) for name in inputs]
    assert built.emission.plan["gsub"]["locked_glyphs"] == dict(sorted(zip(outputs, inputs)))


def test_the_contexts_are_the_ones_the_spec_gives(built):
    """Each configuration's label context is the one `context_of` writes from the spec and the table's letter classes."""
    assert set(built.emission.contexts) == set(CONFIGS)
    for config, context in built.emission.contexts.items():
        assert context == context_of(built.spec, config, dict(built.tables[config][0].deep_classes)), config


def test_a_tag_in_one_table_reaches_the_rows_of_the_configuration_it_names(built, tmp_path):
    """The tag path from a table through the shipped order to the kernel's walk of it. A table that imports another configuration's window names that configuration's spelling of a letter as a tag (`engine/kernel-blood/crossconfig.blood`), and the emission spells the tag as that configuration's copy. The mini fixture's whole build imports nothing, so the tag is put into `default`'s table here, on a copy of one of ss03's rules whose lookahead names ss03's copy of ·Tea. Spelled, the copy folds into ss03's own rule as one shipped row, which every configuration's walk passes; with another of the input's outcomes and one of the backtrack's glyphs, it ships ahead of ss03's rule and the walk of ss03 names it."""
    renames = model.raw_rename_map(built.spec, frozenset({"ss03"}))
    head = json.loads(
        gzip.decompress(table_module.windows_head_file(built.directory, "ss03").read_bytes())
        .decode()
        .split("\t", 1)[1]
    )
    index, rule = next(
        (index, rule)
        for index, rule in enumerate(head["rules"])
        if rule[1] and rule[0] not in renames and rule[2] and set(rule[2]) & set(renames)
    )
    tagged = [
        rule[0],
        rule[1],
        *(slot and [f"{label}@ss03" if label in renames else label for label in slot] for slot in rule[2:6]),
        *rule[6:],
    ]
    other = next(row[6] for row in head["rules"] if row[0] == rule[0] and row[6] != rule[6])
    wrong = [rule[0], rule[1][:1], *tagged[2:6], other, *rule[7:]]

    def leading(extra: list, name: str) -> fixtures.Emission:
        directory = tmp_path / name
        shutil.copytree(built.directory, directory)

        def ahead(default: dict[str, Any]) -> None:
            default["rules"].insert(0, extra)
            default["buckets"].insert(0, head["buckets"][index])

        edit_head(directory, "default", ahead)
        emission = fixtures.emission(built.spec, directory, CONFIGS, inputs=STAMP)
        assert emission.refused is None, emission.refused
        return emission

    folded = leading(tagged, "folded")
    row = next(row for row in folded.settle_rules() if ("default", 0) in row.sources)
    assert ("ss03", index) in row.sources
    for config in CONFIGS:
        clean = walked(
            built.directory, config, folded.texts["emitted_order"], folded.contexts[config], tmp_path
        )
        assert clean.returncode == 0, clean.stderr
    perturbed = leading(wrong, "perturbed")
    refused = walked(
        built.directory, "ss03", perturbed.texts["emitted_order"], perturbed.contexts["ss03"], tmp_path
    )
    assert refused.returncode == 3 and "shipped-order disagreement" in refused.stderr
    assert "ss03" in refused.stderr and other in refused.stderr
