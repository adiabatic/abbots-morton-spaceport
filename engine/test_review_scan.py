"""Tests for the Python side of the candidate scan (`engine/review/review_scan.py`), which the accept's sweep runs, at the boundary with the sweep binary (`ams-sweep review-scan`). The crate's own tests in `engine/sweep-rs/src/review_scan.rs`, whose module doc specifies the scan, cover what it shapes and keeps, the join rows and extra texts of a request among them, which only the corpus build's in-process scan fills; the corpus build through the scan is `engine/test_review_diff_units.py`'s.

Here: the answer's bytes at several widths of a request `review_scan.write_request` writes; the binary's refusals of a malformed request and of a usage mistake; the reader's reading of the binary's answer and its refusals of an answer the binary does not write; the scan's width (`review_corpus.scan_threads`); a lone surrogate refused before the binary runs; and the request's `unlike`, which is the glyphs that draw differently (`accept_sweep.unlike`) and not the glyph changes.

The request's configurations reach every reading of a quiet record, over the frozen mini bundle's font against a copy with one glyph wider and one redrawn.
"""

import copy
import json
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import fixtures
from engine.pipeline.labels import spec_alphabet
from engine.review import accept_sweep, review_corpus, review_scan
from engine.tools import memory_budget, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "engine" / "review" / "fixtures"
MINI_FONT = FIXTURES / "mini" / "Senior-Regular.otf"
PEA, TEA, DAY, MAY, OY, UTTER = "", "", "", "", "", ""
ALPHABET = tuple(spec_alphabet(fixtures.mini_spec()))


@pytest.fixture(scope="module")
def edited_font(tmp_path_factory) -> Path:
    """The mini bundle's font with `qsTea.full` 50 units wider, so a text holding it draws differently with every name alike, and `qsMay.loop.ex-y5` drawn as `qsTea.full`, so it draws unlike (`accept_sweep.unlike`)."""
    font = TTFont(str(MINI_FONT))
    advance, bearing = font["hmtx"].metrics["qsTea.full"]
    font["hmtx"].metrics["qsTea.full"] = (advance + 50, bearing)
    charstrings = font["CFF "].cff.topDictIndex[0].CharStrings
    charstrings["qsMay.loop.ex-y5"] = charstrings["qsTea.full"]
    path = tmp_path_factory.mktemp("review-scan") / "edited.otf"
    font.save(str(path))
    return path


# Three configurations as the accept's sweep asks for them: `default` changes ·May's rules and a label no rune spells, `ss04` changes no letter, and `ss05` changes ·Tea, whose quiet record the edited font fills.
CONFIGS = [
    review_scan.ScanConfig(
        "default",
        (),
        (
            review_scan.ScanLetter("qsMay", MAY, (PEA + MAY, DAY + UTTER)),
            review_scan.ScanLetter("qsNothing", None, ()),
        ),
    ),
    review_scan.ScanConfig("ss04", ("ss04",), ()),
    review_scan.ScanConfig(
        "ss05", ("ss05",), (review_scan.ScanLetter("qsTea", TEA, (PEA + TEA, TEA + PEA)),)
    ),
]


def _request(edited: Path) -> bytes:
    """The request over the edited pair, as the accept's sweep writes one."""
    return review_scan.write_request(
        (review_scan.glyph_order(MINI_FONT), review_scan.glyph_order(edited)),
        accept_sweep.unlike(MINI_FONT, edited),
        ALPHABET,
        2,
        CONFIGS,
    )


def _run(request: bytes, *arguments: str, before: Path = MINI_FONT, after: Path = MINI_FONT) -> bytes:
    sweep_binary.ensure_built()
    return sweep_binary.run(["review-scan", str(before), str(after), "-", *arguments], request)


def test_the_answer_bytes_do_not_depend_on_the_width(edited_font):
    """The binary writes the same answer, byte for byte, at one thread, two and five, and with no width named; the request names `qsMay.loop.ex-y5` as drawn unlike, and lists no extra text and no join row."""
    request = _request(edited_font)
    document = json.loads(request)
    assert document["unlike"] == ["qsMay.loop.ex-y5"]
    assert all(config["extra_texts"] == [] and config["joins"] == [] for config in document["configs"])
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
        "witness-twice",
        "feature",
        "glyph-count",
    ],
)
def test_a_malformed_request_is_refused(edited_font, mutate, message):
    """The binary refuses a request whose format, fields, lists, glyph names or features are not what `write_request` writes, a letter's witness given twice, and a font whose glyph count is not its order's length, exiting 1 with where it is wrong."""
    with pytest.raises(sweep_binary.SweepRunError, match="exited 1") as refused:
        _run(_mutated(_request(edited_font), mutate))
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
    """The binary's answer to the request over the edited pair, its third configuration's letter given two witnesses, each holding the wider `qsTea.full`, and the configurations it answers."""
    document = json.loads(_request(edited_font))
    document["configs"][2]["letters"][0]["witnesses"] = [TEA + TEA, PEA + TEA + PEA]
    configs = list(CONFIGS)
    letter = configs[2].letters[0]
    configs[2] = copy.replace(
        configs[2], letters=(copy.replace(letter, witnesses=(TEA + TEA, PEA + TEA + PEA)),)
    )
    return _run(json.dumps(document).encode(), after=edited_font), configs


def test_the_reader_reads_the_binarys_answer(answer_line):
    """The binary's own answer reads, a configuration for each the request names, in its order, every field of a quiet record filled somewhere, with ·Tea's first quiet witness under ss05 and no witness cell, since the two fonts substitute alike."""
    stdout, configs = answer_line
    answers = review_scan.read_answer(stdout, configs)
    assert [answer.config for answer in answers] == [config.config for config in configs]
    quiet = [record for answer in answers for record in answer.quiet]
    for field in ("quiet_certificate", "quiet", "certificate"):
        assert any(getattr(record, field) is not None for record in quiet), field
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
        (
            lambda document: document["configs"][0]["joins"].append({"text": None, "source": "candidate"}),
            "join texts for none of the join rows it was asked",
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
                [{"rune": "a", "old": "b", "new": "c", "text": ""}] * 2
            ),
            "a witness cell listed twice",
        ),
        (
            lambda document: document["configs"][2]["witness_quiet"][0].update(rune="qsPea"),
            "malformed quiet witness",
        ),
        (
            lambda document: document["configs"][2]["witness_quiet"][0].update(text=""),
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
    """`read_answer` refuses an answer whose format, configurations, counts, fields, substitutions, quiet records, join texts or witness finds are not what `review_scan.rs` writes for the request, naming what it found: a request that lists no join row is answered with no join text."""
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
    worker = review_corpus.REVIEW_SCAN_WORKER_BYTES
    floor = memory_budget.RESERVE_FLOOR_BYTES
    assert review_corpus.scan_threads(total_bytes=64_000_000_000) == 8
    three_and_a_half = floor + 3 * worker + worker // 2
    assert memory_budget.os_reserve_bytes(total_bytes=three_and_a_half) == floor
    assert review_corpus.scan_threads(total_bytes=three_and_a_half) == 3
    assert review_corpus.scan_threads(total_bytes=floor) == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "40")
    assert review_corpus.scan_threads() == 40
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "0")
    assert review_corpus.scan_threads() == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(RuntimeError, match="AMS_REVIEW_SCAN_THREADS"):
        review_corpus.scan_threads()


@pytest.mark.parametrize("place", ["certificate", "witness"])
def test_a_text_holding_a_lone_surrogate_is_refused_before_the_binary_runs(place):
    """JSON carries no lone surrogate, so `write_request` refuses a text holding one, wherever the configuration holds it, naming the configuration and the text's code points."""
    text = "\ud800"
    letter = review_scan.ScanLetter(
        "qsTea",
        TEA,
        (text,) if place == "certificate" else (),
        (text,) if place == "witness" else (),
    )
    config = review_scan.ScanConfig("ss05", ("ss05",), (letter,))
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
    """The request's `unlike` is the glyphs whose outline or origin differs (`accept_sweep.unlike`), not the glyph changes, which count a moved anchor too. With ·May's exit at y5 and ·Oy's entry at y5 both raised by 50 units, the two glyphs move only in their anchors, yet ·May·Oy places them as before, so the scan takes it as ·May's quiet certificate."""
    font = TTFont(str(MINI_FONT))
    assert _move_anchors(font, {("qsMay.loop.ex-y5", "exit"): 50, ("qsOy.sole.en-y5", "entry"): 50}) == 2
    moved = tmp_path / "anchors.otf"
    font.save(str(moved))
    assert accept_sweep.unlike(MINI_FONT, moved) == []
    config = review_scan.ScanConfig("default", (), (review_scan.ScanLetter("qsMay", MAY, (MAY + OY,)),))
    scanned = review_scan.scan(MINI_FONT, moved, [config], unlike=(), alphabet=ALPHABET, context=2, threads=1)
    (record,) = scanned.answers[0].quiet
    assert (record.rune, record.quiet_certificate) == ("qsMay", MAY + OY)
