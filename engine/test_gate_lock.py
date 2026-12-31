"""Tests for the machine's gate lock (`artifact_cycle.gate_lock`), which `make test`, `make test-engine` and a cycle pass hold so one gate runs at a time on the machine: where it lives, what its holder records, that a second gate waits and names the holder, that a gate under its holder runs without deadlocking, and that each wrapper decides its skip again after waiting. engine/conftest.py's autouse fixture points the lock under tmp_path and clears its holder variable."""

import contextlib
import importlib.util
import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools import artifact_cycle as ac
from engine.tools import contracts_closure, cycle_paths, green_record, make_test_key
from engine.tools import engine_gate as rg
from engine.tools import make_test_gate as mtg

REPO_ROOT = Path(__file__).resolve().parent.parent
HOLDER_ENV = cycle_paths.GATE_LOCK_HOLDER_ENV


def _held_elsewhere() -> bool:
    """Whether another open of the lock file finds it held, as another gate's would."""
    try:
        with ac.store_lock.hold_flock(cycle_paths.GATE_LOCK, blocking=False):
            return False
    except ac.store_lock.LockBusy:
        return True


@contextlib.contextmanager
def _waited_while(on_wait=lambda: None):
    """Stand in for `gate_lock` as a gate that waited: `on_wait` is what the gate it waited for did meanwhile."""
    on_wait()
    yield True


def test_the_lock_is_one_file_per_user_outside_every_checkout():
    """The autouse fixture redirects the constant, so a fresh copy of the module reads the value every gate uses."""
    spec = importlib.util.spec_from_file_location(
        "fresh_cycle_paths", REPO_ROOT / "engine" / "tools" / "cycle_paths.py"
    )
    assert spec is not None and spec.loader is not None
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert not fresh.GATE_LOCK.is_relative_to(REPO_ROOT)
    assert fresh.GATE_LOCK.parent == Path("/tmp")
    assert str(os.getuid()) in fresh.GATE_LOCK.name


def test_a_gate_records_itself_and_names_itself_to_its_children():
    with ac.gate_lock("make test") as waited:
        assert waited is False
        assert _held_elsewhere()
        assert cycle_paths.GATE_LOCK.read_text() == f"{os.getpid()}\nmake test in {ac.ROOT}\n"
        assert os.environ[HOLDER_ENV] == str(os.getpid())
    assert not _held_elsewhere()
    assert HOLDER_ENV not in os.environ


def test_a_second_gate_waits_and_names_the_holder(monkeypatch, capsys):
    waiting = threading.Event()
    entered: list[bool] = []
    real_print = print

    def spy(*args, **kwargs):
        real_print(*args, **kwargs)
        if args and "waiting for" in str(args[0]):
            waiting.set()

    monkeypatch.setattr("builtins.print", spy)

    def second() -> None:
        with ac.gate_lock("make test") as waited:
            entered.append(waited)

    with ac.store_lock.hold_flock(cycle_paths.GATE_LOCK) as fd:
        os.pwrite(fd, b"4242\nmake test-engine in /elsewhere/checkout\n", 0)
        thread = threading.Thread(target=second)
        thread.start()
        assert waiting.wait(10)
        assert entered == []
    thread.join(10)
    assert entered == [True]
    assert (
        "make test: waiting for pid 4242 (make test-engine in /elsewhere/checkout) to finish"
        in capsys.readouterr().out
    )


def test_a_gate_under_its_holder_runs_without_taking_the_lock_again():
    with ac.gate_lock("the artifact cycle"):
        with ac.gate_lock("make test") as waited:
            assert waited is False
        assert _held_elsewhere()
        assert os.environ[HOLDER_ENV] == str(os.getpid())


def test_a_child_gate_runs_under_its_parents_lock():
    """The cycle's gate:make-test runs `make test` as a child while the cycle holds the lock; the child inherits the holder variable and must not wait on its own parent."""
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from engine.tools import artifact_cycle as ac, cycle_paths\n"
        "cycle_paths.GATE_LOCK = Path(sys.argv[1])\n"
        "with ac.gate_lock('make test') as waited:\n"
        "    print('entered', waited)\n"
    )
    with ac.gate_lock("the artifact cycle"):
        result = subprocess.run(
            [sys.executable, "-c", script, str(cycle_paths.GATE_LOCK)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "entered False"


def test_a_stale_holder_variable_does_not_skip_the_lock(monkeypatch):
    monkeypatch.setenv(HOLDER_ENV, "4242")
    with ac.gate_lock("make test"):
        assert _held_elsewhere()
        assert os.environ[HOLDER_ENV] == str(os.getpid())
    assert os.environ[HOLDER_ENV] == "4242"


def test_a_lock_that_cannot_be_opened_leaves_the_gate_to_run_without_it(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "a-file"
    blocker.write_text("")
    monkeypatch.setattr(cycle_paths, "GATE_LOCK", blocker / "gate.lock")
    with ac.gate_lock("make test") as waited:
        assert waited is False
    assert "make test: running without the machine's gate lock" in capsys.readouterr().out


def test_make_test_runs_its_suite_under_the_lock(monkeypatch):
    monkeypatch.setattr(mtg, "make_test_closure_fingerprint", lambda root: "fp-1")
    held: list[bool] = []

    def run(argv, cwd, env=None):
        held.append(_held_elsewhere() and env is not None and env[HOLDER_ENV] == str(os.getpid()))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(mtg.subprocess, "run", run)
    assert mtg.main([]) == 0
    assert held == [True]
    assert not _held_elsewhere()


def test_make_test_skips_after_waiting_when_the_gate_it_waited_for_recorded_its_green(monkeypatch, capsys):
    monkeypatch.setattr(mtg, "make_test_closure_fingerprint", lambda root: "fp-1")
    monkeypatch.setattr(
        mtg, "gate_lock", lambda gate: _waited_while(lambda: make_test_key.record_make_test_green("fp-1"))
    )
    monkeypatch.setattr(mtg.subprocess, "run", lambda *args, **kwargs: pytest.fail("the suite ran"))
    assert mtg.main([]) == 0
    assert "make test: SKIPPED" in capsys.readouterr().out


def test_a_skipping_make_test_takes_no_lock(monkeypatch):
    make_test_key.record_make_test_green("fp-1")
    monkeypatch.setattr(mtg, "make_test_closure_fingerprint", lambda root: "fp-1")
    monkeypatch.setattr(mtg, "gate_lock", lambda gate: pytest.fail("a skip took the lock"))
    assert mtg.main([]) == 0


def test_make_test_engine_runs_its_suite_under_the_lock(monkeypatch):
    monkeypatch.setattr(contracts_closure, "contracts_closure", lambda root: ("c-1", {"key": "c-1"}))
    held: list[bool] = []

    def run_suite(argv, env):
        held.append(_held_elsewhere() and env[HOLDER_ENV] == str(os.getpid()))
        return 0, ""

    monkeypatch.setattr(rg, "_run_suite", run_suite)
    assert rg.main([]) == 0
    assert held == [True]


def test_make_test_engine_skips_after_waiting_when_the_gate_it_waited_for_recorded_its_green(
    monkeypatch, capsys
):
    monkeypatch.setattr(contracts_closure, "contracts_closure", lambda root: ("c-1", {"key": "c-1"}))
    monkeypatch.setattr(
        rg,
        "gate_lock",
        lambda gate: _waited_while(
            lambda: green_record.record_green(cycle_paths.ENGINE_CONTRACTS_GREEN, "c-1")
        ),
    )
    monkeypatch.setattr(rg, "_run_suite", lambda argv, env: pytest.fail("the suite ran"))
    assert rg.main([]) == 0
    assert "contracts lane SKIPPED" in capsys.readouterr().out


def test_a_live_cycle_pass_holds_the_lock_and_a_dry_run_does_not(monkeypatch):
    held: list[bool] = []
    monkeypatch.setattr(ac, "_run_pass", lambda args, recover=True: held.append(_held_elsewhere()) or 0)
    assert ac.main([]) == 0
    assert ac.main(["--dry-run"]) == 0
    assert held == [True, False]
