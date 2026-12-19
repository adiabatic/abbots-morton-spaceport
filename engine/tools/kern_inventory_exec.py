"""Run the kern inventory in the build binary, `ams-build kern-inventory` (`engine/build-rs/src/kern_inventory.rs`, whose module doc specifies the request, the run, the answer and its errors), and its position check in the sweep binary, `ams-sweep check-inventory` (`engine/sweep-rs/src/check_inventory.rs`), beside `engine/pipeline/kern_inventory.py`'s `write_inventory`, which a build runs. Its callers are `engine/tools/kern_inventory_parity.py`, which holds the two to each other, and the engine suite's `engine/test_kern_inventory_parity.py`.

`request_document` writes the request: the glyph chain's (`glyph_chain_exec.request_document`, every output null and nothing answered) under its own format, with the inventory section: the Manual pages (`kern_inventory.MANUAL_PAGES` under a repository root), the glyph-name map the font compile reads, the inventory's path and, for a caller that checks the document before it puts it in place, a staging path. `run` hands the binary the spec's dump (`kernel_exec._spec_dump`), the request and any canned answers (`kernel_io.settle_answers_json`), each written into a scratch directory it removes when it ends, with the settlement mode flags (`kernel_exec.settlement_flags`), and reaps the process with its peaks (`peak_rss.reap_peaks_bytes`). `decode` reads the answer, raising each refusal as `kern_inventory.build_inventory` raises it: `kern.KernInternalError`, then a configuration mismatch (`kern._check_configs`) and `kern.KernError`, then `kern_inventory.KernInventoryError`. `check_positions` runs the sweep binary's check over a written inventory and returns its problems, each in `kern_inventory.check_positions`' words.

`write_inventory` puts the three together as `kern_inventory.write_inventory` does for a build: the binary keeps an inventory already stamped for these tables and pages, and otherwise builds one; given the compiled font, it has the binary write the document to a staging file, checks every text against HarfBuzz there and raises `KernInventoryError` as `write_inventory` raises it before anything is put in place, and then puts it in place with `output_sink.replace_output(…, keep_if_equal=True)`; without a font the binary puts it in place itself.

The binary's exit 1, a refusal of its input, raises `KernInventoryRunError` with its message; an answer outside the specification, a usage error and any other failure raise it too, naming what was wrong.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import (
    build_exec,
    glyph_chain_exec,
    kern,
    kern_inventory,
    kernel_exec,
    kernel_io,
    output_sink,
)
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools import sweep_binary
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-kern-inventory-request/1"
ANSWER_FORMAT = "ams-kern-inventory-answer/1"
CHECK_FORMAT = "ams-inventory-check/1"
# The glyph-name map the font compile reads (`font_assembly.load_postscript_glyph_names`), which types each kern glyph.
GLYPH_NAMES = REPO_ROOT / "postscript_glyph_names.yaml"
# What the binary did with a built document: as `output_sink` counts a write, or written to the staging path.
FILES = ("changed", "written", "kept", "staged")
ERROR_PREFIX = "ams-build: "


class KernInventoryRunError(build_exec.RunError):
    """The binary refused its input (its exit 1), with its message, or answered or failed other than its module doc specifies."""


@dataclass(frozen=True)
class Answer:
    """A decoded answer for an inventory kept or built: whether the target was kept, and for a built one the counts `kern_inventory.InventoryOutcome` carries and what the binary did with the document (`FILES`)."""

    kept: bool
    texts: int = 0
    pairs: int = 0
    settled: int = 0
    sources: Mapping[str, int] = field(default_factory=dict)
    file: str | None = None

    def outcome(self, resident: int | None) -> kern_inventory.InventoryOutcome:
        """The outcome `write_inventory` returns for this answer, with the binary's resident peak."""
        if self.kept:
            return kern_inventory.InventoryOutcome(kept=True)
        return kern_inventory.InventoryOutcome(
            kept=False,
            texts=self.texts,
            pairs=self.pairs,
            sources=dict(self.sources),
            settled=self.settled,
            resident=resident,
        )


@dataclass(frozen=True)
class Ran:
    """One run of the binary: its stdout, its stderr (its `[t]` lines when asked for them, nothing otherwise) and its peaks."""

    stdout: bytes
    stderr: str
    peaks: ReapedPeaks


def request_document(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    target: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    staging: Path | None = None,
    repo_root: Path = REPO_ROOT,
    glyph_names: Path = GLYPH_NAMES,
) -> dict[str, Any]:
    """The request over `configs`' tables under `tables_dir`, stamped `inputs`, for the inventory at `target`, as the module docstring says: the Manual pages under `repo_root`, the glyph-name map `glyph_names`, and `staging` where the binary writes a built document in place of `target`, or None for the binary to put it at `target` itself."""
    document = glyph_chain_exec.request_document(
        spec, tables_dir, configs, inputs, namer_dots=namer_dots, allow=()
    )
    document["format"] = REQUEST_FORMAT
    document["inventory"] = {
        "pages": [
            {"name": name, "path": str(Path(repo_root) / name)} for name in kern_inventory.MANUAL_PAGES
        ],
        "glyph_names": str(glyph_names),
        "target": str(target),
        "staging": None if staging is None else str(staging),
    }
    return document


def run(
    spec: ResolvedSpec,
    request: Mapping[str, Any],
    *,
    answers: Iterable[kernel_io.SettleAnswer] | None = None,
    unlisted: str = "refused",
    modes: kernel_exec.SettlementModes | None = None,
    timings: bool = False,
    echo: bool = False,
) -> Ran:
    """Run the binary on `spec` and `request` and return what it wrote (`Ran`): with `answers`, settling from them (`kernel_io.settle_answers_json`, a text they do not list answered as `unlisted` says), and otherwise through the kernel in `modes`, the process's own mode set when None; `timings` asks for its `[t]` lines and `echo` for the kern request it builds (`--kern-request`) in place of the answer. Raises `KernInventoryRunError` for an exit other than 0, with the binary's message for its exit 1, and for stderr on a clean exit unasked for."""
    build_exec.ensure_built()
    dump = kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory() as scratch:
        request_path = Path(scratch) / "request.json"
        request_path.write_text(json.dumps(request) + "\n")
        arguments = ["kern-inventory", str(dump), str(request_path), *kernel_exec.settlement_flags(modes)]
        if answers is not None:
            answers_path = Path(scratch) / "answers.json"
            answers_path.write_text(kernel_io.settle_answers_json(answers, unlisted=unlisted) + "\n")
            arguments.append(f"--settle-answers={answers_path}")
        if timings:
            arguments.append("--timings")
        if echo:
            arguments.append("--kern-request")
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
        raise KernInventoryRunError(errors.strip().removeprefix(ERROR_PREFIX))
    if process.returncode != 0:
        raise KernInventoryRunError(
            f"the build binary exited {process.returncode} on kern-inventory: {errors.strip()}"
        )
    if errors and not timings:
        raise KernInventoryRunError(
            f"the build binary wrote to stderr on a clean kern-inventory exit: {errors.strip()}"
        )
    return Ran(drained["stdout"], errors, peaks)


def _refuse(stdout: bytes) -> KernInventoryRunError:
    return KernInventoryRunError(
        f"kern-inventory answered {stdout[:200]!r} where one kept, built, issues, internal or inventory_error line was asked for"
    )


def decode(stdout: bytes, spec: ResolvedSpec, configs: Sequence[str]) -> Answer:
    """The answer of a run over `configs`' tables, or the refusal it carries raised as the module docstring says. An answer outside the specification raises `KernInventoryRunError`."""
    try:
        answer = json.loads(stdout)
    except UnicodeDecodeError, json.JSONDecodeError:
        raise _refuse(stdout) from None
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1] or not isinstance(answer, dict):
        raise _refuse(stdout)
    if answer.pop("format", None) != ANSWER_FORMAT:
        raise _refuse(stdout)
    keys = set(answer)
    if keys == {"internal"} and isinstance(answer["internal"], str):
        raise kern.KernInternalError(answer["internal"])
    if keys == {"issues", "configs"}:
        found_configs, issues = kernel_exec._issues_of(answer, "kern-inventory")
        kern._check_configs(spec, dict.fromkeys(configs), found_configs)
        raise kern.KernError(issues)
    if keys == {"inventory_error"} and isinstance(answer["inventory_error"], str):
        raise kern_inventory.KernInventoryError(answer["inventory_error"])
    if answer == {"state": "kept"}:
        return Answer(kept=True)
    if keys != {"state", "texts", "pairs", "settled", "sources", "file"} or answer["state"] != "built":
        raise _refuse(stdout)
    counts = [answer[key] for key in ("texts", "pairs", "settled")]
    sources = answer["sources"]
    if (
        not all(type(count) is int and count >= 0 for count in counts)
        or not isinstance(sources, dict)
        or not all(type(count) is int and count > 0 for count in sources.values())
        or sum(sources.values()) != answer["pairs"]
        or answer["file"] not in FILES
    ):
        raise _refuse(stdout)
    return Answer(
        kept=False,
        texts=answer["texts"],
        pairs=answer["pairs"],
        settled=answer["settled"],
        sources=sources,
        file=answer["file"],
    )


def check_positions(
    font: Path, inventory: Path, copies: Mapping[str, str], overlay: Iterable[str]
) -> list[str]:
    """The sweep binary's position check of the inventory at `inventory` over `font`, with each letter's ss10 copy `copies` and the overlay configurations `overlay`: each text HarfBuzz sets otherwise than the inventory says, in `kern_inventory.check_positions`' words. Raises `sweep_binary.SweepRunError` for the binary's failure and `KernInventoryRunError` for an answer outside its specification."""
    sweep_binary.ensure_built()
    overlays = list(overlay)
    with tempfile.TemporaryDirectory() as scratch:
        copies_path = Path(scratch) / "copies.json"
        copies_path.write_text(json.dumps(dict(copies)) + "\n")
        arguments = ["check-inventory", str(font), str(inventory), f"--copies={copies_path}"]
        if overlays:
            arguments.append(f"--overlay={','.join(overlays)}")
        stdout = sweep_binary.run(arguments)
    try:
        answer = json.loads(stdout)
    except UnicodeDecodeError, json.JSONDecodeError:
        answer = None
    if (
        not isinstance(answer, dict)
        or answer.keys() != {"format", "texts", "problems"}
        or answer["format"] != CHECK_FORMAT
        or type(answer["texts"]) is not int
        or not isinstance(answer["problems"], list)
        or not all(isinstance(problem, str) for problem in answer["problems"])
    ):
        raise KernInventoryRunError(f"check-inventory answered {stdout[:200]!r}, which is no position check")
    return answer["problems"]


def disagreement(problems: Sequence[str], font: Path) -> kern_inventory.KernInventoryError:
    """The error `kern_inventory.write_inventory` raises for texts HarfBuzz sets otherwise than the inventory says."""
    return kern_inventory.KernInventoryError(
        f"{len(problems)} kern inventory text(s) disagree with HarfBuzz on {font} with kern off: "
        + "; ".join(problems[:3])
    )


def write_inventory(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    font_path: Path | None = None,
    *,
    namer_dots: Mapping[CellId, GlyphRecord] | None = None,
    repo_root: Path = REPO_ROOT,
    glyph_names: Path = GLYPH_NAMES,
    answers: Iterable[kernel_io.SettleAnswer] | None = None,
    unlisted: str = "refused",
    modes: kernel_exec.SettlementModes | None = None,
) -> kern_inventory.InventoryOutcome:
    """Write `kern-inventory.json` under `out_dir` over `configs`' tables under `tables_dir`, stamped `inputs`, as the module docstring says, and return what it did as `kern_inventory.write_inventory` returns it. `namer_dots` defaults to the build's (`run_build.namer_dot_glyphs`)."""
    if namer_dots is None:
        from engine.pipeline import run_build

        namer_dots = run_build.namer_dot_glyphs()
    target = Path(out_dir) / kern_inventory.KERN_INVENTORY_JSON
    with tempfile.TemporaryDirectory() as scratch:
        staging = None if font_path is None else Path(scratch) / kern_inventory.KERN_INVENTORY_JSON
        request = request_document(
            spec,
            tables_dir,
            configs,
            inputs,
            target,
            namer_dots=namer_dots,
            staging=staging,
            repo_root=repo_root,
            glyph_names=glyph_names,
        )
        ran = run(spec, request, answers=answers, unlisted=unlisted, modes=modes)
        answer = decode(ran.stdout, spec, configs)
        if answer.kept:
            return answer.outcome(None)
        if font_path is not None and staging is not None:
            problems = check_positions(
                font_path, staging, kern_inventory.letter_copies(spec), kern.overlay_configs(spec)
            )
            if problems:
                raise disagreement(problems, font_path)
            output_sink.replace_output(target, source=staging, keep_if_equal=True)
    return answer.outcome(ran.peaks.resident)
