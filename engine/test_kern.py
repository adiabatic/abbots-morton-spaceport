"""Tests for the kern stage, `engine/pipeline/kern.py`.

Every test loads a small hand-written alphabet through the real loader (`spec_load.load_spec` over YAML written under `tmp_path`) and hands the stage join tables built in the test, so the stage's inputs are exactly the cells each test names and no test reads a live artifact. The glyphs are realized from those cells as `minting.mint_cell_glyphs` realizes them, named by their cell labels.

The alphabet: ·It is a one-pixel bar; ·No has a `loop` and a `flipped` stance whose right-hand edges differ; ·Tea has a `full` and a `half` stance, and its half has a `pad_left` record, so a half ·Tea can be drawn from the `padded-left-1` copy; ·Day redraws itself through a `joined:` binding when entered at the baseline, and has a `low` drawing a `bind` can name; ·Utter is the trailing component of the ·Day+Utter ligature, whose `full` stance maps to ·Utter's `sole` and whose `bare` stance opts out.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import warnings
from pathlib import Path

import pytest
import yaml

from engine.pipeline import (
    build_exec,
    compile_exec,
    geometry,
    kern,
    kernel_exec,
    kernel_io,
    spec_load,
    surface,
)
from engine.pipeline.model import (
    CellId,
    GlyphRecord,
    KernBlock,
    KernFollower,
    KernRecord,
    Provenance,
    ResolvedSpec,
    ss10_copy_name,
)
from engine.pipeline.settle import cell_label
from engine.pipeline.table import DecisionTable, JoinRow, JoinTable

REGISTRY = """\
heights: {baseline: 0, x-height: 5, y6: 6, top: 8}
boundary_tokens:
  space: {codepoint: 0x0020, splits_runs: true}
features:
  ss10: {kind: taste, description: "isolated forms overlay", overlay: isolated}
predicate_classes:
  can-enter-at-baseline: {can_enter_at: baseline}
families:
  qsTea: {codepoint: 0xE652}
  qsDay: {codepoint: 0xE653}
  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}
  qsNo: {codepoint: 0xE666}
  qsIt: {codepoint: 0xE670}
  qsUtter: {codepoint: 0xE67A}
"""

REGISTRY_WITH_ZWNJ = REGISTRY.replace(
    "  space: {codepoint: 0x0020, splits_runs: true}\n",
    "  space: {codepoint: 0x0020, splits_runs: true}\n  zwnj: {codepoint: 0x200C, splits_runs: true}\n",
)


def _rune(name: str, codepoint: int | None, stances: dict, **rest) -> dict:
    head: dict = {"rune": name}
    if codepoint is not None:
        head["codepoint"] = codepoint
    else:
        head["sequence"] = name.split("_")
    head["ductus"] = {stance: f"The {stance} motion." for stance in stances}
    for stance_name, stance in stances.items():
        stance.setdefault("motion", stance_name)
    return {**head, "stances": stances, **rest}


def _alphabet() -> dict[str, dict]:
    return {
        "qsIt": _rune(
            "qsIt",
            0xE670,
            {
                "sole": {
                    "bitmap": ["#"] * 6,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                }
            },
        ),
        "qsNo": _rune(
            "qsNo",
            0xE666,
            {
                "loop": {
                    "bitmap": ["###"] + ["  #"] * 5,
                    "surface": {
                        "entries": {"baseline": {"x": 2}},
                        "exits": {"baseline": {"x": 3, "unjoined": "safe"}},
                    },
                },
                "flipped": {
                    "bitmap": ["###"] + ["#  "] * 5,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"x-height": {"x": 3, "unjoined": "safe"}},
                    },
                },
            },
        ),
        "qsTea": _rune(
            "qsTea",
            0xE652,
            {
                "full": {
                    "bitmap": ["#"] * 9,
                    "surface": {
                        "entries": {"baseline": {"x": 0}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                },
                "half": {
                    "traits": ["half"],
                    "bitmap": ["#"] * 4 + [" "] * 2,
                    "surface": {"exits": {"x-height": {"x": 1, "unjoined": "safe"}}},
                },
            },
            policy={"pad_left": [{"stance": "half", "by": 1, "when": {"right": {"family": "qsIt"}}}]},
        ),
        "qsDay": _rune(
            "qsDay",
            0xE653,
            {
                "sole": {
                    "bitmap": ["#"] * 6,
                    "bitmaps": {
                        "reach": {"bitmap": ["# "] * 5 + ["##"]},
                        "low": {"bitmap": ["##"] * 6},
                    },
                    "surface": {
                        "entries": {"baseline": {"x": 0, "joined": "reach"}},
                        "exits": {"baseline": {"x": 1, "unjoined": "safe"}},
                    },
                }
            },
        ),
        "qsUtter": _rune(
            "qsUtter",
            0xE67A,
            {
                "sole": {
                    "bitmap": ["###"] + ["#  "] * 4 + ["###"],
                    "surface": {"entries": {"baseline": {"x": 0}}},
                }
            },
        ),
        "qsDay_qsUtter": _rune(
            "qsDay_qsUtter",
            None,
            {
                "full": {"outgoing": {"stance": "sole"}, "bitmap": ["####"] * 6},
                "bare": {
                    "outgoing": {"exception": "The bare drawing ends without the trailing stroke."},
                    "bitmap": ["#   "] * 6,
                },
            },
        ),
    }


def roomy_alphabet() -> dict[str, dict]:
    """The alphabet with a blank column at the right of both of ·No's drawings, so ·No's ink stays clear of the next letter's at a kern of -1 and touches it at -2: for the tests that write a kern the defect gate must take."""
    alphabet = _alphabet()
    for stance in alphabet["qsNo"]["stances"].values():
        stance["bitmap"] = [f"{row} " for row in stance["bitmap"]]
    return alphabet


def load(
    tmp_path: Path,
    kerns: dict[str, list[dict]] | None = None,
    alphabet: dict[str, dict] | None = None,
    registry_text: str = REGISTRY,
) -> ResolvedSpec:
    """Load the alphabet with each named rune's `kern:` block set to the given records, over `registry_text` (the test registry, which has no ZWNJ token, by default)."""
    runes_dir = tmp_path / "runes"
    runes_dir.mkdir(exist_ok=True)
    for name, document in (alphabet or _alphabet()).items():
        records = (kerns or {}).get(name)
        body = {**document, "kern": records} if records else document
        (runes_dir / f"{name}.yaml").write_text(yaml.safe_dump(body, sort_keys=False))
    registry = tmp_path / "script.yaml"
    registry.write_text(registry_text)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        return spec_load.load_spec(runes_dir, registry, spec_load.DEFAULT_SCHEMA_DIR)


def cell(
    rune: str, stance: str, entry: str | None = None, exit: str | None = None, *adjustments: str
) -> CellId:
    return CellId(rune, stance, entry, exit, tuple(adjustments))


IT = cell("qsIt", "sole")
NO_LOOP = cell("qsNo", "loop")
NO_FLIPPED = cell("qsNo", "flipped")
TEA_FULL = cell("qsTea", "full")
TEA_HALF = cell("qsTea", "half")
UTTER = cell("qsUtter", "sole")
LIGATURE_FULL = cell("qsDay_qsUtter", "full")
LIGATURE_BARE = cell("qsDay_qsUtter", "bare")


def tables(spec: ResolvedSpec, rows: dict[str, list[tuple[CellId, CellId, str]]]) -> dict[str, JoinTable]:
    return {
        config: JoinTable(
            config=config,
            rows=tuple(
                JoinRow(cell_label(spec, left), cell_label(spec, right), junction, 0)
                for left, right, junction in config_rows
            ),
        )
        for config, config_rows in rows.items()
    }


def glyphs(spec: ResolvedSpec, rows: dict[str, list[tuple[CellId, CellId, str]]]):
    cells = {
        side
        for config_rows in rows.values()
        for left, right, _junction in config_rows
        for side in (left, right)
    }
    return {
        one: geometry.realize(spec, surface.resolve_cell(spec, one), name=cell_label(spec, one))
        for one in cells
    }


def breaks(
    *pairs: tuple[CellId, CellId], config: str = "default"
) -> dict[str, list[tuple[CellId, CellId, str]]]:
    return {config: [(left, right, "break") for left, right in pairs]}


def resolve(
    spec: ResolvedSpec, rows: dict[str, list[tuple[CellId, CellId, str]]], ss10: bool = False
) -> kern.KernResolution:
    copies = (
        {name: ss10_copy_name(name) for name, rune in spec.runes.items() if rune.codepoint is not None}
        if ss10
        else None
    )
    return kern.resolve(spec, tables(spec, rows), glyphs(spec, rows), copies)


def values(resolution: kern.KernResolution) -> dict[tuple[str, str], int]:
    return {(pair.leading.name, pair.following.name): pair.by for pair in resolution.pairs}


def deciders(resolution: kern.KernResolution) -> dict[tuple[str, str], list[str]]:
    return {
        (pair.leading.name, pair.following.name): [str(decider) for decider in pair.deciders]
        for pair in resolution.pairs
    }


def unmatched(spec: ResolvedSpec, rows) -> list[str]:
    with pytest.raises(kern.KernError) as caught:
        resolve(spec, rows)
    return [message for code, message in caught.value.issues if code == "E-KERN-UNMATCHED"]


class TestTheBreakInvariant:
    def test_a_break_row_whose_left_cell_has_a_live_exit_is_refused(self, tmp_path):
        spec = load(tmp_path)
        with pytest.raises(kern.KernInternalError, match="qsIt.sole.ex-y0"):
            resolve(spec, breaks((cell("qsIt", "sole", None, "baseline"), TEA_FULL)))

    def test_a_join_row_with_a_declined_facing_side_is_refused(self, tmp_path):
        spec = load(tmp_path)
        with pytest.raises(kern.KernInternalError, match="exactly when"):
            resolve(spec, {"default": [(cell("qsIt", "sole", None, "baseline"), TEA_FULL, "baseline")]})

    def test_a_join_row_naming_no_minted_cell_is_refused(self, tmp_path):
        spec = load(tmp_path)
        table = {"default": JoinTable("default", (JoinRow("qsIt.sole", "qsTea.nope", "break", 0),))}
        with pytest.raises(kern.KernInternalError, match="qsTea.nope"):
            kern.resolve(spec, table, glyphs(spec, breaks((IT, TEA_FULL))))


class TestBreakOnlyMatching:
    def test_a_record_kerns_the_break_and_never_the_join_of_the_same_two_runes(self, tmp_path):
        spec = load(tmp_path, {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}]})
        joined = (cell("qsIt", "sole", None, "baseline"), cell("qsTea", "full", "baseline"), "baseline")
        rows = {"default": [(IT, TEA_FULL, "break"), joined]}
        resolution = resolve(spec, rows)
        assert values(resolution) == {("qsIt", "qsTea"): -1}
        members = {member for pair in resolution.pairs for member in pair.members}
        assert members == {(IT, TEA_FULL)}
        assert joined[0] not in resolution.leading and joined[1] not in resolution.following


class TestSides:
    def test_a_rune_whose_cells_share_one_edge_is_one_side_named_by_the_family(self, tmp_path):
        spec = load(tmp_path)
        resolution = resolve(spec, breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL)))
        assert {side.name for side in resolution.leading.values()} == {"qsIt"}

    def test_stances_with_different_edges_are_sides_named_by_stance(self, tmp_path):
        spec = load(tmp_path)
        resolution = resolve(spec, breaks((NO_LOOP, IT), (NO_FLIPPED, IT), (IT, NO_LOOP), (IT, NO_FLIPPED)))
        assert {resolution.leading[NO_LOOP].name, resolution.leading[NO_FLIPPED].name} == {
            "qsNo[loop]",
            "qsNo[flipped]",
        }
        assert {resolution.following[NO_LOOP].name, resolution.following[NO_FLIPPED].name} == {
            "qsNo[loop]",
            "qsNo[flipped]",
        }

    def test_a_state_that_redraws_the_facing_edge_names_its_side(self, tmp_path):
        spec = load(tmp_path)
        entered = cell("qsDay", "sole", "baseline")
        resolution = resolve(spec, breaks((cell("qsDay", "sole"), IT), (entered, IT)))
        assert resolution.leading[cell("qsDay", "sole")].name == "qsDay[sole entry=none]"
        assert resolution.leading[entered].name == "qsDay[sole entry=baseline]"

    def test_a_bound_drawing_that_redraws_the_facing_edge_names_its_side(self, tmp_path):
        spec = load(tmp_path)
        bound = cell("qsDay", "sole", "baseline", None, "en-bind-low")
        resolution = resolve(
            spec, breaks((cell("qsDay", "sole"), IT), (cell("qsDay", "sole", "baseline"), IT), (bound, IT))
        )
        assert resolution.leading[bound].name == "qsDay[sole entry=baseline bitmap=low]"
        assert resolution.leading[cell("qsDay", "sole", "baseline")].name == "qsDay[sole entry=baseline]"

    def test_a_padded_copy_names_a_following_side_by_its_bound_drawing(self, tmp_path):
        spec = load(tmp_path)
        padded = cell("qsTea", "half", None, "x-height", "ex-bind-padded-left-1")
        plain = cell("qsTea", "half", None, "x-height")
        resolution = resolve(spec, breaks((IT, TEA_FULL), (IT, TEA_HALF), (IT, plain), (IT, padded)))
        names = {one: resolution.following[one].name for one in (TEA_FULL, TEA_HALF, plain, padded)}
        assert names == {
            TEA_FULL: "qsTea[full]",
            TEA_HALF: "qsTea[half exit=none]",
            plain: "qsTea[half exit=x-height]",
            padded: "qsTea[half exit=x-height bitmap=padded-left-1]",
        }

    def test_cells_that_differ_only_by_a_trim_are_one_mixed_side(self, tmp_path):
        spec = load(tmp_path)
        entered = cell("qsIt", "sole", "baseline")
        trimmed = cell("qsIt", "sole", "baseline", None, "en-trim-1")
        resolution = resolve(spec, breaks((IT, TEA_FULL), (entered, TEA_FULL), (trimmed, TEA_FULL)))
        side = resolution.leading[trimmed]
        assert side == resolution.leading[entered] and side.name == "qsIt[sole entry=baseline]" and side.mixed
        assert not resolution.leading[IT].mixed
        assert [pair.mixed for pair in resolution.pairs if pair.leading == side] == ["leading"]


class TestPrecedence:
    def test_the_narrower_record_decides_and_a_zero_cancels_the_broader_one(self, tmp_path):
        spec = load(
            tmp_path,
            {
                "qsNo": [
                    {"right": {"family": "qsTea"}, "by": -2},
                    {"stance": "flipped", "right": {"family": "qsTea"}, "by": 0},
                    {"stance": "flipped", "right": {"family": "qsTea", "stance": "half"}, "by": -1},
                ]
            },
        )
        resolution = resolve(
            spec, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, TEA_HALF))
        )
        assert values(resolution) == {
            ("qsNo[loop]", "qsTea[full]"): -2,
            ("qsNo[flipped]", "qsTea[full]"): 0,
            ("qsNo[flipped]", "qsTea[half]"): -1,
        }
        assert deciders(resolution)[("qsNo[flipped]", "qsTea[full]")][0].endswith("qsNo.yaml:kern[1]")

    def test_overlapping_records_that_do_not_nest_and_disagree_are_incomparable(self, tmp_path):
        spec = load(
            tmp_path,
            {
                "qsNo": [
                    {"stance": "flipped", "right": {"family": ["qsTea", "qsIt"]}, "by": -1},
                    {"right": {"family": "qsTea"}, "by": -2},
                ]
            },
        )
        with pytest.raises(kern.KernError) as caught:
            resolve(spec, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, IT)))
        (issue,) = caught.value.issues
        assert issue[0] == "E-KERN-INCOMPARABLE"
        assert "kern[0]" in issue[1] and "kern[1]" in issue[1] and "qsNo.flipped | qsTea.full" in issue[1]

    def test_records_with_the_same_match_set_and_different_values_are_incomparable(self, tmp_path):
        spec = load(
            tmp_path,
            {
                "qsIt": [
                    {"right": {"family": "qsTea"}, "by": -1},
                    {"right": {"family": "qsTea", "class": "can-enter-at-baseline"}, "by": -2},
                ]
            },
        )
        with pytest.raises(kern.KernError, match="exactly the same breaks"):
            resolve(spec, breaks((IT, TEA_FULL)))

    def test_overlapping_records_that_agree_never_conflict(self, tmp_path):
        spec = load(
            tmp_path,
            {
                "qsNo": [
                    {"stance": "flipped", "right": {"family": ["qsTea", "qsIt"]}, "by": -1},
                    {"right": {"family": "qsTea"}, "by": -1},
                ]
            },
        )
        resolution = resolve(spec, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, IT)))
        assert set(values(resolution).values()) == {-1}
        assert len(deciders(resolution)[("qsNo[flipped]", "qsTea")]) == 2

    def test_an_except_entry_carves_its_followers_out(self, tmp_path):
        spec = load(
            tmp_path,
            {"qsIt": [{"right": {"family": "qsTea", "except": [{"stance": "half"}]}, "by": -1}]},
        )
        resolution = resolve(spec, breaks((IT, TEA_FULL), (IT, TEA_HALF)))
        assert values(resolution) == {("qsIt", "qsTea[full]"): -1, ("qsIt", "qsTea[half]"): 0}

    def test_a_record_narrower_than_a_side_is_refused(self, tmp_path):
        spec = load(tmp_path, {"qsIt": [{"entry": "baseline", "right": {"family": "qsTea"}, "by": -1}]})
        with pytest.raises(kern.KernError, match="never narrower") as caught:
            resolve(spec, breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL)))
        assert [code for code, _message in caught.value.issues] == ["E-KERN-NARROWER"]


class TestUnmatched:
    def test_a_record_whose_only_pairs_join_is_unmatched(self, tmp_path):
        spec = load(
            tmp_path,
            {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}, {"right": {"family": "qsNo"}, "by": -1}]},
        )
        joined = (cell("qsIt", "sole", None, "baseline"), cell("qsTea", "full", "baseline"), "baseline")
        (message,) = unmatched(spec, {"default": [joined, (IT, NO_LOOP, "break")]})
        assert "qsIt.yaml:kern[0]" in message and "{right: {family: qsTea}, by: -1}" in message

    # ·Day is a rune the narrowed alphabet drops, and ·Tea one it keeps whose half stance meets no break, as fault-kit row 01's alphabet keeps ·Pea but never settles a half ·Pea exiting at the x-height.
    STALE_ON_A_SMALL_ALPHABET = {
        "qsIt": [{"right": {"family": "qsDay"}, "by": -1}],
        "qsNo": [
            {
                "stance": "flipped",
                "right": {"family": "qsTea", "stance": "half", "exit": "x-height"},
                "by": -2,
            }
        ],
    }
    SMALL_ALPHABET_BREAKS = ((IT, NO_LOOP), (NO_FLIPPED, TEA_FULL))

    def test_a_narrowed_alphabet_reports_no_record_unmatched(self, tmp_path):
        spec = spec_load.narrowed(load(tmp_path, self.STALE_ON_A_SMALL_ALPHABET), ["qsIt", "qsNo", "qsTea"])
        assert spec.narrowed
        assert values(resolve(spec, breaks(*self.SMALL_ALPHABET_BREAKS))) == {
            ("qsIt", "qsNo"): 0,
            ("qsNo", "qsTea"): 0,
        }

    def test_the_whole_alphabet_reports_the_same_records_unmatched(self, tmp_path):
        spec = load(tmp_path, self.STALE_ON_A_SMALL_ALPHABET)
        assert not spec.narrowed
        messages = unmatched(spec, breaks(*self.SMALL_ALPHABET_BREAKS))
        assert len(messages) == 2
        assert any("qsIt.yaml:kern[0]" in message for message in messages)
        assert any(
            "qsNo.yaml:kern[0] {stance: flipped, right: {family: qsTea, stance: half, exit: x-height}, by: -2}"
            in message
            for message in messages
        )

    def test_a_narrowed_alphabet_leaves_incomparable_records_to_the_whole_alphabets_build(self, tmp_path):
        """The first two records overlap at `·It | ·Tea` and neither nests in the other, by their keys or by the breaks; the third names ·Tea, which the narrowed alphabet keeps, and matches no break. The narrowed spec reports none of them and kerns the overlap with the record listed first, and the same spec unmarked reports the two incomparable records and the unmatched one."""
        spec = spec_load.narrowed(
            load(
                tmp_path,
                {
                    "qsIt": [
                        {"right": {"family": ["qsTea", "qsNo"]}, "by": -1},
                        {"right": {"family": ["qsTea", "qsIt"]}, "by": -2},
                        {"right": {"family": "qsTea", "stance": "half"}, "by": -1},
                    ]
                },
            ),
            ["qsIt", "qsNo", "qsTea"],
        )
        rows = breaks((IT, TEA_FULL), (IT, NO_LOOP), (IT, IT))
        assert values(resolve(spec, rows)) == {
            ("qsIt", "qsTea"): -1,
            ("qsIt", "qsNo"): -1,
            ("qsIt", "qsIt"): -2,
        }
        with pytest.raises(kern.KernError) as caught:
            resolve(dataclasses.replace(spec, narrowed=False), rows)
        assert [code for code, _message in caught.value.issues] == ["E-KERN-INCOMPARABLE", "E-KERN-UNMATCHED"]
        assert "qsIt.yaml:kern[2]" in caught.value.issues[1][1]

    # No stance of the alphabet enters at the x-height, so this class of the registry has no member.
    REGISTRY_WITH_AN_EMPTY_CLASS = REGISTRY.replace(
        "  can-enter-at-baseline: {can_enter_at: baseline}\n",
        "  can-enter-at-baseline: {can_enter_at: baseline}\n  can-enter-at-x-height: {can_enter_at: x-height}\n",
    )

    def test_a_family_outside_the_class_beside_it_is_refused_at_load(self, tmp_path):
        with pytest.raises(spec_load.SpecError) as caught:
            load(
                tmp_path,
                {"qsIt": [{"right": {"family": "qsTea", "class": "can-enter-at-x-height"}, "by": -1}]},
                registry_text=self.REGISTRY_WITH_AN_EMPTY_CLASS,
            )
        (issue,) = caught.value.issues
        assert issue.path == "kern[0].right.family"
        assert "'qsTea' is not in the class 'can-enter-at-x-height' beside it" in issue.message

    def test_a_record_whose_class_has_no_member_is_unmatched_on_the_whole_alphabet(self, tmp_path):
        spec = load(
            tmp_path,
            {"qsIt": [{"right": {"class": "can-enter-at-x-height"}, "by": -1}]},
            registry_text=self.REGISTRY_WITH_AN_EMPTY_CLASS,
        )
        assert not spec.narrowed
        (message,) = unmatched(spec, breaks((IT, TEA_FULL)))
        assert "qsIt.yaml:kern[0]" in message


class TestNarrowedSides:
    """A narrowed alphabet reaches only some of a rune's cells, so its sides can be coarser than the whole alphabet's, and the stage splits a side a record tells apart (`engine/kernel-rs/src/kern_pairs.rs`'s **Errors.** paragraph)."""

    # ·Tea's half stance exiting at the x-height has the left edge of the half stance exiting nowhere, and only its padded copy's differs, so the record names a side of an alphabet that settles the padded copy and tells apart the cells of one side of an alphabet that does not.
    HALF_EXITING = {"qsIt": [{"right": {"family": "qsTea", "stance": "half", "exit": "x-height"}, "by": -1}]}
    TEA_HALF_EXITING = cell("qsTea", "half", None, "x-height")
    TEA_HALF_PADDED = cell("qsTea", "half", None, "x-height", "ex-bind-padded-left-1")

    def test_the_whole_alphabet_kerns_the_side_a_stance_and_exit_name(self, tmp_path):
        spec = load(tmp_path, self.HALF_EXITING)
        rows = breaks(
            *((IT, one) for one in (TEA_FULL, TEA_HALF, self.TEA_HALF_EXITING, self.TEA_HALF_PADDED))
        )
        assert values(resolve(spec, rows)) == {
            ("qsIt", "qsTea[full]"): 0,
            ("qsIt", "qsTea[half exit=none]"): 0,
            ("qsIt", "qsTea[half exit=x-height]"): -1,
            ("qsIt", "qsTea[half exit=x-height bitmap=padded-left-1]"): -1,
        }

    @pytest.mark.parametrize(
        ("followers", "sides"),
        [
            ((TEA_FULL, TEA_HALF, TEA_HALF_EXITING), {"qsTea[full]": 0}),
            ((TEA_HALF, TEA_HALF_EXITING), {}),
        ],
        ids=["the-stance", "the-rune"],
    )
    def test_a_narrowed_alphabet_splits_a_side_a_record_tells_apart_where_the_whole_alphabet_would_refuse(
        self, tmp_path, followers, sides
    ):
        """Without the padded copy, ·Tea's two half cells share one side, the half stance's beside the full one's, or the rune's when no full ·Tea is reached. The narrowed spec splits that side, and only it, down to the exit states the record names, and kerns them as the whole alphabet does; the same spec unmarked refuses the record as narrower than the side."""
        spec = spec_load.narrowed(load(tmp_path, self.HALF_EXITING), ["qsIt", "qsNo", "qsTea"])
        rows = breaks(*((IT, one) for one in followers))
        assert values(resolve(spec, rows)) == {
            ("qsIt", "qsTea[half exit=none]"): 0,
            ("qsIt", "qsTea[half exit=x-height]"): -1,
            **{("qsIt", side): by for side, by in sides.items()},
        }
        with pytest.raises(kern.KernError, match="never narrower") as caught:
            resolve(dataclasses.replace(spec, narrowed=False), rows)
        assert [code for code, _message in caught.value.issues] == ["E-KERN-NARROWER"]

    def test_a_narrowed_alphabet_splits_no_side_that_no_record_tells_apart(self, tmp_path):
        spec = spec_load.narrowed(load(tmp_path), ["qsIt", "qsNo", "qsTea"])
        assert values(resolve(spec, breaks((IT, TEA_HALF), (IT, self.TEA_HALF_EXITING)))) == {
            ("qsIt", "qsTea"): 0
        }

    def test_a_narrowed_alphabet_leaves_a_record_narrower_than_a_whole_alphabet_side_to_that_build(
        self, tmp_path
    ):
        """The record tells apart two leading cells of ·It that share one edge, as no alphabet's sides do: the whole alphabet refuses it, and a narrowed spec splits the leading side down to the entry states and reports nothing."""
        spec = load(tmp_path, {"qsIt": [{"entry": "baseline", "right": {"family": "qsTea"}, "by": -1}]})
        rows = breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL))
        with pytest.raises(kern.KernError, match="never narrower"):
            resolve(spec, rows)
        narrow = spec_load.narrowed(spec, ["qsIt", "qsNo", "qsTea"])
        assert values(resolve(narrow, rows)) == {
            ("qsIt[sole entry=none]", "qsTea"): 0,
            ("qsIt[sole entry=baseline]", "qsTea"): -1,
        }


class TestNarrowedPrecedence:
    """A narrowed alphabet's breaks are not the whole alphabet's, so two records whose match sets nest over the whole alphabet can match the same breaks over a small one, or stop nesting, and a narrowed spec orders two records by their keys before its own breaks (`engine/kernel-rs/src/kern_records.rs`'s **Matching and precedence** paragraph). Each test hands the whole alphabet's breaks to the spec as loaded and a small alphabet's to the same spec narrowed to ·It, ·No and ·Tea."""

    SMALL = ["qsIt", "qsNo", "qsTea"]
    DAY = cell("qsDay", "sole")
    # ·Tea's half stance exiting at the x-height shares its left edge with the half stance exiting nowhere, so the two are one following side until a record tells them apart. It stands for a cell a small alphabet settles before a letter the whole alphabet would join into a ligature the small one leaves out, as fault-kit alphabets that keep ·Tea and ·Oy without ·Tea+Oy reach `·Tea | ·Oy` breaks the whole alphabet never does.
    TEA_HALF_EXITING = cell("qsTea", "half", None, "x-height")
    # Neither record's keys hold the other's: the first narrows the leading stance, the second the following one. Over the whole alphabet's breaks below, a flipped ·No meets only a half ·Tea, so the first record's breaks lie inside the second's.
    FLIPPED_BEFORE_TEA = {"stance": "flipped", "right": {"family": "qsTea"}, "by": -1}
    BEFORE_HALF_TEA = {"right": {"family": "qsTea", "stance": "half"}, "by": -2}
    WHOLE_FLIPPED_ROWS = ((NO_FLIPPED, TEA_HALF), (NO_LOOP, TEA_HALF))
    # Neither record's keys hold the other's either: the first names the half stance and the second the follower that exits nowhere. Over the whole alphabet's breaks below, every half ·Tea exits nowhere, so the first record's breaks lie inside the second's.
    HALF_OR_UNEXITED = {
        "qsIt": [
            {"right": {"family": "qsTea", "stance": "half"}, "by": -2},
            {"right": {"family": "qsTea", "exit": "none"}, "by": -1},
        ]
    }
    WHOLE_HALF_ROWS = ((IT, TEA_HALF), (IT, TEA_FULL))

    @pytest.mark.parametrize(
        ("kerns", "whole_rows", "small_rows", "whole", "small"),
        [
            pytest.param(
                {
                    "qsIt": [
                        {"right": {"family": "qsTea"}, "by": -1},
                        {"right": {"family": "qsTea", "stance": "half"}, "by": -2},
                    ]
                },
                ((IT, TEA_FULL), (IT, TEA_HALF)),
                ((IT, TEA_HALF),),
                {("qsIt", "qsTea[full]"): -1, ("qsIt", "qsTea[half]"): -2},
                {("qsIt", "qsTea"): -2},
                id="a-following-stance-the-alphabet-alone-reaches",
            ),
            pytest.param(
                {
                    "qsNo": [
                        {"right": {"family": "qsTea"}, "by": -1},
                        {"stance": "flipped", "right": {"family": "qsTea"}, "by": -2},
                    ]
                },
                ((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL)),
                ((NO_FLIPPED, TEA_FULL),),
                {("qsNo[loop]", "qsTea"): -1, ("qsNo[flipped]", "qsTea"): -2},
                {("qsNo", "qsTea"): -2},
                id="a-leading-stance-the-alphabet-alone-reaches",
            ),
            pytest.param(
                {
                    "qsIt": [
                        {"right": {"family": ["qsTea", "qsDay"]}, "by": -1},
                        {"right": {"family": "qsTea"}, "by": -2},
                    ]
                },
                ((IT, TEA_FULL), (IT, DAY)),
                ((IT, TEA_FULL),),
                {("qsIt", "qsTea"): -2, ("qsIt", "qsDay"): -1},
                {("qsIt", "qsTea"): -2},
                id="a-family-the-alphabet-drops",
            ),
            pytest.param(
                {
                    "qsIt": [
                        {"right": {"family": "qsTea"}, "by": -1},
                        {"right": {"family": "qsTea", "except": [{"stance": "half"}]}, "by": -2},
                    ]
                },
                ((IT, TEA_FULL), (IT, TEA_HALF)),
                ((IT, TEA_FULL),),
                {("qsIt", "qsTea[full]"): -2, ("qsIt", "qsTea[half]"): -1},
                {("qsIt", "qsTea"): -2},
                id="a-carve-out-the-alphabet-never-reaches",
            ),
        ],
    )
    def test_records_whose_keys_nest_resolve_as_over_the_whole_alphabet_where_a_small_one_ties_them(
        self, tmp_path, kerns, whole_rows, small_rows, whole, small
    ):
        """The second record's keys hold the first's, so its breaks lie inside the first's on every alphabet. Over the small alphabet's breaks the two match the same ones: the narrowed spec kerns them as the whole alphabet does, and the same spec unmarked refuses them as incomparable."""
        spec = load(tmp_path, kerns)
        assert values(resolve(spec, breaks(*whole_rows))) == whole
        narrow = spec_load.narrowed(spec, self.SMALL)
        assert values(resolve(narrow, breaks(*small_rows))) == small
        with pytest.raises(kern.KernError, match="exactly the same breaks") as caught:
            resolve(dataclasses.replace(narrow, narrowed=False), breaks(*small_rows))
        assert [code for code, _message in caught.value.issues] == ["E-KERN-INCOMPARABLE"]

    def test_records_a_ligature_inherits_resolve_by_their_keys_as_well(self, tmp_path):
        """·Day+Utter's full stance takes ·Utter's two records, and the small alphabet brings it only before a half ·Tea, where the two match the same breaks: the narrowed spec kerns the inherited pair as the whole alphabet does, and the same spec unmarked refuses the two as incomparable."""
        spec = load(
            tmp_path,
            {
                "qsUtter": [
                    {"right": {"family": "qsTea"}, "by": -1},
                    {"right": {"family": "qsTea", "stance": "half"}, "by": -2},
                ]
            },
        )
        whole_rows = breaks((LIGATURE_FULL, TEA_FULL), (LIGATURE_FULL, TEA_HALF))
        assert values(resolve(spec, whole_rows)) == {
            ("qsDay_qsUtter", "qsTea[full]"): -1,
            ("qsDay_qsUtter", "qsTea[half]"): -2,
        }
        narrow = spec_load.narrowed(spec, ["qsTea", "qsDay", "qsDay_qsUtter", "qsUtter"])
        small_rows = breaks((LIGATURE_FULL, TEA_HALF))
        resolution = resolve(narrow, small_rows)
        assert values(resolution) == {("qsDay_qsUtter", "qsTea"): -2}
        assert deciders(resolution)[("qsDay_qsUtter", "qsTea")] == [
            str(spec.runes["qsUtter"].kern.records[1].provenance) + kern.INHERITED_MARK
        ]
        with pytest.raises(kern.KernError, match="through ligature inheritance"):
            resolve(dataclasses.replace(narrow, narrowed=False), small_rows)

    def test_records_whose_keys_do_not_nest_are_ordered_by_the_narrowed_alphabets_breaks(self, tmp_path):
        """The small alphabet reaches the whole alphabet's breaks, so its own breaks nest the two records as the whole alphabet's do, and it kerns them alike."""
        spec = load(tmp_path, {"qsNo": [self.FLIPPED_BEFORE_TEA, self.BEFORE_HALF_TEA]})
        kerned = {("qsNo[loop]", "qsTea"): -2, ("qsNo[flipped]", "qsTea"): -1}
        assert values(resolve(spec, breaks(*self.WHOLE_FLIPPED_ROWS))) == kerned
        narrow = spec_load.narrowed(spec, self.SMALL)
        assert values(resolve(narrow, breaks(*self.WHOLE_FLIPPED_ROWS))) == kerned

    @pytest.mark.parametrize(
        ("listed", "by"),
        [((FLIPPED_BEFORE_TEA, BEFORE_HALF_TEA), -1), ((BEFORE_HALF_TEA, FLIPPED_BEFORE_TEA), -2)],
        ids=["the-whole-alphabets-pick-listed-first", "the-other-listed-first"],
    )
    def test_records_neither_the_keys_nor_the_narrowed_breaks_nest_take_the_record_listed_first(
        self, tmp_path, listed, by
    ):
        """The small alphabet never settles a loop ·No, so the two records match the same breaks there, and nothing the narrowed spec holds says which one the whole alphabet's breaks put inside the other: it reports no conflict and kerns with the record listed first, which is the whole alphabet's pick only when that one is listed first. The same spec unmarked refuses the two as incomparable."""
        spec = load(tmp_path, {"qsNo": list(listed)})
        assert values(resolve(spec, breaks(*self.WHOLE_FLIPPED_ROWS)))[("qsNo[flipped]", "qsTea")] == -1
        narrow = spec_load.narrowed(spec, self.SMALL)
        small_rows = breaks((NO_FLIPPED, TEA_HALF))
        assert values(resolve(narrow, small_rows)) == {("qsNo", "qsTea"): by}
        with pytest.raises(kern.KernError, match="exactly the same breaks"):
            resolve(dataclasses.replace(narrow, narrowed=False), small_rows)

    def test_records_whose_narrowed_breaks_stop_nesting_take_the_record_listed_first(self, tmp_path):
        """The small alphabet settles a half ·Tea exiting at the x-height after ·It, which the whole alphabet never does, so neither record's breaks lie inside the other's there. The narrowed spec reports no conflict and kerns with the record listed first, here the whole alphabet's pick; the same spec unmarked refuses the two as incomparable."""
        spec = load(tmp_path, self.HALF_OR_UNEXITED)
        assert values(resolve(spec, breaks(*self.WHOLE_HALF_ROWS))) == {
            ("qsIt", "qsTea[full]"): -1,
            ("qsIt", "qsTea[half]"): -2,
        }
        narrow = spec_load.narrowed(spec, self.SMALL)
        small_rows = breaks(*self.WHOLE_HALF_ROWS, (IT, self.TEA_HALF_EXITING))
        assert values(resolve(narrow, small_rows)) == {
            ("qsIt", "qsTea[full]"): -1,
            ("qsIt", "qsTea[half]"): -2,
        }
        with pytest.raises(kern.KernError, match="neither one's breaks lie inside the other's"):
            resolve(dataclasses.replace(narrow, narrowed=False), small_rows)

    def test_a_narrowed_alphabet_that_reaches_a_break_the_whole_one_never_does_can_order_records_the_keys_leave_unordered_the_other_way(
        self, tmp_path
    ):
        """The small alphabet settles a half ·Tea exiting at the x-height after ·It and never a full ·Tea, so over its breaks the second record's lie inside the first's, the reverse of the whole alphabet's order. Neither record's keys hold the other's, so nothing the narrowed spec holds tells it the whole alphabet's order: it kerns the half ·Tea that exits nowhere with the second record, as its own breaks order them, where the whole alphabet kerns it with the first."""
        spec = load(tmp_path, self.HALF_OR_UNEXITED)
        assert values(resolve(spec, breaks(*self.WHOLE_HALF_ROWS)))[("qsIt", "qsTea[half]")] == -2
        narrow = spec_load.narrowed(spec, self.SMALL)
        assert values(resolve(narrow, breaks((IT, TEA_HALF), (IT, self.TEA_HALF_EXITING)))) == {
            ("qsIt", "qsTea[half exit=none]"): -1,
            ("qsIt", "qsTea[half exit=x-height]"): -2,
        }


class TestLigatureInheritance:
    UTTER_KERN = [
        {"right": {"family": "qsIt"}, "by": -1},
        {"stance": "sole", "right": {"family": "qsNo"}, "by": -3},
        {"entry": "none", "right": {"family": "qsTea"}, "by": -2},
    ]

    def test_the_mapped_stance_takes_the_records_naming_its_source_stance_or_none(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": self.UTTER_KERN})
        assert dict(spec.runes["qsDay_qsUtter"].kern.inherits) == {"full": "sole"}
        rows = breaks(
            (UTTER, IT),
            (UTTER, NO_LOOP),
            (UTTER, TEA_FULL),
            (LIGATURE_FULL, IT),
            (LIGATURE_FULL, NO_LOOP),
            (LIGATURE_FULL, TEA_FULL),
        )
        resolution = resolve(spec, rows)
        assert values(resolution)[("qsDay_qsUtter", "qsIt")] == -1
        assert values(resolution)[("qsDay_qsUtter", "qsNo")] == -3
        assert deciders(resolution)[("qsDay_qsUtter", "qsIt")] == [
            str(spec.runes["qsUtter"].kern.records[0].provenance) + kern.INHERITED_MARK
        ]

    def test_entry_and_bitmap_records_stay_with_the_component(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": self.UTTER_KERN})
        resolution = resolve(
            spec, breaks((UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, TEA_FULL))
        )
        assert values(resolution)[("qsUtter", "qsTea")] == -2
        assert values(resolution)[("qsDay_qsUtter", "qsTea")] == 0

    def test_a_bitmap_record_of_the_component_decides_nothing_for_the_ligature(self, tmp_path):
        """A ligature takes an inherited record on its `right:` alone, so a record for one drawing of ·Utter would reach every ·Day+Utter if the ligature took it."""
        alphabet = _alphabet()
        alphabet["qsUtter"]["stances"]["sole"]["bitmaps"] = {"low": {"bitmap": ["## "] * 6}}
        records = [*self.UTTER_KERN, {"bitmap": "low", "right": {"family": ["qsTea", "qsIt"]}, "by": -4}]
        spec = load(tmp_path, {"qsUtter": records}, alphabet=alphabet)
        low = cell("qsUtter", "sole", "baseline", None, "en-bind-low")
        rows = breaks(
            (UTTER, NO_LOOP),
            (UTTER, TEA_FULL),
            (low, TEA_FULL),
            (LIGATURE_FULL, IT),
            (LIGATURE_FULL, TEA_FULL),
        )
        found = {member: pair.by for pair in resolve(spec, rows).pairs for member in pair.members}
        assert found[(low, TEA_FULL)] == -4
        assert found[(LIGATURE_FULL, IT)] == -1
        assert found[(LIGATURE_FULL, TEA_FULL)] == 0

    def test_an_opted_out_stance_inherits_nothing(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": self.UTTER_KERN})
        rows = breaks(
            (UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, IT), (LIGATURE_BARE, IT)
        )
        found = values(resolve(spec, rows))
        assert found[("qsDay_qsUtter[full]", "qsIt")] == -1
        assert found[("qsDay_qsUtter[bare]", "qsIt")] == 0

    def test_every_record_of_the_ligatures_own_block_outranks_every_inherited_one(self, tmp_path):
        spec = load(
            tmp_path,
            {
                "qsUtter": self.UTTER_KERN,
                "qsDay_qsUtter": [{"right": {"class": "can-enter-at-baseline"}, "by": 2}],
            },
        )
        rows = breaks(
            (UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, IT), (LIGATURE_FULL, NO_LOOP)
        )
        found = values(resolve(spec, rows))
        assert found[("qsDay_qsUtter", "qsIt")] == 2
        assert found[("qsDay_qsUtter", "qsNo")] == 2

    def test_a_component_record_reached_only_through_the_ligature_is_matched(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": [{"right": {"family": "qsIt"}, "by": -1}]})
        assert values(resolve(spec, breaks((LIGATURE_FULL, IT)))) == {("qsDay_qsUtter", "qsIt"): -1}

    def test_an_unmatched_component_record_names_the_ligature_stances_that_inherit_it(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": [{"right": {"family": "qsTea"}, "by": -1}]})
        (message,) = unmatched(spec, breaks((UTTER, IT), (LIGATURE_FULL, IT)))
        assert "qsDay_qsUtter.full" in message


class TestTheIsolatedOverlay:
    def test_two_letters_that_always_join_get_a_facing_pair_only_ss10_reaches(self, tmp_path):
        spec = load(tmp_path, {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}]})
        joined = (cell("qsIt", "sole", None, "baseline"), cell("qsTea", "full", "baseline"), "baseline")
        resolution = resolve(spec, {"default": [joined, (IT, NO_LOOP, "break")]}, ss10=True)
        (pair,) = [
            pair for pair in resolution.pairs if (pair.leading.name, pair.following.name) == ("qsIt", "qsTea")
        ]
        assert pair.configs == ("ss10",) and pair.by == -1 and pair.members == ((IT, TEA_FULL),)

    def test_an_ss10_pair_joins_the_facing_pair_its_source_cells_already_meet_in(self, tmp_path):
        spec = load(tmp_path)
        resolution = resolve(spec, breaks((IT, NO_LOOP)), ss10=True)
        (pair,) = [
            pair for pair in resolution.pairs if (pair.leading.name, pair.following.name) == ("qsIt", "qsNo")
        ]
        assert pair.configs == ("default", "ss10")

    def test_ss10_covers_every_ordered_pair_of_letters_and_no_ligature(self, tmp_path):
        spec = load(tmp_path)
        resolution = resolve(spec, {}, ss10=True)
        letters = [name for name, rune in spec.runes.items() if rune.codepoint is not None]
        reached = {(left.rune, right.rune) for pair in resolution.pairs for left, right in pair.members}
        assert reached == {(left, right) for left in letters for right in letters}

    def test_each_copy_takes_the_sides_of_the_cell_it_copies(self, tmp_path):
        spec = load(tmp_path)
        rows = breaks((NO_FLIPPED, IT), (NO_LOOP, IT))
        copies = {
            name: ss10_copy_name(name) for name, rune in spec.runes.items() if rune.codepoint is not None
        }
        realized = glyphs(spec, rows)
        resolution = kern.resolve(spec, tables(spec, rows), realized, copies)
        assert resolution.ss10_sources["qsNo.ss10"] == NO_LOOP
        leading, following = resolution.glyph_sides(realized)
        assert leading["qsNo.ss10"] == resolution.leading[NO_LOOP]
        assert following["qsNo.ss10"] == resolution.following[NO_LOOP]
        assert leading["qsNo.flipped"].name == "qsNo[flipped]"

    def test_a_record_whose_only_matches_are_ss10_pairs_is_not_unmatched(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsUtter"}, "by": -2}]})
        resolution = resolve(spec, breaks((NO_LOOP, IT)), ss10=True)
        assert values(resolution)[("qsNo", "qsUtter")] == -2


class TestTheCoverageTable:
    def test_rows_follow_code_point_order_with_the_ligature_after_its_lead(self, tmp_path):
        spec = load(tmp_path, {"qsUtter": [{"right": {"family": "qsIt"}, "by": -1}]})
        rows = breaks(
            (LIGATURE_FULL, IT), (cell("qsDay", "sole"), IT), (UTTER, IT), (NO_LOOP, TEA_FULL), (IT, NO_LOOP)
        )
        resolution = kern.run_stage(spec, tables(spec, rows), glyphs(spec, rows), tmp_path)
        lines = (tmp_path / kern.KERN_TSV).read_text().splitlines()
        assert lines[0] == kern.TSV_COMMENT
        assert lines[1].split("\t") == list(kern.TSV_COLUMNS)
        assert [line.split("\t")[0] for line in lines[2:]] == [
            "qsDay",
            "qsDay_qsUtter",
            "qsNo",
            "qsIt",
            "qsUtter",
        ]
        assert [line.split("\t")[0] for line in lines[2:]] == [pair.leading.rune for pair in resolution.pairs]
        inherited = next(line.split("\t") for line in lines[2:] if line.startswith("qsDay_qsUtter"))
        assert inherited[4] == "-1" and inherited[5].endswith("qsUtter.yaml:kern[0]" + kern.INHERITED_MARK)
        assert inherited[6] == "default" and inherited[7] == ""

    def test_the_rune_order_puts_each_ligature_after_its_lead(self, tmp_path):
        spec = load(tmp_path)
        ordered = sorted(spec.runes, key=lambda name: kern.rune_order_key(spec, name))
        assert ordered == ["qsTea", "qsDay", "qsDay_qsUtter", "qsNo", "qsIt", "qsUtter"]

    def test_an_unchanged_table_is_left_in_place(self, tmp_path):
        spec = load(tmp_path)
        rows = breaks((IT, NO_LOOP))
        kern.run_stage(spec, tables(spec, rows), glyphs(spec, rows), tmp_path)
        written = tmp_path / kern.KERN_TSV
        os.utime(written, ns=(1_000_000_000, 1_000_000_000))
        kern.run_stage(spec, tables(spec, rows), glyphs(spec, rows), tmp_path)
        assert written.stat().st_mtime_ns == 1_000_000_000

    def test_a_failing_stage_writes_no_table(self, tmp_path):
        spec = load(tmp_path, {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}]})
        rows = breaks((IT, NO_LOOP))
        with pytest.raises(kern.KernError):
            kern.run_stage(spec, tables(spec, rows), glyphs(spec, rows), tmp_path)
        assert not (tmp_path / kern.KERN_TSV).exists()


class TestKerningStaysOutOfTheKernel:
    def test_a_kern_block_leaves_the_spec_dump_byte_for_byte(self, tmp_path):
        bare = load(tmp_path)
        kerned = load(
            tmp_path,
            {
                "qsNo": [{"stance": "flipped", "right": {"family": "qsTea", "stance": "half"}, "by": -1}],
                "qsUtter": [{"right": {"family": "qsIt"}, "by": -1}],
            },
        )
        assert kerned.runes["qsNo"].kern.records and not bare.runes["qsNo"].kern.records
        assert kernel_io.spec_bytes(kerned) == kernel_io.spec_bytes(bare)

    def test_the_kern_records_reach_the_crate_in_the_kern_request_and_no_table_key(self, tmp_path):
        """The kern records reach the crate in the kern request (`kernel_io.kern_payload`), and nothing the table build is keyed on moves with them: the spec dump the reuse key hashes, the registry part of the structure stamp, or the stamp itself (`run_build.memo_structure_stamp`)."""
        from engine.pipeline import run_build

        bare = load(tmp_path)
        bare_payload = kernel_io.kern_payload(bare)
        bare_stamp = run_build.memo_structure_stamp(bare)
        kerned = load(tmp_path, {"qsUtter": [{"right": {"family": "qsIt"}, "by": -1}]})
        payload = kernel_io.kern_payload(kerned)
        assert payload != bare_payload and payload["runes"]["qsUtter"]["records"][0]["by"] == -1
        assert kernel_io.spec_bytes(kerned) == kernel_io.spec_bytes(bare)
        assert kernel_io.registry_payload(kerned.registry) == kernel_io.registry_payload(bare.registry)
        assert run_build.memo_structure_stamp(kerned) == bare_stamp

    def test_the_stage_writes_kern_tsv_alone_under_its_directory(self, tmp_path):
        """The crate's inputs go in on pipes (`kernel_exec.resolve_kern`), so the stage writes nothing under its directory but `kern.tsv`; a kern-only pass publishes every file it finds there (`run_build._publish_kern_only`)."""
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsTea"}, "by": -1}]})
        rows = breaks((NO_LOOP, TEA_FULL), (IT, TEA_FULL))
        out = tmp_path / "out"
        out.mkdir()
        kern.run_stage(spec, tables(spec, rows), glyphs(spec, rows), out, {"qsIt": "qsIt.ss10"})
        assert sorted(path.name for path in out.iterdir()) == [kern.KERN_TSV]

    def test_a_parsed_dump_carries_no_kern_records(self, tmp_path):
        kerned = load(tmp_path, {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}]})
        parsed = kernel_io.spec_of(kernel_io.spec_json(kerned))
        assert parsed.runes["qsIt"].kern.records == ()
        assert kernel_io.spec_json(parsed) == kernel_io.spec_json(kerned)


def zwnj_tables(
    spec: ResolvedSpec,
    rows: dict[str, list[tuple[CellId, CellId, str]]],
    before: dict[str, list[CellId]],
    after: dict[str, list[CellId]],
) -> dict[str, tuple[DecisionTable, JoinTable]]:
    """Each configuration's join table beside a decision table whose head lists `before` and `after` as the cells settled beside a ZWNJ."""
    joins = tables(spec, {config: rows.get(config, []) for config in {*rows, *before, *after}})
    return {
        config: (
            DecisionTable(
                config=config,
                zwnj_before=frozenset(cell_label(spec, one) for one in before.get(config, ())),
                zwnj_after=frozenset(cell_label(spec, one) for one in after.get(config, ())),
            ),
            table,
        )
        for config, table in joins.items()
    }


def realized(spec: ResolvedSpec, cells) -> dict:
    return {
        one: geometry.realize(spec, surface.resolve_cell(spec, one), name=cell_label(spec, one))
        for one in cells
    }


TEA_FULL_LOCKED = cell("qsTea", "full", None, None, "locked")


class TestTheZwnjPairs:
    def test_every_cell_before_a_zwnj_meets_every_cell_after_one(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsTea"}, "by": -1}]})
        rows = breaks((IT, TEA_FULL))
        built = zwnj_tables(spec, rows, {"default": [NO_LOOP, IT]}, {"default": [TEA_FULL_LOCKED]})
        resolution = kern.resolve(spec, built, realized(spec, {IT, TEA_FULL, NO_LOOP, TEA_FULL_LOCKED}))
        members = {member for pair in resolution.pairs for member in pair.members}
        assert {(NO_LOOP, TEA_FULL_LOCKED), (IT, TEA_FULL_LOCKED), (IT, TEA_FULL)} <= members
        assert values(resolution)[("qsNo", "qsTea")] == -1
        (pair,) = [pair for pair in resolution.pairs if pair.leading.rune == "qsNo"]
        assert pair.configs == ("default",) and pair.members == ((NO_LOOP, TEA_FULL_LOCKED),)

    def test_a_locked_follower_takes_the_side_of_its_twin(self, tmp_path):
        spec = load(tmp_path)
        built = zwnj_tables(spec, breaks((IT, TEA_FULL)), {"default": [IT]}, {"default": [TEA_FULL_LOCKED]})
        resolution = kern.resolve(spec, built, realized(spec, {IT, TEA_FULL, TEA_FULL_LOCKED}))
        assert resolution.following[TEA_FULL_LOCKED] == resolution.following[TEA_FULL]

    @pytest.mark.parametrize("empty", ["before", "after", "both"])
    def test_a_head_that_lists_no_cell_on_one_side_of_a_zwnj_is_refused_when_a_letter_can_settle_there(
        self, tmp_path, empty
    ):
        """A registry with the ZWNJ token and an alphabet with a letter settle a cell on each side of a ZWNJ, so an empty list means the crate missed them, and every pair across a ZWNJ would go unkerned."""
        spec = load(tmp_path, registry_text=REGISTRY_WITH_ZWNJ)
        assert "zwnj" in spec.registry.boundary_tokens
        assert any(rune.codepoint is not None for rune in spec.runes.values())
        rows = breaks((IT, TEA_FULL))
        before = {"default": [] if empty in ("before", "both") else [IT]}
        after = {"default": [] if empty in ("after", "both") else [TEA_FULL_LOCKED]}
        built = zwnj_tables(spec, rows, before, after)
        with pytest.raises(kern.KernInternalError, match="lists no cell"):
            kern.resolve(spec, built, realized(spec, {IT, TEA_FULL, TEA_FULL_LOCKED}))

    def test_an_empty_zwnj_list_stands_when_the_registry_has_no_zwnj_token(self, tmp_path):
        """The test registry has no ZWNJ token, so no letter can settle beside one, and a head with no ZWNJ cells adds no breaks and raises nothing."""
        spec = load(tmp_path)
        assert "zwnj" not in spec.registry.boundary_tokens
        rows = breaks((IT, TEA_FULL))
        built = zwnj_tables(spec, rows, {"default": []}, {"default": []})
        resolution = kern.resolve(spec, built, realized(spec, {IT, TEA_FULL}))
        assert {member for pair in resolution.pairs for member in pair.members} == {(IT, TEA_FULL)}

    def test_a_head_that_lists_no_zwnj_cells_is_refused(self, tmp_path):
        spec = load(tmp_path)
        rows = breaks((IT, TEA_FULL))
        built = {"default": (DecisionTable(config="default"), tables(spec, rows)["default"])}
        with pytest.raises(kern.KernInternalError, match="lists no ZWNJ cells"):
            kern.resolve(spec, built, glyphs(spec, rows))

    def test_a_cell_beside_a_zwnj_with_a_live_side_facing_it_is_refused(self, tmp_path):
        spec = load(tmp_path)
        exiting = cell("qsIt", "sole", None, "baseline")
        built = zwnj_tables(spec, breaks((IT, TEA_FULL)), {"default": [exiting]}, {"default": [TEA_FULL]})
        with pytest.raises(kern.KernInternalError, match="live exit"):
            kern.resolve(spec, built, realized(spec, {IT, TEA_FULL, exiting}))

    def test_member_values_hold_each_kerned_break(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsTea"}, "by": -1}]})
        built = zwnj_tables(
            spec, breaks((IT, TEA_FULL)), {"default": [NO_LOOP]}, {"default": [TEA_FULL_LOCKED]}
        )
        resolution = kern.resolve(spec, built, realized(spec, {IT, TEA_FULL, NO_LOOP, TEA_FULL_LOCKED}))
        assert resolution.member_values() == {(NO_LOOP, TEA_FULL_LOCKED): -1}


def kerning_of(
    resolution: kern.KernResolution, cells, directory: Path, between: str = ""
) -> dict[tuple[str, str], int]:
    """What the kern lookup the build crate writes for `resolution` adds to the first of two glyphs, in font units, for each ordered pair it moves, over every glyph the resolution puts on a side and the settled cells `cells`, with the text `between` between the two. The font is one of those glyphs alone, with the features a kern request splices a lookup into, and each glyph is typed by a code point of its own."""
    from fontTools.ttLib import TTFont

    from engine.test_shaper import Shaper

    leading, following = resolution.glyph_sides(cells)
    records = {name: GlyphRecord(name=name, bitmap=("#",)) for name in (*leading, *following)}
    records |= {record.name: record for record in cells.values()}
    first = min(records)
    bare = compile_exec.build_font(
        records,
        f"feature kern {{\n    pos space space -10;\n}} kern;\nfeature curs {{\n    pos cursive {first} <anchor NULL> <anchor 0 0>;\n}} curs;\n",
        directory / "bare.otf",
    )
    build_exec.ensure_built()
    path = directory / "kerned.otf"
    path.write_bytes(compile_exec.with_kern(bare.read_bytes(), kern.lookup_document(resolution, cells)))
    font = TTFont(str(path))
    typed = {name: chr(0xE000 + at) for at, name in enumerate(sorted(records))}
    for subtable in font["cmap"].tables:
        if subtable.isUnicode():
            subtable.cmap |= {ord(character): name for name, character in typed.items()}
    font.save(str(path))
    shaper = Shaper(path)
    moved = {}
    for left, right in itertools.product(typed, repeat=2):
        text = typed[left] + between + typed[right]
        kerned, plain = (shaper.shape(text, frozenset(), kern=on)[0]["x_advance"] for on in (True, False))
        if kerned != plain:
            moved[(left, right)] = kerned - plain
    return moved


class TestTheKernLookup:
    """The kern lookup the build crate plans and writes from this module's resolution (`kern.lookup_document`), and the check the review server makes of it in its own process (`KernResolution.check_joins`), whose words are the crate's."""

    def _resolution(self, tmp_path, kerns):
        spec = load(tmp_path, kerns)
        rows = breaks((NO_LOOP, IT), (NO_FLIPPED, IT), (NO_LOOP, TEA_FULL), (IT, TEA_FULL), (IT, NO_LOOP))
        cells = realized(spec, {IT, NO_LOOP, NO_FLIPPED, TEA_FULL})
        return kern.resolve(spec, tables(spec, rows), cells), cells

    @pytest.mark.parametrize("between", ["", "\u200c"])
    def test_it_moves_every_member_pair_by_its_value_adjacent_and_across_a_zwnj(self, tmp_path, between):
        resolution, cells = self._resolution(
            tmp_path,
            {
                "qsNo": [{"right": {"family": "qsIt"}, "by": -1}],
                "qsIt": [{"right": {"family": "qsTea"}, "by": 2}],
            },
        )
        members = {
            (cells[left].name, cells[right].name): value * 50
            for (left, right), value in resolution.member_values().items()
        }
        assert set(members.values()) == {-50, 100}
        assert {left for left, right in members if right == cells[IT].name} == {
            cells[NO_LOOP].name,
            cells[NO_FLIPPED].name,
        }
        assert kerning_of(resolution, cells, tmp_path, between) == members

    def test_with_no_kerned_pair_it_moves_nothing(self, tmp_path):
        resolution, cells = self._resolution(tmp_path, {})
        assert resolution.pairs and kern.lookup_document(resolution, cells)["classes"]["values"] == []
        assert kerning_of(resolution, cells, tmp_path) == {}

    @pytest.mark.parametrize(
        "anchored, anchor, message",
        [
            (IT, {"entry": (0, 5)}, "carries a cursive entry anchor at (0, 5) but follows a kerned break"),
            (IT, {"entry_curs_only": (0, 0)}, "or give the stance's entry row `selectable: true`"),
            (NO_LOOP, {"exit": (3, 0)}, "exits at (3, 0) but a kern record adjusts it"),
        ],
    )
    def test_the_crate_and_the_check_refuse_a_lookup_that_could_move_a_join_in_the_same_words(
        self, tmp_path, anchored, anchor, message
    ):
        resolution, cells = self._resolution(tmp_path, {"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
        resolution.check_joins(cells)
        cells = {**cells, anchored: dataclasses.replace(cells[anchored], **anchor)}
        with pytest.raises(kern.KernPlanError) as held:
            resolution.check_joins(cells)
        assert message in str(held.value)
        with pytest.raises(compile_exec.FontCompileError) as refused:
            kerning_of(resolution, cells, tmp_path)
        assert str(refused.value) == str(held.value)

    def test_an_anchor_on_a_side_no_value_moves_is_let_be(self, tmp_path):
        """·Tea follows breaks whose value is 0 alone, and ·No leads one with a value, so only an exit on ·No or an entry on ·It could meet the lookup."""
        resolution, cells = self._resolution(tmp_path, {"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
        cells[TEA_FULL] = dataclasses.replace(cells[TEA_FULL], entry=(0, 0), exit=(3, 0))
        cells[NO_LOOP] = dataclasses.replace(cells[NO_LOOP], entry=(0, 0))
        resolution.check_joins(cells)
        assert set(kerning_of(resolution, cells, tmp_path).values()) == {-50}


def _facing_value(path, left: str, right: str) -> int | None:
    """The kern `kern-classes.json` at `path` gives `left` before `right` in font units, as the sweep's facts read it (`read_kern_classes` in engine/build-rs/src/sweep_facts.rs): the value of the facing pair of `left`'s leading side and `right`'s following side, or None when either glyph has no side on that face or the two sides never face."""
    document = json.loads(path.read_text())
    lead, follow = document["leading"].get(left), document["following"].get(right)
    values = {(leading, following): by * geometry.PIXEL for leading, following, by in document["values"]}
    return None if lead is None or follow is None else values.get((lead, follow))


class TestTheClassesDocument:
    def test_the_document_names_every_glyph_s_sides_and_each_kerned_pair(self, tmp_path):
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
        rows = breaks((NO_LOOP, IT), (IT, NO_LOOP))
        cells = realized(spec, {IT, NO_LOOP})
        resolution = kern.resolve(spec, tables(spec, rows), cells)
        kern.write_classes(resolution, cells, tmp_path)
        document = json.loads((tmp_path / kern.KERN_CLASSES_JSON).read_text())
        assert document["format"] == kern.KERN_CLASSES_FORMAT
        assert document["leading"] == {"qsIt.sole": "qsIt", "qsNo.loop": "qsNo"}
        assert document["values"] == [["qsNo", "qsIt", -1], ["qsIt", "qsNo", 0]]
        path = tmp_path / kern.KERN_CLASSES_JSON
        assert _facing_value(path, "qsNo.loop", "qsIt.sole") == -50
        assert _facing_value(path, "qsIt.sole", "qsNo.loop") == 0
        assert _facing_value(path, "qsIt.sole", "qsTea.full") is None

    def test_a_break_missing_from_the_stage_s_list_leaves_two_sides_that_never_face(self, tmp_path):
        """The stage is handed `·No ·It` and `·It ·No` but not `·It ·It`, so ·It has a leading side and a following side, each from another break, and the two never face: the assignment gives the pair no value, so HarfBuzz shaping `·It ·It` reaches a break the conformance sweep reports as `kern-side` (`engine/sweep-rs/src/sweep.rs`'s `check_break_advances`) instead of reading it as an unkerned facing pair, while `·It ·No` is a facing pair with no kern."""
        spec = load(tmp_path, {"qsNo": [{"right": {"family": "qsIt"}, "by": -1}]})
        rows = breaks((NO_LOOP, IT), (IT, NO_LOOP))
        cells = realized(spec, {IT, NO_LOOP})
        kern.write_classes(kern.resolve(spec, tables(spec, rows), cells), cells, tmp_path)
        path = tmp_path / kern.KERN_CLASSES_JSON
        document = json.loads(path.read_text())
        assert "qsIt.sole" in document["leading"] and "qsIt.sole" in document["following"]
        assert _facing_value(path, "qsIt.sole", "qsIt.sole") is None
        assert _facing_value(path, "qsIt.sole", "qsNo.loop") == 0


class TestTheCrateResolution:
    """How `kern.resolve` decodes the crate's `resolve-kern` answer (`kernel_exec.resolve_kern`) into a `KernResolution`; every test above holds what the crate resolves, and these hold the decoding itself."""

    def test_each_side_is_one_object_and_each_decider_is_the_spec_s_record(self, tmp_path):
        spec = load(tmp_path, {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}]})
        entered = cell("qsIt", "sole", "baseline")
        rows = breaks((IT, TEA_FULL), (entered, TEA_FULL))
        resolution = kern.resolve(spec, tables(spec, rows), glyphs(spec, rows))
        (pair,) = resolution.pairs
        assert pair.leading is resolution.leading[IT] is resolution.leading[entered]
        assert pair.following is resolution.following[TEA_FULL]
        (decider,) = pair.deciders
        assert decider.record is spec.runes["qsIt"].kern.records[0] and not decider.inherited
        assert pair.configs == ("default",) and pair.members == ((IT, TEA_FULL), (entered, TEA_FULL))

    def test_the_crate_s_errors_are_raised_in_resolve_s_order(self, tmp_path, monkeypatch):
        """An internal error comes first, then configurations the crate names otherwise than the stage, then the authoring errors: the configurations are the break collection's, which comes before any record is matched."""
        spec = load(tmp_path)
        rows = breaks((IT, TEA_FULL))
        issues = (("E-KERN-UNMATCHED", "x"),)

        def answering(answer: kernel_exec.ResolvedKern) -> kern.KernResolution:
            monkeypatch.setattr(kernel_exec, "resolve_kern", lambda *_args, **_kwargs: answer)
            return kern.resolve(spec, tables(spec, rows), glyphs(spec, rows))

        with pytest.raises(kern.KernInternalError, match="^a broken row$"):
            answering(kernel_exec.ResolvedKern(internal="a broken row"))
        with pytest.raises(
            kern.KernInternalError,
            match="names the configurations default where the stage names default, ss10",
        ):
            answering(
                kernel_exec.ResolvedKern(breaks=kernel_exec.KernBreaks(configs=("default",)), issues=issues)
            )
        with pytest.raises(kern.KernError) as caught:
            answering(
                kernel_exec.ResolvedKern(
                    breaks=kernel_exec.KernBreaks(configs=("default", "ss10")), issues=issues
                )
            )
        assert caught.value.issues == issues


def with_records(spec: ResolvedSpec, rune: str, records: tuple[KernRecord, ...]) -> ResolvedSpec:
    """The spec with `rune`'s kern records replaced by `records`, built by hand as engine/test_mini_fonts.py builds its records, with no provenance."""
    block = KernBlock(records=records, inherits=spec.runes[rune].kern.inherits)
    return dataclasses.replace(
        spec, runes={**spec.runes, rune: dataclasses.replace(spec.runes[rune], kern=block)}
    )


class TestRecordsBuiltByHand:
    """Records built by hand with no provenance (`with_records`), which reach orderings no loaded alphabet above reaches."""

    def test_value_equal_records_are_one_record(self, tmp_path):
        """Two records built equal in every field are one record (`kern_records::Records`): listed twice, a deciding record is named twice in an `E-KERN-NARROWER` message, and an unmatched one is reported once."""
        spec = load(tmp_path)
        entered = KernRecord(rune="qsIt", right=KernFollower(family=("qsTea",)), by=-1, entry="baseline")
        rows = breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL))
        with pytest.raises(kern.KernError) as caught:
            resolve(with_records(spec, "qsIt", (entered, entered)), rows)
        ((code, message),) = caught.value.issues
        assert (
            code == "E-KERN-NARROWER"
            and "qsIt.sole.en-y0 | qsTea.full (default) = -1 by None, None)" in message
        )
        day = KernRecord(rune="qsIt", right=KernFollower(family=("qsDay",)), by=-2)
        with pytest.raises(kern.KernError) as caught:
            resolve(with_records(spec, "qsIt", (entered, day, entered, day)), rows)
        assert caught.value.issues == (
            (
                "E-KERN-UNMATCHED",
                "None {right: {family: qsDay}, by: -2} matches no break in any configuration: every pair it names joins, or the two never meet; remove it or correct what it names",
            ),
        )

    def test_deciders_sort_by_their_text(self, tmp_path):
        """A facing pair's deciders sort by their text, so `kern[10]` comes before `kern[2]`."""
        records = tuple(
            KernRecord(
                rune="qsIt",
                right=KernFollower(family=("qsTea",)),
                by=-1,
                provenance=Provenance("runes/qsIt.yaml", f"kern[{index}]"),
            )
            for index in range(11)
        )
        spec = with_records(load(tmp_path), "qsIt", records)
        (pair,) = resolve(spec, breaks((IT, TEA_FULL))).pairs
        assert [str(decider).rsplit(":", 1)[1] for decider in pair.deciders] == [
            "kern[0]",
            "kern[10]",
            *(f"kern[{index}]" for index in range(1, 10)),
        ]

    def test_two_deciders_whose_text_is_equal_come_in_record_order(self, tmp_path):
        """Two records with no provenance both write `None`, so their texts tie, and the two deciders come in the order the block lists the records."""
        records = (
            KernRecord(rune="qsIt", right=KernFollower(family=("qsTea", "qsNo")), by=-1),
            KernRecord(rune="qsIt", right=KernFollower(family=("qsTea",)), by=-1),
        )
        spec = with_records(load(tmp_path), "qsIt", records)
        (pair,) = resolve(spec, breaks((IT, TEA_FULL))).pairs
        assert [str(decider) for decider in pair.deciders] == ["None", "None"]
        assert [decider.record for decider in pair.deciders] == list(records)
