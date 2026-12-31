"""Tests for the pyright check's self-skip in `engine/tools/pyright_gate.py`: which files its closure covers, when a matching green record skips the check before anything spawns, what a finished check records, how a second check over the same tree waits for the first, and what abandoning or interrupting a check leaves. The spawn is stubbed, because the suite's own pyright run is the real check. engine/conftest.py's autouse fixture redirects every green record and the type check's lock under tmp_path."""

import os
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from engine.tools import cycle_paths, green_record
from engine.tools import pyright_gate as pg
from engine.tools import sweep_binary

ROOT = Path(__file__).resolve().parent.parent


class _Process:
    def __init__(self, returncode: int):
        self.returncode = returncode
        self.terminated = False

    def wait(self) -> int:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True


def _spawn_stub(monkeypatch, returncode: int | None):
    """Capture every spawn's argv and environment. With a None return code, any spawn fails the test."""
    spawned: list[tuple[list[str], dict | None]] = []

    def fake_popen(argv, cwd, env=None):
        assert returncode is not None, "the record should have answered before anything spawned"
        spawned.append((list(argv), env))
        return _Process(returncode)

    monkeypatch.setattr(pg.subprocess, "Popen", fake_popen)
    return spawned


def _fingerprints(monkeypatch, values):
    """Stub the closure fingerprint with one value per call: the key `begin` reads, then the key `conclude` reads again before recording."""
    sequence = iter(values)
    monkeypatch.setattr(pg, "closure_fingerprint", lambda root=ROOT: next(sequence))


def test_the_closure_is_what_pyright_is_pointed_at_and_nothing_else():
    """The roots are the `[tool.pyright]` paths in pyproject.toml. The closure holds only Python sources and stubs under them, plus pyproject.toml and uv.lock, and nothing under engine/out/ or glyph_data/."""
    assert pg.checked_roots(ROOT) == sorted({"conftest.py", "engine", "test", "tools", "typings"})
    files = pg.closure_files(ROOT)
    assert files is not None
    assert {
        "conftest.py",
        "engine/tools/pyright_gate.py",
        "typings/uharfbuzz/__init__.pyi",
        "pyproject.toml",
        "uv.lock",
    } <= set(files)
    assert files == sorted(files)
    assert all(rel.endswith(pg.SOURCE_SUFFIXES) or rel in pg.CONFIG_PATHS for rel in files)
    assert not any(rel.startswith("engine/out/") or rel.startswith("glyph_data/") for rel in files)


def test_the_closure_follows_pyproject_and_git_rather_than_a_hand_list(tmp_path):
    """In a synthetic repo, the closure holds tracked and untracked sources under the configured roots, stubs under the stub path, and pyproject.toml and uv.lock. It leaves out ignored files and non-source files."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "typings").mkdir()
    (root / "lib").mkdir()
    (root / "pyproject.toml").write_text(
        '[tool.pyright]\ninclude = ["src"]\nextraPaths = ["lib"]\nstubPath = "typings"\n'
    )
    (root / "src" / "a.py").write_text("a = 1\n")
    (root / "src" / "b.txt").write_text("not a source\n")
    (root / "typings" / "x.pyi").write_text("x: int\n")
    (root / "lib" / "c.py").write_text("c = 3\n")
    (root / "elsewhere.py").write_text("unchecked = 0\n")
    (root / ".gitignore").write_text("src/e.py\n")
    (root / "src" / "e.py").write_text("ignored = 5\n")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    (root / "src" / "d.py").write_text("untracked = 4\n")
    assert pg.checked_roots(root) == ["lib", "src", "typings"]
    assert pg.closure_files(root) == [
        "lib/c.py",
        "pyproject.toml",
        "src/a.py",
        "src/d.py",
        "typings/x.pyi",
        "uv.lock",
    ]
    key = pg.closure_fingerprint(root)
    (root / "src" / "d.py").write_text("untracked = 44\n")
    assert pg.closure_fingerprint(root) != key


def test_an_unrequested_check_neither_spawns_nor_consults_the_record(monkeypatch):
    _spawn_stub(monkeypatch, None)
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, [])
    assert pg.begin({}, ROOT) is None
    assert pg.begin({pg.PYRIGHT_ENV: "0"}, ROOT) is None


def test_a_green_check_records_the_closure_it_was_spawned_over(monkeypatch, capsys):
    _fingerprints(monkeypatch, ["p-1", "p-1"])
    spawned = _spawn_stub(monkeypatch, 0)
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env={"PATH": "/bin"})
    assert check is not None
    assert spawned == [(pg.ARGV, {"PATH": "/bin"})]
    assert check.wait() == 0
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None
    assert record["fingerprint"] == "p-1"
    assert "pyright: green — closure fingerprint recorded in" in capsys.readouterr().out


def test_a_matching_record_answers_before_anything_spawns(monkeypatch, capsys):
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, ["p-1"])
    _spawn_stub(monkeypatch, None)
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT)
    assert check is not None
    assert check.process is None
    assert check.wait() == 0
    assert (
        "pyright: SKIPPED — its input closure is unchanged since its last green run"
        in capsys.readouterr().out
    )


def test_force_spawns_over_a_matching_record(monkeypatch):
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, ["p-1", "p-1"])
    spawned = _spawn_stub(monkeypatch, 0)
    check = pg.begin({pg.PYRIGHT_ENV: pg.FORCE}, ROOT)
    assert check is not None and check.wait() == 0
    assert len(spawned) == 1


def test_a_red_check_over_its_recorded_closure_deletes_the_record(monkeypatch, capsys):
    """A forced red run over the recorded closure contradicts the record, so the record is deleted. The caller fails the run on the exit code."""
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, ["p-1"])
    _spawn_stub(monkeypatch, 1)
    check = pg.begin({pg.PYRIGHT_ENV: pg.FORCE}, ROOT)
    assert check is not None and check.wait() == 1
    assert green_record.read_green_record(cycle_paths.PYRIGHT_GREEN) is None
    assert "pyright: FAILED (exit 1)" in capsys.readouterr().out


def test_an_abandoned_check_is_ended_and_evaluates_nothing(monkeypatch, capsys):
    """An interrupted run terminates and joins the process, keeps the green record despite the nonzero exit, and prints that the check was abandoned instead of failed."""
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, ["p-1"])
    spawned = _spawn_stub(monkeypatch, 130)
    check = pg.begin({pg.PYRIGHT_ENV: pg.FORCE}, ROOT)
    assert check is not None and isinstance(check.process, _Process)
    check.abandon()
    assert check.process.terminated
    assert len(spawned) == 1
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-1"
    out = capsys.readouterr().out
    assert "pyright: abandoned" in out and "FAILED" not in out
    pg.Check(process=None, before="p-1", root=ROOT).abandon()
    assert capsys.readouterr().out == ""


def test_a_closure_that_moved_during_the_check_records_nothing(monkeypatch, capsys):
    _fingerprints(monkeypatch, ["p-1", "p-2"])
    _spawn_stub(monkeypatch, 0)
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT)
    assert check is not None and check.wait() == 0
    assert green_record.read_green_record(cycle_paths.PYRIGHT_GREEN) is None
    assert "green not recorded" in capsys.readouterr().out


def test_without_git_the_check_runs_and_records_nothing(monkeypatch, capsys):
    green_record.record_green(cycle_paths.PYRIGHT_GREEN, "p-1")
    _fingerprints(monkeypatch, [None])
    spawned = _spawn_stub(monkeypatch, 0)
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT)
    assert check is not None and check.wait() == 0
    assert len(spawned) == 1
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-1"
    assert "not recorded" in capsys.readouterr().out


# The stub check: it appends a line to the file its first argument names, waits until the file its environment's RELEASE names exists, or the file its second argument names when RELEASE is unset, for at most 60 s, and exits with the code in its environment's CODE.
_HELD_CHECK = (
    "import os, sys, time\n"
    "with open(sys.argv[1], 'a') as runs:\n"
    "    runs.write('ran\\n')\n"
    "deadline = time.monotonic() + 60\n"
    "release = os.environ.get('RELEASE', sys.argv[2])\n"
    "while not os.path.exists(release) and time.monotonic() < deadline:\n"
    "    time.sleep(0.01)\n"
    "raise SystemExit(int(os.environ['CODE']))\n"
)


@pytest.fixture
def held_check(monkeypatch, tmp_path):
    """Make `ARGV` the stub check over files under tmp_path and the closure key whatever `key["now"]` holds when it is read. Returns the key, the file each run appends to, and the file whose creation lets every run without RELEASE in its environment exit."""
    runs = tmp_path / "runs"
    release = tmp_path / "release"
    monkeypatch.setattr(pg, "ARGV", [sys.executable, "-c", _HELD_CHECK, str(runs), str(release)])
    key = {"now": "p-1"}
    monkeypatch.setattr(pg, "closure_fingerprint", lambda root=ROOT: key["now"])
    return key, runs, release


def _code(code: int, release: Path | None = None) -> dict[str, str]:
    env = {**os.environ, "CODE": str(code)}
    if release is not None:
        env["RELEASE"] = str(release)
    return env


def _count(runs: Path) -> int:
    return len(runs.read_text().splitlines()) if runs.exists() else 0


def test_a_second_check_over_the_same_closure_waits_for_the_first_and_skips_on_its_green(held_check, capsys):
    """gate:make-test and gate:engine-contracts begin the check about together on a pass after a Python edit. The second finds the lock held, returns without blocking its caller, and once the first has recorded its green, skips on it: the stub runs once."""
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and second is not None
    assert "another run holds the type check's lock; waiting for it" in capsys.readouterr().out
    release.touch()
    assert first.wait() == 0
    assert "pyright: green — closure fingerprint recorded in" in capsys.readouterr().out
    assert second.wait() == 0
    assert second.process is None
    assert "pyright: SKIPPED" in capsys.readouterr().out
    assert _count(runs) == 1


def test_a_green_is_recorded_when_the_process_exits_not_when_the_caller_joins(held_check):
    """The engine suite joins its check only at session end, so the record is written as soon as the process exits, and the lock released, for the other gate's check to skip on."""
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and first._watcher is not None
    release.touch()
    first._watcher.join(timeout=60)
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-1"
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert second is not None and second.process is None and second._waiter is None
    assert first.wait() == 0
    assert _count(runs) == 1


def test_a_red_first_check_makes_the_second_run_its_own(held_check):
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(1))
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and second is not None
    release.touch()
    assert first.wait() == 1
    assert second.wait() == 0
    assert second.process is not None
    assert _count(runs) == 2


def test_a_closure_that_moved_during_the_first_check_makes_the_second_run_its_own(held_check, capsys):
    key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and second is not None
    key["now"] = "p-2"
    release.touch()
    assert first.wait() == 0
    assert "green not recorded" in capsys.readouterr().out
    assert second.wait() == 0
    assert _count(runs) == 2
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-2"


def test_a_check_abandoned_while_it_waits_for_the_lock_spawns_nothing(held_check, capsys):
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    second = pg.begin({pg.PYRIGHT_ENV: pg.FORCE}, ROOT, env=_code(0))
    assert first is not None and second is not None and second._waiter is not None
    second.abandon()
    release.touch()
    assert first.wait() == 0
    second._waiter.join(timeout=60)
    assert not second._waiter.is_alive()
    assert second.process is None
    assert _count(runs) == 1
    assert "pyright: abandoned" not in capsys.readouterr().out


def test_abandoning_a_check_the_waiter_spawned_kills_it_records_nothing_and_ends_the_waiter(
    held_check, monkeypatch, tmp_path, capsys
):
    """A check that waited for a red first check spawns its own process on its waiter thread. Abandoning it terminates that process, and `abandon` returns only once the waiter, which releases the lock, has ended: the waiter's release of the lock is slowed so that an `abandon` that did not join it would return first."""
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(1))
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0, tmp_path / "never"))
    assert first is not None and second is not None and second._waiter is not None
    release.touch()
    assert first.wait() == 1
    deadline = time.monotonic() + 60
    while _count(runs) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert second.process is not None

    def slow_close(fd: int) -> None:
        time.sleep(0.3)
        os.close(fd)

    monkeypatch.setattr(pg, "os", SimpleNamespace(**{**vars(os), "close": slow_close}))
    second.abandon()
    monkeypatch.setattr(pg, "os", os)
    assert not second._waiter.is_alive()
    assert second.process.returncode != 0
    assert "pyright: abandoned" in capsys.readouterr().out
    assert green_record.read_green_record(cycle_paths.PYRIGHT_GREEN) is None
    third = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert third is not None and third._waiter is None
    assert third.wait() == 0


def test_a_wait_interrupted_while_the_check_waits_for_the_lock_spawns_nothing_once_it_frees(
    held_check, monkeypatch
):
    """A Ctrl-C of a cycle pass reaches the run that waits for the other gate's check inside `wait`, and also kills that check, which frees the lock. The interrupted `wait` abandons its check, so its waiter spawns nothing once it takes the lock, and no check outlives the run."""
    _key, runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(1))
    second = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and second is not None and second._waiter is not None
    waiter = second._waiter
    join = waiter.join

    def interrupted_join(timeout: float | None = None) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(waiter, "join", interrupted_join)
    with pytest.raises(KeyboardInterrupt):
        second.wait()
    release.touch()
    assert first.wait() == 1
    join(timeout=60)
    assert not waiter.is_alive()
    assert second.process is None
    assert _count(runs) == 1


def test_abandoning_a_check_whose_green_was_recorded_reports_the_green_and_keeps_it(held_check, capsys):
    _key, _runs, release = held_check
    first = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert first is not None and first._watcher is not None
    release.touch()
    first._watcher.join(timeout=60)
    first.abandon()
    assert "pyright: green — closure fingerprint recorded in" in capsys.readouterr().out
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-1"


def test_a_lock_file_that_cannot_be_opened_leaves_the_check_to_run_without_it(
    held_check, monkeypatch, tmp_path, capsys
):
    _key, runs, release = held_check
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    monkeypatch.setattr(cycle_paths, "PYRIGHT_LOCK", blocker / "pyright.lock")
    release.touch()
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert check is not None and check.process is not None
    assert "deciding without the type check's lock" in capsys.readouterr().out
    assert check.wait() == 0
    record = green_record.read_green_record(cycle_paths.PYRIGHT_GREEN)
    assert record is not None and record["fingerprint"] == "p-1"
    assert _count(runs) == 1


def test_beginning_a_check_leaves_the_lock_file_unwritten(held_check):
    _key, _runs, release = held_check
    lock = cycle_paths.PYRIGHT_LOCK
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("x")
    before = lock.stat().st_mtime_ns
    release.touch()
    check = pg.begin({pg.PYRIGHT_ENV: "1"}, ROOT, env=_code(0))
    assert check is not None and check.wait() == 0
    assert lock.read_text() == "x" and lock.stat().st_mtime_ns == before


class _FakeCheck:
    """A stand-in check that counts its `wait` and `abandon` calls and returns the exit code it was built with from `wait`."""

    def __init__(self, returncode: int):
        self.returncode = returncode
        self.waits = 0
        self.abandons = 0

    def wait(self) -> int:
        self.waits += 1
        return self.returncode

    def abandon(self) -> None:
        self.abandons += 1


class _RootStubConfig:
    """The parts of a `Config` the root conftest's two hooks read: the argv paths, the invocation directory they resolve against, and `--dist`. It has `workerinput` only when `worker` is set."""

    def __init__(self, *args: str, dist: str = "load", worker: bool = False) -> None:
        self.args = list(args)
        self.invocation_params = SimpleNamespace(dir=ROOT)
        self._dist = dist
        if worker:
            self.workerinput: dict[str, object] = {"workerid": "gw0"}
            self.workeroutput: dict = {}

    def getoption(self, name: str, default: object = None) -> object:
        assert name == "dist", f"a hook asked for an option this stub does not carry: {name}"
        return self._dist


def _drive_sessionfinish(
    root: ModuleType,
    config: _RootStubConfig,
    inner: BaseException | None = None,
    exitstatus: int = pytest.ExitCode.OK,
):
    """Run the wrapper hook the way pluggy does: up to its yield, then resume it with the inner hooks' result or the exception an inner hook raised, and return what the wrapper returns. `exitstatus` is the session's, as pytest's `wrap_session` passes it."""
    session = SimpleNamespace(config=config, exitstatus=exitstatus)
    gen = root.pytest_sessionfinish(session=session, exitstatus=exitstatus)
    next(gen)
    try:
        if inner is None:
            gen.send(None)
        else:
            gen.throw(inner)
    except StopIteration as done:
        return done.value
    raise AssertionError("the wrapper yielded twice")


class TestWhenTheCheckIsJoined:
    """Drive the root conftest's `pytest_configure`, `pytest_sessionfinish` and `pytest_unconfigure` on the plugin object pytest loaded (the `root_hook` fixture in engine/test_cores.py says why it is not imported). `pyright_gate.begin` is stubbed to return a fake check, the conftest's `subprocess` is stubbed to record the font publish instead of running it, and `sweep_binary.ensure_built` and `sweep_binary.adopt_parent_build` to record the sweep binary's build and a worker's taking of it. `_deferred_pyright` and `_font_cache` are replaced with fresh containers so the test cannot change the state of the session running it."""

    @pytest.fixture
    def root(self, pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
        plugin = pytestconfig.pluginmanager.get_plugin(str(ROOT / "conftest.py"))
        assert isinstance(plugin, ModuleType), "pytest has not loaded the root conftest as a plugin"
        monkeypatch.setattr(plugin, "_deferred_pyright", [])
        monkeypatch.setattr(plugin, "_font_cache", {})
        return plugin

    @pytest.fixture
    def builds(self, root: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        spawned: list[list[str]] = []

        def fake_run(argv, cwd, check, env, **_capture):
            spawned.append(list(argv))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(root, "subprocess", SimpleNamespace(run=fake_run))
        monkeypatch.setattr(sweep_binary, "ensure_built", lambda: spawned.append(["blood", "build"]))
        monkeypatch.setattr(sweep_binary, "adopt_parent_build", lambda: spawned.append(["adopt"]))
        return spawned

    def _begin(self, monkeypatch: pytest.MonkeyPatch, check: _FakeCheck | None) -> None:
        monkeypatch.setattr(pg, "begin", lambda environ, root, env=None: check)

    def test_an_engine_only_run_parks_the_check_and_waits_on_nothing(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """In the pytest run that `make test-engine` spawns, no fonts are published, nothing waits on the check before the workers start, and the check is waited on once at session end."""
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        assert builds == []
        assert check.waits == 0
        assert root._deferred_pyright == [check]
        assert _drive_sessionfinish(root, _RootStubConfig("engine/")) is None
        assert check.waits == 1

    def test_a_deferred_red_fails_the_run(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """A red deferred check exits the session nonzero with no FAILED or ERROR line, which the gate wrappers treat as a hard failure."""
        self._begin(monkeypatch, _FakeCheck(1))
        root.pytest_configure(_RootStubConfig("engine/"))
        with pytest.raises(pytest.exit.Exception) as raised:
            _drive_sessionfinish(root, _RootStubConfig("engine/"))
        assert raised.value.returncode not in (None, 0)

    def test_a_deferred_green_leaves_the_session_alone_and_empties_the_parking_list(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        _drive_sessionfinish(root, _RootStubConfig("engine/"))
        assert root._deferred_pyright == []
        _drive_sessionfinish(root, _RootStubConfig("engine/"))
        assert check.waits == 1

    def test_a_run_that_does_not_ask_for_the_check_parks_nothing(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        self._begin(monkeypatch, None)
        root.pytest_configure(_RootStubConfig("engine/"))
        assert root._deferred_pyright == []
        assert _drive_sessionfinish(root, _RootStubConfig("engine/")) is None

    def test_a_run_that_publishes_the_fonts_still_fast_fails_before_the_workers_spawn(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """When the run publishes the fonts (`make test FORCE=1`), the check runs alongside the publish and the sweep binary's build, and a red check raises before any worker starts. Nothing is deferred to session end. The publish and the build are the two children the run spawns, and the publish never asks for the Senior's build."""
        check = _FakeCheck(1)
        self._begin(monkeypatch, check)
        with pytest.raises(pytest.UsageError):
            root.pytest_configure(_RootStubConfig("test/", "site/"))
        assert len(builds) == 2 and "engine.tools.build_fonts" in builds[0]
        assert "--build" not in builds[0]
        assert builds[1] == ["blood", "build"]
        assert check.waits == 1
        assert root._deferred_pyright == []
        assert root._font_cache == {"_published": True, "_sweep_built": True}
        node = SimpleNamespace(workerinput={})
        root.pytest_configure_node(node)
        assert node.workerinput == {root.SWEEP_BUILT_INPUT: True}

    def test_a_run_that_reaches_no_pin_page_publishes_but_builds_no_binary(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """A run whose targets hold no pin page (`pytest test/test_outlines.py`) publishes the fonts and never builds the sweep binary, so it starts no worker with the binary built; a run of `site/` or of one pin page builds it."""
        self._begin(monkeypatch, _FakeCheck(0))
        root.pytest_configure(_RootStubConfig("test/test_outlines.py"))
        assert len(builds) == 1 and "engine.tools.build_fonts" in builds[0]
        assert root._font_cache == {"_published": True}
        for targets in (("site/",), ("site/the-manual.html::12:x",), (".",)):
            assert root._collects_pin_pages(_RootStubConfig(*targets)), targets
        for targets in (("engine/",), ("test/",), ("site/print.typ",), ("engine/review/static/index.html",)):
            assert not root._collects_pin_pages(_RootStubConfig(*targets)), targets

    def test_only_the_pin_pages_are_collected_as_pins(
        self, root: ModuleType, builds: list[list[str]], tmp_path
    ):
        """The pin pages are the pin checker's (`pins_exec.PIN_PAGES`) under the repository; any other file named like one, the review app's `index.html` among them, is not collected as pins, so the engine suite's collection runs no binary and no strict scan of markup that is not a pin page."""
        assert root._pin_pages() == [ROOT / "site" / "index.html", ROOT / "site" / "the-manual.html"]
        other = tmp_path / "index.html"
        other.write_text("<div class=x></div>\n")
        for path in (ROOT / "engine" / "review" / "static" / "index.html", other):
            assert root.pytest_collect_file(parent=None, file_path=path) is None
        assert builds == []

    def test_a_stale_senior_fails_the_font_suite_with_the_build_commands_message_and_abandons_the_check(
        self, root: ModuleType, monkeypatch: pytest.MonkeyPatch
    ):
        """The font suite's session publishes the fonts it checks through `engine.tools.build_fonts`, which refuses a stale Senior and names the build command. The session then fails with that message before any worker starts, and abandons the check rather than waiting on it."""
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)
        refusal = "build_fonts: the build's Senior is not current: run_build has no green build on record. Build it with `uv run python -m engine.pipeline.run_build`"

        def fake_run(argv, cwd, check, env, **_capture):
            if "engine.tools.build_fonts" in argv:
                return SimpleNamespace(returncode=1, stdout="", stderr=refusal)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(root, "subprocess", SimpleNamespace(run=fake_run))
        monkeypatch.setattr(
            sweep_binary, "ensure_built", lambda: pytest.fail("the binary built after a refused publish")
        )
        with pytest.raises(pytest.UsageError, match="uv run python -m engine.pipeline.run_build"):
            root.pytest_configure(_RootStubConfig("test/", "site/"))
        assert (check.waits, check.abandons) == (0, 1)
        assert root._font_cache == {}
        node = SimpleNamespace(workerinput={})
        root.pytest_configure_node(node)
        assert node.workerinput == {}

    def test_a_publish_interrupted_by_ctrl_c_abandons_the_check_and_lets_the_interrupt_through(
        self, root: ModuleType, monkeypatch: pytest.MonkeyPatch
    ):
        """A Ctrl-C during the publish abandons the check rather than leaving it, so a check that waits for another run's lock spawns nothing once that lock is free."""
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)

        def interrupted_run(argv, cwd, check, env, **_capture):
            raise KeyboardInterrupt

        monkeypatch.setattr(root, "subprocess", SimpleNamespace(run=interrupted_run))
        with pytest.raises(KeyboardInterrupt):
            root.pytest_configure(_RootStubConfig("test/", "site/"))
        assert (check.waits, check.abandons) == (0, 1)

    def test_a_deferred_check_the_session_never_joined_is_abandoned_at_unconfigure(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """pytest runs `pytest_sessionfinish` only once session start has completed, but `pytest_unconfigure` on every exit once configure has begun. A Ctrl-C between the two, while xdist starts its workers, leaves the engine-only run's deferred check to unconfigure, which abandons it so a check waiting for another run's lock spawns nothing. After a session that joined the check, unconfigure does nothing."""
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        root.pytest_unconfigure(_RootStubConfig("engine/"))
        assert (check.waits, check.abandons) == (0, 1)
        assert root._deferred_pyright == []
        joined = _FakeCheck(0)
        self._begin(monkeypatch, joined)
        root.pytest_configure(_RootStubConfig("engine/"))
        _drive_sessionfinish(root, _RootStubConfig("engine/"))
        root.pytest_unconfigure(_RootStubConfig("engine/"))
        assert (joined.waits, joined.abandons) == (1, 0)

    def test_a_worker_begins_no_check_and_publishes_nothing(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """A worker leaves the check and the fonts to its controller, and takes the sweep binary the controller built rather than building one."""
        self._begin(monkeypatch, _FakeCheck(1))
        config = _RootStubConfig("engine/", worker=True)
        root.pytest_configure(config)
        assert builds == []
        assert root._deferred_pyright == []
        assert root._font_cache == {"_published": True}
        built = _RootStubConfig("test/", worker=True)
        built.workerinput[root.SWEEP_BUILT_INPUT] = True
        root.pytest_configure(built)
        assert builds == [["adopt"]]
        session = SimpleNamespace(config=config, exitstatus=pytest.ExitCode.OK)
        gen = root.pytest_sessionfinish(session=session, exitstatus=pytest.ExitCode.OK)
        next(gen)
        with pytest.raises(StopIteration):
            gen.send(None)

    def test_a_session_interrupted_by_ctrl_c_abandons_the_check_and_keeps_its_own_exit(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """On Ctrl-C, pytest's `wrap_session` catches the KeyboardInterrupt and calls the hook with exitstatus INTERRUPTED. The deferred check is abandoned and its exit code ignored, because the same SIGINT killed pyright, and treating that exit as a failure would clear a valid green record. The wrapper raises nothing, so the session keeps its INTERRUPTED status."""
        check = _FakeCheck(130)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        result = _drive_sessionfinish(
            root, _RootStubConfig("engine/"), exitstatus=pytest.ExitCode.INTERRUPTED
        )
        assert result is None
        assert (check.waits, check.abandons) == (0, 1)
        assert root._deferred_pyright == []

    def test_an_inner_impl_that_raises_still_reaps_the_check_without_evaluating_it(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """When an inner sessionfinish hook raises, the wrapper still abandons the deferred check so no pyright process is left running, and the exception propagates."""
        check = _FakeCheck(0)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        with pytest.raises(KeyboardInterrupt):
            _drive_sessionfinish(root, _RootStubConfig("engine/"), inner=KeyboardInterrupt())
        assert (check.waits, check.abandons) == (0, 1)
        assert root._deferred_pyright == []

    def test_a_deferred_red_still_fails_a_session_whose_tests_failed(
        self, root: ModuleType, builds: list[list[str]], monkeypatch: pytest.MonkeyPatch
    ):
        """Only INTERRUPTED abandons the check. A session that finished with test failures still waits on the check and fails on a red one."""
        check = _FakeCheck(1)
        self._begin(monkeypatch, check)
        root.pytest_configure(_RootStubConfig("engine/"))
        with pytest.raises(pytest.exit.Exception):
            _drive_sessionfinish(root, _RootStubConfig("engine/"), exitstatus=pytest.ExitCode.TESTS_FAILED)
        assert (check.waits, check.abandons) == (1, 0)

    def test_the_controller_half_is_the_outermost_sessionfinish_wrapper(self, root: ModuleType):
        """The TerminalReporter registers its own sessionfinish wrapper after the conftests. Without `tryfirst`, the conftest's wrapper would run inside the summary, so the wait for pyright would count toward the summary's time and the `pyright:` line would print above the summary. Pluggy stores the hookimpl options on the function, so the test reads them there."""
        opts = root.pytest_sessionfinish.pytest_impl
        assert opts["wrapper"] and opts["tryfirst"]


_GATE_LOCK = (
    "version = 1\n\n"
    '[[package]]\nname = "abbots-morton-spaceport"\nversion = "16.0.0"\nsource = { virtual = "." }\n\n'
    '[[package]]\nname = "pyright"\nversion = "1.1.411"\nsource = { registry = "https://pypi.org/simple" }\n'
)


def test_the_closure_reads_the_lock_by_its_dependency_pins_and_every_source_raw(tmp_path):
    """A version bump in the lock's project block leaves the key unchanged. A changed dependency pin, such as pyright's own, changes it. A `# pyright: ignore` comment in a source also changes it, because sources are hashed raw. The file list is the same in every case."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[tool.pyright]\ninclude = ["src"]\n')
    (root / "src" / "a.py").write_text("a = 1\n")
    (root / "uv.lock").write_text(_GATE_LOCK)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    files = pg.closure_files(root)
    key = pg.closure_fingerprint(root)
    (root / "uv.lock").write_text(_GATE_LOCK.replace('version = "16.0.0"', 'version = "16.1.0"'))
    assert pg.closure_files(root) == files
    assert pg.closure_fingerprint(root) == key
    (root / "uv.lock").write_text(_GATE_LOCK.replace('version = "1.1.411"', 'version = "1.1.414"'))
    assert pg.closure_fingerprint(root) != key
    (root / "uv.lock").write_text(_GATE_LOCK)
    (root / "src" / "a.py").write_text("a = 1  # pyright: ignore[reportUnknownRule]\n")
    assert pg.closure_fingerprint(root) != key


def test_the_check_reads_every_platforms_view_and_fails_when_one_view_does(monkeypatch, capsys, tmp_path):
    """Each platform in `PLATFORMS` gets a run of its own, named on pyright's `--pythonplatform`, and its output is printed whole under its view's line, in `PLATFORMS` order. One failing view fails the check with that view's exit code."""
    script = "import sys; print('read as', sys.argv[-1]); raise SystemExit(3 if sys.argv[-1] == sys.argv[1] else 0)"
    monkeypatch.setattr(pg, "PYRIGHT", [sys.executable, "-c", script, "Linux"])
    assert pg.check_platforms(tmp_path) == 3
    assert capsys.readouterr().out == (
        "pyright, the Darwin view:\nread as Darwin\npyright, the Linux view:\nread as Linux\n"
    )
    monkeypatch.setattr(pg, "PYRIGHT", [sys.executable, "-c", script, "neither"])
    assert pg.check_platforms(tmp_path) == 0
    assert pg.PLATFORMS == ("Darwin", "Linux")
