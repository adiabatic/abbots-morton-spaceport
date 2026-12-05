"""The refusals the root conftest raises before a pytest session collects anything. Each returns the usage error's text, or None when the session may go on, and the conftest raises it as `pytest.UsageError`.

This module imports nothing from the repo, because every pytest session loads the root conftest and both conftests' import closures stay leaves (`TestTheConftestsStayLeaves` in engine/test_contracts_closure.py).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path


def project_environment(root: Path, environ: Mapping[str, str]) -> Path:
    """Return the environment `uv run` runs this checkout's commands in: `UV_PROJECT_ENVIRONMENT` when it is set, resolved against the checkout as uv resolves a relative one, and the checkout's `.venv` otherwise."""
    stated = environ.get("UV_PROJECT_ENVIRONMENT")
    return (root / stated if stated else root / ".venv").resolve()


def foreign_environment(
    root: Path, environ: Mapping[str, str], prefix: str, path: Iterable[str]
) -> str | None:
    """Refuse a session whose interpreter is not this checkout's uv environment: a bare `pytest` or a `python -m pytest` from another interpreter, which runs against other package versions or none. `prefix` and `path` are the session's `sys.prefix` and `sys.path`. `uv run --with` runs in an overlay whose `sys.path` carries the project environment's packages, so a path entry inside that environment is accepted too."""
    environment = project_environment(root, environ)
    if Path(prefix).resolve() == environment:
        return None
    if any(entry and Path(entry).resolve().is_relative_to(environment) for entry in path):
        return None
    return (
        f"pytest is running from {prefix}, not from this checkout's uv environment ({environment}). "
        "Run it as `uv run pytest <targets> -n auto --dist worksteal`, or run `make test` or `make test-engine`. "
        "If `uv run pytest` itself stopped here, the environment's scripts name another checkout's interpreter: `uv sync --reinstall` rewrites them."
    )
