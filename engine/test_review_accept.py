"""Tests for the table-diff accept and the remake (`engine/review/accept.py`): each refusal of the accept, the dry run, which writes nothing, an `--apply`, which takes the snapshot, writes the pointer, empties the store under its lock beside a listening review server and tells the open tabs, `--retake`, and the remake, over a stubbed export and build, in a git tree whose last commit to the pointer names the snapshot.

The build is a real table build of the pipeline's mini fixture spec with the frozen mini bundle's font and a small kern table beside it, as engine/test_review_snapshot.py builds one; the corpus is a manifest written by hand, since the accept reads only its stamp, its human units, its after font and its `tables` component. The readiness check and the reload sent to the open tabs are stubbed.
"""

import functools
import gzip
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import fingerprint, fixtures, run_build
from engine.review import accept, snapshot, status
from engine.review.store_lock import hold_flock, holder, lock_path_for
from engine.review.verdict_store import AUTOSAVE_NAME
from engine.tools import artifact_cycle as ac
from engine.tools import cycle_paths, harfbuzz_source, store_guards, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
SPEC = fixtures.mini_spec()
STAMP = "2026-11-26T09:00:00Z"
HUMAN = ["u-1AAAAAAAAAA", "u-1BBBBBBBBBB"]
READY = ({"checks": {"corpus": {"level": "ok", "detail": "present"}}}, True)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("accept-build")
    run_build.build_tables(SPEC, out, inputs="fp-accept")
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
    kwargs.setdefault("take", functools.partial(snapshot.take, spec=SPEC))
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


def test_a_binary_that_fails_after_it_installs_the_snapshot_says_what_is_installed_and_what_to_run(
    repo, built, tmp_path, capsys
):
    """The binary checks everything before it moves the snapshot in, so a failure before the move leaves the home as it was, and the accept says nothing was written. One after it, an answer lost once the snapshot is current, is no refusal that wrote nothing: the accept reads `current`, names the snapshot it holds and the recovery that writes the pointer and the store. Here the readiness check is the snapshot row itself (`status._snapshot_check`), which fails while `current` names another snapshot than the pointer, so the plain rerun refuses; the recovery the accept names, the remake and then the accept, is followed to the end."""
    home = repo / "home"
    pointer = repo / snapshot.POINTER_RELATIVE
    _git(repo, "init", "-q")
    accepted = snapshot.take(built, home, spec=SPEC)
    snapshot.write_pointer(accepted, pointer)
    _git(repo, "add", str(snapshot.POINTER_RELATIVE))
    _git(repo, "commit", "-q", "-m", "accept")
    edited = tmp_path / "edited-build"
    shutil.copytree(built, edited)
    (edited / "kern.tsv").write_text("# an edited kern table\n", encoding="utf-8")

    def readiness():
        row = status._snapshot_check(pointer, home)
        return {"checks": {"snapshot": row}}, row["level"] != "fail"

    store = (repo / AUTOSAVE_NAME).read_bytes()
    pointed = pointer.read_bytes()

    def fails_before(_tables, _home):
        raise sweep_binary.SweepRunError("the binary was killed")

    assert _run(repo, edited, apply=True, take=fails_before, readiness=readiness) == 1
    out = capsys.readouterr().out
    assert f"the sweep binary failed, and {home} is as it was" in out and "Nothing was written" in out

    def fails_after(tables, home):
        snapshot.take(tables, home, spec=SPEC)
        raise sweep_binary.SweepRunError("the binary gave no answer")

    assert _run(repo, edited, apply=True, take=fails_after, readiness=readiness) == 1
    out = capsys.readouterr().out
    new = snapshot.current(home)
    assert new is not None and new != accepted.directory and accepted.directory.is_dir()
    assert f"the sweep binary failed after it installed the snapshot {new.name}, which is current" in out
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
    """A retake checks no readiness, so after a failure past its commit the same retake runs again: its take finds the snapshot it installed, keeps it and writes the pointer and the store."""

    def fails_after(tables, home):
        snapshot.take(tables, home, spec=SPEC)
        raise sweep_binary.SweepRunError("the binary gave no answer")

    retake = dict(apply=True, retake=True, stamped=lambda _tables: True)
    assert _run(repo, built, take=fails_after, **retake) == 1
    out = capsys.readouterr().out
    current = snapshot.current(repo / "home")
    assert current is not None
    assert "`make review-accept ARGS='--apply --retake'` again keeps that snapshot and writes them" in out
    assert _run(repo, built, **retake) == 0
    assert snapshot.current(repo / "home") == current
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is not None


def test_the_apply_takes_the_snapshot_writes_the_pointer_and_empties_the_store(
    repo, built, capsys, monkeypatch
):
    """The apply runs beside a listening review server: it writes the empty store holding the store's lock, which the server's saves take without waiting, so a save made meanwhile gets a retryable 503, and then tells the open tabs to reload onto the empty store by the snapshot's digest."""
    store = repo / AUTOSAVE_NAME
    before = store.read_bytes()
    locked: list[bool] = []
    write_store = accept.write_store

    def write_locked(path, *args, **kwargs):
        locked.append(holder(lock_path_for(path)) is not None)
        return write_store(path, *args, **kwargs)

    monkeypatch.setattr(accept, "write_store", write_locked)
    told: list[tuple[Path, str, list]] = []

    def tell(path: Path, digest: str) -> bool:
        told.append((path, digest, json.loads(path.read_text(encoding="utf-8"))["verdicts"]))
        return True

    assert _run(repo, built, apply=True, tell=tell) == 0
    out = capsys.readouterr().out
    assert locked == [True]
    current = snapshot.current(repo / "home")
    assert current is not None
    taken = snapshot.load(current)
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) == snapshot.pointer_record(taken)
    document = json.loads(store.read_text(encoding="utf-8"))
    assert document["manifest_generated_at"] == STAMP and document["verdicts"] == []
    assert "accepted" not in document and "cleared" not in document
    assert gzip.decompress((repo / accept.KEEP / accept.KEPT_STORE).read_bytes()) == before
    assert f"the snapshot {taken.digest[:12]} is current" in out
    assert told == [(store, taken.digest[:12], [])] and "the open review tabs reload onto it" in out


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
    snapshot.write_pointer(taken, root / snapshot.POINTER_RELATIVE)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "accept")
    return root, taken


def _remake(
    root: Path, home: Path, built: Path, source: Path | None = None, *, pass_held: bool = False
) -> int:
    """Run the remake with an export that makes an empty tree and a build that takes a snapshot of `source`, the mini build unless another is named, as the tree's own build and snapshot would."""

    def export(_revision: str, tree: Path) -> None:
        tree.mkdir(parents=True)

    def build(_tree: Path, _out: Path, scratch_home: Path) -> None:
        snapshot.take(source or built, scratch_home, spec=SPEC)

    return accept.remake(
        home=home,
        work=root / "work",
        store=root / AUTOSAVE_NAME,
        repo_root=root,
        export=export,
        build=build,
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
    shutil.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    another = snapshot.take(other, home, spec=SPEC)
    assert ac.missing_accepted_snapshot(root, home) == (taken.digest, commit)
    snapshot.write_pointer(another, root / snapshot.POINTER_RELATIVE)
    assert ac.missing_accepted_snapshot(root, home) is None
    assert ac.missing_accepted_snapshot(root, tmp_path / "empty-home") is None
    (root / snapshot.POINTER_RELATIVE).unlink()
    assert ac.missing_accepted_snapshot(root, home) is None


def test_a_pass_remakes_a_missing_accepted_snapshot_under_its_own_lock_and_a_dry_run_only_says_so(
    monkeypatch, capsys
):
    """A pass on a machine that lacks the accepted snapshot runs the remake of the pointer's commit, telling it the pass lock is held; a dry run names what a pass would do and builds nothing; a machine that has the snapshot, and the engine suite's switch, run no remake."""
    remakes: list[dict] = []
    monkeypatch.setattr(accept, "remake", lambda **arguments: remakes.append(arguments) or 0)
    monkeypatch.setattr(ac, "missing_accepted_snapshot", lambda **_: ("d" * 64, "c" * 40))
    ac.install_accepted_snapshot()
    assert remakes == [] and capsys.readouterr().out == ""
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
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
        assert refusal is not None and "is not UTF-8" in refusal
    assert ac.heavy_stages(None) == []


def test_a_dry_run_pass_asks_about_the_accepted_snapshot_without_the_sweep_binary(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A dry run builds nothing, the sweep binary included: whether this machine lacks the accepted snapshot is answered from the current snapshot's record, its digest being the pointer's, and so is whether a pass would start with the remake (`artifact_cycle.heavy_stages`)."""
    root, taken = pointed
    home = tmp_path / "home"
    assert _remake(root, home, built) == 0
    other = tmp_path / "other-build"
    shutil.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    another = snapshot.take(other, tmp_path / "another", spec=SPEC)
    capsys.readouterr()
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", True)
    monkeypatch.setattr(ac, "ROOT", root)
    monkeypatch.setattr(snapshot, "DEFAULT_HOME", home)
    monkeypatch.setattr(sweep_binary, "_BUILT", False)
    monkeypatch.setattr(sweep_binary, "cargo_build", lambda **_: pytest.fail("the dry run built the binary"))
    monkeypatch.setattr(snapshot, "load", lambda *_, **__: pytest.fail("the dry run ran the binary"))
    assert ac.install_accepted_snapshot(dry_run=True) is None
    assert capsys.readouterr().out == "" and ac.heavy_stages(None) == []
    shutil.copytree(another.directory, home / another.directory.name)
    (home / snapshot.CURRENT_NAME).write_text(another.directory.name + "\n", encoding="utf-8")
    assert ac.install_accepted_snapshot(dry_run=True) is None
    assert (
        f"lacks the accepted snapshot, {taken.digest[:12]}; a pass first remakes it"
        in capsys.readouterr().out
    )
    assert ac.heavy_stages(None) == ["the accepted snapshot's remake"]


def test_a_remake_whose_binary_fails_says_whether_the_snapshot_is_installed(
    pointed, built, tmp_path, capsys, monkeypatch
):
    """A sweep binary that fails during the install leaves the home as it was or the snapshot installed and current; the remake reads which from `current` and the snapshot's record and says so: installed, it reports the snapshot current and exits 0, and otherwise it says the home is as it was, keeps its work directory and exits 1."""
    root, taken = pointed
    install = snapshot.install

    def fails_before(_directory, _home):
        raise sweep_binary.SweepRunError("the binary was killed")

    monkeypatch.setattr(snapshot, "install", fails_before)
    home = tmp_path / "home"
    assert _remake(root, home, built) == 1
    out = capsys.readouterr().out
    assert f"the sweep binary failed, and {home} is as it was" in out and (root / "work").exists()
    assert snapshot.current(home) is None

    def fails_after(directory, home):
        install(directory, home)
        raise sweep_binary.SweepRunError("the binary gave no answer")

    monkeypatch.setattr(snapshot, "install", fails_after)
    assert _remake(root, home, built) == 0
    out = capsys.readouterr().out
    assert f"the sweep binary failed after it installed {taken.digest[:12]}" in out
    assert snapshot.current(home) == home / taken.digest[:12] and not (root / "work").exists()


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


def test_a_remake_whose_build_gives_another_digest_names_the_retake_and_installs_nothing(
    pointed, built, tmp_path, capsys
):
    root, _taken = pointed
    other = tmp_path / "other-build"
    shutil.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    home = tmp_path / "home"
    assert _remake(root, home, built, source=other) == 1
    out = capsys.readouterr().out
    assert "not" in out and "make review-accept ARGS='--apply --retake'" in out
    assert "took the accepted snapshot" not in out
    assert snapshot.current(home) is None and (root / "work").exists()


def test_a_remake_that_misses_names_the_python_that_took_the_accepted_snapshot_when_another_remade_it(
    pointed, built, tmp_path, capsys
):
    """The tables' stamp is the AST dump of the Python that builds it, so a remake under another Python than the one the pointer records misses on the stamp alone; the refusal names both, and says nothing of either when the pointer records none."""
    root, _taken = pointed
    pointer_path = root / snapshot.POINTER_RELATIVE
    pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
    other = tmp_path / "other-build"
    shutil.copytree(built, other)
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


def test_the_remake_environment_shares_this_checkouts_caches_and_python_without_its_virtual_environment(
    monkeypatch, tmp_path
):
    """The tree's environment is made with this process's Python, so a tree exported from a commit with no `.python-version`, or another one, stamps its tables as this checkout does."""
    monkeypatch.setenv("VIRTUAL_ENV", "/somewhere/.venv")
    monkeypatch.setenv("UV_PYTHON", "3.0")
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    environment = accept.remake_environment(tmp_path)
    assert "VIRTUAL_ENV" not in environment
    assert environment["UV_PYTHON"] == platform.python_version()
    assert environment["UV_CACHE_DIR"] == str(tmp_path / ".uv-cache")
    assert environment["CARGO_TARGET_DIR"] == str(
        tmp_path / "engine" / "kernel-rs" / "target" / "snapshot-remake"
    )


# A stand-in for `cargo build --release --manifest-path <manifest>` under `CARGO_TARGET_DIR`: it writes the manifest's binary where cargo writes it, `<CARGO_TARGET_DIR>/release/<binary>`, as a program that answers a run with no arguments with exit 2, as each crate's binary answers its first run.
FAKE_CARGO = """\
import os, stat, sys, tomllib
from pathlib import Path
manifest = Path(sys.argv[sys.argv.index("--manifest-path") + 1])
name = tomllib.loads(manifest.read_text())["bin"][0]["name"]
binary = Path(os.environ["CARGO_TARGET_DIR"]) / "release" / name
binary.parent.mkdir(parents=True, exist_ok=True)
binary.write_text("#!/bin/sh\\nexit 2\\n")
binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
"""


def test_the_remake_links_every_crate_s_target_so_each_binary_is_found_where_cargo_builds_it(
    monkeypatch, tmp_path
):
    """The remake's children build with `CARGO_TARGET_DIR` set, so cargo writes every crate's release binary under it, while each module that builds and runs a crate looks for the binary under the crate's own `target`. A tree exported with no target directory gets every crate's `target` linked to that directory before its build runs (`accept.build_in_tree`), so the kernel's, the spec loader's and the build crate's modules, which the remake's build runs, and the sweep crate's, which its snapshot take runs (`ams-sweep snapshot-take`), each find the binary they built. Here a stand-in `cargo` writes each binary where cargo would, each module is pointed at the tree, the sweep crate's HarfBuzz source is taken as fetched, and the tree's build itself is not run. The sweep binary's build stamps it with its sources, so a caller that must build nothing finds it current until a source moves (`sweep_binary.require_current`)."""
    from engine.pipeline import build_exec, kernel_exec, spec_exec
    from engine.tools import sweep_binary

    tree = tmp_path / "tree"
    for module in (kernel_exec, spec_exec, build_exec, sweep_binary):
        manifest = tree / module.MANIFEST.relative_to(module.REPO_ROOT)
        manifest.parent.mkdir(parents=True)
        shutil.copyfile(module.MANIFEST, manifest)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "cargo").write_text(f"#!{sys.executable}\n{FAKE_CARGO}")
    (tools / "cargo").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    cargo_target = tmp_path / "cargo-target"
    monkeypatch.setenv("CARGO_TARGET_DIR", str(cargo_target))
    with monkeypatch.context() as unbuilt:
        unbuilt.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0))
        accept.build_in_tree(
            tree, tmp_path / "out", tmp_path / "home", {"CARGO_TARGET_DIR": str(cargo_target)}
        )
    monkeypatch.setattr(sweep_binary.harfbuzz_source, "ensure_source", lambda _root: None)
    for module in (kernel_exec, spec_exec, build_exec, sweep_binary):
        for name in ("MANIFEST", "BINARY", "LOCK_PATH"):
            monkeypatch.setattr(module, name, tree / getattr(module, name).relative_to(module.REPO_ROOT))
        monkeypatch.setattr(module, "REPO_ROOT", tree)
        module.cargo_build()
        assert module.BINARY.resolve() == (cargo_target / "release" / module.BINARY.name).resolve()
    assert sweep_binary.stamp_path().read_text(encoding="utf-8").strip() == sweep_binary.sources_digest()
    sweep_binary.require_current()
    source = tree / "engine" / "sweep-rs" / "src" / "main.rs"
    source.parent.mkdir(parents=True)
    source.write_text("fn main() {}\n", encoding="utf-8")
    with pytest.raises(sweep_binary.SweepStaleError, match="run `make sweep-build`"):
        sweep_binary.require_current()


def test_the_remake_seeds_the_trees_harfbuzz_source_from_this_checkouts_without_the_network(
    tmp_path, monkeypatch
):
    """The exported tree builds its own sweep binary, which compiles the HarfBuzz source `uv.lock` pins, under the tree's crate `target`, linked to the remake's shared cargo target. The tree build copies this checkout's stamped source there when the tree's lock pins the same sdist (`harfbuzz_source.seed_source`), so it fetches nothing; a tree pinning another leaves its own build to fetch it, and one with a stamped source keeps it."""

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
    (tree / "engine" / "sweep-rs").mkdir(parents=True)
    (tree / "engine" / "sweep-rs" / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
    shutil.copyfile(here / "uv.lock", tree / "uv.lock")
    cargo_target = tmp_path / "cargo-target"
    with monkeypatch.context() as unbuilt:
        unbuilt.setattr(subprocess, "run", lambda argv, **_: subprocess.CompletedProcess(argv, 0))
        accept.build_in_tree(
            tree,
            tmp_path / "out",
            tmp_path / "home",
            {"CARGO_TARGET_DIR": str(cargo_target)},
            repo_root=here,
        )
    seeded = harfbuzz_source.source_dir(tree, pin)
    assert seeded.resolve().is_relative_to(cargo_target.resolve())
    assert (seeded / "sub" / "hb.hh").read_text(encoding="utf-8") == "// a header\n"
    assert harfbuzz_source.ensure_source(tree) == seeded
    (seeded / "sub" / "hb.hh").write_text("// kept\n", encoding="utf-8")
    assert harfbuzz_source.seed_source(tree, here) == seeded
    assert (seeded / "sub" / "hb.hh").read_text(encoding="utf-8") == "// kept\n"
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
            accept.build_in_tree(
                tree,
                tmp_path / "out",
                tmp_path / "home",
                {"CARGO_TARGET_DIR": str(tmp_path / "cargo-target")},
                repo_root=here,
            )
    assert "\n" not in str(refused.value) and "No space left on device" in str(refused.value)
    seeded = harfbuzz_source.source_dir(tree, pin)
    assert not (seeded.parent / harfbuzz_source.STAMP_NAME).exists()
    assert not seeded.parent.exists() or not any(seeded.parent.iterdir())
    leftovers = (
        [path.name for path in seeded.parent.parent.iterdir()] if seeded.parent.parent.exists() else []
    )
    assert leftovers == [] or leftovers == [seeded.parent.name], leftovers
