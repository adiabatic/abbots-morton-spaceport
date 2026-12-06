"""Tests for the review corpus's candidate scan in the sweep crate (`ams-sweep review-scan`, which `engine/sweep-rs/src/review_scan.rs` specifies) against the Python scan it ports, `diff_units.UnitFinder.add_config`, through the parity harness (`engine/tools/review_scan_parity.py`): every table `add_config` fills, and the units folded from them, are the same when the crate scans, at more than one width.

The diffs are of two kinds. Synthetic diffs over the pipeline's mini spec (`SYNTHETIC`) reach every source a join row's text can come from and every reading of a quiet record, in three pairs of fonts: the frozen mini bundle's font against a copy with one glyph wider and one redrawn, which reaches the quiet records; the frozen `before` font against the mini bundle's, whose glyph names differ nearly everywhere, which reaches the substitutions; and the mini bundle's against itself. A mini build's diff (`fixtures.mini_spec` with and without ·Tea's x-height extension, as `engine/test_review_diff_units.py` builds it) is a real table diff. The real corpus is `review_scan_parity`'s command to run, since no engine test reads a live artifact.

Also here: the answer's bytes at several widths, the binary's refusals of a malformed request and of a font that does not match its glyph order, the decoder's refusals of an answer the binary does not write, and the scan's width (`sweep_exec.review_scan_threads`).
"""

import copy
import dataclasses
import json
import re
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import compile_font, emit_gpos, emit_gsub, fixtures, run_build
from engine.pipeline.labels import spec_alphabet
from engine.review import build, diff_units, snapshot, tablediff
from engine.review.tablediff import (
    JoinDiffEntry,
    JoinKey,
    JoinValue,
    SettlementDiffEntry,
    SettlementKey,
    SettlementValue,
)
from engine.tools import memory_budget, review_scan_parity, sweep_exec
from engine.tools.review_scan_parity import ConfigInput

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "engine" / "review" / "fixtures"
MINI_FONT = FIXTURES / "mini" / "Senior-Regular.otf"
BEFORE_FONT = FIXTURES / "ink" / "before.otf"
WIDTHS = (1, 3)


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


# Three configurations over the mini spec. `default` changes ·May's rules, a label no rune spells and ·Oy's provenance alone, with an extra text and four join rows: one its candidates hold, one an extended text holds (the left cell's prefix is a certificate), one only the before font's table holds, and one no text holds. `ss04` changes nothing but ·Oy's provenance, so its rows are found by the kerning inventory or the bounded search. `ss05` changes ·Tea, whose quiet record the edited font fills.
SYNTHETIC = (
    ConfigInput(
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
        (("qsMay.loop", _codepoints("")), ("qsMay.half", ())),
        (
            ("qsMay.loop.ex-y5", _codepoints("")),
            ("qsOy.sole", _codepoints("")),
            ("qsOy.sole", _codepoints("")),
        ),
        ("" * 5, ""),
    ),
    ConfigInput(
        "ss04",
        (_settlement("ss04", "qsOy", "provenance-only"),),
        (
            _join("ss04", "qsPea.half.ex-y6", "qsPea.full.en-y6", old=False),
            _join("ss04", "qsPea.full", "qsTea.full"),
        ),
    ),
    ConfigInput(
        "ss05",
        (_settlement("ss05", "qsTea.full", "changed"), _settlement("ss05", "qsTea.half", "removed")),
        (),
        (("qsTea.full", _codepoints("")),),
        (("qsTea.full", _codepoints("")),),
    ),
)
INVENTORY = {"ss04": [("", ("qsPea.half.ex-y6", "qsPea.full.en-y6"))]}


def _pair(name: str, edited: Path) -> tuple[Path, Path]:
    return {
        "edited": (MINI_FONT, edited),
        "renamed": (BEFORE_FONT, MINI_FONT),
        "same": (MINI_FONT, MINI_FONT),
    }[name]


@pytest.fixture(scope="module")
def synthetic(edited_font) -> dict[str, review_scan_parity.Comparison]:
    """The synthetic diffs compared in each pair of fonts, at `WIDTHS`."""
    return {
        name: review_scan_parity.compare(
            fixtures.mini_spec(),
            diff_units.Fonts(*_pair(name, edited_font)),
            SYNTHETIC,
            inventory=INVENTORY,
            widths=WIDTHS,
        )
        for name in ("edited", "renamed", "same")
    }


@pytest.mark.parametrize("pair", ["edited", "renamed", "same"])
def test_the_crate_scan_fills_what_add_config_fills_over_synthetic_diffs(synthetic, pair):
    """Every table `add_config` fills, in its insertion order, and every unit folded from them, is the same when the crate scans the synthetic diffs, at each width; and the answers of the widths are equal."""
    assert synthetic[pair].differences == []
    assert set(synthetic[pair].scanned) == set(WIDTHS)


def test_the_synthetic_diffs_reach_every_source_and_every_quiet_reading(synthetic):
    """The synthetic diffs reach every source a join row's text comes from, a row no text holds, and every field of a quiet record, in the edited pair; and in the renamed pair, substitutions with left glyphs on both sides. So the equality above covers each path of the scan."""
    answers = synthetic["edited"].scanned[1].answers
    rows = [row for answer in answers for row in answer.joins]
    assert {row.source for row in rows} == set(sweep_exec.REVIEW_SCAN_SOURCES)
    assert any(row.text is None for row in rows)
    quiet = [record for answer in answers for record in answer.quiet]
    for field in ("unattributed", "quiet_certificate", "quiet", "certificate"):
        assert any(getattr(record, field) is not None for record in quiet), field
    assert any(
        all(getattr(record, field) is None for field in ("unattributed", "quiet", "certificate"))
        for record in quiet
    )
    renamed = synthetic["renamed"].scanned[1].answers
    cells = [cell for answer in renamed for cell in answer.substitutions]
    assert cells and any(len(cell.texts) > 1 for cell in cells)
    assert any(diff_units.EDGE not in left for cell in cells for left in cell.lefts)


def _without_tea_extension(spec):
    tea = spec.runes["qsTea"]
    return dataclasses.replace(
        spec,
        runes={
            **spec.runes,
            "qsTea": dataclasses.replace(tea, policy=dataclasses.replace(tea.policy, extend=())),
        },
    )


def _mini_build(spec, out: Path, inputs: str) -> Path:
    """Build `spec`'s tables and windows heads into `out` and compile its font there, as `engine/test_review_diff_units.py` does."""
    out.mkdir(parents=True, exist_ok=True)
    tables, _digests = run_build.build_tables(spec, out, inputs=inputs)
    cell_glyphs = run_build.mint_cell_glyphs(spec, tables)
    bare, copies, ss10_copies = run_build.mint_raw_glyphs(spec)
    curs = {**cell_glyphs, **bare, **copies}
    plan = emit_gsub.emit_gsub(spec, tables, glyphs={**cell_glyphs, **bare}, ss10_copies=ss10_copies)
    compile_font.build_font(
        {**curs, **run_build.namer_dot_glyphs()},
        plan.fea_text + "\n" + emit_gpos.emit_gpos(curs, spec=spec),
        out / "Senior-Regular.otf",
    )
    (out / "kern.tsv").write_text("# kern table\n", encoding="utf-8")
    return out


def test_the_crate_scan_fills_what_add_config_fills_over_a_mini_build_diff(tmp_path):
    """The mini build without ·Tea's x-height extension against a snapshot of the one with it, every configuration `build.config_diffs` yields, with an extra text under `default`: the crate's finder holds what `add_config` fills and folds the same units, at each width."""
    accepted = _mini_build(fixtures.mini_spec(), tmp_path / "accepted", "fp-accepted")
    edited_spec = _without_tea_extension(fixtures.mini_spec())
    edited = _mini_build(edited_spec, tmp_path / "edited", "fp-edited")
    taken = snapshot.take(accepted, tmp_path / "home", spec=fixtures.mini_spec())
    extra = {"default": ("", "")}
    inputs = [
        ConfigInput(
            diff.config,
            diff.settlement,
            diff.joins,
            diff.old_certificates,
            diff.new_certificates,
            extra.get(diff.config, ()),
        )
        for diff in build.config_diffs(taken, edited, lambda: edited_spec)
    ]
    assert len(inputs) > 1 and any(item.joins for item in inputs)
    comparison = review_scan_parity.compare(
        edited_spec,
        diff_units.Fonts(taken.font, edited / "Senior-Regular.otf"),
        inputs,
        widths=WIDTHS,
    )
    assert comparison.differences == []
    assert any(answer.substitutions for answer in comparison.scanned[1].answers)


def _request(edited: Path) -> bytes:
    """The request `ScannedUnitFinder` makes of the synthetic diffs over the edited pair."""
    fonts = diff_units.Fonts(MINI_FONT, edited)
    finder = review_scan_parity.ScannedUnitFinder(
        fixtures.mini_spec(), fonts, tablediff.SETTLED_CONFIGS, INVENTORY
    )
    _prepared, configs = finder.prepare_configs(SYNTHETIC)
    orders = tuple(TTFont(str(path), lazy=True).getGlyphOrder() for path in fonts.paths)
    return sweep_exec.review_scan_request(
        (orders[0], orders[1]),
        review_scan_parity.unlike_glyphs(fonts),
        finder.alphabet,
        finder.context,
        configs,
    )


def _run(request: bytes, *arguments: str, before: Path = MINI_FONT, after: Path = MINI_FONT) -> bytes:
    sweep_exec.ensure_built()
    return sweep_exec.run(["review-scan", str(before), str(after), "-", *arguments], request)


def test_the_answer_bytes_do_not_depend_on_the_width(edited_font):
    """The binary writes the same answer, byte for byte, at one thread, two and five, and with no width named; the request names `qsMay.loop.ex-y5` as drawn unlike."""
    request = _request(edited_font)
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
        (lambda document: document.update(format="ams-review-scan-request/0"), "format marker is"),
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
        "feature",
        "glyph-count",
    ],
)
def test_a_malformed_request_is_refused(edited_font, mutate, message):
    """The binary refuses a request whose format, fields, lists, glyph names, rows or features are not what `review_scan_request` writes, an inventory text for a row only the old table holds, an empty extra text, and a font whose glyph count is not its order's length, exiting 1 with where it is wrong."""
    with pytest.raises(sweep_exec.SweepRunError, match="exited 1") as refused:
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
    sweep_exec.ensure_built()
    with pytest.raises(sweep_exec.SweepRunError, match="exited 2"):
        sweep_exec.run(arguments, b"")


@pytest.fixture(scope="module")
def answer_line(edited_font) -> tuple[bytes, list[sweep_exec.ScanConfig]]:
    """The binary's answer to the synthetic request over the edited pair, and the configurations it answers."""
    fonts = diff_units.Fonts(MINI_FONT, edited_font)
    finder = review_scan_parity.ScannedUnitFinder(
        fixtures.mini_spec(), fonts, tablediff.SETTLED_CONFIGS, INVENTORY
    )
    _prepared, configs = finder.prepare_configs(SYNTHETIC)
    return _run(_request(edited_font), after=edited_font), configs


def test_the_decoder_reads_the_binarys_answer(answer_line):
    """The binary's own answer reads, a configuration for each the request names, in its order."""
    stdout, configs = answer_line
    answers = sweep_exec.decode_review_scan(stdout, configs)
    assert [answer.config for answer in answers] == [config.config for config in configs]


def _first_with(document: dict, key: str) -> dict:
    return next(answer for answer in document["configs"] if answer[key])


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda document: document.update(format="other"), "not an ams-review-scan-answer/1 document"),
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
    ],
)
def test_the_decoder_refuses_an_answer_the_binary_does_not_write(answer_line, mutate, message):
    """`decode_review_scan` refuses an answer whose format, configurations, counts, fields, substitutions, quiet records or join texts are not what `review_scan.rs` writes for the request, naming what it found."""
    stdout, configs = answer_line
    document = json.loads(stdout)
    mutate(document)
    with pytest.raises(sweep_exec.SweepRunError) as refused:
        sweep_exec.decode_review_scan((json.dumps(document) + "\n").encode(), configs)
    assert message in str(refused.value)


def test_the_decoder_refuses_anything_but_one_line_of_json(answer_line):
    """Two answers, an answer without its newline, a list and a broken object are each refused."""
    stdout, configs = answer_line
    for wrong in (stdout + stdout, stdout[:-1], b"[]\n", b"{\n"):
        with pytest.raises(sweep_exec.SweepRunError):
            sweep_exec.decode_review_scan(wrong, configs)


def test_the_width_is_the_cores_the_memory_allows_or_the_stated_one(monkeypatch):
    """Unstated, the width is as many workers as the memory left after the reserve books at `REVIEW_SCAN_WORKER_BYTES`, capped at the cores; stated, it is the stated count floored at one, and a value that is not a count raises."""
    monkeypatch.delenv("AMS_REVIEW_SCAN_THREADS", raising=False)
    monkeypatch.setattr(memory_budget, "usable_cores", lambda: 8)
    worker = sweep_exec.REVIEW_SCAN_WORKER_BYTES
    floor = memory_budget.RESERVE_FLOOR_BYTES
    assert sweep_exec.review_scan_threads(total_bytes=64_000_000_000) == 8
    three_and_a_half = floor + 3 * worker + worker // 2
    assert memory_budget.os_reserve_bytes(total_bytes=three_and_a_half) == floor
    assert sweep_exec.review_scan_threads(total_bytes=three_and_a_half) == 3
    assert sweep_exec.review_scan_threads(total_bytes=floor) == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "40")
    assert sweep_exec.review_scan_threads() == 40
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "0")
    assert sweep_exec.review_scan_threads() == 1
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(RuntimeError, match="AMS_REVIEW_SCAN_THREADS"):
        sweep_exec.review_scan_threads()


@pytest.mark.parametrize("place", ["certificate", "extra text", "inventory"])
def test_a_text_holding_a_lone_surrogate_is_refused_before_the_binary_runs(place):
    """JSON carries no lone surrogate, so `review_scan_request` refuses a text holding one, wherever the configuration holds it, naming the configuration and the text's code points."""
    text = "\ud800\ue650"
    letter = sweep_exec.ScanLetter("qsTea", "\ue652", (text,) if place == "certificate" else ())
    row = sweep_exec.ScanJoin("a", "b", False, True, None, None, text if place == "inventory" else None)
    config = sweep_exec.ScanConfig(
        "ss05", ("ss05",), (letter,), (text,) if place == "extra text" else (), (row,)
    )
    with pytest.raises(ValueError, match="ss05: the text D800 E650 holds a lone surrogate"):
        sweep_exec.review_scan_request((["a"], ["a"]), (), "\ue650", 0, [config])


def test_two_join_groups_that_try_one_text_count_it_once():
    """Two added rows in different spelling groups (·Pea·Tea and ·Tea·Oy) whose pairs no font draws both try the kerning inventory's one text; `add_config` shapes it once and counts it once, and so does the crate, whose groups shape it apiece."""
    text = "\ue650\ue652\ue679"
    inputs = [
        ConfigInput(
            "ss04",
            (),
            (
                _join("ss04", "qsPea.full", "qsTea.never", old=False),
                _join("ss04", "qsTea.never", "qsOy.never", old=False),
            ),
        )
    ]
    inventory = {"ss04": [(text, ("qsPea.full", "qsTea.never", "qsOy.never"))]}
    comparison = review_scan_parity.compare(
        fixtures.mini_spec(),
        diff_units.Fonts(MINI_FONT, MINI_FONT),
        inputs,
        inventory=inventory,
        widths=WIDTHS,
    )
    assert comparison.differences == []
    assert all(row.text is None for row in comparison.scanned[1].answers[0].joins)


def _chunk_texts() -> int:
    """`review_scan.rs`'s `CHUNK_TEXTS`, how many candidates make one item of the main scan."""
    source = (REPO_ROOT / "engine" / "sweep-rs" / "src" / "review_scan.rs").read_text(encoding="utf-8")
    found = re.search(r"pub const CHUNK_TEXTS: usize = ([0-9_]+);", source)
    assert found is not None
    return int(found.group(1).replace("_", ""))


def test_the_crate_scan_fills_what_add_config_fills_over_several_items_a_configuration(edited_font):
    """With three letters of context over the mini alphabet, one letter's candidates run to more than two of the main scan's items, so the items' reductions are merged; under HarfBuzz, in the edited pair, the crate's finder still holds what `add_config` fills, at each width."""
    spec = fixtures.mini_spec()
    candidates = set(diff_units.sweep_texts(spec_alphabet(spec), "\ue652", 3))
    assert len(candidates) > 2 * _chunk_texts()
    inputs = [
        ConfigInput(
            "ss05",
            (_settlement("ss05", "qsTea.full", "changed"),),
            (
                _join("ss05", "qsDay_qsUtter.full.ex-y5", "qsTea.half.en-y5", old=False),
                _join("ss05", "qsPea.full", "qsTea.full"),
            ),
            (("qsTea.full", _codepoints("\ue652\ue650")),),
        )
    ]
    comparison = review_scan_parity.compare(
        spec, diff_units.Fonts(MINI_FONT, edited_font), inputs, context=3, widths=(1, 4)
    )
    assert comparison.differences == []
    assert comparison.scanned[1].answers[0].texts > len(candidates)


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
    """`unlike` is the glyphs whose outline or origin differs (`Fonts.drawn_alike`), not the glyph changes, which count a moved anchor too. With ·May's exit at y5 and ·Oy's entry at y5 both raised by 50 units, the two glyphs are glyph changes in their anchors, yet ·May·Oy places them as before, so it is ·May's quiet certificate, in the crate's finder as in `add_config`'s."""
    font = TTFont(str(MINI_FONT))
    assert _move_anchors(font, {("qsMay.loop.ex-y5", "exit"): 50, ("qsOy.sole.en-y5", "entry"): 50}) == 2
    moved = tmp_path / "anchors.otf"
    font.save(str(moved))
    changes = {change.name: change.differs for change in diff_units.glyph_changes(MINI_FONT, moved)}
    assert changes == {"qsMay.loop.ex-y5": ("anchors",), "qsOy.sole.en-y5": ("anchors",)}
    fonts = diff_units.Fonts(MINI_FONT, moved)
    assert review_scan_parity.unlike_glyphs(fonts) == []
    inputs = [
        ConfigInput(
            "default",
            (_settlement("default", "qsMay.loop", "changed"),),
            (),
            (),
            (("qsMay.loop.ex-y5", _codepoints("\ue665\ue679")),),
        )
    ]
    comparison = review_scan_parity.compare(fixtures.mini_spec(), fonts, inputs, widths=WIDTHS)
    assert comparison.differences == []
    (record,) = comparison.scanned[1].answers[0].quiet
    assert (record.rune, record.quiet_certificate) == ("qsMay", "\ue665\ue679")
