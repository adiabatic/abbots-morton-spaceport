"""Tests of the readiness check's Python side: `engine.review.status.compute_status`, which writes the request (`status_request`), runs `ams sweep review-status` and reads its answer, and answers not ready with every row not checked when the binary cannot answer; the review server's /status, which serves that dict; and the `verdict_ready` CLI's server row, checklist, summary line and exit status. The rows themselves are the binary's (`engine/sweep-blood/review_status.blood`), whose package's tests (`engine/sweep-blood/review_status_tests.blood` and the runs of the case folder `engine/sweep-blood/fixtures/runs/status/`, which `engine/test_program_runs_commands.py` runs) hold each one. Fixtures build a fake repo tree (a table-diff corpus's manifest and its shards, a snapshot and the tracked pointer that names it, the cycle summary and the verdict store) and stub the components' recompute, so no real build inputs are read."""

import fcntl
import gzip
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

import pytest

from engine.review import kern_changes, snapshot_exec, status
from engine.review.status import compute_status
from engine.test_review_kern_changes import kern_table
from engine.tools import ams_program, build_record, sweep_binary, verdict_ready

REPO = Path(__file__).resolve().parent.parent
STAMP = "2026-07-17T20:24:44Z"
FP = {
    "snapshot": "s",
    "tables": "t",
    "font_inputs": "f",
    "review_code": "r",
    "static": "x",
    "accept_sweep": "a",
}
HUMAN = ["u-1", "u-2", "u-3"]
AFTER_FONT_BYTES = b"OTTO-after"
GATE_NAMES = ("js", "engine_contracts", "conform", "make_test")


@pytest.fixture(autouse=True)
def _patient_with_other_workers(monkeypatch):
    """Let readiness wait as long as it takes for the relink lock, where a user's gives up after two seconds: the first test of each worker that needs the binary builds it under that lock, and the workers take turns. The tests of the short wait set their own."""
    monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", sweep_binary.TIMEOUT)


@pytest.fixture(scope="module", autouse=True)
def sweep_built():
    """The program built and stamped with its sources, which the readiness check, building nothing, requires (`ams_program.require_current`)."""
    ams_program.ensure_built()


@pytest.fixture
def no_compile(monkeypatch):
    """Fail any test that would build the binary: the readiness check builds nothing."""
    monkeypatch.setattr(ams_program, "_BUILT", False)
    monkeypatch.setattr(
        ams_program, "build_binary", lambda **_: pytest.fail("the readiness check built a program")
    )


def recompute(_repo):
    return dict(FP)


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def verdict(unit, kind="approve", at="2026-07-17T21:00:00Z"):
    return {"unit": unit, "verdict": kind, "note": "", "at": at}


def write_snapshot(repo: Path) -> str:
    """Write a snapshot `snapshot.load` reads of the small build `before` (`make_snapshot.write_build`) under the repo's snapshot home, as a take writes one but without the binary, point `current` at it, and return its digest."""
    import shutil

    from engine.fixtures import make_snapshot
    from engine.pipeline import table
    from engine.review import snapshot
    from engine.test_review_snapshot import content, record_digest

    before = repo / "before"
    make_snapshot.write_build(before, after=False)
    home = repo / status.SNAPSHOT_HOME
    staging = home / "staging"
    windows = staging / snapshot.WINDOWS_DIR
    windows.mkdir(parents=True)
    head = table.windows_head(before)
    for name in (
        table.WINDOWS_OUTPUT + ".head",
        table.windows_head_file(before).name,
        *(part.name for part in head.parts),
    ):
        shutil.copyfile(before / name, windows / name)
    shutil.copyfile(before / snapshot.FONT_NAME, staging / snapshot.FONT_NAME)
    (staging / snapshot.KERN_NAME).write_bytes(gzip.compress((before / "kern.tsv").read_bytes(), mtime=0))
    for name in (f"settlement-{table.TABLE}.tsv", f"joins-{table.TABLE}.tsv"):
        (staging / f"{name}.gz").write_bytes(gzip.compress((before / name).read_bytes(), mtime=0))
    (staging / f"certificates-{table.TABLE}.ndjson.gz").write_bytes(gzip.compress(b"", mtime=0))
    record = {
        "format": snapshot.SNAPSHOT_FORMAT,
        "digest": None,
        "taken_at": "2026-11-26T00:00:00Z",
        "python": "3",
        "tables_stamp": head.stamps[table.INPUTS_STAMP],
        "source": "engine/out/build",
        "files": {
            path.name: dict(zip(("sha256", "bytes"), content(path)))
            for path in sorted(staging.iterdir())
            if path.is_file()
        },
        "windows": {table.TABLE: {"table_digest": head.stamps[table.TABLE_DIGEST_STAMP]}},
    }
    record["digest"] = record_digest(record)
    (staging / snapshot.RECORD_NAME).write_text(json.dumps(record), encoding="utf-8")
    final = home / record["digest"][: snapshot.DIGEST_NAME_LENGTH]
    staging.rename(final)
    (home / snapshot.CURRENT_NAME).write_text(final.name + "\n", encoding="utf-8")
    return record["digest"]


def write_corpus(
    repo: Path, digest: str | None, *, units: int = 7, inputs_fp: str | Mapping[str, str | None] = "fresh"
) -> None:
    """A table-diff corpus of `units` units: the human units and two more machine-approved in `joins`, and the rest in `kerning`, which takes no verdict, with every shard beside it and the after font written to engine/out/build. `inputs_fp` "omit" records no fingerprint, so the readiness check computes no components."""
    from engine.review import snapshot

    review_dir = repo / "engine" / "out" / "review"
    human = HUMAN if units else []
    classes = (
        [
            {
                "id": "joins",
                "shards": ["units/joins.json"],
                "no_verdict": False,
                "unit_count": len(human) + 2,
            },
            {"id": "kerning", "shards": ["units/kerning.json"], "no_verdict": True, "unit_count": units - 5},
        ]
        if units
        else []
    )
    manifest: dict[str, object] = {
        "format": "ams-review-manifest/3",
        "mode": "table-diff",
        "generated_at": STAMP,
        "repo_head": "abc1234",
        "classes": classes,
        "human_unit_ids": human,
        "totals": {"units": units, "rows": units, "batches": 1 if units else 0},
        "baseline": {"commit": None, "taken_at": "2026-11-26T00:00:00Z", "digest": digest, "present": True},
        "fonts": {
            "after": {"file": "fonts/after.otf", "sha256": hashlib.sha256(AFTER_FONT_BYTES).hexdigest()}
        },
    }
    if inputs_fp == "fresh":
        manifest["inputs_fingerprint"] = dict(FP)
    elif inputs_fp != "omit":
        manifest["inputs_fingerprint"] = inputs_fp
    font = repo / "engine" / "out" / "build" / snapshot.FONT_NAME
    font.parent.mkdir(parents=True, exist_ok=True)
    font.write_bytes(AFTER_FONT_BYTES)
    _write(review_dir / "manifest.json", manifest)
    for meta in classes:
        _write(review_dir / meta["shards"][0], [])


def setup(
    repo: Path, *, units: int = 7, records=None, inputs_fp: str | Mapping[str, str | None] = "fresh"
) -> str:
    """A green checkout: a current snapshot the pointer names, a table-diff corpus built against it, a green cycle summary for that corpus, and a store stamped for it holding `records`, by default an approve on every human unit. Returns the snapshot's digest."""
    from engine.review import snapshot

    digest = write_snapshot(repo)
    _write(
        repo / status.POINTER,
        {
            "format": snapshot.POINTER_FORMAT,
            "snapshot_format": snapshot.SNAPSHOT_FORMAT,
            "digest": digest,
            "taken_at": "2026-11-26T00:00:00Z",
        },
    )
    write_corpus(repo, digest, units=units, inputs_fp=inputs_fp)
    _write(
        repo / "engine" / "out" / "cycle_summary.json",
        {
            "format": "ams-cycle-summary/1",
            "finished_at": "2026-07-17T21:30:00Z",
            "exit": "ok",
            "gates": {name: {"status": "passed", "green": True, "skip": None} for name in GATE_NAMES},
            "corpus": {
                "dir": "engine/out/review",
                "generated_at": STAMP,
                "inputs_fingerprint": dict(FP) if inputs_fp == "fresh" else None,
            },
        },
    )
    _write(
        repo / "verdicts-autosave.json",
        {
            "format": "ams-review-verdicts/1",
            "manifest_generated_at": STAMP,
            "exported_at": STAMP,
            "verdicts": [verdict(unit) for unit in HUMAN] if records is None else records,
        },
    )
    return digest


def paths(repo: Path) -> tuple[Path, Path, Path, Path, Path]:
    return (
        repo,
        repo / "engine" / "out" / "review",
        repo / "engine" / "out" / "build",
        repo / "verdicts-autosave.json",
        repo / "engine" / "out" / "cycle_summary.json",
    )


def call(repo, **kwargs):
    kwargs.setdefault("recompute_table_diff", recompute)
    return compute_status(*paths(repo), **kwargs)


def _readiness(repo, **kwargs):
    kwargs.setdefault("other_root", lambda root: None)
    kwargs.setdefault("recompute_table_diff", recompute)
    repo_root, review_dir, build_out, autosave_path, cycle_summary_path = paths(repo)
    return verdict_ready.readiness(
        repo_root=repo_root,
        review_dir=review_dir,
        build_out=build_out,
        autosave_path=autosave_path,
        cycle_summary_path=cycle_summary_path,
        **kwargs,
    )


# --- the request and the answer -----------------------------------------------------------


def test_a_green_checkout_reads_ready_through_the_binary(tmp_path, no_compile):
    """The status dict is the binary's answer as `json.loads` reads it, every row in the order `status.ROWS` names and every blocking row passing."""
    setup(tmp_path)
    result = call(tmp_path)
    assert result["ready"] is True
    assert list(result) == ["ready", "corpus", "checks", "orphans", "conflicts"]
    assert tuple(result["checks"]) == status.ROWS
    assert all(result["checks"][name]["level"] == "ok" for name in status.BLOCKING)
    assert result["corpus"] == {
        "dir": str(tmp_path / "engine" / "out" / "review"),
        "generated_at": STAMP,
        "repo_head": "abc1234",
        "mode": "table-diff",
    }


def test_the_request_carries_the_components_and_git_only_when_a_row_compares_them(tmp_path, monkeypatch):
    """The components are recomputed only when the manifest records a fingerprint, and a recompute that raises sends none; git is asked only when the manifest's baseline names a digest. The human unit ids go sorted, and the pointer and the snapshot home default under the repo root."""
    from engine.review import snapshot

    asked: list[Path] = []
    monkeypatch.setattr(
        snapshot, "git_facts", lambda root: asked.append(root) or {"commit": "c", "digest": "d"}
    )
    setup(tmp_path)
    request = status.status_request(
        *paths(tmp_path), human_ids=frozenset({"u-2", "u-1"}), recompute_table_diff=recompute
    )
    assert request == {
        "format": status.STATUS_REQUEST_FORMAT,
        "repo_root": str(tmp_path),
        "review_dir": str(tmp_path / "engine" / "out" / "review"),
        "build_out": str(tmp_path / "engine" / "out" / "build"),
        "autosave": str(tmp_path / "verdicts-autosave.json"),
        "cycle_summary": str(tmp_path / "engine" / "out" / "cycle_summary.json"),
        "pointer": str(tmp_path / status.POINTER),
        "snapshot_home": str(tmp_path / status.SNAPSHOT_HOME),
        "human_ids": ["u-1", "u-2"],
        "components": FP,
        "git": {"commit": "c", "digest": "d"},
    }
    assert asked == [tmp_path]

    def failed(_root):
        raise RuntimeError("the recompute failed")

    assert status.status_request(*paths(tmp_path), recompute_table_diff=failed)["components"] is None
    write_corpus(tmp_path, None, inputs_fp="omit")
    asked.clear()
    request = status.status_request(
        *paths(tmp_path), recompute_table_diff=lambda _root: pytest.fail("recomputed for no fingerprint")
    )
    assert request["components"] is None and request["human_ids"] is None
    assert request["git"] == {"commit": None, "digest": None} and asked == []


# --- a binary that cannot answer ------------------------------------------------------------


def _fake_binary(directory: Path, script: str, monkeypatch) -> None:
    """Point the program at a shell script that reads its request and runs `script`, stamped as current, so the readiness check spawns it."""
    fake = directory / "ams sweep"
    fake.write_text(f"#!/bin/sh\ncat > /dev/null\n{script}\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(ams_program, "BINARY", fake)
    monkeypatch.setattr(sweep_binary, "COMMAND", (str(fake),))
    ams_program.record_path().write_text(
        build_record.record_text(fake, ams_program.sources_digest()), encoding="utf-8"
    )


def _cannot_answer(case: str, tmp_path: Path, monkeypatch) -> tuple[str, str, TextIO | None]:
    """Put the program in the state `case` names, and return the reason the rows should give, the remedy, and a lock to hold while asking (or None). The relink lock is one of the test's own, so a build of the real binary in another worker cannot make a state read as busy."""
    lock = None
    monkeypatch.setattr(ams_program, "LOCK_PATH", tmp_path / "relink.lock")
    if case == "stale":
        stale = tmp_path / "stale-stamp"
        stale.write_text("0" * 64 + "\n", encoding="utf-8")
        monkeypatch.setattr(ams_program, "record_path", lambda: stale)
        return "is not the one its sources build", status.BUILD_REMEDY, lock
    if case == "missing":
        monkeypatch.setattr(ams_program, "BINARY", tmp_path / "bin" / "ams sweep")
        monkeypatch.setattr(sweep_binary, "COMMAND", (str(tmp_path / "bin" / "ams sweep"),))
        return "there is no sweep binary at", status.BUILD_REMEDY, lock
    if case == "busy":
        path = tmp_path / "relink.lock"
        monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", 0.3)
        lock = path.open("w")
        fcntl.flock(lock, fcntl.LOCK_EX)
        return "a build of the sweep binary holds", status.BUSY_REMEDY, lock
    (tmp_path / "bin").mkdir()
    if case == "garbage":
        _fake_binary(tmp_path / "bin", "echo 'not json'", monkeypatch)
        return (
            "the sweep binary's readiness answer does not read: review-status's answer is not JSON",
            status.BUILD_REMEDY,
            lock,
        )
    if case == "refused":
        _fake_binary(
            tmp_path / "bin",
            "echo 'ams sweep: -: the request is not an ams-review-status-request/2 request' >&2; exit 1",
            monkeypatch,
        )
        return (
            "the sweep binary refused the readiness request: -: the request is not an ams-review-status-request/2 request",
            status.BUILD_REMEDY,
            lock,
        )
    if case == "killed":
        _fake_binary(tmp_path / "bin", "kill -9 $$", monkeypatch)
        return "does not read: the sweep binary exited -9 on review-status", status.BUILD_REMEDY, lock
    if case == "ready-while-failing":
        answer = {
            "format": status.STATUS_ANSWER_FORMAT,
            "status": {
                "ready": True,
                "corpus": {"dir": "d", "generated_at": STAMP, "repo_head": None, "mode": None},
                "checks": {"corpus": {"level": "fail", "detail": "no", "remedy": None}},
                "orphans": {},
                "conflicts": {},
            },
        }
        _fake_binary(tmp_path / "bin", f"echo '{json.dumps(answer)}'", monkeypatch)
        return "does not read: review-status answered {'ready': True", status.BUILD_REMEDY, lock
    if case == "moved":
        _fake_binary(tmp_path / "bin", "echo 'not json'", monkeypatch)
        monkeypatch.setattr(snapshot_exec, "_LOADED", "the Python this process loaded")
        return (
            "the Python that reads it has changed since this process loaded it",
            status.RERUN_REMEDY,
            lock,
        )
    if case == "refused-moved":
        _fake_binary(
            tmp_path / "bin",
            "echo 'ams sweep: -: the request is not an ams-review-status-request/2 request' >&2; exit 1",
            monkeypatch,
        )
        monkeypatch.setattr(snapshot_exec, "_LOADED", "the Python this process loaded")
        return (
            "refused the readiness request: -: the request is not an ams-review-status-request/2 request; the Python that writes it has changed since this process loaded it",
            status.RERUN_REMEDY,
            lock,
        )
    if case == "stamp-not-text":
        (tmp_path / "stamp").write_bytes(b"\xff\xfe")
        monkeypatch.setattr(ams_program, "record_path", lambda: tmp_path / "stamp")
        return "is not the one its sources build", status.BUILD_REMEDY, lock
    assert case == "not-executable"
    _fake_binary(tmp_path / "bin", "echo 'not json'", monkeypatch)
    ams_program.BINARY.chmod(0o644)
    return "the sweep binary did not run: [Errno 13] Permission denied", status.BUILD_REMEDY, lock


CANNOT_ANSWER = (
    "stale",
    "missing",
    "busy",
    "garbage",
    "refused",
    "killed",
    "ready-while-failing",
    "moved",
    "refused-moved",
    "not-executable",
    "stamp-not-text",
)


@pytest.mark.parametrize("case", CANNOT_ANSWER)
def test_a_binary_that_cannot_answer_fails_every_row_it_computes_as_not_checked(
    tmp_path, monkeypatch, no_compile, capsys, case
):
    """The readiness check builds nothing and waits on a build only `sweep_binary.BUSY_WAIT_SECONDS`, so a binary that is missing or stale, a build that holds the relink lock, and an answer the check does not read (not JSON, a refusal, a crash, a status that calls the corpus ready while a blocking row fails, a binary that does not start) a request the binary refuses, and a stamp beside the binary that does not read as text each give a complete status that is not ready, every row the binary computes failing as not checked with one reason and one remedy, and no traceback: `make ams`, waiting for the build, or, once the Python that writes the request and reads the answer has changed on disk since this process loaded it, starting the asking process again, here a command, which is run again. Nothing is recomputed for a binary found unable to answer first. The server row is computed as usual, the checklist draws every row with its remedy and ends NOT READY, the summary line says the diff was not checked, and `make verdict-ready` exits 1."""
    setup(tmp_path)
    monkeypatch.setattr(status, "_in_review_server", lambda: False)
    reason, remedy, lock = _cannot_answer(case, tmp_path, monkeypatch)
    recompute_for = recompute
    if case in ("stale", "missing", "busy", "stamp-not-text"):
        recompute_for = lambda _root: pytest.fail("recomputed for a binary that cannot answer")  # noqa: E731
    started = time.monotonic()
    try:
        result, ready = _readiness(tmp_path, listening=lambda: True, recompute_table_diff=recompute_for)
    finally:
        if lock is not None:
            lock.close()
    assert time.monotonic() - started < 5
    assert ready is False and result["ready"] is False
    assert list(result["checks"]) == [*status.ROWS, "kerning", "server"]
    details = {result["checks"][name]["detail"] for name in status.ROWS}
    assert len(details) == 1
    (detail,) = details
    assert detail.startswith("Not checked: ") and reason in detail, detail
    assert {result["checks"][name]["remedy"] for name in status.ROWS} == {remedy}
    assert {result["checks"][name]["level"] for name in status.ROWS} == {"fail"}
    assert result["checks"]["blanks"]["count"] is None
    assert result["checks"]["server"] == {"level": "ok", "detail": "listening on port 7294", "remedy": None}
    assert result["corpus"] == {
        "dir": str(tmp_path / "engine" / "out" / "review"),
        "generated_at": STAMP,
        "repo_head": "abc1234",
        "mode": "table-diff",
    }
    for kept in (result["orphans"], result["conflicts"]):
        assert kept == {"count": None, "newest_at": None, "file": None, "recent": []}
    lines = verdict_ready.checklist(result, ready)
    for name in status.ROWS:
        assert f"  ✗ {name}: {detail}" in lines
    assert lines.count(f"      remedy: {remedy}") == len(status.ROWS)
    assert "  ✓ server: listening on port 7294" in lines and lines[-1] == "NOT READY"
    assert verdict_ready.diff_summary_line(result) == f"review diff: {detail}"
    json.dumps(result)

    monkeypatch.setattr(
        verdict_ready,
        "readiness",
        lambda: (result, ready),
    )
    monkeypatch.setattr(sys, "argv", ["verdict_ready"])
    with pytest.raises(SystemExit) as exited:
        verdict_ready.main()
    assert exited.value.code == 1
    assert capsys.readouterr().out.splitlines() == lines


def test_a_corpus_with_no_readable_manifest_is_named_by_its_directory_alone_when_the_binary_cannot_answer(
    tmp_path, monkeypatch, no_compile
):
    (tmp_path / "engine" / "out" / "review").mkdir(parents=True)
    _cannot_answer("stale", tmp_path, monkeypatch)
    result = call(tmp_path)
    assert result["ready"] is False and tuple(result["checks"]) == status.ROWS
    assert result["corpus"] == {
        "dir": str(tmp_path / "engine" / "out" / "review"),
        "generated_at": None,
        "repo_head": None,
        "mode": None,
    }


def test_a_stamp_that_does_not_read_as_text_is_a_stale_binary(tmp_path, monkeypatch):
    """`ams_program.require_current` reads a stamp of bytes that are not UTF-8 as no stamp, so the binary is stale, never a decode error."""
    (tmp_path / "stamp").write_bytes(b"\xff\xfe")
    monkeypatch.setattr(ams_program, "record_path", lambda: tmp_path / "stamp")
    with pytest.raises(ams_program.StaleError, match="is not the one its sources build"):
        ams_program.require_current()


def test_the_remedy_for_python_that_moved_names_the_process_that_asks(monkeypatch):
    """A process whose Python changed under it is mended by starting it again: the review server, which `serve.main` marks by importing livereload, is restarted, and a command is run again."""
    monkeypatch.delitem(sys.modules, "livereload", raising=False)
    assert status._code_moved_remedy() == status.RERUN_REMEDY
    monkeypatch.setitem(sys.modules, "livereload", sys)
    assert status._code_moved_remedy() == status.RESTART_REMEDY


# --- the components the binary compares -----------------------------------------------------


def test_the_binary_compares_exactly_the_fingerprints_components_and_warns_only_for_the_asset_ones(tmp_path):
    """The binary's freshness row compares the components `fingerprint.TABLE_DIFF_COMPONENTS` names, in its order, and of them warns, moving alone, exactly for `shards.ASSET_COMPONENTS`; so an edit to either Python list or to the binary's own (`TABLE_DIFF_COMPONENTS` and `ASSET_COMPONENT` in `engine/sweep-blood/review_status.blood`) fails here, naming the other side."""
    from engine.pipeline import fingerprint
    from engine.review import shards

    components = {name: f"value of {name}" for name in fingerprint.TABLE_DIFF_COMPONENTS}
    setup(tmp_path, inputs_fp=components)
    freshness = call(tmp_path, recompute_table_diff=lambda _root: dict(components))["checks"]["freshness"]
    assert list(freshness["components"]) == list(fingerprint.TABLE_DIFF_COMPONENTS), freshness
    assert set(freshness["components"].values()) == {"fresh"}, freshness
    for name in fingerprint.TABLE_DIFF_COMPONENTS:
        moved = {**components, name: "a new value"}
        freshness = call(tmp_path, recompute_table_diff=lambda _root, moved=moved: moved)["checks"][
            "freshness"
        ]
        assert freshness["components"][name] == "stale", (name, freshness)
        assert freshness["level"] == ("warn" if name in shards.ASSET_COMPONENTS else "fail"), (
            name,
            freshness,
        )


def test_a_component_the_fingerprint_gains_that_the_binary_lacks_is_not_ready(tmp_path, monkeypatch):
    """A component added to the fingerprint on the Python side, recorded in the manifest and computed now, which the binary's list lacks, fails the freshness row, naming it, rather than being passed over."""
    from engine.pipeline import fingerprint

    monkeypatch.setattr(fingerprint, "TABLE_DIFF_COMPONENTS", (*fingerprint.TABLE_DIFF_COMPONENTS, "shaper"))
    setup(tmp_path, inputs_fp={**FP, "shaper": "the value the corpus was built with"})
    result = call(
        tmp_path, recompute_table_diff=lambda _root: {**FP, "shaper": "the value the sources give now"}
    )
    freshness = result["checks"]["freshness"]
    assert result["ready"] is False and freshness["level"] == "fail"
    assert "shaper" in freshness["detail"] and "does not compare" in freshness["detail"]


# --- a corpus that moves during the check ----------------------------------------------------


def _spy_request(monkeypatch, before=None) -> list[dict]:
    """Record each readiness request the binary is sent, running `before` between the request and the binary's read."""
    sent: list[dict] = []
    run = snapshot_exec.run

    def spied(arguments, stdin, **kwargs):
        if arguments[0] == "review-status":
            sent.append(json.loads(stdin))
            if before is not None:
                before()
        return run(arguments, stdin, **kwargs)

    monkeypatch.setattr(snapshot_exec, "run", spied)
    return sent


def test_caller_held_human_ids_go_only_when_they_are_the_manifests(tmp_path, monkeypatch):
    """The review server reads the served corpus's human unit ids before the check reads the manifest, so ids that are not the ones that manifest lists, as across a land between the two reads, are not sent, and the binary counts the blanks over the ids of the manifest it reads."""
    setup(tmp_path, records=[verdict("u-1")])
    sent = _spy_request(monkeypatch)
    assert call(tmp_path, human_ids=frozenset(HUMAN))["checks"]["blanks"]["count"] == 2
    assert sent[-1]["human_ids"] == HUMAN
    result = call(tmp_path, human_ids=frozenset({"u-1"}))
    assert sent[-1]["human_ids"] is None
    assert result["checks"]["blanks"]["count"] == 2 and result["checks"]["diff"]["human"] == 3


@pytest.mark.parametrize("asker", ["command", "server"])
def test_a_corpus_that_lands_between_the_two_reads_of_the_manifest_is_not_checked(
    tmp_path, monkeypatch, asker
):
    """When the corpus the binary reads is not the one the check read to write the request (a pass landed one between the two reads), the rows that rest on that read, the components computed or left out, the human ids sent and the baseline git was asked about, fail as not checked, saying the corpus changed during the check, and the status is not ready; the other rows are the binary's, over the new corpus. A command is told to run again, and the server's next check reads the new corpus."""
    setup(tmp_path)
    monkeypatch.setattr(status, "_in_review_server", lambda: asker == "server")
    new = "2026-07-18T00:00:00Z"

    def land():
        for path, change in (
            (tmp_path / "engine" / "out" / "review" / "manifest.json", lambda d: d.update(generated_at=new)),
            (
                tmp_path / "engine" / "out" / "cycle_summary.json",
                lambda d: d["corpus"].update(generated_at=new),
            ),
            (tmp_path / "verdicts-autosave.json", lambda d: d.update(manifest_generated_at=new)),
        ):
            document = json.loads(path.read_text())
            change(document)
            path.write_text(json.dumps(document))

    _spy_request(monkeypatch, before=land)
    result = call(tmp_path)
    assert result["ready"] is False and result["corpus"]["generated_at"] == new
    expected = {
        "level": "fail",
        "detail": "Not checked: the corpus changed while this check read it; the next check reads the new one.",
        "remedy": status.RERUN_REMEDY if asker == "command" else None,
    }
    assert result["checks"]["freshness"] == expected
    assert result["checks"]["diff"] == expected
    assert result["checks"]["blanks"] == {**expected, "count": None}
    for name in ("corpus", "gates", "snapshot", "verdict_store"):
        assert result["checks"][name]["level"] == "ok", name
    assert status._readable(result)


def test_a_manifest_rewritten_during_the_check_with_its_stamp_kept_is_not_checked(tmp_path, monkeypatch):
    """A manifest replaced between the check's read and the binary's, its `generated_at` kept, as an in-place refresh of the app's files rewrites it or a hand edit drops its fingerprint, leaves the rows that rest on the check's read not checked too, rather than reporting the recompute the first read decided against as failed."""
    setup(tmp_path)
    monkeypatch.setattr(status, "_in_review_server", lambda: False)
    manifest_path = tmp_path / "engine" / "out" / "review" / "manifest.json"
    original = manifest_path.read_text()
    document = json.loads(original)
    document.pop("inputs_fingerprint")
    manifest_path.write_text(json.dumps(document))
    _spy_request(monkeypatch, before=lambda: manifest_path.write_text(original))
    result = call(tmp_path)
    assert result["ready"] is False and result["corpus"]["generated_at"] == STAMP
    assert result["checks"]["freshness"]["detail"].startswith(
        "Not checked: the corpus changed while this check read it"
    )
    assert result["checks"]["blanks"]["count"] is None


# --- the review server's /status -------------------------------------------------------------

SERVER_CHILD = """
import json, sys
from pathlib import Path
from engine.review import serve, snapshot_exec
from engine.tools import ams_program, sweep_binary
root = Path(sys.argv[1])
patch = json.loads(sys.argv[3])
# As the tests' own process waits (`_patient_with_other_workers`).
sweep_binary.BUSY_WAIT_SECONDS = sweep_binary.TIMEOUT
serve.REPO_ROOT = root
serve.REVIEW_DIR = root / "engine" / "out" / "review"
serve.BUILD_OUT = root / "engine" / "out" / "build"
serve.RUNES_DIR = root / "glyph_data" / "runes"
serve.CYCLE_SUMMARY_PATH = root / "engine" / "out" / "cycle_summary.json"
serve.AUTOSAVE_PATH = root / "verdicts-autosave.json"
serve.PORT = int(sys.argv[2])
if "stamp" in patch:
    ams_program.record_path = lambda: Path(patch["stamp"])
if "binary" in patch:
    ams_program.BINARY = Path(patch["binary"])
    sweep_binary.COMMAND = (patch["binary"],)
if "lock" in patch:
    ams_program.LOCK_PATH = Path(patch["lock"])
    sweep_binary.BUSY_WAIT_SECONDS = 0.3
if patch.get("moved"):
    snapshot_exec._LOADED = "the Python this process loaded"
serve.main()
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _get(port: int, path: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=60) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _server_status(root: Path, patch: dict) -> tuple[int, dict]:
    """Start `serve.main` in a child process on a free port with its paths under `root` and the program patched as `patch` says, and return what its /status answers."""
    port = _free_port()
    child = subprocess.Popen(
        [sys.executable, "-c", SERVER_CHILD, str(root), str(port), json.dumps(patch)],
        cwd=REPO,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if _get(port, "/capabilities")[0] == 200:
                    break
            except OSError:
                pass
            if child.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("the review server did not start")
            time.sleep(0.1)
        code, body = _get(port, "/status")
        return code, json.loads(body)
    finally:
        child.send_signal(signal.SIGTERM)
        try:
            child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def test_the_review_servers_status_serves_the_binarys_answer_and_the_not_checked_status(tmp_path):
    """/status runs through the server's real handler on a port of its own: it serves the dict `status.compute_status` gives over the server's paths, its in-memory store's file read by the binary, and while the binary is stale, busy or answers what the server's Python does not read, a 200 with the status that is not ready, every row not checked with its remedy."""
    setup(tmp_path, inputs_fp="omit")
    root, review_dir, build_out, autosave_path, cycle_summary_path = paths(tmp_path)
    direct = compute_status(
        root,
        review_dir,
        build_out,
        autosave_path,
        cycle_summary_path,
        human_ids=status.load_human_unit_ids(review_dir),
    )
    code, served = _server_status(tmp_path, {})
    assert code == 200 and served == direct
    assert served["checks"]["verdict_store"]["detail"] == (
        "The autosave is aligned with this corpus and holds 3 effective verdicts."
    )

    stale = tmp_path / "stale-stamp"
    stale.write_text("0" * 64 + "\n", encoding="utf-8")
    lock_path = tmp_path / "relink.lock"
    fake = tmp_path / "bin" / "ams sweep"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\ncat > /dev/null\necho 'not json'\n", encoding="utf-8")
    fake.chmod(0o755)
    build_record.record_path(fake).write_text(
        build_record.record_text(fake, ams_program.sources_digest()), encoding="utf-8"
    )
    for patch, remedy in (
        ({"stamp": str(stale)}, status.BUILD_REMEDY),
        ({"lock": str(lock_path)}, status.BUSY_REMEDY),
        ({"binary": str(fake)}, status.BUILD_REMEDY),
        ({"binary": str(fake), "moved": True}, status.RESTART_REMEDY),
    ):
        with lock_path.open("w") as lock:
            if "lock" in patch:
                fcntl.flock(lock, fcntl.LOCK_EX)
            code, served = _server_status(tmp_path, patch)
        assert code == 200, patch
        assert served["ready"] is False and tuple(served["checks"]) == status.ROWS, patch
        assert {row["remedy"] for row in served["checks"].values()} == {remedy}, patch
        assert all(row["detail"].startswith("Not checked: ") for row in served["checks"].values()), patch
        assert served["corpus"]["generated_at"] == STAMP


# --- the checklist, the summary line and the server row ---------------------------------------


def test_the_checklist_prints_the_rows_in_their_order(tmp_path):
    setup(tmp_path)
    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert list(result["checks"]) == list(verdict_ready.CHECK_ORDER)
    lines = verdict_ready.checklist(result, ready)
    rows = [line[4:].split(":")[0] for line in lines if line[2:3] in ("✓", "!", "✗")]
    assert rows == list(verdict_ready.CHECK_ORDER)
    assert lines[-1] == f"READY - adjudicate at {verdict_ready.QUEUE_URL}"


def test_the_summary_line_counts_the_changes_and_the_checklist_names_the_accept_once_due(tmp_path):
    """The cycle's summary line counts the diff row's changes, and once every human unit is verdicted and none rejected the checklist prints the accept as the diff row's remedy under a READY line."""
    setup(tmp_path, records=[verdict("u-1"), verdict("u-2", "reject"), verdict("u-3", "skip")])
    result, _ready = _readiness(tmp_path, listening=lambda: True)
    assert verdict_ready.diff_summary_line(result) == (
        "review diff: 7 unaccepted changes since the snapshot taken at 2026-11-26T00:00:00Z (3 need a verdict)"
    )
    setup_store = tmp_path / "verdicts-autosave.json"
    document = json.loads(setup_store.read_text())
    document["verdicts"] = [verdict(unit, "either") for unit in HUMAN]
    setup_store.write_text(json.dumps(document))
    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert ready is True
    assert "      remedy: make review-accept ARGS=--apply" in verdict_ready.checklist(result, ready)
    assert verdict_ready.diff_summary_line({"checks": {}}) is None


def test_a_corpus_with_no_change_says_so_on_its_ready_line(tmp_path):
    setup(tmp_path, units=0, records=[])
    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert ready is True
    assert verdict_ready.checklist(result, ready)[-1] == (
        "READY - no unaccepted changes since the snapshot taken at 2026-11-26T00:00:00Z"
    )


@pytest.mark.parametrize("units", (0, 7))
def test_the_cycles_lines_count_the_differences_no_unit_shows(tmp_path, units):
    """The cycle's summary line and the READY line each count the differences between the fonts that the manifest says no unit shows, whether or not the corpus has changes, and the corpus stays ready."""
    setup(tmp_path, units=units, records=[verdict(unit, "either") for unit in HUMAN] if units else [])
    path = tmp_path / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["font_changes"] = {"glyphs": {}, "kern": {}, "unshown": ["the gasp table is gone"]}
    path.write_text(json.dumps(manifest))
    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert ready is True
    lines = verdict_ready.checklist(result, ready)
    for line in (lines[-1], verdict_ready.diff_summary_line(result)):
        assert line is not None and line.endswith(
            "; 1 difference no unit shows, which `make review-accept` lists"
        ), line
    assert lines[-1].startswith("READY - ")


@pytest.mark.parametrize(
    ("followed", "tail"),
    (
        ([], None),
        (
            [{"config": "ss04", "count": 444, "complete": True, "letter": "·Ah", "text": "·She·It·May·Ah"}],
            "444 knock-on changes under ss04 have no unit of their own, such as ·Ah in ·She·It·May·Ah",
        ),
        (
            [
                {
                    "config": "ss04",
                    "count": 12000,
                    "complete": False,
                    "letter": "·Ah",
                    "text": "·She·It·May·Ah",
                }
            ],
            "At least 12,000 knock-on changes under ss04 have no unit of their own, such as ·Ah in ·She·It·May·Ah",
        ),
        (
            [
                {
                    "config": "ss03",
                    "count": 1,
                    "complete": True,
                    "letter": "·Day+Utter",
                    "text": "·Day·Utter",
                },
                {
                    "config": "ss04",
                    "count": 1407,
                    "complete": False,
                    "letter": "·Ah",
                    "text": "·She·It·May·Ah",
                },
            ],
            "At least 1,408 knock-on changes, 1 under ss03 and at least 1,407 under ss04, have no unit of their own, such as ·Day+Utter in ·Day·Utter under ss03",
        ),
        (
            [
                {
                    "config": "default",
                    "count": 874,
                    "complete": False,
                    "letter": "·Ah",
                    "text": "·She·It·May·Ah",
                },
                {"config": "ss05", "count": 0, "complete": False, "letter": "", "text": ""},
                {"config": "ss03+ss05", "count": 0, "complete": False, "letter": "", "text": ""},
                {"config": "ss07", "count": 0, "complete": False, "letter": "", "text": ""},
            ],
            "At least 874 knock-on changes under default have no unit of their own, such as ·Ah in ·She·It·May·Ah. Not counted: ss05, ss03+ss05 and ss07",
        ),
        (
            [
                {"config": "ss05", "count": 0, "complete": False, "letter": "", "text": ""},
                {"config": "ss07", "count": 0, "complete": False, "letter": "", "text": ""},
            ],
            "Knock-on changes under ss05 and ss07 were not counted",
        ),
        (
            [{"config": "ss04", "count": 1, "complete": True, "letter": "·Ah", "text": "·She·It·May·Ah"}],
            "1 knock-on change under ss04 has no unit of its own: ·Ah in ·She·It·May·Ah",
        ),
    ),
)
def test_the_cycles_lines_count_the_knock_on_changes_with_no_unit(tmp_path, followed, tail):
    """The diff row, the cycle's summary line and the READY line say how many knock-on changes have no unit of their own, from the manifest's `followed`, "at least" so many where the budget of follow texts ended a count, and say nothing where it lists none; the corpus stays ready."""
    setup(tmp_path, units=7, records=[verdict(unit, "either") for unit in HUMAN])
    path = tmp_path / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["followed"] = followed
    path.write_text(json.dumps(manifest))
    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert ready is True
    diff = result["checks"]["diff"]
    lines = verdict_ready.checklist(result, ready)
    if tail is None:
        assert diff["followed"] is None
        assert "knock-on" not in diff["detail"] and "knock-on" not in lines[-1]
        return
    assert diff["followed"] == f"{tail}."
    assert diff["detail"].endswith(f" {tail}.")
    beside = tail[:1].lower() + tail[1:]
    for line in (lines[-1], verdict_ready.diff_summary_line(result)):
        assert line is not None and line.endswith(f"; {beside}"), line


def test_readiness_adds_the_server_row_and_gates_ready_on_it(tmp_path):
    setup(tmp_path)
    result, ready = _readiness(tmp_path, listening=lambda: False)
    assert ready is False
    assert result["ready"] is True
    assert result["checks"]["server"]["level"] == "fail"
    assert result["checks"]["server"]["remedy"] == "make review-serve"
    lines = verdict_ready.checklist(result, ready)
    assert "  ✗ server: not listening on port 7294" in lines
    assert "      remedy: make review-serve" in lines
    assert lines[-1] == "NOT READY"

    result, ready = _readiness(tmp_path, listening=lambda: True)
    assert ready is True
    lines = verdict_ready.checklist(result, ready)
    assert "  ✓ server: listening on port 7294" in lines
    assert lines[-1] == f"READY - adjudicate at {verdict_ready.QUEUE_URL}"


def test_readiness_fails_the_server_row_for_a_server_that_serves_another_checkout(tmp_path):
    setup(tmp_path)
    result, ready = _readiness(tmp_path, listening=lambda: True, other_root=lambda root: "/elsewhere")
    assert ready is False
    assert result["checks"]["server"]["level"] == "fail"
    lines = verdict_ready.checklist(result, ready)
    assert "  ✗ server: a review server for another checkout (/elsewhere) holds port 7294" in lines
    assert "      remedy: stop that checkout's review server, then make review-serve" in lines
    assert lines[-1] == "NOT READY"


def test_the_cycles_checklist_warns_of_an_absent_server_and_stays_ready(tmp_path):
    """The artifact cycle calls `readiness` with `absent_server_blocks=False`, so a green pass with nothing listening on the port and every other row passing shows the server row as a `!` warning with its remedy and ends READY."""
    setup(tmp_path)
    result, ready = _readiness(tmp_path, absent_server_blocks=False, listening=lambda: False)
    assert ready is True
    assert result["checks"]["server"] == {
        "level": "warn",
        "detail": "not listening on port 7294",
        "remedy": "make review-serve",
    }
    lines = verdict_ready.checklist(result, ready)
    assert "  ! server: not listening on port 7294" in lines
    assert "      remedy: make review-serve" in lines
    assert lines[-1] == f"READY - adjudicate at {verdict_ready.QUEUE_URL}"


def test_the_cycles_checklist_still_fails_a_server_that_serves_another_checkout(tmp_path):
    setup(tmp_path)
    result, ready = _readiness(
        tmp_path, absent_server_blocks=False, listening=lambda: True, other_root=lambda root: "/elsewhere"
    )
    assert ready is False
    assert result["checks"]["server"]["level"] == "fail"
    lines = verdict_ready.checklist(result, ready)
    assert "  ✗ server: a review server for another checkout (/elsewhere) holds port 7294" in lines
    assert lines[-1] == "NOT READY"


def test_readiness_without_the_server_row_answers_for_the_corpus_alone(tmp_path):
    """Under `make review-cycle` the Makefile recipe handles the server after the cycle, so the cycle calls `readiness` with `with_server=False`. There is no server row, and READY depends on the corpus alone."""
    setup(tmp_path)
    result, ready = _readiness(tmp_path, with_server=False, listening=lambda: False)
    assert ready is True
    assert "server" not in result["checks"]
    lines = verdict_ready.checklist(result, ready)
    assert not any("server" in line for line in lines)
    assert lines[-1] == f"READY - adjudicate at {verdict_ready.QUEUE_URL}"


def test_the_kerning_row_warns_of_the_changes_not_approved_and_never_fails(tmp_path, monkeypatch):
    """The kern values that differ from the snapshot's are counted on a row that only warns, with the page of them as its remedy, and READY stands whatever it says."""
    setup(tmp_path)
    table = tmp_path / "engine" / "out" / "build" / "kern.tsv"
    held = kern_changes.Accepted(present=True, values={"a|b": 0})
    monkeypatch.setattr(kern_changes, "accepted", lambda _home: held)
    for by, level, detail in (
        (0, "ok", "No kern value differs from the accepted build's."),
        (-1, "warn", "1 kerning change, 1 not approved."),
    ):
        table.write_text(kern_table({("a", "b"): by}))
        result, ready = _readiness(tmp_path, listening=lambda: True)
        assert ready is True
        row = result["checks"]["kerning"]
        assert (row["level"], row["detail"]) == (level, detail)
    assert row["remedy"] == f"look at them at {kern_changes.CHANGES_URL}"
    table.unlink()
    result, ready = _readiness(tmp_path, listening=lambda: True)
    row = result["checks"]["kerning"]
    assert ready is True and row["level"] == "warn" and row["remedy"] is None
    assert row["detail"].startswith("The kerning changes were not counted: ")


def test_make_verdict_ready_prints_the_checklist_or_the_json_and_exits_0_only_when_ready(
    tmp_path, monkeypatch, capsys
):
    setup(tmp_path)
    found = _readiness(tmp_path, listening=lambda: True)
    monkeypatch.setattr(verdict_ready, "readiness", lambda: found)
    for argv, shown in (
        (["verdict_ready"], "\n".join(verdict_ready.checklist(*found)) + "\n"),
        (["verdict_ready", "--json"], json.dumps(found[0], indent=2) + "\n"),
    ):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exited:
            verdict_ready.main()
        assert exited.value.code == 0
        assert capsys.readouterr().out == shown
