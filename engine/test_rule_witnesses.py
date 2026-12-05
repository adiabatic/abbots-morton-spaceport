"""Tests for rule certificates. The table builder emits each settlement rule with a certificate: a string completed from the shortest row chain that reaches a row the rule first-matches (`certificate.rs`). The build's witness stage (`run_build.run_rule_witnesses`, over the crate's `witness-rules`, `engine/kernel-rs/src/witness.rs`) settles each certificate and checks that its rule fires. This is the reachability part of the checks that fail the build on a rule that can never fire. A rule that no string fires is dead code in the emitted FEA, which is a generator defect. The crate's own tests cover the check itself; this module covers the stage over the mini fixture's tables as a build writes them.

The stage runs in the build and not in this suite, because a certificate is a fact about the tables it was folded beside, and only the run that folded them can check it without first checking that the tables are current. A failing certificate fails the build gate, and `--gates-only` reuses tables that passed. Here every mini table is certified rule for rule, a certificate that names the wrong text is reported against its rule, a table whose certificates do not cover its rules has none of them checked, a guard certificate settles under the configuration it names, and every row the fold emits names sources among the certified rules.

The emitted lookup is covered by construction: `emit_gsub._assert_fold_sources` raises at emit time unless every table rule of every configuration folds into exactly one emitted row, so a build that compiled a font cannot have dropped or doubled a certified rule.
"""

import dataclasses
import os
from collections import Counter

import pytest

from engine.pipeline import conform, emit_gsub, fixtures, kernel_exec, run_build, settle, witness


@pytest.fixture(scope="module")
def spec():
    return fixtures.mini_spec()


@pytest.fixture(scope="module")
def built(spec, tmp_path_factory):
    """The mini tables as a build writes them, with the directory holding their settlement tables."""
    out_dir = tmp_path_factory.mktemp("tables")
    tables, _digests = run_build.build_tables(spec, out_dir, inputs="rule-witnesses-test")
    return out_dir, tables


def _letters(spec):
    """One codepoint per bare rune of the alphabet, keyed by family."""
    letters = {}
    for char in sorted(conform.spec_alphabet(spec)):
        token = settle.tokens_from_codepoints(spec, [ord(char)])[0]
        if token.kind == "letter":
            letters[token.rune] = char
    return letters


def test_the_witness_stage_certifies_every_rule_and_leaves_an_unchanged_summary_in_place(spec, built):
    """The build stage (`run_build.run_rule_witnesses`) over the mini tables, whose rules the crate reads from the settlement tables the build wrote, writes one passing summary with a record per configuration: every rule fired on its certificate, and none is a guard rule. A second run writes the same summary, so `witness_summary.json` stays in place, keeping its inode and its modification time, here set long ago so that any write would move it."""
    out_dir, tables = built
    summary, peak = run_build.run_rule_witnesses(spec, tables, out_dir)
    assert summary["pass"] and summary["failures"] == []
    assert list(summary["configs"]) == list(tables)
    for config, (decision, _joins) in tables.items():
        assert summary["configs"][config] == {
            "rules": len(decision.rules),
            "witnessed": len(decision.rules),
            "guards": 0,
            "failures": [],
        }
    assert peak
    written = out_dir / "witness_summary.json"
    os.utime(written, ns=(1_000_000_000, 1_000_000_000))
    inode = written.stat().st_ino
    assert run_build.run_rule_witnesses(spec, tables, out_dir)[0] == summary
    assert (written.stat().st_ino, written.stat().st_mtime_ns) == (inode, 1_000_000_000)


def test_the_witness_stage_names_each_rule_its_certificate_does_not_fire(spec, built):
    """A certificate replaced by a letter that is not its rule's input fails with that rule's index, under its own configuration, and every other rule is still checked. A table whose certificates are not one a rule has none of them checked. A guard certificate is settled under the configuration it names, which must be one of the stage's."""
    out_dir, tables = built
    decision, joins = tables["default"]
    letters = _letters(spec)
    index, foreign = next(
        (index, rune)
        for index, rule in enumerate(decision.rules)
        for rune in sorted(letters)
        if rune not in rule.input_glyph
    )
    certificates = list(decision.certificates)
    certificates[index] = (foreign,)
    poisoned = dataclasses.replace(decision, certificates=tuple(certificates))
    summary, _peak = run_build.run_rule_witnesses(spec, {**tables, "default": (poisoned, joins)}, out_dir)
    assert not summary["pass"] and len(summary["failures"]) == 1
    assert summary["failures"][0].startswith(f"default rule {index} (")
    assert summary["configs"]["default"]["witnessed"] == len(decision.rules) - 1
    assert summary["configs"]["ss03"]["failures"] == []

    short = dataclasses.replace(decision, certificates=decision.certificates[:-1])
    summary, _peak = run_build.run_rule_witnesses(spec, {**tables, "default": (short, joins)}, out_dir)
    assert not summary["pass"]
    assert summary["configs"]["default"]["witnessed"] == 0
    assert "certificate(s) for" in summary["failures"][0]

    recast = lambda source: dataclasses.replace(
        decision,
        certificates=tuple((witness.GUARD_MARKER, source, *tokens) for tokens in decision.certificates),
    )
    summary, _peak = run_build.run_rule_witnesses(
        spec, {**tables, "default": (recast("default"), joins)}, out_dir
    )
    assert summary["pass"], summary["failures"]
    assert summary["configs"]["default"]["guards"] == len(decision.rules)
    summary, _peak = run_build.run_rule_witnesses(
        spec, {**tables, "default": (recast("ss09"), joins)}, out_dir
    )
    assert summary["configs"]["default"]["witnessed"] == 0
    assert "names no configuration this check was given" in summary["failures"][0]


def test_the_witness_stage_reads_the_rules_the_build_wrote(spec, built, tmp_path):
    """The crate reads each configuration's rules from its settlement table under the build's directory, so a directory holding none is the crate's error, not a summary."""
    _out_dir, tables = built
    with pytest.raises(kernel_exec.KernelRunError, match="settlement-default.tsv"):
        run_build.run_rule_witnesses(spec, tables, tmp_path)
    assert not (tmp_path / "witness_summary.json").exists()


def test_mini_spec_emitted_rules_all_fold_from_certified_rules(spec, built):
    """On the fixture, every mini table is certified rule for rule, and every row the fold emits names sources among those certified rules, exactly one row per rule."""
    out_dir, tables = built
    emitted = emit_gsub.fold_settle_rules(spec, tables)
    summary, _peak = run_build.run_rule_witnesses(spec, tables, out_dir)
    assert summary["pass"], summary["failures"]
    assert emitted
    assert all(rule.sources for rule in emitted)
    sourced = Counter(source for rule in emitted for source in rule.sources)
    for (config, index), count in sorted(sourced.items()):
        assert count == 1, f"{config} rule {index} is the source of {count} emitted rows"
        assert (
            index < summary["configs"][config]["witnessed"]
        ), f"{config} rule {index} sources an emitted row uncertified"
    for config, (decision, _joins) in tables.items():
        assert {index for name, index in sourced if name == config} == set(range(len(decision.rules)))
