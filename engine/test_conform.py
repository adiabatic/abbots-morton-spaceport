"""Tests for conform.py: label normalization, the raw GSUB replay, the isolated overlay, the merges of the conformance sweep's results, the kern assignment it reads, and the memoized settle walk and its memo file, checked against settling the same texts without a memo. The conformance sweep itself is the sweep binary's (engine/test_sweep_font.py). Settlement comes from the Rust crate, so these tests need a built kernel: the formation-guard sweep and the settle walk both call it."""

import itertools
import json
import os
import operator
import pickle
import random
import shutil
import struct
import subprocess
import sys
import threading
from array import array
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from engine.pipeline import (
    conform,
    geometry,
    kernel_exec,
    labels,
    row_delta,
    run_build,
    settle,
    settle_memo_keys,
    shapers,
    witness,
)
from engine.pipeline.fixtures import mini_spec

MINI = Path(__file__).resolve().parent / "review" / "fixtures" / "mini"
REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


@pytest.fixture(scope="module")
def guard(spec):
    """The crate's late-formation guard verdicts for the fixture spec, swept once for the module and passed to the formation calls below."""
    return kernel_exec.guard_sweep(spec)


class TestAlphabet:
    def test_twelve_symbols(self, spec):
        alphabet = conform.spec_alphabet(spec)
        assert sorted(ord(ch) for ch in alphabet) == [
            0x0020,
            0x00B7,
            0x200C,
            0xE650,
            0xE652,
            0xE653,
            0xE65A,
            0xE665,
            0xE667,
            0xE670,
            0xE679,
            0xE67A,
        ]

    def test_features_for_config(self):
        assert conform.features_for_config("default") == frozenset()
        assert conform.features_for_config("ss02+ss03") == frozenset({"ss02", "ss03"})


class TestNormalization:
    def test_expected_zwnj_sentinel(self):
        assert conform.normalize_expected(["qsIt", "uni200C", "qsTea"]) == [
            "qsIt",
            conform.ZWNJ_SENTINEL,
            "qsTea",
        ]

    def test_isolated_overlay_labels_render_one_copy_per_raw_token(self, spec):
        """Under the overlay each component of a ligature renders as its own copy, because the ss10 input substitution replaces every letter with its copy before formation. A boundary token renders as its own glyph."""
        tokens = shapers.isolated_overlay_tokens(spec, IT + TEA + OY + ZWNJ)
        assert shapers.isolated_overlay_labels(spec, tokens) == [
            "qsIt.ss10",
            "qsTea.ss10",
            "qsOy.ss10",
            "uni200C",
        ]


TEA, MAY, IT, OY = chr(0xE652), chr(0xE665), chr(0xE670), chr(0xE679)
ZWNJ = chr(0x200C)
DOT = chr(0x00B7)


class TestIsolatedOverlay:
    """`OVERLAY_CONFIGS` is exactly the acceptance configurations whose features activate an `overlay: isolated` taste set, `COSMETIC_CONFIGS` exactly the rest that hold an `overlay: cosmetic` set, and `SETTLEMENT_CONFIGS` the others. For an overlay configuration the conformance sweep takes everything from the registry and the font's `hmtx`, and never calls the crate; a cosmetic configuration settles as its settlement configuration does. The live registry knows every acceptance configuration's features."""

    def test_the_rosters_partition_the_acceptance_set_by_the_registry(self, spec):
        from engine.pipeline.model import cosmetic_features, isolated_overlay_active
        from engine.pipeline.spec_load import load_default_spec

        assert (
            conform.SETTLEMENT_CONFIGS + conform.OVERLAY_CONFIGS + conform.COSMETIC_CONFIGS
            == conform.ACCEPTANCE_CONFIGS
        )
        assert not set(conform.SETTLEMENT_CONFIGS) & set(conform.OVERLAY_CONFIGS)
        for registry_spec in (spec, load_default_spec()):
            overlays = tuple(
                config
                for config in conform.ACCEPTANCE_CONFIGS
                if isolated_overlay_active(registry_spec, conform.features_for_config(config))
            )
            assert overlays == conform.OVERLAY_CONFIGS
        live = load_default_spec()
        for config in conform.ACCEPTANCE_CONFIGS:
            assert conform.features_for_config(config) <= set(live.registry.features), config
        cosmetic = tuple(
            config
            for config in conform.ACCEPTANCE_CONFIGS
            if conform.features_for_config(config) & cosmetic_features(live)
            and not isolated_overlay_active(live, conform.features_for_config(config))
        )
        assert cosmetic == conform.COSMETIC_CONFIGS
        inputs = settle_memo_keys.SettleMemoInputs(rune_digests={}, code="code", data="data")
        assert set(conform.settle_memo_files(Path("build"), spec, inputs)) == set(conform.SETTLEMENT_CONFIGS)


class TestRawLabels:
    def test_formation_folds_the_ligature(self, spec, guard):
        assert conform.raw_labels(spec, TEA + OY, frozenset(), guard) == ["qsTea_qsOy"]

    def test_zwnj_locks_its_follower_with_or_without_an_entry(self, spec, guard):
        labels = conform.raw_labels(spec, ZWNJ + TEA + IT, frozenset(), guard)
        assert labels == ["uni200C", "qsTea.noentry", "qsIt"]
        assert not any(stance.surface.entries for stance in spec.runes["qsTea_qsOy"].stances.values())
        labels = conform.raw_labels(spec, ZWNJ + TEA + OY + IT, frozenset(), guard)
        assert labels == ["uni200C", "qsTea_qsOy.noentry", "qsIt"]

    def test_marker_renaming_applies_under_features(self, spec, guard):
        assert conform.raw_labels(spec, MAY + TEA, frozenset({"ss03"}), guard) == ["qsMay", "qsTea.ss03"]

    def test_marker_and_lock_compose(self, spec, guard):
        labels = conform.raw_labels(spec, ZWNJ + TEA, frozenset({"ss02", "ss03"}), guard)
        assert labels == ["uni200C", "qsTea.ss02_ss03.noentry"]

    def test_namer_dot_does_not_lock(self, spec, guard):
        assert conform.raw_labels(spec, DOT + IT, frozenset(), guard) == ["periodcentered", "qsIt"]


class TestConformanceMerge:
    def _result(
        self,
        config: str,
        sequences: int = 100,
        shaping_runs: int = 100,
        divergences: Sequence[conform.Divergence] = (),
        notes: Sequence[str] = (),
        modes: Sequence[str] = (),
        alphabet: Sequence[str] = (),
    ) -> conform.ConformanceConfigResult:
        result = conform.ConformanceConfigResult(
            config=config,
            sequences=sequences,
            shaping_runs=shaping_runs,
            notes=list(notes),
            modes=list(modes),
        )
        index = {symbol: position for position, symbol in enumerate(alphabet)}
        previous, within = None, 0
        for divergence in divergences:
            within = within + 1 if divergence.text == previous else 0
            previous = divergence.text
            rank = 0
            for symbol in divergence.text:
                rank = rank * len(index) + index[symbol]
            kinds = result.divergences_by_kind
            kinds[divergence.kind] = kinds.get(divergence.kind, 0) + 1
            result.first_seen.setdefault(divergence.kind, (len(divergence.text), rank, within))
            if len(result.exemplars) < conform.EXEMPLAR_LIMIT:
                result.exemplars.append(conform.DivergenceExemplar(divergence, len(divergence.text), rank))
        return result

    def test_sequences_come_from_the_first_result_and_shaping_runs_sum(self):
        merged = conform.merge_conformance_results(
            Path("Senior-Regular.otf"),
            [self._result("default", shaping_runs=120), self._result("ss02", shaping_runs=110)],
        )
        assert merged.sequences == 100
        assert merged.shaping_runs == 230
        assert merged.passed is True

    def test_divergences_and_notes_concatenate_in_caller_order(self):
        divergence = conform.Divergence(
            text="", config="ss02", position=0, expected="qsPea", got="qsPea.alt", kind="name"
        )
        merged = conform.merge_conformance_results(
            Path("Senior-Regular.otf"),
            [
                self._result("default", notes=["default: first"]),
                self._result(
                    "ss02", notes=["ss02: second"], divergences=[divergence], alphabet=tuple(divergence.text)
                ),
            ],
        )
        assert merged.notes == ["default: first", "ss02: second"]
        assert [exemplar.divergence for exemplar in merged.exemplars] == [divergence]
        assert merged.divergences_by_kind == {"name": 1}
        assert merged.passed is False

    def test_more_divergences_than_the_limit_keep_the_concatenations_first_exemplars(self):
        """Each configuration's tally keeps only its own first `EXEMPLAR_LIMIT` divergences, and the merge concatenates those. With more divergences than the limit in one configuration and across all of them, the merged exemplars must be the first `EXEMPLAR_LIMIT` of every configuration's divergences concatenated in caller order, each tagged with its text's length and product-order rank, and the counts must cover every divergence, including the ones no exemplar holds."""
        alphabet = ("a", "b", "c")
        texts = [
            "".join(combo) for length in (1, 2, 3) for combo in itertools.product(alphabet, repeat=length)
        ]
        per_config = {
            config: [
                conform.Divergence(text, config, 0, "want", "got", ("name", "gap", "length")[index % 3])
                for index, text in enumerate(texts[:count])
            ]
            for config, count in (("default", 7), ("ss03", conform.EXEMPLAR_LIMIT + 5), ("ss04", 4))
        }
        concatenated = [divergence for divergences in per_config.values() for divergence in divergences]
        assert len(concatenated) > conform.EXEMPLAR_LIMIT
        merged = conform.merge_conformance_results(
            Path("Senior-Regular.otf"),
            [
                self._result(config, divergences=divergences, alphabet=alphabet)
                for config, divergences in per_config.items()
            ],
        )
        assert [exemplar.divergence for exemplar in merged.exemplars] == concatenated[
            : conform.EXEMPLAR_LIMIT
        ]
        ranks = {
            "".join(combo): rank
            for length in (1, 2, 3)
            for rank, combo in enumerate(itertools.product(alphabet, repeat=length))
        }
        for exemplar in merged.exemplars:
            text = exemplar.divergence.text
            assert (exemplar.length, exemplar.rank) == (len(text), ranks[text])
        by_kind: dict[str, int] = {}
        for divergence in concatenated:
            by_kind[divergence.kind] = by_kind.get(divergence.kind, 0) + 1
        assert list(merged.divergences_by_kind.items()) == list(by_kind.items())
        assert merged.divergence_count == len(concatenated)
        assert merged.passed is False

    def test_first_seen_orders_kinds_as_one_walk_whatever_the_split(self):
        """A tally records where each kind first appears. Results that split a configuration's texts by last symbol, merged by each kind's earliest `first_seen`, must give the kind order of one tally over every text in walk order, even when the split's own order (here the last symbol) disagrees with it."""
        alphabet = ("a", "b", "c")
        kinds_of = {"b": ("gap", "length"), "ba": ("name",), "cc": ("name",)}
        texts = ["".join(combo) for length in (1, 2) for combo in itertools.product(alphabet, repeat=length)]

        def tallied(selected: list[str]) -> conform.ConformanceConfigResult:
            divergences = [
                conform.Divergence(text, "default", 0, "want", "got", kind)
                for text in selected
                for kind in kinds_of.get(text, ())
            ]
            return self._result("default", divergences=divergences, alphabet=alphabet)

        whole = tallied(texts)
        assert whole.first_seen == {"gap": (1, 1, 0), "length": (1, 1, 1), "name": (2, 3, 0)}
        units = [tallied([text for text in texts if text[-1] == last]) for last in alphabet]
        assert list(units[0].divergences_by_kind) == ["name"]
        earliest: dict[str, tuple[int, int, int]] = {}
        for unit in units:
            for kind, seen in unit.first_seen.items():
                earliest[kind] = min(earliest.get(kind, seen), seen)
        assert sorted(earliest, key=earliest.__getitem__) == list(whole.divergences_by_kind)

    def test_modes_union_sorted_after_the_config_notes(self):
        merged = conform.merge_conformance_results(
            Path("Senior-Regular.otf"),
            [
                self._result("default", notes=["default: note"], modes=["mode-b"]),
                self._result("ss02", modes=["mode-a", "mode-b"]),
            ],
        )
        assert merged.notes == ["default: note", "mode-a", "mode-b"]
        assert merged.passed is True

    def test_empty_results_merge_to_an_empty_pass(self):
        merged = conform.merge_conformance_results(Path("Senior-Regular.otf"), [])
        assert merged.sequences == 0
        assert merged.shaping_runs == 0
        assert merged.passed is True


def _tea_prefers_half_before_may(spec):
    """A rune edit that changes settlement: ·Tea gets an absolute preference for its half stance before ·May, which changes what the ·Tea·May windows settle to and nothing else."""
    import dataclasses

    from engine.pipeline import model

    tea = spec.runes["qsTea"]
    prefer = model.PolicyRecord(
        kind="prefer",
        stance="half",
        mode="absolute",
        when=model.When(right=model.Condition(family=("qsMay",))),
    )
    runes = dict(spec.runes)
    runes["qsTea"] = dataclasses.replace(tea, policy=dataclasses.replace(tea.policy, prefer=(prefer,)))
    return dataclasses.replace(spec, runes=runes)


def _tea_oy_refuses_its_exit(spec):
    """An edit to the ligature rune and to neither component's file: `·Tea+·Oy` refuses its baseline exit before every letter, so every window whose left slot is a formed `·Tea+·Oy` settles to a break where the unedited spec joins, while ·Tea's and ·Oy's own windows are unchanged."""
    import dataclasses

    from engine.pipeline import model

    ligature = spec.runes["qsTea_qsOy"]
    letters = tuple(
        sorted(name for name, info in spec.registry.families.items() if info.codepoint is not None)
    )
    refuse = model.PolicyRecord(
        kind="refuse", exit="baseline", when=model.When(right=model.Condition(family=letters))
    )
    runes = dict(spec.runes)
    runes["qsTea_qsOy"] = dataclasses.replace(
        ligature, policy=dataclasses.replace(ligature.policy, refuse=(refuse,))
    )
    return dataclasses.replace(spec, runes=runes)


def _without_the_tea_oy_ligature(spec):
    """`spec` with the ·Tea+·Oy ligature gone, as deleting its rune file and its registry entry leaves it: no rune, no registry family and no predicate-class membership, so ·Tea followed by ·Oy settles as two letters and no cell of the ligature has a display name. ·May's condition that names the ligature among its left families names a family nothing forms."""
    import dataclasses

    name = "qsTea_qsOy"
    registry = dataclasses.replace(
        spec.registry,
        families={family: info for family, info in spec.registry.families.items() if family != name},
        predicate_classes={
            label: members - {name} for label, members in spec.registry.predicate_classes.items()
        },
    )
    runes = {rune_name: rune for rune_name, rune in spec.runes.items() if rune_name != name}
    return dataclasses.replace(spec, runes=runes, registry=registry)


class TestConformSummary:
    def test_a_conformance_summary_stays_in_its_established_shape(self, tmp_path):
        """The summary keeps its fields, and a second sweep whose summary comes out the same, as gate:conform's or either deep sweep's, leaves the file in place, keeping its inode and its modification time, here set long ago so that any write would move it."""
        import json
        import os

        report = conform.merge_conformance_results(Path("Senior-Regular.otf"), [])
        path = tmp_path / "conform_summary.json"
        report.write(path)
        recorded = json.loads(path.read_text())
        assert set(recorded) == {
            "font",
            "sequences",
            "shaping_runs",
            "divergences",
            "divergences_by_kind",
            "pass",
            "notes",
        }
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        inode = path.stat().st_ino
        report.write(path)
        assert (path.stat().st_ino, path.stat().st_mtime_ns) == (inode, 1_000_000_000)


class TestRawLabelsLateFormation:
    """`raw_labels` forms ligatures through `settle.form_ligatures`, so the late-formation guard applies to the replayed labels as it does to the kernel's stream. The mini spec's qsDay_qsUtter case carries the guard's worked example."""

    def test_guard_keeps_the_pair_unformed_before_low(self, spec, guard):
        day, utter, low = chr(0xE653), chr(0xE67A), chr(0xE667)
        assert conform.raw_labels(spec, day + utter + low, frozenset(), guard) == [
            "qsDay",
            "qsUtter",
            "qsLow",
        ]
        assert conform.raw_labels(spec, day + utter, frozenset(), guard) == ["qsDay_qsUtter"]


class TestSettledWindowWalk:
    """The memo keys on the raw window from `_window_rights`: every slot one settlement can read, with `#NA` only past a boundary or the edge. So the walk must match an unmemoized settlement of the same tokens, and its keys must agree with `witness._matched_windows`, which reads the same raw slots. The risk is a key that leaves out a slot the kernel can read, which would replay a wrong outcome somewhere. Both paths run exhaustively here: the walk reuses its memo from the second text on, while the reference settles every text as its own sequence. Rule matching is not part of the walk; `witness._matched_windows` does it for the build's certificate check, so the tests that need rules exercise it there."""

    SWEEP_CHUNK = 4096

    def _sweep(self, spec, features, alphabet, max_length, rules_by_input=None, memo=None):
        """Sweep every text up to `max_length`, comparing the walk's settled stream and names with an unmemoized settlement of the same formed tokens, and checking that every window `witness._matched_windows` reads is in the walk's memo. Both sides use the crate, so what this tests is the memo's keying: the walk settles a window once and replays it wherever the key recurs, while the reference settles each text on its own, so a key that dropped a slot settlement can read shows up as a wrong outcome. Texts go through in chunks so the reference's decoded traces stay bounded in memory; the walk keeps its memo across chunks. With `rules_by_input`, the replay also matches those rules and returns its (window, first-matching rule) pairs for the rule-matching tests to check. With `memo`, the walk loads that settle memo file first, so a file another producer wrote is checked against the same reference."""
        import itertools

        guard = kernel_exec.guard_sweep(spec)
        walker = conform._SettledWindowWalk(spec, features, {}, guard, memo=memo)
        replayed: list[tuple[tuple[str, ...], int | None]] = []
        for length in range(1, max_length + 1):
            stream = itertools.product(alphabet, repeat=length)
            while True:
                texts = ["".join(combo) for combo in itertools.islice(stream, self.SWEEP_CHUNK)]
                if not texts:
                    break
                walked = walker.walk_many(texts)
                reference = kernel_exec.settle_sequences(
                    spec,
                    [
                        (
                            settle.form_ligatures(
                                spec,
                                settle.tokens_from_codepoints(spec, [ord(ch) for ch in text]),
                                guard,
                            ),
                            features,
                        )
                        for text in texts
                    ],
                )
                for text, (settled, names), traces in zip(texts, walked, reference):
                    assert traces is not None
                    expected = [trace.settled for trace in traces]
                    assert settled == expected, text
                    assert names == [
                        (
                            conform._BOUNDARY_KIND_LABELS[item.cell.rune]
                            if settle.is_boundary_settled(item)
                            else geometry.display_name(spec, item.cell)
                        )
                        for item in expected
                    ], text
                    for _index, window, _matched in witness._matched_windows(
                        spec, text, features, guard, names, {}
                    ):
                        assert window in walker.windows, (text, window)
                    if rules_by_input is not None:
                        replayed += [
                            (window, matched)
                            for _index, window, matched in witness._matched_windows(
                                spec, text, features, guard, names, rules_by_input
                            )
                        ]
        return walker, replayed

    @pytest.mark.parametrize(
        "features",
        [frozenset(), frozenset({"ss03"}), frozenset({"ss02", "ss03"})],
        ids=["default", "ss03", "ss02+ss03"],
    )
    def test_the_walk_matches_the_unmemoized_pair_over_the_mini_alphabet(self, spec, features):
        self._sweep(spec, features, conform.spec_alphabet(spec), 4)

    def test_deep_slot_keys_replay_the_real_chains(self):
        """The mini spec has no depth-3 or depth-4 prefers, so this test uses the real spec: the chain letters of its deep inputs plus a space, swept to length 5 so both right3 and right4 are reachable. The walk keys its deep slots on raw labels, which is finer than the table's own grain, so some memo key must have its third slot open, not `#NA`."""
        import warnings

        from engine.pipeline.spec_load import load_default_spec

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            real_spec = load_default_spec()
        alphabet = tuple(chr(cp) for cp in (0x0020, 0xE652, 0xE653, 0xE665, 0xE666, 0xE679, 0xE67A))
        walker, _replayed = self._sweep(real_spec, frozenset(), alphabet, 5)
        assert any(key[4] != "#NA" for key in walker.windows), "no window opened its third slot"

    def test_prospect_live_slots_agree_between_walk_and_replay(self, monkeypatch):
        """Under the simulated-prospect default, the windows of `fixtures.prospect_spec` where A precedes B and C have a live third slot that the table enumerates. The memoized walk and the unmemoized replay must agree on it, and the replay's rule matching over the raw labels must fire the table's rules."""
        from engine.pipeline import fixtures
        from engine.pipeline.kernel_exec import build_tables

        monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", True)
        spec = fixtures.prospect_spec()
        decision = build_tables(spec, frozenset())[0]
        assert any(row.right3 != "#NA" for row in decision.transitions)
        assert any(rule.look3 for rule in decision.rules)
        assert decision.deep_classes
        rules_by_input = witness._renamed_rules_by_input(spec, frozenset(), decision)
        _walker, replayed = self._sweep(spec, frozenset(), conform.spec_alphabet(spec), 5, rules_by_input)
        assert any(matched is not None for _window, matched in replayed)

    def test_synthetic_depth4_replay_matches_the_rules_of_an_r4_class_table(self):
        """Class tokens at depth 4 with real rules: the mini spec plus a reach-3 chain on ·Tea, built under the default modes, creates an r4 class at the ·Tea·May·May·May windows. `witness._matched_windows`, which the witness stage uses, must match that table's rules over the raw labels, and the walk must still settle those texts correctly."""
        import dataclasses

        from engine.pipeline import fixtures, model
        from engine.pipeline.kernel_exec import build_tables

        spec = fixtures.mini_spec()
        tea = spec.runes["qsTea"]
        chain = model.Condition(
            family=("qsMay",),
            then=model.Condition(
                family=("qsMay",),
                then=model.Condition(
                    family=("qsMay",),
                    then=model.Condition(family=("qsIt",)),
                ),
            ),
        )
        record = model.PolicyRecord(
            kind="prefer", stance="half", mode="absolute", when=model.When(right=chain)
        )
        runes = dict(spec.runes)
        runes["qsTea"] = dataclasses.replace(tea, policy=dataclasses.replace(tea.policy, prefer=(record,)))
        spec = dataclasses.replace(spec, runes=runes)
        decision = build_tables(spec, frozenset())[0]
        assert any(row.right4 in decision.deep_classes for row in decision.transitions)
        rules_by_input = witness._renamed_rules_by_input(spec, frozenset(), decision)
        alphabet = tuple(
            chr(codepoint)
            for codepoint in (
                spec.runes["qsTea"].codepoint,
                spec.runes["qsMay"].codepoint,
                spec.runes["qsIt"].codepoint,
            )
            if codepoint is not None
        ) + (" ",)
        _walker, replayed = self._sweep(spec, frozenset(), alphabet, 5, rules_by_input)
        assert any(matched is not None for _window, matched in replayed)

    def test_prefill_then_walk_matches_walk_with_misses(self, spec, guard):
        """`prefill` and `walk` return the same results but differ in cost. A walker given its texts up front serves each from the memo, so `single_settles` stays zero, while a walker asked one text at a time spends a kernel invocation on every miss. The counter shows a caller that forgot to prefill what that costs."""
        import itertools

        features = frozenset()
        alphabet = conform.spec_alphabet(spec)
        texts = ["".join(pair) for pair in itertools.islice(itertools.product(alphabet, repeat=2), 6)]
        prefilled = conform._SettledWindowWalk(spec, features, {}, guard)
        prefilled.prefill(texts)
        assert prefilled.single_settles == 0
        lazy = conform._SettledWindowWalk(spec, features, {}, guard)
        assert [prefilled.walk(text) for text in texts] == [lazy.walk(text) for text in texts]
        assert prefilled.single_settles == 0
        assert lazy.single_settles > 0

    def test_one_memo_key_settles_its_distinct_case_lines_alike(self, spec, guard):
        """`_window_rights` writes `#NA` past a boundary, so several distinct raw case lines share one memo key, and the walk asks the crate only about the first. With `audit_dedupe` on, the walk also settles each later line and asserts it matches the memoized outcome. The mini alphabet at depth 4 has enough such collisions to test this."""
        import itertools

        features = frozenset()
        alphabet = conform.spec_alphabet(spec)
        walker = conform._SettledWindowWalk(spec, features, {}, guard, audit_dedupe=True)
        walker.walk_many(
            ["".join(combo) for length in range(1, 5) for combo in itertools.product(alphabet, repeat=length)]
        )
        assert walker.audit_multi_keys, "no memo key carried a second distinct raw window"
        assert walker.audit_extra_rows

    def test_a_dropping_walk_prefills_past_a_refusal_and_raises_only_when_it_is_walked(
        self, spec, guard, monkeypatch
    ):
        """`on_error` exists for the certificate check. Its prefill covers every certificate at once, so a window the crate refuses in one certificate must not stop the check before the other rules are read. With `on_error="drop"` the refusal is memoized and the text that reached it stops advancing; the refusal is raised when a later walk reaches that key, against the one rule whose certificate carried it. The default mode stays strict, and the same prefill raises."""
        refused = "qsTea"
        clean, refusing_text = chr(0xE665) + chr(0xE670), chr(0xE665) + chr(0xE652)
        original = kernel_exec.settle_windows

        def injecting(asked_spec, cases, features, **rest):
            results = original(asked_spec, cases, features, **rest)
            hits = [
                index
                for index, case in enumerate(cases)
                if case.split("\t")[kernel_exec.CASE_INPUT_FIELD] == refused
            ]
            if not hits:
                return results
            if rest.get("on_error") != "drop":
                raise settle.SettleError(f"{refused}: the injected refusal", "E-INCOMPARABLE")
            for index in hits:
                results[index] = None
            return results

        monkeypatch.setattr(kernel_exec, "settle_windows", injecting)
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, on_error="drop")
        walker.prefill([clean, refusing_text])
        settled, _names = walker.walk(clean)
        assert [item.cell.rune for item in settled] == ["qsMay", "qsIt"]
        with pytest.raises(settle.SettleError):
            walker.walk(refusing_text)
        with pytest.raises(settle.SettleError):
            walker.walk_many([clean, refusing_text])
        strict = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        with pytest.raises(settle.SettleError):
            strict.prefill([clean, refusing_text])

    @pytest.mark.slow
    def test_the_real_alphabet_keys_its_distinct_case_lines_alike(self):
        """The same audit over the live runes at depth 3, with the shipping alphabet and the key collisions `gate:conform` depends on. Marked slow because it settles every distinct raw window the depth-3 sweep reaches, not one per memo key."""
        import itertools
        import warnings

        from engine.pipeline.spec_load import load_default_spec

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            real_spec = load_default_spec()
        features = frozenset()
        alphabet = conform.spec_alphabet(real_spec)
        walker = conform._SettledWindowWalk(
            real_spec, features, {}, kernel_exec.guard_sweep(real_spec), audit_dedupe=True
        )
        for length in range(1, 4):
            stream = itertools.product(alphabet, repeat=length)
            while True:
                texts = ["".join(combo) for combo in itertools.islice(stream, self.SWEEP_CHUNK)]
                if not texts:
                    break
                walker.walk_many(texts)
        assert walker.audit_multi_keys
        assert walker.audit_extra_rows


def _dump_parts(dump: Path) -> tuple[dict, list[bytes], list[bytes], bytes]:
    """Split a window memo the crate wrote into its head, label lines, record lines and row bytes."""
    data = dump.read_bytes()
    head_line, _, _ = data.partition(b"\n")
    head = json.loads(head_line.decode().partition("\t")[2])
    parts = data.split(b"\n", 1 + head["labels"] + head["records"])
    return head, parts[1 : 1 + head["labels"]], parts[1 + head["labels"] : -1], parts[-1]


def _write_dump(
    dump: Path, head: dict, labels: list[bytes], records: list[bytes], rows: list[tuple[int, ...]]
) -> None:
    """Write a window memo in the crate's layout, with the head's counts taken from what is written."""
    head = {**head, "rows": len(rows), "labels": len(labels), "records": len(records)}
    code = "<" + {2: "H", 4: "I"}[head["width"]] * 7
    body = b"".join(struct.pack(code, *row) for row in rows)
    text = f"# {kernel_exec.REPLAY_MEMO_FORMAT}\t{json.dumps(head, separators=(',', ':'))}\n".encode()
    dump.write_bytes(text + b"".join(line + b"\n" for line in [*labels, *records]) + body)


def _seed(memo: conform.SettleMemoFile | None, walker: conform._SettledWindowWalk) -> bool:
    """Write every window `walker` holds, less its refusals, as generation 0's base of `memo` under a head of its own (`conform._write_settle_memo_base`), as a first full replay over the same texts writes its refill, and return whether it was written."""
    assert memo is not None
    rows = [
        (window, cast(conform._Outcome, outcome))
        for window, outcome in walker.windows.items()
        if not isinstance(outcome, conform._RefusedWindow)
    ]
    return conform._write_settle_memo_base(memo, *conform._memo_columns(rows))


def _held(walker: conform._SettledWindowWalk) -> dict[conform._Window, conform._Outcome]:
    """`walker`'s windows, for a walk that met no refusal."""
    assert not any(isinstance(outcome, conform._RefusedWindow) for outcome in walker.windows.values())
    return cast(dict[conform._Window, conform._Outcome], walker.windows)


def _replay_refill(items) -> conform.ReplayMemoRows:
    """`items`, (window, outcome) pairs, as the refill a full replay reads from the crate (`conform.read_replay_memo`): the memo's merged tables, and its key and value columns in their id space. Equal outcomes from different walks are one object, as one walk's are."""
    shared: dict = {}
    labels, outcomes, columns, values = conform._memo_columns(
        (window, shared.setdefault(outcome, outcome)) for window, outcome in items
    )
    tables = conform._memo_tables(labels, outcomes)
    folded = tuple(
        memoryview(array(tables.typecode, map(tables.canon.__getitem__, column))) for column in columns
    )
    folded_values = memoryview(array(tables.value_typecode, map(tables.canon_outcomes.__getitem__, values)))
    return conform.ReplayMemoRows(tables, folded, folded_values, len(values))


def _replay(memo: conform.SettleMemoFile, spec, items) -> row_delta.Head:
    """Refill `memo` as a full replay whose texts reach exactly `items` does (`run_build.replay_and_absorb`): plan its route, compare the refill with the standing memo on the segment route, which writes a segment of what differs, or lay the refill out whole on a base route or where the standing memo does not read, and commit the head with every part under `memo`'s stamp and keys."""
    plan = conform.plan_settle_memos({memo.path.name: memo})
    route = plan.routes[memo.path.name]
    refill = _replay_refill(items)
    if route.route == conform.SEGMENT_ROUTE:
        compared = conform.compare_replay(memo, spec, refill, route)
        assert not isinstance(compared, str), compared
        if compared is not None:
            part = None if compared.segment is None else route.write(compared.segment)
            return route.commit(memo, part, restamp=True)
        route = route.unusable()
    return route.commit(memo, route.write(refill.finish(memo)), restamp=True)


def _reference_probe(
    store: conform._MemoStore,
    refill: conform.ReplayMemoRows,
    label_map: Sequence[int],
    outcome_map: Sequence[int],
) -> tuple[bytearray, bytearray]:
    """The flags `conform._probe_refill` must return, found with the probe a walk makes (`_MemoStore._locate`): each refill row in turn, its ids moved through the maps, kept at the newest live standing row of its window when that row settles alike, and taken, with that row named, when it does not; taken too where a label has no standing id, no live row holds the window, or its row is already named. Then every live standing row no refill row kept is named."""
    dead = store.dead
    named = bytearray(len(dead))
    kept = bytearray(len(dead))
    taken = bytearray(refill.rows)
    keys = zip(*(map(label_map.__getitem__, column) for column in refill.columns))
    for row, (key, value) in enumerate(zip(keys, map(outcome_map.__getitem__, refill.values))):
        if -1 in key:
            taken[row] = 1
            continue
        found = store._locate(key, dead)
        if found is None or named[found[0]]:
            taken[row] = 1
            continue
        at, part = found
        if part.values[at - part.offset] == value:
            kept[at] = 1
        else:
            named[at] = 1
            kept[at] = 0
            taken[row] = 1
    return taken, bytearray(map(operator.not_, map(operator.or_, dead, kept)))


def _reference_index(columns: Sequence[Sequence[int]], values: array) -> tuple[array, bytearray | None]:
    """The index and keep mask `conform._memo_index` must give over `columns`, built a row at a time: the smallest power-of-two slot count at least twice the rows, each row placed at the first empty slot from the top bits of its hash (each id times its column's constant in `conform._MEMO_MIX`, summed modulo 2^64), and a row whose key an earlier row holds dropped, its value given to that row in `values`, with the index renumbered over the rows kept."""
    rows = len(values)
    slots = 1 << (2 * rows - 1).bit_length() if rows else 0
    index = array("I", [0]) * slots
    keep: bytearray | None = None
    for row, key in enumerate(zip(*columns)):
        hashed = sum(label * mix for label, mix in zip(key, conform._MEMO_MIX)) & ((1 << 64) - 1)
        slot = hashed >> (64 - (slots.bit_length() - 1))
        while True:
            other = index[slot]
            if not other:
                index[slot] = row + 1
                break
            if tuple(column[other - 1] for column in columns) == key:
                values[other - 1] = values[row]
                keep = bytearray(b"\x01") * rows if keep is None else keep
                keep[row] = 0
                break
            slot = (slot + 1) & (slots - 1)
    if keep is not None:
        renumber = [0, *itertools.accumulate(keep)]
        index = array("I", map(renumber.__getitem__, index))
    return index, keep


def _memo_files(memo: conform.SettleMemoFile) -> dict[str, tuple[bytes, int]]:
    """Every file of `memo`'s output in its directory, its head and its parts, by name, with its bytes and modification time."""
    return {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(memo.path.parent.glob(f"{memo.path.name}*"))
        if path.is_file()
    }


def _base_bytes(memo: conform.SettleMemoFile) -> bytes:
    """The bytes of the base `memo`'s head lists, a head that lists no segment: the memo's whole file."""
    head = row_delta.read_head(memo.path.parent, memo.path.name)
    assert head is not None and not head.segments
    return (memo.path.parent / head.base.name).read_bytes()


def _rebased(memo: conform.SettleMemoFile, data: bytes) -> None:
    """Put `data` in place of the base `memo`'s head lists, a head that lists no segment, and commit the head again with the base's new size and sha256, as if a writer had written `data` as that base: a base the plan's size and sha256 checks pass, whose damage only its header check, a load or a probe finds."""
    directory = memo.path.parent
    head = row_delta.read_head(directory, memo.path.name)
    assert head is not None and not head.segments
    base = directory / head.base.name
    base.write_bytes(data)
    row_delta.commit(
        directory,
        replace(head, base=replace(head.base, size=len(data), sha256=row_delta.file_sha256(base))),
    )


def _texts_to_depth(spec, max_length=3):
    """Every text of the fixture alphabet up to `max_length` characters, the text set the memo tests walk."""
    alphabet = conform.spec_alphabet(spec)
    return [
        "".join(combo)
        for length in range(1, max_length + 1)
        for combo in itertools.product(alphabet, repeat=length)
    ]


class TestCrateEmittedSettleMemo:
    """The string replay writes a window memo in the crate's label format, and the build's streaming absorb (`read_replay_memo`, then the finished file written as a base) converts it into a settle memo file. The byte proof holds that absorb to the in-memory one (`absorb_replay_memo`) over the same dump. The main test sweeps a walk over a file the crate wrote: a key converted wrongly misses instead of returning a wrong outcome, so the check on the label conversion is that the walk settles nothing (`fresh_windows`), and the check on outcomes is the settled stream against the unmemoized reference. The other tests hold the converted file to the same rules as one the conformance sweep writes (stamp, family keys, per-family retirement) and check the conversion's refusals."""

    STAMP = "replay-stamp-a"

    @pytest.fixture(scope="class")
    def dumps_dir(self, tmp_path_factory, spec):
        out_dir = tmp_path_factory.mktemp("replay-memo")
        run_build.build_tables(spec, out_dir)
        for config in conform.SETTLEMENT_CONFIGS:
            dump = kernel_exec.replay_memo_dump(out_dir, config)
            kernel_exec.replay_memo_walk(
                kernel_exec._spec_dump(spec),
                out_dir,
                config,
                max_length=4,
                symbols=len(conform.spec_alphabet(spec)),
                read=lambda source, dump=dump: dump.write_bytes(source.read()),
            )
        return out_dir

    @pytest.fixture(scope="class")
    def reduced_dumps_dir(self, tmp_path_factory, spec):
        """`dumps_dir` over the fixture spec without the ·Tea+·Oy ligature (`_without_the_tea_oy_ligature`)."""
        reduced = _without_the_tea_oy_ligature(spec)
        out_dir = tmp_path_factory.mktemp("replay-memo-reduced")
        run_build.build_tables(reduced, out_dir)
        for config in conform.SETTLEMENT_CONFIGS:
            dump = kernel_exec.replay_memo_dump(out_dir, config)
            kernel_exec.replay_memo_walk(
                kernel_exec._spec_dump(reduced),
                out_dir,
                config,
                max_length=4,
                symbols=len(conform.spec_alphabet(reduced)),
                read=lambda source, dump=dump: dump.write_bytes(source.read()),
            )
        return out_dir

    def _memo(self, tmp_path, config="default", stamp=STAMP, keys=None):
        return conform.SettleMemoFile(tmp_path / f"settle-memo-{config}.bin", stamp, dict(keys or {}))

    @staticmethod
    def _absorb(dump, memo, spec, config):
        """Absorb `dump` as a first full replay does: `read_replay_memo` over its bytes, then the finished file written as generation 0's base of `memo` under a head of its own (`conform.SettleMemoRoute.put` on the `first` route), returning the row count."""
        with dump.open("rb") as stream:
            rows = conform.read_replay_memo(stream, spec, config, dump)
        route = conform.SettleMemoRoute(memo.path.name, memo.path.parent, conform.BASE_ROUTE, "first")
        assert route.put(memo, rows.finish(memo)) is not None
        return rows.rows

    @staticmethod
    def _through_pipe(dump, memo, spec, config, name):
        """Read `dump` as `_absorb` does, its bytes fed through a pipe by a thread of their own, as the crate writes a full replay's memo, with `name` naming the stream as the build's walk names it (`kernel_exec.replay_memo_dump`), and return the bytes of the file it finishes under `memo`'s stamp and keys (`conform.ReplayMemoRows.finish`)."""
        source, sink = os.pipe()
        data = dump.read_bytes()

        def feed():
            with os.fdopen(sink, "wb") as stream:
                stream.write(data)

        writer = threading.Thread(target=feed, daemon=True)
        try:
            writer.start()
        except BaseException:
            os.close(sink)
            raise
        try:
            with os.fdopen(source, "rb") as stream:
                rows = conform.read_replay_memo(stream, spec, config, name)
        finally:
            writer.join()
        return b"".join(rows.finish(memo).pieces())

    def test_a_dump_through_a_pipe_absorbs_to_the_bytes_the_in_memory_absorb_writes(
        self, spec, dumps_dir, tmp_path, monkeypatch
    ):
        """The streaming absorb lays out the file `absorb_replay_memo` lays out from the same dump, byte for byte: over the crate's narrow dumps for `default` and `ss03`; over a wide dump with more than 65,536 labels, so the dump's rows and the file's id columns are both `I`; and over a dump whose rows use two pairs of record ids as their lefts, each pair sharing one display name that no raw label spells, which takes the row check over the same columns, where the second pair's merged ids lie past the first repeat, and merges each pair's rows into one, and still matches. Only that last dump reaches the row check."""
        checked: list[object] = []
        check = conform._check_respelled_rows
        monkeypatch.setattr(
            conform,
            "_check_respelled_rows",
            lambda *arguments: (checked.append(arguments[-1]), check(*arguments)),
        )

        def same(dump, config, name):
            in_memory = self._memo(tmp_path / "in-memory" / name, config)
            streamed = self._memo(tmp_path / "streamed" / name, config)
            conform.absorb_replay_memo(dump, in_memory, spec, config)
            data = self._through_pipe(
                dump, streamed, spec, config, kernel_exec.replay_memo_dump(tmp_path, config)
            )
            assert data == in_memory.path.read_bytes(), name
            header, _offset = conform._memo_part_header(memoryview(data))
            assert (header["format"], header["stamp"]) == (conform.SETTLE_MEMO_FORMAT, streamed.stamp), name
            return header

        for config in ("default", "ss03"):
            assert same(kernel_exec.replay_memo_dump(dumps_dir, config), config, config)["typecode"] == "H"
        head, labels, records, body = _dump_parts(kernel_exec.replay_memo_dump(dumps_dir, "default"))
        rows = list(struct.iter_unpack("<7H", body))
        filler = [f"qsFiller{index}".encode() for index in range(1 << 16)]
        wide = tmp_path / "wide.bin"
        _write_dump(
            wide,
            {**head, "width": 4},
            [*labels, *filler],
            records,
            [(row[0], row[1] + len(filler) if row[1] >= len(labels) else row[1], *row[2:]) for row in rows],
        )
        assert same(wide, "default", "wide")["typecode"] == "I"
        assert not checked

        def twin(line):
            record = json.loads(line)
            return json.dumps(
                {**record, "extension": record["extension"] + 1}, separators=(",", ":")
            ).encode()

        shown, _ = conform._replay_memo_tables(labels, records, spec, "default", "the fixture's dump")
        fresh: dict[str, bytes] = {}
        for name, line in zip(shown[len(labels) :], records):
            if name not in shown[: len(labels)]:
                fresh.setdefault(name, line)
        first, other = list(fresh.values())[:2]
        names = [line.decode() for line in labels]
        edge, na, pea, tea = (names.index(label) for label in ("#EDGE", "#NA", "qsPea", "qsTea"))
        repeated = tmp_path / "repeated.bin"
        _write_dump(
            repeated,
            head,
            labels,
            [first, twin(first), other, twin(other)],
            [
                (pea, len(labels), tea, edge, na, na, 0),
                (pea, len(labels) + 1, tea, edge, na, na, 0),
                (pea, len(labels) + 2, tea, edge, na, na, 2),
                (pea, len(labels) + 3, tea, edge, na, na, 2),
                (tea, len(labels), pea, edge, na, na, 1),
            ],
        )
        assert same(repeated, "default", "repeated")["rows"] == 3
        assert checked == [repeated, kernel_exec.replay_memo_dump(tmp_path, "default")]

    @pytest.mark.parametrize("config", ["default", "ss03"])
    def test_the_absorbed_memo_serves_every_window_the_walk_reaches_and_settles_alike(
        self, spec, dumps_dir, tmp_path, config
    ):
        """The sweep to the replay's maximum length, with a walk carrying the crate-written file, settles nothing (every key the walk forms is one the conversion wrote), and its streams and names equal the unmemoized reference. `ss03` exercises the marker renaming on the input and right slots, `default` the unrenamed labels."""
        memo = self._memo(tmp_path, config)
        entries = self._absorb(kernel_exec.replay_memo_dump(dumps_dir, config), memo, spec, config)
        assert entries > 0 and conform.settle_memo_standing(memo)
        walker, _ = TestSettledWindowWalk._sweep(
            TestSettledWindowWalk(),
            spec,
            conform.features_for_config(config),
            conform.spec_alphabet(spec),
            4,
            memo=memo,
        )
        assert walker.fresh_windows == 0, "a key the conversion spelled differently from the walk"
        assert walker.stale_windows == 0
        assert walker._settle_calls == 0
        assert walker.memo_windows == entries == len(walker.windows)

    def test_a_label_the_file_never_introduced_misses_before_the_crate_is_asked(
        self, spec, guard, dumps_dir, tmp_path
    ):
        """A probe is served from the store or not at all: a window with a label missing from the file's table misses at the label lookup, a window of known labels that the file does not hold misses at its index slot, and neither calls the crate."""
        memo = self._memo(tmp_path)
        self._absorb(kernel_exec.replay_memo_dump(dumps_dir, "default"), memo, spec, "default")
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walker._load_memo()
        store = walker._cold
        held = next(window for window, _ in store.items())
        assert "qsNotALabel" not in store.label_ids
        assert store.probe(("qsNotALabel",) + held[1:]) is None
        edge = conform._EDGE_LABEL
        assert store.probe((edge, edge, edge, edge, edge, edge)) is None
        assert walker._settle_calls == 0
        assert store.probe(held) is not None

    def test_a_walk_over_the_file_audits_the_dedupe_against_its_rows(self, spec, guard, dumps_dir, tmp_path):
        """`audit_dedupe` over the crate-written file: a memo key that several distinct raw case lines share is served from the store, and `_drain_audit` compares each later line's settlement with the outcome the walk holds for it. The only crate calls are the audit's own extra rows, and the walk's streams still equal the unmemoized reference."""
        memo = self._memo(tmp_path)
        self._absorb(kernel_exec.replay_memo_dump(dumps_dir, "default"), memo, spec, "default")
        texts = _texts_to_depth(spec, 4)
        reference = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo, audit_dedupe=True)
        assert walker.walk_many(texts) == reference.walk_many(texts)
        assert walker.fresh_windows == 0
        assert walker.audit_multi_keys and walker.audit_extra_rows and walker._settle_calls
        assert all(walker._cold.probe(window) is not None for window in walker.audit_multi_keys)

    def test_a_dump_under_another_head_or_configuration_or_short_of_its_rows_is_refused(
        self, spec, guard, dumps_dir, tmp_path
    ):
        """Each refusal writes nothing: an existing file is left unchanged, and where none existed none appears."""
        memo = self._memo(tmp_path)
        standing = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        standing.walk_many(["\ue652"])
        assert _seed(memo, standing)
        before = _memo_files(memo)
        head, labels, records, body = _dump_parts(kernel_exec.replay_memo_dump(dumps_dir, "default"))
        other_format = tmp_path / "other-format.bin"
        other_format.write_bytes(b"# ams-replay-memo/0\t" + json.dumps(head).encode() + b"\n")
        truncated = tmp_path / "truncated.bin"
        truncated.write_bytes(kernel_exec.replay_memo_dump(dumps_dir, "default").read_bytes()[:-3])
        for dump, config in [
            (other_format, "default"),
            (kernel_exec.replay_memo_dump(dumps_dir, "ss03"), "default"),
            (truncated, "default"),
        ]:
            with pytest.raises(kernel_exec.KernelRunError):
                self._absorb(dump, memo, spec, config)
            assert _memo_files(memo) == before
        absent = self._memo(tmp_path / "absent")
        with pytest.raises(kernel_exec.KernelRunError):
            self._absorb(truncated, absent, spec, "default")
        assert not absent.path.parent.exists()

    def test_the_absorbed_file_carries_its_stamp_and_keys_and_retires_by_family(
        self, spec, guard, dumps_dir, tmp_path
    ):
        """The converted file behaves under `StaleMask` like one the conformance sweep wrote: under the stamp and family keys it was written with every entry loads and none is stale, a change to one family's key retires exactly the entries whose windows name that family, and another stamp reads as no file."""
        keys = {name: f"{name}@0" for name in spec.registry.families}
        memo = self._memo(tmp_path, keys=keys)
        entries = self._absorb(kernel_exec.replay_memo_dump(dumps_dir, "default"), memo, spec, "default")
        loaded = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        loaded._load_memo()
        assert loaded.memo_windows == entries and loaded.stale_windows == 0
        naming = sum(
            any(conform._label_family(label) == "qsTea" for label in window)
            for window, _outcome in loaded._cold.items()
        )
        assert 0 < naming < entries
        moved = conform._SettledWindowWalk(
            spec, frozenset(), {}, guard, memo=self._memo(tmp_path, keys={**keys, "qsTea": "qsTea@1"})
        )
        moved._load_memo()
        assert moved.memo_windows == entries and moved.stale_windows == naming
        assert len(moved._cold) == entries - naming
        restamped = conform._SettledWindowWalk(
            spec, frozenset(), {}, guard, memo=self._memo(tmp_path, stamp="b")
        )
        restamped._load_memo()
        assert restamped.memo_windows == 0 and not conform.settle_memo_standing(
            self._memo(tmp_path, stamp="b")
        )

    @staticmethod
    def _refill(dump, spec):
        """`dump` read as a full replay's absorb reads its window memo (`read_replay_memo`), the refill a compare takes."""
        with dump.open("rb") as stream:
            return conform.read_replay_memo(stream, spec, "default", dump)

    @staticmethod
    def _items(memo, spec) -> set:
        """What the memo at `memo.path` serves, as a set of windows and settled items."""
        store = conform._MemoStore()
        store.load(memo, spec, None, lambda item: (item, "", ""))
        try:
            return {(window, outcome[0]) for window, outcome in store.items()}
        finally:
            store.close()

    def test_a_refill_that_settles_every_window_alike_writes_the_head_alone(self, spec, dumps_dir, tmp_path):
        """A memo whose base was written under another stamp: the full replay's plan takes the segment route over its head, the refill compares equal column by column with it (`fast`), and the commit writes the head alone, every part recorded under the current stamp: the base keeps its inode, modification time and sha256, the memo stands under the new stamp, and it serves what it served."""
        dump = kernel_exec.replay_memo_dump(dumps_dir, "default")
        before = self._memo(tmp_path, stamp="replay-stamp-before")
        self._absorb(dump, before, spec, "default")
        written = row_delta.read_head(tmp_path, before.path.name)
        assert written is not None
        base = tmp_path / written.base.name
        status, digest = base.stat(), row_delta.file_sha256(base)
        expected = self._items(before, spec)
        memo = self._memo(tmp_path)
        assert not conform.settle_memo_standing(memo)
        plan = conform.plan_settle_memos({"default": memo})
        route = plan.routes["default"]
        assert route.route == conform.SEGMENT_ROUTE
        assert plan.tail() == "segment_routes=1 base_routes=0 first=0 unusable=0 fold=0"
        compared = conform.compare_replay(memo, spec, self._refill(dump, spec), route)
        assert isinstance(compared, conform.ReplayCompare)
        assert compared.segment is None and compared.fast and compared.named == 0
        assert compared.entries == len(expected)
        head = route.commit(memo, None, restamp=True)
        assert not head.segments and head.base.name == written.base.name
        assert (base.stat().st_ino, base.stat().st_mtime_ns) == (status.st_ino, status.st_mtime_ns)
        assert row_delta.file_sha256(base) == digest
        assert cast(row_delta.PartStamp, head.base.settled).stamp == memo.stamp
        assert conform.settle_memo_standing(memo) and self._items(memo, spec) == expected

    def test_a_single_file_with_no_head_reads_as_no_memo_and_the_refill_writes_a_first_base(
        self, spec, dumps_dir, tmp_path
    ):
        """A single file at the memo's own name and no head, as a tree from before the segment format holds one, here under the current stamp: nothing reads it. The memo does not stand, a load maps nothing, and the full replay's plan takes the `first` route, so the refill is written afresh as generation 0's base under a head of its own, its bytes the single file's; the single file, which no head lists and which is not a part, is left as it was."""
        dump = kernel_exec.replay_memo_dump(dumps_dir, "default")
        memo = self._memo(tmp_path)
        conform.absorb_replay_memo(dump, memo, spec, "default")
        single = (memo.path.read_bytes(), memo.path.stat().st_ino, memo.path.stat().st_mtime_ns)
        assert not conform.settle_memo_standing(memo)
        store = conform._MemoStore()
        store.load(memo, spec, None, lambda item: (item, "", ""))
        assert store.source is None and not store.parts and not store.refused
        store.close()
        plan = conform.plan_settle_memos({"default": memo})
        route = plan.routes["default"]
        assert (route.route, route.reason, route.signature) == (conform.BASE_ROUTE, "first", ("none",))
        assert plan.tail() == "segment_routes=0 base_routes=1 first=1 unusable=0 fold=0"
        head = route.commit(memo, route.write(self._refill(dump, spec).finish(memo)), restamp=True)
        assert (head.generation, head.segments) == (0, ())
        base = tmp_path / head.base.name
        assert base.read_bytes() == single[0] and base.stat().st_ino != single[1]
        assert (memo.path.read_bytes(), memo.path.stat().st_ino, memo.path.stat().st_mtime_ns) == single
        assert conform.settle_memo_standing(memo)

    def test_a_refill_over_a_memo_listing_an_outcome_the_spec_cannot_name_is_written_whole(
        self, spec, dumps_dir, reduced_dumps_dir, tmp_path, capsys
    ):
        """The first full replay after ·Tea+·Oy leaves the registry compares its refill with a memo whose tables list the formed ligature's outcomes. The compare returns None, warning, so the absorb writes the refill whole as an `unusable` base: its tables list no outcome the spec cannot name, and a walk over the spec without the ligature loads it and settles every text to depth 3 with no crate call and the results of a walk with no memo."""
        reduced = _without_the_tea_oy_ligature(spec)
        memo = self._memo(tmp_path)
        self._absorb(kernel_exec.replay_memo_dump(dumps_dir, "default"), memo, spec, "default")
        route = conform.plan_settle_memos({"default": memo}).routes["default"]
        assert route.route == conform.SEGMENT_ROUTE
        refill = self._refill(kernel_exec.replay_memo_dump(reduced_dumps_dir, "default"), reduced)
        capsys.readouterr()
        assert conform.compare_replay(memo, reduced, refill, route) is None
        assert (
            f"[warn] settle memo: {memo.path} lists an outcome the spec cannot name ('qsTea_qsOy'); the refill is written whole"
            in capsys.readouterr().err
        )
        unusable = route.unusable()
        head = unusable.commit(memo, unusable.write(refill.finish(memo)))
        assert head.generation == 1 and not head.segments
        store = conform._MemoStore()
        store.load(memo, reduced, None, lambda item: (item, "", ""))
        try:
            assert store.live and conform._unnamed_outcome(reduced, store.outcomes) is None
        finally:
            store.close()
        guard = kernel_exec.guard_sweep(reduced)
        texts = _texts_to_depth(reduced, 3)
        reference = conform._SettledWindowWalk(reduced, frozenset(), {}, guard)
        walker = conform._SettledWindowWalk(reduced, frozenset(), {}, guard, memo=memo)
        assert walker.walk_many(texts) == reference.walk_many(texts)
        assert walker._settle_calls == 0 and walker.fresh_windows == 0

    @pytest.mark.parametrize("dropped", [False, True])
    def test_a_refill_that_changes_a_window_writes_a_segment_of_it_and_names_the_rows_it_replaces(
        self, spec, dumps_dir, tmp_path, dropped
    ):
        """A refill that settles one window to another outcome, and, with `dropped`, no longer holds another, writes one segment holding the changed window's row, with dead bitmaps naming the standing rows of both, and leaves the base in place; the memo then serves exactly what a memo of that refill's whole file serves. With the same windows in the same order the compare reads the value column alone (`fast`), and otherwise probes the memo row by row. A later refill of the original dump compares by probe against the base and the segment, and the memo serves the original's windows again."""
        dump = kernel_exec.replay_memo_dump(dumps_dir, "default")
        head, labels, records, body = _dump_parts(dump)
        code = "<" + {2: "H", 4: "I"}[head["width"]] * 7
        size = struct.calcsize(code)
        rows = [struct.unpack_from(code, body, at) for at in range(0, len(body), size)]
        settled = [kernel_exec.settled_of_row(json.loads(record)) for record in records]
        changed = list(rows)
        at = len(rows) // 3
        other = next(index for index, item in enumerate(settled) if item != settled[rows[at][6]])
        changed[at] = (*rows[at][:6], other)
        if dropped:
            del changed[2 * len(rows) // 3]
        modified = tmp_path / "modified.bin"
        _write_dump(modified, head, labels, records, changed)
        reference = self._memo(tmp_path / "reference")
        reference.path.parent.mkdir()
        self._absorb(modified, reference, spec, "default")
        memo = self._memo(tmp_path / "memo")
        memo.path.parent.mkdir()
        self._absorb(dump, memo, spec, "default")
        original = self._items(memo, spec)
        written = row_delta.read_head(memo.path.parent, memo.path.name)
        assert written is not None
        inode = (memo.path.parent / written.base.name).stat().st_ino
        route = conform.plan_settle_memos({"default": memo}).routes["default"]
        compared = conform.compare_replay(memo, spec, self._refill(modified, spec), route)
        assert isinstance(compared, conform.ReplayCompare) and compared.segment is not None
        assert compared.fast == (not dropped)
        assert (compared.rows, compared.named) == (1, 2 if dropped else 1)
        committed = route.commit(memo, route.write(compared.segment), restamp=True)
        assert len(committed.segments) == 1
        assert (memo.path.parent / committed.base.name).stat().st_ino == inode
        assert self._items(memo, spec) == self._items(reference, spec) != original
        route = conform.plan_settle_memos({"default": memo}).routes["default"]
        back = conform.compare_replay(memo, spec, self._refill(dump, spec), route)
        assert isinstance(back, conform.ReplayCompare) and back.segment is not None and not back.fast
        route.commit(memo, route.write(back.segment), restamp=True)
        assert self._items(memo, spec) == original

    def test_two_crate_keys_that_collapse_to_one_walk_key_must_agree(self, spec, guard, dumps_dir, tmp_path):
        """Two left-slot record ids whose cells have the same display name form one walk key. Rows keyed on either id absorb as one row when they agree (the dump counts two, the file holds one), a later refill of that dump compares with the file as its one window, writing the head alone with `entries` counting that window, and a dump where they disagree is refused whole."""
        head, labels, records, _ = _dump_parts(kernel_exec.replay_memo_dump(dumps_dir, "default"))
        record = json.loads(records[0])
        twin = json.dumps({**record, "extension": record["extension"] + 1}, separators=(",", ":")).encode()
        names = [line.decode() for line in labels]
        edge, na, pea, tea = (names.index(label) for label in ("#EDGE", "#NA", "qsPea", "qsTea"))
        record_id = len(labels)
        dump = tmp_path / "collapsing.bin"
        _write_dump(
            dump,
            head,
            labels,
            [records[0], twin],
            [(pea, record_id, tea, edge, na, na, 0), (pea, record_id + 1, tea, edge, na, na, 0)],
        )
        memo = self._memo(tmp_path)
        assert self._absorb(dump, memo, spec, "default") == 2
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walker._load_memo()
        assert walker.memo_windows == 1 and len(walker._cold) == 1
        route = conform.plan_settle_memos({"default": memo}).routes["default"]
        compared = conform.compare_replay(memo, spec, self._refill(dump, spec), route)
        assert isinstance(compared, conform.ReplayCompare) and compared.segment is None
        assert (compared.entries, compared.named) == (1, 0)
        _write_dump(
            dump,
            head,
            labels,
            [records[0], twin],
            [(pea, record_id, tea, edge, na, na, 0), (pea, record_id + 1, tea, edge, na, na, 1)],
        )
        refused = self._memo(tmp_path / "refused")
        with pytest.raises(kernel_exec.KernelRunError, match="two ways"):
            self._absorb(dump, refused, spec, "default")
        assert not refused.path.parent.exists()


class TestSettleMemoFile:
    """Two walks over the same texts per configuration, and the memo file lets the second of them settle nothing. Whichever walk settled windows the file lacked writes it, the next walk loads it lazily, and the left slot is keyed on the display name, so a walk with a glyph inventory and a walk without one share every key. A file under another stamp, or one that does not decode, costs the walk only the windows it would have settled anyway."""

    STAMP = "tables-stamp-a"

    def _texts(self, spec, max_length=3):
        return _texts_to_depth(spec, max_length)

    def _memo(self, tmp_path, stamp=STAMP, keys=None):
        return conform.SettleMemoFile(tmp_path / "settle-memo-default.bin", stamp, dict(keys or {}))

    def test_settle_memo_files_key_each_configuration_off_the_snapshot(self, spec, tmp_path):
        inputs = settle_memo_keys.SettleMemoInputs(rune_digests={"qsTea": "t0"}, code="code", data="data")
        files = conform.settle_memo_files(tmp_path, spec, inputs)
        assert set(files) == set(conform.SETTLEMENT_CONFIGS)
        assert files["default"].path == tmp_path / "settle-memo-default.bin"
        assert len({memo.stamp for memo in files.values()}) == len(files)
        assert files["default"].family_keys == settle_memo_keys.settle_family_keys(inputs, spec)
        assert conform.settle_memo_files(tmp_path, spec, None) == {}

    def test_a_rune_edit_retires_only_the_entries_naming_it(self, spec, guard, tmp_path):
        """A walk over the edited spec that loads the file the unedited walk wrote, under keys naming ·Tea as moved, must return what a walk with no file returns, settle nothing the file still covers, and retire exactly the entries whose windows name ·Tea. The edit changes settlement, so a memo that served across it would return wrong results, which the first assertion checks."""
        texts = self._texts(spec)
        keys = {name: f"{name}@0" for name in spec.registry.families}
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=self._memo(tmp_path, keys=keys))
        before = first.walk_many(texts)
        assert _seed(first.memo, first)

        def names_tea(window) -> bool:
            return any(conform._label_family(label) == "qsTea" for label in window)

        naming = {window for window in first.windows if names_tea(window)}
        assert 0 < len(naming) < len(first.windows)

        edited = _tea_prefers_half_before_may(spec)
        edited_guard = kernel_exec.guard_sweep(edited)
        reference = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard)
        expected = reference.walk_many(texts)
        assert expected != before, "the rune edit moved no settlement"

        second = conform._SettledWindowWalk(
            edited,
            frozenset(),
            {},
            edited_guard,
            memo=self._memo(tmp_path, keys={**keys, "qsTea": "qsTea@1"}),
        )
        assert second.walk_many(texts) == expected
        assert second.memo_windows == len(first.windows)
        assert second.stale_windows == len(naming)
        served = set(first.windows) - naming
        fresh = set(second.windows) - served
        assert len(fresh) == second.fresh_windows
        assert 0 < second.fresh_windows < len(reference.windows)
        assert all(names_tea(window) or window not in first.windows for window in fresh)
        assert second.memo is not None
        _replay(second.memo, edited, _held(second).items())
        third = conform._SettledWindowWalk(
            edited,
            frozenset(),
            {},
            edited_guard,
            memo=self._memo(tmp_path, keys={**keys, "qsTea": "qsTea@1"}),
        )
        assert third.walk_many(texts) == expected
        assert third._settle_calls == 0 and third.stale_windows == 0

    def test_a_ligature_rune_edit_retires_the_entries_naming_its_formed_label(self, spec, guard, tmp_path):
        """A memo window holds formed labels, so an edit to a ligature rune must retire the windows that carry its formed label `qsTea_qsOy` at any slot, as well as those the component clause already retires for carrying both ·Tea and ·Oy unformed. The windows with only the formed label carry no component label for that clause to catch. Under keys naming only the ligature as moved, the loaded file must retire exactly those windows and return what a walk with no file returns. A full replay under the new keys must then leave the file serving everything: a replay that recorded a stale entry under the current keys would leave no later run able to retire it."""
        texts = self._texts(spec)
        keys = {name: f"{name}@0" for name in spec.registry.families}
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=self._memo(tmp_path, keys=keys))
        before = first.walk_many(texts)
        assert _seed(first.memo, first)

        def reaches_ligature(window) -> bool:
            families = {conform._label_family(label) for label in window}
            return "qsTea_qsOy" in families or {"qsTea", "qsOy"} <= families

        def names_only_the_formed_label(window) -> bool:
            families = {conform._label_family(label) for label in window}
            return "qsTea_qsOy" in families and not families & {"qsTea", "qsOy"}

        naming = {window for window in first.windows if reaches_ligature(window)}
        assert 0 < len(naming) < len(first.windows)
        assert any(names_only_the_formed_label(window) for window in naming)

        edited = _tea_oy_refuses_its_exit(spec)
        edited_guard = kernel_exec.guard_sweep(edited)
        reference = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard)
        expected = reference.walk_many(texts)
        assert expected != before, "the ligature rune edit moved no settlement"

        moved = {**keys, "qsTea_qsOy": "qsTea_qsOy@1"}
        second = conform._SettledWindowWalk(
            edited, frozenset(), {}, edited_guard, memo=self._memo(tmp_path, keys=moved)
        )
        assert second.walk_many(texts) == expected
        assert second.memo_windows == len(first.windows)
        assert second.stale_windows == len(naming)
        served = set(first.windows) - naming
        fresh = set(second.windows) - served
        assert len(fresh) == second.fresh_windows
        assert 0 < second.fresh_windows < len(reference.windows)
        assert all(reaches_ligature(window) or window not in first.windows for window in fresh)
        assert second.memo is not None
        _replay(second.memo, edited, _held(second).items())
        third = conform._SettledWindowWalk(
            edited, frozenset(), {}, edited_guard, memo=self._memo(tmp_path, keys=moved)
        )
        assert third.walk_many(texts) == expected
        assert third._settle_calls == 0 and third.stale_windows == 0

    def test_a_moved_family_the_registry_cannot_place_reads_as_no_file(self, spec, guard, tmp_path):
        texts = self._texts(spec, 2)
        first = conform._SettledWindowWalk(
            spec, frozenset(), {}, guard, memo=self._memo(tmp_path, keys={"qsTea": "a"})
        )
        first.walk_many(texts)
        assert _seed(first.memo, first)
        second = conform._SettledWindowWalk(
            spec,
            frozenset(),
            {},
            guard,
            memo=self._memo(tmp_path, keys={"qsTea": "a", "qsNotInTheRegistry": "b"}),
        )
        second.walk_many(texts)
        assert second.memo_windows == 0 and second.fresh_windows == len(second.windows)

    def test_a_ligature_that_leaves_the_registry_leaves_its_memo_loading(self, spec, guard, tmp_path, capsys):
        """A memo written while ·Tea+·Oy was a ligature lists outcomes whose cell is the formed ligature's, which a spec without the ligature cannot name. A walk over that spec, under family keys that lack the ligature as that spec's own keys do, must load the memo rather than refuse it: no warning and no refusal, nothing served (the keys name the ligature as moved, and the registry cannot place it), and the results of a walk with no memo."""
        texts = self._texts(spec, 2)
        first = conform._SettledWindowWalk(
            spec,
            frozenset(),
            {},
            guard,
            memo=self._memo(tmp_path, keys={name: f"{name}@0" for name in spec.registry.families}),
        )
        first.walk_many(texts)
        assert _seed(first.memo, first)
        assert any(outcome[0].cell.rune == "qsTea_qsOy" for _, outcome in _held(first).items())
        reduced = _without_the_tea_oy_ligature(spec)
        reduced_guard = kernel_exec.guard_sweep(reduced)
        reference = conform._SettledWindowWalk(reduced, frozenset(), {}, reduced_guard)
        expected = reference.walk_many(texts)
        capsys.readouterr()
        second = conform._SettledWindowWalk(
            reduced,
            frozenset(),
            {},
            reduced_guard,
            memo=self._memo(tmp_path, keys={name: f"{name}@0" for name in reduced.registry.families}),
        )
        assert second.walk_many(texts) == expected
        assert "[warn] settle memo:" not in capsys.readouterr().err
        assert second._memo_loaded and not second._cold.refused and second._cold.parts
        assert second.memo_windows == 0 and second.fresh_windows == len(reference.windows)

    def test_a_row_whose_outcome_the_spec_cannot_name_serves_nothing(self, spec, guard, tmp_path, capsys):
        """The load's own guard, which no walk on a real pass reaches, since a dropped ligature's formed label is never asked and a dropped stance moves its rune's key: a memo under the walk's stamp and keys whose rows hold outcomes the walk's spec cannot name, here the formed ·Tea+·Oy's under a spec without the ligature, loaded with the family keys it was written under. Those rows must be dead, out of `live`, `loaded`, `len` and `items` and counted in `foreign`, and a probe of their window must miss, while every other row serves the outcome it holds."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path, keys={name: f"{name}@0" for name in spec.registry.families})
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        first.walk_many(texts)
        assert _seed(memo, first)
        settled = dict(_held(first).items())
        unnamed = {window for window, outcome in settled.items() if outcome[0].cell.rune == "qsTea_qsOy"}
        assert 0 < len(unnamed) < len(settled)
        reduced = _without_the_tea_oy_ligature(spec)
        walker = conform._SettledWindowWalk(
            reduced, frozenset(), {}, kernel_exec.guard_sweep(reduced), memo=memo
        )
        capsys.readouterr()
        walker._load_memo()
        assert "[warn] settle memo:" not in capsys.readouterr().err
        store = walker._cold
        try:
            served = len(settled) - len(unnamed)
            assert not store.refused and store.stale == 0
            assert (store.live, walker.memo_windows, len(store), store.foreign) == (
                served,
                served,
                served,
                len(unnamed),
            )
            items = dict(store.items())
            assert set(items) == set(settled) - unnamed
            for window, outcome in settled.items():
                probed = store.probe(window)
                if window in unnamed:
                    assert probed is None
                else:
                    assert probed is not None and probed[0] == outcome[0] and probed == items[window]
        finally:
            store.close()

    def _decoded(self, memo, spec, outcome_of=None) -> list[tuple[conform._Window, conform._Outcome]]:
        """Every live row of the file at `memo.path` in file order, read through a separate store, with each outcome passed through `outcome_of` (a placeholder outcome around the settled item when None)."""
        store = conform._MemoStore()
        store.load(memo, spec, None, outcome_of or (lambda item: (item, "", "")))
        try:
            return list(store.items())
        finally:
            store.close()

    def _dict_of(self, walker, memo, spec) -> dict[conform._Window, conform._Outcome]:
        """The file at `memo.path` as a dict of window tuples, with every outcome through `walker._outcome` so the objects are the ones the walk shares with `windows`. The store's `items` order and `len` are checked against it."""
        return dict(self._decoded(memo, spec, walker._outcome))

    def test_the_store_reads_the_file_as_a_dict_does(self, spec, guard, tmp_path):
        """The store must read the file as a dict does: `items` iterates the live rows in the dict's order with the dict's outcomes, and `len` is the dict's length. A walk over longer texts then serves every loaded window from the store and settles only the windows the file lacks, and its streams equal a walk with no file."""
        memo = self._memo(tmp_path)
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        seed.walk_many(self._texts(spec, 2))
        assert _seed(memo, seed)
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        expected = self._dict_of(walker, memo, spec)
        walker._load_memo()
        assert list(walker._cold.items()) == list(expected.items())
        assert len(walker._cold) == len(expected)
        texts = self._texts(spec, 3)
        reference = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        assert walker.walk_many(texts) == reference.walk_many(texts)
        assert walker.fresh_windows == len(reference.windows) - len(seed.windows)
        assert all(walker.windows[window] == outcome for window, outcome in expected.items())

    def test_the_second_walk_over_the_same_texts_never_reaches_the_crate(self, spec, guard, tmp_path):
        texts = self._texts(spec)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walked = first.walk_many(texts)
        assert first.memo_windows == 0
        assert first.fresh_windows == len(first.windows)
        assert _seed(memo, first)
        written = _memo_files(memo)

        minted = {item.cell: f"minted.{name}" for item, name, _left in first._outcomes.values()}
        second = conform._SettledWindowWalk(spec, frozenset(), minted, guard, memo=memo)
        again = second.walk_many(texts)
        assert second._settle_calls == 0
        assert second.fresh_windows == 0
        assert second.memo_windows == len(first.windows)
        assert second.windows.keys() == first.windows.keys()
        boundaries = set(labels._BOUNDARY_KIND_LABELS.values())
        for (settled, names), (expected, expected_names) in zip(again, walked):
            assert settled == expected
            assert names == [name if name in boundaries else f"minted.{name}" for name in expected_names]
        assert _memo_files(memo) == written

    def test_another_stamp_reads_as_no_file_until_a_full_replay_restamps_it(self, spec, guard, tmp_path):
        """A walk under another stamp serves nothing from the file and settles everything; a full replay under that stamp whose refill settles every window alike then writes the head alone, recording the base under it, and the next walk serves everything."""
        texts = self._texts(spec, 2)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=self._memo(tmp_path))
        first.walk_many(texts)
        assert _seed(self._memo(tmp_path), first)

        restamped = self._memo(tmp_path, "tables-stamp-b")
        second = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=restamped)
        assert second.walk_many(texts) == first.walk_many(texts)
        assert second.memo_windows == 0
        assert second.fresh_windows == len(second.windows)
        head = _replay(restamped, spec, second.windows.items())
        assert not head.segments

        third = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=restamped)
        third.walk_many(texts)
        assert third.memo_windows == len(second.windows)
        assert third._settle_calls == 0

    def test_a_walk_with_nothing_to_settle_never_opens_the_file(self, spec, guard, tmp_path):
        memo = self._memo(tmp_path)
        head = row_delta.head_path(memo.path.parent, memo.path.name)
        head.write_bytes(b"not a head")
        splitter = sorted(conform.splitting_boundary_chars(spec))[0]
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walker.walk_many([splitter, splitter * 2])
        assert walker.memo_windows == 0
        assert walker.memo_seconds == 0.0
        assert head.read_bytes() == b"not a head"

    def test_a_file_that_will_not_decode_costs_a_warning_and_nothing_else(
        self, spec, guard, tmp_path, capsys
    ):
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        assert conform._write_settle_memo_base(memo, *conform._memo_columns([]))
        _rebased(memo, conform._MEMO_PREFIX.pack(24) + b"\x80\x05not a pickle stream at all")
        reference = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        assert walker.walk_many(texts) == reference.walk_many(texts)
        assert walker.memo_windows == 0
        assert walker.fresh_windows == len(walker.windows)
        assert "[warn] settle memo:" in capsys.readouterr().err
        _replay(memo, spec, walker.windows.items())
        third = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        third.walk_many(texts)
        assert third._settle_calls == 0

    @pytest.mark.parametrize("damage", ["cut", "tables"])
    def test_a_truncated_file_is_refused_and_loads_nothing(self, spec, guard, tmp_path, capsys, damage):
        """A mapped file is read whole or not at all: a file shorter than its header's declared layout (`cut`), or one whose tables do not unpickle although its size, sha256 and header are what its head records (`tables`, which a code change that renames a pickled class leaves, and which the plan's checks pass onto the segment route), loads no row and prints a warning, the walk settles everything, and a full replay over it replaces the file with a whole one that the next walk serves from."""
        texts = self._texts(spec)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walked = first.walk_many(texts)
        assert _seed(memo, first)
        head = row_delta.read_head(memo.path.parent, memo.path.name)
        assert head is not None and not head.segments
        base = memo.path.parent / head.base.name
        whole = base.read_bytes()
        if damage == "cut":
            base.write_bytes(whole[: len(whole) // 2])
        else:
            (length,) = conform._MEMO_PREFIX.unpack_from(whole)
            tables = pickle.loads(whole[conform._MEMO_PREFIX.size : conform._MEMO_PREFIX.size + length])[
                "tables"
            ]
            start = conform._memo_aligned(conform._MEMO_PREFIX.size + length)
            base.write_bytes(whole[:start] + bytes(tables) + whole[start + tables :])
            row_delta.commit(
                memo.path.parent, replace(head, base=replace(head.base, sha256=row_delta.file_sha256(base)))
            )
            route = conform.plan_settle_memos({"default": memo}).routes["default"]
            assert route.route == conform.SEGMENT_ROUTE

        second = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        assert second.walk_many(texts) == walked
        assert second.memo_windows == 0 and second._cold.live == 0
        assert second.fresh_windows == len(first.windows)
        assert "[warn] settle memo:" in capsys.readouterr().err
        _replay(memo, spec, second.windows.items())
        rewritten = row_delta.read_head(memo.path.parent, memo.path.name)
        assert rewritten is not None and rewritten.generation == 1 and not rewritten.segments
        assert (memo.path.parent / rewritten.base.name).read_bytes() == whole and not base.exists()
        third = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        third.walk_many(texts)
        assert third.memo_windows == len(first.windows)
        assert third._settle_calls == 0

    def test_a_base_cut_to_its_header_still_stands_and_loads_nothing(self, spec, guard, tmp_path, capsys):
        """`settle_memo_standing` reads only the head: a base cut off right after its header, under a head that records its size and sha256, still stands under its own stamp and not under another, and a walk over it loads nothing and settles everything, while a base that is not the size its head records stands under no stamp."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        first.walk_many(texts)
        assert conform._write_settle_memo_base(
            memo, *conform._memo_columns(cast(dict[conform._Window, conform._Outcome], first.windows).items())
        )
        assert conform.settle_memo_standing(memo)
        whole = _base_bytes(memo)
        (length,) = conform._MEMO_PREFIX.unpack_from(whole)
        header_end = conform._MEMO_PREFIX.size + length
        assert header_end < len(whole) // 4
        _rebased(memo, whole[:header_end])
        assert conform.settle_memo_standing(memo)
        assert not conform.settle_memo_standing(self._memo(tmp_path, "tables-stamp-b"))
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walker.walk_many(texts)
        assert walker.memo_windows == 0 and walker.fresh_windows == len(first.windows)
        assert "[warn] settle memo:" in capsys.readouterr().err
        head = row_delta.read_head(memo.path.parent, memo.path.name)
        assert head is not None
        (memo.path.parent / head.base.name).write_bytes(whole[: header_end - 1])
        assert not conform.settle_memo_standing(memo)

    def test_a_store_closes_under_a_live_iterator_and_the_mapping_goes_with_it(self, spec, guard, tmp_path):
        """`close` never raises: a view still held by an `items` iterator keeps the mapping open after the close, and the mapping is released with the iterator, so a partial reader in a writer's cleanup path costs only the file's pages until it is released."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        first.walk_many(texts)
        assert _seed(memo, first)
        store = conform._MemoStore()
        store.load(memo, spec, None, lambda item: (item, "", ""))
        assert len(store._mappings) == 1
        mapping = store._mappings[0]
        rows = store.items()
        next(rows)
        store.close()
        assert not store._mappings and not mapping.closed and len(store) == 0
        del rows
        mapping.close()
        assert mapping.closed

    def test_a_corrupt_index_retires_the_store_at_the_first_probe_that_finds_it(
        self, spec, guard, tmp_path, capsys
    ):
        """When no family key moved and no ask restriction applies, the load reads the header and tables and no column page, so a corrupt index (every slot naming one row, or naming a row past the columns) is found by a probe. The probe chain is bounded by the row count plus one and the id by the column length, and either finding retires every row with a warning. The walk then settles everything it has not already been served (the one row every slot names may serve its own window first), and a full replay whose refill differs from the file probes it, finds the corruption, and writes its refill whole as the next generation's base, which the next walk serves from."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        walked = first.walk_many(texts)

        def seeded() -> None:
            for name in _memo_files(memo):
                (memo.path.parent / name).unlink()
            assert conform._write_settle_memo_base(
                memo,
                *conform._memo_columns(cast(dict[conform._Window, conform._Outcome], first.windows).items()),
            )

        seeded()
        whole = _base_bytes(memo)
        header = self._header(memo)
        index_bytes = header["slots"] * 4
        for filler, problem, unreadable in (
            (1, "a probe chain past its rows", "a probe chain past its rows"),
            (header["rows"] + 5, "an id past its tables", "an index slot naming a row past its columns"),
        ):
            seeded()
            _rebased(memo, whole[:-index_bytes] + struct.pack("<I", filler) * header["slots"])
            walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
            assert walker.walk_many(texts) == walked
            assert walker.memo_windows == header["rows"] and walker._cold.live == 0
            assert len(first.windows) - walker.fresh_windows <= 1
            assert f"[warn] settle memo: {memo.path} retired ({problem})" in capsys.readouterr().err
            head = _replay(memo, spec, itertools.islice(_held(walker).items(), 1, None))
            assert head.generation == 1 and not head.segments
            assert (
                f"[warn] settle memo: {memo.path} did not read for the replay's compare ({unreadable}); the refill is written whole"
                in capsys.readouterr().err
            )
            after = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
            assert after.walk_many(texts) == walked and after.fresh_windows == 1

    def test_the_crates_compare_flags_the_rows_a_probe_of_the_store_flags(self, spec, guard, tmp_path):
        """The crate's compare (`conform._probe_refill`, `kernel_exec.memo_compare`) returns, for every refill of a run of them, the flags a row-by-row probe of the mapped store gives (`_reference_probe`), over a memo that grows a segment a refill. The base holds no window naming one label, so a refill names a label the standing tables lack, and a later part lists it past the base's labels. Each refill holds a random share of the walk's windows in a random order, some settled to another outcome and some listed twice, the second time settled otherwise, so the compares meet rows a segment names dead, windows two parts hold, windows no part holds and windows the refill repeats."""
        walk = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        walk.walk_many(self._texts(spec, 3))
        items = list(_held(walk).items())
        outcomes = list(dict.fromkeys(outcome for _window, outcome in items))
        absent = max({label for window, _outcome in items for label in window})
        rng = random.Random(618)
        memo = self._memo(tmp_path)
        assert conform._write_settle_memo_base(
            memo, *conform._memo_columns(item for item in items if absent not in item[0])
        )
        widest = lacking = flagged = 0
        for _step in range(10):
            chosen = rng.sample(items, rng.randrange(len(items) // 2, len(items)))
            refilled = [
                (window, rng.choice(outcomes) if rng.random() < 0.08 else outcome)
                for window, outcome in chosen
            ]
            refilled += [(window, rng.choice(outcomes)) for window, _outcome in rng.sample(chosen, 5)]
            refill = _replay_refill(refilled)
            store = conform._MemoStore()
            store.load(memo, spec, None, lambda item: (item, "", ""), every_stamp=True)
            try:
                label_map = [store.label_ids.get(label, -1) for label in refill.tables.table]
                standing = {outcome[0]: outcome_id for outcome_id, outcome in enumerate(store.outcomes)}
                outcome_map = [standing.get(item, -1) for item in refill.tables.items]
                expected = _reference_probe(store, refill, label_map, outcome_map)
                probed = conform._probe_refill(store, refill, label_map, outcome_map)
                assert (probed.taken, probed.named) == expected
                assert len(probed.taken) == refill.rows and len(probed.named) == len(store.dead)
                assert probed.peaks.resident
                widest = max(widest, len(store.parts))
                lacking += -1 in label_map
                flagged += probed.taken.count(1) + probed.named.count(1)
            finally:
                store.close()
            _replay(memo, spec, refilled)
        assert widest >= 4 and lacking and flagged

    @pytest.mark.parametrize("typecode", ["H", "I"])
    @pytest.mark.parametrize(
        "rows, repeats", [(0, 0), (1, 0), (2, 0), (3, 0), (700, 0), (700, 40), (1024, 1)]
    )
    def test_the_crates_index_is_the_one_a_row_at_a_time_build_gives(self, typecode, rows, repeats):
        """The crate's index build (`conform._memo_index`, `kernel_exec.memo_index`) gives, byte for byte, the index a row-at-a-time build gives (`_reference_index`) over random keys at either column width, with its keep mask, and gives each repeated key's first row the value of its last repeat, as that build does. An index of no row is built by no process."""
        rng = random.Random(rows * 31 + repeats)
        keys = list(dict.fromkeys(tuple(rng.randrange(40) for _slot in range(6)) for _row in range(rows)))
        keys += [rng.choice(keys) for _row in range(repeats)]
        rng.shuffle(keys)
        columns = [array(typecode, column) for column in zip(*keys)] or [
            array(typecode) for _slot in range(6)
        ]
        values = array("H", (rng.randrange(9) for _key in keys))
        expected_values = array("H", values)
        expected, keep = _reference_index(columns, expected_values)
        indexed = conform._memo_index(columns, values)
        stored = array("I")
        stored.frombytes(bytes(indexed.index))
        if sys.byteorder == "big":
            stored.byteswap()
        assert (stored, indexed.keep, values) == (expected, keep, expected_values)
        assert indexed.slots == len(expected) == kernel_exec.memo_index_slots(len(keys))
        assert (keep is not None) == bool(repeats) and (indexed.peaks is None) == (not keys)

    def test_an_index_takes_six_columns_of_its_rows_and_a_writable_index_of_its_slots(self):
        """`kernel_exec.memo_index` refuses, before it spawns anything, columns that are not six of its row count and an index that is not writable or not its slots' size."""
        columns = [bytes(6)] * 6
        slots = kernel_exec.memo_index_slots(3)
        assert [kernel_exec.memo_index_slots(rows) for rows in (0, 1, 2, 3, 4, 5)] == [0, 2, 4, 8, 8, 16]
        for bad_columns, index in (
            (columns[:5], bytearray(slots * 4)),
            ([*columns[:5], bytes(4)], bytearray(slots * 4)),
            (columns, bytearray(slots * 4 - 4)),
            (columns, bytes(slots * 4)),
        ):
            with pytest.raises(ValueError):
                kernel_exec.memo_index(bad_columns, rows=3, width=2, index=memoryview(index))

    def test_a_miss_through_a_full_run_of_rows_does_not_retire_a_valid_store(
        self, spec, guard, tmp_path, capsys
    ):
        """A one-row file has two slots, so a miss that hashes to the occupied slot reads the row and then the empty slot: two reads for one row. Every window over the file's labels that the file does not hold must be a plain miss, leaving the row live and printing no warning."""
        memo = self._memo(tmp_path)
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        seed.walk_many(self._texts(spec, 2))
        row = next(iter(cast(dict[conform._Window, conform._Outcome], seed.windows).items()))
        assert conform._write_settle_memo_base(memo, *conform._memo_columns([row]))

        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        walker._load_memo()
        store = walker._cold
        assert len(store.index) == 2 and len(store) == 1
        misses = [
            cast(conform._Window, window)
            for window in itertools.product(store.labels, repeat=6)
            if window != row[0]
        ]
        assert all(store.probe(window) is None for window in misses)
        assert len(store) == 1 and store.probe(row[0]) is not None
        assert "[warn] settle memo:" not in capsys.readouterr().err

    def test_a_file_replaced_under_an_open_mapping_keeps_serving_the_mapped_rows(self, spec, guard, tmp_path):
        """The guarantee a base's writer gives (`row_delta.write_plain_part`, through `output_sink.replace_output`), seen from the reader: a walk that mapped the base keeps the inode it mapped after a writer replaces the base and its head and serves every window it loaded from it with no crate call, and the next walk maps the new base. The replacement holds fewer rows (only the depth-1 windows), so a walk that read the new base through its old mapping would have settled the rest."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        seed.walk_many(texts)
        assert conform._write_settle_memo_base(
            memo, *conform._memo_columns(cast(dict[conform._Window, conform._Outcome], seed.windows).items())
        )
        mapped = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        mapped._load_memo()
        assert mapped.memo_windows == len(seed.windows)
        inode = os.fstat(mapped._cold._handles[0].fileno()).st_ino

        smaller = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        smaller.walk_many(self._texts(spec, 1))
        assert 0 < len(smaller.windows) < len(seed.windows)
        assert conform._write_settle_memo_base(
            memo,
            *conform._memo_columns(cast(dict[conform._Window, conform._Outcome], smaller.windows).items()),
        )
        head = row_delta.read_head(memo.path.parent, memo.path.name)
        assert head is not None and (memo.path.parent / head.base.name).stat().st_ino != inode
        reference = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        assert mapped.walk_many(texts) == reference.walk_many(texts)
        assert mapped._settle_calls == 0 and mapped.fresh_windows == 0
        mapped._cold.close()

        after = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        assert after.walk_many(texts) == reference.walk_many(texts)
        assert after.memo_windows == len(smaller.windows)
        assert after.fresh_windows == len(seed.windows) - len(smaller.windows)

    def test_the_index_a_writer_builds_answers_a_reader_in_another_interpreter(self, spec, guard, tmp_path):
        """The index hash depends on the file, not the interpreter: a file written here is probed in a subprocess under a different hash seed, and every row is found at the slot the writer put it in, which a slot computed from Python's salted or version-specific hash would not guarantee."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        first = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        first.walk_many(texts)
        assert _seed(memo, first)
        script = "\n".join(
            [
                "from pathlib import Path",
                "from engine.pipeline import conform",
                "from engine.pipeline.fixtures import mini_spec",
                f"memo = conform.SettleMemoFile(Path({str(memo.path)!r}), {self.STAMP!r})",
                "store = conform._MemoStore()",
                "store.load(memo, mini_spec(), None, lambda item: (item, '', ''))",
                "rows = list(store.items())",
                "hits = sum(store.probe(window) is outcome for window, outcome in rows)",
                "print(len(rows), hits, store.live)",
            ]
        )
        seed = "4242" if os.environ.get("PYTHONHASHSEED") != "4242" else "17"
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        rows, hits, live = map(int, completed.stdout.split())
        assert rows == hits == live == len(first.windows) > 0

    def _rows(self, memo, spec) -> set[tuple[str, ...]]:
        """Every window the file at `memo.path` holds, as the six-tuples a walk keys on."""
        return {window for window, _outcome in self._decoded(memo, spec)}

    def test_a_restricted_walk_serves_only_its_asks_and_leaves_the_file_alone(self, spec, guard, tmp_path):
        """As in the witness stage, a walk that loads only the rows its texts can ask serves exactly the rows whose five settlement-independent slots are among its asks, counts the rest as unasked, settles the windows the file lacks fresh, and leaves the file's bytes as they were."""
        texts = self._texts(spec, 2)
        memo = self._memo(tmp_path)
        half = len(texts) // 2
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        seed.walk_many(texts[:half])
        assert _seed(memo, seed)
        standing = _memo_files(memo)

        rest = texts[half:]
        restricted = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        asks = restricted.load_only_asked_by(rest)
        reference = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        assert restricted.walk_many(rest) == reference.walk_many(rest)
        kept = {window for window in seed.windows if (window[0],) + tuple(window[2:]) in asks}
        assert 0 < len(kept) < len(seed.windows)
        assert restricted.memo_windows == len(kept)
        assert restricted.unasked_windows == len(seed.windows) - len(kept)
        fresh = set(restricted.windows) - set(seed.windows)
        assert fresh and restricted.fresh_windows == len(fresh)
        assert _memo_files(memo) == standing

    @staticmethod
    def _part_rows(store: conform._MemoStore) -> list[dict[conform._Window, bool]]:
        """Each part `store` maps, base first, as the windows its rows hold, each mapped to whether the store serves it."""
        return [
            {
                cast(conform._Window, window): not store.dead[part.offset + row]
                for row, window in enumerate(
                    zip(*(map(store.labels.__getitem__, column) for column in part.columns))
                )
            }
            for part in store.parts
        ]

    def test_a_restricted_walk_over_a_base_and_its_segment_serves_its_asks_from_both_and_no_row_the_segment_names_dead(
        self, spec, guard, tmp_path
    ):
        """The memo the witness stage reads after a full replay that changed some windows: a base, and the segment a full replay over the edited spec writes over it on the segment route (`_replay`), which lists the formed ·Tea+·Oy label the base never names, holds the refill's windows the base lacks or settles otherwise, and names dead every base row the refill does not settle alike, among them the ·Tea·May rows an edit to ·Tea settles otherwise. The replay records both parts under the keys it ran under, so the stale fold retires nothing and only the dead bitmap keeps those base rows from serving. A walk restricted to its texts' asks serves, from each part, exactly the asked rows that part keeps live: from the base the rows the refill settled alike, and from the segment the rows it added or settled anew, the formed ligature's among them. It serves no row the segment names dead: the replaced ·Tea·May window is served its new row from the segment, and the dropped one is settled fresh where the base's row holds the unedited outcome. It counts in `unasked_windows` the live rows of both parts outside its asks, and not the named rows outside them, and serves none of them. It settles fresh what an unrestricted walk over the memo settles fresh, returns what that walk and a walk with no memo return, and writes nothing."""
        tea, may, oy = chr(0xE652), chr(0xE665), chr(0xE679)
        dropped, replaced, formed = tea + may, " " + tea + may, tea + oy
        others = [text for text in self._texts(spec, 2) if text not in (dropped, formed)]
        third = len(others) // 3
        edited = _tea_prefers_half_before_may(spec)
        edited_guard = kernel_exec.guard_sweep(edited)
        keys = {name: f"{name}@0" for name in spec.registry.families}
        memo = self._memo(tmp_path, keys=keys)
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        seed.walk_many([*others[: 2 * third], dropped, replaced])
        assert _seed(memo, seed)
        moved = replace(memo, family_keys={**keys, "qsTea": "qsTea@1"})
        refill = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard)
        refill.walk_many([*others[third:], replaced, formed])
        head = _replay(moved, edited, _held(refill).items())
        assert len(head.segments) == 1
        base_rows, refill_rows = _held(seed), _held(refill)
        kept = {
            window
            for window, outcome in base_rows.items()
            if window in refill_rows and refill_rows[window][0] == outcome[0]
        }
        named = set(base_rows) - kept
        segment = set(refill_rows) - kept
        store = conform._MemoStore()
        store.load(moved, edited, None, lambda item: (item, "", ""))
        try:
            laid_out = self._part_rows(store)
            assert store.label_ids["qsTea_qsOy"] >= store.parts[0].labels
        finally:
            store.close()
        assert [set(rows) for rows in laid_out] == [set(base_rows), segment]
        assert {window for window, live in laid_out[0].items() if not live} == named
        assert all(laid_out[1].values())

        texts = [dropped, replaced, formed, *others[third + third // 2 : 2 * third + third // 2]]
        standing = _memo_files(memo)
        restricted = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard, memo=moved)
        asks = restricted.load_only_asked_by(texts)
        unrestricted = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard, memo=moved)
        reference = conform._SettledWindowWalk(edited, frozenset(), {}, edited_guard)
        assert restricted.walk_many(texts) == unrestricted.walk_many(texts) == reference.walk_many(texts)
        assert _memo_files(memo) == standing
        settled = _held(reference)
        asked = {
            window for window in base_rows.keys() | refill_rows.keys() if (window[0], *window[2:]) in asks
        }
        cold = restricted._cold
        try:
            served = [{window for window, live in rows.items() if live} for rows in self._part_rows(cold)]
            assert served == [kept & asked, segment & asked]
            hits = [rows & set(restricted.windows) for rows in served]
            assert all(hits) and any(window[0] == "qsTea_qsOy" for window in hits[1])
            for window in served[0] | served[1]:
                probed = cold.probe(window)
                assert probed is not None and probed[0] == refill_rows[window][0]
            wrong = {
                window for window in named if window in settled and settled[window][0] != base_rows[window][0]
            }
            assert wrong & segment and wrong - segment and wrong <= asked
            for window in wrong & segment:
                probed = cold.probe(window)
                assert probed is not None and probed[0] == refill_rows[window][0] == settled[window][0]
            unasked = (kept | segment) - asked
            assert kept - asked and segment - asked and named - asked
            assert all(cold.probe(window) is None for window in unasked | (named - segment))
            assert restricted.unasked_windows == len(unasked)
            assert restricted.memo_windows == len(served[0]) + len(served[1])
            assert restricted.stale_windows == 0
            fresh = set(restricted.windows) - served[0] - served[1]
            assert wrong - segment <= fresh
            assert restricted.fresh_windows == len(fresh) == unrestricted.fresh_windows
            assert unrestricted.memo_windows == len(kept | segment) and unrestricted.unasked_windows == 0
        finally:
            cold.close()
            unrestricted._cold.close()

    def _header(self, memo) -> dict:
        """The header of `memo`'s whole file: the base of a head that lists no segment, or, with no head, the single file at `memo.path` a writer of a reference wrote."""
        head = row_delta.read_head(memo.path.parent, memo.path.name)
        assert head is None or not head.segments
        with open(memo.path if head is None else memo.path.parent / head.base.name, "rb") as handle:
            (length,) = conform._MEMO_PREFIX.unpack(handle.read(conform._MEMO_PREFIX.size))
            return pickle.loads(handle.read(length))

    def _windows(self, spec, guard) -> list[tuple[conform._Window, conform._Outcome]]:
        """Every window the mini alphabet's texts of up to three letters reach, with its outcome, in the order a walk settles them."""
        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        walker.walk_many(self._texts(spec, 3))
        return list(cast(dict[conform._Window, conform._Outcome], walker.windows).items())

    @staticmethod
    def _restated(rows, copy: int) -> list[tuple[conform._Window, conform._Outcome]]:
        """`rows` under labels of their own, each label suffixed so it names the same family (`conform._label_family`) and no window of `rows`."""
        return [
            (cast(conform._Window, tuple(f"{label}.r{copy}" for label in window)), outcome)
            for window, outcome in rows
        ]

    @staticmethod
    def _wide(rows, count: int) -> list[tuple[conform._Window, conform._Outcome]]:
        """`count` windows of six labels no other window names, more labels than an `H` column can index once `count` passes 10,923, each with an outcome of `rows`."""
        prefixes = ("qsPea.w", "qsTea.w", "x", "y", "z", "v")
        return [
            (
                cast(
                    conform._Window,
                    tuple(f"{prefix}{6 * index + slot}" for slot, prefix in enumerate(prefixes)),
                ),
                rows[index % len(rows)][1],
            )
            for index in range(count)
        ]

    def test_a_window_a_segment_holds_misses_once_its_family_moves_until_a_refill_drops_it(
        self, spec, guard, tmp_path
    ):
        """A window a full replay settled into a segment in one pass, whose family's key moved before the next, is dead: before the next full replay because each part's rows are masked against the keys that part records, and after it, once its refill no longer holds the window, because the replay names it in its segment's dead bitmap, so it misses even under the keys the segment was settled under. That replay's commit records every part under the keys it ran under."""
        texts = self._texts(spec, 2)
        tea = chr(0xE652)
        keys = {name: f"{name}@0" for name in spec.registry.families}
        memo = self._memo(tmp_path, keys=keys)
        plain = [text for text in texts if tea not in text]
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        seed.walk_many(plain[: len(plain) // 2])
        assert _seed(memo, seed)
        ranged = conform._SettledWindowWalk(spec, frozenset(), {}, guard)
        ranged.walk_many([text for text in texts if tea in text])
        naming = [
            window
            for window in ranged.windows
            if window not in seed.windows and any(conform._label_family(label) == "qsTea" for label in window)
        ]
        assert naming
        head = _replay(memo, spec, itertools.chain(seed.windows.items(), ranged.windows.items()))
        assert len(head.segments) == 1

        def probed(keyed: conform.SettleMemoFile) -> list:
            store = conform._MemoStore()
            store.load(keyed, spec, None, lambda item: (item, "", ""))
            try:
                return [store.probe(window) for window in naming]
            finally:
                store.close()

        assert all(outcome is not None for outcome in probed(memo))
        moved = replace(memo, family_keys={**keys, "qsTea": "qsTea@1"})
        assert not any(probed(moved))
        later = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=moved)
        later.walk_many(plain)
        assert later.stale_windows == len(set(naming))
        head = _replay(moved, spec, later.windows.items())
        assert len(head.segments) == 2
        assert not any(probed(moved)) and not any(probed(memo))
        assert [head.part_keys(part) for part in head.parts] == [moved.family_keys] * 3

    def test_a_reader_reads_only_its_heads_parts_and_refuses_one_of_another_generation(
        self, spec, guard, tmp_path, capsys
    ):
        """A reader opens only the parts its head lists, so a segment a failed pass left under a name the head does not list is ignored, and the next writer replaces it. A segment whose header, or one of whose dead bitmaps, names another generation than its head's is refused: the memo loads nothing and the walk settles everything."""
        rows = self._windows(spec, guard)
        keys = {name: f"{name}@0" for name in spec.registry.families}
        memo = self._memo(tmp_path, keys=keys)
        assert conform._write_settle_memo_base(memo, *conform._memo_columns(rows[:500]))
        moved = replace(memo, family_keys={**keys, "qsTea": "qsTea@1"})
        head = _replay(moved, spec, itertools.chain(rows[10:500], self._restated(rows[:50], 1)))
        assert len(head.segments) == 1
        expected = set(self._decoded(moved, spec))
        segment = tmp_path / row_delta.segment_name(memo.path.name, 0, 1)
        stray = tmp_path / row_delta.segment_name(memo.path.name, 0, 2)
        shutil.copy2(segment, stray)
        assert set(self._decoded(moved, spec)) == expected
        whole = segment.read_bytes()
        (length,) = conform._MEMO_PREFIX.unpack_from(whole)
        header = pickle.loads(whole[conform._MEMO_PREFIX.size : conform._MEMO_PREFIX.size + length])
        for forged in (
            {**header, "generation": 1},
            {**header, "dead": [{**header["dead"][0], "generation": 1}]},
        ):
            pickled = pickle.dumps(forged, protocol=5)
            assert len(pickled) == length
            segment.write_bytes(
                whole[: conform._MEMO_PREFIX.size] + pickled + whole[conform._MEMO_PREFIX.size + length :]
            )
            capsys.readouterr()
            store = conform._MemoStore()
            store.load(moved, spec, None, lambda item: (item, "", ""))
            assert store.refused and not store.live and not store.parts
            assert "generation 1" in capsys.readouterr().err
        segment.write_bytes(whole)
        copied = row_delta.file_sha256(stray)
        _replay(
            moved,
            spec,
            itertools.chain(rows[10:500], self._restated(rows[:50], 1), self._restated(rows[:5], 2)),
        )
        head = row_delta.read_head(tmp_path, memo.path.name)
        assert head is not None and head.segments[1].name == stray.name
        assert row_delta.file_sha256(stray) == head.segments[1].sha256 != copied

    def test_a_window_listed_twice_is_written_as_one_row_with_the_later_outcome(self, spec, guard, tmp_path):
        """The writer's fold, on a memo that lists one window twice with two outcomes: the file holds one row at the first entry's position with the later entry's outcome, as a dict of the entries would. So `len`, `items` order and every probe match the dict."""
        memo = self._memo(tmp_path)
        seed = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        seed.walk_many(self._texts(spec, 2))
        rows = list(cast(dict[conform._Window, conform._Outcome], seed.windows).items())
        outcomes = list(dict.fromkeys(outcome for _, outcome in rows))
        assert len(outcomes) > 1
        repeated = [
            (window, next(other for other in outcomes if other is not outcome))
            for window, outcome in rows[::3]
        ]
        assert conform._write_settle_memo_base(memo, *conform._memo_columns(itertools.chain(rows, repeated)))

        walker = conform._SettledWindowWalk(spec, frozenset(), {}, guard, memo=memo)
        expected = self._dict_of(walker, memo, spec)
        walker._load_memo()
        store = walker._cold
        assert len(store.values) == len(store) == len(expected) == len(rows)
        assert list(store.items()) == list(expected.items())
        assert dict(rows) != expected
        for window, outcome in repeated:
            assert expected[window] == outcome and store.probe(window) is expected[window]


class TestTheKernChecks:
    """The conformance checks that read the kern assignment the font was compiled from: `a` before `b` is a facing pair kerned by one pixel (-50 units), `b` before `a` is a facing pair with no kern, and `a` before `a` and `b` before `b` are no facing pair, though each glyph has both sides."""

    ZWNJ = conform.ZWNJ

    @pytest.fixture
    def sides(self, tmp_path):
        path = tmp_path / conform.KERN_CLASSES_JSON
        path.write_text(
            json.dumps(
                {
                    "format": conform.KERN_CLASSES_FORMAT,
                    "leading": {"a": "lead-a", "a.locked": "lead-a", "b": "lead-b", "b.locked": "lead-b"},
                    "following": {
                        "a": "follow-a",
                        "a.locked": "follow-a",
                        "b": "follow-b",
                        "b.locked": "follow-b",
                    },
                    "values": [["lead-a", "follow-b", -1], ["lead-b", "follow-a", 0]],
                }
            )
        )
        return conform.load_kern_sides(path)

    def test_the_format_is_the_one_the_kern_stage_writes(self):
        from engine.pipeline import kern

        assert conform.KERN_CLASSES_FORMAT == kern.KERN_CLASSES_FORMAT
        assert conform.KERN_CLASSES_JSON == kern.KERN_CLASSES_JSON

    def test_a_document_in_another_format_does_not_load(self, tmp_path):
        path = tmp_path / "kern-classes.json"
        path.write_text(
            json.dumps({"format": "something-else/1", "leading": {}, "following": {}, "values": []})
        )
        with pytest.raises(ValueError, match="not a"):
            conform.load_kern_sides(path)

    def test_a_value_is_the_facing_pairs_kern_in_font_units_and_none_for_sides_that_never_face(self, sides):
        assert sides.value("a", "b") == -50
        assert sides.value("a.locked", "b.locked") == -50
        assert sides.value("b", "a") == 0
        assert sides.value("a", "a") is None
        assert sides.value("b", "b.locked") is None
        assert sides.value("x", "b") is None
        assert sides.value("a", "x") is None
