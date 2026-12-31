"""Tables over the specs the tests make: `ams build-tables` (`engine/build-blood/table_build.blood`, whose opening comment specifies the request, the lines and the answer), which leaves a directory as a build leaves its tables, and the kernel's own `build-tables`, whose tables the tests read whole. A build of a checkout makes its table in its own process (`ams build`).

`build_tables` is the first for a test that reads the table back, and `build_every_set` and `build_alone` are the second: the one table, `every-set` (`table.TABLE`), and configurations' tables built each by itself, which the tests hold the one table to.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from engine.fixtures import kernel_runs
from engine.pipeline import build_exec, kernel_exec
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.table import UNNAMED_INPUTS, DecisionTable, JoinTable
from engine.tools import ams_program, console, cycle_paths
from engine.tools.cores import usable_cores

# The lock beside the program that a run takes to start a kernel (`relink_lock_of` in `engine/build-blood/build_command.blood`), which a request names.
RELINK_LOCK = ams_program.BINARY.with_name(".ams-relink.lock")
# How long a run waits at most for that lock while another program is put in place, and for what is left of a run it has stopped, as every request that starts a kernel states them (`limits`).
RELINK_SECONDS = 1800.0
GRACE_SECONDS = 20.0


def silent(_line: str) -> None:
    """Drops a line a run prints."""


def limits(**kernels: float) -> dict[str, float]:
    """A request's `seconds`: how long each of `kernels` may take, beside the waits every request shares."""
    return {**kernels, "relink": RELINK_SECONDS, "grace": GRACE_SECONDS}


def answer(
    arguments: Sequence[str], request: Mapping[str, Any], *, say: Callable[[str], None] = silent
) -> dict[str, Any]:
    """What `ams` answers to `arguments` and the path `request` is written at: the JSON object of a run that exits 0, whose lines go to `say`. Raises `ams_program.RunError` with the message of any other."""
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request))
        ran = build_exec.invoke([*arguments, str(path)], timeout=float(kernel_exec.TIMEOUT))
    lines, _, message = f"\n{ran.stderr.decode()}".partition(f"\n{build_exec.ERROR_PREFIX}")
    for line in lines.splitlines()[1:]:
        say(line)
    if ran.returncode != 0 or message:
        raise ams_program.RunError(
            f"the program exited {ran.returncode} on {arguments[0]}: {message.strip()}"
        )
    return json.loads(ran.stdout)


def request_document(
    spec: ResolvedSpec,
    directory: Path,
    inputs: str,
    *,
    record: Mapping[str, Any] | None = None,
    reuse: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The request for the table of `spec` into `directory`, stamped `inputs`. `record` is the build's record for the timings journal, `{"structure", "code", "width", "runes"}`, and `reuse` the table-reuse key, `{"force", "lines", "binary"}`; a build with none runs the kernel and leaves nothing to settle."""
    return {
        "format": "ams-table-build-request/2",
        "kernel": str(ams_program.BINARY),
        "relink_lock": str(RELINK_LOCK),
        "spec": str(kernel_exec._spec_dump(spec)),
        "directory": str(directory),
        "claims": str(cycle_paths.CYCLE_VAR),
        "inputs": inputs,
        "threads": usable_cores(),
        "seconds": limits(kernel=float(kernel_exec.TIMEOUT)),
        "record": None if record is None else dict(record),
        "reuse": None if reuse is None else dict(reuse),
    }


def read_tables(directory: Path) -> tuple[DecisionTable, JoinTable]:
    """The decision table, without its window rows, paired with its join table, as a build left them under `directory`."""
    return (
        table_module.read_windows_head(directory)[1],
        table_module.read_join_tsv(table_module.joins_path(directory)),
    )


def build_tables(
    spec: ResolvedSpec,
    out_dir: Path | None = None,
    inputs: str = UNNAMED_INPUTS,
    *,
    say: Callable[[str], None] = console.say,
) -> tuple[tuple[DecisionTable, JoinTable], str]:
    """Build the table of `spec` into `out_dir`, or into a scratch directory removed once it is read, stamped `inputs`, and return its decision table paired with its join table (`read_tables`), and its table digest. Its lines, which say how it wrote the window rows, go to `say`."""
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch if out_dir is None else out_dir)
        built = answer(["build-tables", "--timings"], request_document(spec, directory, inputs), say=say)
        return read_tables(directory), built["table"]["digest"]


def windows_payload(out_dir: Path, name: str = table_module.TABLE) -> Path:
    """Where the kernel writes a table's plain window payload under `out_dir`: the table's, or that of the configuration `name` built alone."""
    return Path(out_dir) / f"windows-{name}.tsv"


def kernel_tables(
    spec: ResolvedSpec, out_dir: Path, *, alone: Sequence[str] = (), inputs: str = UNNAMED_INPUTS
) -> dict[str, str]:
    """Have the kernel write the table of `spec` into `out_dir`, or with `alone` each configuration's named, built by itself: its settlement TSV, join TSV and plain window payload stamped `inputs`. Returns each table's digest by its name."""
    flags = [f"--alone={','.join(alone)}"] if alone else []
    said = kernel_runs.answer(
        "build-tables", kernel_exec._spec_dump(spec), out_dir, f"--inputs={inputs}", "--threads=1", *flags
    )
    answered = [json.loads(line) for line in said.splitlines()]
    return {built.get("config", table_module.TABLE): built["digest"] for built in answered}


def _read_whole(spec: ResolvedSpec, alone: Sequence[str]) -> dict[str, tuple[DecisionTable, JoinTable]]:
    with tempfile.TemporaryDirectory() as scratch:
        built: dict[str, tuple[DecisionTable, JoinTable]] = {}
        for name in kernel_tables(spec, Path(scratch), alone=alone):
            with windows_payload(Path(scratch), name).open(encoding="utf-8") as handle:
                _stamp, decision = table_module.read_windows(handle)
            built[name] = (decision, table_module.read_join_tsv(Path(scratch) / f"joins-{name}.tsv"))
        return built


def build_every_set(spec: ResolvedSpec) -> tuple[DecisionTable, JoinTable]:
    """The table `every-set`'s decision table, with every window row, and its join table."""
    return _read_whole(spec, ())[table_module.TABLE]


def build_alone(spec: ResolvedSpec, configs: Sequence[str]) -> dict[str, tuple[DecisionTable, JoinTable]]:
    """Each of `configs`' own decision and join tables by its name, each configuration built by itself (`--alone=`): the oracle the tests hold every-set's view of a configuration to. An alone table's join rows each carry `under` 1 and its join table and head list no sets, since its one combination is the configuration it was built under."""
    return _read_whole(spec, configs)
