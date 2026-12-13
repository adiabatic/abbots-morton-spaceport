"""Parity of the snapshot side the sweep binary runs (`engine/tools/snapshot_exec.py`: `ams-sweep snapshot-take`, `snapshot-load`, `window-diff` and `accept-sweep`) with the Python it stands beside (`snapshot.take` and `load`, `window_diff.diff_config`, `accept_sweep.ensure`), through the harness `engine/tools/snapshot_parity.py`. The crate's own tests (`engine/sweep-rs/tests/snapshot.rs` and the unit tests under `engine/sweep-rs/src/`) hold what it writes to golden files; these hold it to the Python over the mini fixture's builds, and go with the Python at the cutover.

The mini builds are made once a run (`build_once`): the accepted mini build and the edit that removes ·Tea's x-height entry extension, whose cell change shows in `·Day·Utter·Tea`, two letters of context from ·Tea, so a sweep at a context of 0 or 1 finds it only through the window diff's witnesses. Each case copies what it edits. The Python sweep's window diffs run in this process (`_diffs_in_process`), as `engine/test_review_accept_sweep.py` runs them.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.pipeline import fixtures, table
from engine.review import accept_sweep, snapshot, sweep_record, tablediff, window_diff
from engine.test_review_diff_units import _mini_build, _without_tea_extension
from engine.tools import snapshot_exec, snapshot_parity, sweep_binary

SPEC = fixtures.mini_spec()
EDITED_SPEC = _without_tea_extension(fixtures.mini_spec())


@pytest.fixture(scope="module")
def builds(build_once):
    def make(directory: Path) -> None:
        _mini_build(SPEC, directory / "accepted", "fp-accepted")
        _mini_build(EDITED_SPEC, directory / "edited", "fp-edited")

    root = build_once("snapshot-exec-mini", make)
    return root / "accepted", root / "edited"


def _copy(source: Path, target: Path) -> Path:
    shutil.copytree(source, target, copy_function=os.link)
    return target


def _diffs_in_process(accepted, tables, configs):
    return {config: window_diff.diff_config(accepted.windows, Path(tables), config) for config in configs}


def _home_with(source: Path, spec, home: Path) -> snapshot.Snapshot:
    """A home holding Python's snapshot of `source`, current."""
    return snapshot.take(source, home, spec=spec)


def test_a_take_writes_the_snapshot_python_writes(builds, tmp_path):
    """Each build taken into an empty home gives the same home, but for the clock and the packed bytes of the gzipped files, whose content is the same; the directory is named for the same digest."""
    for name, build, spec in (("accepted", builds[0], SPEC), ("edited", builds[1], EDITED_SPEC)):
        result = snapshot_parity.run_take(tmp_path / name, build, spec=spec)
        assert result.python is None and result.rust is None
        assert result.comparison.differences == ()
        assert result.comparison.packed > 0
        python = snapshot.current(tmp_path / name / "python" / "home")
        rust = snapshot.current(tmp_path / name / "rust" / "home")
        assert python is not None and rust is not None and python.name == rust.name


def test_a_take_keeps_the_previous_snapshot_and_deletes_older_ones(builds, tmp_path):
    """Taken into a home whose current snapshot is the accepted build's and which holds an older one, both keep the accepted one as the previous and delete the older; taking the accepted build again keeps the directory there."""
    accepted, edited = builds
    seed_root = tmp_path / "seed"
    older = _home_with(edited, EDITED_SPEC, seed_root)
    current = _home_with(accepted, SPEC, seed_root)
    assert older.directory.exists() and current.directory.exists()

    def seed(home: Path) -> None:
        shutil.copytree(seed_root, home, dirs_exist_ok=True)
        (home / "123456789abc").mkdir()
        (home / "123456789abc" / "snapshot.json").write_text("{}")

    result = snapshot_parity.run_take(tmp_path / "work", edited, spec=EDITED_SPEC, seed=seed)
    assert (result.python, result.rust, result.comparison.differences) == (None, None, ())
    for side in ("python", "rust"):
        home = tmp_path / "work" / side / "home"
        assert sorted(path.name for path in home.iterdir()) == sorted(
            [current.directory.name, older.directory.name, "current"]
        )
        assert (home / "current").read_text() == older.directory.name + "\n"
    again = snapshot_parity.run_take(
        tmp_path / "again",
        accepted,
        spec=SPEC,
        seed=lambda home: shutil.copytree(seed_root, home, dirs_exist_ok=True),
    )
    assert (again.python, again.rust, again.comparison.differences) == (None, None, ())


def _break(build: Path, how: str) -> None:
    if how == "no font":
        (build / snapshot.FONT_NAME).unlink()
    elif how == "a rule short":
        path = build / "settlement-ss07.tsv"
        lines = path.read_text().splitlines(keepends=True)
        path.unlink()
        path.write_text("".join(lines[:-1]))
    elif how == "a head file that is not its head's":
        path = table.windows_head_file(build, "ss07")
        raw = path.read_bytes()
        path.unlink()
        path.write_bytes(raw + b"\0")
    elif how == "a part missing":
        head = table.windows_head(build, "ss07")
        (build / head.base.name).unlink()
    elif how == "another stamp":
        path = table.windows_head_path(build, "ss07")
        document = json.loads(path.read_text())
        document["stamps"]["inputs"] = "fp-other"
        path.unlink()
        path.write_text(json.dumps(document, indent=1) + "\n")


@pytest.mark.parametrize(
    "how",
    ["no font", "a rule short", "a head file that is not its head's", "a part missing", "another stamp"],
)
def test_a_refused_take_leaves_the_home_as_it_was(builds, tmp_path, how):
    """A build the take refuses, whether before it writes anything or once the configurations before the last are staged, is refused by both, and each home is as it was seeded: no staging directory, no new snapshot, `current` where it was."""
    accepted, _edited = builds
    broken = _copy(accepted, tmp_path / "broken")
    _break(broken, how)
    seed_root = tmp_path / "seed"
    _home_with(accepted, SPEC, seed_root)
    before = sorted(path.relative_to(seed_root).as_posix() for path in seed_root.rglob("*"))
    result = snapshot_parity.run_take(
        tmp_path / "work",
        broken,
        spec=SPEC,
        seed=lambda home: shutil.copytree(seed_root, home, dirs_exist_ok=True),
    )
    assert result.python is not None and result.rust is not None, result
    assert result.comparison.differences == ()
    for side in ("python", "rust"):
        home = tmp_path / "work" / side / "home"
        assert sorted(path.relative_to(home).as_posix() for path in home.rglob("*")) == before


def test_an_install_moves_a_snapshot_in_as_python_does(builds, tmp_path):
    """A snapshot taken into a scratch home, as the remake takes one, installs into a home holding the accepted build's snapshot as Python installs it: renamed in, made current, the one current before kept; and one whose digest the home already holds is dropped."""
    accepted, edited = builds
    taken = _home_with(edited, EDITED_SPEC, tmp_path / "scratch")
    seed = tmp_path / "seed"
    _home_with(accepted, SPEC, seed)
    homes = {}
    for side, install in (("python", snapshot.install), ("rust", snapshot_exec.install)):
        staged = tmp_path / side / "staged"
        shutil.copytree(taken.directory, staged)
        home = tmp_path / side / "home"
        shutil.copytree(seed, home)
        installed = install(staged, home)
        assert installed.directory == home / taken.directory.name and not staged.exists()
        again = tmp_path / side / "again"
        shutil.copytree(taken.directory, again)
        install(again, home)
        assert not again.exists()
        homes[side] = home
    comparison = snapshot_parity.compare_homes(homes["python"], homes["rust"])
    assert comparison.differences == ()


def test_a_load_reads_and_refuses_what_python_does(builds, tmp_path):
    """The binary's load returns the record Python's does, and refuses a snapshot whose file, digest or windows rows are not the ones its record names, as Python does."""
    taken = _home_with(builds[0], SPEC, tmp_path / "home")
    assert snapshot_exec.load(taken.directory).record == snapshot.load(taken.directory).record

    def tampered(name: str, change) -> Path:
        copy = tmp_path / name
        shutil.copytree(taken.directory, copy)
        change(copy)
        return copy

    cases = [
        tampered(
            "table",
            lambda copy: (copy / snapshot.joins_name("ss04")).write_bytes(
                gzip_of(b"# join table, config ss04\n")
            ),
        ),
        tampered("font", lambda copy: (copy / snapshot.FONT_NAME).write_bytes(b"not a font")),
        tampered("digest", lambda copy: _rewrite(copy, lambda record: record.update(digest="0" * 64))),
        tampered(
            "format",
            lambda copy: _rewrite(copy, lambda record: record.update(format="ams-review-snapshot/5")),
        ),
        tampered(
            "windows",
            lambda copy: _rewrite(copy, lambda record: record["windows"]["ss07"].update(table_digest="x")),
        ),
        tampered(
            "part",
            lambda copy: (
                copy
                / snapshot.WINDOWS_DIR
                / table.windows_head(copy / snapshot.WINDOWS_DIR, "default").base.name
            ).unlink(),
        ),
    ]
    for directory in cases:
        with pytest.raises(snapshot.SnapshotError):
            snapshot.load(directory)
        with pytest.raises(snapshot.SnapshotError):
            snapshot_exec.load(directory)


def gzip_of(data: bytes) -> bytes:
    import gzip

    return gzip.compress(data, mtime=0)


def _rewrite(directory: Path, change) -> None:
    path = directory / snapshot.RECORD_NAME
    record = json.loads(path.read_text())
    change(record)
    path.write_text(json.dumps(record, indent=1) + "\n")


def test_the_window_diff_finds_what_python_finds(builds, tmp_path):
    """Every configuration's window diff, the accepted build's snapshot against the edit, finds the same groups, changed windows, cells, examples and witnesses as Python's, and so does the edit against itself."""
    accepted, edited = builds
    taken = _home_with(accepted, SPEC, tmp_path / "home")
    for config in tablediff.SETTLED_CONFIGS:
        for new in (edited, accepted):
            python = window_diff.diff_config(taken.windows, new, config)
            rust = snapshot_exec.diff_config(taken.windows, new, config)
            assert snapshot_parity.compare_diffs(python, rust) == [], (config, new.name)
    assert any(
        window_diff.diff_config(taken.windows, edited, config).cells for config in tablediff.SETTLED_CONFIGS
    )


@pytest.mark.parametrize("context", [0, 1, 2])
def test_the_sweep_writes_the_record_python_writes(builds, tmp_path, context):
    """The accept's sweep of the edit against the accepted build's snapshot writes the record Python writes, but for its time and its peaks, at the corpus build's context and at the shorter ones where the window diff's witnesses find the change no candidate shows; and answers a record that applies, and none when it may not run, as Python does."""
    accepted, edited = builds
    home = tmp_path / "home"
    _home_with(accepted, SPEC, home)
    result = snapshot_parity.run_sweep(
        tmp_path / "work", home, edited, spec=EDITED_SPEC, context=context, diff=_diffs_in_process
    )
    assert (result.python, result.rust, result.differences) == (None, None, ()), result
    assert (
        result.rust_outcome is not None
        and result.rust_outcome.swept
        and result.rust_outcome.record is not None
    )
    record = result.rust_outcome.record
    assert record["key"]["method"] == sweep_record.METHOD
    assert record["cost"]["letters"] > 0 and (context == 2 or record["cost"]["witnesses"] > 0)
    found: dict = {**record, "changes": [{"config": "ss04", "change": "quiet qsTea", "text": "E652:E653"}]}
    found["configs"] = {**record["configs"], "ss04": ["E652:E653"]}
    found["unwitnessed"] = [{"config": "ss04", "change": "settlement qsTea: a -> b", "window": "qsTea #EDGE"}]
    for name, held in (("again", record), ("found", found)):
        again = snapshot_parity.run_sweep(
            tmp_path / name,
            home,
            edited,
            spec=EDITED_SPEC,
            context=context,
            diff=_diffs_in_process,
            seed=lambda path, held=held: path.write_text(json.dumps(held, indent=1) + "\n"),
        )
        assert (again.python, again.rust, again.differences) == (None, None, ()), name
        assert again.rust_outcome is not None and not again.rust_outcome.swept
        assert again.rust_outcome.record == held
    idle = snapshot_parity.run_sweep(
        tmp_path / "idle", home, edited, spec=EDITED_SPEC, context=context, run=False
    )
    assert (idle.differences, idle.rust_outcome.record if idle.rust_outcome else None) == ((), None)


def test_a_sweep_with_nothing_to_sweep_answers_as_python_does(builds, tmp_path):
    """With no current snapshot, with a build whose font is missing, and with a build whose rules did not change, both answer alike, the last with a record that found nothing."""
    accepted, _edited = builds
    empty = tmp_path / "empty"
    empty.mkdir()
    none = snapshot_parity.run_sweep(tmp_path / "none", empty, accepted, spec=SPEC, context=2)
    assert none.rust_outcome is not None and (none.differences, none.rust_outcome.record) == ((), None)
    home = tmp_path / "home"
    _home_with(accepted, SPEC, home)
    fontless = _copy(accepted, tmp_path / "fontless")
    (fontless / snapshot.FONT_NAME).unlink()
    missing = snapshot_parity.run_sweep(tmp_path / "missing", home, fontless, spec=SPEC, context=2)
    assert missing.rust_outcome is not None and (missing.differences, missing.rust_outcome.record) == (
        (),
        None,
    )
    same = snapshot_parity.run_sweep(
        tmp_path / "same", home, accepted, spec=SPEC, context=2, diff=_diffs_in_process
    )
    assert (same.python, same.rust, same.differences) == (None, None, ())
    assert same.rust_outcome is not None and not sweep_record.has_finds(same.rust_outcome.record)


def test_a_sweep_asks_for_the_spec_only_when_a_rule_changed(builds, tmp_path, monkeypatch):
    """With no spec at hand the binary answers `unspelled` when a settlement row changed, and the caller asks again with the store's dump; the answer is the one a first request with the spec gets."""
    accepted, edited = builds
    home = tmp_path / "home"
    _home_with(accepted, SPEC, home)
    dumped: list[Path] = []
    real = snapshot_exec._dump

    def dump(spec, repo_root, path):
        dumped.append(path)
        return real(EDITED_SPEC, repo_root, path)

    monkeypatch.setattr(snapshot_exec, "_dump", dump)
    outcome = snapshot_exec.ensure(
        store=tmp_path / "store.json",
        tables=edited,
        home=home,
        repo_root=tmp_path / "elsewhere",
        ordinary_context=0,
        threads=1,
        say=lambda _line: None,
    )
    assert len(dumped) == 1 and outcome.swept and outcome.record is not None
    assert outcome.record["cost"]["letters"] > 0


def test_a_refused_sweep_raises_the_sweeps_error(builds, tmp_path):
    """A current snapshot that does not read ends the binary's sweep with `accept_sweep.SweepError`, as it ends Python's."""
    accepted, edited = builds
    home = tmp_path / "home"
    taken = _home_with(accepted, SPEC, home)
    (taken.directory / snapshot.FONT_NAME).write_bytes(b"not a font")
    with pytest.raises(accept_sweep.SweepError) as python:
        accept_sweep.ensure(
            store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC, say=lambda _line: None
        )
    with pytest.raises(accept_sweep.SweepError) as rust:
        snapshot_exec.ensure(
            store=tmp_path / "s.json",
            tables=edited,
            home=home,
            spec=EDITED_SPEC,
            threads=1,
            say=lambda _line: None,
        )
    assert str(python.value) == str(rust.value)


def test_a_take_whose_caller_is_gone_writes_nothing(builds, tmp_path):
    """A take whose lifeline closes while it waits for its request, its standard input held open, exits 3 and leaves no home behind it."""
    sweep_binary.ensure_built()
    read_end, held = os.pipe()
    process = subprocess.Popen(
        [str(sweep_binary.BINARY), "snapshot-take", "-", f"--lifeline=/dev/fd/{read_end}"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        pass_fds=(read_end,),
    )
    os.close(read_end)
    os.close(held)
    assert process.stdin is not None and process.stderr is not None and process.stdout is not None
    returncode = process.wait(timeout=60)
    errors = process.stderr.read()
    for pipe in (process.stdin, process.stdout, process.stderr):
        pipe.close()
    assert returncode == 3 and b"lifeline closed" in errors
    assert not (tmp_path / "home").exists()


def test_the_crates_golden_files_are_what_python_writes_now(tmp_path):
    """The crate's command-line tests hold the binary to the files `engine/sweep-rs/tests/fixtures/make_snapshot.py` writes from the Python, so every file checked in there is what that script writes now: byte for byte, but for the tables and certificates of the snapshot Python took, which the zlib this Python links packs, and which hold the same content."""
    path = Path(__file__).resolve().parent / "sweep-rs" / "tests" / "fixtures" / "make_snapshot.py"
    spec = importlib.util.spec_from_file_location("make_snapshot", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main(tmp_path / "snapshot")
    written = {
        p.relative_to(tmp_path / "snapshot").as_posix(): p.read_bytes()
        for p in (tmp_path / "snapshot").rglob("*")
        if p.is_file()
    }
    held = {
        p.relative_to(module.OUT).as_posix(): p.read_bytes() for p in module.OUT.rglob("*") if p.is_file()
    }
    assert written.keys() == held.keys()

    def same(name: str) -> bool:
        if name.startswith("golden/python-snapshot/") and name.endswith(".gz") and "/windows/" not in name:
            return gzip.decompress(written[name]) == gzip.decompress(held[name])
        return written[name] == held[name]

    assert [name for name in written if not same(name)] == []
