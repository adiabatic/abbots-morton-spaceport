"""Run `ams-build build-tables` (`engine/build-blood/table_build.blood`, whose opening comment specifies the request, the build, the lines, the answer and the settle), one table build in one process of the build binary, which starts the kernel and writes the windows beside its tables.

`request_document` writes the request, which is also the `tables` section of a whole build's (`run_build_exec.request_document`): the kernel and its relink lock, the spec's dump, the directory, the configurations, the widths this machine's memory gives, the settlement modes, the limits of each wait, the build's record for the timings journal and the table-reuse key. `build` runs one and decodes its answer. `settle` writes the table-reuse record of a build whose run has gone green (`build-tables --settle`). `write_tables` is the build for callers that want the files (the accept's remake and `engine/tools/scratch_build.py`), and `build_tables`, which reads them back, is the tests'.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, conform, every_set, glyph_chain_exec, kernel_exec
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.tools import console, cycle_paths
from engine.tools.memory_budget import usable_cores

REQUEST_FORMAT = "ams-table-build-request/1"
ANSWER_FORMAT = "ams-table-build/1"
SETTLE_FORMAT = "ams-table-settle-request/1"
SETTLE_ANSWER_FORMAT = "ams-table-settle/1"
ANSWER_KEYS = ("format", "reused", "why", "configs", "lines", "kernel", "driver", "pending")
CONFIG_KEYS = ("config", "digest", "route", "reason", "wrote", "windows_bytes")
SETTLE_ANSWER_KEYS = ("format", "recorded", "why")
# How long the binary waits for each thing that is no kernel's work: what is left of a run it has stopped, and a reader to take its answer. A process that has been stopped is waited for twice as long (`STOP_SECONDS`), since the binary may spend one grace on its kernels and another on its answer.
GRACE_SECONDS = 20.0
STOP_SECONDS = 2 * GRACE_SECONDS
# How long the binary waits for the kernel's relink lock, which a build of the kernel holds until it ends: as long as that build is waited for.
RELINK_SECONDS = float(kernel_exec.TIMEOUT)
# How long a settle may take, which hashes every table file and writes one: under a second over the real alphabet's, so this stops a process that has hung.
SETTLE_SECONDS = 600.0
# The stamp of a build over sources no fingerprint names, which commits its heads under it so that its readers find the tables.
UNNAMED_INPUTS = table_module.UNNAMED_INPUTS


class TableBuildError(build_exec.RunError):
    """The table build failed, or its process answered what its module docs do not specify."""


@dataclass(frozen=True)
class Reuse:
    """A build's dealings with the table-reuse record: its key (`lines`), and whether to run the kernel whatever the record says (`force`)."""

    lines: Mapping[str, str]
    force: bool = False


@dataclass(frozen=True)
class Answer:
    """What a table build came to: whether it reused the tables on disk; each configuration's table digest; the lines for the build's check line; and the record to settle, or None for a build that has none to write."""

    reused: bool
    digests: dict[str, str]
    lines: tuple[str, ...]
    pending: Any


def table_build_threads(
    kernel_threads: int | None, configs: int = len(conform.SETTLEMENT_CONFIGS), from_scratch: bool = False
) -> int:
    """Return the table build's width for a build of `configs` configurations: `kernel_threads`, or the memory-derived `kernel_exec.kernel_threads_default`, which parks one fold product per configuration and books each slot from scratch when `from_scratch` says no configuration shares `default`'s memo, capped at the settlement configuration count and the cores this process may run on. The string replay has a width of its own (`run_build_exec.replay_threads`)."""
    return max(
        1,
        min(
            kernel_threads or kernel_exec.kernel_threads_default(configs=configs, from_scratch=from_scratch),
            len(conform.SETTLEMENT_CONFIGS),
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
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    kernel_threads: int | None = None,
    scratch_beside_default: int | None = None,
    record: Mapping[str, Any] | None = None,
    reuse: Reuse | None = None,
) -> dict[str, Any]:
    """The request for the tables of `configs` over the dump of `spec` at `spec_path`, into `directory`, stamped `inputs`. `kernel_threads` and `scratch_beside_default` stand in place of the width and the count of deltas enumerated from scratch beside `default` that this machine's memory gives (`table_build_threads`, `kernel_exec.deltas_from_scratch`). `record` is the build's record for the timings journal, and `reuse` the table-reuse key; a build with none runs the kernel and leaves nothing to settle."""
    configs = tuple(configs)
    from_scratch = "default" not in configs
    threads = table_build_threads(kernel_threads, len(configs), from_scratch=from_scratch)
    if scratch_beside_default is None:
        scratch_beside_default = kernel_exec.deltas_from_scratch(
            threads, configs=len(configs), from_scratch=from_scratch
        )
    return {
        "format": REQUEST_FORMAT,
        "kernel": str(kernel_exec.BINARY),
        "relink_lock": str(kernel_exec.LOCK_PATH),
        "spec": str(spec_path),
        "directory": str(directory),
        "claims": str(cycle_paths.CYCLE_VAR),
        "configs": list(configs),
        "settlement_configs": list(conform.SETTLEMENT_CONFIGS),
        **every_set.field(configs),
        "inputs": inputs,
        "threads": threads,
        "scratch_beside_default": scratch_beside_default,
        "modes": list(kernel_exec.mode_flags()),
        "seconds": limits(kernel=kernel_exec.build_tables_timeout(len(conform.spec_alphabet(spec)))),
        "record": None if record is None else dict(record),
        "reuse": None if reuse is None else {"force": reuse.force, "lines": dict(reuse.lines)},
    }


def ensure_built() -> None:
    """Build both binaries a table build runs, the kernel's before the one that starts it."""
    kernel_exec.ensure_built()
    build_exec.ensure_built()


def one_line(
    stdout: bytes,
    form: str,
    keys: Sequence[str],
    what: str,
    refuse: type[build_exec.RunError],
    shipping: Sequence[str] = (),
) -> dict[str, Any]:
    """The one line of JSON a run of `what` answered, in UTF-8 and with no field given twice, held to its format and its keys in order. `shipping` names the configurations of a run that makes a font over their tables, whose answer is held to what it was asked to ship (`every_set.ships_taken`). Raises `refuse` for any other."""
    text = stdout.decode(errors="replace")
    try:
        answer = json.loads(stdout.decode(), object_pairs_hook=glyph_chain_exec.unique_fields)
    except ValueError:
        answer = None
    if shipping and isinstance(answer, dict):
        answer = every_set.ships_taken(answer, shipping, refuse)
    if (
        not isinstance(answer, dict)
        or text.count("\n") != 1
        or not text.endswith("\n")
        or tuple(answer) != tuple(keys)
        or answer["format"] != form
    ):
        raise refuse(f"the build binary answered what {what}'s docs do not specify: {text[:300]!r}")
    return answer


def ended_well(ran: build_exec.Followed, verb: str, refuse: type[build_exec.RunError]) -> bytes:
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
    entries = answer["configs"]
    if [entry.get("config") for entry in entries] != every_set.tables(request["configs"]) or any(
        tuple(entry) != CONFIG_KEYS or not re.fullmatch(r"[0-9a-f]{64}", entry["digest"]) for entry in entries
    ):
        raise TableBuildError(f"build-tables answered other tables than the ones asked for: {entries!r:.300}")
    return Answer(
        answer["reused"],
        {entry["config"]: entry["digest"] for entry in entries},
        tuple(answer["lines"]),
        answer["pending"],
    )


def settle(
    directory: Path, lines: Mapping[str, str], pending: Any, *, say: Callable[[str], None] = console.say
) -> bool:
    """Write the table-reuse record of the build that answered `pending` into `directory`, once the caller's whole run has gone green, and return whether it was written. `lines` is the key as it is now: the binary writes nothing, and says why, when a line but the dump's has moved since the build, or a table file is not the one the build left. Raises `TableBuildError` for a settle that fails, which leaves no record."""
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


def read_tables(directory: Path, configs: Iterable[str]) -> dict[str, tuple]:
    """Each configuration's decision table, without its window rows, paired with its join table, as a build left them under `directory`."""
    return {
        config: (
            table_module.read_windows_head(directory, config)[1],
            table_module.read_join_tsv(Path(directory) / f"joins-{config}.tsv"),
        )
        for config in configs
    }


def write_tables(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str,
    *,
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    kernel_threads: int | None = None,
    say: Callable[[str], None] = console.say,
) -> Answer:
    """Build the tables of `configs` from `spec` into `out_dir`, their heads stamped `inputs`, for a caller other than a whole build. It neither reads nor writes a table-reuse record, and deletes the one under `out_dir`."""
    ensure_built()
    request = request_document(
        spec,
        kernel_exec._spec_dump(spec),
        Path(out_dir),
        inputs,
        configs=configs,
        kernel_threads=kernel_threads,
    )
    return build(request, say=say)


def build_tables(
    spec: ResolvedSpec,
    out_dir: Path | None = None,
    inputs: str = UNNAMED_INPUTS,
    *,
    configs: Sequence[str] = conform.SETTLEMENT_CONFIGS,
    kernel_threads: int | None = None,
    say: Callable[[str], None] = console.say,
) -> tuple[dict[str, tuple], dict[str, str]]:
    """`write_tables` into `out_dir`, or into a scratch directory removed once they are read, for a caller that reads them: each configuration's decision table paired with its join table (`read_tables`), and each one's table digest. A caller whose spec no fingerprint names leaves the stamp to `UNNAMED_INPUTS`."""
    with ExitStack() as scratch:
        directory = (
            Path(out_dir)
            if out_dir is not None
            else Path(scratch.enter_context(tempfile.TemporaryDirectory()))
        )
        answer = write_tables(
            spec, directory, inputs, configs=configs, kernel_threads=kernel_threads, say=say
        )
        return read_tables(directory, configs), answer.digests
