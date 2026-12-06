"""Tests for the kern inventory, `engine/pipeline/kern_inventory.py`.

Every test of the witness search and the document runs the crate's `kern-inventory` (`kern_inventory.build_inventory`, or `write_inventory` for the file) over engine/test_kern.py's small hand-written alphabet, loaded through the real loader, with join tables and ZWNJ cells the test names, and settles its texts from canned answers in place of the kernel, a stand-in that answers the texts the test lists and refuses the rest (`canned`), so the witness ladder's choices are the test's. `TestAMarkedSpec` does the same over engine/test_kern_glyphs.py's alphabet, whose punctuation marks the ladder cuts texts at. One test builds the mini fixture's inventory through the kernel itself, as a build does. The build's own run of the inventory checks every text against HarfBuzz on the compiled font (`check_positions`), which these tests drive through a stand-in shaper. The app's fixture, `engine/review/fixtures/kern-inventory.json`, is a slice of a built inventory, and one test holds it to the inventory's shape.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from engine.pipeline import geometry, kern, kern_inventory, kernel_exec
from engine.pipeline.labels import features_for_config
from engine.pipeline.model import CellId, ss10_copy_name
from engine.pipeline.settle import cell_label
from engine.test_kern import (
    IT,
    NO_FLIPPED,
    NO_LOOP,
    TEA_FULL,
    TEA_HALF,
    cell,
    glyphs,
    load,
    realized,
    tables,
    zwnj_tables,
)

FIXTURE = Path(__file__).resolve().parent / "review" / "fixtures" / "kern-inventory.json"
STAMP = {"tables": "t", "manual": "m"}

IT_OUT = cell("qsIt", "sole", None, "baseline")
NO_IN = cell("qsNo", "loop", "baseline", None)
NO_FLIPPED_IN = cell("qsNo", "flipped", "baseline", None)

NO = 0xE666
TEA = 0xE652
IT_LETTER = 0xE670
UTTER_LETTER = 0xE67A
ZWNJ = 0x200C


def copies(spec) -> dict[str, str]:
    return {name: ss10_copy_name(name) for name, rune in spec.runes.items() if rune.codepoint is not None}


def canned(answers: dict[tuple[int, ...], list]) -> list:
    """A stand-in for the kernel, as `kern-inventory`'s canned answers: each text it knows settles to its slots under any configuration, and every other is refused."""
    return [(None, text, slots) for text, slots in answers.items()]


def names(document: dict, glyphs: list[int]) -> list[str]:
    """The glyph names the document's glyph indexes `glyphs` name."""
    return [document["glyphs"][glyph]["name"] for glyph in glyphs]


def witness(document: dict, pair: int) -> dict:
    """The witness text of the document's facing pair `pair`."""
    return document["texts"][document["pairs"][pair]["witness"]]


def rune_pair(document: dict, lead: str, follow: str) -> dict:
    """The document's rune pair entry for the runes `lead` and `follow`."""
    runes = {rune["name"]: index for index, rune in enumerate(document["runes"])}
    return next(
        entry
        for entry in document["rune_pairs"]
        if (entry["lead"], entry["follow"]) == (runes[lead], runes[follow])
    )


class World:
    """The alphabet with default's join rows: ·No before full ·Tea and flipped ·No before half ·Tea break, ·It joins ·No at the baseline, and full ·Tea before a ZWNJ meets ·It after one."""

    def __init__(self, tmp_path: Path, overlay: bool = True, extra_breaks: tuple = ()) -> None:
        self.spec = load(tmp_path)
        rows = {
            "default": [
                (NO_LOOP, TEA_FULL, "break"),
                (NO_IN, TEA_FULL, "break"),
                (NO_FLIPPED_IN, TEA_HALF, "break"),
                (IT_OUT, NO_IN, "baseline"),
                (IT_OUT, NO_FLIPPED_IN, "baseline"),
                *((left, right, "break") for left, right in extra_breaks),
            ]
        }
        self.tables = zwnj_tables(self.spec, rows, {"default": [TEA_FULL]}, {"default": [IT]})
        cells = {one for left, right, _junction in rows["default"] for one in (left, right)} | {IT}
        self.glyphs = realized(self.spec, cells)
        self.copies = copies(self.spec) if overlay else None
        self.resolution = kern.resolve(self.spec, self.tables, self.glyphs, self.copies)

    def pair_of(self, left: CellId, right: CellId) -> int:
        for index, pair in enumerate(self.resolution.pairs):
            if (left, right) in pair.members:
                return index
        raise AssertionError(f"no facing pair holds {left} | {right}")

    def label(self, one: CellId) -> str:
        return cell_label(self.spec, one)

    def inventory(self, answers: dict, words=()) -> tuple[dict, kern_inventory.InventoryOutcome]:
        """The crate's document over the world, parsed, and its outcome, settling from `answers` (`canned`) with the Manual's `words`."""
        document, outcome = kern_inventory.build_inventory(
            self.spec,
            self.tables,
            self.glyphs,
            self.copies,
            STAMP,
            list(words),
            {},
            answers=canned(answers),
        )
        return json.loads(document), outcome


ZWNJ_ANSWERS = {
    (TEA, ZWNJ): [TEA_FULL, "uni200C"],
    (ZWNJ, IT_LETTER): ["uni200C", IT],
    (TEA, ZWNJ, IT_LETTER): [TEA_FULL, "uni200C", IT],
}


def full_answers() -> dict:
    return {
        (NO, TEA): [NO_LOOP, TEA_FULL],
        (IT_LETTER, NO): [IT_OUT, NO_IN],
        (IT_LETTER, NO, TEA): [IT_OUT, NO_FLIPPED_IN, TEA_HALF],
        **ZWNJ_ANSWERS,
    }


class TestTheManualWords:
    def test_each_run_of_letters_is_a_word_with_its_references_decoded_and_its_end_zwnjs_dropped(self):
        page = "<p>&#xE666;&#xE652; and ‌, ‌‌ &#59012;</p>".encode()
        words = kern_inventory.manual_words({"site/the-manual.html": page}, [NO, TEA, IT_LETTER])
        assert words == [(TEA,), (NO, TEA), (IT_LETTER, ZWNJ, NO)]

    def test_a_word_with_a_letter_the_alphabet_lacks_is_left_out_whole(self):
        page = " ".encode()
        assert kern_inventory.manual_words({"site/index.html": page}, [NO, TEA]) == [(NO,)]

    def test_the_stamp_names_each_page_or_its_absence(self):
        missing = kern_inventory.manual_digest({})
        assert kern_inventory.manual_digest({"site/the-manual.html": b"x"}) != missing
        assert kern_inventory.inventory_stamp("t", {}) == {"tables": "t", "manual": missing}


class TestTheWitnessLadder:
    def test_a_manual_word_comes_first_and_every_manual_word_is_kept(self, tmp_path):
        world = World(tmp_path)
        answers = {(NO, TEA): [NO_LOOP, TEA_FULL], (IT_LETTER,): [IT], **ZWNJ_ANSWERS}
        document, outcome = world.inventory(answers, [(IT_LETTER,), (NO, TEA)])
        assert [(tuple(text["cp"]), text["manual"]) for text in document["texts"][:2]] == [
            ((NO, TEA), True),
            ((IT_LETTER,), True),
        ]
        index = world.pair_of(NO_LOOP, TEA_FULL)
        assert (document["pairs"][index]["witness"], document["pairs"][index]["at"]) == (0, 0)
        assert outcome.sources["manual"] == 1
        entry = rune_pair(document, "qsNo", "qsTea")
        assert entry["rep"] == index
        assert names(document, entry["rep_member"]) == [world.label(NO_LOOP), world.label(TEA_FULL)]

    def test_the_two_letters_then_one_letter_of_context_witness_mid_word_breaks(self, tmp_path):
        world = World(tmp_path)
        answers = {
            (NO, TEA): [NO_LOOP, TEA_FULL],
            (IT_LETTER, NO): [IT_OUT, NO_IN],
            (IT_LETTER, NO, TEA): [IT_OUT, NO_FLIPPED_IN, TEA_HALF],
            **ZWNJ_ANSWERS,
        }
        document, outcome = world.inventory(answers)
        flipped = world.pair_of(NO_FLIPPED_IN, TEA_HALF)
        assert (witness(document, flipped)["cp"], document["pairs"][flipped]["at"]) == (
            [IT_LETTER, NO, TEA],
            1,
        )
        assert outcome.sources["context"] == 1, "the context round witnesses the flipped pair alone"
        assert document["pairs"][world.pair_of(NO_LOOP, TEA_FULL)]["at"] == 0
        groups = {(group["lead_stance"], group["follow_stance"]): group for group in document["joined"]}
        assert document["texts"][groups[("sole", "loop")]["witness"]]["cp"] == [IT_LETTER, NO]
        assert all(group["witness"] is not None for group in document["joined"])

    def test_a_pair_only_a_zwnj_reaches_is_witnessed_by_an_ending_and_a_starting_word_composed(
        self, tmp_path
    ):
        world = World(tmp_path)
        document, outcome = world.inventory(ZWNJ_ANSWERS)
        index = world.pair_of(TEA_FULL, IT)
        assert "zwnj" in document["pairs"][index]["reach"]
        text = witness(document, index)
        assert (text["cp"], document["configs"][text["config"]], text["zwnj"]) == (
            [TEA, ZWNJ, IT_LETTER],
            "default",
            [0],
        )
        assert document["pairs"][index]["at"] == 0 and outcome.sources["zwnj"] == 1

    def test_a_mid_word_pair_takes_a_zwnj_witness_only_when_no_mid_word_text_is_found(self, tmp_path):
        world = World(tmp_path, extra_breaks=((TEA_FULL, IT),))
        index = world.pair_of(TEA_FULL, IT)
        document, _outcome = world.inventory({(TEA, IT_LETTER): [TEA_FULL, IT], **ZWNJ_ANSWERS})
        assert "word" in document["pairs"][index]["reach"]
        assert witness(document, index)["cp"] == [TEA, IT_LETTER]
        document, _outcome = world.inventory(ZWNJ_ANSWERS)
        assert witness(document, index)["cp"] == [TEA, ZWNJ, IT_LETTER]

    def test_a_pair_only_the_overlay_reaches_takes_its_two_letters_under_ss10(self, tmp_path):
        world = World(tmp_path)
        source = geometry.isolated_cell(world.spec, "qsUtter")
        index = world.pair_of(source, source)
        document, outcome = world.inventory({})
        assert document["pairs"][index]["reach"] == ["ss10"]
        text = witness(document, index)
        assert (text["cp"], document["configs"][text["config"]], names(document, text["glyphs"])) == (
            [UTTER_LETTER, UTTER_LETTER],
            "ss10",
            [world.label(source)] * 2,
        )
        assert set(outcome.sources) == {"ss10", "bare"}

    def test_a_pair_nothing_witnesses_has_no_witness_text(self, tmp_path):
        world = World(tmp_path, overlay=False)
        document, outcome = world.inventory({})
        assert document["texts"] == []
        assert all(found["witness"] is None for found in document["pairs"] + document["joined"])
        assert outcome.sources == {"bare": len(world.resolution.pairs)}
        assert kern_inventory.check_document(document) == []
        index = world.pair_of(NO_FLIPPED_IN, TEA_HALF)
        assert names(document, document["pairs"][index]["member"]) == [
            world.label(NO_FLIPPED_IN),
            world.label(TEA_HALF),
        ]
        assert document["pairs"][index]["witness"] is None and document["pairs"][index]["at"] is None

    def test_a_settled_break_no_facing_pair_holds_is_refused(self, tmp_path):
        world = World(tmp_path, overlay=False)
        with pytest.raises(kern_inventory.KernInventoryError, match="no facing pair holds"):
            world.inventory({(NO, TEA): [NO_LOOP, TEA_HALF]}, [(NO, TEA)])


class TestTheDocument:
    def document(self, world: World, words=()) -> dict:
        return world.inventory(full_answers(), words)[0]

    def test_it_holds_its_shape_and_every_witness_holds_its_pair_at_its_gap(self, tmp_path):
        document = self.document(World(tmp_path), [(NO, TEA)])
        assert kern_inventory.check_document(document) == []
        for index, pair in enumerate(document["pairs"]):
            assert document["texts"][pair["witness"]]["gaps"][pair["at"]] == index

    def test_the_texts_carry_their_positions_their_gaps_and_their_notation(self, tmp_path):
        world = World(tmp_path)
        document = self.document(world)
        by_cp = {tuple(text["cp"]): text for text in document["texts"]}
        context = by_cp[(IT_LETTER, NO, TEA)]
        # ·It's exit anchor is a pixel right of flipped ·No's entry anchor, and flipped ·No, three pixels wide, advances 4.
        assert context["x"] == [0, 1, 5]
        assert context["gaps"] == [-1, world.pair_of(NO_FLIPPED_IN, TEA_HALF)]
        assert context["notation"] == "·It ~b~ ·No | ·Tea.half"
        across = by_cp[(TEA, ZWNJ, IT_LETTER)]
        # Full ·Tea is one pixel wide, so it advances 2; the ZWNJ advances nothing.
        assert across["zwnj"] == [0] and across["x"] == [0, 2]
        assert across["notation"] == "·Tea | ◊ZWNJ | ·It"

    def test_each_rune_pair_names_its_facing_pairs_its_representative_its_joins_and_its_manual_texts(
        self, tmp_path
    ):
        world = World(tmp_path)
        document = self.document(world, [(IT_LETTER, NO, TEA)])
        no_tea = rune_pair(document, "qsNo", "qsTea")
        assert no_tea["rep"] == world.pair_of(NO_LOOP, TEA_FULL)
        assert set(no_tea["pairs"]) == {
            world.pair_of(NO_LOOP, TEA_FULL),
            world.pair_of(NO_FLIPPED_IN, TEA_HALF),
        }
        manual = [index for index, text in enumerate(document["texts"]) if text["manual"]]
        assert no_tea["manual"] == manual
        it_no = rune_pair(document, "qsIt", "qsNo")
        assert it_no["joined"] and it_no["manual"] == manual
        assert [rune["name"] for rune in document["runes"]] == sorted(
            world.spec.runes, key=lambda name: kern.rune_order_key(world.spec, name)
        )
        runes = {rune["name"]: rune for rune in document["runes"]}
        assert runes["qsDay_qsUtter"]["label"] == "·Day+Utter"

    def test_the_check_names_a_witness_that_does_not_hold_its_pair(self, tmp_path):
        document = self.document(World(tmp_path))
        pair = document["pairs"][0]
        text = document["texts"][pair["witness"]]
        text["gaps"][pair["at"]] = len(document["pairs"]) - 1 if len(document["pairs"]) > 1 else -1
        assert any("does not hold it" in error for error in kern_inventory.check_document(document))
        assert kern_inventory.check_document({"format": "other"})

    def test_the_document_bytes_are_compact_json_with_its_newline(self, tmp_path):
        """The bytes the crate answers, which `write_inventory` writes as they are, are what `json.dumps(document, ensure_ascii=False, separators=(",", ":"))` and a newline give: non-ASCII as itself and no spaces."""
        world = World(tmp_path)
        document, _outcome = kern_inventory.build_inventory(
            world.spec,
            world.tables,
            world.glyphs,
            world.copies,
            STAMP,
            [],
            {},
            answers=canned(full_answers()),
        )
        parsed = json.loads(document)
        assert document == (json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        assert "·Tea".encode() in document


class TestThePositionCheck:
    def shaped(self, document: dict, copies: dict[str, str], *, move: int = 0):
        """A stand-in for HarfBuzz with kern off that gives what the inventory says, every pen position after the first glyph moved by `move` pixels."""
        by_text = {}
        for text in document["texts"]:
            config = document["configs"][text["config"]]
            slots = []
            for position, (glyph, x) in enumerate(zip(text["glyphs"], text["x"])):
                name = document["glyphs"][glyph]["name"]
                if config == "ss10":
                    name = copies[document["runes"][document["glyphs"][glyph]["rune"]]["name"]]
                slots.append((name, x))
                if position in text["zwnj"]:
                    slots.append(("space", text["x"][position + 1]))
            by_text[("".join(chr(codepoint) for codepoint in text["cp"]), features_for_config(config))] = (
                slots
            )

        def shape(text, features):
            return [
                {
                    "name": name,
                    "x_offset": (x + (move if index else 0)) * geometry.PIXEL,
                    "y_offset": 0,
                    "x_advance": 0,
                }
                for index, (name, x) in enumerate(by_text[(text, frozenset(features))])
            ]

        return shape

    def test_harfbuzz_agreeing_with_the_inventory_passes_and_a_moved_glyph_is_named(self, tmp_path):
        world = World(tmp_path)
        document, _outcome = world.inventory(full_answers())
        names = copies(world.spec)
        assert kern_inventory.check_positions(document, self.shaped(document, names), names, ["ss10"]) == []
        problems = kern_inventory.check_positions(
            document, self.shaped(document, names, move=1), names, ["ss10"]
        )
        assert len(problems) == sum(1 for text in document["texts"] if len(text["glyphs"]) > 1)


def spawned_verbs(monkeypatch) -> list[str]:
    """Record the verb of every crate process the kernel interface spawns from here on (`kernel_exec._spawn_kernel`, which every call goes through)."""
    spawned: list[str] = []
    spawn = kernel_exec._spawn_kernel

    def counting(arguments, *rest, **keywords):
        spawned.append(arguments[1])
        return spawn(arguments, *rest, **keywords)

    monkeypatch.setattr(kernel_exec, "_spawn_kernel", counting)
    return spawned


class TestWriteInventory:
    def test_a_file_already_stamped_for_these_tables_and_pages_is_kept_and_nothing_is_settled(
        self, tmp_path, monkeypatch
    ):
        (tmp_path / "spec").mkdir()
        world = World(tmp_path / "spec")
        out = tmp_path / "out"
        out.mkdir()
        spawned = spawned_verbs(monkeypatch)

        def write(inputs: str):
            return kern_inventory.write_inventory(
                world.spec,
                world.tables,
                world.glyphs,
                world.copies,
                out,
                inputs,
                repo_root=tmp_path,
                answers=canned(full_answers()),
            )

        built = write("tables-1")
        assert not built.kept and spawned == ["kern-inventory"]
        path = out / kern_inventory.KERN_INVENTORY_JSON
        document = json.loads(path.read_text(encoding="utf-8"))
        assert document["stamp"] == kern_inventory.inventory_stamp(
            "tables-1", kern_inventory.read_manual_pages(tmp_path)
        )
        before = path.stat().st_mtime_ns
        spawned.clear()
        assert write("tables-1").kept and spawned == []
        assert path.stat().st_mtime_ns == before
        (tmp_path / "site").mkdir()
        (tmp_path / "site" / "the-manual.html").write_text("")
        assert not write("tables-1").kept
        assert not write("tables-2").kept
        assert "letters=" in built.tokens() and write("tables-2").tokens() == "kept=true"

    def test_the_timing_line_carries_the_counts_and_the_process_s_peak(self):
        """The `[t] kern_inventory` tokens: the facing pairs, the texts, the texts settled and each step's facing pairs, then the `kern-inventory` process's resident peak when it could be read (`peak_rss.rss_token`), or `kept=true` alone for a kept file."""
        outcome = kern_inventory.InventoryOutcome(
            kept=False, texts=4, pairs=3, sources={"zwnj": 1, "letters": 2}, settled=9, resident=147_000_000
        )
        assert outcome.tokens() == "facing_pairs=3 texts=4 settled=9 letters=2 zwnj=1 rss_gb=0.15"
        unread = kern_inventory.InventoryOutcome(
            kept=False, texts=4, pairs=3, sources={"letters": 3}, settled=9
        )
        assert unread.tokens() == "facing_pairs=3 texts=4 settled=9 letters=3"
        assert kern_inventory.InventoryOutcome(kept=True, resident=1).tokens() == "kept=true"

    def test_the_inventory_sweeps_every_guard_verdict_before_it_settles_a_text(self, tmp_path, monkeypatch):
        """Settling through the kernel, `write_inventory` runs the whole late-formation guard sweep before the crate settles anything, so a formation question the guard cannot answer fails the inventory before any text is settled, whether or not a candidate text reaches the question, and writes nothing."""
        world = World(tmp_path)
        built = []

        def unanswerable(_spec):
            raise kernel_exec.KernelRunError("the guard cannot answer")

        monkeypatch.setattr(kernel_exec, "guard_sweep", unanswerable)
        monkeypatch.setattr(kernel_exec, "kern_inventory", lambda *arguments, **rest: built.append(arguments))
        with pytest.raises(kernel_exec.KernelRunError, match="the guard cannot answer"):
            kern_inventory.write_inventory(
                world.spec, world.tables, world.glyphs, world.copies, tmp_path, "tables-1", repo_root=tmp_path
            )
        assert built == []
        assert not (tmp_path / kern_inventory.KERN_INVENTORY_JSON).exists()

    def test_the_inventory_is_renamed_into_place_so_no_reader_sees_it_torn(self, tmp_path):
        """The review server reads the inventory from the directory the build writes it in, so a rewrite puts a new file in place by a rename (`output_sink.replace_output`) rather than writing through the one a reader may have open."""
        (tmp_path / "spec").mkdir()
        world = World(tmp_path / "spec")
        out = tmp_path / "out"
        out.mkdir()

        def write(inputs: str):
            kern_inventory.write_inventory(
                world.spec,
                world.tables,
                world.glyphs,
                world.copies,
                out,
                inputs,
                repo_root=tmp_path,
                answers=canned(full_answers()),
            )

        write("tables-1")
        path = out / kern_inventory.KERN_INVENTORY_JSON
        before = path.stat().st_ino
        write("tables-2")
        assert path.stat().st_ino != before
        assert not list(out.glob("*.partial"))


def test_the_build_s_inventory_settles_its_witnesses_in_one_kern_inventory_process(tmp_path, monkeypatch):
    """Through the kernel, as a build runs it, the inventory spawns one `kern-inventory` process for the whole witness search and the document, beside at most one guard sweep (`kernel_exec.guard_sweep`, which runs once per spec in a process): over the mini fixture's tables built by the crate, its cells minted and its copies named as the build mints and names them, and a Manual page of the mini alphabet's words. The kernel settles the Manual's words, forming ·Tea·Oy's ligature and settling across a ZWNJ."""
    from engine.pipeline import conform, fixtures, run_build

    spec = fixtures.mini_spec()
    built: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config))
        for config in ("default", "ss03")
    }
    minted = run_build.mint_cell_glyphs(spec, built)
    letters = {
        name: copy
        for name, copy in run_build.mint_raw_glyphs(spec)[2].items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    (tmp_path / "site").mkdir()
    (tmp_path / kern_inventory.MANUAL_PAGES[0]).write_text(
        "<p>  ‌  </p>",
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir()
    spawned = spawned_verbs(monkeypatch)
    outcome = kern_inventory.write_inventory(
        spec, built, minted, letters, out, "tables-1", repo_root=tmp_path
    )
    assert [verb for verb in spawned if verb != "guard-sweep"] == ["kern-inventory"]
    assert spawned.count("guard-sweep") <= 1
    document = json.loads((out / kern_inventory.KERN_INVENTORY_JSON).read_text(encoding="utf-8"))
    assert (outcome.texts, outcome.pairs) == (len(document["texts"]), len(document["pairs"]))
    assert outcome.settled > outcome.texts and sum(outcome.sources.values()) == outcome.pairs
    assert [text["notation"] for text in document["texts"] if text["manual"]] == [
        "·Pea | ◊ZWNJ | ·Tea+Oy",
        "·Pea | ·Tea",
        "·Tea+Oy | ·Pea",
        "·May ~x~ ·It",
        "·It | ·Pea | ·Tea",
    ]


def test_the_app_fixture_is_an_inventory():
    """engine/review/fixtures/kern-inventory.json, which the app's node tests read, is a slice of a built inventory to ·No, ·Tea and ·It and what their witnesses need, and must keep the inventory's shape."""
    assert kern_inventory.check_document(json.loads(FIXTURE.read_text(encoding="utf-8"))) == []


def test_the_command_line_mints_and_copies_as_the_build_does(tmp_path):
    """The command line cannot import the build's driver (engine/test_build_code_closure.py), so it mints the tables' cells and names the letters' ss10 copies itself, and must agree with `run_build.mint_cell_glyphs` and `run_build.mint_raw_glyphs`."""
    from engine.pipeline import run_build
    from engine.pipeline.table import DecisionTable

    spec = load(tmp_path)
    cells = frozenset({IT, IT_OUT, NO_LOOP, NO_IN, TEA_FULL, TEA_HALF})
    built = {"default": (DecisionTable(config="default", _cells=cells),)}
    assert kern_inventory.mint_cells(spec, built) == run_build.mint_cell_glyphs(spec, built)
    assert kern_inventory.letter_copies(spec) == run_build.mint_raw_glyphs(spec)[2]


def test_two_rune_pairs_typed_with_the_same_letters_each_read_the_one_settlement(tmp_path):
    """·Day before ·Utter+It and ·Day+Utter before ·It are both typed ·Day·Utter·It. The text is settled once, and each rune pair reads it for itself, so the one whose cells it settles to, here ·Day before ·Utter+It, takes it as its witness and its representative, and the other is left without a witness."""
    from engine.test_kern import REGISTRY, _alphabet, _rune

    alphabet = {
        **_alphabet(),
        "qsUtter_qsIt": _rune(
            "qsUtter_qsIt",
            None,
            {
                "sole": {
                    "outgoing": {"exception": "The ligature ends without ·It's trailing stroke."},
                    "bitmap": ["####"] * 6,
                }
            },
        ),
    }
    registry = REGISTRY.replace(
        "  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}\n",
        "  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}\n  qsUtter_qsIt: {sequence: [qsUtter, qsIt]}\n",
    )
    spec = load(tmp_path, alphabet=alphabet, registry_text=registry)
    day, utter_it, day_utter = (
        cell("qsDay", "sole"),
        cell("qsUtter_qsIt", "sole"),
        cell("qsDay_qsUtter", "full"),
    )
    rows = {"default": [(day, utter_it, "break"), (day_utter, IT, "break")]}
    built = zwnj_tables(spec, rows, {"default": []}, {"default": []})
    records = realized(spec, {day, utter_it, day_utter, IT})
    resolution = kern.resolve(spec, built, records)
    text = (0xE653, UTTER_LETTER, IT_LETTER)
    found, outcome = kern_inventory.build_inventory(
        spec, built, records, None, STAMP, [], {}, answers=canned({text: [day, utter_it]})
    )
    document = json.loads(found)
    assert [tuple(one["cp"]) for one in document["texts"]] == [text]
    index = next(number for number, pair in enumerate(resolution.pairs) if (day, utter_it) in pair.members)
    other = next(number for number, pair in enumerate(resolution.pairs) if (day_utter, IT) in pair.members)
    assert (document["pairs"][index]["witness"], document["pairs"][other]["witness"]) == (0, None)
    entry = rune_pair(document, "qsDay", "qsUtter_qsIt")
    assert entry["rep"] == index
    assert names(document, entry["rep_member"]) == [cell_label(spec, day), cell_label(spec, utter_it)]
    assert outcome.sources == {"letters": 1, "bare": 1}


def test_a_rune_pair_draws_the_cells_its_two_letters_settle_to_alone_whatever_its_witness_shows(tmp_path):
    """·It·No·Tea from The Manual witnesses ·No before full ·Tea first, with ·No's entry; the two letters alone settle to ·No without one, and that is what the rune pair's `rep_member` names, the cells the grid draws."""
    world = World(tmp_path)
    answers = {**full_answers(), (IT_LETTER, NO, TEA): [IT_OUT, NO_IN, TEA_FULL]}
    document, _outcome = world.inventory(answers, [(IT_LETTER, NO, TEA)])
    assert kern_inventory.check_document(document) == []
    entry = rune_pair(document, "qsNo", "qsTea")
    assert names(document, entry["rep_member"]) == [world.label(NO_LOOP), world.label(TEA_FULL)]
    assert names(document, document["pairs"][entry["rep"]]["member"]) == [
        world.label(NO_IN),
        world.label(TEA_FULL),
    ]


def test_a_text_names_the_joined_group_at_each_join(tmp_path):
    world = World(tmp_path)
    document = TestTheDocument().document(world)
    by_cp = {tuple(text["cp"]): text for text in document["texts"]}
    text = by_cp[(IT_LETTER, NO, TEA)]
    group = document["joined"][text["joins"][0]]
    assert (group["lead_stance"], group["follow_stance"], group["height"]) == ("sole", "flipped", "baseline")
    assert text["joins"][1] is None
    text["joins"][0] = None
    assert any("joins" in error for error in kern_inventory.check_document(document))


def test_a_mixed_side_s_facing_pair_carries_one_member_for_each_pair_of_facing_edges(tmp_path):
    """·It entered and ·It entered with a pixel trimmed share a leading side no record can split, which the crate flags mixed (`kern_sides::refine`), so that side's facing pair carries a member for each distinct pair of facing edges among its members, the first in label order, so the view can draw each; only a pair with a mixed side may carry them."""
    spec = load(tmp_path)
    entered = cell("qsIt", "sole", "baseline")
    trimmed = cell("qsIt", "sole", "baseline", None, "en-trim-1")
    rows = {"default": [(IT, TEA_FULL, "break"), (entered, TEA_FULL, "break"), (trimmed, TEA_FULL, "break")]}
    found, _outcome = kern_inventory.build_inventory(
        spec, tables(spec, rows), glyphs(spec, rows), None, STAMP, [], {}, answers=[]
    )
    document = json.loads(found)
    assert kern_inventory.check_document(document) == []
    drawn = [pair for pair in document["pairs"] if "drawings" in pair]
    assert [document["sides"][pair["lead"]]["name"] for pair in drawn] == ["qsIt[sole entry=baseline]"]
    assert document["sides"][drawn[0]["lead"]]["mixed"]
    assert [names(document, drawing) for drawing in drawn[0]["drawings"]] == sorted(
        [
            [cell_label(spec, entered), cell_label(spec, TEA_FULL)],
            [cell_label(spec, trimmed), cell_label(spec, TEA_FULL)],
        ]
    )
    plain = next(index for index, pair in enumerate(document["pairs"]) if "drawings" not in pair)
    document["pairs"][plain]["drawings"] = [document["pairs"][plain]["member"]] * 2
    assert any("no mixed side" in error for error in kern_inventory.check_document(document))
    document["sides"][document["pairs"][plain]["lead"]]["mixed"] = True
    assert kern_inventory.check_document(document) == []


class TestAMarkedSpec:
    """engine/test_kern_glyphs.py's alphabet, with every mark of its registry typed with a code point (`TYPED`). Its join rows break between every two of ·It, full ·Tea and looped ·No, and its head lists the three beside the run edge, the namer dot and a ZWNJ on either side, so every text the stand-in settles is one the tables hold. The stand-in knows letters and boundaries alone, as the kernel does: a text of the code points `LETTERS` names settles to their slots, and any other is refused."""

    TYPED = {
        "period": 0x2E,
        "periodcentered": 0xB7,
        "periodcentered.lowered": 0xB7,
        "quotedblleft": 0x201C,
        "qsAngleParenLeft": 0xE66E,
    }
    LETTERS = {0xE670: IT, 0xE652: TEA_FULL, 0xE666: NO_LOOP, 0xB7: "periodcentered", 0x200C: "uni200C"}
    # The other letters the ladder types here, ·Day and ·Utter, which the stand-in refuses.
    REFUSED = (0xE653, 0xE67A)
    WORDS = [
        (0x201C, 0xE670, 0xE652, 0x2E),
        (0xE670, 0xB7, 0xE670),
        (0xE652, 0x200C, 0xE666, 0xE66E),
        (0xE666, 0xB7, 0x200C, 0xE670),
    ]

    def marked(self, tmp_path):
        """The marked alphabet, its tables, its three letters' glyphs and every letter's ss10 copy."""
        from engine.test_kern_glyphs import MARKS, built_tables
        from engine.test_kern_glyphs import load as load_marked

        assert set(self.TYPED) == set(MARKS)
        spec = load_marked(tmp_path)
        three = [IT, TEA_FULL, NO_LOOP]
        rows = [(left, right, "break") for left, right in itertools.product(three, three)]
        beside = {key: three for key in ("edge_before", "edge_after", "namer_dot_before", "namer_dot_after")}
        beside |= {"zwnj_before": three, "zwnj_after": three}
        return spec, built_tables(spec, rows, beside), realized(spec, set(three)), copies(spec)

    def by_codepoint(self) -> list:
        """The stand-in's answers to every text of one to four code points the ladder can type here, which is every text it asks."""
        answers = []
        alphabet = [*self.LETTERS, *self.REFUSED]
        for length in range(1, 5):
            for text in itertools.product(alphabet, repeat=length):
                slots = (
                    [self.LETTERS[codepoint] for codepoint in text]
                    if all(codepoint in self.LETTERS for codepoint in text)
                    else None
                )
                answers.append((None, text, slots))
        return answers

    def test_the_ladder_cuts_texts_at_the_marks_and_draws_the_namer_dot_the_font_draws(self, tmp_path):
        """With every letter of the stand-in's settling, the ladder cuts texts at the marks, turns the namer dot into its glyph, lowered before ·It, and crosses ZWNJs. A text the stand-in does not list fails the run (`unlisted`), so the ladder asks nothing longer than four code points."""
        spec, built, records, letters = self.marked(tmp_path)
        found, outcome = kern_inventory.build_inventory(
            spec,
            built,
            records,
            letters,
            STAMP,
            self.WORDS,
            self.TYPED,
            answers=self.by_codepoint(),
            unlisted="error",
        )
        document = json.loads(found)
        assert kern_inventory.check_document(document) == []
        assert (outcome.texts, outcome.pairs, outcome.settled, dict(outcome.sources)) == (
            91,
            95,
            143,
            {"letters": 49, "manual": 7, "ss10": 36, "zwnj": 3},
        )
        by_cp = {tuple(text["cp"]): text for text in document["texts"]}
        lowered = by_cp[(0xE670, 0xB7, 0xE670)]
        assert lowered["manual"] and names(document, lowered["glyphs"]) == [
            cell_label(spec, IT),
            "periodcentered.lowered",
            cell_label(spec, IT),
        ]
        quoted = by_cp[(0x201C, 0xE670, 0xE652, 0x2E)]
        assert names(document, quoted["glyphs"]) == [
            "quotedblleft",
            cell_label(spec, IT),
            cell_label(spec, TEA_FULL),
            "period",
        ]

    def test_a_stand_in_that_refuses_everything_leaves_two_marks_and_the_overlay(self, tmp_path):
        """With every piece refused, only a text of marks alone, which reaches no settlement, and the overlay's two letters witness anything."""
        spec, built, records, letters = self.marked(tmp_path)
        found, outcome = kern_inventory.build_inventory(
            spec, built, records, letters, STAMP, self.WORDS, self.TYPED, answers=[]
        )
        document = json.loads(found)
        assert dict(outcome.sources) == {"letters": 9, "ss10": 86}
        settled = [text for text in document["texts"] if document["configs"][text["config"]] == "default"]
        assert len(settled) == 9
        assert all(
            document["runes"][document["glyphs"][glyph]["rune"]].get("glyph")
            for text in settled
            for glyph in text["glyphs"]
        )

    def test_a_settled_break_no_facing_pair_holds_is_refused_naming_a_cell_no_table_minted(self, tmp_path):
        """A word the stand-in settles to a cell no table minted, the flipped ·No, breaks where no facing pair holds it, and the refusal labels the cell as `settle.cell_label` does."""
        spec, built, records, letters = self.marked(tmp_path)
        with pytest.raises(
            kern_inventory.KernInventoryError,
            match="E652:E666 breaks between qsTea.full and qsNo.flipped under default, which no facing pair holds",
        ):
            kern_inventory.build_inventory(
                spec,
                built,
                records,
                letters,
                STAMP,
                [(0xE652, 0xE666)],
                self.TYPED,
                answers=[(None, (0xE652, 0xE666), [TEA_FULL, NO_FLIPPED])],
            )
