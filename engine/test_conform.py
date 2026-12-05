"""Tests for conform.py: the isolated overlay, the merges of the conformance sweep's results, and the kern assignment it reads. The conformance sweep itself is the sweep binary's (engine/test_sweep_font.py)."""

import itertools
import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from engine.pipeline import conform, shapers
from engine.pipeline.fixtures import mini_spec


@pytest.fixture(scope="module")
def spec():
    return mini_spec()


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
