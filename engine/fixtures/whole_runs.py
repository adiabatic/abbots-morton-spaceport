"""A whole build of a spec a test makes, in one process of the program: `ams run` (`engine/build-blood/run_build.blood`, whose opening comment specifies the request, the run, the order of its reds, what a run that does not pass leaves, the lines and the answer). It is the run a build makes of a checkout (`ams build`), with the request written here: the ligature outgoing check, the table, the checks of the table alone, and the font with its read-back and its kern inventory."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

from engine.fixtures import chain_runs, table_runs
from engine.pipeline import fingerprint, kernel_exec, kernel_io, labels, spec_load
from engine.pipeline.model import ResolvedSpec
from engine.tools import ams_program
from engine.tools.cores import usable_cores

# The digest the table-reuse key and the replay's records hold in place of the program's code's, which stands still while a test runs.
CODE = hashlib.sha256(b"the code of the tests' build").hexdigest()
# The longest text a build's string replay walks (`REPLAY_MAX_LENGTH` in engine/build-blood/build_inputs.blood).
REPLAY_MAX_LENGTH = 4


def outgoing_request(spec: ResolvedSpec, runes: Path, *, threads: int | None = None) -> dict[str, Any]:
    """The request of the ligature outgoing check (`ams ligature-outgoing`, `engine/build-blood/outgoing.blood`) over `spec` and the rune files under `runes`, at `threads` units at once, or at the cores."""
    return {
        "format": "ams-ligature-outgoing-request/1",
        "kernel": str(ams_program.BINARY),
        "relink_lock": str(table_runs.RELINK_LOCK),
        "spec": str(kernel_exec._spec_dump(spec)),
        "runes": str(runes),
        "configs": list(labels.ACCEPTANCE_CONFIGS),
        "threads": usable_cores() if threads is None else threads,
        "seconds": table_runs.limits(kernel=float(ams_program.TIMEOUT)),
    }


def request_document(
    spec: ResolvedSpec,
    directory: Path,
    inputs: str,
    *,
    allow: Collection[str] = (),
    commit: str | None = None,
    fresh_tables: bool = False,
) -> dict[str, Any]:
    """The request for a build of `spec` into `directory`, stamped `inputs`, over this checkout's rune files, glyph files and Manual pages, with the contact allow-list's signatures `allow`. With `fresh_tables` the kernel runs whatever the table-reuse record there says."""
    ams_program.ensure_built()
    dump = kernel_io.spec_bytes(spec)
    limit = float(ams_program.TIMEOUT)
    tables = table_runs.request_document(
        spec,
        directory,
        inputs,
        record={"structure": CODE, "code": CODE, "width": usable_cores(), "runes": len(spec.runes)},
        reuse={
            "force": fresh_tables,
            "lines": {
                "format": "ams-table-reuse/3",
                "spec": hashlib.sha256(dump).hexdigest(),
                **dict.fromkeys(("compiler", "structure", "driver"), CODE),
            },
            "binary": fingerprint.file_sha256(ams_program.BINARY),
        },
    )
    runes = json.loads(dump)["runes"]
    return {
        "format": "ams-run-build-request/2",
        "outgoing": outgoing_request(spec, spec_load.DEFAULT_RUNES_DIR),
        "tables": tables,
        "gates": {
            "format": "ams-table-gates-request/2",
            **{key: tables[key] for key in ("kernel", "relink_lock", "spec", "directory", "inputs")},
            "structure": CODE,
            "runes": {
                name: hashlib.sha256(json.dumps(rune).encode()).hexdigest() for name, rune in runes.items()
            },
            "max_length": REPLAY_MAX_LENGTH,
            "shipped": None,
            "threads": {"replay": usable_cores(), "set_table": usable_cores()},
            "seconds": table_runs.limits(replay=limit, witnesses=limit, walk=limit, set_table=limit),
        },
        "after_tables": chain_runs.after_tables_request(
            spec, directory, inputs, directory, allow=allow, commit=commit, ship=True
        ),
        "seconds": {"chain": 900.0},
    }


def run(request: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The answer of the build `request` asks for, red or not, and the lines it printed."""
    lines: list[str] = []
    return table_runs.answer(["run"], request, say=lines.append), lines


def settle(request: dict[str, Any], answer: dict[str, Any]) -> bool:
    """Write the table-reuse record of the build that answered `answer` to `request`, as a build does once its gates have passed, and return whether it was written."""
    tables = request["tables"]
    asked = {
        "format": "ams-table-settle-request/2",
        "directory": tables["directory"],
        "lines": tables["reuse"]["lines"],
        "pending": answer["pending"],
    }
    return table_runs.answer(["build-tables", "--settle"], asked)["recorded"]
