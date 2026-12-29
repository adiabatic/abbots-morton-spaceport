"""Runs of `ams-build compile` over feature code whose layout tables are past what a 16-bit offset reaches, for `engine/test_program_runs_compile.py` and `make blood-compare ARGS=--runs`: the code is generated here, so no run keeps a file of it.

Each kind is a font of one-pixel glyphs at the code points from U+3400 on (`glyph`) and one kind of rule or lookup repeated until its table is past 64 KB (`KINDS`): pairs of glyphs, of one field and of four, pairs of classes, of glyphs in order and out of it, glyph pairs and class pairs in one lookup, marks over bases with an anchor for every class and without, ligatures of three glyphs and of one first glyph, chained substitution contexts of glyph sets, of classes and with the substitute named in the rule, chained positioning contexts, single positionings, lookups past the reach of the lookup list, and, in a small table, lookups that state `extension`. Each run expects its table to be past 64 KB, or that kind none, states what `EXTRA` adds, and states, as texts HarfBuzz shapes, that the first rule, the last and one between apply as the code says, and that a text the code holds no rule for is left as it is.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.fixtures.program_runs import AT, ProgramRun

CASE = "build-blood/fixtures/large-layouts"
# The metadata of every run: a pixel is 50 units, so a value in the code is a number of units.
METADATA = """metadata:
  font_name: Large
  version: 1.000
  copyright: © The Fixture
  copyright_year: 2026
  license: A License
  designer: A Designer
  manufacturer: A Manufacturer
  units_per_em: 550
  pixel_size: 50
  ascender: 550
  descender: -150
  cap_height: 400
  x_height: 300
  strikeout_position: 200
  strikeout_thickness: 50
  underline_position: -100
  underline_thickness: 50
"""
REQUEST = {
    "format": "ams-compile-request/1",
    "variant": "junior",
    "glyphs": [],
    "variation_sequences": [],
    "glyph_files": ["@AT@/glyphs.yaml", "@AT@/metadata.yaml"],
    "glyph_names": "@AT@/names.yaml",
    "layout": {"compile": {"features": "@AT@/code.json"}},
    "outputs": {"regular": "@AT@/R.otf", "bold": None},
}


def moved(name: str, advance: int, x: int, y: int) -> str:
    """A glyph as a shape of `engine/test_program_runs_compile.py` gives it: its name, and its change of advance and its offsets where they are not 0."""
    return " ".join(
        [name, *(f"{key}={value}" for key, value in (("dx", advance), ("ox", x), ("oy", y)) if value)]
    )


def glyph(number: int) -> str:
    """The name of the glyph at U+3400 and `number`."""
    return f"uni{0x3400 + number:04X}"


def _glyph_pairs() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Every first glyph of 200 before every second glyph of 200, each pair by a value of its own, which takes more than 64 KB of pair sets."""
    count = 200

    def value(first: int, second: int) -> int:
        return (first * 7 + second) % 90 + 1

    code = [
        {
            "feature": "kern",
            "statements": [
                {"pos": [glyph(first), glyph(count + second)], "value": [0, 0, value(first, second), 0]}
                for first in range(count)
                for second in range(count)
            ],
        }
    ]
    shapes = [
        {
            "text": f"{glyph(first)} {glyph(count + second)}",
            "gives": [moved(glyph(first), value(first, second), 0, 0), glyph(count + second)],
        }
        for first, second in ((0, 0), (64, 77), (count - 1, count - 1))
    ]
    shapes.append({"text": f"{glyph(count)} {glyph(0)}", "gives": [glyph(count), glyph(0)]})
    return 2 * count, code, shapes


def _class_pairs() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """200 classes of one first glyph and 200 of one second glyph, of which each first kerns before the second of its own number and the one counted from the end, so the subtable's matrix of 200 by 201 values is past 64 KB."""
    count = 200
    code: list[Any] = [{"class": f"@L{at}", "glyphs": [glyph(at)]} for at in range(count)]
    code += [{"class": f"@R{at}", "glyphs": [glyph(count + at)]} for at in range(count)]
    pairs = [(at, at, at % 40 + 1) for at in range(count)] + [
        (at, count - 1 - at, -(at % 30 + 1)) for at in range(count) if count - 1 - at != at
    ]
    code.append(
        {
            "feature": "kern",
            "statements": [
                {"pos": [f"@L{first}", f"@R{second}"], "value": [0, 0, value, 0]}
                for first, second, value in pairs
            ],
        }
    )
    shapes = [
        {
            "text": f"{glyph(first)} {glyph(count + second)}",
            "gives": [moved(glyph(first), value, 0, 0), glyph(count + second)],
        }
        for first, second, value in (pairs[0], pairs[count - 1], pairs[-1])
    ]
    shapes.append({"text": f"{glyph(3)} {glyph(count + 4)}", "gives": [glyph(3), glyph(count + 4)]})
    return 2 * count, code, shapes


def _marks() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """64 marks, each its own class anchored at its own point, over 300 bases, each with an anchor of its own for every class, which take more than 64 KB of base records and anchors. A mark loses its advance of 150 units, the width of its pixel and two, and its offset is its base's anchor less its own anchor and less the base's advance, which is as wide."""
    marks, bases = 64, 300
    code: list[Any] = [
        {"mark_class": f"@M{mark}", "glyphs": glyph(mark), "anchor": [mark, mark % 7]}
        for mark in range(marks)
    ]

    def anchor(base: int, mark: int) -> tuple[int, int]:
        return base % 97 + mark, base % 13 * 10 + mark

    code.append(
        {
            "feature": "mark",
            "statements": [
                {
                    "base": [glyph(marks + base)],
                    "anchors": [[*anchor(base, mark), f"@M{mark}"] for mark in range(marks)],
                }
                for base in range(bases)
            ],
        }
    )

    def gives(base: int, mark: int) -> list[str]:
        x, y = anchor(base, mark)
        return [glyph(marks + base), moved(glyph(mark), -150, x - mark - 150, y - mark % 7)]

    shapes = [
        {"text": f"{glyph(marks + base)} {glyph(mark)}", "gives": gives(base, mark)}
        for base, mark in ((0, 0), (150, 33), (bases - 1, marks - 1))
    ]
    return marks + bases, code, shapes


def _ligatures() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Each of 100 first glyphs, then any of 10 glyphs, then any of another 10, made a glyph of its first glyph's own: ten thousand ligatures, which take more than 64 KB."""
    firsts = [glyph(at) for at in range(100)]
    middle = [glyph(100 + at) for at in range(10)]
    last = [glyph(110 + at) for at in range(10)]
    made = [glyph(120 + at) for at in range(100)]
    code = [
        {
            "feature": "liga",
            "statements": [
                {"sub": [first, one, two], "by": made[at]}
                for at, first in enumerate(firsts)
                for one in middle
                for two in last
            ],
        }
    ]
    shapes = [
        {"text": f"{firsts[a]} {middle[b]} {last[c]}", "gives": [made[a]]}
        for a, b, c in ((0, 0, 0), (57, 4, 8), (99, 9, 9))
    ]
    shapes.append({"text": f"{firsts[0]} {middle[0]}", "gives": [firsts[0], middle[0]]})
    return 220, code, shapes


def _lookups() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """700 lookups of a hundred single substitutions each, all of the feature `salt`, which put the lookups past the reach of the lookup list: lookup `n` substitutes the glyphs of hundred `n % 4` by those of the next hundred, turned by `n // 4 % 100`, so the first 400 are each a lookup of their own."""
    count, size = 700, 100

    def lookup(at: int) -> dict[str, Any]:
        hundred, turn = at % 4, at // 4 % size
        return {
            "lookup": f"L{at}",
            "statements": [
                {
                    "sub": [glyph(hundred * size + one)],
                    "by": glyph((hundred + 1) * size + (one + turn) % size),
                }
                for one in range(size)
            ],
        }

    code: list[Any] = [lookup(at) for at in range(count)]
    code.append({"feature": "salt", "statements": [{"use": f"L{at}"} for at in range(count)]})
    # A glyph of the first hundred is substituted by lookups 0, 1, 2 and 3 in turn, which turn nothing, and one of the fourth hundred by lookup 3 alone; no later lookup meets the fifth hundred.
    shapes = [
        {"text": glyph(0), "features": {"salt": True}, "gives": [glyph(4 * size)]},
        {"text": glyph(3 * size + 5), "features": {"salt": True}, "gives": [glyph(4 * size + 5)]},
        {"text": glyph(4 * size + 9), "features": {"salt": True}, "gives": [glyph(4 * size + 9)]},
        {"text": glyph(0), "gives": [glyph(0)]},
    ]
    return 5 * size, code, shapes


def _four_fields() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Every first glyph of 120 before every second glyph of 120, each pair by a value of all four fields of its own, which takes more than 64 KB of pair sets. HarfBuzz gives the x and y placements as offsets and the x advance as the change of advance, and a horizontal text does not show the y advance."""
    count = 120

    def value(first: int, second: int) -> list[int]:
        return [(first + second) % 9 + 1, (first * 3 + second) % 7 + 1, (first * 7 + second) % 90 + 1, 5]

    code = [
        {
            "feature": "kern",
            "statements": [
                {"pos": [glyph(first), glyph(count + second)], "value": value(first, second)}
                for first in range(count)
                for second in range(count)
            ],
        }
    ]

    def gives(first: int, second: int) -> list[str]:
        x, y, advance, _ = value(first, second)
        return [moved(glyph(first), advance, x, y), glyph(count + second)]

    shapes = [
        {"text": f"{glyph(first)} {glyph(count + second)}", "gives": gives(first, second)}
        for first, second in ((0, 0), (61, 17), (count - 1, count - 1))
    ]
    shapes.append({"text": f"{glyph(count)} {glyph(0)}", "gives": [glyph(count), glyph(0)]})
    return 2 * count, code, shapes


def _glyph_then_class_pairs() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """In one lookup, every first glyph of 200 before every second glyph of 200 by a value of its own, which takes more than 64 KB, then 50 classes of three of the first glyphs, each before a class of three glyphs of a third 200: the glyph pairs go to subtables of pairs of glyphs and the class pairs after them to one of classes. The first glyph also kerns before the first glyph of the third 200 as a glyph pair, which comes before its class pair."""
    count, classes = 200, 50

    def value(first: int, second: int) -> int:
        return (first * 11 + second) % 80 + 1

    def class_value(at: int) -> int:
        return -(at % 20 + 1)

    statements: list[Any] = [
        {"pos": [glyph(first), glyph(count + second)], "value": [0, 0, value(first, second), 0]}
        for first in range(count)
        for second in range(count)
    ]
    statements.append({"pos": [glyph(0), glyph(2 * count)], "value": [0, 0, 7, 0]})
    statements += [
        {"pos": [f"@L{at}", f"@R{at}"], "value": [0, 0, class_value(at), 0]} for at in range(classes)
    ]
    code: list[Any] = [
        {"class": f"@L{at}", "glyphs": [glyph(3 * at + one) for one in range(3)]} for at in range(classes)
    ]
    code += [
        {"class": f"@R{at}", "glyphs": [glyph(2 * count + 3 * at + one) for one in range(3)]}
        for at in range(classes)
    ]
    code.append({"feature": "kern", "statements": statements})
    shapes = [
        {
            "text": f"{glyph(first)} {glyph(count + second)}",
            "gives": [moved(glyph(first), value(first, second), 0, 0), glyph(count + second)],
        }
        for first, second in ((0, 0), (77, 31), (count - 1, count - 1))
    ]
    shapes += [
        {
            "text": f"{glyph(3 * at + one)} {glyph(2 * count + 3 * at + two)}",
            "gives": [moved(glyph(3 * at + one), class_value(at), 0, 0), glyph(2 * count + 3 * at + two)],
        }
        for at, one, two in ((1, 0, 2), (25, 1, 1), (classes - 1, 2, 0))
    ]
    shapes += [
        {"text": f"{glyph(0)} {glyph(2 * count)}", "gives": [moved(glyph(0), 7, 0, 0), glyph(2 * count)]},
        {"text": f"{glyph(3)} {glyph(2 * count)}", "gives": [glyph(3), glyph(2 * count)]},
    ]
    return 3 * count, code, shapes


def _uneven_classes() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """170 classes of three first glyphs and 190 of three second glyphs, each class's glyphs drawn out of order from 700, so that neither ClassDef is a run of ranges: second class `n` kerns after first class `n % 170`, and the subtable's matrix of 171 by 191 values is past 64 KB."""
    firsts_count, seconds_count, glyphs = 170, 190, 700
    order = list(range(glyphs))
    random.Random(708).shuffle(order)
    firsts = [order[3 * at : 3 * at + 3] for at in range(firsts_count)]
    random.Random(709).shuffle(order)
    seconds = [order[3 * at : 3 * at + 3] for at in range(seconds_count)]

    def value(at: int) -> int:
        return (at % 40 + 1) * (1 if at % 2 else -1)

    code: list[Any] = [
        {"class": f"@L{at}", "glyphs": [glyph(one) for one in members]} for at, members in enumerate(firsts)
    ]
    code += [
        {"class": f"@R{at}", "glyphs": [glyph(one) for one in members]} for at, members in enumerate(seconds)
    ]
    code.append(
        {
            "feature": "kern",
            "statements": [
                {"pos": [f"@L{at % firsts_count}", f"@R{at}"], "value": [0, 0, value(at), 0]}
                for at in range(seconds_count)
            ],
        }
    )
    shapes = [
        {
            "text": f"{glyph(firsts[at % firsts_count][one])} {glyph(seconds[at][two])}",
            "gives": [moved(glyph(firsts[at % firsts_count][one]), value(at), 0, 0), glyph(seconds[at][two])],
        }
        for at, one, two in ((0, 0, 1), (95, 2, 0), (seconds_count - 1, 1, 2))
    ]
    # First class 1 kerns before second classes 1 and 171 only.
    shapes.append(
        {
            "text": f"{glyph(firsts[1][0])} {glyph(seconds[2][0])}",
            "gives": [glyph(firsts[1][0]), glyph(seconds[2][0])],
        }
    )
    return glyphs, code, shapes


def _marks_with_gaps() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """60 marks, each its own class anchored at its own point, over 64 groups of ten bases: group `b` has an anchor at `[b, m]` for every class `m` below 50 but those of `m % 5 == b % 5`, so the base records past 64 KB hold empty anchors, and the last ten classes no base holds. A mark over a base that has no anchor for its class keeps its place and loses its advance."""
    marks, groups, size = 60, 64, 10
    code: list[Any] = [
        {"mark_class": f"@M{mark}", "glyphs": glyph(mark), "anchor": [mark, mark % 7]}
        for mark in range(marks)
    ]

    def has(group: int, mark: int) -> bool:
        return mark < 50 and mark % 5 != group % 5

    code.append(
        {
            "feature": "mark",
            "statements": [
                {
                    "base": [glyph(marks + size * group + one) for one in range(size)],
                    "anchors": [[group, mark, f"@M{mark}"] for mark in range(marks) if has(group, mark)],
                }
                for group in range(groups)
            ],
        }
    )

    def gives(group: int, one: int, mark: int) -> list[str]:
        base = glyph(marks + size * group + one)
        if not has(group, mark):
            return [base, moved(glyph(mark), -150, 0, 0)]
        return [base, moved(glyph(mark), -150, group - mark - 150, mark - mark % 7)]

    shapes = [
        {"text": f"{glyph(marks + size * group + one)} {glyph(mark)}", "gives": gives(group, one, mark)}
        for group, one, mark in (
            (0, 0, 1),
            (0, 3, 5),
            (31, 7, 26),
            (31, 7, 27),
            (groups - 1, 9, 49),
            (groups - 1, 9, 48),
            (40, 2, 55),
        )
    ]
    return marks + groups * size, code, shapes


def _ligatures_of_one_glyph() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Each of three first glyphs, then any of a class of 70, then any of another class of 70, made a glyph of the first glyph's own, and the first of them before each of 20 glyphs made one of 20 more: each first glyph's ligature set holds 4,900 ligatures, which together are past 64 KB, so each set goes to a subtable of its own."""
    one, two, three = ([glyph(start + at) for at in range(70)] for start in (10, 80, 150))
    pairs = 20
    code: list[Any] = [
        {"class": "@one", "glyphs": one},
        {"class": "@two", "glyphs": two},
        {"class": "@three", "glyphs": three},
    ]
    code.append(
        {
            "feature": "liga",
            "statements": [
                {"sub": [glyph(0), "@one", "@two"], "by": glyph(220)},
                {"sub": [glyph(1), "@one", "@three"], "by": glyph(221)},
                {"sub": [glyph(2), "@one", "@three"], "by": glyph(222)},
                *({"sub": [glyph(0), glyph(230 + at)], "by": glyph(260 + at)} for at in range(pairs)),
            ],
        }
    )
    shapes = [
        {"text": f"{glyph(0)} {one[0]} {two[0]}", "gives": [glyph(220)]},
        {"text": f"{glyph(1)} {one[69]} {three[69]}", "gives": [glyph(221)]},
        {"text": f"{glyph(2)} {one[35]} {three[10]}", "gives": [glyph(222)]},
        {"text": f"{glyph(0)} {glyph(230)}", "gives": [glyph(260)]},
        {"text": f"{glyph(0)} {glyph(249)}", "gives": [glyph(279)]},
        {"text": f"{glyph(1)} {one[0]} {two[0]}", "gives": [glyph(1), one[0], two[0]]},
    ]
    return 280, code, shapes


# The lookup the context kinds apply: glyph `n` of the first 700 by glyph `n` of the second.
_SHIFT = 700


def _shift() -> dict[str, Any]:
    return {
        "lookup": "X",
        "statements": [
            {"sub": [[glyph(at) for at in range(_SHIFT)]], "by": [glyph(_SHIFT + at) for at in range(_SHIFT)]}
        ],
    }


def _contexts() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """700 chained substitution rules of glyph sets: rule `r` applies the lookup `X` at glyph `r` after any of the 20 glyphs `(11 r + 37 j) % 700` for `j` below 20, and before any of 20 from `60 r % 700`. The sets before are scattered and overlap, so no one ClassDef holds them, the rules take more than 64 KB, and the compile packs them under a lookup that dispatches to them by their glyph."""
    rules = 700

    def before(rule: int) -> list[str]:
        return [glyph((11 * rule + 37 * at) % _SHIFT) for at in range(20)]

    def after(rule: int) -> list[str]:
        return [glyph(60 * rule % _SHIFT + at) for at in range(20)]

    code = [
        _shift(),
        {
            "feature": "calt",
            "statements": [
                {"chain": "sub", "before": [before(rule)], "at": [[glyph(rule), "X"]], "after": [after(rule)]}
                for rule in range(rules)
            ],
        },
    ]
    shapes = [
        {
            "text": f"{before(rule)[pick]} {glyph(rule)} {after(rule)[19 - pick]}",
            "gives": [before(rule)[pick], glyph(_SHIFT + rule), after(rule)[19 - pick]],
        }
        for rule, pick in ((0, 0), (347, 5), (rules - 1, 19))
    ]
    # Rule 5's glyph between two glyphs of its before set, of which neither is of its after set.
    shapes.append({"text": f"{glyph(55)} {glyph(5)} {glyph(55)}", "gives": [glyph(55), glyph(5), glyph(55)]})
    return 2 * _SHIFT, code, shapes


def _contexts_of_classes() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """35 classes of 20 glyphs, and 16,000 chained substitution rules of them, each of two classes before, one to apply the lookup `X` at and one after: rule `r` holds the classes `r % 35` and `r // 35 % 35` before, `13 r % 35` at and `r // 1225` after, so no two rules have the same classes around their glyph and the rules take more than 64 KB. One subtable of them is held to 64,000 bytes, so a break follows every 1,000th rule."""
    classes, rules, group = 35, 16000, 1000

    def rule_of(rule: int) -> tuple[int, int, int, int]:
        return rule % classes, rule // classes % classes, 13 * rule % classes, rule // classes // classes

    def chain(rule: int) -> dict[str, Any]:
        first, second, middle, last = rule_of(rule)
        return {
            "chain": "sub",
            "before": [f"@c{first}", f"@c{second}"],
            "at": [[f"@c{middle}", "X"]],
            "after": [f"@c{last}"],
        }

    code: list[Any] = [
        {"class": f"@c{at}", "glyphs": [glyph(20 * at + one) for one in range(20)]} for at in range(classes)
    ]
    code.append(_shift())
    code.append(
        {
            "feature": "calt",
            "statements": [
                statement
                for rule in range(rules)
                for statement in (*(["subtable"] if rule and rule % group == 0 else []), chain(rule))
            ],
        }
    )

    def text(first: int, second: int, middle: int, last: int, pick: int) -> list[str]:
        return [
            glyph(20 * first + pick),
            glyph(20 * second + 19 - pick),
            glyph(20 * middle + pick // 2),
            glyph(20 * last + 19),
        ]

    shapes = []
    for rule, pick in ((0, 0), (8468, 7), (rules - 1, 19)):
        glyphs = text(*rule_of(rule), pick)
        shapes.append(
            {
                "text": " ".join(glyphs),
                "gives": [*glyphs[:2], glyph(_SHIFT + 20 * rule_of(rule)[2] + pick // 2), glyphs[3]],
            }
        )
    # No rule has the last class after its glyph.
    untouched = text(0, 0, 0, classes - 1, 3)
    shapes.append({"text": " ".join(untouched), "gives": untouched})
    return 2 * _SHIFT, code, shapes


def _inline_contexts() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """3,000 chained substitution rules that each substitute their glyph by one they name, which the compile puts in lookups of its own: rule `r` substitutes glyph `r % 200`, before any of the ten glyphs `200 + (7 r + 37 j) % 300` for `j` below 10, by glyph `500 + 3 r % 100`. The sets after are scattered and overlap, so no ClassDef holds them, and the rules take more than 64 KB. Where two rules match, the first applies."""
    rules = 3000

    def after(rule: int) -> list[int]:
        return [200 + (7 * rule + 37 * one) % 300 for one in range(10)]

    code = [
        {
            "feature": "calt",
            "statements": [
                {
                    "chain": "sub",
                    "before": [],
                    "at": [[glyph(rule % 200)]],
                    "after": [[glyph(one) for one in after(rule)]],
                    "by": glyph(500 + 3 * rule % 100),
                }
                for rule in range(rules)
            ],
        }
    ]

    def gives(at: int, next_one: int) -> list[str]:
        rule = next((rule for rule in range(at, rules, 200) if next_one in after(rule)), None)
        return [glyph(at if rule is None else 500 + 3 * rule % 100), glyph(next_one)]

    shapes = [
        {"text": f"{glyph(at)} {glyph(next_one)}", "gives": gives(at, next_one)}
        for at, next_one in (
            (0, 200),
            (0, 237),
            (123, after(2923)[4]),
            (199, after(2999)[9]),
            (17, after(17)[3]),
        )
    ]
    shapes.append({"text": f"{glyph(200)} {glyph(0)}", "gives": [glyph(200), glyph(0)]})
    return 600, code, shapes


def _position_contexts() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Seven single positioning lookups, `P{k}` moving each of the first 200 glyphs by `10 (k + 1)` units of advance, and 3,000 chained positioning rules: rule `r` applies `P{r % 7}` at glyph `r % 200` after any of 20 glyphs from `220 + 20 (r % 7)` or glyph `220 + 13 r % 140`, and before glyph `200 + r // 200`. The sets before overlap, so no ClassDef holds them, and the rules take more than 64 KB."""
    rules, kinds = 3000, 7

    def rule_of(rule: int) -> tuple[list[str], int, int, int]:
        before = [glyph(220 + 20 * (rule % kinds) + one) for one in range(20)] + [
            glyph(220 + 13 * rule % 140)
        ]
        return before, rule % 200, 200 + rule // 200, rule % kinds

    code: list[Any] = [
        {
            "lookup": f"P{kind}",
            "statements": [{"pos": [glyph(at)], "value": [0, 0, 10 * (kind + 1), 0]} for at in range(200)],
        }
        for kind in range(kinds)
    ]
    code.append(
        {
            "feature": "kern",
            "statements": [
                {"chain": "pos", "before": [before], "at": [[glyph(at), f"P{kind}"]], "after": [glyph(after)]}
                for before, at, after, kind in map(rule_of, range(rules))
            ],
        }
    )
    shapes = []
    for rule, pick in ((0, 0), (1777, 11), (1778, 20), (rules - 1, 19)):
        before, at, after, kind = rule_of(rule)
        shapes.append(
            {
                "text": f"{before[pick]} {glyph(at)} {glyph(after)}",
                "gives": [before[pick], moved(glyph(at), 10 * (kind + 1), 0, 0), glyph(after)],
            }
        )
    # Rule 0's glyphs without the glyph before them, and after a glyph of no before set.
    shapes.append({"text": f"{glyph(0)} {glyph(200)}", "gives": [glyph(0), glyph(200)]})
    shapes.append(
        {"text": f"{glyph(219)} {glyph(0)} {glyph(200)}", "gives": [glyph(219), glyph(0), glyph(200)]}
    )
    return 360, code, shapes


def _single_positions() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """80 single positioning lookups of the feature `kern`, lookup `l` moving 300 of 600 glyphs from `37 l` on, in runs of glyphs that share a value and runs that do not, which take more than 64 KB: a glyph is moved by the sum of what each lookup that holds it gives."""
    lookups, size, glyphs = 80, 300, 600

    def value(lookup: int, one: int) -> list[int]:
        if one % 60 < 30:
            return [lookup % 5 + 1, lookup % 3 + 1, 2, 0]
        return [one % 7 + 1, lookup % 4 + 1, (lookup + one) % 9 + 1, 0]

    held: dict[int, list[int]] = {at: [0, 0, 0, 0] for at in range(glyphs)}
    code: list[Any] = []
    for lookup in range(lookups):
        statements = []
        for one in range(size):
            at = (37 * lookup + one) % glyphs
            statements.append({"pos": [glyph(at)], "value": value(lookup, one)})
            held[at] = [sum(pair) for pair in zip(held[at], value(lookup, one), strict=True)]
        code.append({"lookup": f"L{lookup}", "statements": statements})
    code.append({"feature": "kern", "statements": [{"use": f"L{lookup}"} for lookup in range(lookups)]})
    shapes = [
        {"text": glyph(at), "gives": [moved(glyph(at), held[at][2], held[at][0], held[at][1])]}
        for at in (0, 299, 444, glyphs - 1)
    ]
    shapes.append({"text": glyph(0), "features": {"kern": False}, "gives": [glyph(0)]})
    return glyphs, code, shapes


def _extension_lookups() -> tuple[int, list[Any], list[dict[str, Any]]]:
    """Ten classes of 50 glyphs and six single substitution lookups of the feature `salt`, each of one class by another, of which those that state `extension` take extension subtables though the table is small: a glyph goes through each lookup in turn."""
    classes = 10
    moves = [(0, 1, True), (1, 4, False), (2, 7, True), (3, 0, True), (4, 3, False), (5, 6, True)]
    code: list[Any] = [
        {"class": f"@a{at}", "glyphs": [glyph(50 * at + one) for one in range(50)]} for at in range(classes)
    ]
    for at, (was, now, extension) in enumerate(moves):
        lookup: dict[str, Any] = {"lookup": f"L{at}", "statements": [{"sub": [f"@a{was}"], "by": f"@a{now}"}]}
        if extension:
            lookup["extension"] = True
        code.append(lookup)
    code.append({"feature": "salt", "statements": [{"use": f"L{at}"} for at in range(len(moves))]})

    def through(at: int) -> int:
        held, one = divmod(at, 50)
        for was, now, _extension in moves:
            if held == was:
                held = now
        return 50 * held + one

    shapes = [
        {"text": glyph(at), "features": {"salt": True}, "gives": [glyph(through(at))]}
        for at in (0, 75, 149, 230, 260, 499)
    ]
    return 50 * classes, code, shapes


# The facts each kind states beside its shapes, where a kind has more to say than the length of its table.
EXTRA: dict[str, dict[str, Any]] = {
    "glyph pairs, then class pairs, in one lookup take a subtable of each format": {
        "pair_formats": {"kern": [1, 2]}
    },
    "lookups that state extension take extension subtables in a small table": {
        "extension": {"GSUB": [True, False, True, True, False, True]}
    },
}

KINDS: dict[str, tuple[str | None, Callable[[], tuple[int, list[Any], list[dict[str, Any]]]]]] = {
    "glyph pairs past 64 KB split into subtables that each reach their pairs": ("GPOS", _glyph_pairs),
    "glyph pairs of four fields past 64 KB split into subtables that each reach their pairs": (
        "GPOS",
        _four_fields,
    ),
    "class pairs past 64 KB split into subtables that each reach their classes": ("GPOS", _class_pairs),
    "class pairs past 64 KB of classes out of order split into subtables that each reach their classes": (
        "GPOS",
        _uneven_classes,
    ),
    "glyph pairs, then class pairs, in one lookup take a subtable of each format": (
        "GPOS",
        _glyph_then_class_pairs,
    ),
    "marks over bases past 64 KB reach every anchor": ("GPOS", _marks),
    "marks over bases past 64 KB that lack anchors for some classes reach every anchor they have": (
        "GPOS",
        _marks_with_gaps,
    ),
    "ligatures past 64 KB reach every one of them": ("GSUB", _ligatures),
    "ligature sets of one first glyph that together are past 64 KB each take a subtable and reach every ligature": (
        "GSUB",
        _ligatures_of_one_glyph,
    ),
    "chained substitution contexts of glyph sets past 64 KB all apply": ("GSUB", _contexts),
    "chained substitution contexts of classes past 64 KB all apply": ("GSUB", _contexts_of_classes),
    "chained substitutions that name their glyphs past 64 KB all apply": ("GSUB", _inline_contexts),
    "chained positioning contexts past 64 KB all apply": ("GPOS", _position_contexts),
    "single positionings past 64 KB all apply": ("GPOS", _single_positions),
    "lookups past the reach of the lookup list are all applied": ("GSUB", _lookups),
    "lookups that state extension take extension subtables in a small table": (None, _extension_lookups),
}


def run(name: str) -> ProgramRun:
    """The run of the kind `name`."""
    tag, make = KINDS[name]
    glyphs, code, shapes = make()
    files = {
        "glyphs.yaml": (
            "glyphs:\n  space: {advance_width: 4}\n"
            + "".join(f"  {glyph(at)}: {{bitmap: ['#']}}\n" for at in range(glyphs))
        ).encode(),
        "metadata.yaml": METADATA.encode(),
        "names.yaml": b"space: 0x20\n",
        "request.json": (json.dumps(REQUEST, indent=2) + "\n").encode(),
        "code.json": ("[\n" + ",\n".join(json.dumps(statement) for statement in code) + "\n]\n").encode(),
    }
    return ProgramRun(
        name=f"{CASE}/{name}",
        program="ams-build",
        arguments=("compile", f"{AT}/request.json"),
        input="",
        goes_on=False,
        files=files,
        made={},
        expect={
            "status": 0,
            "wrote": ["R.otf"],
            "tables": {
                "R.otf": {"longer_than_64k": [tag] if tag else [], **EXTRA.get(name, {}), "shapes": shapes}
            },
        },
    )


def program_runs(scratch: Path) -> list[ProgramRun]:
    """A run of each kind. `scratch` is unused: these runs need no build."""
    del scratch
    return [run(name) for name in KINDS]
