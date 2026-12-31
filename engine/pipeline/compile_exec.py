"""Recompile a font's rune kern lookups for the review app's live kern preview (`with_kern`), and decode what a compile answers: `ams compile` (`engine/build-blood/compile.blood`, whose opening comment specifies the answer, and `engine/build-blood/kern_compile.blood`, whose opening comment specifies a kern request). `with_kern` (`kern_routes.with_live_kern` calls it) takes a resolution of the kern records or a list of kern statements, and neither builds the program, nor waits out a build that is relinking it, nor runs past `KERN_TIMEOUT_S`. `decode_answer` also decodes what `ams fonts` answers for the Mono and Junior it makes from a checkout (`build_fonts.build_mono_and_junior`).

A build compiles its Senior in its own process (`ams build`). A request, a file or a font the program refuses, its exit 1, raises `FontCompileError` with its one-line message; a program that is missing, gives no answer in time, exits otherwise, or answers outside the specification raises `ams_program.RunError`.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec
from engine.tools import ams_program

KERN_REQUEST_FORMAT = "ams-compile-kern-request/1"
ANSWER_FORMAT = "ams-compile/1"
FONT_KEYS = ("style", "path", "glyphs", "bytes", "tables")
# How long `with_kern` waits for a kern request, which takes about 15 ms on the shipped Senior: a bound on a hung or overloaded run that keeps the review app's preview answering, not a measure of the run.
KERN_TIMEOUT_S = 5.0


class FontCompileError(Exception):
    """The program refused a compile: its request, a file it reads, or the font it would write. The message is the binary's, one line."""


@dataclass(frozen=True)
class Compiled:
    """One compile's answer: each font written, `{"style", "path", "glyphs", "bytes", "tables"}`, Regular first."""

    fonts: tuple[dict[str, Any], ...]


def _refuse(what: str, value: object) -> ams_program.RunError:
    return ams_program.RunError(
        f"the build binary answered {what} that is not what compile.blood specifies: {value!r:.200}"
    )


def _fonts(value: object) -> tuple[dict[str, Any], ...]:
    if not isinstance(value, list):
        raise _refuse("fonts", value)
    for font in value:
        if not isinstance(font, dict) or tuple(font) != FONT_KEYS:
            raise _refuse("a font", font)
    return tuple(value)


def kern_request(
    sources: Sequence[Path], outputs: Sequence[Path], kern: Path | Mapping[str, Any] | None
) -> dict[str, Any]:
    """The kern request `engine/build-blood/kern_compile.blood` reads, over `sources` (Regular, then Bold) written at `outputs`, with the rune kern code at the path `kern`, a JSON list of statements, the resolution `kern` (`kern.lookup_document`), or None for no kerned pair."""
    fonts: dict[str, Any] = {"regular": None, "bold": None}
    for style, source, output in zip(("regular", "bold"), sources, outputs):
        fonts[style] = {"source": str(source), "output": str(output)}
    return {
        "format": KERN_REQUEST_FORMAT,
        "fonts": fonts,
        "kern": str(kern) if isinstance(kern, Path) else kern,
    }


def decode_answer(stdout: bytes) -> Compiled:
    """Decode one `ams-compile/1` answer, refusing anything `engine/build-blood/compile.blood` does not write."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as error:
        raise ams_program.RunError(
            f"the build binary answered compile with text that is not JSON: {error}"
        ) from None
    if (
        not isinstance(answer, dict)
        or tuple(answer) != ("format", "fonts")
        or answer["format"] != ANSWER_FORMAT
    ):
        raise _refuse("an answer", answer)
    return Compiled(_fonts(answer["fonts"]))


def run(
    request: Mapping[str, Any],
    *,
    timeout: float = build_exec.TIMEOUT,
    wait_for_relink: bool = True,
) -> Compiled:
    """Run `ams compile` over `request`, which it writes into a scratch directory removed when the run ends, and return its answer. The program a build left runs, and this builds none. `timeout` bounds the run, and without `wait_for_relink` a build relinking the program refuses the run at once (`ams_program.BusyError`), as does a program that is not the one its sources build (`ams_program.StaleError`). Raises as the module docstring says."""
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        finished = build_exec.invoke(["compile", str(path)], timeout=timeout, wait_for_relink=wait_for_relink)
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise FontCompileError(errors.strip().removeprefix("ams: "))
    if finished.returncode != 0:
        raise ams_program.RunError(
            f"the build binary exited {finished.returncode} on compile: {errors.strip()}"
        )
    if errors:
        raise _refuse("on stderr", errors)
    return decode_answer(finished.stdout)


def with_kern(source: bytes, kern: Sequence[Any] | Mapping[str, Any]) -> bytes:
    """The font `source`, a Senior of this build, with its rune kern lookups recompiled from `kern`, the resolution of the kern records (`kern.lookup_document`) or a list of rune kern statements (empty for no kerned pair), and every other table as it stands (`engine/build-blood/kern_compile.blood`), through the program a build left, within `KERN_TIMEOUT_S` and without waiting for a build that is relinking the binary. Raises as the module docstring says: `FontCompileError` for a font, a statement or a resolution the binary refuses, and `ams_program.RunError` for a binary that is missing, not the one its sources build (`ams_program.StaleError`), relinking (`ams_program.BusyError`), killed, or gives no answer in time."""
    with tempfile.TemporaryDirectory() as scratch:
        directory = Path(scratch)
        font, output = directory / "source.otf", directory / "kerned.otf"
        font.write_bytes(source)
        given: Path | Mapping[str, Any] | None = None
        if isinstance(kern, Mapping):
            given = kern
        elif kern:
            given = directory / "kern.json"
            given.write_text(json.dumps(kern))
        run(kern_request([font], [output], given), timeout=KERN_TIMEOUT_S, wait_for_relink=False)
        return output.read_bytes()
