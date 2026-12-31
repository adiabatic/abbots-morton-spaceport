"""Whole units of `sweep-font`, texts of three symbols and more included, run with the release build of the program over the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`): the font as built, and each of its faults (the facts edited by `sweep_cases.PERTURBED`, and the fonts `doubled` and `swapped`), which must be found in every kind of configuration that can show it.

The case folder `engine/sweep-blood/fixtures/runs/sweep-units/` holds a run of each fault under each kind of configuration over texts of up to two symbols (`engine/test_program_runs_commands.py`). These tests hold what those runs do not state: the counts over every text of up to three symbols, by its last symbol, under any window ceiling, what a unit tells of its progress, where each kind of divergence is first seen and which exemplars a unit gives, a list's first divergences whatever the order of the list, a font whose tables are patched, a pair the kern assignment leaves out, the facts of another font, and the flags a unit refuses.

The mini build's alphabet has twelve symbols, so a unit of every text of up to three symbols sweeps 12 + 12² + 12³ = 1884 texts, and one of the texts whose last symbol is given sweeps 1 + 12 + 12² = 157. A text's rank among those of its length counts its symbols' places in the alphabet as the digits of a number in base 12.
"""

from __future__ import annotations

import json
import struct
import subprocess
from pathlib import Path

import pytest

from engine.fixtures import program_runs, sweep_cases, sweep_commands
from engine.tools import ams_program

# The flags of each kind of configuration: the default one, a cosmetic one and a cosmetic one beside a settled set.
SS06 = ["--features=ss06"]
SS06_SS07 = ["--features=ss06,ss07", "--settle-features=ss07"]
# The mini build's alphabet, in its order.
SYMBOLS = [
    "U+0020",
    "U+00B7",
    "U+200C",
    "U+E650",
    "U+E652",
    "U+E653",
    "U+E65A",
    "U+E665",
    "U+E667",
    "U+E670",
    "U+E679",
    "U+E67A",
]


def rank(text: str) -> int:
    """A text's rank among the texts of its length: its symbols' places in the alphabet as the digits of a number in base 12."""
    places = [int(symbol.removeprefix("U+"), 16) for symbol in SYMBOLS]
    out = 0
    for point in text:
        out = out * len(places) + places.index(ord(point))
    return out


@pytest.fixture(scope="session")
def builds(build_once) -> Path:
    """The folder that holds the session builds `sweep-mini` and `sweep-commands`, made once a run."""
    mini = build_once(sweep_cases.NAME, sweep_cases.build_into)
    commands = build_once(sweep_commands.NAME, sweep_commands.build_into)
    assert mini.parent == commands.parent
    return mini.parent


@pytest.fixture(scope="session")
def binary() -> Path:
    """The release build of the program, built from this checkout's sources."""

    ams_program.ensure_built()
    return ams_program.BINARY


@pytest.fixture
def at(builds, tmp_path) -> Path:
    """A folder with the mini build's spec, its fonts `built`, `doubled` and `swapped` with their facts, and the facts of `built` under each perturbation of `sweep_cases.PERTURBED`, by its name."""
    mini = builds / sweep_cases.NAME / "mini"
    (tmp_path / "spec.json").write_bytes((mini / "spec.json").read_bytes())
    for name in ("built", *sweep_cases.OTHER_FONTS):
        for suffix in (".otf", ".json"):
            (tmp_path / f"{name}{suffix}").write_bytes((mini / f"{name}{suffix}").read_bytes())
    for name in sweep_cases.PERTURBED:
        (tmp_path / f"{name}.json").write_bytes(
            program_runs.EDITS[f"sweep-{name}"]((mini / "built.json").read_bytes())
        )
    return tmp_path


class Unit:
    """What one run of `sweep-font` did: its status, its answer and what it told."""

    def __init__(self, binary: Path, at: Path, facts: str, font: str, flags: list[str], texts: str = ""):
        arguments = [
            str(binary),
            "sweep",
            "sweep-font",
            f"{at}/spec.json",
            f"{at}/{facts}.json",
            f"{at}/{font}.otf",
            "--config=unit",
            *flags,
        ]
        done = subprocess.run(arguments, input=texts.encode(), capture_output=True, timeout=300)
        self.status, self.out, self.told = done.returncode, done.stdout.decode(), done.stderr.decode()

    def answer(self) -> dict:
        """The answer, whose every exemplar gives its text's length and rank, and which names no mode: no unit here compares with the slots of a ZWNJ dropped."""
        assert self.status == 0, self.told
        answer = json.loads(self.out)
        for one in answer["exemplars"]:
            assert (one["length"], one["rank"]) == (len(one["text"]), rank(one["text"])), one
        assert answer["modes"] == []
        return answer

    def counts(self) -> str:
        """Its texts and its shapings, the count of each kind, and where each is first seen, as compact JSON."""
        if self.status:
            return f"exit {self.status}"
        answer = self.answer()
        kinds, seen = (
            json.dumps(answer[key], separators=(",", ":")) for key in ("divergences_by_kind", "first_seen")
        )
        return f"{answer['sequences']} {answer['shaping_runs']} {kinds} {seen}"

    def exemplar(self, place: int) -> str:
        """The symbols, the position, the kind, the expected and the got of the exemplar at `place`, or how many there are where there is none there."""
        exemplars = self.answer()["exemplars"]
        if place >= len(exemplars):
            return f"{len(exemplars)} exemplars"
        one = exemplars[place]
        points = " ".join(f"{ord(point):04X}" for point in one["text"])
        return f"{points} {one['position']} [{one['kind']}] {one['expected']} | {one['got']}"


def test_every_text_of_up_to_three_symbols_is_clean_on_the_font_as_built(binary, at):
    """Whole, by its last symbol, under any window ceiling and in every kind of configuration. With ss03 and ·Tea as its trigger, a unit sweeps the texts that end in the given symbol and hold ·Tea: 1 + 12 + 12 - 1 that end in a space, and all 157 that end in ·Tea."""
    whole = "1884 1884 {} {}"
    assert Unit(binary, at, "built", "built", ["--max-length=3"]).counts() == whole
    ceilings: list[list[str]] = [[], ["--memo-windows=7"], ["--memo-windows=1"]]
    for place, symbol in enumerate(SYMBOLS):
        flags = [*ceilings[place % 3], "--max-length=3", f"--last={symbol}"]
        assert Unit(binary, at, "built", "built", flags).counts() == "157 157 {} {}", symbol
    ss03 = ["--features=ss03", "--settle-features=ss03", "--max-length=3"]
    assert (
        Unit(binary, at, "built", "built", [*ss03, "--last=U+0020", "--triggers=U+E652"]).counts()
        == "24 24 {} {}"
    )
    assert (
        Unit(binary, at, "built", "built", [*ss03, "--last=U+E652", "--triggers=U+E652"]).counts()
        == "157 157 {} {}"
    )
    assert (
        Unit(binary, at, "built", "built", ["--max-length=4", "--last=U+E650", "--memo-windows=50"]).counts()
        == "1885 1885 {} {}"
    )
    assert (
        Unit(binary, at, "built", "built", ["--features=ss10", "--max-length=2", "--last=U+E652"]).counts()
        == "13 13 {} {}"
    )
    for features in (SS06, SS06_SS07):
        assert Unit(binary, at, "built", "built", [*features, "--max-length=3"]).counts() == whole
        assert (
            Unit(binary, at, "built", "built", [*features, "--max-length=3", "--memo-windows=7"]).counts()
            == whole
        )


def test_a_unit_tells_how_many_texts_it_has_shaped_after_each_length(binary, at):
    for flags, counts in (
        (["--max-length=3", "--last=U+E653"], "1 13 157"),
        (["--max-length=2", "--features=ss10"], "12 156"),
        (["--max-length=3", "--features=ss06"], "12 156 1884"),
    ):
        unit = Unit(binary, at, "built", "built", ["--progress", *flags])
        assert unit.status == 0
        assert unit.told.replace("[p] shaped ", "").strip().replace("\n", " ") == counts, flags


def test_each_fault_over_texts_of_three_symbols_is_counted_placed_and_first_seen_alike_in_the_default_and_the_cosmetic_configurations(
    binary, at
):
    """A unit gives at most 20 exemplars. A letter or a space before a space, and ·It before ·Pea, kerns a pixel tighter, so a zero kern value gives it the wider advance, and a text split at the space after a letter differs from the whole; two spaces need no facing pair of sides, so where no glyph has a leading side the kern between them alone shows as a kern; ·Pea before a space doubled takes another glyph, and ·Tea misnamed is not what the font gives."""
    pea_space = {
        0: "E650 0020 -1 [split-length] 1 glyphs (split) | 2 glyphs (full)",
        1: "E650 0020 -1 [length] 2 glyphs | 3 glyphs",
    }
    faults = (
        (
            "zeroed",
            "built",
            '{"kern":278,"split":238} {"kern":[2,0,0],"split":[2,36,0]}',
            {
                0: "0020 0020 0 [kern] advance 350 (space: hmtx plus kern 0) | advance 300",
                1: "E650 0020 0 [split] qsPea.full (split halves) | qsPea.full (full)",
                15: "E670 E650 0 [kern] advance 100 (qsIt.sole: hmtx plus kern 0) | advance 50",
            },
        ),
        (
            "unled",
            "built",
            '{"kern":16,"split":238,"kern-side":993} {"kern":[2,0,0],"split":[2,36,0],"kern-side":[2,36,1]}',
            {
                0: "0020 0020 0 [kern] advance 350 (space: hmtx plus kern 0) | advance 300",
                2: "E650 0020 0 [kern-side] a facing pair in kern-classes.json for qsPea.full | space | no facing pair of their sides",
                3: "E650 E652 0 [kern-side] a facing pair in kern-classes.json for qsPea.full | qsTea.full | no facing pair of their sides",
            },
        ),
        (
            "doubled",
            "doubled",
            '{"split-length":234,"length":234,"kern-side":50} {"split-length":[2,36,0],"length":[2,36,1],"kern-side":[3,468,2]}',
            pea_space,
        ),
        (
            "misnamed",
            "built",
            '{"name":182} {"name":[1,4,0]}',
            {
                0: "E652 0 [name] qsTea.misnamed | qsTea.full",
                1: "0020 E652 1 [name] qsTea.misnamed | qsTea.full",
            },
        ),
        (
            "shifted",
            "built",
            '{"gap":990} {"gap":[2,39,0]}',
            {
                0: "E650 E650 0 [gap] gap 0 at junction (exit (250, 300)) | entry (200, 300) (qsPea.half.ex-y6 -> qsPea.full.en-y6)",
                1: "E650 E653 0 [gap] gap 0 at junction (exit (250, 0)) | entry (200, 0) (qsPea.full.ex-y0 -> qsDay.half.en-y0)",
            },
        ),
    )
    for facts, font, counts, exemplars in faults:
        for features in ([], SS06, SS06_SS07):
            unit = Unit(binary, at, facts, font, [*features, "--max-length=3"])
            assert unit.counts() == f"1884 1884 {counts}", (facts, features)
            assert unit.exemplar(20) == "20 exemplars", (facts, features)
            for place, words in exemplars.items():
                if place == 0 or not features:
                    assert unit.exemplar(place) == words, (facts, features, place)
    for features in (SS06, SS06_SS07):
        assert (
            Unit(binary, at, "swapped", "swapped", [*features, "--max-length=3"]).counts()
            == "1884 1884 {} {}"
        )
        answer = Unit(binary, at, "renamed", "built", [*features, "--max-length=3"]).answer()
        assert list(answer["divergences_by_kind"]) == ["name"]
        assert all(exemplar["expected"].endswith(".wrong") for exemplar in answer["exemplars"])


def test_a_fault_is_found_by_the_unit_of_one_last_symbol_and_a_split_across_a_zwnj_without_a_kern_assignment(
    binary, at
):
    """Of the texts of up to three symbols that end in ·Pea, the font kerns 25: ·It·Pea alone, after each of the 12 symbols and before another ·Pea, 14 in all, ·It and ·Pea across a ZWNJ, and a space after each of the nine letters or a space. Split at the ZWNJ or at the space after a letter, 10 of them differ from the whole."""
    to_pea = ["--max-length=3", "--last=U+E650"]
    zeroed = Unit(binary, at, "zeroed", "built", to_pea)
    assert zeroed.counts() == '157 157 {"kern":25,"split":10} {"kern":[2,111,0],"split":[3,435,0]}'
    assert zeroed.exemplar(0) == "E670 E650 0 [kern] advance 100 (qsIt.sole: hmtx plus kern 0) | advance 50"
    doubled = Unit(binary, at, "doubled", "doubled", ["--max-length=3", "--last=U+0020", "--memo-windows=3"])
    assert (
        doubled.counts()
        == '157 157 {"split-length":135,"length":135,"kern-side":50} {"split-length":[2,36,0],"length":[2,36,1],"kern-side":[3,468,2]}'
    )
    unkerned = Unit(binary, at, "unkerned", "built", to_pea)
    assert unkerned.counts() == '157 157 {"split":10} {"split":[3,435,0]}'
    assert unkerned.exemplar(10) == "10 exemplars"
    assert unkerned.exemplar(0) == "E650 0020 E650 0 [split] qsPea.full (split halves) | qsPea.full (full)"
    assert unkerned.exemplar(7) == "E670 200C E650 0 [split] qsIt.sole (split halves) | qsIt.sole (full)"


def test_the_overlays_faults_are_told_with_what_each_copy_should_have_been(binary, at):
    for facts, font, place, words in (
        (
            "zeroed",
            "built",
            0,
            "0020 0020 0 [overlay-position] offset (0, 0) advance 350 (space) | offset (0, 0) advance 300",
        ),
        (
            "zeroed",
            "built",
            3,
            "E650 E653 0 [overlay-position] offset (0, 0) advance 250 (qsPea.ss10) | offset (0, 0) advance 200",
        ),
        (
            "unled",
            "built",
            2,
            "E650 0020 0 [kern-side] a facing pair in kern-classes.json for qsPea.ss10 | space | no facing pair of their sides",
        ),
        (
            "unled",
            "built",
            3,
            "E650 E650 0 [kern-side] a facing pair in kern-classes.json for qsPea.ss10 | qsPea.ss10 | no facing pair of their sides",
        ),
        ("doubled", "doubled", 1, "E650 0020 -1 [length] 2 glyphs | 3 glyphs"),
        ("swapped", "swapped", 0, "E650 0020 0 [split] qsPea.ss10 (split halves) | qsTea.ss10 (full)"),
        ("swapped", "swapped", 1, "E650 0020 0 [name] qsPea.ss10 | qsTea.ss10"),
    ):
        assert (
            Unit(binary, at, facts, font, ["--features=ss10", "--max-length=2"]).exemplar(place) == words
        ), (facts, place)


def test_a_lists_first_divergences_are_placed_by_their_texts_symbols_whatever_the_order_of_the_list(
    binary, at
):
    """The texts that first show each fault, longer ones before shorter ones, and one of them again. A text's rank is its symbols' places in base 12, so that of ·It·Tea·Oy is 9·144 + 4·12 + 10 = 1354 and that of ·Day·May, two spaces and ·Oy is 5·12⁴ + 7·12³ + 0 + 0 + 10 = 115786."""
    texts = "E670 E652 E679\nE653 E67A E667\nE652 E667 E650 200C E670 200C\nE653 E665 0020 0020 E679\nE670 E652\nE653 E67A E667\n"
    for ceiling in ("--memo-windows=1", "--memo-windows=11"):
        flags = ["--texts=-", ceiling]
        assert Unit(binary, at, "built", "built", flags, texts).counts() == "6 6 {} {}"
        for facts, font, seen in (
            ("misnamed", "built", '"name":[2,112,0]'),
            ("shifted", "built", '"gap":[3,860,0]'),
            ("zeroed", "built", '"split":[6,1166798,0],"kern":[6,1166798,1]'),
            ("unled", "built", '"kern-side":[3,1354,0],"split":[6,1166798,0]'),
            (
                "doubled",
                "doubled",
                '"split-length":[5,115786,0],"length":[5,115786,1],"kern-side":[5,115786,2]',
            ),
            ("unkerned", "built", '"split":[6,1166798,0]'),
        ):
            counts = Unit(binary, at, facts, font, flags, texts).counts()
            assert counts.startswith("6 6 ") and seen in counts, (facts, ceiling, counts)
    zeroed = Unit(binary, at, "zeroed", "built", ["--texts=-"], texts)
    assert (
        zeroed.exemplar(0)
        == "E652 E667 E650 200C E670 200C 2 [split] qsPea.full (split halves) | qsPea.full (full)"
    )
    doubled = Unit(binary, at, "doubled", "doubled", ["--texts=-"], texts)
    assert (
        doubled.exemplar(0) == "E653 E665 0020 0020 E679 -1 [split-length] 3 glyphs (split) | 4 glyphs (full)"
    )


def _table_span(font: bytes, tag: bytes) -> tuple[int, int]:
    """Where a table of a font starts and ends, by the font's table directory."""
    (count,) = struct.unpack_from(">H", font, 4)
    for record in range(12, 12 + 16 * count, 16):
        if font[record : record + 4] == tag:
            start, length = struct.unpack_from(">II", font, record + 8)
            return start, start + length
    raise KeyError(tag)


def _patched(font: bytes, tag: bytes, old: bytes, new: bytes) -> bytes:
    """`font` with `new` written over `old`, of the same length, wherever the table `tag` holds it; at least once."""
    start, end = _table_span(font, tag)
    table = font[start:end]
    assert table.count(old) > 0 and len(old) == len(new)
    return font[:start] + table.replace(old, new) + font[end:]


def test_a_join_drawn_a_pixel_high_lifts_a_letter_off_its_height_and_a_font_without_the_cosmetic_lookup_shows_the_plain_letter(
    binary, at
):
    built = (at / "built.otf").read_bytes()
    # Each anchor at (200, 300), which is an exit there, is moved up to 350.
    (at / "lifted.otf").write_bytes(
        _patched(built, b"GPOS", bytes([0, 1, 0, 0xC8, 1, 0x2C]), bytes([0, 1, 0, 0xC8, 1, 0x5E]))
    )
    raised = Unit(binary, at, "built", "lifted", ["--texts=-"], "E650 E650\n").counts()
    assert '"height":1' in raised and "name" not in raised
    # The feature is there under another name, so asking for ss06 changes nothing.
    (at / "plain.otf").write_bytes(_patched(built, b"GSUB", b"ss06", b"ss16"))
    for features in (SS06, SS06_SS07):
        assert '"name":' in Unit(binary, at, "built", "plain", [*features, "--max-length=2"]).counts()


def test_a_pair_that_the_kern_assignment_leaves_out_is_found_and_the_facts_of_another_font_are_refused(
    binary, at, builds
):
    facts = json.loads((at / "built.json").read_text())
    # Its value is zero, so nothing in the font tells of it.
    pair = ["qsDay[full]", "qsDay", 0]
    assert pair in facts["kern"]["values"]
    facts["kern"]["values"].remove(pair)
    assert '"qsDay[full]"' in json.dumps(facts)
    (at / "dropped.json").write_text(json.dumps(facts))
    assert '"kern-side":' in Unit(binary, at, "dropped", "built", ["--max-length=3"]).counts()
    (at / "other.otf").write_bytes((builds / sweep_commands.NAME / "pins" / "breaking.otf").read_bytes())
    other = Unit(binary, at, "built", "other", ["--max-length=1"])
    assert (other.status, other.out) == (1, "")
    assert f"glyphs and the facts name {len(facts['glyphs'])}; the facts are another font's" in other.told
    for flag in ("--settle-features=ss10", "--memo-windows=5"):
        assert (
            Unit(binary, at, "built", "built", ["--max-length=2", "--features=ss10", flag]).status == 1
        ), flag
    assert Unit(binary, at, "built", "built", ["--texts=-"], "E650\n\n").status == 1
