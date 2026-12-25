"""Run the snapshot side's subcommands of the sweep binary for `engine/review/snapshot.py` and `engine/review/accept_sweep.py`: `ams-sweep snapshot-take`, `snapshot-load` and `snapshot-install` (`engine/sweep-blood/snapshot.blood`) for `snapshot.take`, `load` and `install`, and `ams-sweep accept-sweep` (`engine/sweep-blood/accept_sweep.blood`) for `accept_sweep.ensure`. Each of the two files holds the reader of its request and the writer of its answer; `run` runs one process of the binary over a request, `answer` reads its answer strictly, and the callers in those two modules write the request and turn the answer into what they return.

A process that writes, a take, an install or a sweep, gets the read end of a pipe as its lifeline (`--lifeline`), whose write end this process holds until the binary is reaped and passes to no other child, so however this process ends, by any signal, SIGKILL among them, the kernel closes it and the binary stops: a take or an install leaves the home as it was or with the snapshot wholly installed, and a sweep writes no record. The binary takes SIGINT, SIGTERM and SIGHUP as its lifeline closing too, so a terminal's Ctrl-C, which reaches it beside this process, or a closed terminal window stops it the same way. An exception that ends this process's wait, a `KeyboardInterrupt` among them, closes the lifeline first and gives the binary `STOP_GRACE_SECONDS` to clean up and exit before it is killed, since SIGKILL is the one signal that leaves a take's staging directory behind (a later take removes it); a binary that says it was stopped after its commit and finishes what follows it (`FINISHING_PREFIX`, the accept's pointer and store after its take) is waited for up to `FINISH_WAIT_SECONDS` instead, and this process says so on the terminal. The binary's refusal, an exit of 1, raises `Refused` with its message, which the caller raises as its own error (`snapshot.SnapshotError`, `accept_sweep.SweepError`). An answer of another form, a usage error and any other failure of the binary raise `SnapshotAnswerError`, a `sweep_binary.SweepRunError`; a binary that does not build raises `sweep_binary.SweepBuildError`.

A caller that must build nothing passes `build=False`: the binary must then be the one its sources build (`sweep_binary.require_current`, read holding the relink lock shared, so a build in another process is never caught between replacing the binary and stamping it), and a build that holds its relink lock is waited for only `sweep_binary.BUSY_WAIT_SECONDS`. `code_moved` says whether the Python this process loaded has changed on disk since, which a long-lived process that meets an answer it does not read names as the reason to restart.

`write_spec` writes the spec's dump a take and a sweep read: the caller's spec, or this checkout's store as the loader dumps it (`spec_load.default_dump`), or another checkout's, loaded with its warnings suppressed. A store that does not load raises `Refused` with the loader's message on one line.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import kernel_io, spec_exec, spec_load
from engine.review.enrich import load_spec
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The `format` values of `snapshot.blood`'s and `accept_sweep.blood`'s requests and answers.
TAKE_REQUEST_FORMAT = "ams-snapshot-take-request/1"
TAKE_ANSWER_FORMAT = "ams-snapshot-take/1"
LOAD_ANSWER_FORMAT = "ams-snapshot-load/1"
INSTALL_ANSWER_FORMAT = "ams-snapshot-install/1"
SWEEP_REQUEST_FORMAT = "ams-accept-sweep-request/1"
SWEEP_ANSWER_FORMAT = "ams-accept-sweep/1"
ERROR_PREFIX = "ams-sweep: "
# How long a binary whose lifeline this process closed is given to clean up and exit before it is killed.
STOP_GRACE_SECONDS = 5.0
# What a binary that was stopped after its commit and finishes the writes that follow it says first on stderr (`FINISHING` in `engine/sweep-blood/lifeline.blood`), and how long it is then waited for: an accept's pointer and store after its take's install, whose prune of old snapshot directories can outlast `STOP_GRACE_SECONDS`.
FINISHING_PREFIX = "finishing: "
FINISH_WAIT_SECONDS = 600.0


def _protocol_digest() -> str:
    """The digest of the Python that writes the binary's requests and reads its answers in a long-lived process, this module, `engine/review/snapshot.py` and the readiness check's `engine/review/status.py`, as they stand on disk."""
    digest = hashlib.sha256()
    for path in (
        Path(__file__),
        Path(__file__).with_name("snapshot.py"),
        Path(__file__).with_name("status.py"),
    ):
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"-")
    return digest.hexdigest()


_LOADED = _protocol_digest()


def code_moved() -> bool:
    """Whether the Python that writes the binary's requests and reads its answers has changed on disk since this process loaded it, so the binary on disk may answer in a form this process does not read or refuse the request this process writes."""
    return _protocol_digest() != _LOADED


class SnapshotAnswerError(sweep_binary.SweepRunError):
    """A subcommand answered something other than what its module doc specifies, or failed other than by exiting 1."""


class Refused(Exception):
    """The binary exited 1 with this message, or the spec a request needs does not load."""


@dataclass(frozen=True)
class Ran:
    """What one process of the binary wrote: its stdout, and the lines it wrote to stderr."""

    stdout: bytes
    lines: tuple[str, ...]


def run(
    arguments: Sequence[str],
    stdin: bytes | None,
    *,
    lifeline: bool,
    say: Callable[[str], None] | None = None,
    build: bool = True,
) -> Ran:
    """Run one process of the binary over `arguments`, `stdin` on its standard input, with a lifeline when `lifeline` is set (the module docstring says what it does), and return its stdout and the lines it wrote to stderr. The binary is built first unless `build` is unset, when it must be current already and a build holding its lock is waited for only briefly (the module docstring). Each stderr line that is not the binary's error (`ERROR_PREFIX`) goes to `say` as it arrives when `say` is given. Raises `Refused` with the binary's message for an exit of 1, and `SnapshotAnswerError` for any other failure."""
    if build:
        sweep_binary.ensure_built()
    else:
        with sweep_binary.spawn_held(sweep_binary.BUSY_WAIT_SECONDS):
            sweep_binary.require_current()
    read_end, held = os.pipe() if lifeline else (None, None)
    arguments = [*arguments, *([f"--lifeline=/dev/fd/{read_end}"] if lifeline else [])]
    try:
        process = sweep_binary.spawn(
            arguments,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            pass_fds=(read_end,) if read_end is not None else (),
            lock_timeout=None if build else sweep_binary.BUSY_WAIT_SECONDS,
        )
    except BaseException:
        if held is not None:
            os.close(held)
        raise
    finally:
        if read_end is not None:
            os.close(read_end)
    assert process.stdout is not None and process.stderr is not None
    stdout_pipe, stderr_pipe = process.stdout, process.stderr
    taken: list[bytes] = []
    reader = threading.Thread(target=lambda: taken.append(stdout_pipe.read()), daemon=True)
    lines: list[str] = []
    try:
        with stdout_pipe, stderr_pipe:
            try:
                reader.start()
                if stdin is not None:
                    assert process.stdin is not None
                    try:
                        process.stdin.write(stdin)
                        process.stdin.close()
                    except BrokenPipeError:
                        pass
                for raw in stderr_pipe:
                    line = raw.decode(errors="replace").rstrip("\n")
                    lines.append(line)
                    if say is not None and not line.startswith(ERROR_PREFIX):
                        say(line)
                reader.join()
                returncode = process.wait()
            except BaseException:
                if held is not None:
                    os.close(held)
                    held = None
                    _wait_after_stop(process, stderr_pipe, lines)
                if process.poll() is None:
                    process.kill()
                    process.wait()
                raise
    finally:
        if held is not None:
            os.close(held)
    errors = [line for line in lines if line.startswith(ERROR_PREFIX)]
    if returncode == 1:
        raise Refused("\n".join(line.removeprefix(ERROR_PREFIX) for line in errors) or "refused")
    if returncode != 0:
        raise SnapshotAnswerError(
            f"the sweep binary exited {returncode} on {arguments[0]}: {chr(10).join(lines)}"
        )
    if errors:
        raise SnapshotAnswerError(
            f"the sweep binary wrote an error on a clean {arguments[0]} exit: {chr(10).join(errors)}"
        )
    return Ran(taken[0] if taken else b"", tuple(lines))


def _wait_after_stop(process: subprocess.Popen, stderr_pipe, lines: list[str]) -> None:
    """Wait for a binary whose lifeline this process has closed: `STOP_GRACE_SECONDS`, or, once it says it is finishing what follows its commit (`FINISHING_PREFIX`), `FINISH_WAIT_SECONDS`, saying so on this terminal. Its stderr is read on meanwhile, on a thread of its own, into `lines`. A second interrupt during the wait ends it, and the caller then kills the binary."""
    drained: list[str] = []

    def drain() -> None:
        for raw in stderr_pipe:
            drained.append(raw.decode(errors="replace").rstrip("\n"))

    drainer = threading.Thread(target=drain, daemon=True)
    drainer.start()
    deadline = time.monotonic() + STOP_GRACE_SECONDS
    announced = False
    while process.poll() is None:
        finishing = next((text for text in (*lines, *drained) if text.startswith(FINISHING_PREFIX)), None)
        if finishing is not None and not announced:
            announced = True
            deadline = time.monotonic() + FINISH_WAIT_SECONDS
            print(
                f"waiting for the sweep binary, which was stopped after its commit and finishes first: {finishing}",
                file=sys.stderr,
                flush=True,
            )
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if process.poll() is not None:
        drainer.join(timeout=1.0)
        lines.extend(drained)


def line(stdout: bytes, command: str) -> object:
    """The one JSON line `command` answered. Raises `SnapshotAnswerError` for anything else."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise SnapshotAnswerError(f"{command} answered other than one line")
    try:
        return json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SnapshotAnswerError(f"{command}'s answer is not JSON: {error}") from None


def answer(stdout: bytes, command: str, keys: frozenset[str], format_: str) -> dict:
    """The one JSON line `command` answered (`line`), an object with exactly `keys` and the format `format_`. Raises `SnapshotAnswerError` for anything else."""
    found = line(stdout, command)
    if not isinstance(found, dict) or found.keys() != keys or found.get("format") != format_:
        raise SnapshotAnswerError(f"{command} answered {str(found)[:300]}")
    return found


def write_spec(spec, repo_root: Path, path: Path) -> Path:
    """Write the spec's dump at `path` and return `path`, as the module docstring says. Raises `Refused` for a store that does not load."""
    try:
        if spec is not None:
            kernel_io.write_spec(spec, path)
        elif Path(repo_root).resolve() == REPO_ROOT.resolve():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                path.write_bytes(spec_load.default_dump(switch=False))
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                kernel_io.write_spec(load_spec(Path(repo_root)), path)
    except (
        spec_load.SpecError,
        spec_exec.SpecBuildError,
        spec_exec.SpecRunError,
        OSError,
        ValueError,
    ) as error:
        message = "; ".join(part.strip() for part in str(error).splitlines() if part.strip())
        raise Refused(f"the spec does not load: {message}") from None
    return path
