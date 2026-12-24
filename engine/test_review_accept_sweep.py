"""Tests for the accept's sweep (`engine/review/accept_sweep.py`), which the sweep binary runs (`ams-sweep accept-sweep`, through `engine/review/snapshot_exec.py`), its record (`engine/review/sweep_record.py`) and what the corpus build, the readiness check, the cycle's corpus skip and the accept do with it: the corpus build's context as a parameter, which leaves its units as they were; a whole sweep with finds, held to its golden record, and the same sweep at the corpus build's own context, which finds nothing; the binary's spec request, its refusals and its failures; a caller that dies under each signal; the record's key and its unwitnessed changes; the build taking the record's texts as candidates and making units of them; the `accept_sweep` fingerprint component; and the accept's flow around the sweep. The crate's own tests (`engine/sweep-rs/src/accept_sweep.rs`, `window_diff.rs`, `review_scan.rs` and `engine/sweep-rs/tests/snapshot.rs`) cover the window diff, the scan's letters and witnesses, the merge and the record's form.

The fonts and tables are real builds of the pipeline's mini fixture spec, as `engine/test_review_diff_units.py` builds them: the edit removes ·Tea's x-height entry extension, so ·Day+Utter ~x~ ·Tea loses a pixel. Its cell change shows in `·Day·Utter·Tea`, two letters of context from ·Tea, which a certificate of ·Tea's rules shows too. The bare builds are copies of the two whose windows heads hold no certificates (`_without_certificates`), so the corpus build's candidates at a context of 0 or 1 are ·Tea alone and miss the change, which only the window diff's witness `·Day·Utter·Tea` shows: they stand for a change only a longer context shows, and the sweep finds it.
"""

import datetime
import gzip
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from engine.pipeline import fingerprint, fixtures, kernel_io
from engine.pipeline import table as table_module
from engine.review import accept, accept_sweep, build, snapshot, snapshot_exec, status, sweep_record
from engine.review.verdict_store import AUTOSAVE_NAME
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_diff_units import _mini_build, _without_tea_extension
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC = kernable_spec()
EDITED_SPEC = _without_tea_extension(kernable_spec())
TEA = "\ue652"
JUNCTION_TEXT = "\ue653\ue67a\ue652"
CHANGE = "settlement qsTea: qsTea.half.en-y5.en-ext-1 -> qsTea.half.en-y5"
CHANGED = ("default", "ss04", "ss05", "ss07")
# The configurations a sweep of the edit scans, one letter under each: `CHANGED`, and ss04 with ss05, the one combination of the stylistic sets the edit changes a window of.
SCANNED = (*CHANGED, "ss04+ss05")
STAMP = "2026-11-26T09:00:00Z"
# The record of the whole sweep of the bare builds at a context of 0, with what depends on the fonts' and tables' bytes left out (`_golden_form`); `engine/review/fixtures/README.md` says how a rewrite is checked.
GOLDEN = REPO_ROOT / "engine" / "review" / "fixtures" / "accept-sweep" / "finds.json"


def _without_certificates(build: Path) -> Path:
    """Empty every rule's certificate in each configuration's head file of `build`, and in that of the table for every combination of the stylistic sets, and record the new head file in its head, as a build commits a head file."""
    for config in snapshot.taken_configs(build):
        head_file = table_module.windows_head_file(build, config)
        marker, document = gzip.decompress(head_file.read_bytes()).rstrip(b"\n").split(b"\t", 1)
        payload = json.loads(document)
        payload["certificates"] = [[] for _ in payload["certificates"]]
        raw = gzip.compress(
            marker + b"\t" + json.dumps(payload, separators=(",", ":")).encode() + b"\n", mtime=0
        )
        head_file.unlink()
        head_file.write_bytes(raw)
        path = table_module.windows_head_path(build, config)
        head = json.loads(path.read_text())
        head["stamps"][table_module.HEAD_FILE_STAMP].update(
            size=len(raw), sha256=hashlib.sha256(raw).hexdigest()
        )
        path.unlink()
        path.write_text(json.dumps(head, indent=1) + "\n")
    return build


@pytest.fixture(autouse=True)
def _patient_with_other_workers(monkeypatch):
    """Let a dry run wait as long as it takes for the sweep binary's relink lock, where a user's gives up after two seconds: the first test of each worker that needs the binary runs cargo under that lock, and the workers take turns."""
    monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", sweep_binary.TIMEOUT)


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("accept-sweep")
    accepted = _mini_build(SPEC, root / "accepted", "fp-accepted")
    edited = _mini_build(EDITED_SPEC, root / "edited", "fp-edited")
    home = root / "home"
    taken = snapshot.take(accepted, home, spec=SPEC)
    return accepted, edited, taken, home


@pytest.fixture(scope="module")
def bare(builds, tmp_path_factory):
    """The bare builds and the accepted one's snapshot, current in a home of its own."""
    accepted, edited, _taken, _home = builds
    root = tmp_path_factory.mktemp("accept-sweep-bare")
    bare_accepted = _without_certificates(Path(shutil.copytree(accepted, root / "accepted")))
    bare_edited = _without_certificates(Path(shutil.copytree(edited, root / "edited")))
    taken = snapshot.take(bare_accepted, root / "home", spec=SPEC)
    return bare_accepted, bare_edited, taken, root / "home"


def write_record(
    path: Path,
    key: sweep_record.SweepKey,
    *,
    ran_at: str,
    cost: Mapping,
    configs: Sequence[str],
    finds: Mapping[str, Sequence[tuple[str, str]]],
    unwitnessed: Sequence[Mapping[str, str]] = (),
) -> dict:
    """Write a record of the accept's sweep over `key` at `path`, as the sweep binary writes one (the module doc of `engine/sweep-rs/src/accept_sweep.rs`), and return it: `finds` maps a configuration to its (text, change) pairs in order, and every configuration of `configs` is listed, with an empty list where nothing was found."""

    def encode(text: str) -> str:
        return ":".join(f"{ord(character):04X}" for character in text)

    listed = list(dict.fromkeys([*configs, *finds]))
    record = {
        "format": sweep_record.RECORD_FORMAT,
        "key": key.record(),
        "ran_at": ran_at,
        "cost": dict(cost),
        "configs": {
            config: list(dict.fromkeys(encode(text) for text, _change in finds.get(config, ())))
            for config in listed
        },
        "changes": [
            {"config": config, "change": change, "text": encode(text)}
            for config in listed
            for text, change in finds.get(config, ())
        ],
        "unwitnessed": [dict(entry) for entry in unwitnessed],
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return record


def _shards(out: Path, manifest: dict) -> dict[str, bytes]:
    return {part: (out / part).read_bytes() for meta in manifest["classes"] for part in meta["shards"]}


def _units(out: Path, manifest: dict) -> list[dict]:
    return [unit for part in _shards(out, manifest) for unit in json.loads((out / part).read_text())]


def _quiet(**keywords):
    return accept_sweep.ensure(say=lambda _line: None, threads=1, **keywords)


# --- the context parameter ------------------------------------------------------------


def test_the_corpus_build_at_its_own_context_with_no_record_is_the_build_it_was(builds, tmp_path):
    """The context is a parameter, and the corpus build's default is `SWEEP_CONTEXT`: a build that names it, beside a record for other inputs, writes the corpus a build that names neither writes, byte for byte, with the fixed `accept_sweep` component."""
    _accepted, edited, taken, _home = builds
    plain = build.build_table_diff(tmp_path / "plain", taken.directory, edited, spec=EDITED_SPEC)
    stray = tmp_path / "stray.json"
    write_record(
        stray,
        sweep_record.SweepKey(
            "0" * 64, "fp-edited", "0" * 64, sweep_record.SWEEP_CONTEXT, sweep_record.METHOD, True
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


def test_the_finders_fixtures_are_what_their_writer_writes():
    """The crate holds the corpus build's finder and the accept's sweep's reading of the table diff to the letters of `letters.json` (`Finder::add_config` in `engine/sweep-rs/src/review_units.rs` and `scan_letters` in `engine/sweep-rs/src/accept_sweep.rs`), over the answer line and spec dump `engine/sweep-rs/tests/fixtures/make_review_units.py` writes; those two files are what the writer writes now, the dump the mini spec's."""
    path = REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "make_review_units.py"
    loader = importlib_spec(path)
    directory = path.parent / "review-units"
    written = loader.files()
    assert sorted(entry.name for entry in directory.iterdir()) == sorted([*written, "letters.json"])
    for name, data in written.items():
        assert (directory / name).read_bytes() == data, f"{name} is not what {path.name} writes"
    assert (directory / "spec.json").read_bytes() == kernel_io.spec_bytes(fixtures.mini_spec())


def importlib_spec(path: Path):
    import importlib.util

    loader = importlib.util.spec_from_file_location(path.stem, path)
    assert loader is not None and loader.loader is not None
    module = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(module)
    return module


# --- the whole sweep ------------------------------------------------------------------


def _golden_form(record: dict) -> dict:
    """A record with what depends on the fonts' and tables' bytes, or on the run, left out: when it ran, its times and peaks, and the snapshot's digest and the font's sha256 in its key."""
    form = json.loads(json.dumps(record))
    form.pop("ran_at")
    for field in ("diff_seconds", "seconds", "peak_diff_bytes", "peak_scan_bytes"):
        form["cost"][field] = 0
    form["key"]["snapshot"] = form["key"]["font"] = None
    return form


def test_a_sweep_finds_a_change_only_a_witness_shows_and_writes_its_golden_record(bare, tmp_path):
    """·Tea's cell change shows only after ·Day+Utter, two letters to its left, and the bare builds hold no certificate that shows it, so at a corpus-build context of 0 the binary's sweep finds it in the witness `·Day·Utter·Tea` under every configuration whose rules changed, and writes the golden record; a second run answers with the record and sweeps nothing. At a context of 2 the corpus build's own sweep makes that text, so the candidates show the change and the sweep finds nothing."""
    _accepted, edited, taken, home = bare
    said: list[str] = []
    found = accept_sweep.ensure(
        store=tmp_path / "store.json",
        tables=edited,
        home=home,
        spec=EDITED_SPEC,
        ordinary_context=0,
        threads=2,
        say=said.append,
    )
    assert found.swept and found.path == tmp_path / sweep_record.RECORD_RELATIVE
    record = found.record
    assert record is not None and record == json.loads(found.path.read_text())
    assert sweep_record.changes(record) == [CHANGE] and sweep_record.unwitnessed(record) == []
    assert {config: values for config, values in record["configs"].items() if values} == {
        config: ["E653:E67A:E652"] for config in CHANGED
    }
    assert record["key"]["snapshot"] == taken.digest and record["key"]["ordinary_context"] == 0
    assert record["cost"]["threads_asked"] == 2
    assert _golden_form(record) == json.loads(GOLDEN.read_text())
    assert all(line.startswith("accept sweep: ") for line in said) and len(said) == 3
    assert "found 1 change the corpus build's candidates do not show" in said[-1]
    again = _quiet(
        store=tmp_path / "store.json", tables=edited, home=home, spec=EDITED_SPEC, ordinary_context=0
    )
    assert (again.swept, again.record) == (False, record)
    wide = _quiet(store=tmp_path / "wide.json", tables=edited, home=home, spec=EDITED_SPEC)
    assert wide.swept and wide.record is not None and not sweep_record.has_finds(wide.record)
    assert wide.record["cost"]["letters"] == len(SCANNED)


def test_a_certificate_that_shows_the_change_makes_it_no_find(builds, tmp_path):
    """The corpus build shapes each changed letter's certificates too, and a certificate of ·Tea's rules in the builds that keep theirs holds `·Day·Utter·Tea`, so at a context of 0 the change is shown already and the sweep, whose witnesses show it too, finds nothing."""
    _accepted, edited, _taken, home = builds
    found = _quiet(store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC, ordinary_context=0)
    assert found.swept and found.record is not None and not sweep_record.has_finds(found.record)
    assert found.record["cost"]["letters"] == len(SCANNED) and found.record["cost"]["witnesses"] > 0
    assert sweep_record.unwitnessed(found.record) == []


def test_a_sweep_of_another_checkouts_store_asks_for_the_spec_only_when_a_rule_changed(
    bare, tmp_path, monkeypatch
):
    """With no spec at hand, for a store outside this checkout, the binary answers that it needs one when a settlement row changed, and `ensure` dumps the store's spec once and asks again; with no rule changed it never asks."""
    accepted, edited, _taken, home = bare
    dumped: list[Path] = []
    real = snapshot_exec.write_spec

    def write_spec(spec, repo_root, path):
        dumped.append(path)
        return real(EDITED_SPEC, repo_root, path)

    monkeypatch.setattr(snapshot_exec, "write_spec", write_spec)
    found = _quiet(
        store=tmp_path / "s.json",
        tables=edited,
        home=home,
        repo_root=tmp_path / "elsewhere",
        ordinary_context=0,
    )
    assert len(dumped) == 1 and found.swept and sweep_record.has_finds(found.record)
    dumped.clear()
    same = _quiet(store=tmp_path / "same.json", tables=accepted, home=home, repo_root=tmp_path / "elsewhere")
    assert dumped == [] and same.swept and same.record is not None and same.record["cost"]["letters"] == 0


def test_a_sweep_with_nothing_to_sweep_answers_none_or_a_record_that_found_nothing(builds, tmp_path):
    """With no current snapshot, and with a build whose font is missing, there is nothing to sweep and no record; with a build whose rules did not change the record found nothing and diffed and shaped nothing; and with `run` unset only a record that answers is read."""
    accepted, edited, _taken, home = builds
    empty = tmp_path / "empty"
    empty.mkdir()
    said: list[str] = []
    none = accept_sweep.ensure(
        store=tmp_path / "a.json", tables=edited, home=empty, spec=EDITED_SPEC, say=said.append
    )
    assert (none.record, none.swept) == (None, False) and "no snapshot is current under" in said[0]
    fontless = Path(shutil.copytree(accepted, tmp_path / "fontless"))
    (fontless / snapshot.FONT_NAME).unlink()
    missing = _quiet(store=tmp_path / "b.json", tables=fontless, home=home, spec=SPEC)
    assert (missing.record, missing.swept) == (None, False)
    same = _quiet(store=tmp_path / "c.json", tables=accepted, home=home, spec=SPEC)
    assert same.swept and same.record is not None and same.record["cost"]["letters"] == 0
    idle = _quiet(store=tmp_path / "idle" / "d.json", tables=edited, home=home, spec=EDITED_SPEC, run=False)
    assert (idle.record, idle.swept) == (None, False) and not (tmp_path / "idle").exists()


def test_a_refused_or_failed_sweep_is_the_sweeps_error_on_one_line(builds, tmp_path, monkeypatch):
    """A current snapshot that does not read ends the sweep with `SweepError` and the binary's message; a scan width that is no count, a spec that does not load once the binary asks for it, and a binary that does not build or crashes are `SweepError`s too, which the accept prints as one refusal."""
    accepted, edited, taken, good = builds
    home = tmp_path / "home"
    shutil.copytree(taken.directory, home / taken.directory.name)
    (home / snapshot.CURRENT_NAME).write_text(taken.directory.name + "\n")
    (home / taken.directory.name / snapshot.FONT_NAME).write_bytes(b"not a font")
    with pytest.raises(
        accept_sweep.SweepError, match="Senior-Regular.otf is not the file snapshot.json records"
    ):
        _quiet(store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC)
    monkeypatch.setenv("AMS_REVIEW_SCAN_THREADS", "4 GB")
    with pytest.raises(
        accept_sweep.SweepError, match="the accept sweep's scan has no width: AMS_REVIEW_SCAN_THREADS"
    ):
        accept_sweep.ensure(
            store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC, say=lambda _line: None
        )
    monkeypatch.delenv("AMS_REVIEW_SCAN_THREADS")

    def refuse(*_arguments, **_keywords):
        raise ValueError("a rune file that does not read")

    monkeypatch.setattr(snapshot_exec, "load_spec", refuse)
    with pytest.raises(
        accept_sweep.SweepError, match="^the spec does not load: a rune file that does not read$"
    ):
        _quiet(store=tmp_path / "s.json", tables=edited, home=good, repo_root=tmp_path)
    assert not (tmp_path / sweep_record.RECORD_RELATIVE).exists()

    def no_build():
        raise sweep_binary.SweepBuildError("the sweep binary did not build (cargo exited 101):\nerror[E0308]")

    monkeypatch.setattr(sweep_binary, "ensure_built", no_build)
    with pytest.raises(
        accept_sweep.SweepError, match="^the accept sweep cannot run: the sweep binary did not build"
    ):
        _quiet(store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC)
    stand_in = tmp_path / "ams-sweep"
    stand_in.write_text("#!/bin/sh\nkill -KILL $$\n")
    stand_in.chmod(0o755)
    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
    monkeypatch.setattr(sweep_binary, "BINARY", stand_in)
    with pytest.raises(
        accept_sweep.SweepError,
        match="^the accept sweep cannot run: the sweep binary exited -9 on accept-sweep",
    ):
        _quiet(store=tmp_path / "s.json", tables=edited, home=home, spec=EDITED_SPEC)


# A caller of the sweep, a process of its own, held as the binary reads the build's font to key the record: the font is a FIFO no one writes. It starts from the dispositions a run started from a terminal inherits, because a suite run inside a detached pass inherits SIGHUP ignored from its `nohup`, and a caller that ignored the test's SIGHUP would never die.
_CALLER = """
import signal
import sys
from pathlib import Path
from engine.review import accept_sweep
from engine.test_review_diff_units import _without_tea_extension
from engine.test_glyph_chain_exec import kernable_spec
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
tables, home, record = (Path(argument) for argument in sys.argv[1:])
accept_sweep.ensure(store=record, tables=tables, home=home, record_path=record, spec=_without_tea_extension(kernable_spec()), threads=1)
"""


def _running(pid: int) -> bool:
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.mark.parametrize(
    "stop", [signal.SIGTERM, signal.SIGHUP, signal.SIGKILL], ids=["sigterm", "sighup", "sigkill"]
)
def test_a_caller_that_dies_stops_the_sweep_before_its_record(builds, tmp_path, stop):
    """A caller stopped by SIGTERM, SIGHUP or SIGKILL, as a stopped accept or pass stops it, takes the binary down with it: the binary's lifeline closes with the caller (`snapshot_exec.run`), and it exits within seconds with no record written, so no sweep goes on for a caller that is gone."""
    _accepted, edited, _taken, home = builds
    tables = Path(shutil.copytree(edited, tmp_path / "build"))
    held = tables / snapshot.FONT_NAME
    held.unlink()
    os.mkfifo(held)
    record = tmp_path / "accept-sweep.json"
    caller = subprocess.Popen(
        [sys.executable, "-c", _CALLER, str(tables), str(home), str(record)],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    binary: int | None = None
    try:
        deadline = time.monotonic() + 120
        while binary is None:
            assert caller.poll() is None, "the caller ended before the binary held"
            assert time.monotonic() < deadline, "the binary never started"
            found = subprocess.run(
                ["pgrep", "-P", str(caller.pid), "-f", "ams-sweep accept-sweep"],
                capture_output=True,
                text=True,
            ).stdout.split()
            binary = int(found[0]) if found else None
            time.sleep(0.05)
        time.sleep(1.0)
        assert _running(binary)
        os.kill(caller.pid, stop)
        try:
            caller.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("the caller outlived its stop signal")
        deadline = time.monotonic() + 10
        while _running(binary):
            assert time.monotonic() < deadline, "the binary outlived its caller"
            time.sleep(0.05)
        assert not record.exists() and not list(tmp_path.glob(".*.partial"))
    finally:
        if caller.poll() is None:
            caller.kill()
            caller.wait()
        if binary is not None and _running(binary):
            os.kill(binary, signal.SIGKILL)


# --- the record -----------------------------------------------------------------------


def _key(**changes) -> sweep_record.SweepKey:
    import dataclasses

    return dataclasses.replace(
        sweep_record.SweepKey("d" * 64, "tables", "f" * 64, 0, sweep_record.METHOD, True), **changes
    )


def test_a_record_applies_only_to_the_inputs_it_was_swept_for(tmp_path):
    path = tmp_path / "accept-sweep.json"
    assert (
        sweep_record.applicable(path, _key()) is None
        and sweep_record.component(None) == sweep_record.NO_FINDS
    )
    record = write_record(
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
        {"combinations": False},
    ):
        assert sweep_record.applicable(path, _key(**moved)) is None, moved
    assert sweep_record.key_for(None, "tables", "f" * 64, 0, combinations=True) is None
    assert sweep_record.key_for("d" * 64, None, "f" * 64, 0, combinations=True) is None
    assert sweep_record.key_for("d" * 64, "tables", "f" * 64, 0, combinations=True) == _key()


def test_the_component_is_the_records_finds_and_the_fixed_value_for_none(tmp_path):
    path = tmp_path / "accept-sweep.json"
    empty = write_record(path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={})
    assert sweep_record.component(empty) == sweep_record.NO_FINDS
    found = write_record(
        path,
        _key(),
        ran_at=STAMP,
        cost={},
        configs=("default",),
        finds={"default": [(JUNCTION_TEXT, CHANGE)]},
    )
    again = write_record(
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
    """A cell change no text shows is listed with its window, which the sweep prints (`unwitnessed_lines` in `engine/sweep-rs/src/accept_sweep.rs`); it adds no candidate, so the component is the one the finds alone give."""
    path = tmp_path / "accept-sweep.json"
    missing = [{"config": "ss04", "change": "settlement qsIt: qsIt.c -> qsIt.d", "window": "qsIt qsOy.sole"}]
    plain = write_record(path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={})
    record = write_record(
        path, _key(), ran_at=STAMP, cost={}, configs=("default",), finds={}, unwitnessed=missing
    )
    assert sweep_record.unwitnessed(record) == missing and sweep_record.component(
        record
    ) == sweep_record.component(plain)
    assert "and 1 cell change no witness shows" in accept_sweep.summary(record)


# --- the build ------------------------------------------------------------------------


def _record_for(path: Path, taken, edited, finds, ordinary=0, method=sweep_record.METHOD) -> dict:
    key = sweep_record.key_for(
        taken.digest,
        snapshot.tables_stamp(edited),
        fingerprint.file_sha256(edited / "Senior-Regular.otf"),
        ordinary,
        method,
        combinations=snapshot.EVERY_SET in taken.configs
        and table_module.windows_head_path(edited, snapshot.EVERY_SET).is_file(),
    )
    assert key is not None
    return write_record(path, key, ran_at=STAMP, cost={}, configs=CHANGED, finds=finds)


def test_the_build_takes_an_applicable_records_texts_as_candidates_and_makes_units_of_them(builds, tmp_path):
    """At a corpus-build context of 0 ·Tea's change is shown only in a five-letter certificate. A record that names `·Day·Utter·Tea` under every configuration the change holds under gives the build a shorter candidate, so the change is one unit with the join rows there, the unit a build at context 2 makes; the unit has one id in all three builds, since it shows the same pictures whatever changes it stands for; a second build over the same record writes the same bytes."""
    _accepted, edited, taken, _home = builds
    wide = build.build_table_diff(tmp_path / "wide", taken.directory, edited, spec=EDITED_SPEC, context=2)
    narrow = build.build_table_diff(tmp_path / "narrow", taken.directory, edited, spec=EDITED_SPEC, context=0)
    junction = {
        unit["id"]: unit for unit in _units(tmp_path / "wide", wide) if unit["codepoints"] == "E653:E67A:E652"
    }
    (junction_id,) = junction
    alone = {unit["id"]: unit for unit in _units(tmp_path / "narrow", narrow)}
    assert "settlement qsTea" not in alone[junction_id]["row_key"]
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
    assert manifest["generated_at"].startswith(stamp.isoformat().replace("+00:00", "Z-"))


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
def repo(tmp_path, bare):
    """A checkout the accept reads: the served corpus's manifest, written by hand for the bare edited build, a store approving its one human unit, and a snapshot home holding the bare accepted snapshot as current."""
    _accepted, edited, taken, _home = bare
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


def _accept(root: Path, tables: Path, *, context: int = 0, **kwargs) -> int:
    store = root / AUTOSAVE_NAME
    kwargs.setdefault(
        "sweep",
        lambda run=True: accept_sweep.ensure(
            store=store,
            tables=tables,
            home=root / "home",
            run=run,
            spec=EDITED_SPEC,
            ordinary_context=context,
            threads=1,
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
        spec=EDITED_SPEC,
        **kwargs,
    )


def test_the_accept_sweeps_when_no_record_answers_and_refuses_on_finds_the_corpus_lacks(repo, bare, capsys):
    _accepted, edited, _taken, _home = bare
    path = repo / sweep_record.RECORD_RELATIVE
    assert _accept(repo, edited) == 1
    out = capsys.readouterr().out
    assert (
        f"scanning the corpus build's candidates for {len(SCANNED)} letters under {len(SCANNED)} configurations"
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
    assert record["cost"]["letters"] == len(SCANNED) and record["cost"]["threads_asked"] == 1
    assert record["cost"]["configs"] == len(CHANGED) + 1 and record["cost"]["windows"] > 0
    assert sweep_record.unwitnessed(record) == []
    written = path.read_bytes()
    assert _accept(repo, edited) == 1
    assert "holds the sweep of these inputs" in capsys.readouterr().out and path.read_bytes() == written
    assert _accept(repo, edited, apply=True) == 1
    out = capsys.readouterr().out
    assert "the Queue does not show" in out and "Nothing was written." in out
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is None


def test_the_accept_proceeds_once_the_corpus_was_built_with_the_records_finds(repo, bare, capsys):
    _accepted, edited, _taken, _home = bare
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


def test_the_apply_sweeps_before_it_takes_the_snapshot(repo, bare, capsys):
    _accepted, edited, _taken, _home = bare
    assert _accept(repo, edited, apply=True) == 1
    out = capsys.readouterr().out
    assert (
        f"for {len(SCANNED)} letters under {len(SCANNED)} configurations" in out
        and "the Queue does not show" in out
    )
    assert "Nothing was written but the accept sweep's record" in out
    assert snapshot.read_pointer(repo / snapshot.POINTER_RELATIVE) is None


def test_a_sweep_that_finds_nothing_lets_the_accept_through(repo, bare, capsys):
    _accepted, edited, _taken, _home = bare
    assert _accept(repo, edited, context=2) == 0
    out = capsys.readouterr().out
    assert "found nothing the corpus build's candidates do not show" in out and "ERROR" not in out
    assert not sweep_record.has_finds(sweep_record.read(repo / sweep_record.RECORD_RELATIVE))


def test_with_no_changed_letter_the_sweep_is_nothing(repo, bare, capsys):
    accepted, _edited, _taken, _home = bare
    manifest_path = repo / "engine" / "out" / "review" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["fonts"]["after"]["sha256"] = fingerprint.file_sha256(accepted / "Senior-Regular.otf")
    manifest["inputs_fingerprint"]["tables"] = "fp-accepted"
    manifest_path.write_text(json.dumps(manifest))
    assert _accept(repo, accepted) == 0
    out = capsys.readouterr().out
    assert "no letter's rules changed since the accepted snapshot, so there is nothing to sweep" in out
    record = sweep_record.read(repo / sweep_record.RECORD_RELATIVE)
    assert record is not None and record["cost"]["letters"] == 0 and not sweep_record.has_finds(record)
    assert record["cost"]["configs"] == 0 and record["cost"]["threads_asked"] == 0


def test_a_retake_skips_the_sweep(repo, bare, capsys):
    _accepted, edited, _taken, _home = bare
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


def test_the_dry_run_only_reads_the_record_while_a_refusal_stands(repo, bare, capsys):
    """While a refusal before the sweep stands (here a pass holding the pass lock), the dry run asks the binary only for the record that answers for the inputs, and sweeps nothing, so no diff or scan runs beside a pass."""
    from engine.review.store_lock import hold_flock
    from engine.tools import store_guards

    _accepted, edited, _taken, _home = bare
    store = repo / AUTOSAVE_NAME
    asked: list[bool] = []

    def sweep(run=True):
        asked.append(run)
        return accept_sweep.ensure(
            store=store,
            tables=edited,
            home=repo / "home",
            run=run,
            spec=EDITED_SPEC,
            ordinary_context=0,
            threads=1,
        )

    with hold_flock(store_guards.pass_lock_path_for(store)):
        assert _accept(repo, edited, sweep=sweep) == 1
    out = capsys.readouterr().out
    assert asked == [False]
    assert "a pass holds" in out and "run the accept's sweep once the refusals below clear" in out
    assert not (repo / sweep_record.RECORD_RELATIVE).exists()
