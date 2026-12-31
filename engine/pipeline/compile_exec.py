"""Run the font compile and decode what it answers: `ams compile` (`engine/build-blood/compile.blood`, whose opening comment specifies the request and the answer, and `engine/build-blood/kern_compile.blood`, whose opening comment specifies them for a kern request). Every font this repository builds comes from that compile.

- A build and a `--kern-only` pass compile Senior Regular and Bold inside the after-tables run (`engine/pipeline/after_tables_exec.py`), whose request names the glyph files and the glyph-name map the whole Senior is compiled with as `font_data` lists them, and whose compile refusal is raised as `FontCompileError`.
- `request_document` writes a compile request from glyph records (`glyph_entries`), with the layout `compiled_layout` names or Departure Mono's for Mono (`departure_layout`). `kern_request` writes a kern request, which recompiles the rune kern lookups of fonts of this build, and `build_family.family_request` a family request, which makes Mono and Junior from the spec. `run` runs one request through the binary and decodes its answer.
- `build_font` compiles Senior from glyph records and a list of Quikscript feature statements, for the tests that compile a font of their own; `with_kern` gives a font with its rune kern lookups recompiled from a resolution of the kern records or a list of kern statements, for the review app's live kern preview (`kern_routes.with_live_kern`), without building the binary, waiting out a build that is relinking it, or running past `KERN_TIMEOUT_S`.

A request, a file or a font the binary refuses, its exit 1, raises `FontCompileError` with the binary's one-line message; a binary that is missing, gives no answer within `build_exec.TIMEOUT`, exits otherwise, or answers outside the specification raises `ams_program.RunError`.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, font_sources
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-compile-request/1"
KERN_REQUEST_FORMAT = "ams-compile-kern-request/1"
ANSWER_FORMAT = "ams-compile/1"
FONT_KEYS = ("style", "path", "glyphs", "bytes", "tables")
# How long `with_kern` waits for a kern request, which takes about 15 ms on the shipped Senior: a bound on a hung or overloaded run that keeps the review app's preview answering, not a measure of the run.
KERN_TIMEOUT_S = 5.0
# Departure Mono, whose glyphs Mono bundles and whose layout tables it takes (`engine/build-blood/departure.blood`).
DEPARTURE_MONO = Path("reference") / "DepartureMono-Regular.otf"


class FontCompileError(Exception):
    """The program refused a compile: its request, a file it reads, or the font it would write. The message is the binary's, one line."""


@dataclass(frozen=True)
class Compiled:
    """One compile's answer: each font written, `{"style", "path", "glyphs", "bytes", "tables"}`, Regular first."""

    fonts: tuple[dict[str, Any], ...]


def font_data(root: Path = REPO_ROOT) -> tuple[list[Path], Path]:
    """The glyph files the whole font is compiled with, in the order they merge, and the glyph-name map (`font_sources.font_data_paths`)."""
    *glyph_files, names = font_sources.font_data_paths(Path(root))
    return glyph_files, names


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


def glyph_entries(records: Iterable[Any]) -> list[dict[str, Any]]:
    """A request's `glyphs` from glyph records (`model.GlyphRecord`), in their order."""
    return [
        {
            "name": record.name,
            "bitmap": list(record.bitmap),
            "y_offset": record.y_offset,
            "advance_width": record.advance_width,
        }
        for record in records
    ]


def compiled_layout(features: Path | None) -> dict[str, Any]:
    """A request's `layout` for a layout the binary compiles: `features` is None for no Quikscript feature code, or the path of a file that holds it as a JSON list of statements (`engine/build-blood/fea_code.blood`)."""
    return {"compile": {"features": None if features is None else str(features)}}


def departure_layout(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Mono's `layout`: Departure Mono under `root`, whose glyphs Mono bundles and whose layout tables it takes."""
    return {"departure": str(Path(root) / DEPARTURE_MONO)}


def request_document(
    variant: str,
    glyphs: list[dict[str, Any]],
    *,
    variation_sequences: Mapping[int, Mapping[int, str]] | None,
    glyph_files: Sequence[Path] | None,
    glyph_names: Path,
    layout: Mapping[str, Any] | None,
    regular: Path,
    bold: Path | None,
) -> dict[str, Any]:
    """The compile request `engine/build-blood/compile.blood` reads: `variant` (`senior`, `junior` or `mono`), its `glyphs` (`glyph_entries`), each selector's sequences, the glyph files (None for a Senior of the runes alone) and the glyph-name map, the request's `layout` as it stands (`compiled_layout`, `departure_layout`, or None for no layout tables), and the paths of Regular and Bold."""
    return {
        "format": REQUEST_FORMAT,
        "variant": variant,
        "glyphs": glyphs,
        "variation_sequences": [
            [selector, [[base, glyph] for base, glyph in sorted(mapping.items())]]
            for selector, mapping in sorted((variation_sequences or {}).items())
        ],
        "glyph_files": None if glyph_files is None else [str(path) for path in glyph_files],
        "glyph_names": str(glyph_names),
        "layout": None if layout is None else dict(layout),
        "outputs": {"regular": str(regular), "bold": None if bold is None else str(bold)},
    }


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
    build: bool = True,
    timeout: float = build_exec.TIMEOUT,
    wait_for_relink: bool = True,
) -> Compiled:
    """Run `ams compile` over `request`, which it writes into a scratch directory removed when the run ends, and return its answer. With `build` the binary is built first (`ams_program.ensure_built`); without it the binary a build left runs, as the review server's routes run it. `timeout` bounds the run, and without `wait_for_relink` a build relinking the binary refuses the run at once (`ams_program.BusyError`), as does a binary that is not the one its sources build (`ams_program.StaleError`). Raises as the module docstring says."""
    if build:
        ams_program.ensure_built()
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


def build_font(
    glyphs: Mapping[Any, Any],
    code: Sequence[Any] | None,
    out_path: Path,
    *,
    glyph_files: Sequence[Path] | None = None,
    variation_sequences: Mapping[int, Mapping[int, str]] | None = None,
    bold_path: Path | None = None,
    root: Path = REPO_ROOT,
) -> Path:
    """Compile Senior from the glyph records `glyphs` (a mapping, its values in order, a later record of one name replacing an earlier one) and the Quikscript feature code `code`, a list of statements (`engine/build-blood/fea_code.blood`) or None for none, into `out_path`, with Bold at `bold_path` when one is given, and return `out_path`. `glyph_files` names the glyph files of the whole Senior (`font_data`), or None for a font of the runes alone; the glyph-name map is `root`'s. Raises as the module docstring says."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _files, names = font_data(root)
    with tempfile.TemporaryDirectory() as scratch:
        features = None
        if code is not None:
            features = Path(scratch) / "features.json"
            features.write_text(json.dumps(code))
        request = request_document(
            "senior",
            glyph_entries(glyphs.values()),
            variation_sequences=variation_sequences,
            glyph_files=glyph_files,
            glyph_names=names,
            layout=compiled_layout(features),
            regular=out_path,
            bold=bold_path,
        )
        run(request)
    return out_path


def with_kern(source: bytes, kern: Sequence[Any] | Mapping[str, Any]) -> bytes:
    """The font `source`, a Senior of this build, with its rune kern lookups recompiled from `kern`, the resolution of the kern records (`kern.lookup_document`) or a list of rune kern statements (empty for no kerned pair), and every other table as it stands (`engine/build-blood/kern_compile.blood`), through the binary a build left (`run` without `build`), within `KERN_TIMEOUT_S` and without waiting for a build that is relinking the binary. Raises as the module docstring says: `FontCompileError` for a font, a statement or a resolution the binary refuses, and `ams_program.RunError` for a binary that is missing, not the one its sources build (`ams_program.StaleError`), relinking (`ams_program.BusyError`), killed, or gives no answer in time."""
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
        run(kern_request([font], [output], given), build=False, timeout=KERN_TIMEOUT_S, wait_for_relink=False)
        return output.read_bytes()
