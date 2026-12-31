"""Tests of what `ams sweep` leaves behind when it is stopped or killed, or refuses its input, through its command line: arguments and files in; exit status, stdout, stderr and files out.

What a function call can show is tested in the package's own tests; what is here needs a process: a land, an accept, a take, an install and a sweep that end at any moment, by a signal, by the end of their caller or by a kill, and what the next one makes of what a killed one left. How the Python callers read these ends is tested beside them (`engine/test_landing.py`, `engine/test_review_accept.py`, `engine/test_review_snapshot.py` and `engine/test_sweep_boundary.py`).

The build is a real table build of the pipeline's mini fixture spec with the frozen mini bundle's font and a small kern table beside it, as `engine/test_review_snapshot.py` builds one. A unit sweeps the mini build of the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`), and the driver's run is over a request written here whose units stand in for `sweep-font`.
"""

import errno
import gzip
import json
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import table_readings, table_runs, tree_copy
from engine.pipeline import fingerprint, fixtures
from engine.pipeline import table as table_module
from engine.review import accept, snapshot, snapshot_exec
from engine.review.verdict_store import AUTOSAVE_NAME
from engine.tools import ams_program, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
SPEC = fixtures.mini_spec()

NOW = "2026-12-17T12:00:00Z"

# How long a test waits for a process or for what it does.
WAIT_SECONDS = 60.0

# The exit status of a command that its lifeline's end or a stop signal stopped (`LIFELINE_EXIT` in `engine/sweep-blood/lifeline.blood`).
STOPPED = 3

STOPS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

# The snapshot directories a home holds for an install to prune, beside the one that `current` names.
OLDER = [f"0000000000{index:02x}" for index in range(1, 16)]


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    ams_program.ensure_built()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("sweep-cli-build")
    table_runs.build_tables(SPEC, out, inputs="fp-cli")
    shutil.copyfile(MINI_FONT, out / "Senior-Regular.otf")
    (out / "kern.tsv").write_text("# kern table\nleading\tleading_side\n", encoding="utf-8")
    snapshot_exec.write_spec(SPEC, REPO_ROOT, out / "spec.json")
    return out


@pytest.fixture
def started() -> Iterator[list[subprocess.Popen]]:
    """The processes a test starts, each killed at the test's end if it is still running."""
    processes: list[subprocess.Popen] = []
    yield processes
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.communicate()


def _heed_stops() -> None:
    """Give a child the dispositions of a run started from a terminal: a suite run inside a detached pass inherits SIGHUP ignored."""
    for number in STOPS:
        signal.signal(number, signal.SIG_DFL)


def _start(started: list[subprocess.Popen], *arguments: object, stdout: int = subprocess.PIPE) -> Any:
    """Start the program. Its type is `Any` because `Popen` types each stream as one that may be None."""
    with ams_program.spawn_held():
        process = subprocess.Popen(
            [*sweep_binary.COMMAND, *map(str, arguments)],
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=subprocess.PIPE,
            preexec_fn=_heed_stops,
        )
    started.append(process)
    return process


def _run(*arguments: object, stdin: bytes = b"") -> subprocess.CompletedProcess:
    processes: list[subprocess.Popen] = []
    process = _start(processes, *arguments)
    try:
        out, err = process.communicate(stdin, timeout=WAIT_SECONDS)
    except BaseException:
        process.kill()
        raise
    return subprocess.CompletedProcess(process.args, process.returncode, out, err)


def _until(condition: Callable[[], object], what: str) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not condition():
        assert time.monotonic() < deadline, f"{what} never happened"
        time.sleep(0.001)


def _tree(root: Path) -> dict[str, bytes]:
    """Every file under `root` by its path from it, and every directory with no bytes."""
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else b""
        for path in sorted(root.rglob("*"))
    }


def _feed(process: subprocess.Popen, path: Path, data: bytes) -> int:
    """Write `data` into the FIFO at `path` once `process` reads it, and return the open write end. macOS lets a writer in while the reader's own open is still under way and answers a write before that open ends with a broken pipe, so the write is tried again until the reader is there."""
    deadline = time.monotonic() + WAIT_SECONDS
    feed = -1
    while feed < 0:
        try:
            feed = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as error:
            assert error.errno == errno.ENXIO, error
            assert process.poll() is None, "the process ended before it opened the FIFO"
            assert time.monotonic() < deadline, "the process never opened the FIFO"
            time.sleep(0.001)
    while data:
        try:
            data = data[os.write(feed, data) :]
        except BrokenPipeError, BlockingIOError:
            assert time.monotonic() < deadline, "the FIFO never took the bytes"
            time.sleep(0.001)
    return feed


# --- the land ----------------------------------------------------------------------------


def _store_bytes(stamp: str, units: list[str]) -> bytes:
    records = ",\n".join(
        json.dumps({"unit": unit, "verdict": "approve", "note": "a note · of some length", "at": "1"})
        for unit in units
    )
    return (
        f'{{"format": "ams-review-verdicts/1", "manifest_generated_at": "{stamp}", "exported_at": "{stamp}", "verdicts": [\n'
        f"{records}\n]}}\n"
    ).encode()


def _land_places(root: Path, store: bytes, units: list[str]) -> Path:
    """A checkout with this store, a served corpus stamped `A` and a staged one stamped `B` that has these human units; returns the store's path."""
    for name, stamp, marker in (("review", "A", "old"), ("review.next", "B", "new")):
        corpus = root / "engine" / "out" / name
        corpus.mkdir(parents=True)
        (corpus / "manifest.json").write_text(json.dumps({"generated_at": stamp, "human_unit_ids": units}))
        (corpus / "units-000.json").write_text(marker)
    path = root / AUTOSAVE_NAME
    path.write_bytes(store)
    return path


def _land_arguments(root: Path) -> list[object]:
    out = root / "engine" / "out"
    named = {
        "autosave": root / AUTOSAVE_NAME,
        "run-dir": root / "run",
        "corpus": out / "review.next",
        "staged": out / "review.next",
        "live": out / "review",
    }
    return ["land", *(word for name, path in named.items() for word in (f"--{name}", path)), f"--now={NOW}"]


def _served(root: Path) -> str:
    return (root / "engine" / "out" / "review" / "units-000.json").read_text()


def test_a_land_killed_at_any_moment_leaves_the_old_store_or_the_new_one(started, tmp_path):
    """The store's write goes through a staging file renamed into place, after the swap, so a kill leaves the whole old store or the whole new one, and never the new one beside the old corpus. A kill while the land is held inside its section, reading a store that is a FIFO fed only a part, leaves the store and the corpus as they were; one once the new store is seen in place leaves both new; the rest fall at moments spread across the time a whole land takes and a little past it."""
    units = [f"u-{index:08}" for index in range(30_000)]
    old = _store_bytes("A", units)

    def fresh(name: str) -> tuple[Path, Path]:
        root = tmp_path / name
        return root, _land_places(root, old, units)

    root, path = fresh("whole")
    begun = time.monotonic()
    done = _run(*_land_arguments(root))
    took = time.monotonic() - begun
    assert done.returncode == 0, done.stderr
    new = path.read_bytes()
    assert new != old and new.count(b'"unit"') == len(units) and _served(root) == "new"

    root, path = fresh("held")
    path.unlink()
    os.mkfifo(path)
    process = _start(started, *_land_arguments(root))
    feed = _feed(process, path, old[:4096])
    process.kill()
    process.wait(WAIT_SECONDS)
    os.close(feed)
    assert path.is_fifo() and _served(root) == "old"

    root, path = fresh("written")
    process = _start(started, *_land_arguments(root))
    _until(lambda: path.read_bytes() == new, "the new store")
    process.kill()
    process.wait(WAIT_SECONDS)
    assert path.read_bytes() == new and _served(root) == "new"

    trials = 16
    for trial in range(trials):
        root, path = fresh(f"trial-{trial}")
        process = _start(started, *_land_arguments(root))
        time.sleep(took * 1.2 * trial / trials)
        process.kill()
        process.wait(WAIT_SECONDS)
        found = path.read_bytes()
        assert found == old or (found == new and _served(root) == "new"), f"trial {trial}"


@pytest.mark.parametrize("stop", STOPS, ids=lambda stop: stop.name)
def test_a_stop_signal_inside_the_lands_section_waits_for_its_end(started, tmp_path, stop):
    """A signal that arrives while the land holds the store's lock, here as it reads a store that is a FIFO, lets it swap the corpus and write the carried store, and then ends it by that signal, with no report."""
    path = _land_places(tmp_path, b"", ["u-1"])
    path.unlink()
    os.mkfifo(path)
    process = _start(started, *_land_arguments(tmp_path))
    store = _store_bytes("A", ["u-1"])
    feed = _feed(process, path, store[:20])
    process.send_signal(stop)
    time.sleep(0.3)
    assert process.poll() is None and _served(tmp_path) == "old"
    os.write(feed, store[20:])
    os.close(feed)
    assert process.wait(WAIT_SECONDS) == -stop
    assert _served(tmp_path) == "new"
    written = json.loads(path.read_bytes())
    assert written["manifest_generated_at"] == "B"
    assert [record["unit"] for record in written["verdicts"]] == ["u-1"]
    assert not (tmp_path / "run" / "land-report.json").exists()


# --- the take and the install --------------------------------------------------------------


def _take_request(build: Path, home: Path) -> bytes:
    return json.dumps(
        {
            "format": "ams-snapshot-take-request/2",
            "tables": str(build),
            "home": str(home),
            "spec": str(build / "spec.json"),
            "source": "build",
            "python": "3.15.2",
        }
    ).encode()


def _take(build: Path, home: Path) -> Path:
    done = _run("snapshot-take", "-", stdin=_take_request(build, home))
    assert (done.returncode, done.stderr) == (0, b""), done.stderr
    return Path(json.loads(done.stdout)["directory"])


def _edited(build: Path, copy: Path) -> Path:
    """A copy of a build with another kern table, whose snapshot has another digest."""
    tree_copy.copytree(build, copy)
    (copy / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    return copy


def _stagings(home: Path) -> set[Path]:
    return {path for path in home.glob(".taking-*") if path.is_dir()}


def _lock_of(staging: Path) -> Path:
    return staging.with_name(f"{staging.name}.lock")


def _held_take(started, build: Path, home: Path) -> tuple[Any, Path]:
    """A take under a lifeline, held midway, by a head file that is a FIFO no one writes; and its staging directory."""
    head = table_module.windows_head_file(build)
    if not head.is_fifo():
        head.unlink()
        os.mkfifo(head)
    request = build / "request.json"
    request.write_bytes(_take_request(build, home))
    others = _stagings(home)
    process = _start(started, "snapshot-take", request, "--lifeline=/dev/stdin")

    def staged() -> list[Path]:
        return sorted(_stagings(home) - others)

    _until(lambda: staged() or process.poll() is not None, "the staging directory")
    assert process.poll() is None, process.communicate()[1]
    return process, staged()[0]


def test_a_take_whose_caller_is_gone_before_its_request_is_whole_makes_no_home(started, tmp_path):
    """The lifeline is watched while the request is still being read."""
    line = tmp_path / "line"
    os.mkfifo(line)
    process = _start(started, "snapshot-take", "-", f"--lifeline={line}")
    os.close(os.open(line, os.O_WRONLY))
    assert process.wait(WAIT_SECONDS) == STOPPED
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize("stop", [None, *STOPS], ids=lambda stop: "lifeline" if stop is None else stop.name)
def test_a_take_stopped_midway_deletes_its_staging_and_says_so(started, built, tmp_path, stop):
    """The end of the caller and each stop signal end a take the same way: its staging directory and lock file are gone, it exits 3 with no answer, and it says what stopped it."""
    build, home = tmp_path / "build", tmp_path / "home"
    tree_copy.copytree(built, build)
    process, staging = _held_take(started, build, home)
    assert _lock_of(staging).is_file()
    if stop is None:
        process.stdin.close()
    else:
        process.send_signal(stop)
    assert process.wait(WAIT_SECONDS) == STOPPED
    why = "the lifeline closed, so the caller is gone" if stop is None else f"{stop.name} arrived"
    assert process.stderr.read().decode() == (
        f"ams sweep: snapshot-take: {why}; stopping with the home as it was\n"
    )
    assert process.stdout.read() == b"" and _tree(home) == {}


@pytest.mark.parametrize("what", ["take", "install"])
def test_a_stop_after_the_snapshot_is_installed_says_that_it_is(started, built, tmp_path, what):
    """A command stopped once its snapshot is current, here held as it answers into a pipe that is full, exits 3 too, and what it says names what is there."""
    home = tmp_path / "home"
    reader, writer = os.pipe()
    os.set_blocking(writer, False)
    for size in (4096, 1):
        try:
            while True:
                os.write(writer, b"x" * size)
        except BlockingIOError:
            pass
    os.set_blocking(writer, True)
    if what == "take":
        request = tmp_path / "request.json"
        request.write_bytes(_take_request(built, home))
        arguments, left = ["snapshot-take", request], "the snapshot it took installed and current"
    else:
        arguments = ["snapshot-install", _take(built, tmp_path / "other"), home]
        left = "the snapshot installed and current"
    process = _start(started, *arguments, "--lifeline=/dev/stdin", stdout=writer)
    os.close(writer)
    try:
        _until(lambda: (home / "current").exists() or process.poll() is not None, "the install")
        time.sleep(0.3)
        assert process.poll() is None
        process.stdin.close()
        assert process.wait(WAIT_SECONDS) == STOPPED
    finally:
        os.close(reader)
    assert process.stderr.read().decode() == (
        f"ams sweep: snapshot-{what}: the lifeline closed, so the caller is gone; stopping with {left}\n"
    )
    current = snapshot.current(home)
    assert current is not None and snapshot.load(current).directory == current
    assert not _stagings(home)


def test_an_install_whose_caller_is_gone_leaves_the_home_and_the_staged_snapshot(started, built, tmp_path):
    """The install is held as it reads the staged record, a FIFO no one writes."""
    home, staged = tmp_path / "home", tmp_path / "staged"
    _take(built, home)
    before = _tree(home)
    staged.mkdir()
    os.mkfifo(staged / snapshot.RECORD_NAME)
    process = _start(started, "snapshot-install", staged, home, "--lifeline=/dev/stdin")
    time.sleep(0.3)
    assert process.poll() is None
    process.stdin.close()
    assert process.wait(WAIT_SECONDS) == STOPPED
    assert process.stderr.read().decode() == (
        "ams sweep: snapshot-install: the lifeline closed, so the caller is gone; stopping with the home as it was\n"
    )
    assert _tree(home) == before and list(_tree(staged)) == [snapshot.RECORD_NAME]


def test_a_take_deletes_what_a_killed_take_left_and_nothing_a_running_one_holds(started, built, tmp_path):
    """A killed take leaves its staging directory and its lock file, and the next take into the home deletes both. A take that still runs holds its lock file, so a take beside it leaves its staging alone, and it deletes its own when it is stopped."""
    build, home = tmp_path / "build", tmp_path / "home"
    tree_copy.copytree(built, build)
    killed, left = _held_take(started, build, home)
    killed.kill()
    killed.wait(WAIT_SECONDS)
    assert left.is_dir() and _lock_of(left).is_file()
    live, staging = _held_take(started, build, home)
    assert not left.exists() and not _lock_of(left).exists()
    taken = _take(built, home)
    assert taken.is_dir() and staging.is_dir() and _lock_of(staging).is_file()
    live.stdin.close()
    assert live.wait(WAIT_SECONDS) == STOPPED
    assert sorted(path.name for path in home.iterdir()) == sorted([taken.name, "current"])


def test_a_take_leaves_staging_whose_lock_file_does_not_open(built, tmp_path):
    """A lock file that is there and does not open is no sign of a dead take."""
    home = tmp_path / "home"
    staging = home / ".taking-deadbeef"
    staging.mkdir(parents=True)
    lock = _lock_of(staging)
    lock.touch()
    lock.chmod(0)
    if os.access(lock, os.W_OK):
        pytest.skip("this user opens a file of mode 000")
    done = _run("snapshot-take", "-", stdin=_take_request(built, home))
    assert done.returncode == 0, done.stderr
    told = done.stderr.decode()
    assert str(lock) in told and "is left as a take's that may be running" in told
    assert staging.is_dir() and lock.is_file()


def _drop_line(path: Path) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    path.unlink()
    path.write_bytes(b"".join(lines[:-1]))


REFUSED_BUILDS: dict[str, Callable[[Path], None]] = {
    "head": lambda build: table_module.windows_head_path(build).unlink(),
    "head-file": lambda build: table_module.windows_head_file(build).unlink(),
    "base-part": lambda build: next(build.glob(f"{table_module.WINDOWS_OUTPUT}.*.base")).unlink(),
    "settlement": lambda build: table_readings.settlement_path(build).unlink(),
    "joins": lambda build: table_module.joins_path(build).unlink(),
    "kern": lambda build: (build / "kern.tsv").unlink(),
    "rule-short": lambda build: _drop_line(table_readings.settlement_path(build)),
}


@pytest.mark.parametrize("missing", REFUSED_BUILDS)
def test_a_take_of_a_build_that_lacks_a_file_or_a_rule_leaves_the_home_as_it_was(built, tmp_path, missing):
    """The refusal names the build, and what was staged before it is deleted."""
    build, home = tmp_path / "build", tmp_path / "home"
    _take(built, home)
    before = _tree(home)
    _edited(built, build)
    REFUSED_BUILDS[missing](build)
    done = _run("snapshot-take", "-", stdin=_take_request(build, home))
    assert (done.returncode, done.stdout) == (1, b"")
    assert str(build) in done.stderr.decode()
    assert _tree(home) == before


def test_a_snapshot_directory_is_one_that_others_can_read(built, tmp_path):
    """An installed snapshot's directory has the mode of any directory a tool makes."""
    assert _take(built, tmp_path / "home").stat().st_mode & 0o777 == 0o755


# --- the accept ----------------------------------------------------------------------------

ACCEPT_STORE = _store_bytes("S", ["u-1", "u-2"])


def _accept_places(root: Path, built: Path, store: bytes = ACCEPT_STORE) -> dict[str, Path]:
    """A checkout the accept writes into: a corpus that shows the build and names two human units, and a store that approves both."""
    corpus = root / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    shown = {
        "generated_at": "S",
        "human_unit_ids": ["u-1", "u-2"],
        "totals": {"units": 2},
        "fonts": {"after": {"sha256": fingerprint.file_sha256(built / "Senior-Regular.otf")}},
        "inputs_fingerprint": {"tables": "fp-cli"},
    }
    (corpus / "manifest.json").write_text(json.dumps(shown))
    (root / AUTOSAVE_NAME).write_bytes(store)
    return {
        "store": root / AUTOSAVE_NAME,
        "corpus": corpus,
        "tables": built,
        "home": root / "home",
        "pointer": root / snapshot.POINTER_RELATIVE,
    }


def _accept_request(places: dict[str, Path], mode: str = "apply", checked: dict | None = None) -> Path:
    """Write the request of an accept, or of a retake where `checked` is the build its caller checked."""
    take = {
        "spec": str(places["tables"] / "spec.json"),
        "source": "build",
        "python": "3.15.2",
    }
    request = accept.accept_request(
        mode,
        retake=checked is not None,
        checked=checked,
        swept=None,
        take=take if mode == "apply" else None,
        **places,
    )
    path = places["store"].with_name("request.json")
    path.write_text(json.dumps(request))
    return path


def _keep(places: dict[str, Path]) -> Path:
    return places["store"].parent / accept.KEEP / accept.KEPT_STORE


def _current(home: Path) -> str | None:
    path = home / "current"
    return path.read_text().strip() if path.exists() else None


def _fill_home(places: dict[str, Path], held: str) -> None:
    """Put into the home what the test's name for it says: nothing; another snapshot that is current and fifteen older ones, which the install prunes; or the snapshot that the accept takes, current already, and the fifteen."""
    if held == "empty":
        return
    home = places["home"]
    if held == "taken":
        _take(places["tables"], home)
    else:
        (home / "000000000000").mkdir(parents=True)
        (home / "000000000000" / snapshot.RECORD_NAME).write_text("{}")
        (home / "current").write_text("000000000000\n")
    for name in OLDER:
        (home / name).mkdir()
        for index in range(200):
            (home / name / f"f{index}").touch()


def _wrote_all(places: dict[str, Path], before: str | None) -> bool:
    """Whether an accept wrote everything it writes, or else nothing; anything between fails."""
    current = _current(places["home"])
    store = places["store"].read_bytes()
    if places["pointer"].exists():
        assert current is not None
        assert json.loads(places["pointer"].read_text())["digest"].startswith(current)
        assert json.loads(store)["verdicts"] == []
        assert gzip.decompress(_keep(places).read_bytes()) == ACCEPT_STORE
        return True
    assert (store, current, _keep(places).exists()) == (ACCEPT_STORE, before, False)
    return False


def _stopped_accept(started, root: Path, built: Path, held: str, stop: signal.Signals | None, wait) -> bool:
    """Run an accept, stop it once `wait` returns, and return whether it wrote everything."""
    places = _accept_places(root, built)
    _fill_home(places, held)
    before = _current(places["home"])
    process = _start(
        started, "accept-apply", _accept_request(places), "--lifeline=/dev/stdin", f"--now={NOW}"
    )
    wait(places["home"])
    if stop is None:
        process.stdin.close()
    else:
        process.send_signal(stop)
    status = process.wait(WAIT_SECONDS)
    answer, told = process.stdout.read(), process.stderr.read()
    whole = _wrote_all(places, before)
    if whole:
        assert status == 0 and json.loads(answer)["state"] == "accepted", told
    else:
        # A signal that arrives before the process has taken its signals over ends it by its default.
        assert status == STOPPED or (stop is not None and status == -stop), told
        assert answer == b""
        assert not _stagings(places["home"]) if places["home"].exists() else True
    return whole


@pytest.mark.parametrize("held", ["empty", "another", "taken"])
def test_an_accept_stopped_at_any_moment_writes_everything_or_nothing(started, built, tmp_path, held):
    """A stop before the take installs its snapshot, by the caller's end or by a signal, exits 3 with nothing written, and one after it lets the accept write the pointer, the kept store, the empty store and its answer, and exit 0. The moments are spread across the time a whole accept takes over that home; then later ones follow until one finds the accept past its commit."""
    places = _accept_places(tmp_path / "whole", built)
    _fill_home(places, held)
    begun = time.monotonic()
    done = _run("accept-apply", _accept_request(places), f"--now={NOW}")
    took = time.monotonic() - begun
    assert done.returncode == 0, done.stderr
    assert _wrote_all(places, None)
    outcomes: list[bool] = []
    moments = [took * 1.2 * trial / 10 for trial in range(10)]
    while moments:
        moment = moments.pop(0)
        stop = (None, *STOPS)[len(outcomes) % 4]
        root = tmp_path / f"trial-{len(outcomes)}"
        outcomes.append(
            _stopped_accept(started, root, built, held, stop, lambda _home, moment=moment: time.sleep(moment))
        )
        if not moments and not any(outcomes) and moment < WAIT_SECONDS / 4:
            moments.append(moment * 2)
    assert set(outcomes) == {False, True}


@pytest.mark.parametrize("stop", [None, signal.SIGTERM], ids=["lifeline", "SIGTERM"])
def test_a_stop_as_the_staging_directory_appears_leaves_none(started, built, tmp_path, stop):
    """The take makes its staging directory and names it to the watch in one step that no stop cuts short, so a stop that arrives as soon as the directory is there deletes it. The directory is there for a few hundredths of a second, so on a busy machine an accept can end before a look sees it; that accept is not counted, and another follows until six have been stopped with the directory there."""
    stopped: list[Path] = []

    def appearing(home: Path) -> None:
        process = started[-1]
        _until(lambda: _stagings(home) or process.poll() is not None, "the staging")
        if process.poll() is None:
            stopped.append(home)

    for trial in range(30):
        _stopped_accept(started, tmp_path / f"trial-{trial}", built, "empty", stop, appearing)
        if len(stopped) == 6:
            break
    assert len(stopped) == 6


@pytest.mark.parametrize("held", ["another", "taken"])
@pytest.mark.parametrize("stop", [None, signal.SIGTERM], ids=["lifeline", "SIGTERM"])
def test_a_stop_while_an_accept_prunes_lets_it_finish(started, built, tmp_path, held, stop):
    """The prune follows the install, so a stop at any moment from its first deletion on ends nothing, and none waits on itself while the accept holds what a stop waits for."""
    for offset in range(6):

        def pruning(home: Path, offset: int = offset) -> None:
            _until(lambda: not all((home / name).exists() for name in OLDER), "the prune")
            time.sleep(offset * 0.004)

        root = tmp_path / f"offset-{offset}"
        assert _stopped_accept(started, root, built, held, stop, pruning)


@pytest.mark.parametrize("blocked", ["folder", "copy"])
def test_a_store_that_cannot_be_kept_is_not_emptied(built, tmp_path, blocked):
    """The store as found is kept before the store is emptied. With no place to keep it, a file standing where its folder goes or a folder where the copy goes, the accept installs the snapshot, writes the pointer and answers that it wrote a part, and the store holds every verdict; run again once there is a place, it keeps the store's bytes and empties it."""
    places = _accept_places(tmp_path, built)
    request = _accept_request(places)
    blocker = _keep(places).parent if blocked == "folder" else _keep(places)
    blocker.parent.mkdir(parents=True)
    if blocked == "folder":
        blocker.touch()
    else:
        (blocker / "held").mkdir(parents=True)
    done = _run("accept-apply", request, f"--now={NOW}")
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)
    assert answer["state"] == "partly-written"
    assert "is not emptied" in answer["message"]
    assert "still holds the verdicts the accept took" in answer["message"]
    assert places["store"].read_bytes() == ACCEPT_STORE and places["pointer"].exists()
    blocker.rename(tmp_path / "moved-away")
    again = _run("accept-apply", request, f"--now={NOW}")
    assert json.loads(again.stdout)["state"] == "accepted", again.stderr
    assert _wrote_all(places, None)
    # No time goes into the kept copy, and its system byte is the same on every platform.
    assert _keep(places).read_bytes()[:10] == bytes([0x1F, 0x8B, 8, 0, 0, 0, 0, 0, 0, 3])


@pytest.mark.parametrize("wrong", ["corpus", "checked"])
def test_a_retake_takes_the_build_that_was_checked_whatever_the_corpus_shows(built, tmp_path, wrong):
    """A retake over a corpus of another build is accepted where the build is the one that was checked, and one over a corpus of this build is refused, with nothing written, where another was."""
    places = _accept_places(tmp_path, built)
    manifest = places["corpus"] / "manifest.json"
    shown = json.loads(manifest.read_text())
    checked = {"font": shown["fonts"]["after"]["sha256"], "tables": "fp-cli"}
    if wrong == "corpus":
        shown["fonts"]["after"]["sha256"] = "0" * 64
        manifest.write_text(json.dumps(shown))
    else:
        checked["font"] = "0" * 64
    done = _run("accept-apply", _accept_request(places, checked=checked), f"--now={NOW}")
    if wrong == "corpus":
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout)["state"] == "accepted" and _wrote_all(places, None)
    else:
        assert done.returncode != 0
        assert (
            "the build changed while the retake ran: its font is not what was checked" in done.stderr.decode()
        )
        assert not _wrote_all(places, None)


def test_the_accept_and_the_land_say_the_same_of_a_store_the_review_server_may_be_serving(built, tmp_path):
    """A store that holds a key twice is one the review server reads and this program refuses. The plan and the land both say so and how to mend it, and neither says to move it aside."""

    def twice(stamp: str) -> bytes:
        return _store_bytes(stamp, ["u-1"]).replace(b'"note"', b'"note": "x", "note"')

    ends = (
        "the review server reads it as a verdict store and may be serving its verdicts. "
        "Change any verdict in the review app, which rewrites the store in the writers' shape and keeps its verdicts; "
        "if that save fails, rewrite the file in that shape by hand, keeping its verdicts"
    )
    places = _accept_places(tmp_path / "accept", built, twice("S"))
    planned = _run("accept-apply", _accept_request(places, "plan"))
    assert planned.returncode == 0, planned.stderr
    refusal = json.loads(planned.stdout)["refusal"]
    assert 'holds "note" twice' in refusal and refusal.endswith(ends)

    path = _land_places(tmp_path / "land", twice("A"), ["u-1"])
    landed = _run(*_land_arguments(tmp_path / "land"))
    said = landed.stdout.decode()
    assert landed.returncode == 1 and said.endswith(f"{ends}; nothing moved\n")
    assert "move it aside" not in refusal + said
    assert path.read_bytes() == twice("A") and _served(tmp_path / "land") == "old"


# --- the sweep's units and its driver ------------------------------------------------------


def _lay_mini(build_once, root: Path) -> None:
    """The spec, the font as built and its facts of the session build `sweep-mini`, under `root`."""
    from engine.fixtures import sweep_cases

    mini = build_once(sweep_cases.NAME, sweep_cases.build_into) / "mini"
    for name in ("spec.json", "built.json", "built.otf"):
        shutil.copyfile(mini / name, root / name)


def _unit_pids(driver: subprocess.Popen) -> set[int]:
    listing = subprocess.run(["ps", "-A", "-o", "ppid=,pid="], capture_output=True, text=True, check=True)
    pairs = (line.split() for line in listing.stdout.splitlines())
    return {int(pid) for parent, pid in pairs if int(parent) == driver.pid}


def _has_ended(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return state.stdout.strip()[:1] in ("", "Z")


def test_a_unit_whose_lifeline_closes_ends_at_once_with_no_answer(started, tmp_path, build_once):
    """The unit is sweeping, as its count of the texts of two symbols says, and has the texts of up to seven to do."""
    _lay_mini(build_once, tmp_path)
    process = _start(
        started,
        "sweep-font",
        tmp_path / "spec.json",
        tmp_path / "built.json",
        tmp_path / "built.otf",
        "--max-length=7",
        "--progress",
        "--lifeline=/dev/stdin",
    )
    while b"shaped 156" not in (line := process.stderr.readline()):
        assert line, "the unit ended before it swept"
    process.stdin.close()
    assert process.wait(WAIT_SECONDS) == STOPPED
    assert process.stderr.read().decode().splitlines()[-1] == (
        "ams sweep: sweep-font: the lifeline closed, so the caller is gone; nothing written"
    )
    assert process.stdout.read() == b""


@pytest.mark.parametrize("stop", [None, *STOPS], ids=lambda stop: "lifeline" if stop is None else stop.name)
@pytest.mark.parametrize("plan", [False, True], ids=["run", "plan"])
def test_a_sweep_stopped_as_it_waits_for_its_request_ends_at_once(started, tmp_path, plan, stop):
    """The request is a FIFO held open with a part of it written, so its end never comes. A stop signal ends the driver with 128 and its number, and the lifeline's end with 3."""
    path = tmp_path / "request.json"
    os.mkfifo(path)
    process = _start(started, "sweep-run", path, "--lifeline=/dev/stdin", *(["--plan"] if plan else []))
    feed = _feed(process, path, b'{"format": ')
    if stop is None:
        process.stdin.close()
    else:
        process.send_signal(stop)
    try:
        assert process.wait(WAIT_SECONDS) == (STOPPED if stop is None else 128 + stop)
    finally:
        os.close(feed)
    why = "the lifeline closed, so the caller is gone" if stop is None else f"stopped by signal {int(stop)}"
    assert process.stderr.read().decode() == (
        f"ams sweep: sweep-run --plan: {why} — nothing planned\n"
        if plan
        else f"ams sweep: sweep-run: {why}, every unit's process killed — nothing written\n"
    )
    assert process.stdout.read() == b""


# A unit that reads its lifeline to the end and does nothing else.
LIFELINE_READER = """#!/bin/sh
for argument; do case "$argument" in --lifeline=*) line="${argument#--lifeline=}";; esac; done
exec cat "$line"
"""


def _write_run(root: Path) -> None:
    """A request `r.json` under `root` for a conform run of three units at once over the texts of up to two of three symbols in two configurations, whose every unit is the program `unit` there, and the facts it names, which give the alphabet alone."""
    (root / "facts.json").write_text(json.dumps({"format": "ams-sweep-facts/2", "alphabet": [97, 98, 99]}))
    configs = [
        {
            "name": name,
            "roster": "settlement",
            "features": features,
            "settle_features": features,
            "cosmetic": False,
            "overlay": False,
        }
        for name, features in (("default", []), ("ss03", ["ss03"]))
    ]
    request = {
        "format": "ams-sweep-run-request/3",
        "driver": "conform",
        "spec": str(root / "unread.json"),
        "facts": str(root / "facts.json"),
        "font": str(root / "unread.otf"),
        "summary": str(root / "summary.json"),
        "jobs": 3,
        "memo_windows": None,
        "report_seconds": None,
        "relink_lock": str(root / "relink.lock"),
        "unit_program": str(root / "unit"),
        "configs": configs,
        "overlay_max_length": 2,
        "cosmetic_max_length": 2,
        "combined_max_length": 5,
        "texts": {"kind": "exhaustive", "max_length": 2, "triggers": {}},
    }
    (root / "r.json").write_text(json.dumps(request))


def test_the_units_of_a_killed_sweep_end_by_their_lifelines(started, tmp_path):
    """The driver has no chance to kill its units, and each holds nothing that keeps another's lifeline open."""
    _write_run(tmp_path)
    (tmp_path / "unit").write_text(LIFELINE_READER)
    (tmp_path / "unit").chmod(0o755)
    process = _start(started, "sweep-run", tmp_path / "r.json")
    _until(lambda: len(_unit_pids(process)) == 3 or process.poll() is not None, "the units")
    time.sleep(0.3)
    units = _unit_pids(process)
    assert len(units) == 3 and not any(map(_has_ended, units))
    process.kill()
    process.wait(WAIT_SECONDS)
    try:
        _until(lambda: all(map(_has_ended, units)), "the end of the units")
    except BaseException:
        for unit in units:
            os.kill(unit, signal.SIGKILL)
        raise
