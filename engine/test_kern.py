"""Tests of the kern stage through `ams kern-check` (`engine/build-blood/kern_check.blood`): each test writes a checkout of the small alphabet of `engine/fixtures/kern_tree.py` with the kern records it names, and a table of the break and join rows it names, and reads the values, the deciders or the refusal that the command answers for the checkout's rune files. A test without the isolated overlay writes a registry that declares no `ss10`, so no ss10 configuration or ss10 break is reached, and `--runes` narrows the alphabet as `ams build --runes` does. The stage's sides, breaks, configurations and ss10 copies, `kern.tsv` and the classes document are `engine/build-blood/kern_stage_tests.blood`'s to test, over a checkout of the same alphabet, and what the kern lookup moves is `engine/build-blood/kern_compile_tests.blood`'s.

`load`, `tables`, `values`, `realized` and `kerning_of` are what other modules' kern tests take from this one: they load the alphabet through the Python loader and hand the stage tables built in the test, the glyphs realized from those cells as `drawn_glyphs.mint_cell_glyphs` realizes them, named by their cell labels.
"""

from __future__ import annotations

import dataclasses
import itertools
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from engine.fixtures import compile_runs, drawn_glyphs, kern_tree
from engine.pipeline import compile_exec, kern, spec_load
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.pipeline.labels import features_for_config
from engine.fixtures.settlement import cell_label
from engine.pipeline.table import (
    BESIDE_KEYS,
    TABLE,
    Combinations,
    DecisionTable,
    JoinRow,
    JoinTable,
    join_tsv,
)
from engine.tools import ams_program
from engine.fixtures.kern_tree import (
    IT,
    LIGATURE_BARE,
    LIGATURE_FULL,
    NO_FLIPPED,
    NO_LOOP,
    REGISTRY,
    REGISTRY_WITH_ZWNJ,
    REGISTRY_WITHOUT_OVERLAY,
    TEA_FULL,
    TEA_FULL_LOCKED,
    TEA_HALF,
    UTTER,
    cell,
    roomy_alphabet,
)
from engine.fixtures.kern_tree import alphabet as _alphabet

Rows = dict[str, list[tuple[CellId, CellId, str]]]

INHERITED_MARK = " (inherited)"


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


def tables(
    spec: ResolvedSpec,
    rows: dict[str, list[tuple[CellId, CellId, str]]],
    beside: dict[str, dict[str, list[CellId]]] | None = None,
) -> tuple[DecisionTable, JoinTable]:
    """The table `every-set` the stage reads, built from each configuration's join rows in `rows` and each configuration's cells beside a boundary in `beside`, by head key (`table.BESIDE_KEYS`): its sets are those the configurations name, in the order first named, each join row and each listed cell is reached under the combinations of the configurations that list it, and a key no configuration lists is empty."""
    named = [*rows, *(config for config in beside or {} if config not in rows)]
    sets = tuple(dict.fromkeys(name for config in named for name in sorted(features_for_config(config))))
    combinations = Combinations(sets)
    under: dict[tuple[str, str, str], int] = {}
    for config, config_rows in rows.items():
        for left, right, junction in config_rows:
            key = (cell_label(spec, left), cell_label(spec, right), junction)
            under[key] = under.get(key, 0) | 1 << combinations.number(config)
    listed: dict[str, dict[str, int]] = {key: {} for key in BESIDE_KEYS}
    for config, keyed in (beside or {}).items():
        for key, cells in keyed.items():
            for one in cells:
                label = cell_label(spec, one)
                listed[key][label] = listed[key].get(label, 0) | 1 << combinations.number(config)
    masks = {key: tuple(mask for _label, mask in sorted(found.items())) for key, found in listed.items()}
    decision = dataclasses.replace(
        DecisionTable(config=TABLE, combinations=Combinations(sets, masks)),
        **{key: frozenset(found) for key, found in listed.items()},
    )
    joins = JoinTable(TABLE, sets, tuple(JoinRow(*key, 0, mask) for key, mask in under.items()))
    return decision, joins


def realized(spec: ResolvedSpec, cells) -> dict:
    return drawn_glyphs.realized(spec, cells)


def kerning_of(
    resolution: kern.KernResolution, cells, directory: Path, between: str = ""
) -> dict[tuple[str, str], int]:
    """What the kern lookup the font builder writes for `resolution` adds to the first of two glyphs, in font units, for each ordered pair it moves, over every glyph the resolution puts on a side and the settled cells `cells`, with the text `between` between the two. The font is one of those glyphs alone, with the features a kern request splices a lookup into, and each glyph is typed by a code point of its own."""
    from fontTools.ttLib import TTFont

    from engine.test_shaper import Shaper

    leading, following = resolution.glyph_sides(cells)
    records = {name: GlyphRecord(name=name, bitmap=("#",)) for name in (*leading, *following)}
    records |= {record.name: record for record in cells.values()}
    first = min(records)
    bare = compile_runs.build_font(
        records,
        [
            {"feature": "kern", "statements": [{"pos": ["space", "space"], "value": [0, 0, -10, 0]}]},
            {"feature": "curs", "statements": [{"cursive": first, "entry": None, "exit": [0, 0]}]},
        ],
        directory / "bare.otf",
    )
    path = directory / "kerned.otf"
    ams_program.ensure_built()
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


def breaks(*pairs: tuple[CellId, CellId], config: str = "default") -> Rows:
    return {config: [(left, right, "break") for left, right in pairs]}


class KernError(Exception):
    """The kern stage's authoring errors over the rune files, each `(code, message)` in `issues`, in the order the command answers them."""

    def __init__(self, issues: list[list[str]]):
        self.issues = tuple((code, message) for code, message in issues)
        super().__init__("\n".join(message for _code, message in self.issues))


class KernInternalError(AssertionError):
    """A broken invariant of the kern stage, or a table cell the rune files cannot draw."""


@dataclass(frozen=True)
class SpecIssue:
    path: str
    message: str


class SpecError(Exception):
    """The loader's refusal of the rune files: each issue by the path and the message the command answers it with, `<file>:<line> at <path>: <message>`."""

    def __init__(self, refusal: dict[str, Any]):
        self.issues = tuple(
            SpecIssue(*text.split(" at ", 1)[1].split(": ", 1)) for _code, text in refusal["issues"]
        )
        super().__init__(refusal["message"])


@dataclass(frozen=True)
class Side:
    name: str


@dataclass(frozen=True)
class Pair:
    """A facing pair of the command's answer: its sides, its value and its deciders, each `<file>:<path>` with `INHERITED_MARK` after one that a ligature inherits."""

    leading: Side
    following: Side
    by: int
    deciders: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    pairs: tuple[Pair, ...]
    # The answer's `spec`: the store's runes, and the order key of every family of the registry.
    spec: dict[str, Any]


@dataclass(frozen=True)
class Tree:
    """A checkout at `root`, and the runes `--runes` narrows its alphabet to, or None for the whole store."""

    root: Path
    narrowed_to: tuple[str, ...] | None = None


def checkout(
    tmp_path: Path,
    kerns: dict[str, list[dict]] | None = None,
    registry_text: str = REGISTRY_WITHOUT_OVERLAY,
) -> Tree:
    """Write a checkout of the test alphabet under `tmp_path`, each named rune's `kern:` block set to the records `kerns` gives it, over `registry_text` (the test registry without the isolated overlay by default), with no table yet."""
    root = tmp_path / "checkout"
    kern_tree.rune_files(root / "glyph_data" / "runes", kerns)
    (root / "glyph_data" / "script.yaml").write_text(registry_text)
    (root / "engine").mkdir()
    (root / "engine" / "schema").symlink_to(spec_load.DEFAULT_SCHEMA_DIR, target_is_directory=True)
    (root / "engine" / "ligature-omissions.yaml").write_text("[]\n")
    return Tree(root)


def narrowed(tree: Tree, names: Iterable[str]) -> Tree:
    """The tree with its alphabet narrowed to `names`, as `ams build --runes` narrows one."""
    return dataclasses.replace(tree, narrowed_to=tuple(names))


def resolve(
    tree: Tree,
    rows: Rows,
    beside: dict[str, dict[str, list[CellId]]] | None = None,
    joins: list[tuple[str, str, str]] | None = None,
) -> Resolution:
    """What `ams kern-check` answers for the rune files of `tree` over a table of `rows`, each configuration's join rows, and `beside`, each configuration's cells beside a boundary by head key, with the rows of `joins`, each `(left, right, junction)` by label, in the join table in place of those of `rows` where it is given. A refusal is raised as `SpecError`, `KernError` or `KernInternalError`."""
    spec = kern_tree.tree_spec(tree.root) if rows or beside else cast(ResolvedSpec, None)
    joined = (
        kern_tree.join_table(spec, rows, beside)
        if joins is None
        else join_tsv(JoinTable(TABLE, (), tuple(JoinRow(*row, 0, 1) for row in joins)))
    )
    kern_tree.write_table(tree.root / kern_tree.BUILD, kern_tree.table_line(spec, rows, beside), joined)
    flags = () if tree.narrowed_to is None else (f"--runes={','.join(tree.narrowed_to)}",)
    code, answer, told = kern_tree.kern_check(tree.root, kern_tree.request(), *flags)
    assert code == 0 and answer is not None, told
    base = answer["base"]
    assert base is not None, answer["tables"]
    refusal = base["refusal"]
    if refusal is not None:
        if refusal["stage"] == "spec":
            raise SpecError(refusal)
        if refusal["stage"] == "kern":
            raise KernError(refusal["issues"])
        raise KernInternalError(refusal["message"])
    records = base["records"]
    pairs = tuple(
        Pair(
            Side(lead),
            Side(follow),
            by,
            tuple(
                f"{records[at]['file']}:{records[at]['path']}{INHERITED_MARK if inherited else ''}"
                for at, inherited in deciders
            ),
        )
        for lead, follow, by, deciders in base["pairs"]
    )
    return Resolution(pairs, base["spec"])


def values(resolution: kern.KernResolution | Resolution) -> dict[tuple[str, str], int]:
    return {(pair.leading.name, pair.following.name): pair.by for pair in resolution.pairs}


def deciders(resolution: kern.KernResolution | Resolution) -> dict[tuple[str, str], list[str]]:
    return {
        (pair.leading.name, pair.following.name): [str(decider) for decider in pair.deciders]
        for pair in resolution.pairs
    }


def unmatched(tree: Tree, rows: Rows) -> list[str]:
    with pytest.raises(KernError) as caught:
        resolve(tree, rows)
    return [message for code, message in caught.value.issues if code == "E-KERN-UNMATCHED"]


KERN_STAGE = ams_program.REPO_ROOT / "engine" / "build-blood" / "fixtures" / "kern-stage"


def test_the_blood_kern_stage_fixture_is_this_alphabet_over_the_registry_without_the_overlay(tmp_path):
    """`kern_stage_tests.blood` tests the stage over `fixtures/kern-stage/`, so its files are the ones `checkout` writes by default."""
    tree = checkout(tmp_path)
    written = sorted(
        path.relative_to(tree.root) for path in tree.root.rglob("*.yaml") if "schema" not in path.parts
    )
    assert written == sorted(path.relative_to(KERN_STAGE) for path in KERN_STAGE.rglob("*") if path.is_file())
    for path in written:
        assert (KERN_STAGE / path).read_bytes() == (tree.root / path).read_bytes(), path


class TestTheBreakInvariant:
    def test_a_break_row_whose_left_cell_has_a_live_exit_is_refused(self, tmp_path):
        tree = checkout(tmp_path)
        with pytest.raises(KernInternalError, match="qsIt.sole.ex-y0"):
            resolve(tree, breaks((cell("qsIt", "sole", None, "baseline"), TEA_FULL)))

    def test_a_join_row_with_a_declined_facing_side_is_refused(self, tmp_path):
        tree = checkout(tmp_path)
        with pytest.raises(KernInternalError, match="exactly when"):
            resolve(tree, {"default": [(cell("qsIt", "sole", None, "baseline"), TEA_FULL, "baseline")]})

    def test_a_join_row_naming_no_minted_cell_is_refused(self, tmp_path):
        tree = checkout(tmp_path)
        with pytest.raises(KernInternalError, match="qsTea.nope"):
            resolve(tree, breaks((IT, TEA_FULL)), joins=[("qsIt.sole", "qsTea.nope", "break")])


class TestPrecedence:
    def test_the_narrower_record_decides_and_a_zero_cancels_the_broader_one(self, tmp_path):
        tree = checkout(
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
            tree, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, TEA_HALF))
        )
        assert values(resolution) == {
            ("qsNo[loop]", "qsTea[full]"): -2,
            ("qsNo[flipped]", "qsTea[full]"): 0,
            ("qsNo[flipped]", "qsTea[half]"): -1,
        }
        assert deciders(resolution)[("qsNo[flipped]", "qsTea[full]")][0].endswith("qsNo.yaml:kern[1]")

    def test_overlapping_records_that_do_not_nest_and_disagree_are_incomparable(self, tmp_path):
        tree = checkout(
            tmp_path,
            {
                "qsNo": [
                    {"stance": "flipped", "right": {"family": ["qsTea", "qsIt"]}, "by": -1},
                    {"right": {"family": "qsTea"}, "by": -2},
                ]
            },
        )
        with pytest.raises(KernError) as caught:
            resolve(tree, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, IT)))
        (issue,) = caught.value.issues
        assert issue[0] == "E-KERN-INCOMPARABLE"
        assert "kern[0]" in issue[1] and "kern[1]" in issue[1] and "qsNo.flipped | qsTea.full" in issue[1]

    def test_records_with_the_same_match_set_and_different_values_are_incomparable(self, tmp_path):
        tree = checkout(
            tmp_path,
            {
                "qsIt": [
                    {"right": {"family": "qsTea"}, "by": -1},
                    {"right": {"family": "qsTea", "class": "can-enter-at-baseline"}, "by": -2},
                ]
            },
        )
        with pytest.raises(KernError, match="exactly the same breaks"):
            resolve(tree, breaks((IT, TEA_FULL)))

    def test_overlapping_records_that_agree_never_conflict(self, tmp_path):
        tree = checkout(
            tmp_path,
            {
                "qsNo": [
                    {"stance": "flipped", "right": {"family": ["qsTea", "qsIt"]}, "by": -1},
                    {"right": {"family": "qsTea"}, "by": -1},
                ]
            },
        )
        resolution = resolve(tree, breaks((NO_LOOP, TEA_FULL), (NO_FLIPPED, TEA_FULL), (NO_FLIPPED, IT)))
        assert set(values(resolution).values()) == {-1}
        assert len(deciders(resolution)[("qsNo[flipped]", "qsTea")]) == 2

    def test_deciders_sort_by_their_text(self, tmp_path):
        """A facing pair's deciders sort by their text, so `kern[10]` comes before `kern[2]`: eleven records of one value, each naming ·Tea among other families, decide the one break."""
        others = ("qsDay", "qsNo", "qsIt", "qsUtter")
        families = [
            ["qsTea", *more]
            for count in range(len(others) + 1)
            for more in itertools.combinations(others, count)
        ][:11]
        tree = checkout(tmp_path, {"qsIt": [{"right": {"family": family}, "by": -1} for family in families]})
        (pair,) = resolve(tree, breaks((IT, TEA_FULL))).pairs
        assert [str(decider).rsplit(":", 1)[1] for decider in pair.deciders] == [
            "kern[0]",
            "kern[10]",
            *(f"kern[{index}]" for index in range(1, 10)),
        ]

    def test_an_except_entry_carves_its_followers_out(self, tmp_path):
        tree = checkout(
            tmp_path,
            {"qsIt": [{"right": {"family": "qsTea", "except": [{"stance": "half"}]}, "by": -1}]},
        )
        resolution = resolve(tree, breaks((IT, TEA_FULL), (IT, TEA_HALF)))
        assert values(resolution) == {("qsIt", "qsTea[full]"): -1, ("qsIt", "qsTea[half]"): 0}

    def test_a_record_narrower_than_a_side_is_refused(self, tmp_path):
        tree = checkout(tmp_path, {"qsIt": [{"entry": "baseline", "right": {"family": "qsTea"}, "by": -1}]})
        with pytest.raises(KernError, match="never narrower") as caught:
            resolve(tree, breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL)))
        assert [code for code, _message in caught.value.issues] == ["E-KERN-NARROWER"]


class TestUnmatched:
    def test_a_record_whose_only_pairs_join_is_unmatched(self, tmp_path):
        tree = checkout(
            tmp_path,
            {"qsIt": [{"right": {"family": "qsTea"}, "by": -1}, {"right": {"family": "qsNo"}, "by": -1}]},
        )
        joined = (cell("qsIt", "sole", None, "baseline"), cell("qsTea", "full", "baseline"), "baseline")
        (message,) = unmatched(tree, {"default": [joined, (IT, NO_LOOP, "break")]})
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
        tree = narrowed(checkout(tmp_path, self.STALE_ON_A_SMALL_ALPHABET), ["qsIt", "qsNo", "qsTea"])
        resolution = resolve(tree, breaks(*self.SMALL_ALPHABET_BREAKS))
        assert sorted(resolution.spec["runes"]) == ["qsIt", "qsNo", "qsTea"]
        assert values(resolution) == {
            ("qsIt", "qsNo"): 0,
            ("qsNo", "qsTea"): 0,
        }

    def test_the_whole_alphabet_reports_the_same_records_unmatched(self, tmp_path):
        tree = checkout(tmp_path, self.STALE_ON_A_SMALL_ALPHABET)
        messages = unmatched(tree, breaks(*self.SMALL_ALPHABET_BREAKS))
        assert len(messages) == 2
        assert any("qsIt.yaml:kern[0]" in message for message in messages)
        assert any(
            "qsNo.yaml:kern[0] {stance: flipped, right: {family: qsTea, stance: half, exit: x-height}, by: -2}"
            in message
            for message in messages
        )

    def test_a_narrowed_alphabet_leaves_incomparable_records_to_the_whole_alphabets_build(self, tmp_path):
        """The first two records overlap at `·It | ·Tea` and neither nests in the other, by their keys or by the breaks; the third names ·Tea, which the narrowed alphabet keeps, and matches no break. The narrowed store reports none of them and kerns the overlap with the record listed first, and the whole store over the same breaks reports the two incomparable records and the unmatched one."""
        tree = checkout(
            tmp_path,
            {
                "qsIt": [
                    {"right": {"family": ["qsTea", "qsNo"]}, "by": -1},
                    {"right": {"family": ["qsTea", "qsIt"]}, "by": -2},
                    {"right": {"family": "qsTea", "stance": "half"}, "by": -1},
                ]
            },
        )
        rows = breaks((IT, TEA_FULL), (IT, NO_LOOP), (IT, IT))
        assert values(resolve(narrowed(tree, ["qsIt", "qsNo", "qsTea"]), rows)) == {
            ("qsIt", "qsTea"): -1,
            ("qsIt", "qsNo"): -1,
            ("qsIt", "qsIt"): -2,
        }
        with pytest.raises(KernError) as caught:
            resolve(tree, rows)
        assert [code for code, _message in caught.value.issues] == ["E-KERN-INCOMPARABLE", "E-KERN-UNMATCHED"]
        assert "qsIt.yaml:kern[2]" in caught.value.issues[1][1]

    # No stance of the alphabet enters at the x-height, so this class of the registry has no member.
    REGISTRY_WITH_AN_EMPTY_CLASS = REGISTRY_WITHOUT_OVERLAY.replace(
        "  can-enter-at-baseline: {can_enter_at: baseline}\n",
        "  can-enter-at-baseline: {can_enter_at: baseline}\n  can-enter-at-x-height: {can_enter_at: x-height}\n",
    )

    def test_a_family_outside_the_class_beside_it_is_refused_at_load(self, tmp_path):
        tree = checkout(
            tmp_path,
            {"qsIt": [{"right": {"family": "qsTea", "class": "can-enter-at-x-height"}, "by": -1}]},
            registry_text=self.REGISTRY_WITH_AN_EMPTY_CLASS,
        )
        with pytest.raises(SpecError) as caught:
            resolve(tree, {})
        (issue,) = caught.value.issues
        assert issue.path == "kern[0].right.family"
        assert "'qsTea' is not in the class 'can-enter-at-x-height' beside it" in issue.message

    def test_a_record_whose_class_has_no_member_is_unmatched_on_the_whole_alphabet(self, tmp_path):
        tree = checkout(
            tmp_path,
            {"qsIt": [{"right": {"class": "can-enter-at-x-height"}, "by": -1}]},
            registry_text=self.REGISTRY_WITH_AN_EMPTY_CLASS,
        )
        (message,) = unmatched(tree, breaks((IT, TEA_FULL)))
        assert "qsIt.yaml:kern[0]" in message


class TestNarrowedSides:
    """A narrowed alphabet reaches only some of a rune's cells, so its sides can be coarser than the whole alphabet's, and the stage splits a side a record tells apart (`narrowed_sides` in `engine/kernel-blood/kern_sides.blood`)."""

    # ·Tea's half stance exiting at the x-height has the left edge of the half stance exiting nowhere, and only its padded copy's differs, so the record names a side of an alphabet that settles the padded copy and tells apart the cells of one side of an alphabet that does not.
    HALF_EXITING = {"qsIt": [{"right": {"family": "qsTea", "stance": "half", "exit": "x-height"}, "by": -1}]}
    TEA_HALF_EXITING = cell("qsTea", "half", None, "x-height")
    TEA_HALF_PADDED = cell("qsTea", "half", None, "x-height", "ex-bind-padded-left-1")

    def test_the_whole_alphabet_kerns_the_side_a_stance_and_exit_name(self, tmp_path):
        tree = checkout(tmp_path, self.HALF_EXITING)
        rows = breaks(
            *((IT, one) for one in (TEA_FULL, TEA_HALF, self.TEA_HALF_EXITING, self.TEA_HALF_PADDED))
        )
        assert values(resolve(tree, rows)) == {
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
        """Without the padded copy, ·Tea's two half cells share one side, the half stance's beside the full one's, or the rune's when no full ·Tea is reached. The narrowed store splits that side, and only it, down to the exit states the record names, and kerns them as the whole alphabet does; the whole store over the same breaks refuses the record as narrower than the side."""
        tree = checkout(tmp_path, self.HALF_EXITING)
        rows = breaks(*((IT, one) for one in followers))
        assert values(resolve(narrowed(tree, ["qsIt", "qsNo", "qsTea"]), rows)) == {
            ("qsIt", "qsTea[half exit=none]"): 0,
            ("qsIt", "qsTea[half exit=x-height]"): -1,
            **{("qsIt", side): by for side, by in sides.items()},
        }
        with pytest.raises(KernError, match="never narrower") as caught:
            resolve(tree, rows)
        assert [code for code, _message in caught.value.issues] == ["E-KERN-NARROWER"]

    def test_a_narrowed_alphabet_splits_no_side_that_no_record_tells_apart(self, tmp_path):
        tree = narrowed(checkout(tmp_path), ["qsIt", "qsNo", "qsTea"])
        assert values(resolve(tree, breaks((IT, TEA_HALF), (IT, self.TEA_HALF_EXITING)))) == {
            ("qsIt", "qsTea"): 0
        }

    def test_a_narrowed_alphabet_leaves_a_record_narrower_than_a_whole_alphabet_side_to_that_build(
        self, tmp_path
    ):
        """The record tells apart two leading cells of ·It that share one edge, as no alphabet's sides do: the whole alphabet refuses it, and a narrowed store splits the leading side down to the entry states and reports nothing."""
        tree = checkout(tmp_path, {"qsIt": [{"entry": "baseline", "right": {"family": "qsTea"}, "by": -1}]})
        rows = breaks((IT, TEA_FULL), (cell("qsIt", "sole", "baseline"), TEA_FULL))
        with pytest.raises(KernError, match="never narrower"):
            resolve(tree, rows)
        narrow = narrowed(tree, ["qsIt", "qsNo", "qsTea"])
        assert values(resolve(narrow, rows)) == {
            ("qsIt[sole entry=none]", "qsTea"): 0,
            ("qsIt[sole entry=baseline]", "qsTea"): -1,
        }


class TestNarrowedPrecedence:
    """A narrowed alphabet's breaks are not the whole alphabet's, so two records whose match sets nest over the whole alphabet can match the same breaks over a small one, or stop nesting, and a narrowed store orders two records by their keys before its own breaks (`engine/kernel-blood/kern_records.blood`'s **Precedence.** paragraph). Each test asks over the whole alphabet's breaks for the store as written, and over a small alphabet's for the store narrowed to ·It, ·No and ·Tea and for the whole store, which does not know the breaks are a small alphabet's."""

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
        """The second record's keys hold the first's, so its breaks lie inside the first's on every alphabet. Over the small alphabet's breaks the two match the same ones: the narrowed store kerns them as the whole alphabet does, and the whole store over the same breaks refuses them as incomparable."""
        tree = checkout(tmp_path, kerns)
        assert values(resolve(tree, breaks(*whole_rows))) == whole
        narrow = narrowed(tree, self.SMALL)
        assert values(resolve(narrow, breaks(*small_rows))) == small
        with pytest.raises(KernError, match="exactly the same breaks") as caught:
            resolve(tree, breaks(*small_rows))
        assert [code for code, _message in caught.value.issues] == ["E-KERN-INCOMPARABLE"]

    def test_records_a_ligature_inherits_resolve_by_their_keys_as_well(self, tmp_path):
        """·Day+Utter's full stance takes ·Utter's two records, and the small alphabet brings it only before a half ·Tea, where the two match the same breaks: the narrowed store kerns the inherited pair as the whole alphabet does, and the whole store over the same breaks refuses the two as incomparable."""
        tree = checkout(
            tmp_path,
            {
                "qsUtter": [
                    {"right": {"family": "qsTea"}, "by": -1},
                    {"right": {"family": "qsTea", "stance": "half"}, "by": -2},
                ]
            },
        )
        whole_rows = breaks((LIGATURE_FULL, TEA_FULL), (LIGATURE_FULL, TEA_HALF))
        assert values(resolve(tree, whole_rows)) == {
            ("qsDay_qsUtter", "qsTea[full]"): -1,
            ("qsDay_qsUtter", "qsTea[half]"): -2,
        }
        narrow = narrowed(tree, ["qsTea", "qsDay", "qsDay_qsUtter", "qsUtter"])
        small_rows = breaks((LIGATURE_FULL, TEA_HALF))
        resolution = resolve(narrow, small_rows)
        assert values(resolution) == {("qsDay_qsUtter", "qsTea"): -2}
        assert deciders(resolution)[("qsDay_qsUtter", "qsTea")] == [
            "glyph_data/runes/qsUtter.yaml:kern[1]" + INHERITED_MARK
        ]
        with pytest.raises(KernError, match="through ligature inheritance"):
            resolve(tree, small_rows)

    def test_records_whose_keys_do_not_nest_are_ordered_by_the_narrowed_alphabets_breaks(self, tmp_path):
        """The small alphabet reaches the whole alphabet's breaks, so its own breaks nest the two records as the whole alphabet's do, and it kerns them alike."""
        tree = checkout(tmp_path, {"qsNo": [self.FLIPPED_BEFORE_TEA, self.BEFORE_HALF_TEA]})
        kerned = {("qsNo[loop]", "qsTea"): -2, ("qsNo[flipped]", "qsTea"): -1}
        assert values(resolve(tree, breaks(*self.WHOLE_FLIPPED_ROWS))) == kerned
        narrow = narrowed(tree, self.SMALL)
        assert values(resolve(narrow, breaks(*self.WHOLE_FLIPPED_ROWS))) == kerned

    @pytest.mark.parametrize(
        ("listed", "by"),
        [((FLIPPED_BEFORE_TEA, BEFORE_HALF_TEA), -1), ((BEFORE_HALF_TEA, FLIPPED_BEFORE_TEA), -2)],
        ids=["the-whole-alphabets-pick-listed-first", "the-other-listed-first"],
    )
    def test_records_neither_the_keys_nor_the_narrowed_breaks_nest_take_the_record_listed_first(
        self, tmp_path, listed, by
    ):
        """The small alphabet never settles a loop ·No, so the two records match the same breaks there, and nothing the narrowed store holds says which one the whole alphabet's breaks put inside the other: it reports no conflict and kerns with the record listed first, which is the whole alphabet's pick only when that one is listed first. The whole store over the same breaks refuses the two as incomparable."""
        tree = checkout(tmp_path, {"qsNo": list(listed)})
        assert values(resolve(tree, breaks(*self.WHOLE_FLIPPED_ROWS)))[("qsNo[flipped]", "qsTea")] == -1
        narrow = narrowed(tree, self.SMALL)
        small_rows = breaks((NO_FLIPPED, TEA_HALF))
        assert values(resolve(narrow, small_rows)) == {("qsNo", "qsTea"): by}
        with pytest.raises(KernError, match="exactly the same breaks"):
            resolve(tree, small_rows)

    def test_records_whose_narrowed_breaks_stop_nesting_take_the_record_listed_first(self, tmp_path):
        """The small alphabet settles a half ·Tea exiting at the x-height after ·It, which the whole alphabet never does, so neither record's breaks lie inside the other's there. The narrowed store reports no conflict and kerns with the record listed first, here the whole alphabet's pick; the whole store over the same breaks refuses the two as incomparable."""
        tree = checkout(tmp_path, self.HALF_OR_UNEXITED)
        assert values(resolve(tree, breaks(*self.WHOLE_HALF_ROWS))) == {
            ("qsIt", "qsTea[full]"): -1,
            ("qsIt", "qsTea[half]"): -2,
        }
        narrow = narrowed(tree, self.SMALL)
        small_rows = breaks(*self.WHOLE_HALF_ROWS, (IT, self.TEA_HALF_EXITING))
        assert values(resolve(narrow, small_rows)) == {
            ("qsIt", "qsTea[full]"): -1,
            ("qsIt", "qsTea[half]"): -2,
        }
        with pytest.raises(KernError, match="neither one's breaks lie inside the other's"):
            resolve(tree, small_rows)

    def test_a_narrowed_alphabet_that_reaches_a_break_the_whole_one_never_does_can_order_records_the_keys_leave_unordered_the_other_way(
        self, tmp_path
    ):
        """The small alphabet settles a half ·Tea exiting at the x-height after ·It and never a full ·Tea, so over its breaks the second record's lie inside the first's, the reverse of the whole alphabet's order. Neither record's keys hold the other's, so nothing the narrowed store holds tells it the whole alphabet's order: it kerns the half ·Tea that exits nowhere with the second record, as its own breaks order them, where the whole alphabet kerns it with the first."""
        tree = checkout(tmp_path, self.HALF_OR_UNEXITED)
        assert values(resolve(tree, breaks(*self.WHOLE_HALF_ROWS)))[("qsIt", "qsTea[half]")] == -2
        narrow = narrowed(tree, self.SMALL)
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
        tree = checkout(tmp_path, {"qsUtter": self.UTTER_KERN})
        assert dict(kern_tree.tree_spec(tree.root).runes["qsDay_qsUtter"].kern.inherits) == {"full": "sole"}
        rows = breaks(
            (UTTER, IT),
            (UTTER, NO_LOOP),
            (UTTER, TEA_FULL),
            (LIGATURE_FULL, IT),
            (LIGATURE_FULL, NO_LOOP),
            (LIGATURE_FULL, TEA_FULL),
        )
        resolution = resolve(tree, rows)
        assert values(resolution)[("qsDay_qsUtter", "qsIt")] == -1
        assert values(resolution)[("qsDay_qsUtter", "qsNo")] == -3
        assert deciders(resolution)[("qsDay_qsUtter", "qsIt")] == [
            "glyph_data/runes/qsUtter.yaml:kern[0]" + INHERITED_MARK
        ]

    def test_entry_and_bitmap_records_stay_with_the_component(self, tmp_path):
        tree = checkout(tmp_path, {"qsUtter": self.UTTER_KERN})
        resolution = resolve(
            tree, breaks((UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, TEA_FULL))
        )
        assert values(resolution)[("qsUtter", "qsTea")] == -2
        assert values(resolution)[("qsDay_qsUtter", "qsTea")] == 0

    def test_an_opted_out_stance_inherits_nothing(self, tmp_path):
        tree = checkout(tmp_path, {"qsUtter": self.UTTER_KERN})
        rows = breaks(
            (UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, IT), (LIGATURE_BARE, IT)
        )
        found = values(resolve(tree, rows))
        assert found[("qsDay_qsUtter[full]", "qsIt")] == -1
        assert found[("qsDay_qsUtter[bare]", "qsIt")] == 0

    def test_every_record_of_the_ligatures_own_block_outranks_every_inherited_one(self, tmp_path):
        tree = checkout(
            tmp_path,
            {
                "qsUtter": self.UTTER_KERN,
                "qsDay_qsUtter": [{"right": {"class": "can-enter-at-baseline"}, "by": 2}],
            },
        )
        rows = breaks(
            (UTTER, IT), (UTTER, NO_LOOP), (UTTER, TEA_FULL), (LIGATURE_FULL, IT), (LIGATURE_FULL, NO_LOOP)
        )
        found = values(resolve(tree, rows))
        assert found[("qsDay_qsUtter", "qsIt")] == 2
        assert found[("qsDay_qsUtter", "qsNo")] == 2

    def test_a_component_record_reached_only_through_the_ligature_is_matched(self, tmp_path):
        tree = checkout(tmp_path, {"qsUtter": [{"right": {"family": "qsIt"}, "by": -1}]})
        assert values(resolve(tree, breaks((LIGATURE_FULL, IT)))) == {("qsDay_qsUtter", "qsIt"): -1}

    def test_an_unmatched_component_record_names_the_ligature_stances_that_inherit_it(self, tmp_path):
        tree = checkout(tmp_path, {"qsUtter": [{"right": {"family": "qsTea"}, "by": -1}]})
        (message,) = unmatched(tree, breaks((UTTER, IT), (LIGATURE_FULL, IT)))
        assert "qsDay_qsUtter.full" in message


class TestTheIsolatedOverlay:

    def test_a_record_whose_only_matches_are_ss10_pairs_is_not_unmatched(self, tmp_path):
        tree = checkout(
            tmp_path, {"qsNo": [{"right": {"family": "qsUtter"}, "by": -2}]}, registry_text=REGISTRY
        )
        resolution = resolve(tree, breaks((NO_LOOP, IT)))
        assert values(resolution)[("qsNo", "qsUtter")] == -2


class TestTheCoverageTable:

    def test_the_rune_order_puts_each_ligature_after_its_lead(self, tmp_path):
        spec = resolve(checkout(tmp_path), {}).spec
        ordered = sorted(spec["runes"], key=lambda name: spec["order"][name])
        assert ordered == ["qsTea", "qsDay", "qsDay_qsUtter", "qsNo", "qsIt", "qsUtter"]


def zwnj_beside(
    before: dict[str, list[CellId]], after: dict[str, list[CellId]]
) -> dict[str, dict[str, list[CellId]]]:
    """A head's cells beside a boundary that lists `before` and `after`, by configuration, as the cells settled beside a ZWNJ."""
    return {
        config: {"zwnj_before": before.get(config, []), "zwnj_after": after.get(config, [])}
        for config in {*before, *after}
    }


class TestTheZwnjPairs:

    @pytest.mark.parametrize("empty", ["before", "after", "both"])
    def test_a_head_that_lists_no_cell_on_one_side_of_a_zwnj_is_refused_when_a_letter_can_settle_there(
        self, tmp_path, empty
    ):
        """A registry with the ZWNJ token and an alphabet with a letter settle a cell on each side of a ZWNJ, so an empty list means the kernel missed them, and every pair across a ZWNJ would go unkerned."""
        tree = checkout(tmp_path, registry_text=REGISTRY_WITH_ZWNJ)
        spec = kern_tree.tree_spec(tree.root)
        assert "zwnj" in spec.registry.boundary_tokens
        assert any(rune.codepoint is not None for rune in spec.runes.values())
        rows = breaks((IT, TEA_FULL))
        before = {"default": [] if empty in ("before", "both") else [IT]}
        after = {"default": [] if empty in ("after", "both") else [TEA_FULL_LOCKED]}
        with pytest.raises(KernInternalError, match="lists no cell"):
            resolve(tree, rows, zwnj_beside(before, after))

    def test_a_cell_beside_a_zwnj_with_a_live_side_facing_it_is_refused(self, tmp_path):
        tree = checkout(tmp_path)
        exiting = cell("qsIt", "sole", None, "baseline")
        beside = zwnj_beside({"default": [exiting]}, {"default": [TEA_FULL]})
        with pytest.raises(KernInternalError, match="live exit"):
            resolve(tree, breaks((IT, TEA_FULL)), beside)
