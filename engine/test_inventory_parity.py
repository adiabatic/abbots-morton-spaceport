"""Parity of the kern inventory's crate build with the Python one (`engine/pipeline/inventory_parity.py`) where `engine/test_kern_inventory.py`'s fixture does not reach: a spec with kern glyphs, whose ladder runs over `kern_inventory.glyph_settle`, and the mini fixture settled through the kernel itself; and the harness's own behavior. These tests leave with the harness.

The marked alphabet is engine/test_kern_glyphs.py's, with every mark of its registry typed with a code point; its join rows break between every two of ·It, full ·Tea and looped ·No, and its head lists the three beside the run edge, the namer dot and a ZWNJ on either side, so every text the stand-in settles is one the tables hold.
"""

from __future__ import annotations

import dataclasses
import itertools
import json

import pytest

from engine.pipeline import conform, fixtures, geometry, inventory_parity, kern, kern_inventory, kernel_exec
from engine.pipeline.model import ss10_copy_name
from engine.test_kern_glyphs import MARKS, built_tables, load
from engine.test_kern import IT, NO_FLIPPED, NO_LOOP, TEA_FULL, realized

TYPED = {
    "period": 0x2E,
    "periodcentered": 0xB7,
    "periodcentered.lowered": 0xB7,
    "quotedblleft": 0x201C,
    "qsAngleParenLeft": 0xE66E,
}
LETTERS = {0xE670: IT, 0xE652: TEA_FULL, 0xE666: NO_LOOP, 0xB7: "periodcentered", 0x200C: "uni200C"}
WORDS = [
    (0x201C, 0xE670, 0xE652, 0x2E),
    (0xE670, 0xB7, 0xE670),
    (0xE652, 0x200C, 0xE666, 0xE66E),
    (0xE666, 0xB7, 0x200C, 0xE670),
]


def by_codepoint(texts, _config):
    """A stand-in for the kernel that knows letters and boundaries alone: a text of the code points `LETTERS` names settles to their slots, and any other is refused."""
    return [
        (
            [LETTERS[codepoint] for codepoint in text]
            if all(codepoint in LETTERS for codepoint in text)
            else None
        )
        for text in texts
    ]


def marked(tmp_path, rows=None):
    """The marked alphabet, its tables, its three letters' glyphs, every letter's ss10 copy and its resolution."""
    assert set(TYPED) == set(MARKS)
    spec = load(tmp_path)
    three = [IT, TEA_FULL, NO_LOOP]
    if rows is None:
        rows = [(left, right, "break") for left, right in itertools.product(three, three)]
    beside = {key: three for key in ("edge_before", "edge_after", "namer_dot_before", "namer_dot_after")}
    beside |= {"zwnj_before": three, "zwnj_after": three}
    tables = built_tables(spec, rows, beside)
    glyphs = realized(spec, set(three))
    copies = {name: ss10_copy_name(name) for name, rune in spec.runes.items() if rune.codepoint is not None}
    return spec, tables, glyphs, copies, kern.resolve(spec, tables, glyphs, copies)


class TestAMarkedSpec:
    def test_the_ladder_over_the_marks_builds_the_document_python_builds(self, tmp_path):
        """With every letter of the stand-in's settling, the ladder cuts texts at the marks, turns the namer dot into its glyph, lowered before ·It, and crosses ZWNJs, and the crate's document is Python's byte for byte."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        found = inventory_parity.compare(spec, resolution, tables, glyphs, copies, WORDS, by_codepoint, TYPED)
        sources = found.sources()
        assert {"manual", "letters", "zwnj"} <= set(sources), sources
        lowered = [
            text
            for text in found.texts
            if any(getattr(slot, "rune", None) == "periodcentered.lowered" for slot in text.slots)
        ]
        assert lowered, "some text draws the lowered namer dot"

    def test_a_stand_in_that_refuses_everything_leaves_two_marks_and_the_overlay(self, tmp_path):
        """With every piece refused, only a text of marks alone, which reaches no settlement, and the overlay's two letters witness anything, and the documents agree."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        found = inventory_parity.compare(
            spec, resolution, tables, glyphs, copies, WORDS, lambda texts, _config: [None] * len(texts), TYPED
        )
        assert set(found.sources()) <= {"letters", "ss10", "bare"}
        assert all(
            all(getattr(slot, "stance", None) == "#glyph" for slot in text.slots)
            for text in found.texts
            if text.source == "letters"
        )

    def test_a_settled_break_no_facing_pair_holds_is_refused_alike(self, tmp_path):
        """A word the stand-in settles to a cell no table minted, the flipped ·No, breaks where no facing pair holds it, and both refuse it with one message, the crate labeling the cell as Python does."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)

        def flipped(texts, config):
            return [
                [NO_FLIPPED if slot == NO_LOOP else slot for slot in slots] if slots is not None else None
                for slots in by_codepoint(texts, config)
            ]

        with pytest.raises(
            kern_inventory.KernInventoryError,
            match="E652:E666 breaks between qsTea.full and qsNo.flipped under default, which no facing pair holds",
        ):
            inventory_parity.compare(
                spec, resolution, tables, glyphs, copies, [(0xE652, 0xE666)], flipped, TYPED
            )


def test_the_mini_fixture_settled_through_the_kernel_builds_the_document_python_builds(tmp_path):
    """The mini fixture's tables built by the crate, its cells minted and its copies named as the build mints and names them, settled through the kernel on both sides (`kern_inventory.kernel_settle` for Python, the crate's walks for the crate) over a page of the mini alphabet's words: the documents agree byte for byte."""
    from engine.pipeline import run_build

    spec = fixtures.mini_spec()
    tables: dict[str, tuple] = {
        config: kernel_exec.build_tables(spec, conform.features_for_config(config))
        for config in ("default", "ss03")
    }
    glyphs = run_build.mint_cell_glyphs(spec, tables)
    copies = {
        name: copy
        for name, copy in run_build.mint_raw_glyphs(spec)[2].items()
        if geometry.isolated_cell(spec, name).entry is None
        and geometry.isolated_cell(spec, name).exit is None
    }
    resolution = kern.resolve(spec, tables, glyphs, copies)
    page = "<p>  ‌  </p>".encode()
    letters = [rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None]
    words = kern_inventory.manual_words({kern_inventory.MANUAL_PAGES[0]: page}, letters)
    assert words
    found = inventory_parity.compare(
        spec,
        resolution,
        tables,
        glyphs,
        copies,
        words,
        kern_inventory.kernel_settle(spec),
        kern_inventory.glyph_codepoints(spec),
        kernel=True,
    )
    assert found.texts and found.sources()


class TestTheHarness:
    def test_a_document_that_differs_is_named_by_its_first_differing_byte(self, tmp_path, monkeypatch):
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        crate = kern_inventory.inventory_by_crate

        def moved(*args, **kwargs):
            document, outcome = crate(*args, **kwargs)
            return document.replace(b'"ink_x":1', b'"ink_x":2'), outcome

        monkeypatch.setattr(kern_inventory, "inventory_by_crate", moved)
        with pytest.raises(inventory_parity.InventoryParityError, match="differ at byte"):
            inventory_parity.compare(spec, resolution, tables, glyphs, copies, WORDS, by_codepoint, TYPED)

    def test_counts_that_differ_are_named(self, tmp_path, monkeypatch):
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        crate = kern_inventory.inventory_by_crate

        def recounted(*args, **kwargs):
            document, outcome = crate(*args, **kwargs)
            return document, dataclasses.replace(outcome, settled=outcome.settled + 1)

        monkeypatch.setattr(kern_inventory, "inventory_by_crate", recounted)
        with pytest.raises(inventory_parity.InventoryParityError, match="Python counts"):
            inventory_parity.compare(spec, resolution, tables, glyphs, copies, WORDS, by_codepoint, TYPED)

    def test_a_refusal_on_one_side_alone_is_named(self, tmp_path, monkeypatch):
        spec, tables, glyphs, copies, resolution = marked(tmp_path)

        def refused(*_args, **_kwargs):
            raise kern_inventory.KernInventoryError("the crate refused")

        monkeypatch.setattr(kern_inventory, "inventory_by_crate", refused)
        with pytest.raises(inventory_parity.InventoryParityError, match="the crate raised"):
            inventory_parity.compare(spec, resolution, tables, glyphs, copies, WORDS, by_codepoint, TYPED)

    def test_the_crate_asking_a_text_python_never_settled_fails_the_comparison(self, tmp_path, monkeypatch):
        """The crate settles from what Python's ladder asked, and a text it asks beyond those fails its run, which the harness names."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        crate = kern_inventory.inventory_by_crate

        def fewer(*args, answers=None, **kwargs):
            return crate(*args, answers=list(answers or [])[1:], **kwargs)

        monkeypatch.setattr(kern_inventory, "inventory_by_crate", fewer)
        with pytest.raises(inventory_parity.InventoryParityError, match="the canned answers hold no answer"):
            inventory_parity.compare(spec, resolution, tables, glyphs, copies, WORDS, by_codepoint, TYPED)

    def test_the_fixture_refuses_a_spec_with_kern_glyphs(self, tmp_path):
        """`checking` cannot tell a settle `glyph_settle` wraps from one it does not, so it refuses a spec with kern glyphs, which `compare` takes directly."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        with inventory_parity.checking():
            with pytest.raises(inventory_parity.InventoryParityError, match="kern glyphs"):
                kern_inventory.find_witnesses(
                    spec, resolution, tables, glyphs, copies, [], by_codepoint, TYPED
                )

    def test_the_document_bytes_are_json_dumps_with_its_newline(self, tmp_path):
        """The bytes compared are `json.dumps(document, ensure_ascii=False, separators=(",", ":"))` and a newline, as `write_inventory` writes them: non-ASCII as itself and no spaces."""
        spec, tables, glyphs, copies, resolution = marked(tmp_path)
        stamp = {"tables": "t", "manual": "m"}
        document, _outcome = kern_inventory.inventory_by_crate(
            spec,
            tables,
            glyphs,
            copies,
            stamp,
            WORDS,
            TYPED,
            answers=[(None, (0xE670,), [IT])],
        )
        parsed = json.loads(document)
        assert document == (json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        assert "·It".encode() in document
