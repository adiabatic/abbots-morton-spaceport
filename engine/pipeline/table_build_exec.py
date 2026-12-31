"""Run `ams build-tables` (`engine/build-blood/table_build.blood`, whose opening comment specifies the request, the build, the lines, the answer and the settle), one table build in one process, which starts the kernel and writes the windows beside its tables.

`request_document` writes the request, which is also the `tables` section of a whole build's (`run_build_exec.request_document`): the program its kernel is started from and the relink lock, the spec's dump, the directory, the width (`table_build_threads`), the limits of each wait, the build's record for the timings journal, and the table-reuse key with the hash of the program the kernel is started from. `build` runs one and decodes its answer. `settle` writes the table-reuse record of a build whose tables its caller vouches for (`build-tables --settle`). `write_tables` is the build for callers that want the files (the accept's remake and `engine/tools/scratch_build.py`), and `build_tables`, which reads the table back, is the tests'. A build makes the one table, `every-set` (`table.TABLE`).
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, conform, glyph_chain_exec, kernel_exec
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program, console, cycle_paths
from engine.tools.cores import usable_cores

REQUEST_FORMAT = "ams-table-build-request/2"
ANSWER_FORMAT = "ams-table-build/2"
SETTLE_FORMAT = "ams-table-settle-request/2"
SETTLE_ANSWER_FORMAT = "ams-table-settle/1"
ANSWER_KEYS = ("format", "reused", "why", "table", "lines", "kernel", "driver", "pending")
TABLE_KEYS = ("digest", "route", "reason", "wrote", "windows_bytes")
SETTLE_ANSWER_KEYS = ("format", "recorded", "why")
# How long the binary waits for each thing that is no kernel's work: what is left of a run it has stopped, and a reader to take its answer. A process that has been stopped is waited for twice as long (`STOP_SECONDS`), since the binary may spend one grace on its kernels and another on its answer.
GRACE_SECONDS = 20.0
STOP_SECONDS = 2 * GRACE_SECONDS
# How long the binary waits for the relink lock, which a build of the program holds until it ends: as long as a build is waited for.
RELINK_SECONDS = float(kernel_exec.TIMEOUT)
# How long a settle may take, which hashes every table file and writes one: under a second over the real alphabet's, so this stops a process that has hung.
SETTLE_SECONDS = 600.0
# The stamp of a build over sources no fingerprint names, which commits its heads under it so that its readers find the tables.
UNNAMED_INPUTS = table_module.UNNAMED_INPUTS


class TableBuildError(ams_program.RunError):
    """The table build failed, or its process answered what its module docs do not specify."""


@dataclass(frozen=True)
class Reuse:
    """A build's dealings with the table-reuse record: its key (`lines`), and whether to run the kernel whatever the record says (`force`)."""

    lines: Mapping[str, str]
    force: bool = False


@dataclass(frozen=True)
class Answer:
    """What a table build came to: whether it reused the table on disk; its table digest; the lines for the build's check line; and the record to settle, or None for a build that has none to write."""

    reused: bool
    digest: str
    lines: tuple[str, ...]
    pending: Any


def table_build_threads(kernel_threads: int | None) -> int:
    """Return the table build's width, the threads of its re-settle: `kernel_threads`, or `kernel_exec.kernel_threads_default`, capped at the cores this process may run on. The string replay has a width of its own (`run_build_exec.replay_threads`)."""
    return max(
        1,
        min(
            kernel_threads or kernel_exec.kernel_threads_default(),
            usable_cores(),
        ),
    )


def limits(**kernels: float) -> dict[str, float]:
    """A request's `seconds`: how long each of `kernels` may take, beside the waits every request shares."""
    return {**kernels, "relink": RELINK_SECONDS, "grace": GRACE_SECONDS}


def request_document(
    spec: ResolvedSpec,
    spec_path: Path,
    directory: Path,
    inputs: str | None,
    *,
    kernel_threads: int | None = None,
    record: Mapping[str, Any] | None = None,
    reuse: Reuse | None = None,
) -> dict[str, Any]:
    """The request for the table over the dump of `spec` at `spec_path`, into `directory`, stamped `inputs`. `kernel_threads` states the width (`table_build_threads`). `record` is the build's record for the timings journal, and `reuse` the table-reuse key; a build with none runs the kernel and leaves nothing to settle."""
    return {
        "format": REQUEST_FORMAT,
        "kernel": str(ams_program.BINARY),
        "relink_lock": str(ams_program.LOCK_PATH),
        "spec": str(spec_path),
        "directory": str(directory),
        "claims": str(cycle_paths.CYCLE_VAR),
        "inputs": inputs,
        "threads": table_build_threads(kernel_threads),
        "seconds": limits(kernel=kernel_exec.build_tables_timeout(len(conform.spec_alphabet(spec)))),
        "record": None if record is None else dict(record),
        "reuse": (
            None
            if reuse is None
            else {
                "force": reuse.force,
                "lines": dict(reuse.lines),
                "binary": ams_program.binary_sha256(),
            }
        ),
    }


def one_line(
    stdout: bytes,
    form: str,
    keys: Sequence[str],
    what: str,
    refuse: type[ams_program.RunError],
) -> dict[str, Any]:
    """The one line of JSON a run of `what` answered, in UTF-8 and with no field given twice, held to its format and its keys in order. Raises `refuse` for any other."""
    text = stdout.decode(errors="replace")
    try:
        answer = json.loads(stdout.decode(), object_pairs_hook=glyph_chain_exec.unique_fields)
    except ValueError:
        answer = None
    if (
        not isinstance(answer, dict)
        or text.count("\n") != 1
        or not text.endswith("\n")
        or tuple(answer) != tuple(keys)
        or answer["format"] != form
    ):
        raise refuse(f"the build binary answered what {what}'s docs do not specify: {text[:300]!r}")
    return answer


def ended_well(ran: build_exec.Followed, verb: str, refuse: type[ams_program.RunError]) -> bytes:
    """The stdout of a run of `verb` that exited 0. Raises `refuse` for one that did not, with the message it ended with, and for one that ended with an error message all the same."""
    if ran.status == 0:
        if ran.message:
            raise refuse(f"the build binary wrote an error on a clean {verb} exit: {ran.message}")
        return ran.stdout
    ended = f"was killed by signal {-ran.status}" if ran.status < 0 else f"exited {ran.status}"
    raise refuse(f"the build binary {ended} on {verb}: {ran.message}")


def build(request: Mapping[str, Any], *, say: Callable[[str], None] = console.say) -> Answer:
    """Run the table build `request` asks for, handing `say` each line it prints, and return what it came to. Raises `TableBuildError` for one that fails, with the binary's message, which for a kernel that refused ends with the kernel's own."""
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request))
        ran = build_exec.follow(
            ["build-tables", str(path), "--timings"],
            say=say,
            timeout=sum(request["seconds"].values()) + STOP_SECONDS,
            grace=STOP_SECONDS,
        )
    stdout = ended_well(ran, "build-tables", TableBuildError)
    answer = one_line(stdout, ANSWER_FORMAT, ANSWER_KEYS, "table_build.blood", TableBuildError)
    built = answer["table"]
    if (
        not isinstance(built, dict)
        or tuple(built) != TABLE_KEYS
        or not isinstance(built["digest"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", built["digest"])
    ):
        raise TableBuildError(f"build-tables answered a table its docs do not specify: {built!r:.300}")
    return Answer(
        answer["reused"],
        built["digest"],
        tuple(answer["lines"]),
        answer["pending"],
    )


def settle(
    directory: Path, lines: Mapping[str, str], pending: Any, *, say: Callable[[str], None] = console.say
) -> bool:
    """Write the table-reuse record of the build that answered `pending` into `directory`, once the caller vouches for its tables (`run_build.full_run`), and return whether it was written. `lines` is the key as it is now: the binary writes nothing, and says why, when a line but the dump's has moved since the build, or a table file is not the one the build left. Raises `TableBuildError` for a settle that fails, which leaves no record."""
    request = {
        "format": SETTLE_FORMAT,
        "directory": str(directory),
        "lines": dict(lines),
        "pending": pending,
    }
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "settle.json"
        path.write_text(json.dumps(request))
        ran = build_exec.follow(
            ["build-tables", "--settle", str(path)], say=say, timeout=SETTLE_SECONDS, grace=STOP_SECONDS
        )
    stdout = ended_well(ran, "build-tables --settle", TableBuildError)
    answer = one_line(stdout, SETTLE_ANSWER_FORMAT, SETTLE_ANSWER_KEYS, "table_build.blood", TableBuildError)
    return answer["recorded"] is True


def read_tables(directory: Path) -> tuple[DecisionTable, JoinTable]:
    """The decision table, without its window rows, paired with its join table, as a build left them under `directory`."""
    return (
        table_module.read_windows_head(directory)[1],
        table_module.read_join_tsv(table_module.joins_path(directory)),
    )


def write_tables(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str,
    *,
    kernel_threads: int | None = None,
    say: Callable[[str], None] = console.say,
) -> Answer:
    """Build the table from `spec` into `out_dir`, its head stamped `inputs`, for a caller other than a whole build. It neither reads nor writes a table-reuse record, and deletes the one under `out_dir`."""
    ams_program.ensure_built()
    request = request_document(
        spec,
        kernel_exec._spec_dump(spec),
        Path(out_dir),
        inputs,
        kernel_threads=kernel_threads,
    )
    return build(request, say=say)


def build_tables(
    spec: ResolvedSpec,
    out_dir: Path | None = None,
    inputs: str = UNNAMED_INPUTS,
    *,
    kernel_threads: int | None = None,
    say: Callable[[str], None] = console.say,
) -> tuple[tuple[DecisionTable, JoinTable], str]:
    """`write_tables` into `out_dir`, or into a scratch directory removed once it is read, for a caller that reads it: the decision table paired with its join table (`read_tables`), and its table digest. A caller whose spec no fingerprint names leaves the stamp to `UNNAMED_INPUTS`."""
    with ExitStack() as scratch:
        directory = (
            Path(out_dir)
            if out_dir is not None
            else Path(scratch.enter_context(tempfile.TemporaryDirectory()))
        )
        answer = write_tables(spec, directory, inputs, kernel_threads=kernel_threads, say=say)
        return read_tables(directory), answer.digest
