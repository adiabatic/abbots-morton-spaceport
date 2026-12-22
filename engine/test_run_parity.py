"""`ams-build run` (`engine/build-rs/src/run_build.rs`), a whole build in one process, held to the Python it stands beside, `run_build.run`, through `engine/tools/run_parity.py`:

- the tool's sequence of builds over the mini fixture as its kern stage takes it: a first build, one in which nothing moved, one that reuses the tables, one after a rune edit and one told to run the kernel end the same on both sides, with the same files, summary, lines and writes;
- a build over a clone of a build directory whose own record narrows the replay, the same;
- one fault of each stage, and pairs of them, tell the same red, leave the same files but for the differences the tool names, each of which one of them shows, and leave nothing of an earlier build that reads as this one's;
- a stop during a kernel ends the run and the kernel;
- the tool itself: a difference it prints fails it, an answer outside the specification is refused, the directories it reads may not overlap the one it writes, and its watchdog reaches the run.

The crate's own tests hold what the real kernel cannot be made to do and how the branches overlap (`engine/build-rs/tests/run_build.rs`, over a stand-in for it). The fault kit's alphabets, every pair of faults and a stop at each kernel are the tool's to run, not the suite's.

Every test that runs a binary takes `one_run`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one comparison of these tests runs at a time across the whole run.
"""

from __future__ import annotations

import dataclasses
import functools
import json
from collections.abc import Iterator

import pytest

from engine.pipeline import build_exec, fixtures, kernel_exec, run_build
from engine.review import store_lock
from engine.tools import parity_harness as harness
from engine.tools import run_parity as parity
from engine.tools import table_gates_parity as gates_parity


@pytest.fixture
def one_run(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide lock for the length of a test, as the module docstring says, both binaries built before it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    build_exec.ensure_built()
    kernel_exec.ensure_built()
    with store_lock.hold_flock(root / "run-parity-one.lock"):
        yield


def _held(directory) -> dict:
    return {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in directory.iterdir()
        if path.is_file()
    }


def test_every_build_of_the_sequence_ends_the_same_on_both_sides(one_run, tmp_path):
    compared = list(parity.run_sequence(parity.KERNABLE, parity.kernable(), tmp_path))
    assert {each.label: each.differences for each in compared if each.differences} == {}
    assert len(compared) == len(list(parity.sequence(parity.KERNABLE, parity.kernable())))
    assert all(each.crate.red is None for each in compared)
    assert {each.crate.reused for each in compared} == {True, False}


def test_a_build_directory_is_compared_as_its_record_narrows_it(one_run, monkeypatch, tmp_path):
    """The tool's run over a build directory, here the fixture's after a passing build, compares over clones of it with no rune moved and with one, and leaves the directory as it was."""
    spec = parity.kernable()
    runes = gates_parity.digests(spec)
    build = tmp_path / "build"
    first = parity.crate_side(parity.Case("first", spec, "run-1", runes), build, tmp_path / "first")
    assert first.red is None
    monkeypatch.setattr(parity.spec_load, "load_default_spec", lambda: spec)
    monkeypatch.setattr(parity.fingerprint, "rune_digests", lambda _root: runes)
    monkeypatch.setattr(gates_parity, "LIVE_MOVED", "qsOy")
    before = _held(build)
    compared = list(parity.live(build, tmp_path / "work"))
    assert [each.differences for each in compared] == [[], []]
    assert compared[0].label == "as its record narrows it, 0 families"
    assert compared[1].label.startswith("with one rune moved, ")
    assert all(each.crate.reused for each in compared)
    assert _held(build) == before


# One fault of each stage, and pairs whose later fault is of another branch, each with the stage of its red and what a conformance sweep by hand comes to after it.
REDS = {
    "an outgoing mismatch": ("outgoing", parity.REFUSES_STAMP),
    "a failed table build": ("tables", parity.REFUSES_STAMP),
    "a head that cannot be committed": ("packing", parity.REFUSES_STAMP),
    "a replay finding": ("replay", parity.SWEEPS_OWN),
    "a certificate that does not fire": ("witnesses", parity.SWEEPS_OWN),
    "a walk's finding": ("shipped_order", parity.SWEEPS_OWN),
    "an unmatched kern record": ("glyph_chain", parity.REFUSES_KERNING),
    "a page that does not read": ("glyph_chain", parity.SWEEPS_OWN),
    "a replay finding, and an unmatched kern record": ("replay", parity.REFUSES_KERNING),
    "a walk's finding, and an unmatched kern record": ("glyph_chain", parity.REFUSES_KERNING),
}


def test_a_fault_tells_the_same_red_on_both_sides_and_spoils_no_later_build(one_run, tmp_path):
    compared = list(parity.run_reds(tmp_path, only=lambda case: case.label in REDS))
    assert {each.label: each.differences for each in compared if each.differences} == {}
    told = {each.label: (each.crate.red.stage, each.swept) for each in compared if each.crate.red is not None}
    assert told == REDS
    # The build before them all, the one after each, and what they show between them.
    assert len(compared) == 2 + 2 * len(REDS)
    assert set().union(*(each.exceptions for each in compared)) == set(parity.EXCEPTIONS)


def test_a_stop_during_a_kernel_ends_the_run_and_the_kernel(one_run, tmp_path):
    verbs = ("build-tables", "replay-emitted")
    assert dict(parity.stopped(tmp_path, verbs)) == {f"a SIGTERM during {verb}": [] for verb in verbs}


def _side(**changed) -> parity.Side:
    held = {
        "red": None,
        "lines": ["[phase] tables", "[t] pack_windows[default] 0.1s wrote=head", "[t] replay 1.0s"],
        "kept": ["[t] replay 1.0s"],
        "counts": ["written", "kept"],
        "summary": {"commit": "c"},
        "files": {"kern.tsv": "a", run_build.REPLAY_SUMMARY: "b"},
        "reused": False,
    }
    return parity.Side(**{**held, **changed})


def test_what_two_passing_sides_may_differ_in_is_the_seconds_the_peaks_and_the_order_of_the_lines():
    ours = _side()
    lines = [line.replace("1.0s", "2.5s") for line in reversed(ours.lines)]
    assert parity.side_differences(ours, _side(lines=lines, peaks={"driver": None})) == []
    for changed in (
        {"red": parity.Red("replay", None, "it broke")},
        {"lines": ours.lines[1:]},
        {"lines": [line.replace("wrote=head", "wrote=base") for line in ours.lines]},
        {"kept": []},
        {"counts": ["written", "written"]},
        {"summary": {"commit": "d"}},
        {"files": {**ours.files, "kern.tsv": "c"}},
        {"files": {**ours.files, run_build.REPLAY_SUMMARY: "c"}},
        {"reused": True},
        {"why": "no table-reuse record"},
        {"phases": ["glyph_chain"]},
    ):
        assert len(parity.side_differences(ours, _side(**changed))) == 1, changed
    red = parity.Red("outgoing", "SettleError", "it broke", bucket="E-UNREACHABLE")
    other = dataclasses.replace(red, bucket=None)
    assert parity.side_differences(_side(red=red), _side(red=red, lines=[])) == []
    assert len(parity.side_differences(_side(red=red), _side(red=other))) == 1


def test_a_red_that_lets_both_branches_end_prints_the_same_lines_but_for_the_walks_beside_it():
    red = parity.Red("shipped_order", None, "it broke")
    ours = _side(red=red)
    walked = [*ours.lines, "[t] emitted_order[ss04] 0.1s rows=8", "[t] replay_emitted[ss04] 0.1s"]
    assert parity.side_differences(ours, _side(red=red, lines=walked)) == []
    assert len(parity.side_differences(ours, _side(red=red, lines=ours.lines[1:]))) == 1
    assert len(parity.side_differences(_side(), _side(lines=walked))) == 1


def test_a_build_after_a_red_may_differ_in_what_the_red_left_to_keep_and_no_further():
    record = {
        "families": None,
        "walked": True,
        "configs": {"default": {}},
        "pass": True,
        "runes": {"qsPea": "a"},
    }

    def recorded(**changed):
        return {"kern.tsv": "a", run_build.REPLAY_SUMMARY: json.dumps({**record, **changed})}

    ours = _side(files=recorded())
    counted = _side(files=ours.files, counts=["written", "written"])
    assert parity.side_differences(ours, counted, recovers="replay") == []
    walked = recorded(families=["qsPea"], walked=False, configs={})
    theirs = _side(files=walked, counts=["written", "written"], lines=ours.lines[:1])
    assert parity.side_differences(ours, theirs, recovers="packing") == []
    assert len(parity.side_differences(ours, theirs, recovers="replay")) == 2
    for changed in (
        {"counts": ["written"]},
        {"files": {"kern.tsv": "a"}},
        {"files": {**ours.files, "kern.tsv": "c"}},
        {"files": {**ours.files, run_build.REPLAY_SUMMARY: "cut sho"}},
        {"files": recorded(**{"pass": False})},
        {"files": recorded(runes={"qsPea": "b"})},
        {"summary": {"commit": "d"}},
    ):
        theirs = _side(**{"files": ours.files, **changed})
        assert len(parity.side_differences(ours, theirs, recovers="packing")) == 1, changed


def test_a_summary_is_held_with_its_line_ends(tmp_path):
    (tmp_path / run_build.REPLAY_SUMMARY).write_bytes(b"{}\r\n")
    assert parity.loose(tmp_path) == {run_build.REPLAY_SUMMARY: "{}\r\n"}


def test_the_outgoing_counts_are_held_to_the_line_that_prints_them():
    lines = ["[phase] ligature_outgoing", "[t] ligature_outgoing 0.1s mappings=2 windows=8 rss_gb=0.1"]
    assert parity._printed_outgoing({"outgoing": "passed"}, lines) == {"mappings": 2, "windows": 8}
    assert parity._printed_outgoing({"outgoing": "refused"}, lines[:1]) == {"mappings": None, "windows": None}
    assert parity._printed_outgoing({"outgoing": "failed"}, lines[:1]) is None


def test_a_red_leaves_the_python_s_files_but_for_the_exceptions_named():
    font, classes = parity.after_tables_exec.REGULAR_FONT, parity.kern.KERN_CLASSES_JSON
    head, staged = "windows-ss05.tsv.gz.head", "windows-ss03.head.json.gz.tmp"
    earlier_head = "windows-default.tsv.gz.head"
    names = (font, classes, "kern.tsv", head, earlier_head, *parity.SUMMARIES)
    before: dict[str, str] = dict.fromkeys(names, "old")
    summary = parity.WITNESS_SUMMARY

    def compared(stage, theirs, crates):
        """What a red at `stage` comes to when the Python leaves `theirs` over what was there before and the crate `crates`, None for a file it does not leave."""
        red = parity.Red(stage, None, "<tables>/windows-ss03.head.json.gz: Is a directory (os error 21)")
        sides = [
            _side(red=red, files={name: held for name, held in {**before, **left}.items() if held})
            for left in (theirs, crates)
        ]
        return parity.red_comparison(before, *sides)

    gone = dict.fromkeys(parity.WITHDRAWN)
    new = {**dict.fromkeys(names, "new")}
    ended = {**new, parity.PIPELINE_SUMMARY: None}
    for stage, theirs, crates, shown in (
        ("replay", new, ended, {parity.NO_PIPELINE}),
        (
            "replay",
            {**new, summary: "old"},
            {**ended, summary: None},
            {parity.NO_PIPELINE, parity.NO_EARLIER_SUMMARY},
        ),
        ("tables", {}, gone, {parity.NO_PIPELINE, parity.NO_EARLIER_SUMMARY}),
        (
            "glyph_chain",
            {},
            {**gone, classes: None},
            {parity.NO_PIPELINE, parity.NO_EARLIER_SUMMARY, parity.NO_EARLIER_KERNING},
        ),
        (
            "packing",
            {run_build.REPLAY_SUMMARY: "new", summary: "new", head: "new", staged: "new"},
            {**gone, classes: None},
            set(parity.EXCEPTIONS),
        ),
    ):
        assert compared(stage, theirs, crates) == ([], shown), stage
    for stage, theirs, crates in (
        # A file the Python leaves is missing or the earlier build's, or one it does not leave is there.
        *(
            ("replay", new, {**ended, name: held})
            for name in (font, classes, "kern.tsv", head)
            for held in (None, "old")
        ),
        ("replay", new, {**ended, summary: None}),
        ("replay", new, {**ended, run_build.REPLAY_SUMMARY: "old"}),
        ("replay", new, {**ended, "more": "new"}),
        ("replay", new, new),
        # An earlier summary, and one the Python leaves too.
        ("replay", new, {**ended, summary: "old"}),
        ("replay", {**new, summary: "old"}, {**ended, summary: "old"}),
        # The kern assignment gone from beside this run's font, or before any head could move.
        ("glyph_chain", {font: "new"}, {**gone, font: "new", classes: None}),
        ("tables", {}, {**gone, classes: None}),
        # What only a packing's red ends.
        ("glyph_chain", {**new, head: "new"}, {**ended, head: "old"}),
        ("glyph_chain", {**new, staged: "new"}, ended),
        # The head of a configuration before the one a packing's red is of, which both sides commit, and a staged head file of another one.
        ("packing", {earlier_head: "new"}, {**gone, classes: None}),
        ("packing", {"windows-ss05.head.json.gz.tmp": "new"}, {**gone, classes: None}),
    ):
        assert len(compared(stage, theirs, crates)[0]) == 1, (stage, theirs, crates)
    assert compared("outgoing", {}, {}) == ([], set())
    assert len(compared("outgoing", {}, {font: None})[0]) == 1


def _peaked(**changed) -> parity.Side:
    """A side of the binary's that passed, its peaks what such a run has."""
    held = {"resident": 6_000_000, "footprint": 4_000_000}
    driver = {"resident": 30_000_000, "footprint": 16_000_000}
    phase = {"milliseconds": 10, "resident": 20_000_000, "footprint": 9_000_000}
    peaks = {
        **dict.fromkeys(("outgoing", "tables", "witnesses"), held),
        "replay": {"walks": 2, **held},
        "walks": dict.fromkeys(parity.conform.SETTLEMENT_CONFIGS, held),
        "driver": driver,
        "phases": [{"name": name, **phase} for name in parity.PHASES],
    }
    return _side(
        stages=dict.fromkeys(parity.STAGES, "passed"),
        files={run_build.REPLAY_SUMMARY: '{"walked": true}'},
        peaks={**peaks, **changed},
    )


def test_a_peak_is_there_where_its_stage_ran_and_is_a_size_a_process_can_have():
    assert parity.peak_differences(_peaked()) == []
    whole = _peaked().peaks
    small = {"resident": 6_000_000, "footprint": 0}
    for changed in (
        *({child: None} for child in ("outgoing", "tables", "replay", "witnesses")),
        *({child: small} for child in ("outgoing", "tables", "replay", "witnesses", "driver")),
        {"driver": {"resident": 30_000_000_000, "footprint": 16_000_000}},
        {"driver": {"resident": None, "footprint": 16_000_000}},
        {"driver": {"resident": 19_000_000, "footprint": 16_000_000}},
        {"walks": {}},
        {"walks": {**whole["walks"], "default": small}},
        {"phases": [{**whole["phases"][0], "milliseconds": -1}, *whole["phases"][1:]]},
        {"phases": [*whole["phases"][:3], {**whole["phases"][3], "resident": 10_000_000}]},
    ):
        assert parity.peak_differences(_peaked(**changed)) != [], changed
    # A stage that did not run has none, and a replay that walked nothing asked no kernel.
    side = _peaked(walks={}, witnesses=None, replay=None)
    side.files[run_build.REPLAY_SUMMARY] = '{"walked": false}'
    side.stages.update(witnesses="not run", shipped_order="not run")
    assert parity.peak_differences(side) == []
    side.peaks["witnesses"] = {"resident": 6_000_000, "footprint": 4_000_000}
    side.peaks["walks"] = whole["walks"]
    assert len(parity.peak_differences(side)) == 2


def test_what_each_stage_may_come_to_follows_from_what_goes_wrong(tmp_path):
    faults = {fault.label: fault for fault in parity.faults(tmp_path)}

    def stages(*labels):
        told = parity.stages_of([faults[label] for label in labels])
        return ["/".join(told[stage]) for stage in parity.STAGES]

    ran, never = "passed", "not run"
    assert stages("an outgoing mismatch") == ["refused", *[never] * 6]
    assert stages("a failed table build") == [ran, "failed", *[never] * 5]
    assert stages("a head that cannot be committed") == [
        *[ran, ran, "failed", "passed/failed", "passed/failed/not run", never, "failed"]
    ]
    assert stages("a replay finding") == [ran, ran, ran, "refused", never, ran, ran]
    assert stages("a failed walk") == [*[ran] * 5, "failed", ran]
    assert stages("a page that does not read") == [*[ran] * 6, "refused"]
    assert stages("a walk's finding", "an unmatched kern record") == [*[ran] * 5, never, "refused"]


def test_a_packing_red_is_held_to_the_file_it_names():
    def told(message, stage="packing"):
        return _side(red=parity.Red(stage, None, message), files={})

    message = "[Errno 21] Is a directory: '<tables>/a.gz.tmp' -> '<tables>/a.gz'"
    ours = told(message)
    assert parity.side_differences(ours, told("<tables>/a.gz: Is a directory (os error 21)")) == []
    assert parity.side_differences(ours, told("<tables>/b.gz: Is a directory (os error 21)")) != []
    assert parity.side_differences(ours, told(message, "tables")) != []


def test_a_case_that_does_not_reach_what_it_is_made_to_is_told():
    spec = fixtures.mini_spec()
    red = parity.Red("replay", None, "so it broke")
    case = parity.Case("a red", spec, "s", {}, ends=("replay", "it broke"))
    assert parity.case_differences(case, _side(red=red)) == []
    case.stages = {"glyph_chain": ("failed",)}
    stages = {"replay": "passed", "glyph_chain": "failed"}
    assert parity.case_differences(case, _side(red=red, stages=stages)) == []
    for wrong in ({"glyph_chain": "refused"}, {"replay": "not run"}):
        assert len(parity.case_differences(case, _side(red=red, stages={**stages, **wrong}))) == 1
    for other in (None, parity.Red("tables", None, red.message), parity.Red("replay", None, "other")):
        assert len(parity.case_differences(case, _side(red=other))) == 1
    passing = parity.Case("a pass", spec, "s", {}, reused=True)
    assert parity.case_differences(passing, _side(reused=True)) == []
    assert len(parity.case_differences(passing, _side())) == 1
    assert len(parity.case_differences(passing, _side(red=red))) == 2


def test_a_printed_difference_fails_the_tool(monkeypatch, tmp_path, capsys):
    """The tool exits 1 when a build of an alphabet, a red, a stop or a build directory differs, printing each, and 0 when none does."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    peaks = {**dict.fromkeys(("driver", "outgoing", "tables", "replay", "witnesses")), "walks": {}}
    told: dict[str, list[str]] = {"alphabet": [], "reds": [], "stopped": [], "live": []}

    def compared(kind):
        return lambda *_args: [parity.Compared("a build", told[kind], _side(peaks=peaks))]

    monkeypatch.setattr(parity, "run_sequence", compared("alphabet"))
    monkeypatch.setattr(parity, "run_reds", compared("reds"))
    monkeypatch.setattr(parity, "live", compared("live"))
    monkeypatch.setattr(parity, "stopped", lambda _work: [("a stop", told["stopped"])])
    monkeypatch.setattr(parity, "alphabets", lambda: ["mini"])
    whole = ["--out", str(tmp_path / "out")]
    live = [*whole, "--build", str(tmp_path / "build")]
    assert parity.main(whole) == parity.main(live) == 0
    for kind in told:
        told[kind] = [f"{kind} differs"]
        capsys.readouterr()
        assert parity.main(live if kind == "live" else whole) == 1
        assert f"  {kind} differs" in capsys.readouterr().out
        told[kind] = []


def test_the_directories_it_reads_may_not_overlap_the_one_it_writes(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(build_exec, "ensure_built", lambda: pytest.fail("the overlap is refused first"))
    build = tmp_path / "scratch" / "build"
    build.mkdir(parents=True)
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "scratch", target_is_directory=True)
    for out in (tmp_path / "scratch", build, build / "deeper", linked):
        with pytest.raises(SystemExit) as stopped:
            parity.main(["--build", str(build), "--out", str(out)])
        assert stopped.value.code == 2
        assert "--out overlap" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        parity.main(["--out", str(parity.spec_load.DEFAULT_RUNES_DIR / "deeper")])
    assert "--out overlap" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        parity.main(["--out", str(tmp_path / "out"), "--alphabet", "qsPea"])
    assert "no such alphabet: qsPea" in capsys.readouterr().err


def test_a_link_under_the_directory_it_writes_does_not_reach_the_build(monkeypatch, tmp_path, capsys):
    """The tool refuses a link in the place of a directory it empties, and one deeper goes without what it leads to."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(parity, "live", lambda _build, work: iter(assert_empty(work)))
    build, out = tmp_path / "build", tmp_path / "out"
    build.mkdir()
    (build / "kept").write_text("kept")

    def assert_empty(work):
        assert list(work.iterdir()) == []
        return []

    asked = ["--build", str(build), "--out", str(out)]
    out.mkdir()
    (out / "live").symlink_to(build, target_is_directory=True)
    with pytest.raises(SystemExit):
        parity.main(asked)
    assert str(build) in capsys.readouterr().err
    (out / "live").unlink()
    (out / "live").mkdir()
    (out / "live" / "live-python").symlink_to(build, target_is_directory=True)
    assert parity.main(asked) == 0
    assert (build / "kept").read_text() == "kept"


def test_an_answer_outside_the_specification_is_refused():
    """What refuses one is what keeps a run whose walks did not happen from reading as a pass, so an answer with no red and a stage missing is refused as one with a key missing is."""
    whole = {
        **dict.fromkeys(parity.ANSWER_KEYS),
        "format": parity.ANSWER_FORMAT,
        "stages": dict.fromkeys(parity.STAGES, "passed"),
        "replaced": True,
        "summary": {},
        "pending": {},
    }
    red = dict(zip(parity.RED_KEYS, ("replay", None, None, "it broke", None), strict=True))
    stages = {**whole["stages"], "replay": "failed", "witnesses": "not run", "glyph_chain": "failed"}
    ended = {**whole, "red": red, "stages": stages, "summary": None, "pending": None}

    def decoded(answer, end="\n"):
        return parity.decode_answer((json.dumps(answer) + end).encode())

    assert decoded(whole) == whole
    assert decoded(ended) == ended
    outgoing = {**ended, "red": {**red, "stage": "outgoing"}, "stages": {**stages, "outgoing": "failed"}}
    assert decoded({**outgoing, "replaced": False})["replaced"] is False
    for changed in (
        {**whole, "replaced": False},
        {**ended, "replaced": False},
        outgoing,
        {**whole, "format": "other"},
        {**whole, "more": 1},
        {key: value for key, value in whole.items() if key != "peaks"},
        {**whole, "stages": {**whole["stages"], "shipped_order": "not run"}},
        {**whole, "stages": {key: value for key, value in whole["stages"].items() if key != "packing"}},
        {**whole, "summary": None},
        {**ended, "summary": {}},
        {**ended, "pending": {}},
        {**ended, "stages": {**stages, "replay": "refused"}},
        {**ended, "stages": {**stages, "replay": "not run"}},
        {**ended, "red": {**red, "class": "SystemExit"}},
        {**ended, "red": {"stage": "replay"}},
        [],
    ):
        with pytest.raises(parity.ParityError):
            decoded(changed)
    for end in ("", "\n\n"):
        with pytest.raises(parity.ParityError):
            decoded(whole, end)


def test_the_watchdog_reaches_the_run(one_run, tmp_path):
    """A run past its seconds or its memory is killed, and told as such rather than as a difference."""
    spec = parity.kernable()
    case = parity.Case("watched", spec, "run-1", gates_parity.digests(spec))
    run = functools.partial(parity.crate_side, case, tmp_path / "tables", tmp_path / "work")
    with pytest.raises(harness.Watched):
        run(seconds=0.01)
    with pytest.raises(harness.Watched):
        run(most_bytes=1000)
