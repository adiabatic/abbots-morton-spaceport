"""Run the sweep facts in the build binary, `ams-build sweep-facts` (`engine/build-rs/src/sweep_facts.rs`, whose module doc specifies the request, the facts, the answer and its errors): the facts file every `ams-sweep sweep-font` unit reads for a font. gate:conform's sweep and `make conform-deep` write it through `sweep_run_exec.facts_written` before the sweep driver starts, and the sweep crate's fixture writer (`engine/sweep-rs/tests/fixtures/make_sweep_mini.py`) and the build crate's (`engine/build-rs/tests/fixtures/make_sweep_facts_fixtures.py`) write theirs with it.

`request_document` writes the request: the glyph chain's `inputs`, `tables` and `cosmetic` fields as `glyph_chain_exec.request_document` writes them (`tables_field`, `cosmetic_field`, which `engine/test_sweep_boundary.py` holds to the glyph chain's request), the font, the kern assignment's path or None, and where the facts go. `run` hands the binary the spec's dump (`kernel_exec._spec_dump`) and the request, written into a scratch directory it removes when it ends, and reaps the process with its peaks (`peak_rss.reap_peaks_bytes`); `decode` reads the answer. `sweep_facts` puts the three together.

The binary's exit 1, a refusal of its input, raises `SweepFactsRunError` with its message; an answer outside the specification, a usage error, a binary that does not build or start and any other failure raise it too, naming what was wrong, so a caller handles one error for every way the facts are not written. The module is gate-side code (`fingerprint.GATE_SIDE_CODE_MODULES`), in the run_build skip key and the sweeps' keys (`artifact_cycle.SWEEP_CODE_FILES`) and out of the tables' stamp.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, every_set, kernel_exec, table
from engine.pipeline.model import ResolvedSpec
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REQUEST_FORMAT = "ams-sweep-facts-request/1"
ANSWER_FORMAT = "ams-sweep-facts-answer/1"
ERROR_PREFIX = "ams-build: "


class SweepFactsRunError(build_exec.RunError):
    """The binary refused its input (its exit 1), with its message, did not build or start, or answered or failed other than its module doc specifies."""


@dataclass(frozen=True)
class Answer:
    """A decoded answer: the font's glyph count and the minted cells' count."""

    glyphs: int
    cells: int


@dataclass(frozen=True)
class Ran:
    """One run of the binary: its stdout, its stderr (its `[t]` lines when asked for them, nothing otherwise) and its peaks."""

    stdout: bytes
    stderr: str
    peaks: ReapedPeaks


def tables_field(tables_dir: Path, configs: Sequence[str]) -> list[dict[str, str]]:
    """The glyph chain's `tables`: each configuration's windows head, head file and join table under `tables_dir`, as `glyph_chain_exec.request_document` names them."""
    tables_dir = Path(tables_dir)
    return [
        {
            "config": config,
            "head": str(table.windows_head_path(tables_dir, config)),
            "head_file": str(table.windows_head_file(tables_dir, config)),
            "joins": str(tables_dir / f"joins-{config}.tsv"),
        }
        for config in configs
    ]


def cosmetic_field(spec: ResolvedSpec) -> dict[str, list[dict[str, Any]]]:
    """The glyph chain's `cosmetic`: each modeled rune's `cosmetic:` records, a rune with none left out, as `glyph_chain_exec.request_document` writes them."""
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
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    font: Path,
    kern_classes: Path | None,
    output: Path,
) -> dict[str, Any]:
    """The request for the facts of `font` at `output`, over `configs`' tables under `tables_dir`, with `every-set`'s after them where a build over them makes it (`every_set.tables`), since the font then holds cells only a combination of the stylistic sets reaches, all stamped `inputs` and the kern assignment at `kern_classes` (None for none), as the module docstring says."""
    return {
        "format": REQUEST_FORMAT,
        "inputs": inputs,
        "tables": tables_field(tables_dir, every_set.tables(configs)),
        "cosmetic": cosmetic_field(spec),
        "font": str(font),
        "kern_classes": None if kern_classes is None else str(kern_classes),
        "output": str(output),
    }


@contextmanager
def _starting() -> Iterator[None]:
    """Raise what keeps the binary from starting, `build_exec`'s errors or the system's as the binary is built, its input written or its process spawned, as `SweepFactsRunError` with its message."""
    try:
        yield
    except (build_exec.CompileError, build_exec.RunError, OSError) as error:
        raise SweepFactsRunError(str(error)) from None


def run(spec: ResolvedSpec, request: Mapping[str, Any], *, timings: bool = False) -> Ran:
    """Run the binary on `spec` and `request` and return what it wrote (`Ran`), `timings` asking for its `[t]` lines. Raises `SweepFactsRunError` for a binary that does not build or start, for input that cannot be written, for an exit other than 0, with the binary's message for its exit 1, and for stderr on a clean exit unasked for."""
    with _starting():
        build_exec.ensure_built()
        dump = kernel_exec._spec_dump(spec)
        directory = tempfile.TemporaryDirectory()
    with directory as scratch:
        request_path = Path(scratch) / "request.json"
        with _starting():
            request_path.write_text(json.dumps(request) + "\n")
        arguments = ["sweep-facts", str(dump), str(request_path)]
        if timings:
            arguments.append("--timings")
        with _starting():
            process = build_exec.spawn(arguments, stdin=subprocess.DEVNULL)
        drained: dict[str, bytes] = {}

        def drain(name: str, stream) -> None:
            drained[name] = stream.read()

        threads = [
            threading.Thread(target=drain, args=(name, stream), daemon=True)
            for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
        ]
        try:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
    errors = drained["stderr"].decode(errors="replace")
    if process.returncode == 1:
        raise SweepFactsRunError(errors.strip().removeprefix(ERROR_PREFIX))
    if process.returncode != 0:
        raise SweepFactsRunError(
            f"the build binary exited {process.returncode} on sweep-facts: {errors.strip()}"
        )
    if errors and not timings:
        raise SweepFactsRunError(
            f"the build binary wrote to stderr on a clean sweep-facts exit: {errors.strip()}"
        )
    return Ran(drained["stdout"], errors, peaks)


def decode(stdout: bytes) -> Answer:
    """The answer, or `SweepFactsRunError` for one outside the specification."""
    refused = SweepFactsRunError(f"sweep-facts answered {stdout[:200]!r} where one answer line was asked for")
    try:
        answer = json.loads(stdout)
    except UnicodeDecodeError, json.JSONDecodeError:
        raise refused from None
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1] or not isinstance(answer, dict):
        raise refused
    if list(answer) != ["format", "glyphs", "cells"] or answer["format"] != ANSWER_FORMAT:
        raise refused
    counts = (answer["glyphs"], answer["cells"])
    if not all(isinstance(count, int) and not isinstance(count, bool) and count >= 0 for count in counts):
        raise refused
    return Answer(*counts)


def sweep_facts(
    path: Path,
    font_path: Path,
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    kern_classes: Path | None,
) -> Path:
    """Write the facts file `sweep-font` reads for `font_path` at `path` through the binary and return `path`: over the cells the binary mints from `configs`' tables under `tables_dir`, which must carry the stamp `inputs`, and the kern assignment at `kern_classes`, or none when it is None, so the sweep checks no kerned advance."""
    path = Path(path)
    request = request_document(spec, tables_dir, configs, inputs, font_path, kern_classes, path)
    decode(run(spec, request).stdout)
    return path
