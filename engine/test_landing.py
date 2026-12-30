"""Tests for the land at its boundary with the Python, and for what the review server and the artifact cycle read of the land protocol (`engine/review/landing.py`). The land runs in the sweep binary (`ams-sweep land`, `engine/sweep-blood/land.blood`), whose own tests hold its steps, its goldens and what a kill or a stop signal leaves; these run it with the arguments `landing.land_argv` writes.

The review server keeps the store in memory and writes the same file under the same lock (`engine/review/verdict_store.py`, `serve.receive_autosave_locked`), so the server and the land exclude each other and read each other's writes: a save the server makes while a land holds the lock gets a retryable 503, a land that starts while a save holds the lock waits for it and carries what it saved, the land carries a store the server wrote, with every kind of verdict the app saves, the clears and the orphan document of its conflicts, to the bytes the server's own carry (`verdict_store.carry`) and writer give, and the server reads the store the land wrote as the land wrote it. A land that fails between its swap and its store write leaves the store on the old stamp, which the server's next save carries onto the served corpus. A store the land does not read stops it with nothing moved, where the server reads the same file as no store, or as a store out of the writers' shape it serves verdicts from. A swapped-out tree waits under a name `landing.discard_paths` finds. The code digest the server advertises covers the protocol's modules on both sides, the modules its other routes run and the modules its /status runs; `clone_tree` copies a tree without touching its source.
"""

import ast
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from engine.review import landing, verdict_store
from engine.review.serve import DELTA_FORMAT, receive_autosave_locked
from engine.review.store_lock import LockBusy, holder, lock_path_for, store_lock
from engine.review.verdict_store import (
    ServedCorpus,
    VerdictStore,
    orphan_path,
    orphans_dir_for,
)
from engine.tools import peak_rss, sweep_binary

NOW = "2026-12-17T12:00:00Z"
WAIT_SECONDS = 20.0
# What the watchdog of a land these tests start allows it: no land of their small trees comes near either.
WATCH_BYTES = 1 << 30
WATCH_SECONDS = 60.0


@pytest.fixture(scope="module")
def binary():
    sweep_binary.ensure_built()


def record(unit, verdict="approve", note="", at="2026-09-01T00:00:00Z"):
    return {"unit": unit, "verdict": verdict, "note": note, "at": at}


def document(stamp, records, cleared=None):
    data = {
        "format": "ams-review-verdicts/1",
        "manifest_generated_at": stamp,
        "exported_at": stamp,
        "verdicts": records,
    }
    if cleared:
        data["cleared"] = [{"unit": unit, "at": at} for unit, at in sorted(cleared.items())]
    return data


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".write")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def corpus(path: Path, stamp: str, ids, marker: str = "") -> Path:
    write(path / "manifest.json", {"generated_at": stamp, "human_unit_ids": sorted(ids)})
    (path / "units-000.json").write_text(marker or stamp)
    return path


def units(path: Path) -> dict[str, dict]:
    return {entry["unit"]: entry for entry in json.loads(path.read_text())["verdicts"]}


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    live = corpus(root / "engine" / "out" / "review", "A", ["u-1", "u-2", "u-3"])
    autosave = root / "verdicts-autosave.json"
    write(autosave, document("A", [record("u-1"), record("u-2")]))
    return {
        "root": root,
        "live": live,
        "next": live.with_name("review.next"),
        "autosave": autosave,
        "run": root / "var" / "cycle" / "run-1",
    }


def land_argv(repo, *, now: str | None = NOW, keep_discard: bool = False, swap: bool = True) -> list[str]:
    return landing.land_argv(
        repo["autosave"],
        repo["run"],
        repo["next"] if swap else repo["live"],
        staged=repo["next"] if swap else None,
        live=repo["live"] if swap else None,
        keep_discard=keep_discard,
        now=now,
    )


def watched(process: subprocess.Popen, stop: threading.Event, killed: list[str]) -> threading.Thread:
    """Watch a land these tests started, the binary itself, and kill it at `WATCH_BYTES` resident or `WATCH_SECONDS`, recording why in `killed`, until `stop` is set or it exits."""

    def watch() -> None:
        started = time.monotonic()
        while not stop.is_set() and process.poll() is None:
            resident = peak_rss.resident_bytes(process.pid) or 0
            if resident > WATCH_BYTES or time.monotonic() - started > WATCH_SECONDS:
                killed.append(f"resident {resident}" if resident > WATCH_BYTES else "time")
                process.kill()
                return
            time.sleep(0.02)

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    return thread


def spawn(argv: list[str]):
    """Start a land, holding the sweep binary's relink lock for the spawn as every spawn of it does (`sweep_binary.spawn_held`), under a watchdog; returns the process, the event that stops the watch, and the kills it made."""
    with sweep_binary.spawn_held():
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stop, killed = threading.Event(), []
    watched(process, stop, killed)
    return process, stop, killed


def finish(process: subprocess.Popen, stop: threading.Event, killed: list[str]) -> tuple[str, str]:
    try:
        out, err = process.communicate(timeout=WATCH_SECONDS + 5)
    except subprocess.TimeoutExpired:
        process.kill()
        out, err = process.communicate()
    stop.set()
    assert killed == [], killed
    return out.decode(), err.decode()


def run_land(argv: list[str]) -> tuple[int, str, str]:
    process, stop, killed = spawn(argv)
    out, err = finish(process, stop, killed)
    return process.returncode, out, err


def report(repo) -> dict:
    return json.loads((repo["run"] / landing.REPORT_NAME).read_text())


def test_the_land_runs_the_binary_with_the_cycle_s_arguments():
    """The command line names the sweep binary's `land` and the store, the run directory and the corpus, the two trees to swap and the discard left to the caller when given, and the fixed time only when asked; half of the swap's pair, or a discard kept with no swap, is refused, as the binary refuses it."""
    argv = landing.land_argv(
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
    halves = (
        lambda: landing.land_argv(Path("/r/a.json"), Path("/r/run"), Path("/r/n"), staged=Path("/r/n")),
        lambda: landing.land_argv(Path("/r/a.json"), Path("/r/run"), Path("/r/n"), live=Path("/r/l")),
        lambda: landing.land_argv(Path("/r/a.json"), Path("/r/run"), Path("/r/n"), keep_discard=True),
    )
    for half in halves:
        with pytest.raises(ValueError, match="give both, or neither"):
            half()
    assert landing.land_argv(Path("a"), Path("r"), Path("c"), now=NOW)[3:] == [
        "a",
        "--run-dir",
        "r",
        "--corpus",
        "c",
        f"--now={NOW}",
    ]


# Every kind of verdict the review app saves (`VERDICT_KINDS` in `static/verdicts.js`), with notes a reader may type.
APP_VERDICTS = ("approve", "reject", "either", "identical", "neither", "skip")
NOTES = (
    "",
    'the "join" is off',
    "line one\nline two",
    "naïve café — ·Tea·Utter",
    "emoji 🙂 and \u2028",
    "tab\tand \\",
)


def _post(store: VerdictStore, served: ServedCorpus, stamp: str, *, sets=(), clears=(), replay=False) -> dict:
    body = {
        "format": DELTA_FORMAT,
        "manifest_generated_at": stamp,
        "sets": list(sets),
        "clears": list(clears),
    }
    if replay:
        body["replay"] = True
    status, reply = receive_autosave_locked(store, json.dumps(body).encode(), lambda: served)
    assert status == 200, reply
    return reply


def test_the_land_carries_a_store_the_server_wrote_as_the_server_s_carry_would(binary, repo, monkeypatch):
    """The server saves every kind of verdict the app saves, with notes holding quotes, line ends and letters outside ASCII, edits one, clears two, and keeps a conflicting save in the orphan document of its stamp. The land carries that store onto a corpus that keeps some of its units: the store and the orphan document it writes are, byte for byte, what the server's own carry (`verdict_store.carry`, as rule 3 runs it) and writers give for the same store at the same time. The server then reads the carried store as the land wrote it, and its next save on the new corpus writes a store the next land carries."""
    human_a = [f"u-{index}" for index in range(1, 15)]
    corpus(repo["live"], "A", human_a)
    repo["autosave"].unlink()
    served_a = ServedCorpus("A", frozenset(human_a))
    store = VerdictStore(repo["autosave"])
    sets = [
        record(unit, verdict, NOTES[index % len(NOTES)], f"2026-09-0{1 + index % 9}T00:00:0{index % 10}Z")
        for index, (unit, verdict) in enumerate(zip(human_a, APP_VERDICTS * 2))
    ]
    _post(store, served_a, "A", sets=sets)
    _post(
        store,
        served_a,
        "A",
        sets=[{**record("u-2", "approve", "edited", "2026-09-09T00:00:00Z"), "base_at": sets[1]["at"]}],
    )
    _post(
        store, served_a, "A", clears=[{"unit": "u-3", "base_at": sets[2]["at"], "at": "2026-09-10T00:00:00Z"}]
    )
    _post(store, served_a, "A", clears=[{"unit": "u-13", "base_at": None, "at": "2026-09-10T00:00:00Z"}])
    _post(
        store,
        served_a,
        "A",
        sets=[
            {
                **record("u-4", "reject", "stale tab", "2026-08-01T00:00:00Z"),
                "base_at": "2026-07-01T00:00:00Z",
            }
        ],
        replay=True,
    )
    assert orphan_path(orphans_dir_for(repo["autosave"]), "A").exists()
    human_b = ["u-1", "u-2", "u-3", "u-5", "u-6", "u-7", "u-11", "u-12", "u-13", "u-14"]
    corpus(repo["next"], "B", human_b, marker="new")
    expected = repo["root"].with_name("expected")
    shutil.copytree(repo["root"], expected)

    code, out, err = run_land(land_argv(repo))
    assert code == 0, err
    assert out.startswith("landed the corpus and carried the store onto B: ")

    monkeypatch.setattr(verdict_store, "now_stamp", lambda: NOW)
    autosave = expected / "verdicts-autosave.json"
    found = verdict_store.read_store_document(autosave.read_bytes(), "the store")
    assert found is not None
    moved = verdict_store.carry(
        verdict_store.latest_by_unit(found["verdicts"]),
        verdict_store.parse_cleared(found),
        frozenset(human_b),
    )
    verdict_store.append_orphans(orphans_dir_for(autosave), "A", moved.orphans)
    verdict_store.write_store(autosave, "B", moved.records, moved.cleared)
    assert repo["autosave"].read_bytes() == autosave.read_bytes()
    landed_orphans = orphan_path(orphans_dir_for(repo["autosave"]), "A").read_bytes()
    assert landed_orphans == orphan_path(orphans_dir_for(autosave), "A").read_bytes()
    reasons = {entry["reason"] for entry in json.loads(landed_orphans)["verdicts"]}
    assert reasons == {"orphan", "conflict", "skip"}
    assert report(repo)["skips_dropped"] == len(moved.dropped) > 0
    assert moved.cleared and moved.records

    assert store.refresh_if_changed()
    assert (store.stamp, store.records, store.cleared) == ("B", moved.records, moved.cleared)
    served_b = ServedCorpus("B", frozenset(human_b))
    _post(store, served_b, "B", sets=[record("u-14", "either", "after the land", "2026-09-11T00:00:00Z")])
    repo["next"] = repo["live"].with_name("review.next")
    corpus(repo["next"], "C", ["u-14"], marker="newer")
    code, out, err = run_land(land_argv(repo))
    assert code == 0, err
    assert units(repo["autosave"]) == {
        "u-14": record("u-14", "either", "after the land", "2026-09-11T00:00:00Z")
    }


def test_a_verdict_set_aside_says_what_its_unit_showed(binary, repo):
    """The land deletes the corpus a verdict was made on, so a verdict whose unit is gone goes to the orphan document with what that corpus's fragment says the unit showed. A record the document held already stays as it was; a skip's note is kept there too, whether its unit is gone or asked again; and a save made on the old corpus that arrives after the land takes what the unit showed from the land's record."""
    fragment = {
        "id": "u-2",
        "class": "joins",
        "row_key": "join qsIt + qsDay",
        "notation": "·It·Day",
        "codepoints": "E670:E653",
        "configs": ["default", "ss03+ss05"],
        "summary": "·It meets ·Day in a break",
        "explain": "…",
    }
    shown = {key: fragment[key] for key in ("notation", "row_key", "codepoints", "configs", "summary")}
    manifest = json.loads((repo["live"] / "manifest.json").read_text())
    manifest["classes"] = [{"id": "joins", "shards": ["units/joins.json"]}]
    write(repo["live"] / "manifest.json", manifest)
    write(repo["live"] / "units" / "joins.json", [{**fragment, "id": "u-1"}, fragment])
    noted = record("u-3", "skip", "look again with ss03")
    plain = record("u-1", "skip")
    write(
        repo["autosave"],
        document("A", [plain, record("u-2", "reject", "a pixel too short"), noted, record("u-9")]),
    )
    path = orphan_path(orphans_dir_for(repo["autosave"]), "A")
    older = {
        **record("u-old", "approve", "as before"),
        "reason": "orphan",
        "recorded_at": "2026-09-01T00:00:00Z",
    }
    write(path, document("A", [older]))
    corpus(repo["next"], "B", ["u-1", "u-3"], marker="new")
    code, out, err = run_land(land_argv(repo))
    assert code == 0 and err == ""
    assert "0 verdicts, 2 orphaned, 2 skips dropped" in out
    after = {"recorded_at": NOW}
    assert json.loads(path.read_text())["verdicts"] == [
        older,
        {**record("u-2", "reject", "a pixel too short"), "reason": "orphan", "shown": shown, **after},
        {**noted, "reason": "skip", **after},
        {**record("u-9"), "reason": "orphan", **after},
    ]
    store = VerdictStore(repo["autosave"])
    served = ServedCorpus("B", frozenset(["u-1", "u-3"]))
    late = [record("u-2", "reject", "two pixels too short", "2026-09-02T00:00:00Z")]
    late.append(record("u-1", "skip", "and with ss05", "2026-09-02T00:00:00Z"))
    assert _post(store, served, "A", sets=late)["orphaned"] == ["u-2"]
    *_, orphan, skip = json.loads(path.read_text())["verdicts"]
    assert (orphan["note"], orphan["shown"]) == ("two pixels too short", shown)
    assert (skip["unit"], skip["note"], skip["reason"]) == ("u-1", "and with ss05", "skip")
    # The land adds to a document that holds both forms.
    repo["next"] = repo["live"].with_name("review.next")
    write(repo["autosave"], document("A", [record("u-1", "approve", "third")]))
    write(repo["live"] / "manifest.json", {"generated_at": "A", "human_unit_ids": ["u-1"]})
    corpus(repo["next"], "C", ["u-3"], marker="newer")
    code, _out, err = run_land(land_argv(repo))
    assert code == 0 and err == ""
    assert len(json.loads(path.read_text())["verdicts"]) == 7


def test_a_store_a_killed_land_left_behind_takes_what_its_units_showed_from_the_corpus_served(binary, repo):
    """A land killed between its swap and its write leaves the store on the stamp before the served corpus's. The next land reads the served corpus for the units it still holds; a unit it does not hold is named alone."""
    fragment = {
        "id": "u-2",
        "row_key": "join qsIt + qsDay",
        "notation": "·It·Day",
        "codepoints": "E670:E653",
        "configs": ["default"],
        "summary": "·It meets ·Day in a break",
    }
    write(repo["autosave"], document("A", [record("u-2", "reject", "too short"), record("u-9")]))
    served = {"generated_at": "B", "human_unit_ids": ["u-2"]}
    write(repo["live"] / "manifest.json", {**served, "classes": [{"id": "joins", "shards": ["joins.json"]}]})
    write(repo["live"] / "joins.json", [fragment])
    corpus(repo["next"], "C", ["u-1"], marker="new")
    code, _out, err = run_land(land_argv(repo))
    assert code == 0 and err == ""
    noted = json.loads(orphan_path(orphans_dir_for(repo["autosave"]), "A").read_text())["verdicts"]
    assert {entry["unit"]: entry.get("shown", {}).get("notation") for entry in noted} == {
        "u-2": "·It·Day",
        "u-9": None,
    }


def test_a_corpus_that_does_not_read_leaves_the_verdicts_set_aside_naming_their_units(binary, repo):
    manifest = json.loads((repo["live"] / "manifest.json").read_text())
    write(
        repo["live"] / "manifest.json",
        {**manifest, "classes": [{"id": "joins", "shards": ["units/gone.json"]}]},
    )
    corpus(repo["next"], "B", ["u-1"], marker="new")
    code, _out, err = run_land(land_argv(repo))
    assert code == 0
    assert "the verdicts this land sets aside name their units alone" in err
    [orphan] = json.loads(orphan_path(orphans_dir_for(repo["autosave"]), "A").read_text())["verdicts"]
    assert orphan["unit"] == "u-2" and "shown" not in orphan


def test_a_save_while_the_land_holds_the_lock_gets_a_retryable_503_and_lands_when_sent_again(binary, repo):
    """The land holds the store's lock through its section: here it reads the store from a FIFO, which keeps it there until the store is written in. Meanwhile the server's save answers a retryable 503 and writes nothing, and a writer taking the lock without waiting finds it busy; once the land has carried the store, the save sent again on the old stamp is carried onto the new corpus by unit id (rule 2 in `engine/review/verdict_store.py`)."""
    corpus(repo["next"], "B", ["u-1", "u-3"], marker="new")
    payload = repo["autosave"].read_bytes()
    store = VerdictStore(repo["autosave"])
    repo["autosave"].unlink()
    os.mkfifo(repo["autosave"])
    process, stop, killed = spawn(land_argv(repo))
    try:
        deadline = time.monotonic() + WAIT_SECONDS
        while holder(lock_path_for(repo["autosave"])) is None:
            assert time.monotonic() < deadline, "the land never took the store's lock"
            time.sleep(0.02)
        with pytest.raises(LockBusy):
            with store_lock(repo["autosave"], blocking=False, quiet=True):
                pass
        delta = json.dumps(
            {
                "format": DELTA_FORMAT,
                "manifest_generated_at": "A",
                "sets": [record("u-3", "reject", "late", "2026-09-05T00:00:00Z")],
            }
        ).encode()
        served = ServedCorpus("A", frozenset({"u-1", "u-2", "u-3"}))
        status, reply = receive_autosave_locked(store, delta, lambda: served)
        assert status == 503 and reply["retry"] is True
        with open(repo["autosave"], "wb") as fifo:
            fifo.write(payload)
        out, err = finish(process, stop, killed)
    except BaseException:
        process.kill()
        raise
    assert process.returncode == 0, err
    assert (repo["live"] / "units-000.json").read_text() == "new"
    status, reply = receive_autosave_locked(
        store, delta, lambda: ServedCorpus("B", frozenset({"u-1", "u-3"}))
    )
    assert status == 200 and reply["corpus_stamp"] == "B" and reply["carried"] == ["u-3"]
    assert set(units(repo["autosave"])) == {"u-1", "u-3"}


def test_a_land_started_during_a_save_waits_for_it_and_carries_what_it_saved(binary, repo, monkeypatch):
    """The server holds the store's lock through each save. A land started while a save holds it waits, moving nothing, and once the save lets go it carries the store with that save in it."""
    corpus(repo["next"], "B", ["u-1", "u-2"], marker="new")
    store = VerdictStore(repo["autosave"])
    saved, release = threading.Event(), threading.Event()
    real_write = VerdictStore.write

    def write_and_hold(self):
        real_write(self)
        saved.set()
        assert release.wait(WAIT_SECONDS)

    monkeypatch.setattr(VerdictStore, "write", write_and_hold)
    replies: list = []
    delta = json.dumps(
        {
            "format": DELTA_FORMAT,
            "manifest_generated_at": "A",
            "sets": [record("u-2", "neither", "saved first", "2026-09-06T00:00:00Z")],
        }
    ).encode()
    served = ServedCorpus("A", frozenset({"u-1", "u-2", "u-3"}))
    saver = threading.Thread(
        target=lambda: replies.append(receive_autosave_locked(store, delta, lambda: served))
    )
    saver.start()
    assert saved.wait(WAIT_SECONDS)
    process, stop, killed = spawn(land_argv(repo))
    try:
        time.sleep(0.5)
        assert process.poll() is None
        assert (repo["live"] / "units-000.json").read_text() == "A"
        assert json.loads(repo["autosave"].read_text())["manifest_generated_at"] == "A"
        release.set()
        saver.join(WAIT_SECONDS)
        out, err = finish(process, stop, killed)
    except BaseException:
        release.set()
        process.kill()
        raise
    assert replies and replies[0][0] == 200
    assert process.returncode == 0, err
    assert units(repo["autosave"])["u-2"] == record("u-2", "neither", "saved first", "2026-09-06T00:00:00Z")
    assert json.loads(repo["autosave"].read_text())["manifest_generated_at"] == "B"


def test_the_server_reads_the_served_corpus_only_once_it_holds_the_lock(binary, repo):
    """The server's locked save path reads the served corpus only under the lock, so a save cannot be stamped for a corpus a land has just replaced."""
    corpus(repo["next"], "B", ["u-1"], marker="new")
    code, _out, err = run_land(land_argv(repo))
    assert code == 0, err
    reads: list[str | None] = []

    def served() -> ServedCorpus:
        reads.append(holder(lock_path_for(repo["autosave"])))
        return ServedCorpus("B", frozenset({"u-1"}))

    store = VerdictStore(repo["autosave"])
    body = json.dumps(
        {
            "format": DELTA_FORMAT,
            "manifest_generated_at": "B",
            "sets": [record("u-1", "either", at="2026-09-09T00:00:00Z")],
        }
    ).encode()
    status, _reply = receive_autosave_locked(store, body, served)
    assert status == 200 and len(reads) == 1 and reads[0] is not None


def test_a_land_that_fails_after_its_swap_leaves_the_store_for_the_next_save_to_carry(binary, repo):
    """A land whose store write fails once the corpus is swapped in (here a directory stands where its staging file goes) exits 1 with the error and writes no report, leaving the new corpus served beside a store on the old stamp; the next save stamped for the served corpus carries the store onto it by unit id before it applies (rule 3 in `engine/review/verdict_store.py`), its orphans going to the orphan document of the old stamp."""
    corpus(repo["next"], "B", ["u-1", "u-3"], marker="new")
    blocker = repo["autosave"].with_name(repo["autosave"].name + ".tmp")
    (blocker / "held").mkdir(parents=True)
    code, out, err = run_land(land_argv(repo))
    assert code == 1 and out == "" and "ams-sweep: land:" in err
    assert not (repo["run"] / landing.REPORT_NAME).exists()
    assert (repo["live"] / "units-000.json").read_text() == "new"
    assert json.loads(repo["autosave"].read_text())["manifest_generated_at"] == "A"
    shutil.rmtree(blocker)
    store = VerdictStore(repo["autosave"])
    body = {
        "format": DELTA_FORMAT,
        "manifest_generated_at": "B",
        "sets": [record("u-3", "reject", at="2026-09-09T00:00:00Z")],
    }
    status, reply = store.receive(json.dumps(body).encode(), ServedCorpus("B", frozenset({"u-1", "u-3"})))
    assert status == 200 and reply["corpus_stamp"] == "B"
    assert set(units(repo["autosave"])) == {"u-1", "u-3"}
    orphans = json.loads(orphan_path(orphans_dir_for(repo["autosave"]), "A").read_text())
    assert [entry["unit"] for entry in orphans["verdicts"]] == ["u-2"]


@pytest.mark.parametrize(
    "raw", [b"[]\n", b'{"format": "ams-review-verdicts/0", "verdicts": []}\n', b"{not json"]
)
def test_a_store_the_land_does_not_read_stops_it_with_nothing_moved(binary, repo, raw):
    """A store file that is not one the writers write stops the land: it says why and that nothing moved, exits 1, and its report says it did not land, leaving the store, both corpora and the orphan documents as they were. The server reads the same file as no store, and its next save would write over it; the land never does."""
    repo["autosave"].write_bytes(raw)
    corpus(repo["next"], "B", ["u-1"], marker="new")
    before = {path: path.read_bytes() for path in repo["root"].rglob("*") if path.is_file()}
    code, out, err = run_land(land_argv(repo))
    assert code == 1, err
    assert out.startswith(
        f"land aborted: the store {repo['autosave']} does not read as an ams-review-verdicts/1 store"
    )
    assert out.rstrip().endswith("; nothing moved")
    assert report(repo)["landed"] is False and "does not read" in report(repo)["reason"]
    after = {path: path.read_bytes() for path in repo["root"].rglob("*") if path.is_file()}
    assert {
        path: data
        for path, data in after.items()
        if repo["run"] not in path.parents and path.name != "verdicts-autosave.json.lock"
    } == before
    server = VerdictStore(repo["autosave"])
    assert server.stamp is None and server.refusal is None


def test_a_swapped_out_tree_waits_where_discard_paths_finds_it(binary, repo):
    """A land that leaves the swapped-out tree to its caller renames it beside the served corpus, to the first name a leftover does not hold, and the cycle finds both (`landing.discard_paths`), which a delete cut short leaves for the next pass."""
    leftover = corpus(landing.discard_path_for(repo["live"]), "old", [], marker="leftover")
    corpus(repo["next"], "B", ["u-1"], marker="new")
    code, _out, err = run_land(land_argv(repo, keep_discard=True))
    assert code == 0, err
    moved = repo["live"].with_name("review.discard-1")
    assert report(repo)["discard"] == str(moved)
    assert (moved / "units-000.json").read_text() == "A"
    assert (leftover / "units-000.json").read_text() == "leftover"
    assert landing.discard_paths(repo["live"]) == [leftover, moved]


def test_clone_tree_writes_never_touch_the_source(tmp_path):
    source = corpus(tmp_path / "review", "A", [], marker="served")
    (source / "sub").mkdir()
    (source / "sub" / "shard.bin").write_bytes(b"x" * 4096)
    target = tmp_path / "review.next"
    assert landing.clone_tree(source, target) in ("clone", "copy")
    (target / "units-000.json").write_text("rebuilt")
    with (target / "sub" / "shard.bin").open("r+b") as handle:
        handle.write(b"y")
    assert (source / "units-000.json").read_text() == "served"
    assert (source / "sub" / "shard.bin").read_bytes() == b"x" * 4096


def test_the_code_digest_moves_with_a_protocol_served_or_status_module_only(tmp_path):
    """The digest the server advertises and the cycle compares covers exactly the land protocol's modules, on the server's side and in the programs' sources, among which the sweep binary's write the store the server reads and take the lock its saves take, the modules the server answers its other routes from with the pipeline and validation trees those run, and the modules its /status runs beside `status.py`, so an edit to one of them, the store's writer in the binary and the kern stage the kerning routes run among them, makes the cycle restart a server started before it, and an edit to another review module, a test of the binary's or a tool does not. A missing file hashes as empty, so every named one is checked to exist in the tree."""
    engine_dir = Path(landing.__file__).resolve().parent.parent
    assert all((engine_dir / name).is_file() for name in landing.STATUS_MODULES)
    assert all((engine_dir / "tools" / name).is_file() for name in landing.STATUS_TOOL_MODULES)
    store = [f"sweep-blood/{name}.blood" for name in ("land", "store_lock", "verdict_store")]
    assert all((engine_dir / name).is_file() for name in store)
    assert all((engine_dir / "review" / name).is_file() for name in landing.PROTOCOL_MODULES)
    assert all((engine_dir / "review" / name).is_file() for name in landing.SERVED_MODULES)
    engine = tmp_path / "engine"
    review = engine / "review"
    watched_paths = [review / name for name in landing.PROTOCOL_MODULES]
    watched_paths += [review / name for name in landing.SERVED_MODULES]
    watched_paths += [engine / name for name in landing.STATUS_MODULES]
    watched_paths += [engine / "tools" / name for name in landing.STATUS_TOOL_MODULES]
    watched_paths += [engine / name for name in store]
    watched_paths += [
        engine / "pipeline" / "kern.py",
        engine / "pipeline" / "spec_load.py",
        engine / "validation" / "shaping.py",
    ]
    others = [
        review / "build.py",
        engine / "tools" / "artifact_cycle.py",
        engine / "sweep-blood" / "snapshot_tests.blood",
    ]
    for path in (*watched_paths, *others):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n")
    base = landing.code_digest(review)
    for other in others:
        other.write_text("x = 2\n")
        assert landing.code_digest(review) == base, other
    for path in watched_paths:
        path.write_text("x = 2\n")
        assert landing.code_digest(review) != base, path
        path.write_text("x = 1\n")


# The modules outside the digest's trees (`landing.served_paths`) that the kerning routes' trees import, each with why an edit to it cannot change a route's answer. `test_the_code_digest_covers_every_module_the_kerning_routes_run` walks the imports and keeps this list exact.
ROUTE_IMPORTS_OUTSIDE_THE_DIGEST = {
    "engine/review/__init__.py": "an empty package file",
    "engine/review/snapshot.py": "the snapshot's reader, which the digest covers by `STATUS_MODULES`",
    "engine/review/store_lock.py": "a land-protocol module, which the digest covers by `PROTOCOL_MODULES`",
    "engine/tools/artifact_cycle.py": "imported inside run_build's and run_build_gates' build and gate functions, which the routes never call",
    "engine/tools/blood_build.py": "the build of the Blood programs, which the digest covers by `STATUS_TOOL_MODULES`",
    "engine/tools/build_record.py": "the check that a binary is the one its sources build, which the digest covers by `STATUS_TOOL_MODULES`",
    "engine/tools/check_inventory_exec.py": "the kern inventory's position check, which run_build_gates' gates run and the routes never call",
    "engine/tools/console.py": "the build's terminal lines",
    "engine/tools/cycle_paths.py": "the cycle's own paths, read by build and gate functions the routes never call",
    "engine/tools/cycle_timings.py": "the timings journal",
    "engine/tools/green_record.py": "the cycle's green records, read by build and gate functions the routes never call",
    "engine/tools/harfbuzz_source.py": "the HarfBuzz pin, which the review corpus's fingerprint reads and the sweep binary's build fetches, neither of which the routes run",
    "engine/tools/lock_digest.py": "uv.lock's line of the run_build key, which the routes never compute",
    "engine/tools/cores.py": "pool widths",
    "engine/tools/peak_rss.py": "memory telemetry",
    "engine/tools/pins_exec.py": "the pin checker's runner, which run_build_gates' Manual-pin gate runs and the routes never call",
    "engine/tools/sweep_binary.py": "the sweep binary's build and spawn, which the conformance sweep and the corpus build's scan run and the routes never call",
    "engine/tools/sweep_facts_exec.py": "the sweep facts' runner, which run_build_gates' conformance sweep runs and the routes never call",
    "engine/tools/sweep_run_exec.py": "the sweep driver's runner, which run_build_gates' conformance sweep runs and the routes never call",
}


def _walk_outside(starts: list[Path], covered: set[Path], root: Path) -> set[str]:
    """Walk the imports of `starts`, inside functions too, through every module in `covered`, and return the modules reached outside it, repo-relative."""
    seen: set[Path] = set()
    outside: set[str] = set()
    queue = list(starts)
    while queue:
        path = queue.pop().resolve()
        if path in seen:
            continue
        seen.add(path)
        if path not in covered:
            outside.add(path.relative_to(root).as_posix())
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            else:
                continue
            for name in names:
                if name.split(".")[0] != "engine":
                    continue
                stem = root.joinpath(*name.split("."))
                found = next(
                    (
                        candidate
                        for candidate in (stem.with_suffix(".py"), stem / "__init__.py")
                        if candidate.is_file()
                    ),
                    None,
                )
                if found is not None:
                    queue.append(found)
    return outside


def test_the_code_digest_covers_every_module_the_kerning_routes_run():
    """Walk the kerning routes' imports, inside functions too, through every module the digest covers, and check that what lies outside it is exactly `ROUTE_IMPORTS_OUTSIDE_THE_DIGEST`: a new import of a module whose edit could change an answer has to join the digest or this list, with a reason."""
    review = Path(landing.__file__).resolve().parent
    root = review.parent.parent
    served = {path.resolve() for path in landing.served_paths(review)}
    assert {
        review / "kern_routes.py",
        review / "kern_writer.py",
        root / "engine" / "pipeline" / "kern.py",
        root / "engine" / "pipeline" / "table.py",
    } <= served
    outside = _walk_outside([review / name for name in landing.SERVED_MODULES], served, root)
    assert outside == set(ROUTE_IMPORTS_OUTSIDE_THE_DIGEST)


# The modules `status.py`'s imports reach outside the digest's lists and trees, each with why an edit to it cannot change what /status answers. `test_the_code_digest_covers_every_module_the_status_route_runs` walks the imports and keeps this list exact.
STATUS_IMPORTS_OUTSIDE_THE_DIGEST = {
    "engine/review/__init__.py": "an empty package file",
    "engine/review/enrich.py": "the spec loader `snapshot_exec.write_spec` uses for a take or a sweep, neither of which /status runs",
    "engine/review/settled_build.py": "whether a green build stands, which `snapshot take` and a retake ask and /status never does",
    "engine/tools/artifact_cycle.py": "imported inside run_build's and run_build_gates' build and gate functions, which /status never calls",
    "engine/tools/check_inventory_exec.py": "the kern inventory's position check, which run_build_gates' gates run and /status never calls",
    "engine/tools/console.py": "the build's terminal lines",
    "engine/tools/cycle_paths.py": "the cycle's own paths, read by build and gate functions /status never calls",
    "engine/tools/cycle_timings.py": "the timings journal",
    "engine/tools/green_record.py": "the cycle's green records, read by build and gate functions /status never calls",
    "engine/tools/lock_digest.py": "uv.lock's line of the run_build key, which /status never computes",
    "engine/tools/cores.py": "pool widths",
    "engine/tools/peak_rss.py": "memory telemetry, which /status never calls",
    "engine/tools/pins_exec.py": "the pin checker's runner, which run_build_gates' Manual-pin gate runs and /status never calls",
    "engine/tools/sweep_facts_exec.py": "the sweep facts' runner, which run_build_gates' conformance sweep runs and /status never calls",
    "engine/tools/sweep_run_exec.py": "the sweep driver's runner, which run_build_gates' conformance sweep runs and /status never calls",
}


def test_the_code_digest_covers_every_module_the_status_route_runs():
    """Walk `status.py`'s imports, inside functions too, through every module the digest covers, and check that what lies outside it is exactly `STATUS_IMPORTS_OUTSIDE_THE_DIGEST`: so a server started before an edit to a module its /status runs (the components' computation, the snapshot's and the accept sweep's records, what git says of the pointer, the sweep binary's staleness check and spawn and the reading of its answer) is restarted by the next pass that writes under it, and a new import of a module whose edit could change an answer has to join the digest or this list, with a reason."""
    review = Path(landing.__file__).resolve().parent
    root = review.parent.parent
    covered = {path.resolve() for path in landing.served_paths(review)}
    covered |= {(review / name).resolve() for name in landing.PROTOCOL_MODULES}
    covered |= {(review.parent / name).resolve() for name in landing.STATUS_MODULES}
    covered |= {(review.parent / "tools" / name).resolve() for name in landing.STATUS_TOOL_MODULES}
    assert (review / "status.py").resolve() in covered
    assert _walk_outside([review / "status.py"], covered, root) == set(STATUS_IMPORTS_OUTSIDE_THE_DIGEST)


def test_the_server_advertises_the_protocol_its_code_its_root_and_its_store():
    from engine.review import serve

    code = landing.code_digest(Path(serve.__file__).resolve().parent)
    assert serve.capabilities_payload(code) == {
        "land_protocol": landing.LAND_PROTOCOL,
        "code": code,
        "root": str(serve.REPO_ROOT),
        "autosave": str(serve.AUTOSAVE_PATH),
    }
