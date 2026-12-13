"""The Python side of the snapshot side's subcommands in the sweep binary, beside the Python they stand for: `take` beside `snapshot.take` (`ams-sweep snapshot-take`, `engine/sweep-rs/src/snapshot.rs`), `load` beside `snapshot.load` (`ams-sweep snapshot-load`), `install` beside `snapshot.install` (`ams-sweep snapshot-install`), `diff_config` beside `window_diff.diff_config` (`ams-sweep window-diff`, `engine/sweep-rs/src/window_diff.rs`), and `ensure` beside `accept_sweep.ensure` (`ams-sweep accept-sweep`, `engine/sweep-rs/src/accept_sweep.rs`). Each module doc in the crate specifies its request and its answer; each function here writes the request, runs one process of the binary and reads its answer strictly, and takes the arguments and returns the values of the Python function it stands beside. `engine/tools/snapshot_parity.py` and `engine/test_snapshot_exec.py` hold each to the Python.

A process that writes, `snapshot-take` and `accept-sweep`, gets the read end of a pipe as its lifeline (`--lifeline`), whose write end this process holds until the binary is reaped, so however this process ends the binary stops (`review_corpus._ask` says how). The binary's refusal, an exit of 1, raises the error the Python function raises for it, `snapshot.SnapshotError` or `accept_sweep.SweepError`, with the binary's message; an answer that is not the one the crate specifies, a usage error and any other failure raise `SnapshotAnswerError`, a `sweep_binary.SweepRunError`.

`ensure` relays the lines the binary says on stderr to `say` as they come. The spec's dump goes on the first request when the caller gives a spec or the store is this checkout's (`spec_load.default_dump`); for another checkout's store it is loaded only when the binary answers `unspelled`.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
import threading
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import kernel_io, spec_load
from engine.review import accept_sweep, snapshot, sweep_record, tablediff, window_diff
from engine.review.enrich import load_spec
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The `format` values of `snapshot.rs`'s and `accept_sweep.rs`'s requests and answers.
TAKE_REQUEST_FORMAT = "ams-snapshot-take-request/1"
TAKE_ANSWER_FORMAT = "ams-snapshot-take/1"
LOAD_ANSWER_FORMAT = "ams-snapshot-load/1"
INSTALL_ANSWER_FORMAT = "ams-snapshot-install/1"
SWEEP_REQUEST_FORMAT = "ams-accept-sweep-request/1"
SWEEP_ANSWER_FORMAT = "ams-accept-sweep/1"
_ERROR_PREFIX = "ams-sweep: "


class SnapshotAnswerError(sweep_binary.SweepRunError):
    """A subcommand answered something other than what its module doc specifies, or failed other than by exiting 1."""


class _Refused(Exception):
    """The binary exited 1 with this message."""


@dataclass(frozen=True)
class _Ran:
    stdout: bytes
    lines: tuple[str, ...]


def _run(
    arguments: Sequence[str], stdin: bytes | None, *, lifeline: bool, say: Callable[[str], None] | None = None
) -> _Ran:
    """Run one process of the binary over `arguments`, `stdin` on its standard input, with a lifeline when `lifeline` is set, and return its stdout and the lines it wrote to stderr. Each stderr line that is not the binary's error goes to `say` as it arrives when `say` is given. Raises `_Refused` with the binary's message for an exit of 1, and `SnapshotAnswerError` for any other failure."""
    sweep_binary.ensure_built()
    read_end, held = os.pipe() if lifeline else (None, None)
    arguments = [*arguments, *([f"--lifeline=/dev/fd/{read_end}"] if lifeline else [])]
    try:
        process = sweep_binary.spawn(
            arguments,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            pass_fds=(read_end,) if read_end is not None else (),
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
                    if say is not None and not line.startswith(_ERROR_PREFIX):
                        say(line)
                reader.join()
                returncode = process.wait()
            except BaseException:
                process.kill()
                process.wait()
                raise
    finally:
        if held is not None:
            os.close(held)
    errors = [line for line in lines if line.startswith(_ERROR_PREFIX)]
    if returncode == 1:
        raise _Refused("\n".join(line.removeprefix(_ERROR_PREFIX) for line in errors) or "refused")
    if returncode != 0:
        raise SnapshotAnswerError(
            f"the sweep binary exited {returncode} on {arguments[0]}: {chr(10).join(lines)}"
        )
    if errors:
        raise SnapshotAnswerError(
            f"the sweep binary wrote an error on a clean {arguments[0]} exit: {chr(10).join(errors)}"
        )
    return _Ran(taken[0] if taken else b"", tuple(lines))


def _line(stdout: bytes, command: str) -> object:
    """The one JSON line `command` answered."""
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise SnapshotAnswerError(f"{command} answered other than one line")
    try:
        return json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SnapshotAnswerError(f"{command}'s answer is not JSON: {error}") from None


def _answer(stdout: bytes, command: str, keys: frozenset[str], format_: str | None) -> dict:
    """The one JSON line `command` answered, an object with exactly `keys` and, unless `format_` is None, the format `format_`."""
    answer = _line(stdout, command)
    if (
        not isinstance(answer, dict)
        or answer.keys() != keys
        or (format_ is not None and answer.get("format") != format_)
    ):
        raise SnapshotAnswerError(f"{command} answered {str(answer)[:300]}")
    return answer


def _record(value: object, command: str) -> dict:
    if not isinstance(value, dict) or value.get("format") != snapshot.SNAPSHOT_FORMAT:
        raise SnapshotAnswerError(
            f"{command} answered a record that is not an {snapshot.SNAPSHOT_FORMAT} record"
        )
    return value


def _dump(spec, repo_root: Path, path: Path) -> Path:
    """Write the spec's dump at `path`: `spec`'s, or with `spec` None this checkout's store as the loader dumps it (`spec_load.default_dump`), or another store's, loaded with its warnings suppressed."""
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
    return path


def take_request(
    tables: Path, home: Path, spec_path: Path, *, configs: Sequence[str], source: str, python: str
) -> dict:
    """The request `snapshot-take` reads, as `snapshot.rs` lays it out."""
    return {
        "format": TAKE_REQUEST_FORMAT,
        "tables": str(tables),
        "home": str(home),
        "spec": str(spec_path),
        "configs": list(configs),
        "source": source,
        "python": python,
    }


def take(
    tables_dir: Path = snapshot.BUILD_DIR,
    home: Path = snapshot.DEFAULT_HOME,
    *,
    spec=None,
    repo_root: Path = REPO_ROOT,
    configs: Sequence[str] = tablediff.SETTLED_CONFIGS,
    python: str | None = None,
) -> snapshot.Snapshot:
    """Take a snapshot of the build in `tables_dir` into `home` in the binary, as `snapshot.take` takes one, and return it. `python` is the version the record names, this interpreter's by default. Raises `snapshot.SnapshotError` with the binary's refusal."""
    tables_dir, home = Path(tables_dir), Path(home)
    with tempfile.TemporaryDirectory(prefix="snapshot-take-spec-") as scratch:
        spec_path = _dump(spec, repo_root, Path(scratch) / "spec.json")
        request = take_request(
            tables_dir,
            home,
            spec_path,
            configs=configs,
            source=snapshot._relative(tables_dir, repo_root),
            python=platform.python_version() if python is None else python,
        )
        try:
            ran = _run(["snapshot-take", "-"], json.dumps(request).encode(), lifeline=True)
        except _Refused as refusal:
            raise snapshot.SnapshotError(str(refusal)) from None
    answer = _answer(
        ran.stdout, "snapshot-take", frozenset({"format", "directory", "record"}), TAKE_ANSWER_FORMAT
    )
    if not isinstance(answer["directory"], str):
        raise SnapshotAnswerError("snapshot-take answered no directory")
    return snapshot.Snapshot(Path(answer["directory"]), _record(answer["record"], "snapshot-take"))


def install(directory: Path, home: Path = snapshot.DEFAULT_HOME) -> snapshot.Snapshot:
    """Install the snapshot in `directory`, which must read, into `home` in the binary, as `snapshot.install` installs one the remake took elsewhere, and return it. Raises `snapshot.SnapshotError` with the binary's refusal."""
    try:
        ran = _run(["snapshot-install", str(directory), str(home)], None, lifeline=False)
    except _Refused as refusal:
        raise snapshot.SnapshotError(str(refusal)) from None
    answer = _answer(
        ran.stdout, "snapshot-install", frozenset({"format", "directory", "record"}), INSTALL_ANSWER_FORMAT
    )
    if not isinstance(answer["directory"], str):
        raise SnapshotAnswerError("snapshot-install answered no directory")
    return snapshot.Snapshot(Path(answer["directory"]), _record(answer["record"], "snapshot-install"))


def load(directory: Path) -> snapshot.Snapshot:
    """Check the snapshot in `directory` in the binary, as `snapshot.load` checks one, and return it. Raises `snapshot.SnapshotError` with the binary's refusal."""
    try:
        ran = _run(["snapshot-load", str(directory)], None, lifeline=False)
    except _Refused as refusal:
        raise snapshot.SnapshotError(str(refusal)) from None
    answer = _answer(ran.stdout, "snapshot-load", frozenset({"format", "record"}), LOAD_ANSWER_FORMAT)
    return snapshot.Snapshot(Path(directory), _record(answer["record"], "snapshot-load"))


def diff_config(old_dir: Path, new_dir: Path, config: str) -> window_diff.ConfigDiff:
    """Diff one configuration's windows outputs in the binary, as `window_diff.diff_config` does, with no time and no peak. Raises `ValueError` with the binary's refusal, as the Python diff raises for an output that does not read."""
    try:
        ran = _run(["window-diff", str(old_dir), str(new_dir), config], None, lifeline=False)
    except _Refused as refusal:
        raise ValueError(str(refusal)) from None
    answer = _answer(
        ran.stdout,
        "window-diff",
        frozenset({"config", "groups", "differing", "one_sided", "windows", "cells"}),
        None,
    )
    return window_diff.ConfigDiff(
        answer["config"],
        answer["groups"],
        answer["differing"],
        answer["one_sided"],
        answer["windows"],
        tuple(
            window_diff.CellFind(
                cell["input"],
                cell["old"],
                cell["new"],
                cell["windows"],
                tuple(cell["example"]),
                tuple(tuple(labels) for labels in cell["witnesses"]),
            )
            for cell in answer["cells"]
        ),
        0.0,
    )


def sweep_request(
    *, home: Path, tables: Path, record: Path, run: bool, context: int, spec_path: Path | None
) -> dict:
    """The request `accept-sweep` reads, as `accept_sweep.rs` lays it out."""
    return {
        "format": SWEEP_REQUEST_FORMAT,
        "home": str(home),
        "tables": str(tables),
        "record": str(record),
        "run": run,
        "context": context,
        "spec": None if spec_path is None else str(spec_path),
    }


def ensure(
    *,
    store: Path,
    tables: Path,
    home: Path,
    record_path: Path | None = None,
    run: bool = True,
    spec=None,
    repo_root: Path = REPO_ROOT,
    ordinary_context: int = sweep_record.SWEEP_CONTEXT,
    threads: int | None = None,
    say: Callable[[str], None] = print,
) -> accept_sweep.Outcome:
    """Find or make the sweep's record for the current inputs in the binary, as `accept_sweep.ensure` does, its scan `threads` wide (`review_corpus.scan_threads` when None), and return its outcome. Raises `accept_sweep.SweepError` with the binary's refusal."""
    from engine.review import review_corpus

    path = Path(record_path) if record_path is not None else Path(store).parent / sweep_record.RECORD_RELATIVE
    width = max(1, review_corpus.scan_threads() if threads is None else threads)
    at_hand = spec is not None or Path(repo_root).resolve() == REPO_ROOT.resolve()
    with tempfile.TemporaryDirectory(prefix="accept-sweep-spec-") as scratch:
        spec_path = _dump(spec, repo_root, Path(scratch) / "spec.json") if at_hand else None
        while True:
            request = sweep_request(
                home=Path(home),
                tables=Path(tables),
                record=path,
                run=run,
                context=ordinary_context,
                spec_path=spec_path,
            )
            try:
                ran = _run(
                    ["accept-sweep", "-", f"--threads={width}"],
                    json.dumps(request).encode(),
                    lifeline=True,
                    say=say,
                )
            except _Refused as refusal:
                raise accept_sweep.SweepError(str(refusal)) from None
            if _line(ran.stdout, "accept-sweep") == {"format": SWEEP_ANSWER_FORMAT, "state": "unspelled"}:
                if spec_path is not None:
                    raise SnapshotAnswerError("accept-sweep asked for the spec with the spec in hand")
                spec_path = _dump(spec, repo_root, Path(scratch) / "spec.json")
                continue
            answer = _answer(
                ran.stdout,
                "accept-sweep",
                frozenset({"format", "state", "swept", "record"}),
                SWEEP_ANSWER_FORMAT,
            )
            if answer["state"] != "answered" or not isinstance(answer["swept"], bool):
                raise SnapshotAnswerError(f"accept-sweep answered {str(answer)[:300]}")
            record = answer["record"]
            if record is not None and (
                not isinstance(record, dict) or record.get("format") != sweep_record.RECORD_FORMAT
            ):
                raise SnapshotAnswerError("accept-sweep answered a record that is not the sweep's")
            return accept_sweep.Outcome(path, record, swept=answer["swept"])
