"""Parity of the review control plane the sweep binary runs (`engine/tools/control_plane_exec.py`: `ams-sweep land`, `review-status` and `accept-apply`) with the Python it stands beside (`engine/review/landing.py`, `status.compute_status` and `accept.run`'s store section), through the harness `engine/tools/control_plane_parity.py`, and the store's lock held across the two languages. The crate's own tests (`engine/sweep-rs/tests/control_plane.rs` and the unit tests under `engine/sweep-rs/src/`) hold what it writes to goldens the Python wrote; these hold it to the Python over the engine suite's shapes.

The land cases are `engine/test_landing.py`'s, and a seeded run of the harness's generated stores and corpora; the readiness scenarios run over a scratch checkout made from the review fixtures' manifest and the sweep crate's fixture snapshot (`_checkout`); the accept scenarios over the sweep crate's fixture build. A Python writer that holds the store's lock holds the crate's land off, and the crate's land, held inside its section by a store it reads from a FIFO, holds a Python writer and the review server's save off.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import fixtures
from engine.review import landing, serve, verdict_store
from engine.review import snapshot as snapshot_module
from engine.review.store_lock import LockBusy, lock_path_for, store_lock
from engine.tools import control_plane_exec, control_plane_parity, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = (
    REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "snapshot" / "golden" / "python-snapshot"
)
WAIT_SECONDS = 20.0


@pytest.fixture(scope="module", autouse=True)
def binary():
    sweep_binary.ensure_built()


def record(unit, verdict="approve", note="", at="2026-09-01T00:00:00Z"):
    return {"unit": unit, "verdict": verdict, "note": note, "at": at}


def document(stamp, records, cleared=None) -> bytes:
    data = {
        "format": "ams-review-verdicts/1",
        "manifest_generated_at": stamp,
        "exported_at": stamp,
        "verdicts": records,
    }
    if cleared:
        data["cleared"] = [{"unit": unit, "at": at} for unit, at in sorted(cleared.items())]
    return json.dumps(data).encode()


def corpus(stamp, ids, marker) -> dict[str, bytes]:
    return {
        "manifest.json": json.dumps({"generated_at": stamp, "human_unit_ids": sorted(ids)}).encode(),
        "units-000.json": marker.encode(),
    }


def scenario(
    store: bytes | None, live: dict, staged: dict | None, *, keep_discard=False, extra=None, foreign=False
):
    files: dict[str, bytes] = {}
    if store is not None:
        files["verdicts-autosave.json"] = store
    files.update({f"engine/out/review/{name}": data for name, data in live.items()})
    files.update({f"engine/out/review.next/{name}": data for name, data in (staged or {}).items()})
    files.update(extra or {})
    swap = staged is not None
    return control_plane_parity.Scenario(
        files, "engine/out/review.next" if swap else "engine/out/review", swap, keep_discard, foreign
    )


LAND_CASES = {
    "carry": scenario(
        document(
            "A",
            [
                record("u-1", "reject", "too close"),
                record("u-2"),
                record("u-3", "skip", at="2026-09-03T00:00:00Z"),
                record("u-9", "skip"),
            ],
            {"u-4": "2026-09-02T00:00:00Z", "u-5": "2026-09-02T00:00:00Z"},
        ),
        corpus("A", ["u-1", "u-2", "u-3"], "old"),
        corpus("B", ["u-1", "u-3", "u-4"], "new"),
    ),
    "same-stamp": scenario(
        document("A", [record("u-1"), record("u-2")]),
        corpus("A", ["u-1"], "old"),
        corpus("A", ["u-1"], "promoted"),
    ),
    "no-store": scenario(None, corpus("A", ["u-1"], "old"), corpus("B", ["u-1"], "newer")),
    "malformed": scenario(
        document("A", [record("u-1"), {"unit": "u-2", "verdict": "approve", "note": 7, "at": "x"}]),
        corpus("A", ["u-1"], "old"),
        corpus("B", ["u-1"], "new"),
    ),
    "keep-discard": scenario(
        document("A", [record("u-1"), record("u-2")]),
        corpus("A", ["u-1", "u-2"], "old"),
        corpus("B", ["u-2"], "new"),
        keep_discard=True,
        extra={"engine/out/review.discard/units-000.json": b"left"},
    ),
    "superseded-left": scenario(
        document("A", [record("u-1")]),
        corpus("A", ["u-1"], "old"),
        corpus("B", ["u-1"], "new"),
        extra={"engine/out/review.superseded/units-000.json": b"half"},
    ),
    "no-swap": scenario(
        document("A", [record("u-1"), record("u-2", "skip", at="")]), corpus("B", ["u-2"], "served"), None
    ),
    "orphans-untouched": scenario(
        document("A", [record("u-1"), record("u-2", "reject")]),
        corpus("A", ["u-1", "u-2"], "old"),
        corpus("B", ["u-1", "u-2"], "new"),
        extra={"var/verdict-orphans/A.json": b"{hand-edited"},
    ),
    "orphans-merge": scenario(
        document("A", [record("u-1", note='naïve café · "q"\n'), record("u-2")]),
        corpus("A", ["u-1", "u-2"], "old"),
        corpus("B", [], "new"),
        extra={
            "var/verdict-orphans/A.json": (
                json.dumps(
                    {
                        "format": "ams-review-verdicts/1",
                        "manifest_generated_at": "A",
                        "exported_at": "2026-11-26T12:25:16Z",
                        "verdicts": [
                            {**record("u-2"), "reason": "orphan", "recorded_at": "2026-11-26T12:25:16Z"}
                        ],
                    },
                    ensure_ascii=False,
                    indent=1,
                )
                + "\n"
            ).encode()
        },
    ),
}


@pytest.mark.parametrize("name", sorted(LAND_CASES))
def test_the_land_cases_land_alike(name, tmp_path):
    compared = control_plane_parity.compare_land(LAND_CASES[name], tmp_path)
    assert compared.same, compared.differences


def test_generated_stores_and_corpora_land_alike_or_the_crate_refuses_them_untouched(tmp_path):
    """A seeded run of the harness's campaign: every scenario a writer could have made lands alike, and each the crate refuses leaves the tree as it was."""
    logged: list[str] = []
    tally = control_plane_parity.campaign(80, 20261217, tmp_path, logged.append, clean=False)
    assert tally["different"] == 0 and tally["killed"] == 0, logged
    assert tally["same"] > 60


def _checkout(root: Path) -> Path:
    """A scratch checkout for the readiness scenarios: the review fixtures' manifest, a cycle summary for it, a store and an orphan document, and a snapshot home whose current snapshot is the sweep crate's fixture snapshot, which the pointer names."""
    manifest = json.loads(
        (REPO_ROOT / "engine" / "review" / "fixtures" / "manifest.json").read_text(encoding="utf-8")
    )
    review = root / "engine" / "out" / "review"
    review.mkdir(parents=True)
    (review / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    summary = {
        "format": "ams-cycle-summary/1",
        "finished_at": "2026-11-26T00:10:00Z",
        "exit": "ok",
        "gates": {
            "js": {"status": "green", "green": True, "skip": None},
            "conform": {"status": "skipped (proved)", "green": False, "skip": "proved"},
        },
        "corpus": {
            "generated_at": manifest["generated_at"],
            "inputs_fingerprint": manifest["inputs_fingerprint"],
        },
    }
    (root / "engine" / "out" / "cycle_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    (root / verdict_store.AUTOSAVE_NAME).write_bytes(document(manifest["generated_at"], [record("u-1")]))
    orphans = root / "var" / "verdict-orphans"
    orphans.mkdir(parents=True)
    (orphans / "A.json").write_text(
        json.dumps(
            {
                "format": "ams-review-verdicts/1",
                "manifest_generated_at": "A",
                "verdicts": [{**record("u-2"), "reason": "conflict", "recorded_at": "2026-11-26T12:25:16Z"}],
            }
        ),
        encoding="utf-8",
    )
    record_text = json.loads((SNAPSHOT / "snapshot.json").read_text(encoding="utf-8"))
    home = root / "var" / "keep" / "review-snapshot"
    home.mkdir(parents=True)
    (home / record_text["digest"][:12]).symlink_to(SNAPSHOT, target_is_directory=True)
    (home / "current").write_text(record_text["digest"][:12] + "\n", encoding="utf-8")
    pointer = {
        "format": "ams-review-snapshot-pointer/1",
        "snapshot_format": record_text["format"],
        "digest": record_text["digest"],
        "taken_at": record_text["taken_at"],
        "python": record_text["python"],
    }
    (root / "engine" / "review-snapshot.json").write_text(
        json.dumps(pointer, indent=2) + "\n", encoding="utf-8"
    )
    build = root / "engine" / "out" / "build"
    build.mkdir(parents=True)
    shutil.copyfile(SNAPSHOT / "Senior-Regular.otf", build / "Senior-Regular.otf")
    return root


def test_the_readiness_rows_agree(tmp_path):
    """Every readiness scenario gives the same `/status` dict and checklist, but for the rows a scenario names as the crate's own."""
    checkout = _checkout(tmp_path / "checkout")
    failures = []
    for found in control_plane_parity.status_scenarios(checkout, tmp_path / "work"):
        python, crate = control_plane_parity.status_both(found)
        differences = control_plane_parity.status_differences(found, python, crate)
        if differences:
            failures.append((found.label, differences[:2]))
    assert failures == []


@pytest.mark.parametrize(
    "label",
    [
        "dry-mixed",
        "dry-retake",
        "dry-malformed",
        "apply-approved",
        "apply-mixed",
        "apply-retake",
        "apply-dangling",
        "apply-no-kern",
    ],
)
def test_the_accept_agrees(label, tmp_path):
    found = next(scenario for scenario in control_plane_parity.accept_scenarios() if scenario.label == label)
    assert control_plane_parity.compare_accept(found, tmp_path) == []


def _land_tree(root: Path, store: bytes) -> dict:
    files = scenario(store, corpus("A", ["u-1"], "old"), corpus("B", ["u-1"], "new")).files
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return control_plane_parity.land_arguments(scenario(store, {}, {}), root)


def _spawn_land(arguments: dict) -> subprocess.Popen:
    argv = control_plane_exec.land_argv(
        arguments["autosave"],
        arguments["run_dir"],
        arguments["corpus"],
        staged=arguments["staged"],
        live=arguments["live"],
    )
    return subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_a_python_writer_holding_the_store_lock_holds_the_crate_land_off(tmp_path):
    """While the Python's lock (`store_lock.store_lock`, as the review server and the Python accept take it) is held, the crate's land waits and moves nothing; once it is let go the land lands."""
    arguments = _land_tree(tmp_path, document("A", [record("u-1")]))
    before = arguments["autosave"].read_bytes()
    with store_lock(arguments["autosave"]):
        process = _spawn_land(arguments)
        try:
            time.sleep(0.7)
            assert process.poll() is None
            assert arguments["autosave"].read_bytes() == before
            assert (tmp_path / "engine" / "out" / "review" / "units-000.json").read_bytes() == b"old"
        except BaseException:
            process.kill()
            raise
    out, err = process.communicate(timeout=WAIT_SECONDS)
    assert process.returncode == 0, err
    assert (tmp_path / "engine" / "out" / "review" / "units-000.json").read_bytes() == b"new"
    assert b'"manifest_generated_at": "B"' in arguments["autosave"].read_bytes()


def test_the_crate_land_holding_the_store_lock_holds_a_python_writer_off(tmp_path):
    """The crate's land holds the store's lock through its section: here it reads the store from a FIFO, which keeps it inside the section until the store is written in. Meanwhile the Python's lock, taken without waiting or with a timeout, is busy, and the review server's save answers a retryable 503 and writes nothing; once the land has written the store, the lock is free."""
    arguments = _land_tree(tmp_path, document("A", [record("u-1")]))
    store = verdict_store.VerdictStore(arguments["autosave"])
    arguments["autosave"].unlink()
    os.mkfifo(arguments["autosave"])
    process = _spawn_land(arguments)
    try:
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            try:
                with store_lock(arguments["autosave"], blocking=False, quiet=True):
                    pass
            except LockBusy:
                break
            time.sleep(0.02)
        else:
            pytest.fail("the land never took the store's lock")
        with pytest.raises(LockBusy):
            with store_lock(arguments["autosave"], timeout=0.3, quiet=True):
                pass
        delta = json.dumps(
            {
                "format": verdict_store.DELTA_FORMAT,
                "manifest_generated_at": "A",
                "sets": [record("u-1", "reject")],
            }
        ).encode()
        status, body = serve.receive_autosave_locked(store, delta)
        assert status == 503 and body["ok"] is False
        with open(arguments["autosave"], "wb") as fifo:
            fifo.write(document("A", [record("u-1")]))
        out, err = process.communicate(timeout=WAIT_SECONDS)
    except BaseException:
        process.kill()
        raise
    assert process.returncode == 0, err
    with store_lock(arguments["autosave"], blocking=False, quiet=True):
        pass
    assert b'"manifest_generated_at": "B"' in arguments["autosave"].read_bytes()
    assert lock_path_for(arguments["autosave"]).exists()


def test_the_land_command_line_is_the_python_s_with_the_binary_first():
    """The cycle's land step spawns the binary with `landing.py`'s arguments."""
    argv = control_plane_exec.land_argv(
        Path("/r/a.json"),
        Path("/r/run"),
        Path("/r/n"),
        staged=Path("/r/n"),
        live=Path("/r/l"),
        keep_discard=True,
    )
    assert argv == [
        str(sweep_binary.BINARY),
        "land",
        "--autosave",
        "/r/a.json",
        "--run-dir",
        "/r/run",
        "--corpus",
        "/r/n",
        "--staged",
        "/r/n",
        "--live",
        "/r/l",
        "--keep-discard",
    ]
    assert landing.REPORT_NAME == "land-report.json"


ACCEPT_BUILD = REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "snapshot" / "after"
SPEC_DUMP = REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "review-units" / "spec.json"
ACCEPT_STORE = (
    b'{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "exported_at": "S", "verdicts": [\n'
    b'{"unit": "u-1", "verdict": "approve", "note": "", "at": "1"},\n'
    b'{"unit": "u-2", "verdict": "approve", "note": "", "at": "1"}\n]}\n'
)
OLDER = [f"0000000000{index:02x}" for index in range(1, 16)]


def _accept_places(root: Path, *, older_files: int = 0, accepted: bool = False) -> dict:
    """A checkout the accept writes into: a copy of the sweep crate's fixture build, a corpus manifest naming two human units and a store approving both. With `accepted`, the ordinary case: an accept already ran, so a snapshot is current and the pointer names it, and the build has moved on since (its `kern.tsv` edited), so the next take installs another snapshot. With `older_files`, fifteen older snapshot directories of that many files each, which the take's install prunes after its commit, beside a current one (the accepted snapshot, or with none accepted a stand-in)."""
    shutil.copytree(ACCEPT_BUILD, root / "build")
    (root / "engine" / "out" / "review").mkdir(parents=True)
    (root / "engine" / "out" / "review" / "manifest.json").write_text(
        '{"generated_at": "S", "human_unit_ids": ["u-1", "u-2"], "totals": {"units": 2}}', encoding="utf-8"
    )
    (root / verdict_store.AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
    places = dict(
        store=root / verdict_store.AUTOSAVE_NAME,
        corpus=root / "engine" / "out" / "review",
        tables=root / "build",
        home=root / "home",
        pointer=root / "engine" / "review-snapshot.json",
    )
    home = root / "home"
    if accepted:
        request = root / "first-request.json"
        request.write_bytes(_accept_request(places))
        first = subprocess.run(
            [str(sweep_binary.BINARY), "accept-apply", str(request)],
            capture_output=True,
            timeout=WAIT_SECONDS,
        )
        assert first.returncode == 0, first.stderr
        (root / verdict_store.AUTOSAVE_NAME).write_bytes(ACCEPT_STORE)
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


def _accept_request(places: dict) -> bytes:
    take = {
        "spec": str(SPEC_DUMP),
        "configs": list(snapshot_module.SETTLED_CONFIGS),
        "source": "build",
        "python": "3.15.2",
    }
    return json.dumps(
        control_plane_exec.accept_request("apply", retake=False, swept=None, take=take, **places)
    ).encode()


def _until(condition, what: str) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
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
    request.write_bytes(_accept_request(places))
    if stop == "during-the-take":
        head = places["tables"] / "windows-default.tsv.gz.head"
        head.unlink()
        os.mkfifo(head)
    before = control_plane_exec.held_now(
        store=places["store"], home=places["home"], pointer=places["pointer"]
    )
    held = store_lock(places["store"], quiet=True) if stop == "before-the-take" else None
    if held is not None:
        held.__enter__()
    process = subprocess.Popen(
        [str(sweep_binary.BINARY), "accept-apply", str(request), "--lifeline=/dev/stdin"],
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
            process.wait(timeout=WAIT_SECONDS)
        out, err = process.communicate(timeout=WAIT_SECONDS)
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
    after = control_plane_exec.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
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
        assert written.state == "none" and "nothing is written" in written.message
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
    return control_plane_exec.accept_written(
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
    request.write_bytes(_accept_request(places))
    before = control_plane_exec.held_now(
        store=places["store"], home=places["home"], pointer=places["pointer"]
    )
    saved = ACCEPT_STORE.replace(b'"note": ""', b'"note": "edited"', 1)
    with store_lock(places["store"], quiet=True):
        places["store"].write_bytes(saved)
        process = subprocess.Popen(
            [str(sweep_binary.BINARY), "accept-apply", str(request), "--lifeline=/dev/stdin"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert process.stdin is not None
        time.sleep(0.4)
        if not finish:
            process.stdin.close()
    try:
        if finish:
            process.wait(timeout=WAIT_SECONDS)
        process.communicate(timeout=WAIT_SECONDS)
    except BaseException:
        process.kill()
        raise
    after = control_plane_exec.held_now(store=places["store"], home=places["home"], pointer=places["pointer"])
    written = _judged(places, before, after)
    assert "None" not in written.message
    if finish:
        assert process.returncode == 0 and written.state == "all"
        assert gzip.decompress(after.kept or b"") == saved
    else:
        assert process.returncode == 3 and written.state == "none"
        assert places["store"].read_bytes() == saved and after.pointer == before.pointer
        assert (
            "verdicts-autosave.json was changed by another writer meanwhile, not by the accept"
            in written.message
        )
        assert "retake" not in written.message and "emptied" not in written.message


def test_accept_apply_reads_a_lost_answer_from_disk(tmp_path, monkeypatch):
    """`control_plane_exec.accept_apply` judges a binary that ends without its answer by what is on disk: nothing written is a refusal that says so, everything written returns the snapshot's digest, and part of it is a partial write naming the part, never `current` alone."""
    from engine.review import accept

    real_run = control_plane_exec.snapshot_exec.run

    def run_then(kind):
        def run(arguments, stdin, **_options):
            if kind != "nothing":
                process = subprocess.Popen(
                    [str(sweep_binary.BINARY), *arguments],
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
                process.wait(timeout=WAIT_SECONDS)
            raise control_plane_exec.snapshot_exec.SnapshotAnswerError("the answer was lost")

        return run

    for kind in ("nothing", "all", "part"):
        root = tmp_path / kind
        root.mkdir()
        places = _accept_places(root, older_files=600 if kind == "part" else 0)
        home = places["home"]
        monkeypatch.setattr(control_plane_exec.snapshot_exec, "run", run_then(kind))
        arguments: dict[str, Any] = dict(
            spec=fixtures.mini_spec(), retake=False, swept=None, say=lambda _line: None, **places
        )
        if kind == "nothing":
            with pytest.raises(accept.Refused, match="nothing is written"):
                control_plane_exec.accept_apply(**arguments)
        elif kind == "all":
            digest = control_plane_exec.accept_apply(**arguments)
            pointed = snapshot_module.read_pointer(places["pointer"])
            assert pointed is not None and pointed["digest"] == digest
        else:
            with pytest.raises(
                accept.PartlyWritten,
                match="review-snapshot.json is not written; verdicts-autosave.json is as found",
            ):
                control_plane_exec.accept_apply(**arguments)
        monkeypatch.setattr(control_plane_exec.snapshot_exec, "run", real_run)
