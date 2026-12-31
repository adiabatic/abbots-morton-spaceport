"""Write the facts file that a unit of the sweep reads (`ams sweep sweep-font`), for a unit that a test runs over a font of its own, with `ams sweep-facts` (`engine/build-blood/sweep_facts.blood`, whose opening comment specifies the request, the facts and the answer). `ams conform` writes the facts of the font it sweeps in its own process."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from engine.pipeline import kernel_exec, table
from engine.pipeline.model import ResolvedSpec
from engine.tools import ams_program

REQUEST_FORMAT = "ams-sweep-facts-request/2"
ANSWER_FORMAT = "ams-sweep-facts-answer/1"


class SweepFactsRunError(ams_program.RunError):
    """The program wrote no facts, with its message."""


def table_field(tables_dir: Path) -> dict[str, str]:
    """The glyph chain's `table`: the table's windows head, head file and join table under `tables_dir`, as a glyph chain's request names them."""
    tables_dir = Path(tables_dir)
    return {
        "head": str(table.windows_head_path(tables_dir)),
        "head_file": str(table.windows_head_file(tables_dir)),
        "joins": str(table.joins_path(tables_dir)),
    }


def cosmetic_field(spec: ResolvedSpec) -> dict[str, list[dict[str, Any]]]:
    """The glyph chain's `cosmetic`: each modeled rune's `cosmetic:` records, a rune with none left out, as a glyph chain's request holds them (`minting.spec_extras`)."""
    return {
        name: [
            {
                "feature": record.feature,
                "stance": record.stance,
                "bitmap": list(record.bitmap.rows),
                "y_offset": record.bitmap.y_offset,
            }
            for record in rune.cosmetic
        ]
        for name, rune in spec.runes.items()
        if rune.cosmetic
    }


def request_document(
    spec: ResolvedSpec,
    tables_dir: Path | None,
    inputs: str,
    font: Path,
    kern_classes: Path | None,
    output: Path,
) -> dict[str, Any]:
    """The request for the facts of `font` at `output`, over the table under `tables_dir`, stamped `inputs`, or with no table, so no cell is minted, when it is None, and the kern assignment at `kern_classes`, or none."""
    return {
        "format": REQUEST_FORMAT,
        "inputs": inputs,
        "table": None if tables_dir is None else table_field(tables_dir),
        "cosmetic": cosmetic_field(spec),
        "font": str(font),
        "kern_classes": None if kern_classes is None else str(kern_classes),
        "output": str(output),
    }


def sweep_facts(
    path: Path,
    font_path: Path,
    spec: ResolvedSpec,
    tables_dir: Path | None,
    inputs: str,
    kern_classes: Path | None,
) -> Path:
    """Write the facts for `font_path` at `path` and return `path`: over the cells the program mints from the table under `tables_dir`, which must carry the stamp `inputs`, or none when it is None, and the kern assignment at `kern_classes`, or none when it is None, so a unit checks no kerned advance. Raises `SweepFactsRunError` with the program's message when it refuses."""
    ams_program.ensure_built()
    request = request_document(spec, tables_dir, inputs, font_path, kern_classes, Path(path))
    with tempfile.TemporaryDirectory() as scratch:
        asked = Path(scratch) / "request.json"
        asked.write_text(json.dumps(request) + "\n")
        process = subprocess.Popen(
            [
                *ams_program.command("build"),
                "sweep-facts",
                str(kernel_exec._spec_dump(spec)),
                str(asked),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        stdout, stderr = process.communicate(timeout=float(kernel_exec.TIMEOUT))
    if process.returncode != 0:
        raise SweepFactsRunError(stderr.strip().removeprefix("ams: "))
    assert json.loads(stdout)["format"] == ANSWER_FORMAT and not stderr, stderr
    return Path(path)
