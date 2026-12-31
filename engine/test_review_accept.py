"""Tests for the table-diff accept and the remake (`engine/review/accept.py`): each refusal of the accept, the dry run, which writes nothing, an `--apply`, which takes the snapshot, writes the pointer, empties the store under its lock beside a listening review server and tells the open tabs, `--retake`, the remake, over a stubbed export and build, in a git tree whose last commit to the pointer names the snapshot, and the install of a build's own snapshot that a pass runs in the remake's place, with the route it takes there.

The build is a real table build of the pipeline's mini fixture spec with the frozen mini bundle's font and a small kern table beside it, as engine/test_review_snapshot.py builds one; the corpus is a manifest written by hand, since the accept reads only its stamp, its human units, its after font and its `tables` component. The readiness check and the reload sent to the open tabs are stubbed.
"""

import contextlib
import fcntl
import functools
import gzip
import io
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import make_snapshot, snapshot_pointers, table_readings, table_runs, tree_copy
from engine.pipeline import build_lock, fingerprint, fixtures, row_delta, run_build, spec_load
from engine.pipeline import table as table_module
from engine.review import accept, accept_sweep, snapshot, snapshot_exec, status
from engine.review.store_lock import hold_flock, lock_path_for, store_lock
from engine.review.verdict_store import AUTOSAVE_NAME
from engine.test_review_kern_changes import kern_table
from engine.tools import artifact_cycle as ac
from engine.tools import (
    ams_program,
    cycle_paths,
    green_record,
    harfbuzz_source,
    skip_keys,
    store_guards,
    sweep_binary,
    write_meter,
)
from engine.tools import cycle_timings as ct

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
SPEC = fixtures.mini_spec()
# The mini spec narrowed to three runes: a build of either spec over the other's rows moves most rows.
NARROW = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
STAMP = "2026-11-26T09:00:00Z"
HUMAN = ["u-1AAAAAAAAAA", "u-1BBBBBBBBBB"]
READY = ({"checks": {"corpus": {"level": "ok", "detail": "present"}}}, True)


@pytest.fixture(autouse=True)
def _patient_with_other_workers(monkeypatch):
    """Let a dry run wait as long as it takes for the relink lock, where a user's gives up after two seconds: the first test of each worker that needs the binary builds it under that lock, and the workers take turns. The test of the short wait sets its own."""
    monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", sweep_binary.TIMEOUT)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("accept-build")
    table_runs.build_tables(SPEC, out, inputs="fp-accept")
    shutil.copyfile(MINI_FONT, out / "Senior-Regular.otf")
    (out / "kern.tsv").write_text("# kern table\nleading\tleading_side\n", encoding="utf-8")
    return out


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture
def repo(tmp_path, built):
    """A checkout's files the accept reads and writes: the served table-diff corpus's manifest, the store with an approving verdict on every human unit, and the snapshot home and pointer it writes."""
    _write_json(
        tmp_path / "engine" / "out" / "review" / "manifest.json",
        {
            "mode": "table-diff",
            "generated_at": STAMP,
            "human_unit_ids": HUMAN,
            "totals": {"units": 3},
            "baseline": {"commit": None, "taken_at": None, "digest": None, "present": False},
            "fonts": {"after": {"sha256": fingerprint.file_sha256(built / "Senior-Regular.otf")}},
            "inputs_fingerprint": {"tables": "fp-accept"},
            "font_changes": {"glyphs": {}, "kern": {}, "unshown": []},
        },
    )
    _store(tmp_path, [(unit, "approve") for unit in HUMAN])
    return tmp_path


def _store(root: Path, verdicts) -> None:
    _write_json(
        root / AUTOSAVE_NAME,
        {
            "format": "ams-review-verdicts/1",
            "manifest_generated_at": STAMP,
            "exported_at": STAMP,
            "verdicts": [{"unit": unit, "verdict": kind, "note": "", "at": STAMP} for unit, kind in verdicts],
        },
    )


def _run(root: Path, built: Path, **kwargs) -> int:
    kwargs.setdefault("readiness", lambda: READY)
    kwargs.setdefault("tell", lambda _store, _digest: False)
    kwargs.setdefault("spec", SPEC)
    return accept.run(
        store=root / AUTOSAVE_NAME,
        corpus=root / "engine" / "out" / "review",
        tables=built,
        home=root / "home",
        pointer=root / snapshot.POINTER_RELATIVE,
        **kwargs,
    )


def _untouched(root: Path, before: bytes) -> None:
    assert (root / AUTOSAVE_NAME).read_bytes() == before
    assert not (root / snapshot.POINTER_RELATIVE).exists()
    assert not (root / "home").exists() or snapshot.current(root / "home") is None


def test_the_accept_refuses_a_corpus_with_no_manifest(repo, built, capsys):
    """The accept refuses a corpus with no manifest that reads, dry run, apply and retake alike, and writes nothing."""
    manifest_path = repo / "engine" / "out" / "review" / "manifest.json"
    before = (repo / AUTOSAVE_NAME).read_bytes()
    manifest_path.unlink()
    for flags in ({}, {"apply": True}, {"apply": True, "retake": True}):
        assert _run(repo, built, **flags) == 1
        assert "has no manifest that reads" in capsys.readouterr().out
        _untouched(repo, before)


@pytest.mark.parametrize("case", ["not-ready", "other-font", "other-tables", "pass"])
def test_the_accept_refuses_while_the_corpus_is_not_ready_or_not_this_build_or_a_pass_runs(
    repo, built, capsys, case
):
    manifest_path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    kwargs: dict = {}
    if case == "not-ready":
        failing = {
            "checks": {
                "snapshot": {
                    "level": "fail",
                    "detail": "no snapshot",
                    "remedy": "make review-snapshot-remake",
                }
            }
        }
        kwargs["readiness"] = lambda: (failing, False)
    elif case == "other-font":
        _write_json(manifest_path, {**manifest, "fonts": {"after": {"sha256": "0" * 64}}})
    elif case == "other-tables":
        _write_json(manifest_path, {**manifest, "inputs_fingerprint": {"tables": "fp-other"}})
    before = (repo / AUTOSAVE_NAME).read_bytes()
    expected = {
        "not-ready": "blocking checks fail",
        "other-font": "after font is not",
        "other-tables": "built over other tables",
        "pass": "a pass holds",
    }[case]
    held = hold_flock(store_guards.pass_lock_path_for(repo / AUTOSAVE_NAME)) if case == "pass" else None
    try:
        if held is not None:
            held.__enter__()
        assert _run(repo, built, **kwargs) == 1
        assert expected in capsys.readouterr().out
        assert _run(repo, built, apply=True, **kwargs) == 1
        out = capsys.readouterr().out
        assert expected in out and "Nothing was written" in out
    finally:
        if held is not None:
            held.__exit__(None, None, None)
    _untouched(repo, before)


def test_the_accept_refuses_while_the_sweep_binary_cannot_answer_its_readiness(
    repo, built, tmp_path, capsys, monkeypatch
):
    """Readiness builds nothing, so with a binary older than its sources every row it computes fails as not checked, and the accept, dry run and `--apply` alike, refuses on them once, naming every blocking row with the one reason and the remedy, and writes nothing."""
    from engine.tools import verdict_ready

    ams_program.ensure_built()
    stale = tmp_path / "stale-stamp"
    stale.write_text("0" * 64 + "\n", encoding="utf-8")
    monkeypatch.setattr(ams_program, "record_path", lambda: stale)
    monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")
    monkeypatch.setattr(ams_program, "build_binary", lambda **_: pytest.fail("the accept built a program"))

    def readiness():
        return verdict_ready.readiness(
            with_server=False,
            repo_root=repo,
            review_dir=repo / "engine" / "out" / "review",
            build_out=built,
            autosave_path=repo / AUTOSAVE_NAME,
            cycle_summary_path=repo / "engine" / "out" / "cycle_summary.json",
        )

    before = (repo / AUTOSAVE_NAME).read_bytes()
    refusal = (
        "`make verdict-ready`'s blocking checks fail, so the corpus may not show the build the accept would take: "
        f"{', '.join(status.BLOCKING)}: Not checked: the sweep binary at {ams_program.BINARY} is not the one its "
        "sources build. (remedy: make ams)"
    )
    assert _run(repo, built, readiness=readiness) == 1
    out = capsys.readouterr().out
    assert f"ERROR: --apply would refuse: {refusal}." in out
    assert "ERROR: the dry run cannot read the store or list the writes" in out
    assert _run(repo, built, apply=True, readiness=readiness) == 1
    assert capsys.readouterr().out == f"ERROR: {refusal}. Nothing was written.\n"
    _untouched(repo, before)


def test_the_dry_run_waits_on_a_build_of_the_sweep_binary_only_briefly(
    repo, built, tmp_path, capsys, monkeypatch
):
    """A dry run builds nothing, so while a build holds the relink lock it waits `sweep_binary.BUSY_WAIT_SECONDS`, as readiness does, then says it cannot read the store or list the writes until the build ends, exits 1 and writes nothing, rather than waiting on the build without limit."""
    lock = tmp_path / "relink.lock"
    monkeypatch.setattr(ams_program, "LOCK_PATH", lock)
    monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(ams_program, "build_binary", lambda **_: pytest.fail("the dry run built a program"))
    before = (repo / AUTOSAVE_NAME).read_bytes()
    with lock.open("w") as building:
        fcntl.flock(building, fcntl.LOCK_EX)
        started = time.monotonic()
        assert _run(repo, built) == 1
        assert time.monotonic() - started < 10
    out = capsys.readouterr().out
    assert "the sweep binary that reads the store and plans the writes is being built" in out
    assert (
        f"ERROR: the dry run cannot read the store or list the writes: a build of the sweep binary holds {lock}; "
        "wait for the sweep binary's build to end; a dry run builds nothing."
    ) in out
    _untouched(repo, before)


def _swap_font(tables: Path) -> None:
    """Puts another font in the build, as a build run beside the accept does."""
    font = TTFont(tables / "Senior-Regular.otf")
    font["head"].fontRevision = 9.5  # pyright: ignore[reportAttributeAccessIssue]
    font.save(tables / "Senior-Regular.otf")


def _swap_tables(tables: Path) -> None:
    """Puts the tables of a build stamped from other sources in the build's place."""
    table_runs.build_tables(SPEC, tables, inputs="fp-landed")


@pytest.mark.parametrize("swap", [_swap_font, _swap_tables])
@pytest.mark.parametrize("moment", ["sweep", "section"])
def test_the_accept_refuses_a_build_that_changed_while_it_ran(
    repo, built, tmp_path, capsys, monkeypatch, moment, swap
):
    """The pass lock keeps no bare build out, so the corpus is matched with the build again once the sweep, which takes minutes, is done, and the snapshot is compared with the corpus before it is installed. A build that changes in the sweep or after it is refused, with the accepted snapshot, the pointer and the store as they were, and the refusal says what to run; the same accept over a build that stays is taken."""
    tables = tmp_path / "moving-build"
    tree_copy.copytree(built, tables)
    home = repo / "home"
    accepted = snapshot.take(built, home, spec=SPEC)
    before = (repo / AUTOSAVE_NAME).read_bytes()
    unswept = accept_sweep.Outcome(repo / "var" / "review" / "accept-sweep.json", None, swept=False)
    real = accept.accept_apply

    def sweep(run=True):
        if moment == "sweep":
            swap(tables)
        return unswept

    def section(**arguments):
        if moment == "section":
            swap(tables)
        return real(**arguments)

    monkeypatch.setattr(accept, "accept_apply", section)
    assert _run(repo, tables, apply=True, sweep=sweep) == 1
    out = capsys.readouterr().out
    assert "Nothing was written." in out and "make artifact-cycle" in out
    expected = {
        ("sweep", _swap_font): "the corpus's after font is not",
        ("sweep", _swap_tables): "the corpus was built over other tables",
        (
            "section",
            _swap_font,
        ): "the build changed while the accept ran: its font is not what the corpus shows",
        (
            "section",
            _swap_tables,
        ): "the build changed while the accept ran: its tables are not what the corpus shows",
    }[moment, swap]
    assert expected in out
    assert (repo / AUTOSAVE_NAME).read_bytes() == before
    assert not (repo / snapshot.POINTER_RELATIVE).exists()
    assert snapshot.current(home) == accepted.directory
    assert sorted(path.name for path in home.iterdir()) == sorted(["current", accepted.directory.name])
    assert not (repo / "var" / "keep").exists()
    monkeypatch.setattr(accept, "accept_apply", real)
    assert _run(repo, built, apply=True, sweep=lambda run=True: unswept) == 0


@pytest.mark.parametrize("swap", [_swap_font, _swap_tables])
def test_a_retake_refuses_a_build_that_changed_after_its_check(
    repo, built, tmp_path, capsys, monkeypatch, swap
):
    """A retake accepts what no corpus shows, so it holds the snapshot to the build it checked against the sources: one that changes in the check or after it is refused with nothing written, and the same retake over a build that stays is taken."""
    before = (repo / AUTOSAVE_NAME).read_bytes()
    real = accept.accept_apply
    for moment in ("check", "section"):
        tables = tmp_path / f"moving-build-{moment}"
        tree_copy.copytree(built, tables)

        def move(when, tables=tables, moment=moment):
            if when == moment:
                swap(tables)
            return True

        def section(move=move, **arguments):
            move("section")
            return real(**arguments)

        monkeypatch.setattr(accept, "accept_apply", section)
        stamped = functools.partial(lambda move, _tables: move("check"), move)
        assert _run(repo, tables, apply=True, retake=True, stamped=stamped) == 1
        out = capsys.readouterr().out
        what = "font" if swap is _swap_font else "tables"
        assert f"the build changed while the retake ran: its {what} " in out and "Nothing was written." in out
        assert (repo / AUTOSAVE_NAME).read_bytes() == before
        assert not (repo / snapshot.POINTER_RELATIVE).exists() and snapshot.current(repo / "home") is None
    monkeypatch.setattr(accept, "accept_apply", real)
    assert _run(repo, built, apply=True, retake=True, stamped=lambda _tables: True) == 0


@pytest.fixture
def green_build(monkeypatch, tmp_path, built):
    """The build's own directory, holding `built`, under a green record and a Stage A record of the sources; what it returns edits the sources or the records."""
    tables = tmp_path / "build"
    tree_copy.copytree(built, tables)
    lines = {
        "glyph_data/runes/qsTea.yaml": "t1",
        f"glyph_data/runes/qsTea.yaml{fingerprint.KERN_LINE_SUFFIX}": "k1",
    }
    store = tmp_path / "build-green.json"
    stage: dict[str, bool] = {"current": True}
    green_record.record_green(store, "fp", files=dict(lines))
    monkeypatch.setattr(cycle_paths, "BUILD_OUT", tables)
    monkeypatch.setattr(cycle_paths, "BUILD_GREEN", store)
    monkeypatch.setattr(skip_keys, "stage_a_current", lambda root: stage["current"])
    monkeypatch.setattr(skip_keys, "run_build_skip_files", lambda root: dict(lines))
    return tables, store, lines, stage


UNSETTLED = {
    "a red build": "did not pass over the sources on disk",
    "a killed build": "no green build stands",
    "no green": "no green build stands",
    "a kern edit": "a kern line or the font's data moved",
}


def _unsettle(green_build, how: str) -> None:
    _tables, store, lines, stage = green_build
    if how == "a red build":
        stage["current"] = False
    elif how == "a killed build":
        green_record.mark_artifacts_replaced(store)
    elif how == "no green":
        store.unlink()
    else:
        lines[f"glyph_data/runes/qsTea.yaml{fingerprint.KERN_LINE_SUFFIX}"] = "k2"


@pytest.mark.parametrize("how", UNSETTLED)
def test_a_retake_and_a_take_by_hand_refuse_a_build_no_green_run_left_whole(repo, green_build, capsys, how):
    """The tables' stamp is the sources' in each case, over a font that may be another build's."""
    tables, before = green_build[0], (repo / AUTOSAVE_NAME).read_bytes()
    _unsettle(green_build, how)
    assert _run(repo, tables, apply=True, retake=True, stamped=lambda _tables: True) == 1
    assert UNSETTLED[how] in capsys.readouterr().out
    _untouched(repo, before)
    with pytest.raises(SystemExit, match=UNSETTLED[how]):
        snapshot.main(["take", "--tables", str(tables), "--home", str(repo / "home")])
    assert snapshot.current(repo / "home") is None


def _a_run_can_write(tables: Path) -> bool:
    """Whether a run could take the lock on the build to write it."""
    with build_lock.lock_path(tables).open("a") as other:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


@pytest.mark.parametrize("apply", [False, True])
def test_a_retake_checks_the_build_while_no_run_can_write_it(repo, green_build, monkeypatch, apply):
    """A build that is still going has marked the green and replaced files, so a check made beside it would say that the last run did not pass. The lock is free again by the time the pass lock is asked for, which a build's own cycle may hold."""
    tables = green_build[0]
    writable: dict[str, bool] = {}

    def noting(name, real):
        def call(*args, **named):
            writable[name] = _a_run_can_write(tables)
            return real(*args, **named)

        return call

    monkeypatch.setattr(accept, "build_marks", noting("build_marks", accept.build_marks))
    monkeypatch.setattr(store_guards, "pass_lock", noting("pass_lock", store_guards.pass_lock))
    stamped, settled = noting("stamped", lambda _tables: True), noting("settled", accept.unsettled)
    assert _run(repo, tables, apply=apply, retake=True, stamped=stamped, settled=settled) == 0
    checks = {"build_marks": False, "stamped": False, "settled": False}
    assert writable == checks | ({"pass_lock": True} if apply else {})


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_snapshot_is_taken_while_no_run_can_write_the_build(repo, green_build, monkeypatch, by_hand):
    tables = green_build[0]
    held: list[bool] = []
    where, name = (snapshot, "take") if by_hand else (accept, "accept_apply")
    real = getattr(where, name)

    def taking(*args, **named):
        held.append(not _a_run_can_write(tables))
        return real(*args, **({"spec": SPEC} | named))

    monkeypatch.setattr(where, name, taking)
    if by_hand:
        snapshot.main(["take", "--tables", str(tables), "--home", str(repo / "home")])
    else:
        assert _run(repo, tables, apply=True, retake=True, stamped=lambda _tables: True) == 0
    assert held == [True] and snapshot.current(repo / "home") is not None


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("moved", ["font", "tables", "corpus"])
def test_the_corpus_and_the_build_are_matched_again_after_the_sweep(
    repo, built, tmp_path, capsys, apply, moved
):
    """The sweep takes minutes, in which a bare build can change the build or a pass land another corpus, so the dry run, whose answer is what `--apply` would do, and `--apply` both read the corpus and match it with the build once it is done."""
    tables = tmp_path / "moving-build"
    tree_copy.copytree(built, tables)
    path = repo / "engine" / "out" / "review" / "manifest.json"
    unswept = accept_sweep.Outcome(repo / "var" / "review" / "accept-sweep.json", None, swept=False)
    snapshot.take(built, repo / "home", spec=SPEC)

    def sweep(run=True):
        if moved == "corpus":
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["fonts"]["after"]["sha256"] = "0" * 64
            _write_json(path, manifest)
        else:
            {"font": _swap_font, "tables": _swap_tables}[moved](tables)
        return unswept

    assert _run(repo, tables, apply=apply, sweep=sweep) == 1
    out = capsys.readouterr().out
    refusal = {"tables": "the corpus was built over other tables"}.get(
        moved, "the corpus's after font is not"
    )
    assert f"ERROR: {'' if apply else '--apply would refuse: '}{refusal}" in out


@pytest.mark.parametrize("verdict", [None, "skip", "reject", "neither"])
def test_the_accept_refuses_while_a_human_unit_is_blank_skipped_rejected_or_neither(
    repo, built, capsys, verdict
):
    _store(repo, [(HUMAN[0], "approve")] + ([(HUMAN[1], verdict)] if verdict is not None else []))
    before = (repo / AUTOSAVE_NAME).read_bytes()
    assert _run(repo, built, apply=True) == 1
    out = capsys.readouterr().out
    assert f"1 {verdict or 'blank'}" in out and "of the corpus's 2 human units" in out
    _untouched(repo, before)


@pytest.mark.parametrize("apply", [False, True])
@pytest.mark.parametrize("retake", [False, True])
def test_a_build_without_its_table_is_refused(repo, built, tmp_path, capsys, apply, retake):
    """The accept and the retake, dry run and apply alike, refuse a build that lacks its table: it has no stamp, so it is neither the corpus's nor this tree's, and the refusal names what mends it."""
    tables = tmp_path / "bare-build"
    tree_copy.copytree(built, tables)
    for path in tables.glob(f"*{table_module.TABLE}*"):
        path.unlink()
    before = (repo / AUTOSAVE_NAME).read_bytes()
    how = (
        {"retake": True, "stamped": lambda build: snapshot.tables_stamp(build) == "fp-accept"}
        if retake
        else {}
    )
    assert _run(repo, tables, apply=apply, **how) == 1
    out = capsys.readouterr().out
    said = "do not carry the stamp" if retake else "was built over other tables than"
    assert str(tables) in out and said in out and "make artifact-cycle" in out
    _untouched(repo, before)


def test_the_dry_run_prints_what_the_apply_writes_and_writes_nothing(repo, built, capsys):
    before = (repo / AUTOSAVE_NAME).read_bytes()
    assert _run(repo, built) == 0
    out = capsys.readouterr().out
    assert (
        "--apply would:" in out
        and "take a snapshot of" in out
        and "write an empty verdicts-autosave.json" in out
    )
    assert "dropping its 2 verdicts" in out and "ERROR" not in out
    _untouched(repo, before)


def test_the_accept_says_how_many_kerning_changes_are_not_approved_and_takes_them(repo, built, capsys):
    """A kern change takes no verdict, so the dry run and the apply alike only say how many are not approved, and once the accept is written none is left."""
    table = built / "kern.tsv"
    found = table.read_text()
    try:
        table.write_text(kern_table({("a", "b"): 0}))
        assert _run(repo, built, apply=True) == 0
        table.write_text(kern_table({("a", "b"): -1, ("a", "c"): 0}))
        _store(repo, [(unit, "approve") for unit in HUMAN])
        capsys.readouterr()
        for flags in ({}, {"apply": True}):
            assert _run(repo, built, **flags) == 0
            assert capsys.readouterr().out.startswith(
                "NOTE: 1 kerning change, 1 not approved; the accept takes"
            )
        _store(repo, [(unit, "approve") for unit in HUMAN])
        assert _run(repo, built) == 0
        assert "kerning" not in capsys.readouterr().out
    finally:
        table.write_text(found)


RETAKE = {"retake": True, "stamped": lambda _tables: True}


@pytest.mark.parametrize("flags", [{}, {"apply": True}, RETAKE, {"apply": True, **RETAKE}])
def test_the_accept_prints_what_differs_that_no_unit_shows(repo, built, capsys, flags):
    """The dry run and the apply, of an accept and of a retake, alike count and print each line of the manifest's `font_changes.unshown`, which the accept takes with the units, and say so where a corpus has no such list; with nothing listed they say nothing of it."""
    path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert _run(repo, built) == 0
    assert "no unit shows" not in capsys.readouterr().out
    manifest["font_changes"]["unshown"] = ["the gasp table is gone", "OS/2 version: 3 -> 4"]
    _write_json(path, manifest)
    assert _run(repo, built, **flags) == 0
    out = capsys.readouterr().out
    assert "accept with the units 2 differences between the fonts that no unit shows:" in out
    assert "  the gasp table is gone\n" in out and "  OS/2 version: 3 -> 4\n" in out


def test_a_retake_over_another_font_than_the_corpus_shows_says_its_lines_are_not_the_builds(
    repo, built, capsys
):
    path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["fonts"]["after"]["sha256"] = "0" * 64
    manifest["font_changes"]["unshown"] = ["the gasp table is gone"]
    _write_json(path, manifest)
    assert _run(repo, built, **RETAKE) == 0
    out = capsys.readouterr().out
    assert "which this corpus does not list, since it shows another font than the build's" in out
    assert "the gasp table is gone" not in out


def test_the_dry_run_says_when_a_corpus_does_not_list_what_no_unit_shows(repo, built, capsys):
    path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    del manifest["font_changes"]
    _write_json(path, manifest)
    assert _run(repo, built) == 0
    assert "that no unit shows, which this corpus does not list" in capsys.readouterr().out


def test_a_current_that_names_nothing_refuses_the_accept_and_one_that_dangles_is_taken_past(
    repo, built, capsys
):
    """A `current` that names no snapshot directory's name is refused, by the dry run and the apply alike, with the binary's message naming the file and its mend, and nothing is written or deleted on its word. One that names a snapshot that is gone is taken past: the apply takes the snapshot, makes it current and deletes no other snapshot directory, since nothing says what the lost name kept, which the dry run says it will do."""
    home = repo / "home"
    home.mkdir()
    (home / snapshot.CURRENT_NAME).write_text("not a name\n", encoding="utf-8")
    store = (repo / AUTOSAVE_NAME).read_bytes()
    assert _run(repo, built) == 1
    out = capsys.readouterr().out
    assert f"ERROR: --apply would refuse: {home / snapshot.CURRENT_NAME} names no snapshot directory" in out
    assert _run(repo, built, apply=True) == 1
    out = capsys.readouterr().out
    assert "names no snapshot directory" in out and "Nothing was written" in out
    assert (repo / AUTOSAVE_NAME).read_bytes() == store and not (repo / snapshot.POINTER_RELATIVE).exists()
    assert (home / snapshot.CURRENT_NAME).read_text(encoding="utf-8") == "not a name\n"
    (home / snapshot.CURRENT_NAME).write_text("fedcba987654\n", encoding="utf-8")
    (home / "0123456789ab").mkdir()
    assert _run(repo, built) == 0
    out = capsys.readouterr().out
    assert "delete no other snapshot, since the current one, fedcba987654, is gone" in out
    assert _run(repo, built, apply=True) == 0
    capsys.readouterr()
    taken = snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE)
    assert taken is not None and snapshot.current(home) == home / taken["digest"][:12]
    assert (home / "0123456789ab").is_dir()


def test_an_accept_that_fails_after_it_installs_the_snapshot_says_what_is_installed_and_what_to_run(
    repo, built, tmp_path, capsys
):
    """The binary checks everything before it moves the snapshot in, so a take that refuses leaves the home as it was, and the accept says nothing was written. A failure after the move, here a pointer whose directory takes no new file, is no refusal that wrote nothing: the accept names the snapshot the home holds and the recovery that writes the pointer and the store. Here the readiness check is the snapshot row of `status.compute_status` alone, which fails while `current` names another snapshot than the pointer, so the plain rerun refuses; the recovery the accept names, the remake and then the accept, is followed to the end."""
    home = repo / "home"
    pointer = repo / snapshot.POINTER_RELATIVE
    _git(repo, "init", "-q")
    accepted = snapshot.take(built, home, spec=SPEC)
    snapshot_pointers.write_pointer(accepted, pointer)
    _git(repo, "add", str(snapshot.POINTER_RELATIVE))
    _git(repo, "commit", "-q", "-m", "accept")
    edited = tmp_path / "edited-build"
    tree_copy.copytree(built, edited)
    (edited / "kern.tsv").write_text("# an edited kern table\n", encoding="utf-8")

    def readiness():
        row = status.compute_status(
            repo,
            repo / "engine" / "out" / "review",
            edited,
            repo / AUTOSAVE_NAME,
            repo / "engine" / "out" / "cycle_summary.json",
            recompute_table_diff=lambda _root: {},
            pointer_path=pointer,
            snapshot_home=home,
        )["checks"]["snapshot"]
        return {"checks": {"snapshot": row}}, row["level"] != "fail"

    store = (repo / AUTOSAVE_NAME).read_bytes()
    pointed = pointer.read_bytes()
    broken = tmp_path / "broken-build"
    tree_copy.copytree(edited, broken)
    (broken / "kern.tsv").unlink()
    assert _run(repo, broken, apply=True, readiness=readiness) == 1
    out = capsys.readouterr().out
    assert f"{broken} has no kern.tsv" in out and "Nothing was written" in out
    assert snapshot.current(home) == accepted.directory

    pointer.parent.chmod(0o555)
    try:
        assert _run(repo, edited, apply=True, readiness=readiness) == 1
    finally:
        pointer.parent.chmod(0o755)
    out = capsys.readouterr().out
    new = snapshot.current(home)
    assert new is not None and new != accepted.directory and accepted.directory.is_dir()
    assert (
        f"the snapshot {new.name} is installed and current under {home}, but review-snapshot.json is not written"
        in out
    )
    assert (
        f"`make review-snapshot-remake` makes the accepted snapshot {accepted.directory.name} current again, "
        f"keeping {new.name} beside it, and `make review-accept ARGS=--apply` then keeps {new.name}"
    ) in out
    assert "Nothing was written" not in out
    assert (repo / AUTOSAVE_NAME).read_bytes() == store and pointer.read_bytes() == pointed
    assert _run(repo, edited, apply=True, readiness=readiness) == 1
    assert "(remedy: make review-snapshot-remake)" in capsys.readouterr().out
    remade = accept.remake(
        home=home,
        work=repo / "work",
        store=repo / AUTOSAVE_NAME,
        repo_root=repo,
        export=_no_build,
        build=_no_build,
    )
    assert remade == 0 and snapshot.current(home) == accepted.directory and new.is_dir()
    capsys.readouterr()
    assert _run(repo, edited, apply=True, readiness=readiness) == 0
    assert snapshot.current(home) == new and accepted.directory.is_dir()
    written = snapshot.read_pointer(pointer)
    assert written is not None and written["digest"][:12] == new.name
    assert json.loads((repo / AUTOSAVE_NAME).read_text(encoding="utf-8"))["verdicts"] == []


def test_a_retake_that_fails_after_it_installs_the_snapshot_runs_again_as_it_is(repo, built, capsys):
    """A retake checks no readiness, so after a failure past its take's install (a pointer whose directory takes no new file) the same retake runs again: its take finds the snapshot it installed, keeps it and writes the pointer and the store."""
    retake = dict(apply=True, retake=True, stamped=lambda _tables: True)
    pointer = repo / snapshot.POINTER_RELATIVE
    pointer.parent.chmod(0o555)
    try:
        assert _run(repo, built, **retake) == 1
    finally:
        pointer.parent.chmod(0o755)
    out = capsys.readouterr().out
    current = snapshot.current(repo / "home")
    assert current is not None and not pointer.exists()
    assert "`make review-accept ARGS='--apply --retake'` again keeps that snapshot and writes them" in out
    assert _run(repo, built, **retake) == 0
    assert snapshot.current(repo / "home") == current
    assert snapshot.read_pointer(pointer) is not None


def test_the_apply_takes_the_snapshot_writes_the_pointer_and_empties_the_store(repo, built, capsys):
    """The apply takes the snapshot, writes the pointer naming it, keeps the store as found, gzipped, and writes it empty, stamped for the corpus, and then tells the open review tabs to reload onto the empty store by the snapshot's digest."""
    store = repo / AUTOSAVE_NAME
    before = store.read_bytes()
    told: list[tuple[Path, str, list]] = []

    def tell(path: Path, digest: str) -> bool:
        told.append((path, digest, json.loads(path.read_text(encoding="utf-8"))["verdicts"]))
        return True

    assert _run(repo, built, apply=True, tell=tell) == 0
    out = capsys.readouterr().out
    current = snapshot.current(repo / "home")
    assert current is not None
    taken = snapshot.load(current)
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) == snapshot_pointers.pointer_record(taken)
    document = json.loads(store.read_text(encoding="utf-8"))
    assert document["manifest_generated_at"] == STAMP and document["verdicts"] == []
    assert "accepted" not in document and "cleared" not in document
    assert gzip.decompress((repo / accept.KEEP / accept.KEPT_STORE).read_bytes()) == before
    assert f"the snapshot {taken.digest[:12]} is current" in out
    assert told == [(store, taken.digest[:12], [])] and "the open review tabs reload onto it" in out


def test_the_apply_waits_for_a_writer_holding_the_store_s_lock_and_says_so(repo, built, capsys):
    """The section takes the store's lock, which the review server holds through each save, waiting for a writer that holds it and saying so once, and writes the store only once the lock is let go."""
    store = repo / AUTOSAVE_NAME
    held = store_lock(store, quiet=True)
    held.__enter__()
    released: list[float] = []
    waiting = f"waiting for the verdict store's lock ({lock_path_for(store)}); another writer holds it"
    said, ended = cast(io.StringIO, sys.stdout), threading.Event()

    def release() -> None:
        # The accept may first wait its turn for the program, so the lock goes a while after it says that it waits for it, not after a set time.
        # An accept that never says so would wait for the lock without end, so the lock goes then too, and the count of the line fails the test.
        deadline = time.monotonic() + 300
        while waiting not in said.getvalue() and time.monotonic() < deadline and not ended.wait(0.05):
            pass
        time.sleep(0.5)
        released.append(time.time())
        held.__exit__(None, None, None)

    releasing = threading.Thread(target=release, daemon=True)
    releasing.start()
    try:
        assert _run(repo, built, apply=True) == 0
    finally:
        ended.set()
        releasing.join()
    assert capsys.readouterr().out.count(waiting) == 1
    assert released and store.stat().st_mtime >= released[0] - 0.05
    assert json.loads(store.read_text(encoding="utf-8"))["verdicts"] == []


@pytest.mark.parametrize("flags", ["dry", "apply", "retake"])
def test_a_store_the_binary_does_not_read_refuses_the_accept_and_is_left_as_found(repo, built, capsys, flags):
    """A store file no writer writes (here a JSON list), which the review server reads as no store, refuses the dry run, the apply and the retake alike with the binary's line, and nothing is written, so the accept never empties a store it cannot keep as found."""
    (repo / AUTOSAVE_NAME).write_bytes(b"[]\n")
    arguments = {
        "dry": {},
        "apply": {"apply": True},
        "retake": {"apply": True, "retake": True, "stamped": lambda _tables: True},
    }[flags]
    assert _run(repo, built, **arguments) == 1
    out = capsys.readouterr().out
    assert f"the store {repo / AUTOSAVE_NAME} does not read as an ams-review-verdicts/1 store" in out
    assert "the accept refuses a store it does not read so that it never empties one" in out
    _untouched(repo, b"[]\n")


def test_the_open_tabs_are_told_only_while_this_checkouts_server_listens(tmp_path, monkeypatch):
    """`tell_open_tabs` sends `ams:store/<digest>` to livereload's /forcereload only while a review server listens that may write the store (`store_guards.serves`), and returns whether the server took it."""
    from engine.tools import review_server

    sent: list[str] = []
    monkeypatch.setattr(review_server, "force_reload", lambda path: sent.append(path) or True)
    monkeypatch.setattr(store_guards, "serves", lambda _store: False)
    assert accept.tell_open_tabs(tmp_path / AUTOSAVE_NAME, "95eaed0f44db") is False and sent == []
    monkeypatch.setattr(store_guards, "serves", lambda _store: True)
    assert accept.tell_open_tabs(tmp_path / AUTOSAVE_NAME, "95eaed0f44db") is True
    assert sent == ["ams:store/95eaed0f44db"]


def test_a_retake_skips_the_verdicts_and_the_readiness_and_names_the_span_it_accepts_unreviewed(
    repo, built, capsys
):
    _store(repo, [(HUMAN[0], "reject")])
    failing = {"checks": {"snapshot": {"level": "fail", "detail": "another format", "remedy": "retake"}}}
    assert (
        _run(
            repo,
            built,
            apply=True,
            retake=True,
            readiness=lambda: (failing, False),
            stamped=lambda _tables: False,
        )
        == 1
    )
    assert "do not carry the stamp the sources on disk give" in capsys.readouterr().out
    assert (
        _run(
            repo,
            built,
            apply=True,
            retake=True,
            readiness=lambda: (failing, False),
            stamped=lambda _tables: True,
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "--retake accepts unreviewed every change since no snapshot" in out
    assert "2 of them human units, 2 not accepted" in out
    assert snapshot.current(repo / "home") is not None


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def pointed(tmp_path, built):
    """A git tree whose last commit to the pointer names the snapshot of the mini build, taken in a home of its own."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    taken = snapshot.take(built, tmp_path / "original", spec=SPEC)
    (root / "engine").mkdir()
    snapshot_pointers.write_pointer(taken, root / snapshot.POINTER_RELATIVE)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "accept")
    return root, taken


def _remake(
    root: Path,
    home: Path,
    built: Path,
    source: Path | None = None,
    *,
    pass_held: bool = False,
    build: Callable[[Path, Path, Path], None] | None = None,
) -> int:
    """Run the remake with an export that makes an empty tree and `build`, by default a build that takes a snapshot of `source`, the mini build unless another is named, as the tree's own build and snapshot would."""

    def export(_revision: str, tree: Path) -> None:
        tree.mkdir(parents=True)

    def take(_tree: Path, _out: Path, scratch_home: Path) -> None:
        snapshot.take(source or built, scratch_home, spec=SPEC)

    return accept.remake(
        home=home,
        work=root / "work",
        store=root / AUTOSAVE_NAME,
        repo_root=root,
        export=export,
        build=build or take,
        pass_held=pass_held,
    )


def test_a_remake_under_a_pass_that_holds_the_lock_takes_none(pointed, built, tmp_path, capsys):
    """A cycle pass that starts with the remake holds the pass lock itself, which a remake refuses while anyone holds it. Told the caller holds it (`pass_held`), the remake installs the snapshot without taking it."""
    root, taken = pointed
    with hold_flock(store_guards.pass_lock_path_for(root / AUTOSAVE_NAME)):
        assert _remake(root, tmp_path / "refused", built) == 1
        assert "a pass holds" in capsys.readouterr().out
        assert _remake(root, tmp_path / "home", built, pass_held=True) == 0
    current = snapshot.current(tmp_path / "home")
    assert current is not None and snapshot.load(current).digest == taken.digest


def test_a_pass_finds_the_accepted_snapshot_missing_only_where_a_remake_can_install_it(
    pointed, built, tmp_path
):
    """The machine lacks the accepted snapshot when none is current, or another one is, and a remake can install it only while the pointer on disk is the committed one, since the remake builds that commit."""
    root, taken = pointed
    home = tmp_path / "home"
    commit = _git(root, "rev-parse", "HEAD")
    assert ac.missing_accepted_snapshot(root, home) == (taken.digest, commit)
    assert _remake(root, home, built) == 0
    assert ac.missing_accepted_snapshot(root, home) is None
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    another = snapshot.take(other, home, spec=SPEC)
    assert ac.missing_accepted_snapshot(root, home) == (taken.digest, commit)
    snapshot_pointers.write_pointer(another, root / snapshot.POINTER_RELATIVE)
    assert ac.missing_accepted_snapshot(root, home) is None
    assert ac.missing_accepted_snapshot(root, tmp_path / "empty-home") is None
    (root / snapshot.POINTER_RELATIVE).unlink()
    assert ac.missing_accepted_snapshot(root, home) is None


def test_a_pass_remakes_a_missing_accepted_snapshot_under_its_own_lock_and_a_dry_run_only_says_so(
    monkeypatch, capsys
):
    """A pass on a machine that lacks the accepted snapshot, on the remake's route (`artifact_cycle.ROUTE_REMAKE`), runs the remake of the pointer's commit, telling it the pass lock is held; a dry run names what a pass would do and builds nothing; a machine that has the snapshot, and the engine suite's switch, run no remake."""
    remakes: list[dict] = []
    monkeypatch.setattr(accept, "remake", lambda **arguments: remakes.append(arguments) or 0)
    monkeypatch.setattr(ac, "missing_accepted_snapshot", lambda **_: ("d" * 64, "c" * 40))
    ac.install_accepted_snapshot()
    assert remakes == [] and capsys.readouterr().out == ""
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None: ac.ROUTE_REMAKE)
    ac.install_accepted_snapshot(dry_run=True)
    assert remakes == []
    assert "a pass first remakes it from a build of cccccccccccc" in capsys.readouterr().out
    ac.install_accepted_snapshot()
    assert remakes == [{"revision": "c" * 40, "pass_held": True}]
    assert "lacks the accepted snapshot, dddddddddddd" in capsys.readouterr().out
    monkeypatch.setattr(accept, "remake", lambda **arguments: 1)
    ac.install_accepted_snapshot()
    assert "the pass goes on without it" in capsys.readouterr().out
    monkeypatch.setattr(ac, "missing_accepted_snapshot", lambda **_: None)
    monkeypatch.setattr(accept, "remake", lambda **arguments: remakes.append(arguments) or 0)
    ac.install_accepted_snapshot()
    assert len(remakes) == 1 and capsys.readouterr().out == ""


def _no_build(*_arguments) -> None:
    pytest.fail("the remake exported or built")


def test_a_remake_and_a_pass_install_past_a_current_that_dangles_and_delete_nothing(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A `current` naming a snapshot that is gone leaves the machine without the accepted one, so the remake, run alone or as a pass's first act (`artifact_cycle.install_accepted_snapshot`), builds and installs it and deletes no other snapshot directory, since nothing says what the lost name kept."""
    root, taken = pointed
    home = tmp_path / "home"
    home.mkdir()
    (home / snapshot.CURRENT_NAME).write_text("fedcba987654\n", encoding="utf-8")
    (home / "0123456789ab").mkdir()
    assert _remake(root, home, built) == 0
    out = capsys.readouterr().out
    assert "fedcba987654, is gone, so the install deletes no other snapshot" in out
    assert snapshot.current(home) == home / taken.digest[:12] and (home / "0123456789ab").is_dir()
    pass_home = tmp_path / "pass-home"
    pass_home.mkdir()
    (pass_home / snapshot.CURRENT_NAME).write_text("fedcba987654\n", encoding="utf-8")
    (pass_home / "0123456789ab").mkdir()
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None: ac.ROUTE_REMAKE)
    monkeypatch.setattr(ac, "ROOT", root)
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", pass_home)
    remake = accept.remake

    def remake_here(**arguments):
        def export(_revision: str, tree: Path) -> None:
            tree.mkdir(parents=True)

        def build(_tree: Path, _out: Path, scratch_home: Path) -> None:
            snapshot.take(built, scratch_home, spec=SPEC)

        return remake(
            home=pass_home,
            work=root / "work",
            store=root / AUTOSAVE_NAME,
            repo_root=root,
            export=export,
            build=build,
            **arguments,
        )

    monkeypatch.setattr(accept, "remake", remake_here)
    assert ac.install_accepted_snapshot() is None
    assert snapshot.current(pass_home) == pass_home / taken.digest[:12]
    assert (pass_home / "0123456789ab").is_dir()
    assert [(line["check"], line["outcome"]) for line in ct.load_checks(ct.JOURNAL)] == [
        ("snapshot-remake", "green")
    ] * 2


def test_a_remake_and_a_pass_refuse_a_current_that_names_nothing_before_any_build(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A `current` that names no snapshot directory's name is refused before the export and the build, by the remake with one line and a non-zero exit, and by a pass, which stops before it plans with the refusal its driver prints, the dry run included, so no build runs that would end in a refused install."""
    root, _taken = pointed
    home = tmp_path / "home"
    home.mkdir()
    (home / snapshot.CURRENT_NAME).write_bytes(b"0123456789ab\xff\n")
    before = sorted(path.name for path in home.iterdir())
    result = accept.remake(
        home=home,
        work=root / "work",
        store=root / AUTOSAVE_NAME,
        repo_root=root,
        export=_no_build,
        build=_no_build,
    )
    out = capsys.readouterr().out
    assert result == 1 and out.count("\n") == 1
    assert out.startswith(f"ERROR: {home / snapshot.CURRENT_NAME} is not UTF-8; point it at")
    assert sorted(path.name for path in home.iterdir()) == before and not (root / "work").exists()
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(ac, "ROOT", root)
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", home)
    monkeypatch.setattr(accept, "remake", lambda **_: pytest.fail("the pass ran the remake"))
    for dry_run in (False, True):
        refusal = ac.install_accepted_snapshot(dry_run=dry_run)
        assert isinstance(refusal, str) and "is not UTF-8" in refusal
    assert ac.heavy_stages(None) == []


def test_a_dry_run_pass_asks_about_the_accepted_snapshot_without_the_sweep_binary(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A dry run builds nothing, the program included: whether this machine lacks the accepted snapshot is answered from the current snapshot's record, its digest being the pointer's, and so is whether a pass would start with the remake (`artifact_cycle.heavy_stages`)."""
    root, taken = pointed
    home = tmp_path / "home"
    assert _remake(root, home, built) == 0
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    another = snapshot.take(other, tmp_path / "another", spec=SPEC)
    capsys.readouterr()
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None: ac.ROUTE_REMAKE)
    monkeypatch.setattr(ac, "ROOT", root)
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", home)
    monkeypatch.setattr(ams_program, "_BUILT", False)
    monkeypatch.setattr(ams_program, "build_binary", lambda **_: pytest.fail("the dry run built the binary"))
    monkeypatch.setattr(snapshot, "load", lambda *_, **__: pytest.fail("the dry run ran the binary"))
    assert ac.install_accepted_snapshot(dry_run=True) is None
    assert capsys.readouterr().out == "" and ac.heavy_stages(None) == []
    tree_copy.copytree(another.directory, home / another.directory.name)
    (home / snapshot.CURRENT_NAME).write_text(another.directory.name + "\n", encoding="utf-8")
    assert ac.install_accepted_snapshot(dry_run=True) is None
    assert (
        f"lacks the accepted snapshot, {taken.digest[:12]}; a pass first remakes it"
        in capsys.readouterr().out
    )
    assert ac.heavy_stages(None) == ["the accepted snapshot's remake"]


def _windows_base(tables: Path) -> Path:
    return tables / row_delta.base_name(table_module.WINDOWS_OUTPUT, 0)


def _with_table_digest(tables: Path, digest: str) -> None:
    """Rewrite the windows head under `tables` to record `digest` as its table digest, as a head whose rows give another would."""
    path = table_module.windows_head_path(tables)
    head = json.loads(path.read_text(encoding="utf-8"))
    head["stamps"][table_module.TABLE_DIGEST_STAMP] = digest
    path.write_text(json.dumps(head), encoding="utf-8")


@pytest.fixture
def pass_lacking(pointed, built, tmp_path, monkeypatch):
    """A pass on a machine that lacks the accepted snapshot, the one `pointed` names, with a copy of the mini build as engine/out/build, the green build of the sources on disk (`accept.built_refusal`), an empty snapshot home, and the remake recording each call it gets in place of a build. Yields the repo, the accepted snapshot, the build, the home and the remakes."""
    root, taken = pointed
    tables, home = tmp_path / "build", tmp_path / "home"
    tree_copy.copytree(built, tables)
    remakes: list[dict] = []
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(cycle_paths, "BUILD_OUT", tables)
    monkeypatch.setattr(ac, "ROOT", root)
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", home)
    monkeypatch.setattr(accept, "built_refusal", lambda _tables: None)
    monkeypatch.setattr(
        accept, "install_built", functools.partial(accept.install_built, spec=SPEC, work=tmp_path / "work")
    )
    monkeypatch.setattr(accept, "remake", lambda **arguments: remakes.append(arguments) or 0)
    return root, taken, tables, home, remakes


def test_a_pass_installs_the_snapshot_of_engine_out_build_when_it_is_the_accepted_one_with_no_remake(
    pass_lacking, monkeypatch, capsys
):
    """A pass whose engine/out/build is a green build of the sources on disk takes its snapshot before it plans, holding the build's lock as a reader while it checks and takes it, and installs it when its digest is the pointer's and its windows rows give the table digest its record holds, with no export and no build; the snapshot's windows parts are hard links to the build's, the scratch directory is gone, and the journal holds one green `snapshot-install` line."""
    root, taken, tables, home, remakes = pass_lacking
    read: list[Path] = []
    reading = snapshot.reading

    @contextlib.contextmanager
    def reading_here(tables_dir):
        read.append(tables_dir)
        with reading(tables_dir):
            yield

    monkeypatch.setattr(snapshot, "reading", reading_here)
    assert ac.snapshot_route(taken.digest, "c" * 40) == ac.ROUTE_BUILT
    assert ac.install_accepted_snapshot() is None
    out = capsys.readouterr().out
    assert f"so this pass first takes a snapshot of {tables}" in out
    assert f"Installed the accepted snapshot, {taken.digest[:12]}, from {tables}" in out
    current = snapshot.current(home)
    assert remakes == [] and current is not None and snapshot.load(current).digest == taken.digest
    assert os.path.samefile(_windows_base(current / snapshot.WINDOWS_DIR), _windows_base(tables))
    assert not (root.parent / "work").exists()
    assert ac.missing_accepted_snapshot(root, home) is None
    assert read == [tables]
    assert [(line["check"], line["status"]) for line in ct.load_checks(ct.JOURNAL)] == [
        (accept.INSTALL_CHECK, "green")
    ]


@pytest.mark.parametrize("change", ["font", "kern", "table-digest", "flipped-part", "head-digest"])
def test_a_pass_remakes_the_accepted_snapshot_when_its_build_does_not_give_it(
    pass_lacking, tmp_path, capsys, change
):
    """A build whose font, kern table or table digest is not the accepted snapshot's gives another digest, and a windows part with a flipped byte, which the take checks by its size alone, or a head recording a table digest the rows do not give, under a pointer that names the snapshot of that head, fails the check of the rows on disk; each leaves the home as it was and runs the remake of the pointer's commit under the pass's lock."""
    root, taken, tables, home, remakes = pass_lacking
    if change == "font":
        font = bytearray((tables / snapshot.FONT_NAME).read_bytes())
        font[-1] ^= 0xFF
        (tables / snapshot.FONT_NAME).write_bytes(bytes(font))
    elif change == "kern":
        (tables / "kern.tsv").write_text("# kern table\nleading\tleading_other\n", encoding="utf-8")
    elif change == "table-digest":
        _with_table_digest(tables, "0" * 64)
    elif change == "flipped-part":
        base = _windows_base(tables)
        part = bytearray(base.read_bytes())
        part[len(part) // 2] ^= 0xFF
        base.unlink()
        base.write_bytes(bytes(part))
    else:
        _with_table_digest(tables, "0" * 64)
        lying = snapshot.take(tables, tmp_path / "lying", spec=SPEC)
        snapshot_pointers.write_pointer(lying, root / snapshot.POINTER_RELATIVE)
        _git(root, "commit", "-q", "-am", "accept a head the rows do not give")
        taken = lying
    commit = _git(root, "rev-parse", "HEAD")
    assert ac.install_accepted_snapshot() is None
    out = capsys.readouterr().out
    clause = {
        "font": f"is not installed (the snapshot of {tables} is ",
        "kern": f"is not installed (the snapshot of {tables} is ",
        "table-digest": f"is not installed (the snapshot of {tables} is ",
        "flipped-part": "do not read",
        "head-digest": "give the table digest",
    }[change]
    assert clause in out and f"remakes the accepted snapshot from a build of {commit[:12]}" in out
    assert remakes == [{"revision": commit, "pass_held": True}]
    assert snapshot.current(home) is None and not (tmp_path / "work").exists()


def test_a_home_that_already_holds_the_accepted_snapshot_s_directory_goes_to_the_remake(
    pass_lacking, tmp_path, capsys
):
    """A home that holds a directory under the accepted snapshot's name, here a copy of it with a windows part flipped at the same size and no `current`, is left to the remake on every route: the install, which would keep that directory and delete the snapshot it checked, takes no snapshot and says why, and a pass runs the remake in its place, before it plans and after its run_build alike, and never says it installed the snapshot from the build."""
    _root, taken, tables, home, remakes = pass_lacking
    held = home / taken.digest[: snapshot.DIGEST_NAME_LENGTH]
    shutil.copytree(taken.directory, held)
    base = _windows_base(held / snapshot.WINDOWS_DIR)
    part = bytearray(base.read_bytes())
    part[len(part) // 2] ^= 0xFF
    base.write_bytes(bytes(part))
    assert accept.install_built(taken.digest, tables=tables, home=home) == f"{home} already holds {held.name}"
    assert ac.snapshot_route(taken.digest, "c" * 40) == ac.ROUTE_REMAKE
    assert ac.install_accepted_snapshot() is None
    ac.install_built_snapshot(taken.digest, "c" * 40)
    out = capsys.readouterr().out
    assert "Installed the accepted snapshot" not in out
    assert f"is not installed ({home} already holds {held.name})" in out
    assert len(remakes) == 2 and all(arguments["pass_held"] for arguments in remakes)
    assert snapshot.current(home) is None and base.read_bytes() == bytes(part)
    assert not (tmp_path / "work").exists()


def test_a_build_the_sources_on_disk_do_not_stamp_or_no_green_run_left_is_not_taken(
    pointed, built, tmp_path, monkeypatch
):
    """`install_built` takes no snapshot of a build that is no green build of the sources on disk, or whose tables do not carry their stamp, or where that question raises, and says why, with the home as it was."""
    _root, taken = pointed
    home = tmp_path / "home"
    install = functools.partial(
        accept.install_built, taken.digest, tables=built, home=home, spec=SPEC, work=tmp_path / "work"
    )
    monkeypatch.setattr(accept, "unsettled", lambda _tables: "no green build stands")
    assert install() == "no green build stands"
    monkeypatch.setattr(accept, "unsettled", lambda _tables: None)
    monkeypatch.setattr(accept, "tables_current", lambda _tables: False)
    assert install() == f"the tables in {built} do not carry the stamp the sources on disk give"

    def unreadable(_tables):
        raise ValueError("a rune file does not parse")

    monkeypatch.setattr(accept, "tables_current", unreadable)
    assert "a rune file does not parse" in str(install())
    assert snapshot.current(home) is None
    monkeypatch.setattr(accept, "tables_current", lambda _tables: True)
    assert install() is None and snapshot.current(home) == home / taken.digest[:12]


def test_the_route_waits_for_the_pass_s_build_only_where_the_tree_holds_the_accepted_commit_s_inputs(
    pointed, tmp_path, monkeypatch
):
    """With no build on disk to take, a pass takes the snapshot of its own build once run_build is done when the working tree and the commit that accepted the snapshot agree on every file the tables' stamp and the font are built from: a file elsewhere, a Blood test among them, may differ, and a git-ignored one may stand among them. A tracked input changed, staged, deleted, or an input git does not track, sends the pass to the remake, and so does a home that already holds a directory under the snapshot's name, whatever the build on disk."""
    root, taken = pointed
    home = tmp_path / "home"
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", home)
    digest = taken.digest
    runes = root / "glyph_data" / "runes"
    runes.mkdir(parents=True)
    (runes / "qsPea.yaml").write_text("rune: qsPea\n", encoding="utf-8")
    (root / "engine" / "sweep-blood").mkdir()
    (root / "engine" / "sweep-blood" / "snapshot.blood").write_text("// a source\n", encoding="utf-8")
    (root / "engine" / "sweep-blood" / "snapshot_tests.blood").write_text("// a test\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    (root / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "inputs")
    commit = _git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(accept, "built_refusal", lambda _tables: "no build")
    assert ac.snapshot_inputs_moved(commit, root) is None
    assert ac.snapshot_route(digest, commit, root) == ac.ROUTE_AFTER_BUILD
    (root / "README.md").write_text("an edited readme\n", encoding="utf-8")
    (runes / "scratch.tmp").write_text("ignored\n", encoding="utf-8")
    (root / "engine" / "sweep-blood" / "snapshot_tests.blood").write_text(
        "// an edited test\n", encoding="utf-8"
    )
    assert ac.snapshot_route(digest, commit, root) == ac.ROUTE_AFTER_BUILD

    def moved(edit) -> str | None:
        edit()
        found = ac.snapshot_inputs_moved(commit, root)
        assert ac.snapshot_route(digest, commit, root) == ac.ROUTE_REMAKE
        _git(root, "reset", "-q", "--hard", commit)
        _git(root, "clean", "-q", "-f")
        assert ac.snapshot_inputs_moved(commit, root) is None
        return found

    assert moved(lambda: (runes / "qsPea.yaml").write_text("rune: qsPea\nedited: 1\n", encoding="utf-8")) == (
        f"glyph_data/runes/qsPea.yaml is not as {commit[:12]} holds it"
    )
    assert moved(lambda: _git(root, "rm", "-q", "glyph_data/runes/qsPea.yaml")) is not None
    assert moved(lambda: (runes / "qsBay.yaml").write_text("rune: qsBay\n", encoding="utf-8")) == (
        f"glyph_data/runes/qsBay.yaml is not as {commit[:12]} holds it"
    )
    assert moved(
        lambda: (root / "engine" / "sweep-blood" / "snapshot.blood").write_text(
            "// edited\n", encoding="utf-8"
        )
    ) == (f"engine/sweep-blood/snapshot.blood is not as {commit[:12]} holds it")
    assert ac.snapshot_inputs_moved("f" * 40, root) is not None
    monkeypatch.setattr(accept, "built_refusal", lambda _tables: None)
    (runes / "qsPea.yaml").write_text("rune: qsPea\nedited: 1\n", encoding="utf-8")
    assert ac.snapshot_route(digest, commit, root) == ac.ROUTE_BUILT
    (home / digest[: snapshot.DIGEST_NAME_LENGTH]).mkdir(parents=True)
    assert ac.snapshot_route(digest, commit, root) == ac.ROUTE_REMAKE


def test_a_pass_whose_tree_holds_the_accepted_inputs_leaves_the_install_for_after_its_build(
    pass_lacking, monkeypatch, capsys
):
    """On the second route the pass builds nothing before it plans: it returns the install for the plan, the dry run too, and the heavy stages name each route."""
    _root, taken, _tables, _home, remakes = pass_lacking
    monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None: ac.ROUTE_AFTER_BUILD)
    monkeypatch.setattr(
        accept, "install_built", lambda *_, **__: pytest.fail("took a snapshot before the plan")
    )
    for dry_run in (True, False):
        deferred = ac.install_accepted_snapshot(dry_run=dry_run)
        assert isinstance(deferred, ac.DeferredInstall) and deferred.digest == taken.digest
        assert "installs the snapshot of its own build once run_build is done" in capsys.readouterr().out
    assert remakes == []
    for route in (ac.ROUTE_BUILT, ac.ROUTE_AFTER_BUILD, ac.ROUTE_REMAKE):
        monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None, route=route: route)
        assert ac.heavy_stages(None) == [ac.ROUTE_STAGES[route]]
    monkeypatch.setattr(ac, "snapshot_route", lambda _digest, _commit, root=None: ac.ROUTE_BUILT)
    assert ac.install_accepted_snapshot(dry_run=True) is None
    assert "a pass first installs the snapshot of" in capsys.readouterr().out


def test_a_remake_whose_binary_fails_says_whether_the_snapshot_is_installed(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A program that fails during the install leaves the home as it was or the snapshot installed and current; the remake reads which from `current` and the snapshot's record and says so: installed, it reports the snapshot current and exits 0, and otherwise it says the home is as it was, keeps its work directory and exits 1."""
    root, taken = pointed
    install = snapshot.install

    def fails_before(_directory, _home):
        raise ams_program.RunError("the binary was killed")

    monkeypatch.setattr(snapshot, "install", fails_before)
    home = tmp_path / "home"
    assert _remake(root, home, built) == 1
    out = capsys.readouterr().out
    assert f"the sweep binary failed, and {home} is as it was" in out and (root / "work").exists()
    assert snapshot.current(home) is None

    def fails_after(directory, home):
        install(directory, home)
        raise ams_program.RunError("the binary gave no answer")

    monkeypatch.setattr(snapshot, "install", fails_after)
    assert _remake(root, home, built) == 0
    out = capsys.readouterr().out
    assert f"the sweep binary failed after it installed {taken.digest[:12]}" in out
    assert snapshot.current(home) == home / taken.digest[:12] and not (root / "work").exists()
    lines = ct.load_checks(ct.JOURNAL)
    assert [(line["outcome"], line["status"]) for line in lines] == [("red", "FAILED"), ("green", "green")]
    assert all(isinstance(line["elapsed_s"], int | float) and line["peak_rss_bytes"] > 0 for line in lines)


def _inodes_and_bytes(directory: Path) -> dict[str, tuple[int, bytes]]:
    """Each file in `directory` by name, with its inode and its bytes."""
    return {
        path.name: (path.stat().st_ino, path.read_bytes()) for path in directory.iterdir() if path.is_file()
    }


def _windows_names(tables: Path) -> set[str]:
    """The names of the windows head, the head file and every part the head lists in `tables`."""
    head = table_module.windows_head(tables)
    return {
        table_module.windows_head_path(tables).name,
        table_module.windows_head_file(tables).name,
        *(part.name for part in head.parts),
    }


@pytest.mark.parametrize("route", ["head", "segment", "fold"])
def test_a_remake_builds_over_links_to_the_live_windows_parts_and_changes_no_file_of_the_live_build(
    pointed, built, tmp_path, capsys, route
):
    """The remake's tree builds into a directory that holds hard links to the windows head, head file and parts of the build in the checkout's engine/out/build and nothing else, and the real windows writer, building the accepted spec there, writes a head alone over a build of the same rows under another stamp, a segment over a build of the narrowed spec, or folds a base and segment into the next generation's base and deletes the old parts; either way every file of the live build keeps its inode and its bytes, and the remade snapshot, whose rows the remake reads from its parts before it installs it, is installed as the pointer's."""
    root, taken = pointed
    live = root / "engine" / "out" / "build"
    if route == "head":
        table_runs.build_tables(SPEC, live, inputs="fp-live")
    else:
        table_runs.build_tables(NARROW, live, inputs="fp-narrow")
    if route == "fold":
        table_runs.build_tables(SPEC, live, inputs="fp-accept")
    before = _inodes_and_bytes(live)
    linked = _windows_names(live)
    capsys.readouterr()

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        assert {path.name for path in out.iterdir()} == linked
        assert all(os.path.samefile(out / name, live / name) for name in linked)
        table_runs.build_tables(SPEC, out, inputs="fp-accept")
        for name in (snapshot.FONT_NAME, "kern.tsv"):
            shutil.copyfile(built / name, out / name)
        snapshot.take(out, scratch_home, spec=SPEC)

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 0
    out = capsys.readouterr().out
    assert f"starts from hard links to the windows parts of {live}" in out
    assert {"head": "wrote=head", "segment": "wrote=segment", "fold": "wrote=base reason=fold"}[route] in out
    assert _inodes_and_bytes(live) == before
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest
    remade_base = (current / snapshot.WINDOWS_DIR) / table_module.windows_head(
        current / snapshot.WINDOWS_DIR
    ).base.name
    assert os.path.samefile(remade_base, _windows_base(live)) == (route != "fold")


def _flipped(path: Path) -> None:
    """Replace the file at `path` with a new file of the same size, one byte of it flipped."""
    part = bytearray(path.read_bytes())
    part[len(part) // 2] ^= 0xFF
    path.unlink()
    path.write_bytes(bytes(part))


def _live_with_a_flipped_base(root: Path, built: Path) -> Path:
    """A copy of the mini build as `root`'s engine/out/build whose windows base is flipped at the same size, which the take checks by its size alone."""
    live = root / "engine" / "out" / "build"
    tree_copy.copytree(built, live)
    _flipped(_windows_base(live))
    return live


def _build_over(
    built: Path, starts: list[set[str]], *, flip: bool = False
) -> Callable[[Path, Path, Path], None]:
    """A remake's build that records the names `out` starts with in `starts`, copies into `out` each file of the mini build `out` lacks, flipping the windows base it copies when `flip` says so, and takes the snapshot of `out`."""

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        starts.append({path.name for path in out.iterdir()} if out.exists() else set())
        out.mkdir(parents=True, exist_ok=True)
        for path in built.iterdir():
            if path.is_file() and not (out / path.name).exists():
                shutil.copyfile(path, out / path.name)
                if flip and path.name == _windows_base(built).name:
                    _flipped(out / path.name)
        snapshot.take(out, scratch_home, spec=SPEC)

    return build


def test_a_remake_over_a_linked_windows_part_that_is_not_the_one_its_head_records_builds_once_more_into_an_empty_directory(
    pointed, built, tmp_path, capsys
):
    """A remade snapshot whose windows parts are linked from a live build whose base is flipped gives the pointer's digest, and the remake refuses it once it reads the rows from the parts, says that the live build's windows parts do not match their own head, and builds once more into an empty directory, whose snapshot it installs once the same checks pass, with one green journal line; the live build's files are as they were."""
    root, taken = pointed
    live = _live_with_a_flipped_base(root, built)
    before = _inodes_and_bytes(live)
    starts: list[set[str]] = []
    home = tmp_path / "home"
    assert _remake(root, home, built, build=_build_over(built, starts)) == 0
    out = capsys.readouterr().out
    assert starts == [_windows_names(live), set()]
    assert (
        f"over the windows parts of {live} gives the snapshot {taken.digest[:12]}, but the windows rows of"
        in out
    )
    assert (
        f"the windows parts of {live} do not match their own head: {_windows_base(live).name} does not hash to the sha256 its head records"
        in out
    )
    assert f"so it builds once more into an empty directory, {root / 'work' / 'unlinked' / 'out'}" in out
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest
    assert not (root / "work").exists()
    assert _inodes_and_bytes(live) == before
    lines = ct.load_checks(ct.JOURNAL)
    assert [(line["check"], line["status"], line["failures"]) for line in lines] == [
        ("snapshot-remake", "green", [])
    ]


def test_a_remake_whose_build_into_an_empty_directory_is_refused_too_installs_nothing_and_says_it_built_twice(
    pointed, built, tmp_path, capsys
):
    """When the build into an empty directory that follows a refused build over the live windows parts gives windows rows that are not its record's too, the remake installs nothing, leaves the work directory for inspection and the live build's files as they were, builds no third time, and its refusal, on the terminal and on its one red journal line, says it was the build into an empty directory."""
    root, taken = pointed
    live = _live_with_a_flipped_base(root, built)
    before = _inodes_and_bytes(live)
    starts: list[set[str]] = []
    home = tmp_path / "home"
    assert _remake(root, home, built, build=_build_over(built, starts, flip=True)) == 1
    out = capsys.readouterr().out
    assert len(starts) == 2
    refusal = (
        f"the build of {str(snapshot.last_pointer_commit(root))[:12]} into an empty directory, after the build over the windows parts of "
        f"{live} was refused, gives the snapshot {taken.digest[:12]}, but the windows rows of"
    )
    assert f"ERROR: {refusal}" in out
    assert snapshot.current(home) is None and (root / "work").is_dir()
    assert _inodes_and_bytes(live) == before
    (line,) = ct.load_checks(ct.JOURNAL)
    assert line["status"] == "FAILED" and line["failures"][0].startswith(f"snapshot-remake: {refusal}")


def test_a_remake_over_the_live_windows_parts_that_misses_the_pointer_s_digest_builds_once_more_into_an_empty_directory(
    pointed, built, tmp_path, capsys
):
    """A build over the links to a sound live build whose snapshot is not the pointer's is built once more into an empty directory, with no word of the live build's parts, and that build's snapshot, the pointer's, is installed."""
    root, taken = pointed
    live = root / "engine" / "out" / "build"
    tree_copy.copytree(built, live)
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    starts: list[bool] = []

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        starts.append(out.exists())
        snapshot.take(other if out.exists() else built, scratch_home, spec=SPEC)

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 0
    out = capsys.readouterr().out
    assert starts == [True, False]
    assert (
        f", not {taken.digest[:12]}, the one its pointer names, so it builds once more into an empty directory"
        in out
    )
    assert "do not match their own head" not in out
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest


def test_a_remake_whose_build_over_the_links_fails_builds_again_into_an_empty_directory(
    pointed, built, tmp_path, capsys
):
    """A build over the links to the live build that fails, as one does whose program does not read a part this checkout's program wrote, is made once more into an empty directory, and that build's snapshot is installed."""
    root, taken = pointed
    tree_copy.copytree(built, root / "engine" / "out" / "build")
    starts: list[bool] = []

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        starts.append(out.exists())
        if out.exists():
            raise accept.Refused("the tree's build exited 1")
        snapshot.take(built, scratch_home, spec=SPEC)

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 0
    assert starts == [True, False]
    assert (
        "failed: the tree's build exited 1, so it builds once more into an empty directory"
        in capsys.readouterr().out
    )
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest


def test_a_remake_whose_two_builds_both_fail_says_so_and_installs_nothing(pointed, built, tmp_path, capsys):
    root, _taken = pointed
    tree_copy.copytree(built, root / "engine" / "out" / "build")

    def build(_tree: Path, _out: Path, _scratch_home: Path) -> None:
        raise accept.Refused("the tree's build exited 1")

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 1
    out = capsys.readouterr().out
    assert "into an empty directory, after the build over the windows parts of" in out
    assert "failed, failed: the tree's build exited 1" in out
    assert snapshot.current(home) is None


def test_a_remake_whose_build_into_an_empty_directory_misses_the_pointer_s_digest_too_installs_nothing(
    pointed, built, tmp_path, capsys
):
    """When the build into an empty directory that follows a build over the links to a sound live build misses the pointer's digest too, the remake installs nothing, leaves the work directory for inspection and the live build's files as they were, and its refusal, on the terminal and on its one red journal line, names the retake and says it was the build into an empty directory."""
    root, taken = pointed
    live = root / "engine" / "out" / "build"
    tree_copy.copytree(built, live)
    before = _inodes_and_bytes(live)
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    other_digest = snapshot.take(other, tmp_path / "other-home", spec=SPEC).digest
    assert other_digest != taken.digest
    starts: list[bool] = []

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        starts.append(out.exists())
        snapshot.take(other, scratch_home, spec=SPEC)

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 1
    out = capsys.readouterr().out
    assert starts == [True, False]
    refusal = (
        f"the build of {str(snapshot.last_pointer_commit(root))[:12]} into an empty directory, after the build over the windows parts of "
        f"{live} was refused, gives the snapshot {other_digest[:12]}, not {taken.digest[:12]}, the one its pointer names"
    )
    assert f"ERROR: {refusal}" in out and accept.RETAKE_REMEDY in out
    assert snapshot.current(home) is None and (root / "work").is_dir()
    assert _inodes_and_bytes(live) == before
    (line,) = ct.load_checks(ct.JOURNAL)
    assert line["status"] == "FAILED" and line["failures"][0].startswith(f"snapshot-remake: {refusal}")


def test_a_remake_builds_into_an_empty_directory_when_the_live_windows_head_does_not_read(
    pointed, built, tmp_path, capsys
):
    """A live build whose windows head names a head file that is gone links nothing: the tree builds into a directory that does not exist yet, as with no live build at all, and the remake says why."""
    root, taken = pointed
    live = root / "engine" / "out" / "build"
    tree_copy.copytree(built, live)
    table_module.windows_head_file(live).unlink()
    seen: list[bool] = []

    def build(_tree: Path, out: Path, scratch_home: Path) -> None:
        seen.append(out.exists())
        snapshot.take(built, scratch_home, spec=SPEC)

    home = tmp_path / "home"
    assert _remake(root, home, built, build=build) == 0
    assert seen == [False]
    assert (
        f"does not start from the windows parts of {live}, since the windows parts of {live} are not linked"
        in capsys.readouterr().out
    )
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest


def test_a_remake_whose_sweep_binary_does_not_build_records_a_failure_with_its_figures(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A program that does not build is red `FAILED` on the remake's journal line, with its seconds and peak RSS, wherever the remake meets it: loading the snapshot the home already holds (`snapshot.find`), or at the remake's own build check on a home without it."""
    root, _taken = pointed
    home = tmp_path / "home"
    assert _remake(root, home, built) == 0

    def does_not_build() -> None:
        raise ams_program.BuildError("the program did not build: stand-in")

    monkeypatch.setattr(ams_program, "ensure_built", does_not_build)
    assert _remake(root, home, built) == 1
    assert _remake(root, tmp_path / "empty", built) == 1
    assert capsys.readouterr().out.count("ERROR: the sweep binary failed: the program did not build") == 2
    lines = ct.load_checks(ct.JOURNAL)
    assert [(line["outcome"], line["status"]) for line in lines] == [
        ("green", "green"),
        ("red", "FAILED"),
        ("red", "FAILED"),
    ]
    assert all(isinstance(line["elapsed_s"], int | float) and line["peak_rss_bytes"] > 0 for line in lines)


def test_the_remake_builds_the_pointers_commit_and_installs_the_snapshot_once_its_digest_matches(
    pointed, built, tmp_path, capsys
):
    root, taken = pointed
    home = tmp_path / "home"
    assert _remake(root, home, built) == 0
    assert "installed" in capsys.readouterr().out
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).digest == taken.digest
    assert not (root / "work").exists()
    assert _remake(root, home, built) == 0
    assert "already holds" in capsys.readouterr().out


class _Tally:
    def figure(self) -> write_meter.WriteFigure:
        return write_meter.WriteFigure("reaped", 7 << 20)


def test_each_remake_records_a_snapshot_remake_check_line(pointed, built, tmp_path, monkeypatch, capsys):
    """Each remake appends one `snapshot-remake` line to the timings journal, which `ct.JOURNAL` names at call time (engine/conftest.py's autouse fixture redirects it under tmp_path): green with its seconds, peak RSS and writes when it installs, skipped with none of the three when the home already holds the snapshot, red `FAILED` with all three when its build misses, and red `REFUSED_STATUS` when it finds the pass lock held, with all three, or refuses before the sweep-binary step, with its seconds alone. `make cycle-timings --writes` lists the figures of the green and `FAILED` remakes, and it and `--by-step` leave the refusals out."""
    root, _taken = pointed
    monkeypatch.setattr(accept.write_meter, "Tally", _Tally)
    home = tmp_path / "home"
    assert _remake(root, home, built) == 0
    assert _remake(root, home, built) == 0
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    assert _remake(root, tmp_path / "missed", built, source=other) == 1
    with hold_flock(store_guards.pass_lock_path_for(root / AUTOSAVE_NAME)):
        assert _remake(root, tmp_path / "locked", built) == 1
    bare = tmp_path / "bare"
    bare.mkdir()
    _git(bare, "init", "-q")
    assert _remake(bare, tmp_path / "unpointed", built) == 1
    capsys.readouterr()
    lines = ct.load_checks(ct.JOURNAL)
    assert [(line["check"], line["outcome"], line["status"]) for line in lines] == [
        ("snapshot-remake", "green", "green"),
        ("snapshot-remake", "skipped", "skipped"),
        ("snapshot-remake", "red", "FAILED"),
        ("snapshot-remake", "red", ct.REFUSED_STATUS),
        ("snapshot-remake", "red", ct.REFUSED_STATUS),
    ]
    installed, held, missed, locked, unpointed = lines
    for line in (installed, missed, locked):
        assert isinstance(line["elapsed_s"], int | float) and line["peak_rss_bytes"] > 0
        assert (line["written_bytes"], line["written_basis"]) == (7 << 20, "reaped")
    assert not {"elapsed_s", "peak_rss_bytes", "written_bytes"} & held.keys()
    assert isinstance(unpointed["elapsed_s"], int | float)
    assert not {"peak_rss_bytes", "written_bytes"} & unpointed.keys()
    assert installed["failures"] == [] and "run" not in installed
    assert missed["failures"][0].startswith("snapshot-remake: the build of ")
    assert "a pass holds" in locked["failures"][0] and "no commit has changed" in unpointed["failures"][0]
    rows = [row.split() for row in ct.render_check_writes(lines)]
    assert [row[1:4] for row in rows if "snapshot-remake" in row] == [["snapshot-remake", "2", "7.3MB"]]
    by_step = [row.split() for row in ct.render_by_step({}, {}, [], lines)]
    assert [row[3] for row in by_step if row[0] == "check:snapshot-remake"] == ["2"]


def test_a_remake_whose_build_gives_another_digest_names_the_retake_and_installs_nothing(
    pointed, built, tmp_path, capsys
):
    root, _taken = pointed
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    home = tmp_path / "home"
    assert _remake(root, home, built, source=other) == 1
    out = capsys.readouterr().out
    assert "not" in out and "make review-accept ARGS='--apply --retake'" in out
    assert "took the accepted snapshot" not in out and "builds once more" not in out
    assert snapshot.current(home) is None and (root / "work").exists()


def test_a_remake_that_misses_names_the_python_that_took_the_accepted_snapshot_when_another_remade_it(
    pointed, built, tmp_path, capsys
):
    """A commit whose tables' stamp hashes its Python code stamps its tables otherwise under another minor version, so a remake under another Python than the one the pointer records can miss on the stamp alone; the refusal names both, and says nothing of either when the pointer records none."""
    root, _taken = pointed
    pointer_path = root / snapshot.POINTER_RELATIVE
    pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
    other = tmp_path / "other-build"
    tree_copy.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    _write_json(pointer_path, {**pointer, "python": "3.0.0"})
    _git(root, "commit", "-q", "-am", "taken under another Python")
    assert _remake(root, tmp_path / "home", built, source=other) == 1
    out = capsys.readouterr().out
    assert (
        f"Python 3.0.0 took the accepted snapshot and Python {platform.python_version()} the remade one"
        in out
    )
    assert "make review-accept ARGS='--apply --retake'" in out
    _write_json(pointer_path, {key: value for key, value in pointer.items() if key != "python"})
    _git(root, "commit", "-q", "-am", "a pointer from before the record named its Python")
    assert _remake(root, tmp_path / "home", built, source=other) == 1
    assert "took the accepted snapshot" not in capsys.readouterr().out


def test_the_remake_refuses_with_no_pointer_commit_or_another_snapshot_format(tmp_path, built, capsys):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    assert _remake(root, tmp_path / "home", built) == 1
    assert "no commit has changed" in capsys.readouterr().out
    (root / "engine").mkdir()
    _write_json(
        root / snapshot.POINTER_RELATIVE,
        {
            "format": snapshot.POINTER_FORMAT,
            "snapshot_format": "ams-review-snapshot/1",
            "digest": "0" * 64,
            "taken_at": None,
        },
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "old format")
    assert _remake(root, tmp_path / "home", built) == 1
    assert "reads only" in capsys.readouterr().out


def test_the_remake_environment_shares_this_checkouts_uv_cache_and_python_without_its_virtual_environment(
    monkeypatch, tmp_path
):
    """The tree's environment is made with this process's Python, so a tree exported from a commit with no `.python-version`, or another one, is built under the Python this checkout runs, and it leaves out the run id and the counts file of a pass that runs the remake."""
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/.venv")
    monkeypatch.setenv("UV_PYTHON", "3.0")
    monkeypatch.setenv(ct.CYCLE_RUN_ENV, "0123456789ab")
    monkeypatch.setenv(ct.OUTPUT_COUNTS_ENV, str(tmp_path / "counts.tsv"))
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    environment = accept.remake_environment(tmp_path)
    assert "VIRTUAL_ENV" not in environment
    assert ct.CYCLE_RUN_ENV not in environment and ct.OUTPUT_COUNTS_ENV not in environment
    assert environment["UV_PYTHON"] == platform.python_version()
    assert environment["UV_CACHE_DIR"] == str(tmp_path / ".uv-cache")


def test_the_remake_seeds_the_trees_harfbuzz_source_from_this_checkouts_without_the_network(
    tmp_path, monkeypatch
):
    """The exported tree builds its own program, which links a library compiled from the HarfBuzz source `uv.lock` pins. The tree build copies this checkout's stamped source to the store when the tree's lock pins the same sdist (`harfbuzz_source.seed_source`), so it fetches nothing; a tree pinning another sdist leaves its own build to fetch it, and one with a stamped source keeps it."""

    def no_fetch(*_arguments):
        pytest.fail("the remake fetched the HarfBuzz sdist")

    monkeypatch.setattr(harfbuzz_source, "_fetch", no_fetch)
    here = tmp_path / "here"
    here.mkdir()
    shutil.copyfile(REPO_ROOT / "uv.lock", here / "uv.lock")
    pin = harfbuzz_source.locked_pin(here / "uv.lock")
    source = harfbuzz_source.source_dir(here, pin)
    (source / "sub").mkdir(parents=True)
    (source / harfbuzz_source.AMALGAMATION).write_text("// the amalgamation\n", encoding="utf-8")
    (source / "sub" / "hb.hh").write_text("// a header\n", encoding="utf-8")
    (source.parent / harfbuzz_source.STAMP_NAME).write_text(pin.sha256 + "\n", encoding="utf-8")
    tree = tmp_path / "tree"
    tree.mkdir()
    shutil.copyfile(here / "uv.lock", tree / "uv.lock")
    with monkeypatch.context() as unbuilt:
        unbuilt.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0))
        accept.build_in_tree(tree, tmp_path / "out", tmp_path / "home", {}, repo_root=here)
    seeded = harfbuzz_source.source_dir(tree, pin)
    assert (seeded.parent / harfbuzz_source.STAMP_NAME).read_text(encoding="utf-8").strip() == pin.sha256
    assert (seeded / "sub" / "hb.hh").read_text(encoding="utf-8") == "// a header\n"
    assert harfbuzz_source.ensure_source(tree) == seeded
    (seeded / "sub" / "hb.hh").write_text("// kept\n", encoding="utf-8")
    assert harfbuzz_source.seed_source(tree, here) == seeded
    assert (seeded / "sub" / "hb.hh").read_text(encoding="utf-8") == "// kept\n"
    bare = tmp_path / "bare"
    bare.mkdir()
    shutil.copyfile(here / "uv.lock", bare / "uv.lock")
    assert harfbuzz_source.seed_source(bare, here) == harfbuzz_source.source_dir(bare, pin)
    assert [path.name for path in (bare / "engine").iterdir()] == [harfbuzz_source.STORE.name]
    other = tmp_path / "other"
    other.mkdir()
    (other / "uv.lock").write_text(
        (here / "uv.lock").read_text(encoding="utf-8").replace(pin.sha256, "0" * 64), encoding="utf-8"
    )
    assert harfbuzz_source.seed_source(other, here) is None
    assert not (other / harfbuzz_source.STORE).exists()


def test_a_seed_that_fails_part_way_ends_the_remake_on_one_line_and_leaves_no_stamped_tree(
    tmp_path, monkeypatch
):
    """A copy of the HarfBuzz source that fails part way, as on a full disk, is the remake's refusal on one line, not a traceback, and leaves no stamped tree, so the next remake copies it again."""
    here = tmp_path / "here"
    here.mkdir()
    shutil.copyfile(REPO_ROOT / "uv.lock", here / "uv.lock")
    pin = harfbuzz_source.locked_pin(here / "uv.lock")
    source = harfbuzz_source.source_dir(here, pin)
    source.mkdir(parents=True)
    (source / harfbuzz_source.AMALGAMATION).write_text("// the amalgamation\n", encoding="utf-8")
    (source.parent / harfbuzz_source.STAMP_NAME).write_text(pin.sha256 + "\n", encoding="utf-8")
    tree = tmp_path / "tree"
    tree.mkdir()
    shutil.copyfile(here / "uv.lock", tree / "uv.lock")
    copy = shutil.copytree

    def full(source, destination, **arguments):
        copy(source, destination, **arguments)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(harfbuzz_source.shutil, "copytree", full)
    with monkeypatch.context() as unbuilt:
        unbuilt.setattr(subprocess, "run", lambda argv, **_: pytest.fail("the tree built"))
        with pytest.raises(accept.Refused) as refused:
            accept.build_in_tree(tree, tmp_path / "out", tmp_path / "home", {}, repo_root=here)
    assert "\n" not in str(refused.value) and "No space left on device" in str(refused.value)
    seeded = harfbuzz_source.source_dir(tree, pin)
    assert not (seeded.parent / harfbuzz_source.STAMP_NAME).exists()
    assert not seeded.parent.exists() or not any(seeded.parent.iterdir())
    leftovers = (
        [path.name for path in seeded.parent.parent.iterdir()] if seeded.parent.parent.exists() else []
    )
    assert leftovers == [] or leftovers == [seeded.parent.name], leftovers


# --- the accept that ends without its answer ---------------------------------------------

STOP_WAIT_SECONDS = 20.0


def _run_binary(argv: list[str], *, timeout: float = 60, **options) -> subprocess.CompletedProcess:
    """Run an `ams sweep` command to its end as `subprocess.run` does, spawned holding the relink lock shared, as every spawn of the program is (`ams_program.spawn_held`), so a build in another process never replaces it under the exec."""
    with ams_program.spawn_held():
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


# The mini fixture spec's dump, which `engine/fixtures/make_mini_spec.py` writes.
SPEC_DUMP = REPO_ROOT / "engine" / "build-blood" / "fixtures" / "mini-spec.json"
ACCEPT_STORE = (
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "exported_at": "S", "verdicts": [\n'
    b'{"unit": "u-1", "verdict": "approve", "note": "", "at": "1"},\n'
    b'{"unit": "u-2", "verdict": "approve", "note": "", "at": "1"}\n]}\n'
)
OLDER = [f"0000000000{index:02x}" for index in range(1, 16)]


def _shown(tables: Path) -> dict:
    """The manifest of a corpus that shows the build in `tables` and names two human units."""
    return {
        "generated_at": "S",
        "human_unit_ids": ["u-1", "u-2"],
        "totals": {"units": 2},
        "fonts": {"after": {"sha256": fingerprint.file_sha256(tables / "Senior-Regular.otf")}},
        "inputs_fingerprint": {"tables": snapshot.tables_stamp(tables)},
    }


def _build_windows(build: Path) -> dict[tuple[str, ...], str]:
    """The window rows of a build's table as its readers take them, its base merged with its segments (`table.materialized_windows`), each outcome by its key."""
    lines = table_module.materialized_windows(build, sha256=True)
    next(lines)
    next(lines)
    fields = [row.decode().rstrip("\n").split("\t") for row in lines]
    return {tuple(row[:-1]): row[-1] for row in fields}


def test_the_accepted_build_differs_from_the_one_before_as_its_writer_says(tmp_path):
    """`after`, the build the accept's tests accept, differs from `before` (`make_snapshot.write_build`) as the pipeline's readers read the two: its segment drops the window of ·Day+Utter before a space, adds one of ·May after the edge and before ·May, and settles ·Tea half after ·Day+Utter and ·May, once by the deep class; its join of ·May to ·Tea is a pixel longer; and its rule for ·Tea after ·Day+Utter and before ·May is joint and settles ·Tea half. Every other window is the same, and `before` has a base alone."""
    builds = {}
    for name, after in (("before", False), ("after", True)):
        make_snapshot.write_build(tmp_path / name, after=after)
        builds[name] = tmp_path / name
    before, after = (_build_windows(builds[name]) for name in ("before", "after"))
    assert not table_module.windows_head(builds["before"]).segments
    assert len(table_module.windows_head(builds["after"]).segments) == 1
    na = ("#NA",) * 3
    spaced = ("qsDay_qsUtter", "space", "qsTea", *na)
    added = ("qsMay", "#EDGE", "qsMay", *na)
    deep = ("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", make_snapshot.CLASS, "#NA")
    longer = ("qsTea", "qsDay_qsUtter.full", "qsMay", "qsTea", "qsDay_qsUtter", "qsTea")
    assert spaced in before and spaced not in after
    assert added not in before and after[added] == "qsMay.a"
    assert (before[deep], after[deep]) == ("qsTea.full", "qsTea.half")
    assert longer not in before and after[longer] == "qsTea.half"
    kept = set(before) - {spaced, deep}
    assert {key: after[key] for key in kept} == {key: before[key] for key in kept}
    assert set(after) == kept | {added, deep, longer}
    joins = {
        name: table_module.read_join_tsv(table_module.joins_path(build)) for name, build in builds.items()
    }
    extension = {
        name: {(row.left, row.right): row.extension for row in table.rows} for name, table in joins.items()
    }
    assert (
        extension["before"][("qsMay.a", "qsTea.full")],
        extension["after"][("qsMay.a", "qsTea.full")],
    ) == (0, 1)
    assert extension["before"][("qsTea.full", "qsMay.a")] == extension["after"][("qsTea.full", "qsMay.a")]
    rules = {
        name: [
            line.split("\t")
            for line in table_readings.settlement_path(build).read_text().splitlines()
            if line.startswith("qsTea\tqsDay_qsUtter.full\tqsMay\t")
        ]
        for name, build in builds.items()
    }
    assert [(rule[6], rule[7]) for rule in rules["before"]] == [("qsTea.full", "-")]
    assert [(rule[6], rule[7]) for rule in rules["after"]] == [("qsTea.half", "joint")]


def _accept_places(root: Path, *, older_files: int = 0, accepted: bool = False) -> dict:
    """A checkout the accept writes into: the fixture build `after` (`make_snapshot.write_build`), a corpus manifest that shows it and names two human units, and a store approving both. With `accepted`, the ordinary case: an accept already ran, so a snapshot is current and the pointer names it, and the build has moved on since (its `kern.tsv` edited), so the next take installs another snapshot. With `older_files`, fifteen older snapshot directories of that many files each, which the take's install prunes after its commit, beside a current one (the accepted snapshot, or with none accepted a stand-in)."""
    make_snapshot.write_build(root / "build", after=True)
    _write_json(root / "engine" / "out" / "review" / "manifest.json", _shown(root / "build"))
    (root / AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
    places = dict(
        store=root / AUTOSAVE_NAME,
        corpus=root / "engine" / "out" / "review",
        tables=root / "build",
        home=root / "home",
        pointer=root / "engine" / "review-snapshot.json",
    )
    home = root / "home"
    if accepted:
        request = root / "first-request.json"
        request.write_bytes(_accept_request(places, root))
        first = _run_binary([*sweep_binary.COMMAND, "accept-apply", str(request)], timeout=STOP_WAIT_SECONDS)
        assert first.returncode == 0, first.stderr
        (root / AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
        shutil.rmtree(root / "var")
        (root / "build" / "kern.tsv").write_text("# kern table, edited since the accept\n", encoding="utf-8")
    elif older_files:
        (home / "000000000000").mkdir(parents=True)
        (home / "000000000000" / "snapshot.json").write_text("{}", encoding="utf-8")
        (home / "current").write_text("000000000000\n", encoding="utf-8")
    for name in OLDER if older_files else ():
        (home / name).mkdir()
        for index in range(older_files):
            (home / name / f"f{index}").write_bytes(b"x")
    return places


def _accept_request(places: dict, root: Path) -> bytes:
    """The request of an accept over `places`, whose take reads a copy of `SPEC_DUMP` this writes under `root`: the binary reads the spec its request names, and the copy puts the dump among the inputs the test reads."""
    spec = root / SPEC_DUMP.name
    shutil.copyfile(SPEC_DUMP, spec)
    take = {
        "spec": str(spec),
        "source": "build",
        "python": "3.15.2",
    }
    return json.dumps(accept.accept_request("apply", retake=False, swept=None, take=take, **places)).encode()


def _until(condition, what: str) -> None:
    deadline = time.monotonic() + STOP_WAIT_SECONDS
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail(f"{what} never happened")
        time.sleep(0.0005)


@pytest.mark.parametrize("accepted", [False, True], ids=["fresh-home", "accepted-snapshot"])
@pytest.mark.parametrize(
    "stop",
    [
        "before-the-take",
        "during-the-take",
        "killed-after-the-commit",
        "stopped-after-the-commit",
        "after-everything",
    ],
)
def test_an_accept_that_ends_without_its_answer_is_read_from_disk(stop, accepted, tmp_path):
    """Whatever ended the accept, what the caller says of it (`accept_written`) is what is on disk, read from the pointer, the store and `current` against what was there before: a stop before the take, while the binary waits for the store's lock, and one during it, while the take waits on a windows head file that is a FIFO, write nothing and exit 3; a SIGKILL after the commit, while the install prunes, leaves the snapshot current with the pointer and the store unwritten; a stop at that moment instead lets the accept finish, exit 0 with its answer; and a whole run writes everything."""
    places = _accept_places(tmp_path, older_files=600 if "after-the-commit" in stop else 0, accepted=accepted)
    request = tmp_path / "request.json"
    request.write_bytes(_accept_request(places, tmp_path))
    if stop == "during-the-take":
        head = table_module.windows_head_path(places["tables"])
        head.unlink()
        os.mkfifo(head)
    before = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    held = store_lock(places["store"], quiet=True) if stop == "before-the-take" else None
    if held is not None:
        held.__enter__()
    with ams_program.spawn_held():
        process = subprocess.Popen(
            [*sweep_binary.COMMAND, "accept-apply", str(request), "--lifeline=/dev/stdin"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    try:
        if stop in ("before-the-take", "during-the-take"):
            time.sleep(0.4)
            assert process.poll() is None
            assert process.stdin is not None
            process.stdin.close()
        elif "after-the-commit" in stop:
            _until(lambda: not all((places["home"] / name).exists() for name in OLDER), "the prune")
            if stop == "killed-after-the-commit":
                process.kill()
            else:
                assert process.stdin is not None
                process.stdin.close()
        else:
            process.wait(timeout=STOP_WAIT_SECONDS)
        out, err = process.communicate(timeout=STOP_WAIT_SECONDS)
    except BaseException:
        process.kill()
        raise
    finally:
        if held is not None:
            held.__exit__(None, None, None)
    expected_exit = {
        "before-the-take": 3,
        "during-the-take": 3,
        "killed-after-the-commit": -9,
        "stopped-after-the-commit": 0,
        "after-everything": 0,
    }[stop]
    assert process.returncode == expected_exit, err
    after = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    written = _judged(places, before, after)
    pointer_changed = after.pointer != before.pointer
    names_current = (
        after.pointer is not None and after.current is not None and after.current.encode() in after.pointer
    )
    store_as_found = places["store"].read_bytes() == ACCEPT_STORE
    current_moved = after.current != before.current
    assert "None" not in written.message
    if stop in ("before-the-take", "during-the-take"):
        assert (pointer_changed, store_as_found, current_moved) == (False, True, False)
        assert written.state == "none" and "are as the accept found them (it ended)" in written.message
        assert "retake" not in written.message and "remake" not in written.message
        assert not list(places["home"].glob(".taking-*")) if places["home"].exists() else True
    elif stop == "killed-after-the-commit":
        assert (pointer_changed, store_as_found, current_moved) == (False, True, True)
        assert written.state == "part"
        assert f"the snapshot {after.current} is current" in written.message
        assert (
            "review-snapshot.json is not written" in written.message
            and "verdicts-autosave.json is as found" in written.message
        )
        assert (
            f"make review-snapshot-remake` makes the accepted snapshot {before.current} current again"
            in written.message
        )
    else:
        assert (pointer_changed, names_current, store_as_found, current_moved) == (True, True, False, True)
        assert written.state == "all" and written.digest is not None and written.digest[:12] == after.current
        if stop == "stopped-after-the-commit":
            assert (
                b'"state": "accepted"' in out
                and b"writes the pointer and the store and answers before it ends" in err
            )


def _judged(places: dict, before, after):
    return accept.accept_written(
        before,
        after,
        stamp="S",
        retake=False,
        cause="it ended",
        store=places["store"],
        home=places["home"],
        pointer=places["pointer"],
    )


@pytest.mark.parametrize("finish", [False, True], ids=["stopped-before-the-take", "run-to-the-end"])
def test_a_save_the_server_makes_meanwhile_is_not_taken_for_the_accept_s(finish, tmp_path):
    """A verdict the review server saves after the caller first reads the checkout and before the binary takes the store's lock is the server's: an accept then stopped before its take wrote nothing, and the caller says the store was changed by another writer, advising nothing; one run to the end keeps the store with the new verdict as found and empties it, and is whole."""
    places = _accept_places(tmp_path, accepted=True)
    request = tmp_path / "request.json"
    request.write_bytes(_accept_request(places, tmp_path))
    before = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    saved = ACCEPT_STORE.replace(b'"note": ""', b'"note": "edited"', 1)
    with store_lock(places["store"], quiet=True):
        places["store"].write_bytes(saved)
        with ams_program.spawn_held():
            process = subprocess.Popen(
                [*sweep_binary.COMMAND, "accept-apply", str(request), "--lifeline=/dev/stdin"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        assert process.stdin is not None
        time.sleep(0.4)
        if not finish:
            # The lock stays held until the accept has ended: one that gets it as the lifeline closes can install its take first, and then finishes.
            process.stdin.close()
            process.wait(timeout=STOP_WAIT_SECONDS)
    try:
        if finish:
            process.wait(timeout=STOP_WAIT_SECONDS)
        process.communicate(timeout=STOP_WAIT_SECONDS)
    except BaseException:
        process.kill()
        raise
    after = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    written = _judged(places, before, after)
    assert "None" not in written.message
    if finish:
        assert process.returncode == 0 and written.state == "all"
        assert gzip.decompress(after.kept or b"") == saved
    else:
        assert process.returncode == 3 and written.state == "none"
        assert places["store"].read_bytes() == saved and after.pointer == before.pointer
        assert "verdicts-autosave.json was changed by another writer, not by the accept" in written.message
        assert "retake" not in written.message and "emptied" not in written.message


def test_accept_apply_reads_a_lost_answer_from_disk(tmp_path, monkeypatch):
    """`accept.accept_apply` judges a binary that ends without its answer by what is on disk: nothing written is a refusal that says the checkout is as the accept found it, everything written returns the whole accept with the snapshot's digest, and part of it is a partial write naming the part, never `current` alone; each message ends with the cause, never with the lines the binary said."""
    real_run = accept.snapshot_exec.run

    def run_then(kind):
        def run(arguments, stdin, **_options):
            if kind != "nothing":
                with ams_program.spawn_held():
                    process = subprocess.Popen(
                        [*sweep_binary.COMMAND, *arguments],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                assert process.stdin is not None
                process.stdin.write(stdin)
                process.stdin.close()
                if kind == "part":
                    _until(lambda: not all((home / name).exists() for name in OLDER), "the prune")
                    process.kill()
                process.wait(timeout=STOP_WAIT_SECONDS)
            raise accept.snapshot_exec.SnapshotAnswerError("the answer was lost")

        return run

    for kind in ("nothing", "all", "part"):
        root = tmp_path / kind
        root.mkdir()
        places = _accept_places(root, older_files=600 if kind == "part" else 0)
        home = places["home"]
        monkeypatch.setattr(accept.snapshot_exec, "run", run_then(kind))
        arguments: dict[str, Any] = dict(
            spec=SPEC, retake=False, swept=None, say=lambda _line: None, **places
        )
        if kind == "nothing":
            with pytest.raises(accept.Refused, match="are as the accept found them") as refused:
                accept.accept_apply(**arguments)
            assert str(refused.value).endswith(
                "(the sweep binary ended without its answer: the answer was lost)"
            )
        elif kind == "all":
            written = accept.accept_apply(**arguments)
            pointed = snapshot.read_pointer(places["pointer"])
            assert written.state == "all" and pointed is not None and pointed["digest"] == written.digest
            assert written.message.startswith("the accept is written whole: ")
        else:
            with pytest.raises(
                accept.PartlyWritten,
                match="review-snapshot.json is not written; verdicts-autosave.json is as found",
            ):
                accept.accept_apply(**arguments)
        monkeypatch.setattr(accept.snapshot_exec, "run", real_run)


# --- a Ctrl-C during the accept -------------------------------------------------------------

# A process that runs `accept.run`'s `--apply` over a checkout `_stopped_checkout` made, with the readiness check, the sweep and the reload stubbed, and stops where its second argument says: in the sweep (`sweep`), or in the reload it sends the open tabs (`tell`), each saying so in the file `driver-at`; or, with `build-read`, it puts a FIFO where the windows head of the build is once the refusals before the section are clear, so the binary waits on it inside its section, before its take installs anything.
_ACCEPT_DRIVER = """
import os, signal, sys, time
from pathlib import Path
from engine.pipeline import fixtures
from engine.pipeline import table as table_module
from engine.review import accept, accept_sweep, snapshot

# A suite in the background of a shell without job control starts this with SIGINT ignored.
signal.signal(signal.SIGINT, signal.default_int_handler)

root, stop_at = Path(sys.argv[1]), sys.argv[2]
tables = root / "build"

def at(where):
    (root / "driver-at").write_text(where)

def sweep(run=True):
    if stop_at == "sweep":
        at("sweep")
        time.sleep(120)
    return accept_sweep.Outcome(root / "var" / "review" / "accept-sweep.json", None, swept=False)

def section(real=accept.accept_apply, **arguments):
    if stop_at == "build-read":
        head = table_module.windows_head_path(tables)
        head.unlink()
        os.mkfifo(head)
    return real(**arguments)

accept.accept_apply = section

def tell(_store, _digest):
    if stop_at == "tell":
        at("tell")
        time.sleep(120)
    return False

sys.exit(
    accept.run(
        store=root / "verdicts-autosave.json",
        corpus=root / "engine" / "out" / "review",
        tables=tables,
        home=root / "home",
        pointer=root / "engine" / "review-snapshot.json",
        apply=True,
        readiness=lambda: ({"checks": {"corpus": {"level": "ok", "detail": "present"}}}, True),
        tell=tell,
        sweep=sweep,
        spec=fixtures.mini_spec(),
    )
)
"""


def _stopped_checkout(root: Path, *, older: int) -> dict:
    """A checkout that already has an accepted snapshot: the fixture build `after` (`make_snapshot.write_build`), a corpus manifest that shows it naming two human units, and a store approving both, accepted once in this process, after which the store is approved again and the build's kern table edited, so the next accept takes another snapshot. Beside the accepted one, `older` files in each of fifteen older snapshot directories give the take's prune, after its commit, time to be stopped in."""
    tables = root / "build"
    make_snapshot.write_build(tables, after=True)
    _write_json(root / "engine" / "out" / "review" / "manifest.json", _shown(tables))
    (root / AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
    places = dict(
        store=root / AUTOSAVE_NAME,
        corpus=root / "engine" / "out" / "review",
        tables=tables,
        home=root / "home",
        pointer=root / "engine" / "review-snapshot.json",
    )
    unswept = accept_sweep.Outcome(root / "var" / "review" / "accept-sweep.json", None, swept=False)
    assert (
        accept.run(
            store=places["store"],
            corpus=places["corpus"],
            tables=tables,
            home=places["home"],
            pointer=places["pointer"],
            apply=True,
            readiness=lambda: READY,
            tell=lambda _store, _digest: False,
            sweep=lambda run=True: unswept,
            spec=SPEC,
        )
        == 0
    )
    (root / AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
    (tables / "kern.tsv").write_text("# kern table, edited since the accept\n", encoding="utf-8")
    for name in OLDER:
        (places["home"] / name).mkdir()
        for index in range(older):
            (places["home"] / name / f"f{index}").write_bytes(b"x")
    return places


def _group_members(group: int) -> list[tuple[int, int]]:
    """(pid, resident bytes) of every live process in the process group `group`."""
    listing = subprocess.run(
        ["ps", "-A", "-o", "pid=,pgid=,rss=,stat="], capture_output=True, text=True
    ).stdout
    found = []
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) == 4 and int(parts[1]) == group and not parts[3].startswith("Z"):
            found.append((int(parts[0]), int(parts[2]) * 1024))
    return found


def _ps_binary(group: int) -> bool:
    listing = subprocess.run(["ps", "-A", "-o", "pgid=,command="], capture_output=True, text=True).stdout
    return any(
        line.split(None, 1)[0] == str(group) and "ams sweep accept-apply" in line
        for line in listing.splitlines()
        if line.strip()
    )


@pytest.mark.parametrize("stop", ["sweep", "store-lock", "build-read", "prune", "tell"])
def test_a_ctrl_c_ends_the_accept_saying_what_is_written(stop, tmp_path, monkeypatch):
    """A Ctrl-C, SIGINT to the accept's process group as a terminal sends it, reaching `accept.run` and the `ams sweep` process beside it, on a checkout that already has an accepted snapshot, at each point an `--apply` can be stopped: in the accept's sweep, before the section; while the binary waits for the store's lock, which another writer holds; while it reads the build, holding the lock, before its take installs anything; after its take's commit, while it prunes older snapshots; and in the reload sent to the open tabs, after the section. The accept exits 130 and its last lines say what is on disk, which is what is there: nothing written for the first three, the snapshot left current and the accept the one already made; the whole accept for the last two, which the binary finishes once its commit is made. A watchdog kills the whole group past 1 GB resident or 60 s and fails the test."""
    places = _stopped_checkout(tmp_path, older=600 if stop == "prune" else 0)
    before = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    held = store_lock(places["store"], quiet=True) if stop == "store-lock" else None
    if held is not None:
        held.__enter__()
    driver = subprocess.Popen(
        [sys.executable, "-c", _ACCEPT_DRIVER, str(tmp_path), stop],
        cwd=REPO_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    group = driver.pid
    killed: list[str] = []
    started = time.monotonic()

    def watch_until(condition, what: str) -> None:
        while not condition():
            members = _group_members(group)
            elapsed = time.monotonic() - started
            heavy = [pid for pid, resident in members if resident > 1 << 30]
            if heavy or elapsed > 60:
                killed.append(f"{what}: {'resident' if heavy else 'time'}")
                os.killpg(group, signal.SIGKILL)
                pytest.fail(f"the watchdog killed the accept: {killed}")
            if driver.poll() is not None and not condition():
                pytest.fail(f"the accept ended before {what}: {driver.communicate()}")
            time.sleep(0.005)

    try:
        if stop in ("sweep", "tell"):
            watch_until(lambda: (tmp_path / "driver-at").exists(), f"the {stop}")
        elif stop in ("store-lock", "build-read"):
            watch_until(lambda: _ps_binary(group), "the binary's start")
            time.sleep(0.5)
        else:
            watch_until(lambda: not all((places["home"] / name).exists() for name in OLDER), "the prune")
        os.killpg(group, signal.SIGINT)
        watch_until(lambda: driver.poll() is not None, "the accept's end")
        out, err = driver.communicate(timeout=5)
    finally:
        if held is not None:
            held.__exit__(None, None, None)
        if driver.poll() is None:
            os.killpg(group, signal.SIGKILL)
            driver.wait()
    assert driver.returncode == 130, (out, err)
    after = accept.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    lines = out.strip().splitlines()
    if stop in ("sweep", "store-lock", "build-read"):
        assert after == before
        if stop == "sweep":
            assert lines[-1] == "ERROR: interrupted before the accept's section. Nothing was written."
        else:
            assert lines[-1] == (
                f"ERROR: {places['home']}, review-snapshot.json and verdicts-autosave.json are as the accept found "
                "them (interrupted). Nothing was written."
            )
        assert not list(places["home"].glob(".taking-*"))
        return
    digest = snapshot.read_pointer(places["pointer"])
    assert digest is not None and after.current == digest["digest"][:12] != before.current
    assert json.loads(places["store"].read_text(encoding="utf-8"))["verdicts"] == []
    assert gzip.decompress(after.kept or b"") == ACCEPT_STORE
    assert lines[-1].startswith("next: commit review-snapshot.json with the edit it accepts")
    if stop == "prune":
        assert lines[-3] == (
            f"ERROR: the accept is written whole: the snapshot {after.current} is current under "
            f"{places['home']} and review-snapshot.json names it; verdicts-autosave.json is emptied, kept as found at "
            f"{places['store'].parent / accept.KEEP / accept.KEPT_STORE} (interrupted)."
        )
        assert lines[-2] == (
            "no open review tab is told to reload onto it: this checkout's review server does not listen, or did "
            "not take it"
        )
    else:
        assert lines[-2] == (
            f"ERROR: interrupted after the accept was written whole: the snapshot {after.current} is current and "
            "review-snapshot.json names it; verdicts-autosave.json is empty; the open review tabs may not be told "
            "to reload onto it."
        )


# --- a save that reaches the store after the accept emptied it --------------------------------


def _save_after_the_accept(store: Path, human: list[str], stamp: str) -> None:
    """A tab's save, sent again after the accept's lock turned it away, reaching the store the accept has just emptied, through the review server's locked save path."""
    from engine.review.serve import DELTA_FORMAT, receive_autosave_locked
    from engine.review.verdict_store import ServedCorpus, VerdictStore

    delta = {
        "format": DELTA_FORMAT,
        "manifest_generated_at": stamp,
        "sets": [
            {"unit": human[0], "verdict": "reject", "note": "after the accept", "at": "2026-12-17T23:59:59Z"}
        ],
    }
    status_code, reply = receive_autosave_locked(
        VerdictStore(store), json.dumps(delta).encode(), lambda: ServedCorpus(stamp, frozenset(human))
    )
    assert status_code == 200, reply


@pytest.mark.parametrize("ending", ["answer-lost", "ctrl-c"])
def test_an_accept_written_whole_stays_whole_when_a_save_reaches_the_store_before_it_is_judged(
    ending, repo, built, capsys, monkeypatch
):
    """The binary writes the whole accept, and then, before the caller reads what is on disk, a tab's save reaches the emptied store: the caller is held there, between the binary's end and its reading, with the answer lost or a Ctrl-C. The store no longer reads as empty, but the copy the accept kept changed in this run and unpacks to the store as it was found, so the accept is judged whole, says a save has reached the store since, and advises nothing that would rewrite the kept copy, which still holds the verdicts the accept took."""
    store = repo / AUTOSAVE_NAME
    found = store.read_bytes()
    real_run = accept.snapshot_exec.run

    def run_then_save(arguments, stdin, **options):
        ran = real_run(arguments, stdin, **options)
        if arguments[0] == "accept-apply" and options.get("lifeline"):
            _save_after_the_accept(store, HUMAN, STAMP)
            if ending == "ctrl-c":
                raise KeyboardInterrupt
            raise accept.snapshot_exec.SnapshotAnswerError("accept-apply answered other than one line")
        return ran

    monkeypatch.setattr(accept.snapshot_exec, "run", run_then_save)
    told: list[str] = []
    code = _run(repo, built, apply=True, tell=lambda _store, digest: told.append(digest) or True)
    out = capsys.readouterr().out
    current = snapshot.current(repo / "home")
    assert current is not None
    pointed = snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE)
    assert pointed is not None and pointed["digest"][:12] == current.name
    assert gzip.decompress((repo / accept.KEEP / accept.KEPT_STORE).read_bytes()) == found
    assert [record["note"] for record in json.loads(store.read_text(encoding="utf-8"))["verdicts"]] == [
        "after the accept"
    ]
    assert "retake" not in out and "remake" not in out and "Nothing was written" not in out
    assert "is emptied, kept as found at" in out and "and a save has reached it since" in out
    assert told == [current.name]
    if ending == "answer-lost":
        assert code == 0
        assert (
            "(the sweep binary ended without its answer: accept-apply answered other than one line)." in out
        )
        assert (
            "verdicts-autosave.json is emptied, and a save has reached it since; the open review tabs reload onto it"
            in out
        )
    else:
        assert code == 130
        assert "ERROR: the accept is written whole: " in out and "(interrupted)." in out
        assert "the open review tabs reload onto it" in out


def test_a_partial_accept_whose_kept_copy_is_new_advises_setting_it_aside_before_any_retake():
    """A pointer written and a store not seen empty, with a kept copy that changed in this run but is not the store as it was before (a save reached the store before the binary took its lock, and another after), is judged in part; the copy then holds the verdicts the accept took, so the remedy says to set it aside first and that an accept run again, the retake among them, replaces it."""
    found = b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "exported_at": "S", "verdicts": [\n{"unit": "u-1", "verdict": "approve", "note": "", "at": "1"}\n]}\n'
    taken = found.replace(b'"at": "1"', b'"at": "2"')
    since = b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "exported_at": "T", "verdicts": [\n{"unit": "u-2", "verdict": "reject", "note": "", "at": "3"}\n]}\n'
    pointer = json.dumps(
        {
            "format": "ams-review-snapshot-pointer/1",
            "snapshot_format": snapshot.SNAPSHOT_FORMAT,
            "digest": "a" * 64,
            "taken_at": "t",
            "python": None,
        }
    ).encode()
    before = accept.Held("bbbbbbbbbbbb", None, found, None)
    after = accept.Held("aaaaaaaaaaaa", pointer, since, gzip.compress(taken))
    written = accept.accept_written(
        before,
        after,
        store=Path("/r/verdicts-autosave.json"),
        home=Path("/r/home"),
        pointer=Path("/r/engine/review-snapshot.json"),
        stamp="S",
        retake=False,
        cause="interrupted",
    )
    assert written.state == "part"
    assert (
        "/r/var/keep/review-accept/store.json.gz holds the store the accept found, with the verdicts it took: copy it aside before anything else"
        in written.message
    )
    assert "`make review-accept ARGS='--apply --retake'` among them, replaces it" in written.message


def _no_compile(**_options) -> None:
    pytest.fail("the dry run built a program")


def _require_current_recording(monkeypatch, held: list[bool]) -> None:
    """Make `require_current` record whether this process holds the relink lock shared while it reads the stamp, then answer as it does. The lock's own enters and exits are counted, so no probe of the lock file disturbs a test running beside this one."""
    holding: list[int] = []

    class Counted(ams_program.RelinkLock):
        def __enter__(self):
            entered = super().__enter__()
            holding.append(self._mode)
            return entered

        def __exit__(self, *exc) -> None:
            holding.remove(self._mode)
            super().__exit__(*exc)

    real = ams_program.require_current

    def recording() -> None:
        held.append(fcntl.LOCK_SH in holding)
        real()

    monkeypatch.setattr(ams_program, "RelinkLock", Counted)
    monkeypatch.setattr(ams_program, "require_current", recording)


def test_the_dry_run_builds_nothing_and_with_a_stale_binary_says_so_after_the_refusals(
    repo, built, capsys, monkeypatch
):
    """A dry run builds nothing, as a fresh process runs it (no build yet in the process). It reads the binary's stamp holding the relink lock shared, as the land does. With the binary current it reads the store and plans the writes in it and builds nothing. With the binary stale, the sources having moved since its build, it runs no binary and builds none: it lists no writes, gives the refusals before the store's in the base's order, a pass holding the pass lock among them, then says it cannot read the store or list the writes and names `make ams`, and exits 1, writing nothing."""
    monkeypatch.setattr(ams_program, "_BUILT", False)
    monkeypatch.setattr(ams_program, "build_binary", _no_compile)
    before = (repo / AUTOSAVE_NAME).read_bytes()
    locked: list[bool] = []
    _require_current_recording(monkeypatch, locked)
    assert _run(repo, built) == 0
    assert "--apply would:\n  run the accept's sweep" in capsys.readouterr().out
    assert locked and all(locked)
    locked.clear()

    monkeypatch.setattr(ams_program, "_BUILT", False)
    monkeypatch.setattr(
        ams_program, "sources_digest", lambda root=None: "the sources as edited since the build"
    )
    monkeypatch.setattr(
        accept.snapshot_exec, "run", lambda *_arguments, **_options: pytest.fail("the dry run ran the binary")
    )
    with hold_flock(store_guards.pass_lock_path_for(repo / AUTOSAVE_NAME)):
        assert _run(repo, built) == 1
        held = store_guards.pass_refusal(repo / AUTOSAVE_NAME)
    assert locked == [True]
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == [
        "--apply would:",
        "  (not listed: the dry run builds nothing, and the sweep binary that reads the store and plans the writes is stale)",
        f"ERROR: --apply would refuse: {held}.",
        f"ERROR: the dry run cannot read the store or list the writes: the program at {ams_program.BINARY} is not the one its sources build; run `make ams`; a dry run builds nothing.",
        "dry run: nothing written; `make review-accept ARGS=--apply` writes the accept",
    ]
    _untouched(repo, before)


def test_a_spec_load_that_finds_no_program_that_runs_ends_the_apply_on_one_line(
    repo, built, capsys, monkeypatch
):
    """The command line hands the accept no spec, so the accept loads it, and that load is what first asks for the program."""

    def first_run_fails(*_args, **_named):
        raise ams_program.RunError("the program exited -9 on its first run: ")

    monkeypatch.setattr(spec_load, "default_dump", first_run_fails)
    monkeypatch.setattr(snapshot_exec, "load_spec", first_run_fails)
    before = (repo / AUTOSAVE_NAME).read_bytes()
    assert _run(repo, built, apply=True, retake=True, stamped=lambda _tables: True, spec=None) == 1
    assert "the spec does not load: the program exited -9 on its first run" in capsys.readouterr().out
    _untouched(repo, before)


def test_a_binary_that_fails_its_first_run_ends_the_apply_on_one_line(repo, built, capsys, monkeypatch):
    """A binary that builds but fails its first run, as one Gatekeeper stops does, ends `--apply` (here a retake, which runs no sweep before the section) on one line saying the home is as it was, as a binary that does not build does, and nothing is written."""

    def first_run_fails() -> None:
        raise ams_program.RunError("the sweep binary exited -9 on its first run: ")

    monkeypatch.setattr(ams_program, "ensure_built", first_run_fails)
    before = (repo / AUTOSAVE_NAME).read_bytes()
    assert _run(repo, built, apply=True, retake=True, stamped=lambda _tables: True) == 1
    out = capsys.readouterr().out.splitlines()[-1] + "\n"
    assert out == (
        f"ERROR: the sweep binary failed, and {repo / 'home'} is as it was: the sweep binary exited -9 on its first "
        "run:. Nothing was written.\n"
    )
    _untouched(repo, before)


def test_a_retake_after_an_accept_that_died_before_it_emptied_the_store_is_judged_by_what_the_files_hold(
    repo, built, capsys, monkeypatch
):
    """An accept that died between keeping the store and emptying it leaves the kept copy and the pointer written and the store as found. The retake it advises keeps the same bytes, so the kept copy does not change in this run, and empties the store; with its answer lost and a tab's save reaching the store before the caller reads it, the accept is judged whole by what the files hold, the kept copy unpacking to the store as this run found it and the store holding none of its verdicts: no "nothing was written", no other writer blamed, and no advice that rewrites the kept copy."""
    store = repo / AUTOSAVE_NAME
    found = store.read_bytes()
    assert _run(repo, built, apply=True) == 0
    kept_path = repo / accept.KEEP / accept.KEPT_STORE
    kept = kept_path.read_bytes()
    store.write_bytes(found)
    real_run = accept.snapshot_exec.run

    def run_then_save(arguments, stdin, **options):
        ran = real_run(arguments, stdin, **options)
        if arguments[0] == "accept-apply" and options.get("lifeline"):
            _save_after_the_accept(store, HUMAN, STAMP)
            raise accept.snapshot_exec.SnapshotAnswerError("accept-apply answered other than one line")
        return ran

    monkeypatch.setattr(accept.snapshot_exec, "run", run_then_save)
    capsys.readouterr()
    assert _run(repo, built, apply=True, retake=True, stamped=lambda _tables: True) == 0
    out = capsys.readouterr().out
    assert kept_path.read_bytes() == kept and gzip.decompress(kept) == found
    assert "the accept is written whole: " in out and "and a save has reached it since" in out
    assert "Nothing was written" not in out and "another writer" not in out
    assert "--retake'`" not in out and "remake" not in out


def _judged_from(before: accept.Held, after: accept.Held, *, retake: bool = False) -> accept.Written:
    return accept.accept_written(
        before,
        after,
        store=Path("/r/verdicts-autosave.json"),
        home=Path("/r/home"),
        pointer=Path("/r/engine/review-snapshot.json"),
        stamp="S",
        retake=retake,
        cause="interrupted",
    )


def _store_bytes(records: list[tuple[str, str, str]], exported: str = "t") -> bytes:
    return json.dumps(
        {
            "format": "ams-review-verdicts/1",
            "manifest_generated_at": "S",
            "exported_at": exported,
            "verdicts": [
                {"unit": unit, "verdict": verdict, "note": "", "at": at} for unit, verdict, at in records
            ],
        }
    ).encode()


def _pointer_bytes(digest: str) -> bytes:
    return json.dumps(
        {
            "format": "ams-review-snapshot-pointer/1",
            "snapshot_format": snapshot.SNAPSHOT_FORMAT,
            "digest": digest,
            "taken_at": "t",
            "python": None,
        }
    ).encode()


def test_what_an_accept_wrote_is_judged_by_what_the_files_hold_and_no_advice_rewrites_the_kept_copy_unannounced():
    """The sequences around a store the accept emptied, read from the files alone. Whole: an accept whose store a save reached since; a retake after an accept that died between the kept copy and the empty store, with a save since or without; a retake over a store found empty, with a save since. Not emptied, with advice that sets the kept copy aside before anything that replaces it and names the next step: an accept that died between the kept copy and the empty store, and one whose emptied store a tab refilled with every verdict it had. Nothing written: a tab cleared one verdict meanwhile, beside a kept copy of the same store from a run before."""
    old, new = "1" * 64, "2" * 64
    full = _store_bytes([(f"u-{index}", "approve", "a") for index in range(30)])
    one = _store_bytes([("u-7", "reject", "b")], "t3")
    less = _store_bytes([(f"u-{index}", "approve", "a") for index in range(29)], "t4")
    empty = _store_bytes([], "t1")
    whole = [
        (
            "a save since",
            accept.Held(old[:12], _pointer_bytes(old), full, gzip.compress(b"older")),
            accept.Held(new[:12], _pointer_bytes(new), one, gzip.compress(full)),
            True,
        ),
        (
            "a retake after a died accept, a save since",
            accept.Held(new[:12], _pointer_bytes(new), full, gzip.compress(full)),
            accept.Held(new[:12], _pointer_bytes(new), one, gzip.compress(full)),
            True,
        ),
        (
            "a retake after a died accept",
            accept.Held(new[:12], _pointer_bytes(new), full, gzip.compress(full)),
            accept.Held(new[:12], _pointer_bytes(new), empty, gzip.compress(full)),
            False,
        ),
        (
            "a retake over an empty store, a save since",
            accept.Held(old[:12], _pointer_bytes(old), _store_bytes([], "t0"), gzip.compress(full)),
            accept.Held(new[:12], _pointer_bytes(new), one, gzip.compress(_store_bytes([], "t0"))),
            True,
        ),
    ]
    for label, before, after, since in whole:
        written = _judged_from(before, after, retake=True)
        assert (written.state, written.saved_since) == ("all", since), label
        assert "retake" not in written.message and "another writer" not in written.message, label
    for label, before, after in [
        (
            "an accept that died before it emptied the store",
            accept.Held(old[:12], _pointer_bytes(old), full, gzip.compress(b"older")),
            accept.Held(new[:12], _pointer_bytes(new), full, gzip.compress(full)),
        ),
        (
            "a tab refilled the emptied store",
            accept.Held(old[:12], _pointer_bytes(old), full, gzip.compress(b"older")),
            accept.Held(
                new[:12],
                _pointer_bytes(new),
                _store_bytes([(f"u-{index}", "approve", "a") for index in range(30)], "t9"),
                gzip.compress(full),
            ),
        ),
    ]:
        written = _judged_from(before, after)
        assert written.state == "part", label
        assert "copy it aside before anything else" in written.message, label
        assert written.message.index("copy it aside") < written.message.index(
            "then `make review-accept ARGS='--apply --retake'` writes the rest"
        ), label
    written = _judged_from(
        accept.Held(new[:12], _pointer_bytes(new), full, gzip.compress(full)),
        accept.Held(new[:12], _pointer_bytes(new), less, gzip.compress(full)),
    )
    assert written.state != "all" and not written.saved_since


@pytest.mark.parametrize(
    "red",
    [
        None,
        run_build.Red("found", "pins", "Manual-pin gate failed"),
        run_build.Red("found", "replay", "a text settles otherwise"),
    ],
)
def test_the_remake_s_build_is_a_whole_build_into_the_directory_it_names(monkeypatch, tmp_path, red):
    """A gate's red leaves every file a snapshot takes, so it stops nothing: the commit was accepted, and what a gate reads beside the build may have changed since. A stage's red ends the command with its message."""
    asked: list[list[str]] = []
    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
    monkeypatch.setattr(
        run_build,
        "build",
        lambda options: asked.append(options) or run_build.Answer(red, True, red is None, (), {}, None),
    )
    command = ["build", "--out", str(tmp_path / "out")]
    if red is None or red.stage in run_build.GATE_STAGES:
        assert accept.main(command) == 0
    else:
        with pytest.raises(SystemExit, match="settles otherwise"):
            accept.main(command)
    assert asked == [[f"--directory={tmp_path / 'out'}"]]
