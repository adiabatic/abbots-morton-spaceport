"""Tests for the accept's sweep (`engine/review/accept_sweep.py`), its window diff (`engine/review/window_diff.py`), its record (`engine/review/sweep_record.py`) and what the corpus build, the readiness check, the cycle's corpus skip and the accept do with it: the corpus build's context as a parameter, which leaves its units as they were; the window diff's refinement of deep slots, its witnesses and what it finds between two builds; the plan's request and the scan's finds, where a change shows only in a witness longer than the corpus build's sweep reaches; the merge's rules and order; the record's key and its unwitnessed changes; the build taking the record's texts as candidates and making units of them; the `accept_sweep` fingerprint component; the accept's flow around the sweep; and the window diffs' width.

The fonts and tables are real builds of the pipeline's mini fixture spec, as `engine/test_review_diff_units.py` builds them: the edit removes ·Tea's x-height entry extension, so ·Day+Utter ~x~ ·Tea loses a pixel. Its cell change shows in `·Day·Utter·Tea`, two letters of context from ·Tea, so the tests run the corpus build's sweep at a context of 0 or 1 to stand for a change only a longer context shows, and the window diff finds that text as the change's cheapest witness. A certificate of ·Tea's rules shows the change too, so the tests that need a change no corpus-build candidate shows scan without the certificates. The window diffs run in this process, and the scan in the sweep binary.
"""

import dataclasses
import datetime
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from engine.pipeline import fingerprint, fixtures, kernel_io, run_build
from engine.review import (
    accept,
    accept_sweep,
    build,
    review_scan,
    snapshot,
    status,
    sweep_record,
    table_diff,
    window_diff,
)
from engine.review.verdict_store import AUTOSAVE_NAME
from engine.test_review_diff_units import _mini_build, _without_tea_extension
from engine.tools import memory_budget

SPEC = fixtures.mini_spec()
EDITED_SPEC = _without_tea_extension(fixtures.mini_spec())
TEA = ""
JUNCTION_TEXT = ""
CHANGE = "settlement qsTea: qsTea.half.en-y5.en-ext-1 -> qsTea.half.en-y5"
CHANGED = ("default", "ss04", "ss05", "ss07")
STAMP = "2026-11-26T09:00:00Z"


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("accept-sweep")
    accepted = _mini_build(SPEC, root / "accepted", "fp-accepted")
    edited = _mini_build(EDITED_SPEC, root / "edited", "fp-edited")
    home = root / "home"
    taken = snapshot.take(accepted, home, spec=SPEC)
    return accepted, edited, taken, home


def _shards(out: Path, manifest: dict) -> dict[str, bytes]:
    return {part: (out / part).read_bytes() for meta in manifest["classes"] for part in meta["shards"]}


def _units(out: Path, manifest: dict) -> list[dict]:
    return [unit for part in _shards(out, manifest) for unit in json.loads((out / part).read_text())]


def _stripped(work: accept_sweep.Plan) -> accept_sweep.Plan:
    """The plan with no certificate in its request, so the change stands for one no corpus-build candidate shows."""
    return dataclasses.replace(
        work,
        configs=[
            dataclasses.replace(
                config,
                letters=tuple(dataclasses.replace(letter, certificates=()) for letter in config.letters),
            )
            for config in work.configs
        ],
    )


def _without_certificates(work: accept_sweep.Plan) -> review_scan.ReviewScan:
    """Run the plan's scan with no certificates (`_stripped`)."""
    return accept_sweep.run_scan(_stripped(work))


def _diffs_in_process(accepted, tables, configs):
    """Run the window diffs here, as the pool would."""
    return {config: window_diff.diff_config(accepted.windows, Path(tables), config) for config in configs}


# --- the context parameter ------------------------------------------------------------


def test_the_corpus_build_at_its_own_context_with_no_record_is_the_build_it_was(builds, tmp_path):
    """The context is a parameter, and the corpus build's default is `SWEEP_CONTEXT`: a build that names it, beside a record for other inputs, writes the corpus a build that names neither writes, byte for byte, with the fixed `accept_sweep` component."""
    _accepted, edited, taken, _home = builds
    plain = build.build_table_diff(tmp_path / "plain", taken.directory, edited, spec=EDITED_SPEC)
    stray = tmp_path / "stray.json"
    sweep_record.write(
        stray,
        sweep_record.SweepKey(
            "0" * 64, "fp-edited", "0" * 64, sweep_record.SWEEP_CONTEXT, sweep_record.METHOD
        ),
        ran_at=STAMP,
        cost={},
        configs=("default",),
        finds={"default": [(JUNCTION_TEXT, CHANGE)]},
    )
    named = build.build_table_diff(
        tmp_path / "named",
        taken.directory,
        edited,
        spec=EDITED_SPEC,
        context=sweep_record.SWEEP_CONTEXT,
        sweep_path=stray,
    )
    assert named == plain and plain["inputs_fingerprint"]["accept_sweep"] == sweep_record.NO_FINDS
    assert _shards(tmp_path / "named", named) == _shards(tmp_path / "plain", plain)


def test_the_changed_letters_are_the_ones_the_corpus_build_finds_units_for(builds, tmp_path):
    """The letters `changed_letters` reads off each configuration's row diff are the ones the corpus build finds units for: ·Tea under every configuration whose ·Tea is half at the x-height, where the corpus holds its cell change, and under ss03 only in its provenance."""
    _accepted, edited, taken, _home = builds
    diffs = list(table_diff.config_diffs(taken, edited, lambda: EDITED_SPEC))
    assert [diff.config for diff in diffs] == ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"]
    letters = {diff.config: accept_sweep.changed_letters(diff.settlement) for diff in diffs}
    assert {config: sorted(changed) for config, (changed, _prov) in letters.items() if changed} == {
        config: ["qsTea"] for config in CHANGED
    }
    assert letters["ss03"] == ({}, {"qsTea"})
    manifest = build.build_table_diff(tmp_path / "out", taken.directory, edited, spec=EDITED_SPEC)
    cells = [unit for unit in _units(tmp_path / "out", manifest) if "settlement qsTea:" in unit["row_key"]]
    assert [unit["configs"] for unit in cells] == [list(CHANGED)]


def test_a_configuration_turns_on_its_features():
    assert accept_sweep.features_for("default") == {}
    assert accept_sweep.features_for("ss03") == {"ss03": True}
    assert accept_sweep.features_for("ss02+ss03+ss05") == {"ss02": True, "ss03": True, "ss05": True}


def test_the_scan_letters_spell_their_runes_and_hold_their_certificates_shortest_first():
    """A letter is its rune, the text it spells, a ligature's being its components' (`spelling`), or None for a label no rune spells, and its rules' certificates in either table, shortest first, a rule with no certificate left out; the letters keep the order they are asked for."""
    pea, may, day, utter = "\ue650", "\ue665", "\ue653", "\ue67a"
    assert accept_sweep.spelling(SPEC, "qsTea.noentry") == (0xE652,)
    assert accept_sweep.spelling(SPEC, "qsDay_qsUtter") == (0xE653, 0xE67A)
    assert accept_sweep.spelling(SPEC, "qsNowhere") is None
    letters = accept_sweep.scan_letters(
        SPEC,
        ["qsMay", "qsNowhere"],
        [("qsMay.loop", tuple(map(ord, pea + may))), ("qsMay.half", ())],
        [("qsMay.loop.ex-y5", tuple(map(ord, day + utter))), ("qsOy.sole", (0xE679,))],
    )
    assert letters == (
        review_scan.ScanLetter("qsMay", may, (pea + may, day + utter)),
        review_scan.ScanLetter("qsNowhere", None, ()),
    )


def test_the_scan_letters_are_the_ones_the_corpus_builds_finder_scans():
    """The letters the accept's sweep scans for a changed configuration (`changed_letters`, then `scan_letters`) are the ones the corpus build's finder queues for it (`Finder::add_config` in `engine/sweep-rs/src/review_units.rs`), which `sweep_record.METHOD` rests on. Both sides are held to the files `engine/sweep-rs/tests/fixtures/make_review_units.py` writes: here, the letters this side reads off its table-diff answer line, decoded as `table_diff.config_diffs` decodes one, over the mini spec, are its `letters.json`, its spec dump is the mini spec's, and every file is what the writer writes now; the crate's test holds the finder to the same `letters.json` over the same line and dump."""
    path = Path(__file__).resolve().parent / "sweep-rs" / "tests" / "fixtures" / "make_review_units.py"
    loader = importlib.util.spec_from_file_location("make_review_units", path)
    assert loader is not None and loader.loader is not None
    writer = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(writer)
    directory = path.parent / "review-units"
    written = writer.files()
    assert sorted(entry.name for entry in directory.iterdir()) == sorted(written)
    for name, data in written.items():
        assert (directory / name).read_bytes() == data, f"{name} is not what {path.name} writes"
    record = table_diff._config_line(table_diff._json_line((directory / "changed-config.json").read_bytes()))
    diff = table_diff._config_diff(record["config"], record, held=True)
    changed, _provenance = accept_sweep.changed_letters(diff.settlement)
    letters = accept_sweep.scan_letters(SPEC, changed, diff.old_certificates, diff.new_certificates)
    assert [
        {
            "rune": letter.rune,
            "spelling": None if letter.word is None else [ord(point) for point in letter.word],
            "certificates": [[ord(point) for point in text] for text in letter.certificates],
        }
        for letter in letters
    ] == json.loads((directory / "letters.json").read_text(encoding="utf-8"))
    assert (directory / "spec.json").read_bytes() == kernel_io.spec_bytes(SPEC)


# --- the window diff -----------------------------------------------------------------


def _rows(*rows: tuple[str, str, str]) -> dict[tuple[bytes, bytes], bytes]:
    return {(right3.encode(), right4.encode()): outcome.encode() for right3, right4, outcome in rows}


def test_a_group_is_compared_at_the_tokens_either_side_splits_by():
    """A group one side leaves unsplit (`#NA`) and the other splits by a class and a token compares at each concrete token either side names and at a token neither names: here the class member `a` and the token `c` moved, `b` did not, and a token neither names takes both sides' `#NA` rows."""
    tokens = window_diff.Tokens({b"#Cab": frozenset({b"a", b"b"})})
    old = _rows(("#NA", "#NA", "x"))
    new = _rows(("#Cab", "#NA", "y"), ("c", "#NA", "z"), ("#NA", "#NA", "x"))
    assert window_diff.compare_group(old, new, tokens) == [
        (b"a", window_diff.ANY, b"x", b"y"),
        (b"b", window_diff.ANY, b"x", b"y"),
        (b"c", window_diff.ANY, b"x", b"z"),
    ]
    split = _rows(("a", "#EDGE", "x"), ("a", "#NA", "w"), ("#NA", "#NA", "v"))
    unsplit = _rows(("a", "#NA", "w"), ("#NA", "#NA", "v"))
    assert window_diff.compare_group(unsplit, split, tokens) == [(b"a", b"#EDGE", b"w", b"x")]
    assert window_diff.compare_group(split, split, tokens) == []
    with pytest.raises(ValueError, match="neither head defines"):
        window_diff.compare_group(_rows(("#Cgone", "#NA", "x")), old, tokens)


def test_a_witness_is_the_cheapest_path_to_its_window_s_left_cell_and_next_token():
    """(left, input, right1) -> outcome edges make the states: `B` settles to `B.x` before `C` only after `A`, which a boundary may precede, so the witness of a `C` window after `B.x` is `A B C` and its rights; one after the edge or a boundary is the window alone."""
    witnesses = window_diff.Witnesses()
    witnesses.add(b"#EDGE", b"A", b"B", [b"A.x"])
    witnesses.add(b"space", b"A", b"B", [b"A.x"])
    witnesses.add(b"A.x", b"B", b"C", [b"B.x"])
    witnesses.add(b"#EDGE", b"B", b"C", [b"B.y"])
    tokens = window_diff.Tokens({})
    witnesses.solve(tokens)
    assert witnesses.prefix(b"B.x", b"C") == (2, [b"A", b"B"])
    assert witnesses.prefix(b"B.y", b"C") == (1, [b"B"])
    assert witnesses.prefix(b"B.x", b"D") is None
    assert witnesses.prefix(b"space", b"C") == (1, [b"space"])
    window = (b"C", b"B.x", b"D", b"#EDGE", window_diff.ANY, window_diff.ANY)
    assert window_diff._witness(witnesses, tokens, window) == (4, ("A", "B", "C", "D"))


def test_the_window_diff_finds_the_change_and_witnesses_it_with_the_text_that_shows_it(builds):
    """Between the accepted and the edited mini builds the diff finds ·Tea's one cell change under the configurations its rules changed in, and its cheapest witness spells `·Day·Utter·Tea`; between a build and itself it finds nothing."""
    accepted, edited, taken, _home = builds
    for config in CHANGED:
        found = window_diff.diff_config(taken.windows, edited, config)
        assert [(cell.input, cell.old, cell.new) for cell in found.cells] == [
            ("qsTea", "qsTea.half.en-y5.en-ext-1", "qsTea.half.en-y5")
        ]
        (cell,) = found.cells
        assert cell.windows == found.windows > 0 and found.differing > 0
        assert 1 <= len(cell.witnesses) <= window_diff.WITNESS_WINDOWS
        assert window_diff.spell(EDITED_SPEC, cell.witnesses[0]) == JUNCTION_TEXT
    same = window_diff.diff_config(taken.windows, accepted, "default")
    assert same.cells == () and same.differing == 0 and same.one_sided == 0


def test_a_witness_spells_boundaries_ligatures_and_locked_inputs():
    assert window_diff.spell(
        SPEC, ("uni200C", "qsTea.noentry", "qsDay_qsUtter", "space", "periodcentered")
    ) == ("\u200c\ue652\ue653\ue67a \u00b7")
    assert window_diff.spell(SPEC, ("qsNowhere",)) is None


# --- the scan -----------------------------------------------------------------------


def _plan(builds, ordinary_context: int) -> accept_sweep.Plan:
    _accepted, edited, taken, _home = builds
    return accept_sweep.plan(
        taken, edited, spec=EDITED_SPEC, ordinary_context=ordinary_context, diff=_diffs_in_process
    )


CELL = ("qsTea", "qsTea.half.en-y5.en-ext-1", "qsTea.half.en-y5")


def test_a_change_only_a_witness_shows_is_found_with_its_shortest_witness(builds):
    """·Tea's cell change shows only after ·Day+Utter, two letters to its left, so at a corpus-build context of 0 or 1, scanned without the certificates, it is found in the witness `·Day·Utter·Tea` under every configuration whose rules changed. At a context of 2 the corpus build's own sweep makes that text, so it is no witness, the candidates show the change, and nothing is found."""
    for ordinary in (0, 1):
        work = _stripped(_plan(builds, ordinary))
        assert all(JUNCTION_TEXT in letter.witnesses for config in work.configs for letter in config.letters)
        scanned = accept_sweep.run_scan(work)
        assert all(answer.substitutions == () for answer in scanned.answers)
        assert accept_sweep.merge_finds(scanned.answers) == {
            config: [accept_sweep.SweepFind(JUNCTION_TEXT, CHANGE)] for config in CHANGED
        }
    work = _stripped(_plan(builds, 2))
    assert all(JUNCTION_TEXT not in letter.witnesses for config in work.configs for letter in config.letters)
    scanned = accept_sweep.run_scan(work)
    assert all(
        CELL in {(cell.rune, cell.old, cell.new) for cell in answer.substitutions}
        for answer in scanned.answers
    )
    assert accept_sweep.merge_finds(scanned.answers) == {config: [] for config in CHANGED}


def test_a_certificate_that_shows_the_change_makes_it_no_find(builds):
    """The corpus build shapes the letter's certificates too, so a change one of them shows is shown already, however long the certificate and however short the context."""
    scanned = accept_sweep.run_scan(_plan(builds, 0))
    assert all(
        CELL in {(cell.rune, cell.old, cell.new) for cell in answer.substitutions}
        for answer in scanned.answers
    )
    assert accept_sweep.merge_finds(scanned.answers) == {config: [] for config in CHANGED}


def test_the_plan_diffs_each_changed_configuration_and_carries_its_letters_witnesses(builds):
    """The plan's request is the corpus build's letters under each configuration whose rules changed, ·Tea with its certificates, carrying the witnesses the window diff made for its cell change, shortest first, beyond what the corpus build's sweep makes."""
    _accepted, edited, taken, _home = builds
    planned = _plan(builds, 0)
    assert list(planned.diffs) == list(CHANGED)
    assert [
        (config.config, [(letter.rune, letter.word) for letter in config.letters])
        for config in planned.configs
    ] == [(config, [("qsTea", TEA)]) for config in CHANGED]
    assert all(
        letter.certificates and letter.witnesses[0] == JUNCTION_TEXT
        for config in planned.configs
        for letter in config.letters
    )
    assert (planned.before, planned.after) == (str(taken.font), str(edited / "Senior-Regular.otf"))
    assert planned.letters == len(CHANGED) and planned.witnesses >= len(CHANGED)


def test_a_scan_width_that_is_no_count_is_the_sweeps_error(monkeypatch):
    """An `AMS_REVIEW_SCAN_THREADS` that states no width makes the scan a `SweepError`, which the accept prints as a refusal, before anything is opened."""
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(accept_sweep.SweepError, match="AMS_REVIEW_SCAN_THREADS"):
        accept_sweep.run_scan(accept_sweep.Plan())


def test_a_witness_the_corpus_builds_sweep_makes_is_no_witness():
    """A witness that holds the spelling with no more than the context's symbols around it is a text of the corpus build's sweep, so it is left out; one longer, or one without the spelling, stays, shortest first."""
    witnesses = {"T", "aT", "Tb", "aTb", "xyz", "abTcd"}
    assert accept_sweep._beyond_the_sweep(witnesses, "T", 1) == ("aTb", "xyz", "abTcd")
    assert accept_sweep._beyond_the_sweep(witnesses, "T", 2) == ("xyz", "abTcd")


def test_a_build_with_no_changed_letter_plans_no_diff_and_no_scan(builds):
    accepted, _edited, taken, _home = builds
    planned = accept_sweep.plan(
        taken, accepted, spec=SPEC, diff=lambda *_args: pytest.fail("a window diff with no changed letter")
    )
    assert planned == accept_sweep.Plan() and planned.letters == 0


def test_a_change_no_text_shows_is_unwitnessed():
    found = window_diff.ConfigDiff(
        "default",
        1,
        1,
        0,
        2,
        (
            window_diff.CellFind("qsTea", "qsTea.a", "qsTea.b", 1, ("qsTea", "#EDGE", "qsIt"), ()),
            window_diff.CellFind("qsIt.noentry", "qsIt.c", "qsIt.d", 1, ("qsIt.noentry", "uni200C"), ()),
        ),
        0.0,
    )
    shown = _answer("default", witness_cells=(review_scan.WitnessCell("qsTea", "qsTea.a", "qsTea.b", "T"),))
    assert accept_sweep.unwitnessed({"default": found}, [shown]) == [
        {"config": "default", "change": "settlement qsIt: qsIt.c -> qsIt.d", "window": "qsIt.noentry uni200C"}
    ]
    seen = _answer("default", substitutions=(_cell("qsIt", "qsIt.c", "qsIt.d"),))
    assert accept_sweep.unwitnessed({"default": found}, [shown, seen]) == []


# --- the merge ------------------------------------------------------------------------


def _cell(rune: str, old: str, new: str) -> review_scan.ScanCell:
    return review_scan.ScanCell(rune, old, new, 1, ("X",), (("#EDGE", "#EDGE"),))


def _quiet(rune: str, unattributed: str | None = None) -> review_scan.ScanQuiet:
    return review_scan.ScanQuiet(rune, unattributed, None, None, None)


def _answer(config, *, substitutions=(), quiet=(), witness_cells=(), witness_quiet=()):
    return review_scan.ScanAnswer(config, 10, substitutions, quiet, witness_cells, witness_quiet)


def test_the_merge_keeps_what_no_candidate_shows_shortest_text_first():
    """A witness cell stands where no candidate's substitution shows the change. A quiet witness stands only for a letter with a quiet record, which no candidate's substitution names, whose record holds no candidate whose ink differs with every glyph name alike, and that no standing cell change names."""
    one = review_scan.WitnessCell("qsTea", "qsTea.a", "qsTea.b", "aaaT")
    two = review_scan.WitnessCell("qsIt", "qsIt.a", "qsIt.b", "abIT")
    shown = review_scan.WitnessCell("qsIt", "qsIt.c", "qsIt.d", "AAAA")
    answers = [
        _answer(
            "default",
            substitutions=(_cell("qsIt", "qsIt.c", "qsIt.d"),),
            quiet=(_quiet("qsTea"), _quiet("qsAh")),
            witness_cells=(shown, two, one),
            witness_quiet=(("qsAh", "xAyz"),),
        ),
        _answer("ss03", quiet=(_quiet("qsAh"),), witness_quiet=(("qsAh", "qAqq"),)),
        _answer("ss04", quiet=(_quiet("qsAh", "A"),), witness_quiet=(("qsAh", "qAqq"),)),
        _answer(
            "ss05", substitutions=(_cell("qsAh", "qsAh.x", "qsAh.y"),), witness_quiet=(("qsAh", "qAqq"),)
        ),
        _answer(
            "ss07",
            quiet=(_quiet("qsAh"),),
            witness_cells=(review_scan.WitnessCell("qsAh", "qsAh.a", "qsAh.b", "AAAA"),),
            witness_quiet=(("qsAh", "qA"),),
        ),
    ]
    merged = accept_sweep.merge_finds(answers)
    assert merged == accept_sweep.merge_finds(reversed(answers))
    assert [(entry.text, entry.change) for entry in merged["default"]] == [
        ("aaaT", "settlement qsTea: qsTea.a -> qsTea.b"),
        ("abIT", "settlement qsIt: qsIt.a -> qsIt.b"),
        ("xAyz", "quiet qsAh"),
    ]
    assert [(entry.text, entry.change) for entry in merged["ss03"]] == [("qAqq", "quiet qsAh")]
    assert merged["ss04"] == [] and merged["ss05"] == []
    assert [entry.change for entry in merged["ss07"]] == ["settlement qsAh: qsAh.a -> qsAh.b"]


# --- the record -----------------------------------------------------------------------


def _key(**changes) -> sweep_record.SweepKey:
    return dataclasses.replace(
        sweep_record.SweepKey("d" * 64, "tables", "f" * 64, 0, sweep_record.METHOD), **changes
    )


def test_a_record_applies_only_to_the_inputs_it_was_swept_for(tmp_path):
    path = tmp_path / "accept-sweep.json"
    assert (
        sweep_record.applicable(path, _key()) is None
        and sweep_record.component(None) == sweep_record.NO_FINDS
    )
    record = sweep_record.write(
        path,
        _key(),
        ran_at=STAMP,
        cost={"tasks": 1},
        configs=("default", "ss03"),
        finds={"default": [(JUNCTION_TEXT, CHANGE)]},
    )
    assert sweep_record.applicable(path, _key()) == record
    assert record["configs"] == {"default": ["E653:E67A:E652"], "ss03": []}
    assert sweep_record.texts(record) == {"default": [JUNCTION_TEXT], "ss03": []}
    assert sweep_record.changes(record) == [CHANGE] and sweep_record.unwitnessed(record) == []
    for moved in (
        {"snapshot": "e" * 64},
        {"tables": "other"},
        {"font": "0" * 64},
        {"method": "another-method"},
        {"ordinary_context": 1},
    ):
        assert sweep_record.applicable(path, _key(**moved)) is None, moved
    assert sweep_record.key_for(None, "tables", "f" * 64, 0) is None
    assert sweep_record.key_for("d" * 64, None, "f" * 64, 0) is None
    assert sweep_record.key_for("d" * 64, "tables", "f" * 64, 0) == _key()


def test_the_component_is_the_records_finds_and_the_fixed_value_for_none(tmp_path):
    path = tmp_path / "accept-sweep.json"
    empty = sweep_record.write(path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={})
    assert sweep_record.component(empty) == sweep_record.NO_FINDS
    found = sweep_record.write(
        path,
        _key(),
        ran_at=STAMP,
        cost={},
        configs=("default",),
        finds={"default": [(JUNCTION_TEXT, CHANGE)]},
    )
    again = sweep_record.write(
        path,
        _key(),
        ran_at="2026-11-27T00:00:00Z",
        cost={"seconds": 9},
        configs=("default",),
        finds={"default": [(JUNCTION_TEXT, CHANGE)]},
    )
    assert sweep_record.component(found) == sweep_record.component(again) != sweep_record.NO_FINDS
    (path.parent / "other.json").write_text(json.dumps({**found, "format": "something-else"}))
    assert sweep_record.read(path.parent / "other.json") is None


def test_a_record_whose_texts_no_scan_can_carry_reads_as_no_record(builds, tmp_path):
    """A hand-edited record whose texts include an empty one, a lone surrogate, a code point past Unicode or a field that is no hexadecimal is refused as a malformed record is, so the corpus build reads it as no record and records the fixed `accept_sweep` component instead of failing."""
    _accepted, edited, taken, _home = builds
    path = tmp_path / "accept-sweep.json"
    good = _record_for(path, taken, edited, {"default": [(JUNCTION_TEXT, CHANGE)]})
    assert sweep_record.read(path) == good
    for bad in ("", "D800", "110000", "E653:ZZ", "E653::E652"):
        path.write_text(json.dumps({**good, "configs": {**good["configs"], "default": [bad]}}))
        assert sweep_record.read(path) is None, bad
    manifest = build.build_table_diff(
        tmp_path / "out", taken.directory, edited, spec=EDITED_SPEC, context=0, sweep_path=path
    )
    assert manifest["inputs_fingerprint"]["accept_sweep"] == sweep_record.NO_FINDS


def test_the_record_lists_unwitnessed_changes_outside_its_component(tmp_path):
    """A cell change no text shows is listed with its window, which the accept prints; it adds no candidate, so the component is the one the finds alone give."""
    path = tmp_path / "accept-sweep.json"
    missing = [{"config": "ss04", "change": "settlement qsIt: qsIt.c -> qsIt.d", "window": "qsIt qsOy.sole"}]
    plain = sweep_record.write(path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={})
    record = sweep_record.write(
        path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={}, unwitnessed=missing
    )
    assert sweep_record.unwitnessed(record) == missing and sweep_record.component(
        record
    ) == sweep_record.component(plain)
    assert "and 1 cell change no witness shows" in accept_sweep.summary(record)
    assert accept_sweep.unwitnessed_lines(record) == [
        "accept sweep: no text shows settlement qsIt: qsIt.c -> qsIt.d under ss04, which the window qsIt qsOy.sole makes"
    ]


# --- the build ------------------------------------------------------------------------


def _record_for(path: Path, taken, edited, finds, ordinary=0, method=sweep_record.METHOD) -> dict:
    key = sweep_record.key_for(
        taken.digest,
        snapshot.tables_stamp(edited),
        fingerprint.file_sha256(edited / "Senior-Regular.otf"),
        ordinary,
        method,
    )
    assert key is not None
    return sweep_record.write(path, key, ran_at=STAMP, cost={}, configs=CHANGED, finds=finds)


def test_the_build_takes_an_applicable_records_texts_as_candidates_and_makes_units_of_them(builds, tmp_path):
    """At a corpus-build context of 0 ·Tea's change is shown only in a five-letter certificate. A record that names `·Day·Utter·Tea` under every configuration the change holds under gives the build a shorter candidate, so the change is one unit with the join rows there, the unit a build at context 2 makes, with its id; a second build over the same record writes the same bytes."""
    _accepted, edited, taken, _home = builds
    wide = build.build_table_diff(tmp_path / "wide", taken.directory, edited, spec=EDITED_SPEC, context=2)
    narrow = build.build_table_diff(tmp_path / "narrow", taken.directory, edited, spec=EDITED_SPEC, context=0)
    junction = {
        unit["id"]: unit for unit in _units(tmp_path / "wide", wide) if unit["codepoints"] == "E653:E67A:E652"
    }
    (junction_id,) = junction
    assert junction_id not in {unit["id"] for unit in _units(tmp_path / "narrow", narrow)}
    path = tmp_path / "accept-sweep.json"
    record = _record_for(path, taken, edited, {config: [(JUNCTION_TEXT, CHANGE)] for config in CHANGED})
    kwargs = {"spec": EDITED_SPEC, "context": 0, "sweep_path": path}
    found = build.build_table_diff(tmp_path / "found", taken.directory, edited, **kwargs)
    units = {unit["id"]: unit for unit in _units(tmp_path / "found", found)}
    assert junction_id in units and units[junction_id]["row_key"] == junction[junction_id]["row_key"]
    assert CHANGE not in {unit["row_key"] for unit in units.values()}
    assert (
        found["inputs_fingerprint"]["accept_sweep"] == sweep_record.component(record) != sweep_record.NO_FINDS
    )
    assert build.check_output_dir(tmp_path / "found") == []
    again = build.build_table_diff(tmp_path / "again", taken.directory, edited, **kwargs)
    assert again == found and _shards(tmp_path / "again", again) == _shards(tmp_path / "found", found)
    elsewhere = build.build_table_diff(
        tmp_path / "elsewhere",
        taken.directory,
        edited,
        spec=EDITED_SPEC,
        context=0,
        accept_method="another-method",
        sweep_path=path,
    )
    assert elsewhere["inputs_fingerprint"]["accept_sweep"] == sweep_record.NO_FINDS


def test_a_record_with_finds_is_an_input_whose_time_stamps_the_corpus(builds, tmp_path):
    _accepted, edited, taken, _home = builds
    path = tmp_path / "accept-sweep.json"
    _record_for(path, taken, edited, {"default": [(JUNCTION_TEXT, CHANGE)]})
    later = max(Path(edited).stat().st_mtime, taken.directory.stat().st_mtime) + 86_400 * 365
    os.utime(path, (later, later))
    manifest = build.build_table_diff(
        tmp_path / "out",
        taken.directory,
        edited,
        spec=EDITED_SPEC,
        context=0,
        sweep_path=path,
    )
    stamp = datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=datetime.UTC).replace(microsecond=0)
    assert manifest["generated_at"] == stamp.isoformat().replace("+00:00", "Z")


# --- the fingerprint and the corpus skip ----------------------------------------------


def _repo_with(builds, root: Path) -> Path:
    """A checkout under `root` whose snapshot home holds the accepted mini snapshot and whose engine/out/build is the edited mini build."""
    _accepted, edited, taken, _home = builds
    home = root / status.SNAPSHOT_HOME
    shutil.copytree(taken.directory, home / taken.directory.name)
    (home / snapshot.CURRENT_NAME).write_text(taken.directory.name + "\n")
    shutil.copytree(edited, root / "engine" / "out" / "build")
    return root / "engine" / "out" / "build"


def test_the_fingerprint_component_moves_with_an_applicable_record_with_finds(builds, tmp_path):
    _accepted, _edited, taken, _home = builds
    root = tmp_path / "repo"
    build_out = _repo_with(builds, root)
    before = status.table_diff_inputs(root, build_out=build_out)
    assert (
        before["accept_sweep"] == sweep_record.NO_FINDS and tuple(before) == fingerprint.TABLE_DIFF_COMPONENTS
    )
    path = root / sweep_record.RECORD_RELATIVE
    _record_for(path, taken, build_out, {}, sweep_record.SWEEP_CONTEXT)
    assert status.table_diff_inputs(root, build_out=build_out) == before
    record = _record_for(
        path,
        taken,
        build_out,
        {"default": [(JUNCTION_TEXT, CHANGE)]},
        sweep_record.SWEEP_CONTEXT,
    )
    after = status.table_diff_inputs(root, build_out=build_out)
    assert after == {**before, "accept_sweep": sweep_record.component(record)}
    _record_for(path, taken, build_out, {"default": [(JUNCTION_TEXT, CHANGE)]}, 0)
    assert status.table_diff_inputs(root, build_out=build_out) == before


def test_the_cycle_rebuilds_a_corpus_once_a_record_with_finds_applies(builds, tmp_path):
    """`corpus_build_skippable` compares the components a build would record now, so a corpus built before a record with finds was written is rebuilt, and one built with it, or beside a record that found nothing, is skipped."""
    from engine.tools.artifact_cycle import corpus_build_skippable

    _accepted, _edited, taken, _home = builds
    root = tmp_path / "repo"
    build_out = _repo_with(builds, root)
    corpus = root / "engine" / "out" / "review"
    current = snapshot.current(root / status.SNAPSHOT_HOME)
    path = root / sweep_record.RECORD_RELATIVE
    kwargs = {"spec": EDITED_SPEC, "repo_root": root, "sweep_path": path}
    build.build_table_diff(corpus, current, build_out, **kwargs)
    assert corpus_build_skippable(root, corpus)
    _record_for(path, taken, build_out, {}, sweep_record.SWEEP_CONTEXT)
    assert corpus_build_skippable(root, corpus)
    _record_for(
        path,
        taken,
        build_out,
        {"default": [(JUNCTION_TEXT, CHANGE)]},
        sweep_record.SWEEP_CONTEXT,
    )
    assert not corpus_build_skippable(root, corpus)
    shutil.rmtree(corpus)
    build.build_table_diff(corpus, current, build_out, **kwargs)
    assert corpus_build_skippable(root, corpus)


# --- the accept -----------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path, builds):
    """A checkout the accept reads: the served corpus's manifest, written by hand for the edited mini build, a store approving its one human unit, and a snapshot home holding the accepted mini snapshot as current."""
    _accepted, edited, taken, _home = builds
    home = tmp_path / "home"
    shutil.copytree(taken.directory, home / taken.directory.name)
    (home / snapshot.CURRENT_NAME).write_text(taken.directory.name + "\n")
    manifest = {
        "mode": "table-diff",
        "generated_at": STAMP,
        "human_unit_ids": ["u-1AAAAAAAAAA"],
        "totals": {"units": 1},
        "baseline": {"commit": None, "taken_at": None, "digest": None, "present": False},
        "fonts": {"after": {"sha256": fingerprint.file_sha256(edited / "Senior-Regular.otf")}},
        "inputs_fingerprint": {"tables": "fp-edited", "accept_sweep": sweep_record.NO_FINDS},
    }
    path = tmp_path / "engine" / "out" / "review" / "manifest.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(manifest))
    (tmp_path / AUTOSAVE_NAME).write_text(
        json.dumps(
            {
                "format": "ams-review-verdicts/1",
                "manifest_generated_at": STAMP,
                "exported_at": STAMP,
                "verdicts": [{"unit": "u-1AAAAAAAAAA", "verdict": "approve", "note": "", "at": STAMP}],
            }
        )
    )
    return tmp_path


def _accept(root: Path, tables: Path, scan=_without_certificates, diff=_diffs_in_process, **kwargs) -> int:
    store = root / AUTOSAVE_NAME
    kwargs.setdefault(
        "sweep",
        lambda run=True: accept_sweep.ensure(
            store=store,
            tables=tables,
            home=root / "home",
            run=run,
            spec=EDITED_SPEC,
            ordinary_context=0,
            diff=diff,
            scan=scan,
        ),
    )
    return accept.run(
        store=store,
        corpus=root / "engine" / "out" / "review",
        tables=tables,
        home=root / "home",
        pointer=root / snapshot.POINTER_RELATIVE,
        readiness=lambda: ({"checks": {}}, True),
        tell=lambda _store, _digest: False,
        take=lambda tables_dir, home: snapshot.take(tables_dir, home, spec=EDITED_SPEC),
        **kwargs,
    )


def test_the_accept_sweeps_when_no_record_answers_and_refuses_on_finds_the_corpus_lacks(repo, builds, capsys):
    _accepted, edited, _taken, _home = builds
    path = repo / sweep_record.RECORD_RELATIVE
    assert _accept(repo, edited) == 1
    out = capsys.readouterr().out
    assert (
        f"scanning the corpus build's candidates for {len(CHANGED)} letters under {len(CHANGED)} configurations"
        in out
        and "found 1 change" in out
    )
    assert f"accept sweep: diffing the windows rows of {len(CHANGED)} configurations" in out
    assert "the accept's sweep found 1 change that the Queue does not show" in out
    assert "`make artifact-cycle` adds it to the corpus for verdicts" in out
    assert "nothing written but the accept sweep's record" in out and "no text shows" not in out
    record = sweep_record.read(path)
    assert record is not None and sweep_record.changes(record) == [CHANGE]
    assert {config: values for config, values in record["configs"].items() if values} == {
        config: ["E653:E67A:E652"] for config in CHANGED
    }
    assert record["cost"]["letters"] == len(CHANGED) and record["cost"]["threads_asked"] >= 1
    assert record["cost"]["configs"] == len(CHANGED) and record["cost"]["windows"] > 0
    assert sweep_record.unwitnessed(record) == []
    assert _accept(repo, edited, scan=lambda _work: pytest.fail("swept again")) == 1
    assert "holds the sweep of these inputs" in capsys.readouterr().out
    assert _accept(repo, edited, apply=True, scan=lambda _work: pytest.fail("swept again")) == 1
    out = capsys.readouterr().out
    assert "the Queue does not show" in out and "Nothing was written." in out
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is None


def test_the_accept_proceeds_once_the_corpus_was_built_with_the_records_finds(repo, builds, capsys):
    _accepted, edited, _taken, _home = builds
    assert _accept(repo, edited) == 1
    capsys.readouterr()
    record = sweep_record.read(repo / sweep_record.RECORD_RELATIVE)
    manifest_path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["inputs_fingerprint"]["accept_sweep"] = sweep_record.component(record)
    manifest_path.write_text(json.dumps(manifest))
    assert _accept(repo, edited) == 0
    out = capsys.readouterr().out
    assert (
        "ERROR" not in out and "take the accept sweep's record accept-sweep.json, which found 1 change" in out
    )
    assert _accept(repo, edited, apply=True) == 0
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is not None


def test_the_apply_sweeps_before_it_takes_the_snapshot(repo, builds, capsys):
    _accepted, edited, _taken, _home = builds
    assert _accept(repo, edited, apply=True) == 1
    out = capsys.readouterr().out
    assert (
        f"for {len(CHANGED)} letters under {len(CHANGED)} configurations" in out
        and "the Queue does not show" in out
    )
    assert "Nothing was written but the accept sweep's record" in out
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is None


def test_a_sweep_that_finds_nothing_lets_the_accept_through(repo, builds, capsys):
    _accepted, edited, _taken, _home = builds
    assert _accept(repo, edited, scan=accept_sweep.run_scan) == 0
    out = capsys.readouterr().out
    assert "found nothing the corpus build's candidates do not show" in out and "ERROR" not in out
    assert not sweep_record.has_finds(sweep_record.read(repo / sweep_record.RECORD_RELATIVE))


def test_with_no_changed_letter_the_sweep_is_nothing(repo, builds, capsys):
    accepted, _edited, _taken, _home = builds
    manifest_path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["fonts"]["after"]["sha256"] = fingerprint.file_sha256(accepted / "Senior-Regular.otf")
    manifest["inputs_fingerprint"]["tables"] = "fp-accepted"
    manifest_path.write_text(json.dumps(manifest))
    assert (
        _accept(
            repo,
            accepted,
            scan=lambda _work: pytest.fail("a scan with no changed letter"),
            diff=lambda *_args: pytest.fail("a window diff with no changed letter"),
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "no letter's rules changed since the accepted snapshot, so there is nothing to sweep" in out
    record = sweep_record.read(repo / sweep_record.RECORD_RELATIVE)
    assert record is not None and record["cost"]["letters"] == 0 and not sweep_record.has_finds(record)


def test_a_retake_skips_the_sweep(repo, builds, capsys):
    _accepted, edited, _taken, _home = builds
    called: list[bool] = []
    assert (
        _accept(
            repo,
            edited,
            apply=True,
            retake=True,
            stamped=lambda _tables: True,
            sweep=lambda run=True: called.append(run),
        )
        == 0
    )
    assert called == [] and "skip the accept's sweep" in capsys.readouterr().out
    assert not (repo / sweep_record.RECORD_RELATIVE).exists()


def test_the_dry_run_only_reads_the_record_while_a_refusal_stands(repo, builds, capsys):
    """While a refusal before the sweep stands (here a pass holding the pass lock), the dry run reads the record that answers for the inputs and sweeps nothing, so no diff or scan runs beside a pass."""
    from engine.review.store_lock import hold_flock
    from engine.tools import store_guards

    _accepted, edited, _taken, _home = builds
    store = repo / AUTOSAVE_NAME
    with hold_flock(store_guards.pass_lock_path_for(store)):
        assert (
            _accept(
                repo,
                edited,
                scan=lambda _work: pytest.fail("swept beside a pass"),
                diff=lambda *_args: pytest.fail("diffed beside a pass"),
            )
            == 1
        )
    out = capsys.readouterr().out
    assert "a pass holds" in out and "run the accept's sweep once the refusals below clear" in out
    assert not (repo / sweep_record.RECORD_RELATIVE).exists()


# --- the window diffs' width --------------------------------------------------------


def test_the_diff_width_divides_the_memory_by_a_diff_capped_at_the_cores_and_the_configurations(monkeypatch):
    monkeypatch.setattr(memory_budget, "usable_cores", lambda: 18)
    big = 48 * 2**30
    assert accept_sweep.diff_width(6, total_bytes=big)[0] == 6
    assert accept_sweep.diff_width(0, total_bytes=big)[0] == 1
    reserve = memory_budget.os_reserve_bytes(total_bytes=big)
    tight = reserve + 2 * accept_sweep.WINDOW_DIFF_BYTES
    width, fit = accept_sweep.diff_width(6, total_bytes=tight)
    assert width == 2 and fit == memory_budget.describe_fit(
        accept_sweep.WINDOW_DIFF_BYTES, cap=6, total_bytes=tight
    )
