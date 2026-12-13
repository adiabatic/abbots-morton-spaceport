"""Run the build crate's read-back, `ams-build readback` (`engine/build-rs/src/readback.rs`, whose module docs specify the request and the answer), and decode what it answers. Nothing in a build runs it: a build runs `readback.verify_font` and `glyph_facts.publish`, and `engine/tools/readback_parity.py` holds the two equal.

`request_document` writes the request: the compiled Regular, the Bold beside it or none, the emission's plan file (`ams-emit-plan/1`), the glyph chain's variation sequences, and, for the glyph-facts sidecar's coverage check, the sidecar's text and the spec's runes. `run` runs the binary over it and returns the answer (`Answer`): the text of `readback_summary.json`, the report it holds, and the coverage check's `GlyphFactsError` message or None. A request the binary refuses, and a font or plan its reader refuses, raise `ReadbackRunError` with the binary's message.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes

FORMAT = "ams-readback/1"
ANSWER_KEYS = ("format", "summary", "coverage")


class ReadbackRunError(build_exec.RunError):
    """The binary refused the request, the plan or the font, with the message it gave."""


@dataclass(frozen=True)
class Answer:
    """One run's answer: the summary text, the report decoded from it, the coverage check's message, and the binary's peaks."""

    summary: str
    report: dict[str, Any]
    coverage: str | None
    peaks: ReapedPeaks


def request_document(
    font: Path | str,
    plan: Path | str,
    *,
    bold: Path | str | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    coverage: tuple[str, Iterable[str]] | None = None,
) -> dict[str, Any]:
    """The request over `font`, `plan` (a plan file's path), `bold`, the variation sequences in their order, and `coverage`, the sidecar's text and the runes, or None for no coverage check."""
    return {
        "format": FORMAT,
        "font": str(font),
        "bold": None if bold is None else str(bold),
        "plan": str(plan),
        "variation_sequences": [
            [selector, [[base, glyph] for base, glyph in mapping.items()]]
            for selector, mapping in (variation_sequences or {}).items()
        ],
        "coverage": None if coverage is None else {"facts": coverage[0], "runes": list(coverage[1])},
    }


def decode(stdout: bytes, peaks: ReapedPeaks) -> Answer:
    """Read the answer line, refusing one of another shape."""
    answer = json.loads(stdout)
    if not isinstance(answer, dict) or tuple(answer) != ANSWER_KEYS or answer["format"] != FORMAT:
        raise build_exec.RunError(f"readback answered what readback.rs does not specify: {stdout[:200]!r}")
    summary, coverage = answer["summary"], answer["coverage"]
    if not isinstance(summary, str) or not (coverage is None or isinstance(coverage, str)):
        raise build_exec.RunError(
            f"readback answered a summary or coverage of another shape: {stdout[:200]!r}"
        )
    return Answer(summary, json.loads(summary), coverage, peaks)


def run(request: Mapping[str, Any]) -> Answer:
    """Run the binary over `request` and decode its answer. Raises `ReadbackRunError` for a refusal (exit 1) and `build_exec.RunError` for any other failure."""
    build_exec.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        process = build_exec.spawn(["readback", str(path)], stdin=subprocess.DEVNULL)
        drained: dict[str, bytes] = {}

        def drain(name: str, stream) -> None:
            drained[name] = stream.read()

        readers = [
            threading.Thread(target=drain, args=(name, stream), daemon=True)
            for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
        ]
        try:
            for reader in readers:
                reader.start()
            for reader in readers:
                reader.join()
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
    errors = drained["stderr"].decode(errors="replace").strip()
    if process.returncode == 1:
        raise ReadbackRunError(errors.removeprefix("ams-build: "))
    if process.returncode != 0:
        raise build_exec.RunError(f"the build binary exited {process.returncode} on readback: {errors}")
    return decode(drained["stdout"], peaks)
