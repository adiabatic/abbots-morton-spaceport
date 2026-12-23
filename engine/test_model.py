"""Tests for `engine/pipeline/model.py`: the frozen identity dataclasses, bitmap row addressing, the shared naming helpers, and the mini fixture spec's runes."""

from dataclasses import replace

import pytest

from engine.pipeline.fixtures import mini_spec
from engine.pipeline.model import (
    Bitmap,
    CellId,
    Settled,
    feature_config_token,
    locked_glyph_name,
    marker_glyph_name,
    parse_adjustment,
    relevant_marker_features,
)


class TestIdentity:
    def test_cell_ids_are_hashable_value_objects(self):
        a = CellId("qsIt", "sole", "x-height", "baseline", ("ex-ext-1",))
        b = CellId("qsIt", "sole", "x-height", "baseline", ("ex-ext-1",))
        assert a == b
        assert hash(a) == hash(b)
        assert len({a, b}) == 1

    def test_settled_carries_junction_and_extension(self):
        settled = Settled(
            cell=CellId("qsMay", "loop", None, "x-height", ()), junction="x-height", extension=1
        )
        assert settled.junction == "x-height"
        assert settled.extension == 1


class TestBitmap:
    def test_row_for_y_with_offset(self):
        bitmap = Bitmap(("a", "b", "c"), y_offset=-1)
        assert bitmap.row_for_y(1) == "a"
        assert bitmap.row_for_y(0) == "b"
        assert bitmap.row_for_y(-1) == "c"
        assert bitmap.row_for_y(2) is None

    def test_width_is_the_longest_row(self):
        assert Bitmap(("##", "#")).width == 2


class TestNaming:
    def test_config_tokens(self):
        assert feature_config_token(frozenset()) == "default"
        assert feature_config_token({"ss03", "ss02"}) == "ss02+ss03"

    def test_marker_and_locked_names(self):
        assert marker_glyph_name("qsIt", {"ss04"}) == "qsIt.ss04"
        assert locked_glyph_name("qsTea.ss03") == "qsTea.ss03.noentry"

    def test_adjustment_grammar_is_closed(self):
        with pytest.raises(ValueError):
            parse_adjustment("ss03")
        with pytest.raises(ValueError):
            parse_adjustment("en-noentry")


class TestFixtureSpec:
    def test_all_eleven_runes_modeled(self):
        spec = mini_spec()
        assert sorted(spec.runes) == [
            "qsDay",
            "qsDay_qsUtter",
            "qsIt",
            "qsLow",
            "qsMay",
            "qsOy",
            "qsPea",
            "qsSee",
            "qsTea",
            "qsTea_qsOy",
            "qsUtter",
        ]
        assert spec.runes["qsTea_qsOy"].sequence == ("qsTea", "qsOy")
        assert spec.runes["qsDay_qsUtter"].sequence == ("qsDay", "qsUtter")
        assert spec.registry.heights == {"baseline": 0, "x-height": 5, "y6": 6, "top": 8}

    def test_bitmaps_match_the_authored_rune_files(self):
        spec = mini_spec()
        assert spec.runes["qsIt"].stances["sole"].bitmap.rows == ("#",) * 6
        assert spec.runes["qsMay"].stances["loop"].bitmap.rows[0] == "   ##"
        assert spec.runes["qsPea"].stances["half"].bitmaps["half-dips-both-sides"].rows[3] == "#  #"
        assert spec.runes["qsUtter"].stances["alternate"].bitmaps["reaches-way-back"].rows[0] == "##### "
        assert spec.runes["qsDay_qsUtter"].stances["full"].bitmap.y_offset == -3


class TestMarkers:
    def test_relevant_features(self):
        spec = mini_spec()
        assert relevant_marker_features(spec, "qsTea") == ("ss02", "ss03", "ss05")
        assert relevant_marker_features(spec, "qsIt") == ("ss04",)
        assert relevant_marker_features(spec, "qsMay") == ()

    def test_a_policy_only_set_marks_the_owners_of_its_gated_records(self):
        """The fixture registers ss08 and no unlock row names it, so gating ·Pea's refuse on ss08 makes ·Pea, the record's owner, carry its marker. Gated on ss03 instead, a set unlock rows name, the record reads ·Tea's marker, so ·Pea carries none."""
        spec = mini_spec()
        assert relevant_marker_features(spec, "qsPea") == ()
        pea = spec.runes["qsPea"]
        record = pea.policy.refuse[0]
        assert record.when.feature is None

        def gated(feature):
            when = replace(record.when, feature=feature)
            policy = replace(pea.policy, refuse=(replace(record, when=when), *pea.policy.refuse[1:]))
            return replace(spec, runes={**spec.runes, "qsPea": replace(pea, policy=policy)})

        assert relevant_marker_features(gated("ss08"), "qsPea") == ("ss08",)
        assert relevant_marker_features(gated("ss03"), "qsPea") == ()
