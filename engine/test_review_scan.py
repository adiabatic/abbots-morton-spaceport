"""Tests for the Python side of the review corpus's candidate scan (`engine/review/review_scan.py`) and the finder that runs it (`diff_units.UnitFinder`), at the boundary with the sweep binary (`ams-sweep review-scan`). The crate's own tests in `engine/sweep-rs/src/review_scan.rs`, whose module doc specifies the scan, cover what it shapes and keeps.

Here: the request `UnitFinder.add_config` queues and `review_scan.write_request` writes; the binary's answer over synthetic diffs on the pipeline's mini spec, read back and taken into the finder's tables and its units; a literal answer taken into the tables; `units` refusing a finder it has not scanned; the answer's bytes at several widths; the binary's refusals of a malformed request and of a usage mistake; the reader's refusals of an answer the binary does not write; the scan's width (`review_scan.scan_threads`); a lone surrogate refused before the binary runs; and the request's `unlike`, which is the glyphs that draw differently and not the glyph changes. The corpus built through the scan is `engine/test_review_diff_units.py`'s and `engine/test_review_build.py`'s.

The synthetic diffs reach every source a join row's text can come from and every reading of a quiet record, over the frozen mini bundle's font against a copy with one glyph wider and one redrawn.
"""

import copy
import json
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import fixtures
from engine.review import diff_units, review_scan, tablediff
from engine.review.tablediff import (
    JoinDiffEntry,
    JoinKey,
    JoinValue,
    SettlementDiffEntry,
    SettlementKey,
    SettlementValue,
)
from engine.tools import memory_budget, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "engine" / "review" / "fixtures"
MINI_FONT = FIXTURES / "mini" / "Senior-Regular.otf"
PEA, TEA, DAY, MAY, OY, UTTER = "", "", "", "", "", ""


@pytest.fixture(scope="module")
def edited_font(tmp_path_factory) -> Path:
    """The mini bundle's font with `qsTea.full` 50 units wider, so a text holding it draws differently with every name alike, and `qsMay.loop.ex-y5` drawn as `qsTea.full`, so it draws unlike (`Fonts.drawn_alike`)."""
    font = TTFont(str(MINI_FONT))
    advance, bearing = font["hmtx"].metrics["qsTea.full"]
    font["hmtx"].metrics["qsTea.full"] = (advance + 50, bearing)
    charstrings = font["CFF "].cff.topDictIndex[0].CharStrings
    charstrings["qsMay.loop.ex-y5"] = charstrings["qsTea.full"]
    path = tmp_path_factory.mktemp("review-scan") / "edited.otf"
    font.save(str(path))
    return path


def _codepoints(text: str) -> tuple[int, ...]:
    return tuple(map(ord, text))


def _settlement(config: str, label: str, bucket: str) -> SettlementDiffEntry:
    old = None if bucket == "added" else SettlementValue("a", False, "old")
    new = (
        None
        if bucket == "removed"
        else SettlementValue("a" if bucket == "provenance-only" else "b", False, "new")
    )
    return SettlementDiffEntry(
        bucket=bucket, config=config, key=SettlementKey(config, label, None, None, None), old=old, new=new
    )


def _join(config: str, left: str, right: str, *, old: bool = True, new: bool = True) -> JoinDiffEntry:
    return JoinDiffEntry(
        bucket="changed" if old and new else ("removed" if old else "added"),
        config=config,
        key=JoinKey(config, left, right),
        old=JoinValue("x-height", 0) if old else None,
        new=JoinValue("baseline", 1) if new else None,
    )


# Three configurations over the mini spec, each as `UnitFinder.add_config`'s arguments. `default` changes ·May's rules, a label no rune spells and ·Oy's provenance alone, with two extra texts and four join rows: one its candidates hold, one an extended text holds (the left cell's prefix is a certificate), one only the before font's table holds, and one no text holds. `ss04` changes nothing but ·Oy's provenance, so its rows are found by the kerning inventory or the bounded search. `ss05` changes ·Tea, whose quiet record the edited font fills.
SYNTHETIC = (
    (
        "default",
        (
            _settlement("default", "qsMay.loop", "changed"),
            _settlement("default", "qsNothing", "added"),
            _settlement("default", "qsOy", "provenance-only"),
        ),
        (
            _join("default", "qsMay.loop.ex-y5", "qsOy.sole.en-y5"),
            _join("default", "qsDay_qsUtter.full", "qsTea.full", old=False),
            _join("default", "qsTea.full", "qsOy.sole.en-y5", new=False),
            _join("default", "qsPea.full", "qsPea.missing"),
        ),
        (("qsMay.loop", _codepoints(PEA + MAY)), ("qsMay.half", ())),
        (
            ("qsMay.loop.ex-y5", _codepoints(DAY + UTTER)),
            ("qsOy.sole", _codepoints(OY + PEA)),
            ("qsOy.sole", _codepoints(OY)),
        ),
        (TEA * 5, MAY + TEA),
    ),
    (
        "ss04",
        (_settlement("ss04", "qsOy", "provenance-only"),),
        (
            _join("ss04", "qsPea.half.ex-y6", "qsPea.full.en-y6", old=False),
            _join("ss04", "qsPea.full", "qsTea.full"),
        ),
        (),
        (),
        (),
    ),
    (
        "ss05",
        (_settlement("ss05", "qsTea.full", "changed"), _settlement("ss05", "qsTea.half", "removed")),
        (),
        (("qsTea.full", _codepoints(TEA + PEA)),),
        (("qsTea.full", _codepoints(PEA + TEA)),),
        (),
    ),
)
INVENTORY = {"ss04": [(PEA + PEA, ("qsPea.half.ex-y6", "qsPea.full.en-y6"))]}


def _finder(after: Path, before: Path = MINI_FONT) -> diff_units.UnitFinder:
    """A finder over the two fonts with the synthetic diffs added."""
    finder = diff_units.UnitFinder(
        fixtures.mini_spec(), diff_units.Fonts(before, after), tablediff.SETTLED_CONFIGS, INVENTORY
    )
    for config, settlement, joins, old, new, extra in SYNTHETIC:
        finder.add_config(config, settlement, joins, old, new, extra)
    return finder


def test_add_config_queues_the_request_the_scan_reads(edited_font):
    """Each configuration's part of the request: its changed letters in `changed_letters` order with their spellings and both tables' certificates of their rules, shortest first, the extra texts shortest first, and each join row with its cells' spellings and the kerning inventory's text for a row the new table holds; the letters whose rows changed only in their provenance are no letters of the request. The rows and counts are kept at once, and nothing is scanned until `scan`."""
    finder = _finder(edited_font)
    requests = {item.request.config: item.request for item in finder._queued}
    default = requests["default"]
    assert default.features == () and requests["ss04"].features == ("ss04",)
    assert default.letters == (
        review_scan.ScanLetter("qsMay", MAY, (PEA + MAY, DAY + UTTER)),
        review_scan.ScanLetter("qsNothing", None, ()),
    )
    assert default.extra_texts == (MAY + TEA, TEA * 5)
    assert [(row.left, row.old, row.new, row.left_word, row.inventory) for row in default.joins] == [
        ("qsMay.loop.ex-y5", True, True, MAY, None),
        ("qsDay_qsUtter.full", False, True, DAY + UTTER, None),
        ("qsTea.full", True, False, TEA, None),
        ("qsPea.full", True, True, PEA, None),
    ]
    assert requests["ss04"].letters == ()
    assert [row.inventory for row in requests["ss04"].joins] == [PEA + PEA, None]
    assert requests["ss05"].letters == (review_scan.ScanLetter("qsTea", TEA, (PEA + TEA, TEA + PEA)),)
    assert finder.counts["default"].letters == 2 and finder.counts["default"].texts == 0
    assert set(finder._rows) == {"qsMay", "qsNothing", "qsOy", "qsTea"}
    document = json.loads(
        review_scan.write_request(
            (["a"], ["a"]), (), finder.alphabet, finder.context, [item.request for item in finder._queued]
        )
    )
    assert document["format"] == review_scan.REQUEST_FORMAT
    assert all(letter["witnesses"] == [] for config in document["configs"] for letter in config["letters"])


@pytest.fixture(scope="module")
def scanned(edited_font) -> diff_units.UnitFinder:
    finder = _finder(edited_font)
    finder.scan(threads=2)
    return finder


def test_the_answer_over_the_synthetic_diffs_reaches_every_source_and_every_quiet_reading(scanned):
    """The binary's answer over the synthetic diffs, read back strictly, reaches every source a join row's text comes from, a row no text holds, and every field of a quiet record, so the finder's taking of it is exercised on each path."""
    assert scanned.scanned is not None and scanned.scanned.threads_asked == 2
    answers = scanned.scanned.answers
    rows = [row for answer in answers for row in answer.joins]
    assert {row.source for row in rows} == set(review_scan.SOURCES) == set(diff_units.JOIN_SOURCES)
    assert any(row.text is None for row in rows)
    quiet = [record for answer in answers for record in answer.quiet]
    for field in ("unattributed", "quiet_certificate", "quiet", "certificate"):
        assert any(getattr(record, field) is not None for record in quiet), field
    assert {answer.config: answer.texts for answer in answers} == {
        config: counts.texts for config, counts in scanned.counts.items()
    }


def test_the_finder_folds_the_scans_answer_into_units(scanned):
    """The units the finder folds from the answer: a join unit for every join row of every configuration, each found by the source the answer names, in the corpus's words, or a unit with no text; ·Tea's quiet unit under ss05; and ·Oy's provenance unit, one for both configurations, its text the shortest new certificate under `default` and its letter alone under ss04, which are one text."""
    units = scanned.units()
    joins = [part for unit in units for part in unit.parts if part.kind == diff_units.JOIN]
    assert {(part.subject.left, part.subject.right) for part in joins} == {
        (entry.key.left, entry.key.right)
        for _config, _settlement, rows, *_rest in SYNTHETIC
        for entry in rows
    }
    assert {unit.found_by for unit in joins if unit.text is not None} <= set(diff_units.JOIN_SOURCES.values())
    assert any(unit.text is None for unit in joins)
    (tea,) = [unit for unit in units if unit.kind == diff_units.QUIET and unit.subject == "qsTea"]
    assert tea.configs == ("ss05",)
    provenance = {unit.configs: unit.text for unit in units if unit.kind == diff_units.PROVENANCE}
    assert provenance == {("default", "ss04"): OY}


def test_a_literal_answer_fills_the_finders_tables():
    """`UnitFinder._take` reads an answer as the corpus keeps it: a cell change's shortest candidates and left glyphs, a quiet record by letter, a provenance record from the configuration's own diff, each join row's text with its source in the corpus's words, and the count of texts shaped."""
    finder = diff_units.UnitFinder(
        fixtures.mini_spec(), diff_units.Fonts(MINI_FONT, MINI_FONT), tablediff.SETTLED_CONFIGS
    )
    config, settlement, joins, old, new, extra = SYNTHETIC[0]
    finder.add_config(config, settlement, joins, old, new, extra)
    answer = review_scan.ScanAnswer(
        "default",
        41,
        (review_scan.ScanCell("qsMay", "qsMay.loop", "qsMay.half", 2, (PEA + MAY,), (("#EDGE", "#EDGE"),)),),
        (review_scan.ScanQuiet("qsNothing", None, None, None, None),),
        (
            review_scan.ScanFound(PEA + MAY, "candidate"),
            review_scan.ScanFound(DAY + UTTER + TEA, "extended"),
            review_scan.ScanFound(None, "candidate"),
            review_scan.ScanFound(PEA + PEA, "search"),
        ),
    )
    queued, finder._queued = finder._queued, []
    finder._take(queued, [answer])
    cell = diff_units.CellChange("qsMay", "qsMay.loop", "qsMay.half")
    assert finder._substitutions[cell]["default"] == diff_units._Shortest(2, {PEA + MAY})
    assert finder._lefts[cell] == {("#EDGE", "#EDGE")}
    assert finder._quiet == {"qsNothing": {"default": diff_units._QuietRecord()}}
    assert finder._provenance == {"qsOy": {"default": OY}}
    assert [found for per in finder._joins.values() for found in per.values()] == [
        (PEA + MAY, "a candidate text"),
        (DAY + UTTER + TEA, "a text that settles the left cell, then the right letter"),
        (None, "a candidate text"),
        (PEA + PEA, "the bounded pair search"),
    ]
    assert finder.counts["default"].texts == 41


def test_units_refuses_a_finder_with_configurations_not_scanned(edited_font):
    with pytest.raises(RuntimeError, match="call UnitFinder.scan before units"):
        _finder(edited_font).units()
    finder = diff_units.UnitFinder(fixtures.mini_spec(), diff_units.Fonts(MINI_FONT, MINI_FONT), ())
    assert finder.scan() is None and finder.units() == []


def test_a_finder_takes_each_configuration_once(edited_font):
    """A configuration's diff is added once, before its scan or after it, since a second add would replace or double what the first found."""
    finder = _finder(edited_font)
    with pytest.raises(ValueError, match="default is added already"):
        finder.add_config("default", (), ())
    finder.scan(threads=1)
    with pytest.raises(ValueError, match="ss05 is added already"):
        finder.add_config("ss05", (), ())


def _request(edited: Path) -> tuple[bytes, list[review_scan.ScanConfig]]:
    """The request the finder writes of the synthetic diffs over the edited pair, and its configurations."""
    finder = _finder(edited)
    configs = [item.request for item in finder._queued]
    request = review_scan.write_request(
        (review_scan.glyph_order(MINI_FONT), review_scan.glyph_order(edited)),
        finder.fonts.unlike(),
        finder.alphabet,
        finder.context,
        configs,
    )
    return request, configs


def _run(request: bytes, *arguments: str, before: Path = MINI_FONT, after: Path = MINI_FONT) -> bytes:
    sweep_binary.ensure_built()
    return sweep_binary.run(["review-scan", str(before), str(after), "-", *arguments], request)


def test_the_answer_bytes_do_not_depend_on_the_width(edited_font):
    """The binary writes the same answer, byte for byte, at one thread, two and five, and with no width named; the request names `qsMay.loop.ex-y5` as drawn unlike."""
    request, _configs = _request(edited_font)
    assert json.loads(request)["unlike"] == ["qsMay.loop.ex-y5"]
    answers = {
        width: _run(request, *([f"--threads={width}"] if width else []), after=edited_font)
        for width in (None, 1, 2, 5)
    }
    assert len(set(answers.values())) == 1
    assert answers[1].endswith(b"\n") and answers[1].count(b"\n") == 1


def _mutated(request: bytes, mutate) -> bytes:
    document = json.loads(request)
    mutate(document)
    return json.dumps(document).encode()


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda document: document.update(format="ams-review-scan-request/1"), "format marker is"),
        (lambda document: document.update(extra=1), 'unknown ["extra"]'),
        (
            lambda document: document["configs"].append(document["configs"][0]),
            "at configs.3: the configuration default",
        ),
        (
            lambda document: document.update(unlike=["qsNowhere"]),
            "at unlike.0: the glyph qsNowhere is not in both",
        ),
        (
            lambda document: document["configs"][1]["joins"][0].update(old=False, new=False),
            "at configs.1.joins.0: the join row",
        ),
        (
            lambda document: document["configs"][1]["joins"][0].update(old=True, new=False),
            "at configs.1.joins.0.inventory: the join row qsPea.half.ex-y6 + qsPea.full.en-y6 has an inventory text but the new table does not hold it",
        ),
        (
            lambda document: document["configs"][0]["extra_texts"].append(""),
            "at configs.0.extra_texts.2: expected a text, got the empty string",
        ),
        (
            lambda document: document["configs"][0]["letters"][0]["witnesses"].extend(["", ""]),
            "at configs.0.letters.0.witnesses.1: the witness E650 is listed twice",
        ),
        (lambda document: document["configs"][0]["features"].append("="), "default: HarfBuzz cannot read"),
        (lambda document: document["glyphs"][1].pop(), "the request's after glyph order names"),
    ],
    ids=[
        "format",
        "unknown-field",
        "config-twice",
        "unlike-outside",
        "neither-table",
        "old-row-inventory",
        "empty-extra-text",
        "witness-twice",
        "feature",
        "glyph-count",
    ],
)
def test_a_malformed_request_is_refused(edited_font, mutate, message):
    """The binary refuses a request whose format, fields, lists, glyph names, rows or features are not what `write_request` writes, an inventory text for a row only the old table holds, an empty extra text, a letter's witness given twice, and a font whose glyph count is not its order's length, exiting 1 with where it is wrong."""
    request, _configs = _request(edited_font)
    with pytest.raises(sweep_binary.SweepRunError, match="exited 1") as refused:
        _run(_mutated(request, mutate))
    assert message in str(refused.value)


@pytest.mark.parametrize(
    "arguments",
    [
        ["review-scan", "a.otf", "b.otf"],
        ["review-scan", "a.otf", "b.otf", "-", "--threads=0"],
        ["review-scan", "a.otf", "b.otf", "-", "--no-kern"],
    ],
)
def test_a_usage_mistake_exits_2(arguments):
    """A missing positional, a width of zero and a flag `review-scan` does not take are usage mistakes."""
    sweep_binary.ensure_built()
    with pytest.raises(sweep_binary.SweepRunError, match="exited 2"):
        sweep_binary.run(arguments, b"")


@pytest.fixture(scope="module")
def answer_line(edited_font) -> tuple[bytes, list[review_scan.ScanConfig]]:
    """The binary's answer to the synthetic request over the edited pair, its third configuration's letter given two witnesses, each holding the wider `qsTea.full`, and the configurations it answers."""
    request, configs = _request(edited_font)
    document = json.loads(request)
    document["configs"][2]["letters"][0]["witnesses"] = [TEA + TEA, PEA + TEA + PEA]
    letter = configs[2].letters[0]
    configs[2] = copy.replace(
        configs[2], letters=(copy.replace(letter, witnesses=(TEA + TEA, PEA + TEA + PEA)),)
    )
    return _run(json.dumps(document).encode(), after=edited_font), configs


def test_the_reader_reads_the_binarys_answer(answer_line):
    """The binary's own answer reads, a configuration for each the request names, in its order, with ·Tea's first quiet witness under ss05 and no witness cell, since the two fonts substitute alike."""
    stdout, configs = answer_line
    answers = review_scan.read_answer(stdout, configs)
    assert [answer.config for answer in answers] == [config.config for config in configs]
    assert answers[2].witness_quiet == (("qsTea", TEA + TEA),) and answers[2].witness_cells == ()


def _first_with(document: dict, key: str) -> dict:
    return next(answer for answer in document["configs"] if answer[key])


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda document: document.update(format="other"), "not an ams-review-scan-answer/2 document"),
        (lambda document: document["configs"].pop(), "other than the 3 configurations"),
        (lambda document: document["configs"][0].update(config="ss04"), "the configuration 'ss04'"),
        (lambda document: document["configs"][0].update(texts=-1), "a text count of -1"),
        (lambda document: document["configs"][0].update(texts=True), "a text count of True"),
        (lambda document: document["configs"][0].update(extra=0), "other than {config, texts"),
        (
            lambda document: _first_with(document, "quiet")["quiet"].reverse(),
            "quiet records out of the request's letter order",
        ),
        (
            lambda document: _first_with(document, "quiet")["quiet"][0].update(certificate=""),
            "certificate is not",
        ),
        (
            lambda document: _first_with(document, "quiet")["quiet"][0].update(rune="qsLow"),
            "malformed quiet record",
        ),
        (lambda document: document["configs"][0]["joins"].pop(), "one text for each of its 4 join rows"),
        (lambda document: document["configs"][0]["joins"][0].update(source="guess"), "malformed join text"),
        (
            lambda document: document["configs"][0]["joins"][0].update(text=None, source="search"),
            "malformed join text",
        ),
        (
            lambda document: document["configs"][0]["substitutions"].append(
                {"rune": "a", "old": "b", "new": "c", "length": 2, "texts": [""], "lefts": [["x", "y"]]}
            ),
            "malformed substitution",
        ),
        (
            lambda document: document["configs"][0]["substitutions"].extend(
                [
                    {
                        "rune": "a",
                        "old": "b",
                        "new": "c",
                        "length": 1,
                        "texts": ["", ""],
                        "lefts": [["x", "y"]],
                    },
                ]
            ),
            "malformed substitution",
        ),
        (
            lambda document: document["configs"][0]["substitutions"].extend(
                [{"rune": "a", "old": "b", "new": "c", "length": 1, "texts": [""], "lefts": [["x", "y"]]}]
                * 2
            ),
            "a cell change listed twice",
        ),
        (
            lambda document: document["configs"][2]["witness_cells"].append(
                {"rune": "a", "old": "b", "new": "c", "text": ""}
            ),
            "malformed witness cell",
        ),
        (
            lambda document: document["configs"][2]["witness_cells"].extend(
                [{"rune": "a", "old": "b", "new": "c", "text": "\ue652\ue652"}] * 2
            ),
            "a witness cell listed twice",
        ),
        (
            lambda document: document["configs"][2]["witness_quiet"][0].update(rune="qsPea"),
            "malformed quiet witness",
        ),
        (
            lambda document: document["configs"][2]["witness_quiet"][0].update(text=""),
            "malformed quiet witness",
        ),
    ],
    ids=[
        "format",
        "configs",
        "config",
        "negative-count",
        "boolean-count",
        "unknown-field",
        "quiet-order",
        "certificate",
        "quiet-rune",
        "joins",
        "source",
        "textless-source",
        "text-length",
        "text-order",
        "cell-twice",
        "witness-cell-text",
        "witness-cell-twice",
        "quiet-witness-rune",
        "quiet-witness-text",
    ],
)
def test_the_reader_refuses_an_answer_the_binary_does_not_write(answer_line, mutate, message):
    """`read_answer` refuses an answer whose format, configurations, counts, fields, substitutions, quiet records, join texts or witness finds are not what `review_scan.rs` writes for the request, naming what it found."""
    stdout, configs = answer_line
    document = json.loads(stdout)
    mutate(document)
    with pytest.raises(sweep_binary.SweepRunError) as refused:
        review_scan.read_answer((json.dumps(document) + "\n").encode(), configs)
    assert message in str(refused.value)


def test_the_reader_refuses_anything_but_one_line_of_json(answer_line):
    """Two answers, an answer without its newline, a list and a broken object are each refused."""
    stdout, configs = answer_line
    for wrong in (stdout + stdout, stdout[:-1], b"[]\n", b"{\n"):
        with pytest.raises(sweep_binary.SweepRunError):
            review_scan.read_answer(wrong, configs)


def test_the_width_is_the_cores_the_memory_allows_or_the_stated_one(monkeypatch):
    """Unstated, the width is as many workers as the memory left after the reserve books at `REVIEW_SCAN_WORKER_BYTES`, capped at the cores; stated, it is the stated count floored at one, and a value that is not a count raises."""
    monkeypatch.delenv("AMS_REVIEW_SCAN_THREADS", raising=False)
    monkeypatch.setattr(memory_budget, "usable_cores", lambda: 8)
    worker = review_scan.REVIEW_SCAN_WORKER_BYTES
    floor = memory_budget.RESERVE_FLOOR_BYTES
    assert review_scan.scan_threads(total_bytes=64_000_000_000) == 8
    three_and_a_half = floor + 3 * worker + worker // 2
    assert memory_budget.os_reserve_bytes(total_bytes=three_and_a_half) == floor
    assert review_scan.scan_threads(total_bytes=three_and_a_half) == 3
    assert review_scan.scan_threads(total_bytes=floor) == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "40")
    assert review_scan.scan_threads() == 40
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "0")
    assert review_scan.scan_threads() == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(RuntimeError, match="AMS_REVIEW_SCAN_THREADS"):
        review_scan.scan_threads()


@pytest.mark.parametrize("place", ["certificate", "witness", "extra text", "inventory"])
def test_a_text_holding_a_lone_surrogate_is_refused_before_the_binary_runs(place):
    """JSON carries no lone surrogate, so `write_request` refuses a text holding one, wherever the configuration holds it, naming the configuration and the text's code points."""
    text = "\ud800"
    letter = review_scan.ScanLetter(
        "qsTea",
        TEA,
        (text,) if place == "certificate" else (),
        (text,) if place == "witness" else (),
    )
    row = review_scan.ScanJoin("a", "b", False, True, None, None, text if place == "inventory" else None)
    config = review_scan.ScanConfig(
        "ss05", ("ss05",), (letter,), (text,) if place == "extra text" else (), (row,)
    )
    with pytest.raises(ValueError, match="ss05: the text D800 E650 holds a lone surrogate"):
        review_scan.write_request((["a"], ["a"]), (), PEA, 0, [config])


def _move_anchors(font: TTFont, moves: dict[tuple[str, str], int]) -> int:
    """Raise each named glyph's named cursive anchor (`entry` or `exit`) by the given font units, in every cursive subtable that has it, and return how many anchors moved."""
    moved = 0
    for lookup in font["GPOS"].table.LookupList.Lookup:
        for subtable in lookup.SubTable:
            subtable = getattr(subtable, "ExtSubTable", subtable)
            if type(subtable).__name__ != "CursivePos":
                continue
            for glyph, record in zip(subtable.Coverage.glyphs, subtable.EntryExitRecord):
                for side in ("entry", "exit"):
                    attribute = "EntryAnchor" if side == "entry" else "ExitAnchor"
                    anchor = getattr(record, attribute)
                    if (glyph, side) in moves and anchor is not None:
                        anchor = copy.deepcopy(anchor)
                        anchor.YCoordinate += moves[glyph, side]
                        setattr(record, attribute, anchor)
                        moved += 1
    return moved


def test_a_glyph_whose_anchors_alone_move_draws_alike(tmp_path):
    """The request's `unlike` is the glyphs whose outline or origin differs (`Fonts.unlike`), not the glyph changes, which count a moved anchor too. With ·May's exit at y5 and ·Oy's entry at y5 both raised by 50 units, the two glyphs are glyph changes in their anchors, yet ·May·Oy places them as before, so the scan takes it as ·May's quiet certificate."""
    font = TTFont(str(MINI_FONT))
    assert _move_anchors(font, {("qsMay.loop.ex-y5", "exit"): 50, ("qsOy.sole.en-y5", "entry"): 50}) == 2
    moved = tmp_path / "anchors.otf"
    font.save(str(moved))
    changes = {change.name: change.differs for change in diff_units.glyph_changes(MINI_FONT, moved)}
    assert changes == {"qsMay.loop.ex-y5": ("anchors",), "qsOy.sole.en-y5": ("anchors",)}
    fonts = diff_units.Fonts(MINI_FONT, moved)
    assert fonts.unlike() == []
    finder = diff_units.UnitFinder(fixtures.mini_spec(), fonts, tablediff.SETTLED_CONFIGS)
    finder.add_config(
        "default",
        (_settlement("default", "qsMay.loop", "changed"),),
        (),
        (),
        (("qsMay.loop.ex-y5", _codepoints(MAY + OY)),),
    )
    scanned = finder.scan(threads=1)
    assert scanned is not None
    (record,) = scanned.answers[0].quiet
    assert (record.rune, record.quiet_certificate) == ("qsMay", MAY + OY)
