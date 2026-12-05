"""Tests for rule certificates. The table builder emits each settlement rule with a certificate: a string completed from the shortest row chain that reaches a row the rule first-matches (`certificate.rs`). The build's witness stage (`run_build.run_rule_witnesses`, over the crate's `witness-rules`) settles each certificate and asserts that its rule fires, and `witness.check_rule_certificates` is the same check over one table in this process. This is the reachability part of the checks that fail the build on a rule that can never fire. A rule that no string fires is dead code in the emitted FEA, which is a generator defect. The fold cannot check this, because its unreachable-rule check replays only the table's own rows, and a row is reachable only if its left state is. The worked example is the `qsNo.loop qsMay' qsMay …` rules, whose certificates run from ·Out+Tea·No·May·May to ones as long as ·Out+Tea·No·May·May·Gay·At·May. No affordable exhaustive sweep reaches that length (the per-edit sweep stops at `conform.SWEEP_MAX_LENGTH`), so the certificate is what keeps the check exact as the alphabet grows.

The stage runs in the build and not in this suite, because a certificate is a fact about the tables it was folded beside, and only the run that folded them can check it without first checking that the tables are current. A failing certificate fails the build gate, and `--gates-only` reuses tables that passed. This module tests the machinery on the mini fixture, without a font or a stamped artifact: both mini tables are certified rule for rule, a certificate that names the wrong text is reported, a table whose certificates do not cover its rules has none of them checked, the stage run in its own process writes what it writes in process, and every row the fold emits names sources among the certified rules, exactly one row per rule.

The emitted lookup is covered by construction: `emit_gsub._assert_fold_sources` raises at emit time unless every table rule of every configuration folds into exactly one emitted row, so a build that compiled a font cannot have dropped or doubled a certified rule.
"""

import dataclasses
import os
from collections import Counter

import pytest

from engine.pipeline import (
    conform,
    emit_gsub,
    fixtures,
    kernel_exec,
    run_build,
    settle,
    witness,
)
from engine.pipeline.table import Rule
from engine.test_conform import _seed

CONFIGS = ("default", "ss03")


@pytest.fixture(scope="module")
def spec():
    return fixtures.mini_spec()


@pytest.fixture(scope="module")
def tables(spec):
    return {config: kernel_exec.build_tables(spec, conform.features_for_config(config)) for config in CONFIGS}


@pytest.fixture(scope="module")
def built(spec, tmp_path_factory):
    """The mini tables as a build writes them, with the directory holding their settlement tables."""
    out_dir = tmp_path_factory.mktemp("tables")
    tables, _digests = run_build.build_tables(spec, out_dir, inputs="rule-witnesses-test")
    return out_dir, tables


@pytest.fixture(scope="module")
def guard(spec):
    return kernel_exec.guard_sweep(spec)


def _letters(spec):
    """One codepoint per bare rune of the alphabet, keyed by family."""
    letters = {}
    for char in sorted(conform.spec_alphabet(spec)):
        token = settle.tokens_from_codepoints(spec, [ord(char)])[0]
        if token.kind == "letter":
            letters[token.rune] = char
    return letters


@pytest.mark.parametrize("config", CONFIGS)
def test_every_rule_of_the_mini_tables_is_certified(spec, tables, guard, config):
    decision, _joins = tables[config]
    assert len(decision.certificates) == len(decision.rules)
    assert all(decision.certificates)
    report = witness.check_rule_certificates(spec, conform.features_for_config(config), decision, guard)
    assert report.passed, report.failures
    assert sorted(report.witnessed) == list(range(len(decision.rules)))
    assert report.fresh and not report.served


def test_a_certificate_naming_the_wrong_text_is_reported(spec, tables, guard):
    """The check settles a certificate and reads which rule fires, so a certificate replaced by a letter that is not the rule's input fails with the rule's index, and every other rule is still checked."""
    decision, _joins = tables["default"]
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
    report = witness.check_rule_certificates(spec, frozenset(), poisoned, guard)
    assert not report.passed
    assert len(report.failures) == 1
    assert f"rule {index} " in report.failures[0]
    assert index not in report.witnessed
    assert len(report.witnessed) == len(decision.rules) - 1


def test_a_certificate_the_registry_refuses_is_reported_against_its_rule_under_a_memo(
    spec, tables, guard, tmp_path, monkeypatch
):
    """A certificate text the registry will not tokenize fails only its own rule, not the whole stage. The walk restricted to the certificates' asks meets the refusal while it computes those asks, before the prefill, and the check goes on to witness every other rule against the shared file and reports the refused rule. When the restriction stops early like this, the whole file is loaded, which the served count shows."""
    decision, _joins = tables["default"]
    memo = conform.SettleMemoFile(tmp_path / "settle-memo-default.bin", "stamp")
    pile = sorted({witness._token_text(spec, tokens) for tokens in decision.certificates})
    seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
    seed.walk_many(pile)
    assert _seed(memo, seed)
    index = 0
    refused = witness._token_text(spec, decision.certificates[index])
    original = conform._SettledWindowWalk._state

    def refusing(walk, text):
        if text == refused:
            raise settle.SettleError("refused for the test")
        return original(walk, text)

    monkeypatch.setattr(conform._SettledWindowWalk, "_state", refusing)
    report = witness.check_rule_certificates(spec, frozenset(), decision, guard, memo=memo)
    assert not report.passed
    assert len(report.failures) == 1
    assert (
        f"rule {index} " in report.failures[0] and "the crate refused its certificate" in report.failures[0]
    )
    assert sorted(report.witnessed) == [i for i in range(len(decision.rules)) if i != index]
    assert report.served == len(seed.windows) and report.unasked == 0


def test_a_rule_with_no_certificate_vouches_for_nothing(spec, tables, guard):
    """A rule appended without a certificate leaves the table with fewer certificates than rules. Such a table fails whole and is not checked in part, because nothing says which rule lacks its certificate."""
    decision, _joins = tables["default"]
    dead = Rule(
        input_glyph="qsMay",
        backtrack=("qsNever.loop",),
        look1=None,
        look2=None,
        look3=None,
        look4=None,
        outcome="qsMay",
        provenance=(),
        joint=False,
    )
    poisoned = dataclasses.replace(decision, rules=decision.rules + (dead,))
    report = witness.check_rule_certificates(spec, frozenset(), poisoned, guard)
    assert not report.passed
    assert report.witnessed == {}
    assert len(report.failures) == 1
    assert "certificate(s) for" in report.failures[0]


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


def _ask_of(window) -> tuple[str, ...]:
    return (window[0],) + tuple(window[2:])


def test_a_restricted_walk_settles_a_text_outside_its_asks_fresh_and_alike(spec, guard, tmp_path):
    """The other side of the superset check: a walk restricted to one text's asks, over a file holding only another text's windows, serves none of them and counts them all as unasked. It settles the other text the same way an unrestricted walk over the same file does, and counts every one of its windows as fresh. So a dropped row costs a re-settle but never changes the answer."""
    letters = sorted(_letters(spec).values())
    inside, outside = letters[0] * 2, letters[1] + letters[2]
    memo = conform.SettleMemoFile(tmp_path / "settle-memo-default.bin", "stamp")
    seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
    seed.walk_many([outside])
    assert _seed(memo, seed)
    unrestricted = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
    expected = unrestricted.walk(outside)
    assert unrestricted.memo_windows == len(seed.windows) and unrestricted.fresh_windows == 0
    restricted = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
    asks = restricted.load_only_asked_by([inside])
    assert asks and not any(_ask_of(window) in asks for window in seed.windows)
    assert restricted.walk(outside) == expected
    assert restricted.memo_windows == 0 and restricted.unasked_windows == len(seed.windows)
    assert restricted.fresh_windows == len(seed.windows) == len(restricted.windows)


def test_mini_spec_emitted_rules_all_fold_from_certified_rules(spec, tables, guard):
    """On the fixture, both mini tables are certified rule for rule, and every row the fold emits names sources among those certified rules, exactly one row per rule."""
    emitted = emit_gsub.fold_settle_rules(spec, tables)
    certified = {}
    for config, (decision, _joins) in tables.items():
        report = witness.check_rule_certificates(spec, conform.features_for_config(config), decision, guard)
        assert report.passed, report.failures
        certified[config] = set(report.witnessed)
    assert emitted
    assert all(rule.sources for rule in emitted)
    sourced = Counter(source for rule in emitted for source in rule.sources)
    for (config, index), count in sorted(sourced.items()):
        assert count == 1, f"{config} rule {index} is the source of {count} emitted rows"
        assert index in certified[config], f"{config} rule {index} sources an emitted row uncertified"
    for config, (decision, _joins) in tables.items():
        assert {index for name, index in sourced if name == config} == set(range(len(decision.rules)))


def test_a_guard_certificate_settles_under_the_configuration_it_names(spec, tables, guard):
    """A guard rule's certificate (`witness.GUARD_MARKER`, the configuration the rule's window is live in, then the tokens) is settled under that configuration, with its decision table's reachable cells naming the settled glyphs (`witness.guard_sources`, which the witness stage hands its worker in place of the tables), and the table's own rules must fire the rule there. Recast as guards from `default`, the default table's certificates still fire their rules, and the report counts them as guards; with no cells given for the configuration they name, each one fails."""
    decision, _joins = tables["default"]
    recast = dataclasses.replace(
        decision,
        certificates=tuple((witness.GUARD_MARKER, "default", *tokens) for tokens in decision.certificates),
    )
    report = witness.check_rule_certificates(
        spec, frozenset(), recast, guard, sources=witness.guard_sources(tables)
    )
    assert report.passed, report.failures
    assert report.guards == len(decision.rules)
    unnamed = witness.check_rule_certificates(spec, frozenset(), recast, guard)
    assert len(unnamed.failures) == len(decision.rules)
    assert "names no configuration this check was given" in unnamed.failures[0]
    assert not unnamed.witnessed
