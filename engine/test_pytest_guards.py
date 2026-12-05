"""Tests for the refusals the root conftest raises before a session collects (`engine/tools/pytest_guards.py`): each refusal's text, and a real session in the checkout that stops on it."""

import os
import subprocess
import sys
from pathlib import Path

from engine.tools import pytest_guards

REPO_ROOT = Path(__file__).resolve().parent.parent
QUICK_TEST = "engine/test_pytest_guards.py::test_the_checkouts_own_environment_is_accepted"


def _session(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a pytest session in the checkout, which loads the root conftest as every session does, without the cache provider so the child writes nothing."""
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=REPO_ROOT,
        env={**os.environ, **(env or {})},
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
