"""A hand-built mini ResolvedSpec over the real rune data.

Bitmaps, anchors, bindings, pairings, and policy records are transcribed from glyph_data/runes/*.yaml, so tests of settlement and realization can use these families' real geometry without depending on spec_load. spec_load is the real loader. When the two differ, report the difference instead of quietly editing either one to match.

Each rune transcribes spec_load's resolved output for this rune set, not the raw YAML. Left-facing family transparency (`expand_ligature_lefts` in `engine/spec-rs/src/resolve.rs`) is therefore applied throughout, over this fixture's own ligatures. A `when.left` or entry `from:` scope naming qsUtter also names qsDay_qsUtter. Adding a ligature to this fixture means updating the left-facing conditions of every rune already here.

There are two sets of ligatures. qsTea_qsOy forms unconditionally, so it tests the plain type-4 formation lookup. qsDay, qsUtter, qsLow, qsSee, and qsDay_qsUtter carry the late-formation guard's worked example, so the guard's FEA rows and the raw labels it changes can be tested without the loaded spec. That second set leaves out every policy record whose `when:` has a `then:` chain. A chained record opens a depth-3 or depth-4 window, and the mini spec stays at depth 2 so its table builds stay cheap; engine/test_conform.py's deep-slot tests use the real spec. The records that are kept carry their real YAML indices in `Provenance.path`, so gaps in the indices show which were left out. Apart from those chained records, a record is left out of `mini_spec` only where it is vacuous over its alphabet: without qsTea's full-baseline-entry refusal, ·Tea·Tea, ·Pea·Tea and an entered ·It·Tea would join, contradicting the rune files.

`mint_cosmetic_glyphs` and `mint_variation_glyphs` mint the cosmetic copies and the glyphs the variation sequences select from a spec alone, with no table, for the tests that build a font of their own (the compile's, read-back's, the cosmetic sets' and the sweep's, and Junior's). The build mints them in the build crate (`engine/build-rs/src/mint.rs`), and engine/test_glyph_chain_exec.py holds these to the crate's records over a kernel build of `mini_spec`.

`kern_resolution` decodes the kern stage's resolution in a glyph chain's answer into a `kern.KernResolution`, for the tests that hold the crate's resolution to `kern.resolve` and run the Python emitters' kern lookup over the crate's records, and for the emission fixtures' writer (`engine/build-rs/tests/fixtures/make_emit_fixtures.py`).

`midword_glyphs` gives the namer dot's mid-word glyphs the glyph files hold, as the build crate takes them for a build, for the tests that run the Python emitters over the whole font.

`emitted_order_tsv` and `emitted_context_tsv` write the shipped settlement order and a configuration's label context over tables held in memory, as the build crate writes them from the tables on disk, for the tests that hold the two to each other (engine/test_python_emitters.py).

`put_head` puts a windows head in place, for the tests that write an output's parts themselves.

`synthetic_spec` and `prospect_spec` are a different kind of fixture: three and four invented letters with no rendered geometry, each built to isolate one ranking stage that the real records leave unexercised. They live here because the crate has matching fixtures (`ranking_spec` and `prospect_spec` in `engine.rs`) and because several test modules settle them.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from engine.pipeline import geometry, minting, row_delta, surface
from engine.pipeline.model import (
    Bitmap,
    BoundaryToken,
    CellBinding,
    CellId,
    Condition,
    FamilyInfo,
    FeatureInfo,
    GlyphRecord,
    Pairing,
    Pairings,
    Policy,
    PolicyRecord,
    Provenance,
    ResolvedSpec,
    Rune,
    ScriptRegistry,
    Stance,
    Stub,
    Surface,
    SurfaceRow,
    Unlock,
    When,
    cosmetic_copies,
)
from engine.pipeline.settle import cell_label

PIXEL = 50
INK_X_OFFSET = 1


def _prov(file: str, path: str) -> Provenance:
    return Provenance(file=file, path=path)


_IT_FILE = "glyph_data/runes/qsIt.yaml"
_TEA_FILE = "glyph_data/runes/qsTea.yaml"
_PEA_FILE = "glyph_data/runes/qsPea.yaml"
_MAY_FILE = "glyph_data/runes/qsMay.yaml"
_OY_FILE = "glyph_data/runes/qsOy.yaml"
_DAY_FILE = "glyph_data/runes/qsDay.yaml"
_UTTER_FILE = "glyph_data/runes/qsUtter.yaml"
_LOW_FILE = "glyph_data/runes/qsLow.yaml"
_SEE_FILE = "glyph_data/runes/qsSee.yaml"
_DAY_UTTER_FILE = "glyph_data/runes/qsDay_qsUtter.yaml"

_IT_BAR = Bitmap(("#",) * 6)
_TEA_BAR = Bitmap(("#",) * 9)
_TEA_HALF = Bitmap(("#", "#", "#", "#", " ", " ", " ", " ", " "))
_PEA_FULL = Bitmap((" ## ", "#  #", "#  #", "   #", "   #", "   #", "   #", "   #", "   #"))
_PEA_HALF = Bitmap((" ## ", "#  #", "#  #", "    ", "    ", "    ", "    ", "    ", "    "))
_PEA_HALF_BOTH_DIPS = Bitmap((" ## ", "#  #", "#  #", "#  #", "    ", "    ", "    ", "    ", "    "))
_MAY_LOOP = Bitmap(
    ("   ##", "  #  ", "  #  ", " #   ", " #   ", "#### ", " #  #", " #  #", "  ## "), y_offset=-3
)
_MAY_PULLED_BACK = Bitmap(
    ("   # ", "  #  ", "  #  ", " #   ", " #   ", "#### ", " #  #", " #  #", "  ## "), y_offset=-3
)
_MAY_PULLED_BACK_STUBLESS = Bitmap(
    ("  # ", " #  ", " #  ", "#   ", "#   ", "### ", "#  #", "#  #", " ## "), y_offset=-3
)
_MAY_GROUNDED = Bitmap(("  ##", " #  ", " #  ", "#   ", "#   ", "# ##", "#  #", "#  #", " ## "), y_offset=-3)
_MAY_PULLED_BACK_GROUNDED = Bitmap(
    ("  # ", " #  ", " #  ", "#   ", "#   ", "# ##", "#  #", "#  #", " ## "), y_offset=-3
)
_OY_LOOP = Bitmap((" ###    ", "#  ##   ", "#  # #  ", " ##   # ", "       #", "       #"))
_OY_OPEN_LEFT = Bitmap(("##   ", "  #  ", " # # ", "  # #", "    #", "    #"))
_TEA_OY = Bitmap(
    (
        "   #    ",
        "   #    ",
        "   #    ",
        " ####   ",
        "#  # #  ",
        "#  #  # ",
        " ##    #",
        "       #",
        "       #",
    )
)

_DAY_FULL = Bitmap(("#   ", "#   ", "#   ", "#   ", "#   ", "#  #", "# # ", "##  ", "#   "), y_offset=-3)
_DAY_HALF = Bitmap(("    ", "    ", "    ", "    ", "    ", "#  #", "# # ", "##  ", "#   "), y_offset=-3)
_UTTER_MONO = Bitmap(("   ##", "  #  ", " #   ", " #   ", "#    ", "#    "))
_UTTER_ALTERNATE = Bitmap(("  ## ", " #   ", "#    ", "#    ", " #   ", "  ###"))
_UTTER_REACHES_WAY_BACK = Bitmap(("##### ", "  #   ", " #    ", " #    ", "  #   ", "   ###"))
_LOW_SOLE = Bitmap(("    #", "    #", "   # ", " ##  ", "   # ", "###  "))
_SEE_NORMAL = Bitmap(("   ##", "  #  ", " #   ", " #   ", "  #  ", "  #  ", "   # ", "   # ", "###  "))
_SEE_CURLED_OVER = Bitmap(
    ("   ## ", "  #  #", " #   #", " #    ", "  #   ", "  #   ", "   #  ", "   #  ", "###   ")
)
_SEE_STRAIGHTER = Bitmap(("  #", " # ", "#  ", "#  ", " # ", " # ", "  #", "  #", " # "))
_SEE_STRAIGHTEST = Bitmap(("  #", " # ", "#  ", "#  ", " # ", " # ", "  #", "  #", "  #"))
_DAY_UTTER_FULL = Bitmap(
    ("#    ##", "#   #  ", "#  #   ", "#  #   ", "# #    ", "# #    ", "##     ", "##     ", "#      "),
    y_offset=-3,
)
_DAY_UTTER_HALF = Bitmap(
    (
        "     ###",
        "    #   ",
        "   #    ",
        "   #    ",
        "  #     ",
        "# #     ",
        "##      ",
        "##      ",
        "#       ",
    ),
    y_offset=-3,
)

_HALVES = Condition(klass=("halves-that-exit-at-x-height",))


def _it() -> Rune:
    surface = Surface(
        entries={
            "baseline": SurfaceRow("baseline", x=0, stroke="vertical"),
            "x-height": SurfaceRow("x-height", x=0, stroke="vertical"),
        },
        exits={
            "baseline": SurfaceRow("baseline", x=1, stroke="vertical", unjoined="safe"),
            "x-height": SurfaceRow("x-height", x=1, stroke="vertical", unjoined="safe"),
        },
        pairings=Pairings(
            only=(
                Pairing("x-height", "baseline"),
                Pairing("x-height", "none"),
                Pairing("baseline", "x-height"),
                Pairing("baseline", "none"),
                Pairing("none", "x-height"),
                Pairing("none", "baseline"),
                Pairing("none", "none"),
            )
        ),
        unlocks=(
            Unlock(
                feature="ss04",
                pairing=Pairing("baseline", "baseline"),
                when=When(
                    left=Condition(family=("qsDay",)),
                    right=Condition(except_=(Condition(family=("qsDay",)),)),
                ),
                provenance=_prov(_IT_FILE, "stances.sole.surface.unlocks[0]"),
            ),
        ),
    )
    policy = Policy(
        order=("sole",),
        refuse=(
            PolicyRecord(
                kind="refuse",
                entry="x-height",
                when=When(left=Condition(family=("qsIt",))),
                provenance=_prov(_IT_FILE, "policy.refuse[0]"),
            ),
            PolicyRecord(
                kind="refuse",
                stance="sole",
                exit="x-height",
                when=When(right=Condition(family=("qsDay",))),
                provenance=_prov(_IT_FILE, "policy.refuse[1]"),
            ),
            PolicyRecord(
                kind="refuse",
                stance="sole",
                exit="baseline",
                when=When(self_entry="none", right=Condition(family=("qsTea", "qsRoe", "qsIt"))),
                why="Two adjacent verticals joined at the baseline render as one extra-thick stroke.",
                provenance=_prov(_IT_FILE, "policy.refuse[5]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="sole",
                entry="x-height",
                by=1,
                when=When(
                    left=Condition(
                        klass=("halves-that-exit-at-x-height",),
                        except_=(Condition(family=("qsPea",)),),
                        joined_at="x-height",
                    )
                ),
                provenance=_prov(_IT_FILE, "policy.extend[0]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="sole",
                exit="baseline",
                by=1,
                when=When(self_entry="live"),
                provenance=_prov(_IT_FILE, "policy.extend[2]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="sole",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsZoo", "qsJai", "qsCheer", "qsOwe"))),
                provenance=_prov(_IT_FILE, "policy.extend[5]"),
            ),
        ),
        groups={
            "utter-both-sides-baseline-vetoes": frozenset({"qsDay", "qsZoo", "qsShe", "qsYe", "qsOwe"}),
        },
    )
    return Rune(
        name="qsIt",
        codepoint=0xE670,
        ductus={"sole": "- Either written from top to bottom or bottom to top."},
        stances={"sole": Stance("sole", motion="sole", bitmap=_IT_BAR, surface=surface)},
        policy=policy,
    )


def _tea() -> Rune:
    full = Stance(
        "full",
        motion="full",
        bitmap=_TEA_BAR,
        surface=Surface(
            entries={
                "baseline": SurfaceRow("baseline", x=0, stroke="vertical"),
                "top": SurfaceRow("top", x=0, stroke="vertical"),
            },
            exits={"baseline": SurfaceRow("baseline", x=1, stroke="vertical", unjoined="safe")},
            pairings=Pairings(never=(Pairing("baseline", "baseline"),)),
            unlocks=(
                Unlock(
                    feature="ss05",
                    pairing=Pairing("baseline", "baseline"),
                    when=When(left=Condition(family=("qsEt",))),
                    provenance=_prov(_TEA_FILE, "stances.full.surface.unlocks[0]"),
                ),
                Unlock(
                    feature="ss02",
                    entry="x-height",
                    when=When(left=Condition(family=("qsI",))),
                    provenance=_prov(_TEA_FILE, "stances.full.surface.unlocks[1]"),
                ),
            ),
        ),
    )
    half = Stance(
        "half",
        motion="half",
        traits=("half",),
        bitmap=_TEA_HALF,
        surface=Surface(
            entries={
                "x-height": SurfaceRow("x-height", x=0, stroke="vertical", scope=(_HALVES,)),
                "top": SurfaceRow("top", x=0, selectable=False),
            },
            exits={"x-height": SurfaceRow("x-height", x=1, stroke="vertical", unjoined="safe")},
            pairings=Pairings(never=(Pairing("x-height", "x-height"),)),
            unlocks=(
                Unlock(
                    feature="ss03",
                    entry="x-height",
                    when=When(
                        left=Condition(
                            family=(
                                "qsMay",
                                "qsLow",
                                "qsI",
                                "qsAh",
                                "qsUtter",
                                "qsOut",
                                "qsOwe",
                                "qsFoot",
                                "qsDay_qsUtter",
                            ),
                            joined_at="x-height",
                        )
                    ),
                    provenance=_prov(_TEA_FILE, "stances.half.surface.unlocks[0]"),
                ),
            ),
        ),
    )
    policy = Policy(
        order=("full", "half"),
        refuse=(
            # Full ·Tea does not enter at the baseline after these letters. Without this refusal the ·Tea·Tea, ·Pea·Tea, and entered-·It·Tea windows settle differently inside the alphabet.
            PolicyRecord(
                kind="refuse",
                stance="full",
                entry="baseline",
                when=When(
                    left=Condition(family=("qsPea", "qsTea", "qsYe", "qsHe", "qsExam", "qsIt", "qsEat"))
                ),
                provenance=_prov(_TEA_FILE, "policy.refuse[0]"),
            ),
            PolicyRecord(
                kind="refuse",
                stance="full",
                exit="baseline",
                when=When(right=Condition(family=("qsThaw", "qsExcite", "qsExam", "qsIt"))),
                provenance=_prov(_TEA_FILE, "policy.refuse[2]"),
            ),
            PolicyRecord(
                kind="refuse",
                stance="half",
                entry="x-height",
                when=When(right=Condition(family=("qsTea",))),
                provenance=_prov(_TEA_FILE, "policy.refuse[3]"),
            ),
            PolicyRecord(
                kind="refuse",
                stance="half",
                exit="x-height",
                when=When(right=Condition(family=("qsTea", "qsFee", "qsCheer", "qsYe", "qsOwe", "qsFoot"))),
                provenance=_prov(_TEA_FILE, "policy.refuse[5]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="half",
                entry="x-height",
                by=1,
                when=When(left=Condition(klass=("halves-that-exit-at-x-height",), joined_at="x-height")),
                provenance=_prov(_TEA_FILE, "policy.extend[2]"),
            ),
        ),
        contract=(
            PolicyRecord(
                kind="contract",
                stance="half",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsZoo",))),
                provenance=_prov(_TEA_FILE, "policy.contract[0]"),
            ),
        ),
    )
    return Rune(
        name="qsTea",
        codepoint=0xE652,
        ductus={"full": "draft", "half": "draft"},
        stances={"full": full, "half": half},
        policy=policy,
    )


def _pea() -> Rune:
    full = Stance(
        "full",
        motion="full",
        bitmap=_PEA_FULL,
        surface=Surface(
            entries={
                "y6": SurfaceRow("y6", x=0, stroke="vertical"),
                "x-height": SurfaceRow(
                    "x-height",
                    x=0,
                    stroke="vertical",
                    stub=Stub(cols=(0,), inks_when="joined"),
                    scope=(
                        Condition(family=("qsMay",), joined_at="x-height"),
                        Condition(family=("qsUtter", "qsDay_qsUtter"), joined_at="x-height"),
                    ),
                ),
                "baseline": SurfaceRow(
                    "baseline",
                    x=3,
                    stroke="vertical",
                    scope=(Condition(family=("qsEt",)), Condition(family=("qsAwe",))),
                ),
            },
            exits={"baseline": SurfaceRow("baseline", x=4, stroke="vertical", unjoined="safe")},
            pairings=Pairings(never=(Pairing("baseline", "baseline"),)),
        ),
    )
    half = Stance(
        "half",
        motion="half",
        traits=("half",),
        bitmap=_PEA_HALF,
        bitmaps={"half-dips-both-sides": _PEA_HALF_BOTH_DIPS},
        surface=Surface(
            entries={
                "y6": SurfaceRow("y6", x=0, stroke="vertical"),
                "x-height": SurfaceRow(
                    "x-height",
                    x=0,
                    stroke="vertical",
                    stub=Stub(cols=(0,), inks_when="joined"),
                    scope=(
                        Condition(family=("qsMay",), joined_at="x-height"),
                        Condition(family=("qsUtter", "qsDay_qsUtter"), joined_at="x-height"),
                    ),
                ),
            },
            exits={
                "y6": SurfaceRow(
                    "y6", x=4, stroke="vertical", unjoined="safe", scope=(Condition(family=("qsPea",)),)
                ),
                "x-height": SurfaceRow(
                    "x-height",
                    x=4,
                    ink_y=6,
                    stroke="vertical",
                    unjoined="safe",
                    stub=Stub(cols=(3,), inks_when="joined"),
                    scope=(
                        Condition(
                            klass=("can-enter-at-x-height",),
                            except_=(Condition(family=("qsTea", "qsDay", "qsFee", "qsYe", "qsOwe")),),
                        ),
                    ),
                ),
            },
            pairings=Pairings(never=(Pairing("x-height", "y6"),)),
            cells=(
                CellBinding(
                    entry="x-height",
                    exit="x-height",
                    bitmap="half-dips-both-sides",
                    provenance=_prov(_PEA_FILE, "stances.half.surface.cells[0]"),
                ),
            ),
        ),
    )
    policy = Policy(
        order=("full", "half"),
        refuse=(
            PolicyRecord(
                kind="refuse",
                stance="full",
                exit="baseline",
                when=When(
                    right=Condition(
                        family=(
                            "qsZoo",
                            "qsCheer",
                            "qsJay",
                            "qsNo",
                            "qsRoe",
                            "qsLlan",
                            "qsIt",
                            "qsEt",
                            "qsEight",
                            "qsAwe",
                            "qsOx",
                            "qsFoot",
                        )
                    )
                ),
                why="These join ·Pea through the half motion's x-height dip instead.",
                provenance=_prov(_PEA_FILE, "policy.refuse[0]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="full",
                entry="x-height",
                by=1,
                when=When(left=Condition(klass=("halves-that-exit-at-x-height",), joined_at="x-height")),
                provenance=_prov(_PEA_FILE, "policy.extend[0]"),
            ),
        ),
    )
    return Rune(
        name="qsPea",
        codepoint=0xE650,
        ductus={"full": "draft", "half": "draft"},
        stances={"full": full, "half": half},
        policy=policy,
    )


def _may() -> Rune:
    loop = Stance(
        "loop",
        motion="loop",
        bitmap=_MAY_LOOP,
        bitmaps={"pulled-back": _MAY_PULLED_BACK, "pulled-back-stubless": _MAY_PULLED_BACK_STUBLESS},
        surface=Surface(
            entries={
                "baseline": SurfaceRow("baseline", x=0, stroke="horizontal"),
                "x-height": SurfaceRow(
                    "x-height",
                    x=3,
                    stroke="horizontal",
                    joined="pulled-back",
                    scope=(
                        Condition(family=("qsI",)),
                        Condition(family=("qsAh",)),
                        Condition(family=("qsUtter", "qsDay_qsUtter")),
                    ),
                ),
            },
            exits={"x-height": SurfaceRow("x-height", x=5, stroke="horizontal", unjoined="pulled-back")},
            pairings=Pairings(never=(Pairing("baseline", "baseline"), Pairing("x-height", "x-height"))),
            cells=(
                CellBinding(
                    entry="x-height",
                    exit="x-height-unjoined",
                    bitmap="pulled-back",
                    provenance=_prov(_MAY_FILE, "stances.loop.surface.cells[0]"),
                ),
            ),
        ),
    )
    grounded = Stance(
        "grounded-loop",
        motion="grounded-loop",
        bitmap=_MAY_GROUNDED,
        bitmaps={"pulled-back-grounded": _MAY_PULLED_BACK_GROUNDED},
        surface=Surface(
            entries={
                "x-height": SurfaceRow(
                    "x-height",
                    x=3,
                    stroke="horizontal",
                    joined="pulled-back-grounded",
                    joined_x=2,
                    scope=(
                        Condition(family=("qsI",)),
                        Condition(family=("qsAh",)),
                        Condition(family=("qsUtter", "qsDay_qsUtter")),
                    ),
                ),
            },
            exits={"baseline": SurfaceRow("baseline", x=4, stroke="horizontal")},
        ),
    )
    policy = Policy(
        order=("loop", "grounded-loop"),
        refuse=(
            PolicyRecord(
                kind="refuse",
                stance="grounded-loop",
                exit="baseline",
                when=When(
                    right=Condition(
                        family=(
                            "qsTea",
                            "qsDay",
                            "qsZoo",
                            "qsHe",
                            "qsNo",
                            "qsRoe",
                            "qsIt",
                            "qsEat",
                            "qsUtter",
                            "qsOoze",
                        )
                    )
                ),
                why="These never receive ·May's baseline exit.",
                provenance=_prov(_MAY_FILE, "policy.refuse[0]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="loop",
                exit="x-height",
                by=1,
                ok=(1, 1),
                when=When(right=Condition(family=("qsDay", "qsFee", "qsJai", "qsJay", "qsRoe", "qsIt"))),
                provenance=_prov(_MAY_FILE, "policy.extend[0]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="loop",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsTea",)), feature="ss03"),
                provenance=_prov(_MAY_FILE, "policy.extend[1]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="loop",
                exit="x-height",
                by=1,
                when=When(self_entry="live"),
                provenance=_prov(_MAY_FILE, "policy.extend[2]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="loop",
                entry="baseline",
                by=1,
                when=When(
                    left=Condition(
                        family=("qsPea", "qsTea", "qsTea_qsOy", "qsYe", "qsHe", "qsIt"),
                        joined_at="baseline",
                    )
                ),
                provenance=_prov(_MAY_FILE, "policy.extend[3]"),
            ),
        ),
        contract=(
            PolicyRecord(
                kind="contract",
                stance="loop",
                entry="x-height",
                bind="pulled-back-stubless",
                when=When(left=Condition(family=("qsFee",), joined_at="x-height")),
                why="·Fee's long reach-over absorbs the baseline stub.",
                provenance=_prov(_MAY_FILE, "policy.contract[0]"),
            ),
        ),
    )
    return Rune(
        name="qsMay",
        codepoint=0xE665,
        ductus={"loop": "draft", "grounded-loop": "draft"},
        stances={"loop": loop, "grounded-loop": grounded},
        policy=policy,
    )


def _oy() -> Rune:
    loop = Stance(
        "sole",
        motion="sole",
        bitmap=_OY_LOOP,
        bitmaps={"open-on-the-left": _OY_OPEN_LEFT},
        surface=Surface(
            entries={
                "x-height": SurfaceRow(
                    "x-height",
                    x=0,
                    stroke="horizontal",
                    joined="open-on-the-left",
                    scope=(Condition(family=("qsMay",), joined_at="x-height"),),
                ),
            },
            exits={"baseline": SurfaceRow("baseline", x=8, stroke="vertical", unjoined="safe")},
            cells=(
                CellBinding(
                    entry="x-height",
                    exit="baseline",
                    bitmap="open-on-the-left",
                    exit_x=5,
                    provenance=_prov(_OY_FILE, "stances.sole.surface.cells[0]"),
                ),
            ),
        ),
    )
    return Rune(
        name="qsOy",
        codepoint=0xE679,
        ductus={"sole": "draft"},
        stances={"sole": loop},
        policy=Policy(order=("sole",)),
    )


def _tea_oy() -> Rune:
    stance = Stance(
        "sole",
        motion="sole",
        bitmap=_TEA_OY,
        surface=Surface(
            entries={},
            exits={"baseline": SurfaceRow("baseline", x=8, stroke="vertical", unjoined="safe")},
        ),
    )
    return Rune(
        name="qsTea_qsOy",
        sequence=("qsTea", "qsOy"),
        ductus={"sole": "draft"},
        stances={"sole": stance},
        policy=Policy(order=("sole",)),
    )


def _day() -> Rune:
    full = Stance(
        "full",
        motion="full",
        bitmap=_DAY_FULL,
        surface=Surface(
            entries={"x-height": SurfaceRow("x-height", x=0, stroke="vertical")},
            exits={"baseline": SurfaceRow("baseline", x=4, stroke="diagonal")},
        ),
    )
    half = Stance(
        "half",
        motion="half",
        traits=("half",),
        bitmap=_DAY_HALF,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="diagonal")},
            exits={"baseline": SurfaceRow("baseline", x=4, stroke="diagonal")},
        ),
    )
    policy = Policy(
        order=("full", "half"),
        refuse=(
            PolicyRecord(
                kind="refuse",
                entry="baseline",
                when=When(left=Condition(family=("qsWay",))),
                provenance=_prov(_DAY_FILE, "policy.refuse[0]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                entry="baseline",
                by=1,
                when=When(left=Condition(family=("qsTea", "qsYe"))),
                provenance=_prov(_DAY_FILE, "policy.extend[0]"),
            ),
        ),
    )
    return Rune(
        name="qsDay",
        codepoint=0xE653,
        ductus={"full": "draft", "half": "draft"},
        stances={"full": full, "half": half},
        policy=policy,
    )


def _utter() -> Rune:
    mono = Stance(
        "mono",
        motion="mono",
        bitmap=_UTTER_MONO,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="vertical")},
            exits={"x-height": SurfaceRow("x-height", x=5, stroke="horizontal")},
        ),
    )
    alternate = Stance(
        "alternate",
        motion="alternate",
        traits=("alt",),
        bitmap=_UTTER_ALTERNATE,
        bitmaps={"reaches-way-back": _UTTER_REACHES_WAY_BACK},
        surface=Surface(
            entries={
                "x-height": SurfaceRow(
                    "x-height",
                    x=0,
                    stroke="horizontal",
                    joined="reaches-way-back",
                    scope=(Condition(family=("qsFee", "qsMay", "qsNo", "qsUtter", "qsDay_qsUtter")),),
                ),
            },
            exits={"baseline": SurfaceRow("baseline", x=5, stroke="horizontal")},
            cells=(
                CellBinding(
                    entry="x-height",
                    exit="baseline",
                    bitmap="reaches-way-back",
                    exit_x=6,
                    provenance=_prov(_UTTER_FILE, "stances.alternate.surface.cells[0]"),
                ),
            ),
            require=("exit",),
        ),
    )
    policy = Policy(
        order=("mono", "alternate"),
        refuse=(
            PolicyRecord(
                kind="refuse",
                exit="baseline",
                when=When(right=Condition(family=("qsYe", "qsHe", "qsRoe", "qsUtter"))),
                provenance=_prov(_UTTER_FILE, "policy.refuse[0]"),
            ),
            PolicyRecord(
                kind="refuse",
                exit="baseline",
                when=When(left=Condition(is_token="boundary"), right=Condition(family=("qsNo",))),
                why="“un-”, as a prefix, should not use the alternate ·Utter. It says so in The Manual, on page 21.",
                provenance=_prov(_UTTER_FILE, "policy.refuse[1]"),
            ),
            PolicyRecord(
                kind="refuse",
                exit="x-height",
                when=When(
                    left=Condition(family=("qsJai",), joined_at="none"),
                    right=Condition(family=("qsUtter",)),
                ),
                provenance=_prov(_UTTER_FILE, "policy.refuse[2]"),
            ),
        ),
        prefer=(
            PolicyRecord(
                kind="prefer",
                cell={"exit": "baseline"},
                when=When(self_entry="none", right=Condition(family=("qsMay",))),
                why="A bare ·Utter before ·May keeps the alternate baseline join; the mono x-height reach into a pulled-back ·May wins only when it buys a better join, as before ·May·May where the grounded ·May carries the chain on at the baseline.",
                provenance=_prov(_UTTER_FILE, "policy.prefer[1]"),
            ),
            PolicyRecord(
                kind="prefer",
                cell={"exit": "baseline"},
                over={"entry": "baseline"},
                when=When(right=Condition(family=("qsLow",))),
                why="Claude figured that this would be the best (least disruptive) way to have `·Day | ·Utter.alt ~b~ ·Low` happen; The Manual requires this",
                provenance=_prov(_UTTER_FILE, "policy.prefer[2]"),
            ),
            PolicyRecord(
                kind="prefer",
                cell={"entry": "x-height"},
                when=When(left=Condition(joined_at="x-height"), right=Condition(family=("qsMay",))),
                why="if `·Utter.alt ~b~ ·May` works, then `·No ~x~ ·Utter.alt ~b~ ·May` should work too; we should have an ·Utter.alt that can connect to the previous letter at the x-height",
                provenance=_prov(_UTTER_FILE, "policy.prefer[5]"),
            ),
            PolicyRecord(
                kind="prefer",
                cell={"entry": "baseline"},
                over={"entry": "x-height"},
                when=When(left=Condition(family=("qsNo",)), right=Condition(family=("qsNo", "qsIt"))),
                why="I would rather have ·Utter.!alt here when the letters around it can connect at either the baseline or x-height and don’t look better or worse one way or the other\n",
                provenance=_prov(_UTTER_FILE, "policy.prefer[6]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsBay", "qsGay", "qsThey", "qsFee"))),
                provenance=_prov(_UTTER_FILE, "policy.extend[0]"),
            ),
            PolicyRecord(
                kind="extend",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsTea",)), feature="ss03"),
                provenance=_prov(_UTTER_FILE, "policy.extend[1]"),
            ),
        ),
    )
    return Rune(
        name="qsUtter",
        codepoint=0xE67A,
        ductus={"mono": "draft", "alternate": "draft"},
        stances={"mono": mono, "alternate": alternate},
        policy=policy,
    )


def _low() -> Rune:
    sole = Stance(
        "sole",
        motion="sole",
        bitmap=_LOW_SOLE,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="horizontal")},
            exits={"x-height": SurfaceRow("x-height", x=5, stroke="vertical")},
        ),
    )
    policy = Policy(
        order=("sole",),
        extend=(
            PolicyRecord(
                kind="extend",
                entry="baseline",
                by=1,
                when=When(left=Condition(family=("qsSee",))),
                provenance=_prov(_LOW_FILE, "policy.extend[0]"),
            ),
            PolicyRecord(
                kind="extend",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsFee",))),
                provenance=_prov(_LOW_FILE, "policy.extend[1]"),
            ),
            PolicyRecord(
                kind="extend",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsTea",)), feature="ss03"),
                provenance=_prov(_LOW_FILE, "policy.extend[2]"),
            ),
        ),
    )
    return Rune(
        name="qsLow",
        codepoint=0xE667,
        ductus={"sole": "draft"},
        stances={"sole": sole},
        policy=policy,
    )


def _see() -> Rune:
    normal = Stance(
        "normal",
        motion="normal",
        bitmap=_SEE_NORMAL,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="horizontal")},
            exits={"top": SurfaceRow("top", x=5, stroke="horizontal")},
        ),
    )
    curled_over = Stance(
        "curled-over",
        motion="curled-over",
        bitmap=_SEE_CURLED_OVER,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="horizontal")},
            exits={"y6": SurfaceRow("y6", x=6, stroke="vertical")},
        ),
    )
    straighter = Stance(
        "straighter",
        motion="straighter",
        bitmap=_SEE_STRAIGHTER,
        surface=Surface(
            exits={
                "baseline": SurfaceRow(
                    "baseline",
                    x=2,
                    stroke="diagonal",
                    scope=(Condition(family=("qsLow", "qsAt", "qsOut", "qsOut_qsTea")),),
                ),
            },
        ),
    )
    straightest = Stance(
        "straightest",
        motion="straightest",
        bitmap=_SEE_STRAIGHTEST,
        surface=Surface(
            exits={
                "baseline": SurfaceRow(
                    "baseline", x=3, stroke="vertical", scope=(Condition(family=("qsOoze",)),)
                ),
            },
        ),
    )
    policy = Policy(
        order=("normal", "curled-over", "straighter", "straightest"),
        refuse=(
            PolicyRecord(
                kind="refuse",
                entry="baseline",
                when=When(left=Condition(family=("qsYe",))),
                provenance=_prov(_SEE_FILE, "policy.refuse[0]"),
            ),
        ),
        prefer=(
            PolicyRecord(
                kind="prefer",
                cell={"entry": "none", "exit": "baseline"},
                over={"entry": "baseline", "exit": "none"},
                when=When(
                    left=Condition(klass=("can-exit-at-baseline",), except_=(Condition(family=("qsIt",)),)),
                    right=Condition(family=("qsLow", "qsAt", "qsOut", "qsOut_qsTea", "qsOoze")),
                ),
                provenance=_prov(_SEE_FILE, "policy.prefer[0]"),
            ),
        ),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="straighter",
                exit="baseline",
                by=2,
                when=When(right=Condition(family=("qsLow",))),
                provenance=_prov(_SEE_FILE, "policy.extend[0]"),
            ),
        ),
    )
    return Rune(
        name="qsSee",
        codepoint=0xE65A,
        ductus={
            "normal": "draft",
            "curled-over": "draft",
            "straighter": "draft",
            "straightest": "draft",
        },
        stances={
            "normal": normal,
            "curled-over": curled_over,
            "straighter": straighter,
            "straightest": straightest,
        },
        policy=policy,
    )


def _day_utter() -> Rune:
    full = Stance(
        "full",
        motion="full",
        bitmap=_DAY_UTTER_FULL,
        surface=Surface(
            entries={"x-height": SurfaceRow("x-height", x=0, stroke="vertical")},
            exits={"x-height": SurfaceRow("x-height", x=7, stroke="horizontal")},
        ),
    )
    half = Stance(
        "half",
        motion="half",
        traits=("half",),
        bitmap=_DAY_UTTER_HALF,
        surface=Surface(
            entries={"baseline": SurfaceRow("baseline", x=0, stroke="diagonal")},
            exits={"x-height": SurfaceRow("x-height", x=8, stroke="horizontal")},
        ),
    )
    policy = Policy(
        order=("full", "half"),
        extend=(
            PolicyRecord(
                kind="extend",
                stance="full",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsFee",))),
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[0]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="full",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsTea",)), feature="ss03"),
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[1]"),
            ),
            PolicyRecord(
                kind="extend",
                entry="baseline",
                by=1,
                when=When(
                    left=Condition(family=("qsTea", "qsYe")),
                    right=Condition(except_=(Condition(family=("qsFee",)),)),
                ),
                why="I want the shorter ·Tea·Day (lack of) extension in the old way",
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[2]"),
            ),
            PolicyRecord(
                kind="extend",
                entry="baseline",
                by=1,
                when=When(
                    left=Condition(family=("qsTea", "qsYe")),
                    right=Condition(family=("qsFee",)),
                    self_exit="none",
                ),
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[3]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="half",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsFee",))),
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[4]"),
            ),
            PolicyRecord(
                kind="extend",
                stance="half",
                exit="x-height",
                by=1,
                when=When(right=Condition(family=("qsTea",)), feature="ss03"),
                provenance=_prov(_DAY_UTTER_FILE, "policy.extend[5]"),
            ),
        ),
    )
    return Rune(
        name="qsDay_qsUtter",
        sequence=("qsDay", "qsUtter"),
        ductus={"full": "draft", "half": "draft"},
        stances={"full": full, "half": half},
        policy=policy,
    )


def _registry() -> ScriptRegistry:
    return ScriptRegistry(
        heights={"baseline": 0, "x-height": 5, "y6": 6, "top": 8},
        boundary_tokens={
            "space": BoundaryToken(0x0020, splits_runs=True),
            "zwnj": BoundaryToken(0x200C, splits_runs=True),
            "namer-dot": BoundaryToken(0x00B7, splits_runs=False),
        },
        features={
            "ss02": FeatureInfo("capability", "·Tea x-height entry after ·I"),
            "ss03": FeatureInfo("capability", "x-height exiters reach half-·Tea"),
            "ss04": FeatureInfo("capability", "·It joins at the baseline on both sides after ·Day"),
            "ss05": FeatureInfo("capability", "·Tea both-baseline after ·Et"),
            "ss07": FeatureInfo("capability", "·Owe joins a following ·Day at the x-height"),
            "ss08": FeatureInfo("taste", "a set no unlock row names"),
            "ss10": FeatureInfo("taste", "isolated forms overlay", overlay="isolated"),
        },
        interactions=(("ss02", "ss03"), ("ss02", "ss03", "ss05")),
        predicate_classes={
            "halves-that-exit-at-x-height": frozenset({"qsPea", "qsTea", "qsDay_qsUtter"}),
            "can-enter-at-baseline": frozenset(
                {"qsPea", "qsTea", "qsDay", "qsDay_qsUtter", "qsSee", "qsMay", "qsLow", "qsIt", "qsUtter"}
            ),
            "can-enter-at-x-height": frozenset(
                {"qsPea", "qsTea", "qsDay", "qsDay_qsUtter", "qsMay", "qsIt", "qsOy", "qsUtter"}
            ),
            "can-exit-at-baseline": frozenset(
                {
                    "qsPea",
                    "qsTea",
                    "qsTea_qsOy",
                    "qsDay",
                    "qsSee",
                    "qsMay",
                    "qsIt",
                    "qsOy",
                    "qsUtter",
                }
            ),
            "can-exit-at-x-height": frozenset(
                {"qsPea", "qsTea", "qsDay_qsUtter", "qsMay", "qsLow", "qsIt", "qsUtter"}
            ),
            "talls": frozenset({"qsPea", "qsTea", "qsSee"}),
            "shorts": frozenset({"qsLow", "qsIt", "qsOy", "qsUtter"}),
            "deeps": frozenset({"qsDay", "qsMay"}),
        },
        families={
            "qsPea": FamilyInfo(codepoint=0xE650),
            "qsTea": FamilyInfo(codepoint=0xE652),
            "qsTea_qsOy": FamilyInfo(sequence=("qsTea", "qsOy")),
            "qsDay": FamilyInfo(codepoint=0xE653),
            "qsDay_qsUtter": FamilyInfo(sequence=("qsDay", "qsUtter")),
            "qsSee": FamilyInfo(codepoint=0xE65A),
            "qsMay": FamilyInfo(codepoint=0xE665),
            "qsLow": FamilyInfo(codepoint=0xE667),
            "qsIt": FamilyInfo(codepoint=0xE670),
            "qsOy": FamilyInfo(codepoint=0xE679),
            "qsUtter": FamilyInfo(codepoint=0xE67A),
            # Unmodeled families named by conditions, registered so scopes validate.
            "qsBay": FamilyInfo(codepoint=0xE651),
            "qsKey": FamilyInfo(codepoint=0xE654),
            "qsGay": FamilyInfo(codepoint=0xE655),
            "qsThaw": FamilyInfo(codepoint=0xE656),
            "qsThey": FamilyInfo(codepoint=0xE657),
            "qsFee": FamilyInfo(codepoint=0xE658),
            "qsZoo": FamilyInfo(codepoint=0xE65B),
            "qsShe": FamilyInfo(codepoint=0xE65C),
            "qsJai": FamilyInfo(codepoint=0xE65D),
            "qsCheer": FamilyInfo(codepoint=0xE65E),
            "qsJay": FamilyInfo(codepoint=0xE65F),
            "qsYe": FamilyInfo(codepoint=0xE660),
            "qsWay": FamilyInfo(codepoint=0xE661),
            "qsHe": FamilyInfo(codepoint=0xE662),
            "qsNo": FamilyInfo(codepoint=0xE666),
            "qsRoe": FamilyInfo(codepoint=0xE668),
            "qsLlan": FamilyInfo(codepoint=0xE66A),
            "qsExcite": FamilyInfo(codepoint=0xE66B),
            "qsExam": FamilyInfo(codepoint=0xE66C),
            "qsEat": FamilyInfo(codepoint=0xE671),
            "qsEt": FamilyInfo(codepoint=0xE672),
            "qsEight": FamilyInfo(codepoint=0xE673),
            "qsAt": FamilyInfo(codepoint=0xE674),
            "qsI": FamilyInfo(codepoint=0xE675),
            "qsAh": FamilyInfo(codepoint=0xE676),
            "qsAwe": FamilyInfo(codepoint=0xE677),
            "qsOx": FamilyInfo(codepoint=0xE678),
            "qsOut": FamilyInfo(codepoint=0xE67B),
            "qsOut_qsTea": FamilyInfo(sequence=("qsOut", "qsTea")),
            "qsOwe": FamilyInfo(codepoint=0xE67C),
            "qsFoot": FamilyInfo(codepoint=0xE67D),
            "qsOoze": FamilyInfo(codepoint=0xE67E),
        },
    )


def mini_spec() -> ResolvedSpec:
    runes = {
        rune.name: rune
        for rune in (
            _pea(),
            _tea(),
            _tea_oy(),
            _day(),
            _day_utter(),
            _see(),
            _may(),
            _low(),
            _it(),
            _oy(),
            _utter(),
        )
    }
    return ResolvedSpec(runes=runes, registry=_registry())


def synthetic_spec(prefer_a=(), prefer_b=(), contract_b=()) -> ResolvedSpec:
    """Three letters for testing the final tiebreak and prefer records. A exits at the x-height. B enters at the x-height and exits at the baseline, and a pairing stops an entered B from exiting. C enters at the baseline. In A·B·C, joining at the A·B junction and the prospect of B's onward join each count one join in the window, so they tie. The crate's version of this fixture is `ranking_spec` in `engine.rs`, which names A, B, and C qsPea, qsTea, and qsMay."""
    a = Rune(
        name="A",
        codepoint=0xE001,
        ductus={"stroke": "synthetic"},
        stances={
            "stroke": Stance(
                "stroke",
                motion="stroke",
                surface=Surface(
                    exits={"x-height": SurfaceRow("x-height", x=1, unjoined="safe")},
                ),
            ),
            "flourish": Stance("flourish", motion="stroke"),
        },
        policy=Policy(order=("stroke", "flourish"), prefer=tuple(prefer_a)),
    )
    b = Rune(
        name="B",
        codepoint=0xE002,
        ductus={"hook": "synthetic"},
        stances={
            "hook": Stance(
                "hook",
                motion="hook",
                surface=Surface(
                    entries={"x-height": SurfaceRow("x-height", x=0)},
                    exits={"baseline": SurfaceRow("baseline", x=1, unjoined="safe")},
                    pairings=Pairings(never=(Pairing("x-height", "baseline"),)),
                ),
            ),
        },
        policy=Policy(order=("hook",), prefer=tuple(prefer_b), contract=tuple(contract_b)),
    )
    c = Rune(
        name="C",
        codepoint=0xE003,
        ductus={"base": "synthetic"},
        stances={
            "base": Stance(
                "base",
                motion="base",
                surface=Surface(entries={"baseline": SurfaceRow("baseline", x=0)}),
            ),
        },
        policy=Policy(order=("base",)),
    )
    registry = ScriptRegistry(
        heights={"baseline": 0, "x-height": 5, "y6": 6, "top": 8},
        boundary_tokens={
            "space": BoundaryToken(0x0020, splits_runs=True),
            "zwnj": BoundaryToken(0x200C, splits_runs=True),
            "namer-dot": BoundaryToken(0x00B7, splits_runs=False),
        },
        predicate_classes={},
        families={
            "A": FamilyInfo(codepoint=0xE001),
            "B": FamilyInfo(codepoint=0xE002),
            "C": FamilyInfo(codepoint=0xE003),
        },
    )
    return ResolvedSpec(runes={"A": a, "B": b, "C": c}, registry=registry)


def prospect_spec() -> ResolvedSpec:
    """Four letters with the shape of ·No·No·Tea·Day from issue 28. A exits at both heights and prefers the x-height exit over the baseline one, as a prefer that yields to joins. B enters at both heights, has no exit when entered at the x-height, and prefers no exit over its baseline exit before C·D. An entered C has no exit, so B joining C prevents the C·D join, and B declining allows it. The optimistic prospect scores A's baseline candidate as if B will join onward, but B's own settlement one position later declines that join. The simulated prospect sees this from A's position. The crate's version of this fixture is `prospect_spec` in `engine.rs`."""
    a = Rune(
        name="A",
        codepoint=0xE011,
        ductus={"stroke": "synthetic"},
        stances={
            "stroke": Stance(
                "stroke",
                motion="stroke",
                surface=Surface(
                    exits={
                        "x-height": SurfaceRow("x-height", x=1, unjoined="safe"),
                        "baseline": SurfaceRow("baseline", x=1, unjoined="safe"),
                    },
                ),
            ),
        },
        policy=Policy(
            order=("stroke",),
            prefer=(
                PolicyRecord(
                    kind="prefer", cell={"exit": "x-height"}, over={"exit": "baseline"}, when=When()
                ),
            ),
        ),
    )
    b = Rune(
        name="B",
        codepoint=0xE012,
        ductus={"hook": "synthetic"},
        stances={
            "hook": Stance(
                "hook",
                motion="hook",
                surface=Surface(
                    entries={
                        "x-height": SurfaceRow("x-height", x=0),
                        "baseline": SurfaceRow("baseline", x=0),
                    },
                    exits={"baseline": SurfaceRow("baseline", x=1, unjoined="safe")},
                    pairings=Pairings(never=(Pairing("x-height", "baseline"),)),
                ),
            ),
        },
        policy=Policy(
            order=("hook",),
            prefer=(
                PolicyRecord(
                    kind="prefer",
                    cell={"exit": "none"},
                    over={"exit": "baseline"},
                    when=When(right=Condition(family=("C",), then=Condition(family=("D",)))),
                ),
            ),
        ),
    )
    c = Rune(
        name="C",
        codepoint=0xE013,
        ductus={"base": "synthetic"},
        stances={
            "base": Stance(
                "base",
                motion="base",
                surface=Surface(
                    entries={"baseline": SurfaceRow("baseline", x=0)},
                    exits={"baseline": SurfaceRow("baseline", x=1, unjoined="safe")},
                    pairings=Pairings(never=(Pairing("baseline", "baseline"),)),
                ),
            ),
        },
        policy=Policy(order=("base",)),
    )
    d = Rune(
        name="D",
        codepoint=0xE014,
        ductus={"base": "synthetic"},
        stances={
            "base": Stance(
                "base",
                motion="base",
                surface=Surface(entries={"baseline": SurfaceRow("baseline", x=0)}),
            ),
        },
        policy=Policy(order=("base",)),
    )
    registry = ScriptRegistry(
        heights={"baseline": 0, "x-height": 5, "y6": 6, "top": 8},
        boundary_tokens={
            "space": BoundaryToken(0x0020, splits_runs=True),
            "zwnj": BoundaryToken(0x200C, splits_runs=True),
            "namer-dot": BoundaryToken(0x00B7, splits_runs=False),
        },
        predicate_classes={},
        families={
            "A": FamilyInfo(codepoint=0xE011),
            "B": FamilyInfo(codepoint=0xE012),
            "C": FamilyInfo(codepoint=0xE013),
            "D": FamilyInfo(codepoint=0xE014),
        },
    )
    return ResolvedSpec(runes={"A": a, "B": b, "C": c, "D": d}, registry=registry)


def mint_cosmetic_glyphs(
    spec: ResolvedSpec, cell_glyphs: Mapping[CellId, GlyphRecord]
) -> tuple[dict[CellId, GlyphRecord], dict[str, dict[str, str]]]:
    """Return the cosmetic copies and, for each cosmetic set, the map from cell glyph to copy that its lookup substitutes (`emit_gsub`), as the build crate mints them for the build. A copy (`model.cosmetic_copies`) is its cell's record under the copy's name with the cosmetic record's drawing: the cell has no anchor, so neither has the copy, and `spec_load` holds the drawing to its stance's width and `y_offset`, so the copy keeps the cell's advance. Copies are keyed under the synthetic `minting.RAW_STANCE`, after the cell's own adjustments, then the feature and the copy's name, so no cosmetic record or settled-cell reader takes one for a cell, and a locked cell's copy keeps the `locked` adjustment that gives it the cell's coverage-only cursive registrations (`emit_gpos.cursive_registrations`)."""
    names = {cell: record.name for cell, record in cell_glyphs.items()}
    copies: dict[CellId, GlyphRecord] = {}
    substitutions: dict[str, dict[str, str]] = {}
    for copy_name, (cell, record) in sorted(cosmetic_copies(spec, names).items()):
        source = cell_glyphs[cell]
        copies[
            CellId(cell.rune, minting.RAW_STANCE, None, None, (*cell.adjustments, record.feature, copy_name))
        ] = replace(source, name=copy_name, bitmap=record.bitmap.rows, y_offset=record.bitmap.y_offset)
        substitutions.setdefault(record.feature, {})[source.name] = copy_name
    return copies, substitutions


@dataclass(frozen=True)
class VariationGlyphs:
    """What `mint_variation_glyphs` gives the compile: the glyphs the variation sequences select, keyed by their unjoined cell, the cmap format 14 mapping (selector to base code point to glyph name), and one record per sequence for `pipeline_summary.json`, saying whether its glyph is the stance's unjoined cell or, where the stance has none, its base drawing."""

    glyphs: dict[CellId, GlyphRecord]
    sequences: dict[int, dict[int, str]]
    report: tuple[dict, ...]


def mint_variation_glyphs(
    spec: ResolvedSpec, cell_glyphs: Mapping[CellId, GlyphRecord], font: str = "senior"
) -> VariationGlyphs:
    """Mint the glyph each variation sequence of `font` selects (`model.ScriptRegistry.variation_sequences`): the unjoined cell (no entry, no exit, no adjustment) of the stance the registry names, drawn as `surface.resolve_cell` binds it, or the stance's base drawing where the stance has no unjoined cell (a stance whose surface requires an exit, as ·Utter's `alternate` does), the choice `surface.variation_plan` makes for Junior's sequences too (`build_family`). Either way the glyph is named by the cell's label and carries no anchor, so no cursive lookup attaches it, and it is no settled cell: settlement reads only the raw cmap glyphs, so a sequence selects its glyph and no settlement rule names it, which read-back checks (`check_variation_glyphs` in engine/build-rs/src/readback_gpos.rs). A cell some table reaches is a settled cell the build mints already (`cell_glyphs`); its sequence names that glyph, and read-back then reports it, because the glyph is in settlement's classes. A rune the alphabet leaves out has no sequence. The build crate mints Senior's for the build."""
    glyphs: dict[CellId, GlyphRecord] = {}
    sequences: dict[int, dict[int, str]] = {}
    report: list[dict] = []
    for selector, entry in sorted(spec.registry.variation_sequences.items()):
        if font not in entry.fonts:
            continue
        for rune_name, stance in entry.runes.items():
            rune = spec.runes.get(rune_name)
            if rune is None or rune.codepoint is None:
                continue
            cell = CellId(rune_name, stance, None, None, ())
            name = cell_label(spec, cell)
            settled = cell_glyphs.get(cell)
            if settled is not None:
                name = settled.name
                drawn = "settled cell"
            else:
                plan, drawn = surface.variation_plan(spec, cell)
                record = geometry.realize(spec, plan, name=name)
                glyphs[cell] = replace(record, entry=None, exit=None, entry_curs_only=None, safety_checks=())
            sequences.setdefault(selector, {})[rune.codepoint] = name
            report.append(
                {
                    "selector": f"U+{selector:04X}",
                    "rune": rune_name,
                    "stance": stance,
                    "glyph": name,
                    "drawn": drawn,
                }
            )
    return VariationGlyphs(glyphs, sequences, tuple(report))


def emitted_order_tsv(spec: ResolvedSpec, tables_by_config: Any) -> str:
    """The shipped settlement order over tables held in memory, as the build crate writes it from the tables on disk (`emitted_order_tsv` in engine/build-rs/src/emit_gsub.rs), for the tests that walk an order of their own: every configuration's rules folded and sorted as `emit_gsub.emit_gsub` folds and sorts them, one line a row in the order the settlement lookup ships them, its labels marker-renamed, its provenance column the table rules it folded from as `<configuration>#<rule index>`, under a header naming the configuration `emitted`. `tables_by_config` is what `emit_gsub.emit_gsub` takes, an `emit_gsub.EverySet` among them. engine/test_python_emitters.py holds it to the crate's."""
    from engine.pipeline import emit_gsub

    rules = emit_gsub._ordered_settle_rules(
        emit_gsub._fold_rules(tables_by_config, spec), emit_gsub._marker_names(spec)
    )
    emit_gsub._assert_fold_sources(rules, tables_by_config)

    def slot(members: tuple[str, ...] | None) -> str:
        return " ".join(members) if members else "-"

    lines = [
        "# settlement table, config emitted",
        "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance",
    ]
    for rule in rules:
        sources = "; ".join(f"{config}#{index}" for config, index in rule.sources)
        lines.append(
            "\t".join(
                (
                    rule.input_glyph,
                    slot(rule.backtrack),
                    slot(rule.look1),
                    slot(rule.look2),
                    slot(rule.look3),
                    slot(rule.look4),
                    rule.outcome,
                    "joint" if rule.joint else "-",
                    sources,
                )
            )
        )
    return "\n".join(lines) + "\n"


def emitted_context_tsv(spec: ResolvedSpec, config: str, decision) -> str:
    """One configuration's label context for the shipped-order walk over a table held in memory, as the build crate writes it (`emitted_context_tsv` in engine/build-rs/src/emit_gsub.rs): a `rename` record for each raw label the configuration's marker renaming changes (`model.raw_rename_map`), a `class` record for each deep class of the table's rows with its raw members, and a `foreign` record for each label the shipped lookup can name that the configuration's stream never carries, every marker rune's bare glyph and marker copies that stand for another subset of its marker features than the configuration sets, with their locked copies. The table `every-set` names a letter's sets in its raw labels, so its renames are those labels' (`emit_gsub.every_set_renames`), and no label is foreign to it. engine/test_python_emitters.py holds it to the crate's."""
    from engine.pipeline import emit_gsub
    from engine.pipeline.model import locked_glyph_name, raw_rename_map, relevant_marker_features

    every_set = config == emit_gsub.EVERY_SET
    features = emit_gsub._config_features(config)
    renames = emit_gsub.every_set_renames(spec) if every_set else raw_rename_map(spec, features)
    lines = [f"rename\t{raw}\t{copy}" for raw, copy in sorted(renames.items())]
    for token, members in sorted(getattr(decision, "deep_classes", {}).items()):
        lines.append(f"class\t{token}\t{' '.join(members)}")
    foreign: set[str] = set()
    for rune_name in spec.runes:
        relevant = relevant_marker_features(spec, rune_name)
        if every_set or not relevant:
            continue
        own = frozenset(relevant) & features
        states = {rune_name: frozenset(), **minting.marker_states(rune_name, relevant)}
        for glyph, state in states.items():
            if state != own:
                foreign |= {glyph, locked_glyph_name(glyph)}
    lines.extend(f"foreign\t{label}" for label in sorted(foreign))
    return "".join(f"{line}\n" for line in lines)


def _is_index(value: object, bound: int) -> bool:
    return type(value) is int and 0 <= value < bound


def _resolved_kern(spec: ResolvedSpec, answer: Mapping[str, Any], cells: Sequence[CellId]):
    """Decode a whole resolution as `resolve-kern` answers it, over the cells its indexes count through, into the plain data `kernel_exec.resolve_kern` returns for one, held to the same shape: the breaks (`kernel_exec._kern_breaks_of`), each side `[rune, facing, stance, state, bitmap, mixed]`, each cell's leading and following side once, and each facing pair `[leading side, following side, by, deciders, configs, members]` over the sides, the spec's kern records, the configuration lists and the breaks. Anything else raises `GlyphChainAnswerError`."""
    from engine.pipeline import glyph_chain_exec, kern, kernel_exec

    try:
        decoded = kernel_exec._kern_breaks_of(answer, cells, "glyph-chain")
    except kernel_exec.KernelRunError as error:
        raise glyph_chain_exec.GlyphChainAnswerError(str(error)) from None
    sides: list[kernel_exec.KernSideRow] = []
    for row in answer["sides"] if isinstance(answer["sides"], list) else [None]:
        if not (
            isinstance(row, list)
            and len(row) == 6
            and isinstance(row[0], str)
            and row[1] in kernel_exec.FACINGS
            and all(part is None or isinstance(part, str) for part in row[2:5])
            and isinstance(row[5], bool)
        ):
            raise glyph_chain_exec._refuse("a side", row)
        sides.append((row[0], row[1], row[2], row[3], row[4], row[5]))
    placed: dict[str, tuple[tuple[CellId, int], ...]] = {}
    for facing in kernel_exec.FACINGS:
        entries = answer[facing]
        if not isinstance(entries, list) or not all(
            isinstance(entry, list)
            and len(entry) == 2
            and _is_index(entry[0], len(cells))
            and _is_index(entry[1], len(sides))
            and sides[entry[1]][1] == facing
            for entry in entries
        ):
            raise glyph_chain_exec._refuse(f"{facing} sides", entries)
        if len({cell for cell, _side in entries}) != len(entries):
            raise glyph_chain_exec._refuse(f"a cell's {facing} side twice", entries)
        placed[facing] = tuple((cells[cell], side) for cell, side in entries)
    records = len(kern._all_records(spec))
    pairs: list[kernel_exec.ResolvedKernPair] = []
    for row in answer["pairs"] if isinstance(answer["pairs"], list) else [None]:
        if not (
            isinstance(row, list)
            and len(row) == 6
            and _is_index(row[0], len(sides))
            and sides[row[0]][1] == "leading"
            and _is_index(row[1], len(sides))
            and sides[row[1]][1] == "following"
            and type(row[2]) is int
            and isinstance(row[3], list)
            and all(
                isinstance(decider, list)
                and len(decider) == 2
                and _is_index(decider[0], records)
                and isinstance(decider[1], bool)
                for decider in row[3]
            )
            and _is_index(row[4], len(decoded.sets))
            and isinstance(row[5], list)
            and row[5]
            and all(_is_index(member, len(decoded.pairs)) for member in row[5])
        ):
            raise glyph_chain_exec._refuse("a facing pair", row)
        pairs.append(
            kernel_exec.ResolvedKernPair(
                leading=row[0],
                following=row[1],
                by=row[2],
                deciders=tuple((record, inherited) for record, inherited in row[3]),
                configs=decoded.sets[row[4]],
                members=tuple(decoded.pairs[member] for member in row[5]),
            )
        )
    return kernel_exec.ResolvedKern(
        breaks=decoded.breaks,
        sides=tuple(sides),
        leading=placed["leading"],
        following=placed["following"],
        pairs=tuple(pairs),
    )


def kern_resolution(spec: ResolvedSpec, chain):
    """The kern stage's resolution in a glyph chain's answer (`glyph_chain_exec.GlyphChain`) as a `kern.KernResolution`, which the review server's kern routes resolve in Python (`kern.resolve`), for the tests that hold the two equal and the Python emitters' kern lookup (`emit_gpos.kern_plan`) over the crate's records: the answer's resolution over the cells its indexes count through (the settled cells, the realized overlay sources, then the spec's kern glyphs, `kernel_exec._kern_cells`), decoded as `kern.resolve` decodes `resolve-kern`'s (`kern._resolution_of`, which holds the configurations to the summary's and the overlay's), with the answer's ss10 and cosmetic copies' sources."""
    import dataclasses

    from engine.pipeline import every_set, kern, kernel_exec

    cells, realized = chain.glyphs["cells"], chain.glyphs["realized"]
    resolved = _resolved_kern(
        spec, chain.resolution, kernel_exec._kern_cells(spec, list(cells.items()), list(realized.items()))
    )
    configs = {config: None for config in chain.summary["configs"]}
    # The kern stage reads the table for every combination of the sets as one more, and the summary counts it apart.
    if every_set.RULES in chain.summary:
        configs[every_set.TABLE] = None
    resolution = kern._resolution_of(spec, configs, cells, resolved, chain.ss10_sources, realized)
    return dataclasses.replace(resolution, cosmetic_sources=dict(chain.cosmetic_sources))


def _orthodox_letter_or_digit(codepoint: int | None) -> bool:
    """An ASCII or Latin letter or digit, as `orthodox_letter_or_digit` in engine/build-rs/src/junior.rs takes one."""
    if codepoint is None:
        return False
    in_latin_range = (
        0x30 <= codepoint <= 0x39
        or 0x41 <= codepoint <= 0x5A
        or 0x61 <= codepoint <= 0x7A
        or 0xC0 <= codepoint <= 0x24F
    )
    return in_latin_range and chr(codepoint).isalnum()


def _code_point(name: str, glyph_names: dict[str, int]) -> int | None:
    """The code point the glyph name `name` stands for: a one-character name's character, `uniXXXX`'s and `uXXXXX`'s, or the glyph-name map's."""
    if len(name) == 1:
        return ord(name)
    for prefix, length in (("uni", 7), ("u", 6)):
        if name.startswith(prefix) and len(name) == length:
            try:
                return int(name[len(prefix) :], 16)
            except ValueError:
                break
    return glyph_names.get(name)


def midword_glyphs() -> tuple[str, ...]:
    """The namer dot's mid-word glyphs this checkout's glyph files (`compile_exec.font_data`) give, as the build crate takes them for a build (`midword_glyphs` in engine/build-rs/src/junior.rs), for the tests that run the Python emitters over the whole font: every glyph name the proportional fonts hold whose code point is an ASCII or Latin letter or digit, sorted. A key that ends in `.prop`, or holds `.prop.`, names its glyph less that `.prop`, and a plain key whose name such a key takes is left out. engine/test_build_family.py holds them to the crate's."""
    import yaml

    from engine.pipeline import compile_exec

    glyph_files, names_path = compile_exec.font_data()
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    keys = {
        key
        for path in glyph_files
        for document in yaml.load_all(path.read_text(), Loader=loader)
        for key in (document or {}).get("glyphs") or {}
    }
    names = {f"{key}.".replace(".prop.", ".", 1)[:-1] for key in keys}
    glyph_names = yaml.load(names_path.read_text(), Loader=loader)
    return tuple(sorted(name for name in names if _orthodox_letter_or_digit(_code_point(name, glyph_names))))


@dataclass(frozen=True)
class SettleRule:
    """One row of the settlement lookup as an emission's plan lists it: the input glyph, the backtrack class if there is one, the lookahead slots that are not empty, nearest first, the outcome, and the table rules folded into the row, each a configuration and a rule's index in its table."""

    input_glyph: str
    backtrack: frozenset[str] | None
    lookahead: tuple[frozenset[str], ...]
    outcome: str
    sources: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Emission:
    """What the build crate gives for one build's tables (`emission`): the glyph chain, the emission's texts by name (`after_tables_exec.EMITTED`), each table's label context for the shipped-order walk, and the row and rule counts it answers; or, for an emission it refuses, the refusal's class and message, with no text."""

    chain: Any
    texts: Mapping[str, str]
    contexts: Mapping[str, str]
    gsub_rule_count: int
    kern_rules: int
    refused: tuple[str, str] | None = None

    @property
    def glyphs(self) -> dict[CellId, GlyphRecord]:
        """Every glyph the font of these texts holds beside the ones a compile adds, in the order the build compiles them."""
        groups = ("cells", "bare", "copies", "cosmetic", "variation", "dots")
        return {cell: record for group in groups for cell, record in self.chain.glyphs[group].items()}

    def features(self, *, kern: bool = True) -> str:
        """The rune feature text, as `engine/build-rs/src/emit.rs` joins its texts, or that text without the kern lookup."""
        parts = [self.texts["substitution"], self.texts["cursive"]]
        return "\n".join([*parts, self.texts["kern"]] if kern and self.texts["kern"] else parts)

    @property
    def plan(self) -> dict[str, Any]:
        """The plan read-back checks a font of these texts against, as `engine/build-rs/src/emit.rs` specifies it."""
        return json.loads(self.texts["plan"])

    def settle_rules(self) -> list[SettleRule]:
        """The plan's settlement rows, in the order the lookup ships them."""
        plan = self.plan
        classes = [frozenset(members) for members in plan["classes"]]
        return [
            SettleRule(
                glyph,
                None if backtrack is None else classes[backtrack],
                tuple(classes[slot] for slot in lookahead),
                outcome,
                tuple((config, index) for config, index in sources),
            )
            for glyph, backtrack, lookahead, outcome, sources in plan["gsub"]["settle_rules"]
        ]


def emission(
    spec: ResolvedSpec,
    directory: Path,
    configs: Sequence[str],
    *,
    inputs: str,
    midword: Collection[str] = (),
    ships: str | None = None,
    extras: Mapping[str, Any] | None = None,
) -> Emission:
    """Run the build crate's glyph chain and emission (`ams-build glyph-chain`, `engine/build-rs/src/glyph_chain.rs` and `emit.rs`) over `configs`' tables under `directory`, which a table build left there with the stamp `inputs`, and return what it gives, for the tests that compile a font of their own and for the fixtures' writers. `midword` names the glyphs after which the namer dot keeps its height, `ships` the table `every-set` when its rules ship in place of the configurations', and `extras` request fields in place of the ones `spec` gives. The chain refuses what a build's does, a letter whose isolated cell has a live side among it, which ·May's has in `mini_spec`. Raises as `glyph_chain_exec.decode_answer` does for a refusal of the chain."""
    from engine.pipeline import after_tables_exec, build_exec, every_set, glyph_chain_exec, kernel_exec

    request = glyph_chain_exec.request_document(
        spec,
        directory,
        list(configs),
        inputs,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=(),
        emit={
            "midword": sorted(midword),
            "outputs": dict.fromkeys(after_tables_exec.EMITTED),
            "answered": list(after_tables_exec.EMITTED),
            "contexts": True,
            "ships": ships,
        },
    )
    request |= extras or {}
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request))
        answer = json.loads(build_exec.run(["glyph-chain", str(kernel_exec._spec_dump(spec)), str(path)]))
    emitted = answer.pop("emission", None)
    chain = glyph_chain_exec.decode_answer(answer, every_set_given=every_set.TABLE in configs)
    if "refused" in emitted:
        error, message = emitted["refused"]
        return Emission(chain, {}, {}, 0, 0, (error, message))
    return Emission(
        chain, emitted["texts"], emitted["contexts"], emitted["gsub_rule_count"], emitted["kern_rules"]
    )


def built_emission(spec: ResolvedSpec, directory: Path, configs: Sequence[str], **options: Any) -> Emission:
    """`emission` over the tables of `configs`, which the kernel builds into `directory` first."""
    from engine.pipeline import table_build_exec

    table_build_exec.build_tables(spec, directory, configs=configs)
    return emission(spec, directory, configs, inputs=table_build_exec.UNNAMED_INPUTS, **options)


def put_head(directory: Path, head: row_delta.Head) -> None:
    """Write `head` where the readers of its output find it, in the text the build crate writes a head in (`engine/build-rs/src/windows_parts.rs`)."""
    row_delta.head_path(directory, head.output).write_text(json.dumps(head.document(), indent=1) + "\n")
