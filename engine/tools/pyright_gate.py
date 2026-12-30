"""Pyright's self-skip: the type check that a `make test` or `make test-engine` run requests starts only when a file pyright reads has changed since its last green run.

The check's input closure is every `.py` and `.pyi` file under the `include`, `extraPaths` and `stubPath` of `[tool.pyright]` in pyproject.toml, tracked or untracked but not ignored, plus pyproject.toml, which holds the checker's settings, and uv.lock, which pins the checker and the packages it resolves imports against. uv.lock is hashed by its dependency pins (`engine.tools.lock_digest`), because the project's own block names nothing pyright resolves. The sources are hashed raw, because a `# pyright: ignore` comment changes the result, and so is pyproject.toml, so a version bump, which rewrites it, reruns the check. Nothing else pyright reads can change through an edit in this repository. A rune, glyph or Markdown edit, or a verdict, leaves the closure unchanged, so the suite that such an edit re-runs has no type check ahead of it. The green record (`cycle_paths.PYRIGHT_GREEN`) is written only after a passing run whose closure still matches the one it checked, and a failing run whose closure matches the record deletes the record. A green is recorded when the process exits, and a check holds `cycle_paths.PYRIGHT_LOCK` from before it reads the record until it skips or its process exits, so a second run over the same tree waits for the first and skips on its green (`begin`). After a red or a moved closure the second run's own check starts only when the first's process exits. `AMS_RUN_PYRIGHT=1` requests the check subject to the skip, and `AMS_RUN_PYRIGHT=force`, which the make targets set for `FORCE=1`, runs it regardless. Without git there is no closure to key on, so the check runs and records nothing. The Claude Code hook at the end of each agent turn (`engine.tools.pyright_hook`) runs this check (`check_platforms`) over the same closure under the same lock and settles the same record through `conclude`, so a green from either one skips the other.

The check is one run of this module (`ARGV`, which `make typecheck` runs too), and it type-checks the tree once per platform the fleet builds on (`PLATFORMS`, `check_platforms`). Pyright decides a `sys.platform` test statically and leaves the branch another platform takes unchecked, so one platform's view never reads the other's code: the macOS view skips what only a Linux run reaches, and the Linux view skips the launchd launcher's and the kqueue timer's branches. pyproject.toml sets no `pythonPlatform`, so a bare `uv run pyright` checks the view of the machine it runs on.

The root conftest calls this module from `pytest_configure`, `pytest_sessionfinish` and `pytest_unconfigure`. In an xdist controller, `pytest_configure` begins the check before the workers spawn: it decides and starts the check there, or, when another run holds the lock, leaves a thread to decide once the lock is free. A run that publishes the fonts waits for the check there, beside the publish, so a type error fails the run before any test starts. An engine-only run, which is what `make test-engine` starts, publishes nothing and defers the check, and `pytest_sessionfinish` joins it. The check then runs beside the xdist pool, and a failure is reported as a nonzero exit after the suite, printed below the pytest summary. If the run was interrupted, that hook abandons the check (`Check.abandon`) instead of evaluating it, because the Ctrl-C that stopped the suite also stopped pyright; a green the check's process recorded before the interrupt stays recorded. A wait that is itself interrupted, in `pytest_configure` a publish or build that fails or is interrupted, and `pytest_unconfigure`, which pytest runs even when the session ends before `pytest_sessionfinish` can, each abandon the check too, so a check still waiting for another run's lock spawns nothing once that lock is free. Because the conftest imports this module, its repo imports are limited to the leaf modules `cycle_paths`, `green_record` and `lock_digest`. The conftest's static import closure is added to every engine test's closure, so importing the cycle driver here would add the whole pipeline to it (`engine.tools.cycle_paths` explains why that matters).
"""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.tools import cycle_paths
from engine.tools.green_record import (
    _digest_lines,
    _sha256_path,
    clear_contradicted_green,
    read_green_record,
    record_green,
)
from engine.tools.lock_digest import lock_digest

PYRIGHT_ENV = "AMS_RUN_PYRIGHT"
FORCE = "force"
ARGV = ["uv", "run", "python", "-m", "engine.tools.pyright_gate"]
PYRIGHT = ["uv", "run", "pyright"]
# The platforms whose view of the tree the check reads, by the names pyright's `--pythonplatform` takes: the ones the fleet builds on.
PLATFORMS = ("Darwin", "Linux")
CONFIG_PATHS = ("pyproject.toml", "uv.lock")
LOCK_PATH = "uv.lock"
SOURCE_SUFFIXES = (".py", ".pyi")


def checked_roots(root: Path) -> list[str]:
    """Return the paths `[tool.pyright]` in pyproject.toml has the checker read: `include`, `extraPaths` and `stubPath`."""
    with open(Path(root) / "pyproject.toml", "rb") as handle:
        config = tomllib.load(handle).get("tool", {}).get("pyright", {})
    roots = [*config.get("include", []), *config.get("extraPaths", [])]
    stub = config.get("stubPath")
    if isinstance(stub, str):
        roots.append(stub)
    return sorted(set(roots))


def closure_files(root: Path) -> list[str] | None:
    """Return every repo-relative file the check can read, sorted: the sources under the checked roots plus the two config files. Returns None when git is unavailable."""
    try:
        result = subprocess.run(
            [
                "git",
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                *checked_roots(root),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        return None
    sources = {entry for entry in result.stdout.split("\0") if entry and entry.endswith(SOURCE_SUFFIXES)}
    return sorted(sources | set(CONFIG_PATHS))


def closure_fingerprint(root: Path = ROOT) -> str | None:
    """Return a content key over the closure, read from the worktree so uncommitted edits count. A tracked file that has been deleted hashes as absent. Every file is hashed raw except the lock, which is hashed by its dependency pins. Returns None without git."""
    files = closure_files(root)
    if files is None:
        return None
    return _digest_lines([f"{rel}\t{_closure_digest(Path(root) / rel, rel)}" for rel in files])


def _closure_digest(path: Path, rel: str) -> str:
    if rel != LOCK_PATH:
        return _sha256_path(path)
    try:
        return lock_digest(path)
    except OSError:
        return "absent"


def requested(environ: Mapping[str, str]) -> bool:
    return environ.get(PYRIGHT_ENV) in ("1", FORCE)


@dataclass
class Check:
    """One requested check: the repo root, whether it was forced, the environment its process gets, the closure key it read when it decided to run or skip, and its process, which stays None when the green record skipped it or when it was abandoned while it waited for the lock. A check that found the lock held decides on a thread of its own (`_waiter`), which also waits for the process it spawns; a check that took the lock at once and spawned is waited for on `_watcher`. Whichever thread waits for the process records a green as soon as the process exits and then releases the lock, if the check holds one. A check that could not open or lock the lock file decides without it and is waited for on `_watcher`."""

    root: Path
    force: bool = False
    env: Mapping[str, str] | None = None
    before: str | None = None
    process: subprocess.Popen | None = None
    _skip: str | None = None
    _returncode: int | None = None
    _concluded: str | None = None
    _error: BaseException | None = None
    _abandoned: bool = False
    _guard: threading.Lock = field(default_factory=threading.Lock)
    _waiter: threading.Thread | None = None
    _watcher: threading.Thread | None = None

    def wait(self) -> int:
        """Wait for the check, clear the green record after a failure over the recorded closure, print the outcome, and return the exit code. Returns zero for a check the green record skipped. A green is recorded when the process exits, which can be before this is called. A wait that a Ctrl-C or another exception interrupts abandons the check (`abandon`) before the exception propagates, so a check still waiting for the lock spawns nothing after the interrupt."""
        try:
            for thread in (self._waiter, self._watcher):
                if thread is not None:
                    thread.join()
        except BaseException:
            self.abandon()
            raise
        if self._error is not None:
            raise self._error
        if self._skip is not None:
            print(self._skip, flush=True)
        if self.process is None:
            return 0
        returncode = self._returncode
        assert returncode is not None
        line = self._concluded if returncode == 0 else conclude(self.root, self.before, returncode)
        print(line, flush=True)
        return returncode

    def abandon(self) -> None:
        """Terminate and reap a check the run stopped waiting for, without evaluating it or touching the green record. A Ctrl-C reaches pyright as well as the suite, and a check killed that way has not failed. A check still waiting for the lock spawns nothing: its waiter checks the abandon under the same guard before it decides, so this returns without joining a waiter that has not spawned. A green its process recorded before the run stopped is reported as recorded."""
        with self._guard:
            self._abandoned = True
            process = self.process
            concluded = self._concluded
        if process is None:
            return
        if concluded is None:
            process.terminate()
            process.wait()
        for thread in (self._waiter, self._watcher):
            if thread is not None:
                thread.join()
        print(
            concluded or "pyright: abandoned — the run was interrupted, so nothing was evaluated or recorded",
            flush=True,
        )

    def _decide(self) -> str | None:
        """Read the closure and the green record, and spawn the check when it is forced or when the record does not cover the closure. Returns the skip line when it skips. It runs with the lock held, unless the lock file could not be opened or locked (`_take_lock`)."""
        self.before = closure_fingerprint(self.root)
        recorded = read_green_record(cycle_paths.PYRIGHT_GREEN)
        if (
            not self.force
            and self.before is not None
            and recorded is not None
            and self.before == recorded["fingerprint"]
        ):
            return (
                f"pyright: SKIPPED — its input closure is unchanged since its last green run ({recorded.get('finished_at')}). "
                f"FORCE=1 on the make target runs it anyway."
            )
        self.process = subprocess.Popen(
            ARGV, cwd=self.root, env=dict(self.env) if self.env is not None else None
        )
        return None

    def _watch(self, lock: int | None) -> None:
        """Wait for the spawned process, record a green over an unchanged closure as soon as it exits, and release the lock, if the check holds one. A failure is left for `wait` to evaluate, so that a check a Ctrl-C killed, which the caller abandons, clears no record."""
        try:
            assert self.process is not None
            returncode = self.process.wait()
            with self._guard:
                if self._abandoned:
                    return
                self._returncode = returncode
                if returncode == 0:
                    self._concluded = conclude(self.root, self.before, returncode)
        except BaseException as error:
            self._error = error
        finally:
            if lock is not None:
                os.close(lock)

    def _wait_turn(self, lock: int) -> None:
        """Wait for the lock another run holds, then decide as `begin` does: skip on the green record the other check left, or spawn and watch a check of its own."""
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self._guard:
                if self._abandoned:
                    os.close(lock)
                    return
                self._skip = self._decide()
        except BaseException as error:
            self._error = error
            os.close(lock)
            return
        if self._skip is not None:
            os.close(lock)
            return
        self._watch(lock)


def begin(
    environ: Mapping[str, str], root: Path = ROOT, env: Mapping[str, str] | None = None
) -> Check | None:
    """Start the check when the environment requests one, unless its green record already covers this closure. Returns None when no check was requested. A skip decided here is printed here, so the caller sees why no pyright output follows.

    The check holds an exclusive `flock` on `cycle_paths.PYRIGHT_LOCK` from before it reads the record until it skips or its process exits, so when two runs over one tree begin it together, as gate:make-test and gate:engine-contracts do in one cycle pass, a green check runs once. The Claude Code hook holds the same lock around its own check (`pyright_hook.check_tree`). A run that finds the lock held prints that it waits and returns at once; a thread waits for the lock and then reads the closure and the record, so a green the other check recorded for this closure skips this one unless it is forced, and a red, a moved closure or no record runs a check of its own once the other check's process has exited. `wait` prints that skip. A lock file that cannot be opened or locked, as under a sandbox that refuses the path, leaves the check to decide without the lock, and it says so.
    """
    if not requested(environ):
        return None
    check = Check(root=root, force=environ.get(PYRIGHT_ENV) == FORCE, env=env)
    lock, held = _take_lock()
    if held:
        assert lock is not None
        print(
            "pyright: another run holds the type check's lock; waiting for it before deciding",
            flush=True,
        )
        check._waiter = threading.Thread(target=check._wait_turn, args=(lock,), daemon=True)
        check._waiter.start()
        return check
    try:
        skip = check._decide()
    except BaseException:
        if lock is not None:
            os.close(lock)
        raise
    if skip is not None:
        if lock is not None:
            os.close(lock)
        print(skip, flush=True)
        return check
    check._watcher = threading.Thread(target=check._watch, args=(lock,), daemon=True)
    check._watcher.start()
    return check


def _take_lock() -> tuple[int | None, bool]:
    """Open `cycle_paths.PYRIGHT_LOCK` without truncating it and try its exclusive `flock` without blocking. Returns the descriptor and whether another run holds the lock; the descriptor holds the lock when the second item is false. Returns (None, False) when the file cannot be opened or locked, after printing that the check decides without it."""
    path = cycle_paths.PYRIGHT_LOCK
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as error:
        _print_unlocked(path, error)
        return None, False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return fd, True
    except OSError as error:
        os.close(fd)
        _print_unlocked(path, error)
        return None, False
    return fd, False


def _print_unlocked(path: Path, error: OSError) -> None:
    print(
        f"pyright: deciding without the type check's lock, because {path} cannot be opened or locked ({error}), so another run over this tree may check it at the same time",
        flush=True,
    )


def conclude(root: Path, before: str | None, returncode: int) -> str:
    """Update the green record for a finished check and return the line that reports it. A passing check whose closure is unchanged is recorded, and a failing check over the recorded closure deletes the record."""
    record = cycle_paths.PYRIGHT_GREEN
    if returncode != 0:
        clear_contradicted_green(record, before)
        return f"pyright: FAILED (exit {returncode})"
    if before is None:
        return "pyright: green (closure fingerprint unavailable without git — not recorded)"
    if closure_fingerprint(root) != before:
        return "pyright: green, but its input closure changed while it ran — green not recorded"
    record_green(record, before)
    where = record.relative_to(root) if record.is_relative_to(root) else record
    return f"pyright: green — closure fingerprint recorded in {where}"


def check_platforms(root: Path = ROOT) -> int:
    """Type-check the tree under each platform in `PLATFORMS` and return 0 when every view passed, or the first failing view's exit code. The views run at once, each a `uv run pyright --pythonplatform <platform>`, and each one's output is printed whole under a line naming its view, in `PLATFORMS` order. A SIGTERM, which `Check.abandon` sends, ends the views before this process exits; off the main thread, where no handler can be installed, it ends only this process."""

    def stop(_signum: int, _frame: object) -> None:
        raise SystemExit(128 + signal.SIGTERM)

    main_thread = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGTERM, stop) if main_thread else None
    views: list[tuple[str, subprocess.Popen[str]]] = []
    status = 0
    try:
        for platform in PLATFORMS:
            views.append(
                (
                    platform,
                    subprocess.Popen(
                        [*PYRIGHT, "--pythonplatform", platform],
                        cwd=root,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                    ),
                )
            )
        for platform, view in views:
            output, _ = view.communicate()
            print(f"pyright, the {platform} view:\n{output}", end="", flush=True)
            status = status or view.returncode
    finally:
        for _platform, view in views:
            if view.poll() is None:
                view.terminate()
                view.wait()
        if main_thread:
            signal.signal(signal.SIGTERM, signal.SIG_DFL if previous is None else previous)
    return status


if __name__ == "__main__":
    raise SystemExit(check_platforms())
