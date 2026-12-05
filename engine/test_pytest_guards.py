"""Tests for the refusals the root conftest raises before a session runs a test (`engine/tools/pytest_guards.py`): each refusal's text, and a real session in the checkout that stops on it or runs."""

import os
import subprocess
import sys
from pathlib import Path

from engine.tools import pytest_guards

REPO_ROOT = Path(__file__).resolve().parent.parent
QUICK_TEST = "engine/test_pytest_guards.py::test_the_checkouts_own_environment_is_accepted"
# Four test files whose modules import quickly, one more than a serial session may run.
FOUR_FILES = (
    "engine/test_pytest_guards.py",
    "engine/test_bare_python_hook.py",
    "engine/test_peak_rss.py",
    "engine/test_console.py",
)


def _session(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a pytest session in the checkout, which loads the root conftest as every session does, without the cache provider so the child writes nothing. The serial override is dropped from the inherited environment, so only a test that sets it gets it."""
    inherited = {key: value for key, value in os.environ.items() if key != pytest_guards.SERIAL_ENV}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=REPO_ROOT,
        env={**inherited, **(env or {})},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_the_checkouts_own_environment_is_accepted(tmp_path):
    root = tmp_path / "checkout"
    (root / ".venv").mkdir(parents=True)
    assert pytest_guards.foreign_environment(root, {}, str(root / ".venv"), []) is None


def test_another_interpreter_is_refused_with_the_command_to_run_instead(tmp_path):
    root = tmp_path / "checkout"
    (root / ".venv").mkdir(parents=True)
    refusal = pytest_guards.foreign_environment(
        root, {}, "/opt/homebrew/opt/python@3.15", ["/opt/homebrew/lib"]
    )
    assert refusal is not None
    assert "/opt/homebrew/opt/python@3.15" in refusal
    assert str((root / ".venv").resolve()) in refusal
    assert "`uv run pytest <targets> -n auto --dist worksteal`" in refusal
    assert "`make test`" in refusal


def test_a_symlinked_environment_is_the_same_environment(tmp_path):
    root = tmp_path / "checkout"
    real = tmp_path / "real-venv"
    real.mkdir()
    root.mkdir()
    (root / ".venv").symlink_to(real)
    assert pytest_guards.foreign_environment(root, {}, str(real), []) is None


def test_uv_project_environment_moves_the_environment_relative_to_the_checkout(tmp_path):
    root = tmp_path / "checkout"
    (root / "envs" / "py").mkdir(parents=True)
    environ = {"UV_PROJECT_ENVIRONMENT": "envs/py"}
    assert pytest_guards.project_environment(root, environ) == (root / "envs" / "py").resolve()
    assert pytest_guards.foreign_environment(root, environ, str(root / "envs" / "py"), []) is None
    assert pytest_guards.foreign_environment(root, environ, str(root / ".venv"), []) is not None
    absolute = tmp_path / "elsewhere"
    assert pytest_guards.project_environment(root, {"UV_PROJECT_ENVIRONMENT": str(absolute)}) == absolute


def test_an_overlay_that_carries_the_environments_packages_is_accepted(tmp_path):
    """`uv run --with` runs in an ephemeral environment whose `sys.path` names the project environment's site-packages."""
    root = tmp_path / "checkout"
    site = root / ".venv" / "lib" / "python3.15" / "site-packages"
    site.mkdir(parents=True)
    overlay = tmp_path / "overlay"
    assert pytest_guards.foreign_environment(root, {}, str(overlay), ["", str(site)]) is None


def test_a_session_in_another_environment_stops_before_collecting():
    """`UV_PROJECT_ENVIRONMENT` names an environment this interpreter is not, as a bare `pytest` from another installation would be, so the root conftest refuses the session with the remedy before the command line is parsed whole."""
    result = _session(QUICK_TEST, "-n", "0", env={"UV_PROJECT_ENVIRONMENT": "/nonexistent/environment"})
    assert result.returncode == 4, result.stdout + result.stderr
    assert "not from this checkout's uv environment (/nonexistent/environment)" in result.stderr
    assert "uv run pytest" in result.stderr


def test_a_session_without_the_xdist_plugin_runs_serially():
    """Both conftests define xdist hooks, which are optional, so `-p no:xdist` runs the session in one process instead of failing to register them."""
    result = _session(QUICK_TEST, "-p", "no:xdist")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_a_serial_session_over_a_few_files_runs():
    assert pytest_guards.serial_session(pytest_guards.SERIAL_FILE_LIMIT, {}) is None
    assert pytest_guards.serial_session(1, {}) is None


def test_a_serial_session_over_more_files_is_refused_with_the_pool_to_use_instead():
    refusal = pytest_guards.serial_session(pytest_guards.SERIAL_FILE_LIMIT + 1, {})
    assert refusal is not None
    assert f"{pytest_guards.SERIAL_FILE_LIMIT + 1} test files" in refusal
    assert "`uv run pytest <targets> -n auto --dist worksteal`" in refusal
    assert f"{pytest_guards.SERIAL_ENV}=1" in refusal
    assert "no:xdist" not in refusal


def test_the_override_allows_a_deliberate_serial_run_and_zero_does_not():
    files = pytest_guards.SERIAL_FILE_LIMIT + 5
    assert pytest_guards.serial_session(files, {pytest_guards.SERIAL_ENV: "1"}) is None
    assert pytest_guards.serial_session(files, {pytest_guards.SERIAL_ENV: "0"}) is not None


def test_a_session_without_the_plugin_hears_that_it_is_disabled():
    refusal = pytest_guards.serial_session(pytest_guards.SERIAL_FILE_LIMIT + 1, {}, xdist=False)
    assert refusal is not None
    assert refusal.startswith("pytest-xdist is disabled (`-p no:xdist`)")


def test_a_serial_session_over_four_files_stops_before_running_a_test():
    result = _session(*FOUR_FILES, "-n", "0")
    assert result.returncode == 4, result.stdout + result.stderr
    assert "this session would run 4 test files one at a time" in result.stderr
    assert " passed" not in result.stdout


def test_a_serial_session_counts_only_the_files_left_after_deselection():
    result = _session(*FOUR_FILES, "-n", "0", "-k", "test_the_checkouts_own_environment_is_accepted")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_a_collect_only_session_is_never_refused():
    result = _session(*FOUR_FILES, "-n", "0", "--collect-only")
    assert result.returncode == 0, result.stdout + result.stderr
