"""The fonts the tests compile of their own, with `ams compile` (`engine/build-blood/compile.blood`, whose opening comment specifies the request and the answer), from glyph records and Quikscript feature code they make. A build compiles its Senior in its own process (`ams build`). A request, a file or a font the program refuses, its exit 1, raises `FontCompileError` with its one-line message; a program that is missing, exits otherwise, or answers outside the specification raises `ams_program.RunError`."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.pipeline import font_sources
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parents[2]
REQUEST_FORMAT = "ams-compile-request/1"
ANSWER_FORMAT = "ams-compile/1"
FONT_KEYS = ("style", "path", "glyphs", "bytes", "tables")


class FontCompileError(Exception):
    """The program refused a compile: its request, a file it reads, or the font it would write. The message is the binary's, one line."""


@dataclass(frozen=True)
class Compiled:
    """One compile's answer: each font written, `{"style", "path", "glyphs", "bytes", "tables"}`, Regular first."""

    fonts: tuple[dict[str, Any], ...]


def _refuse(what: str, value: object) -> ams_program.RunError:
    return ams_program.RunError(
        f"the program answered {what} that is not what compile.blood specifies: {value!r:.200}"
    )


def decode_answer(stdout: bytes) -> Compiled:
    """Decode one `ams-compile/1` answer, refusing anything `engine/build-blood/compile.blood` does not write."""
    text = stdout.decode()
    if text.count("\n") != 1 or not text.endswith("\n"):
        raise _refuse("an answer", text[:200])
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as error:
        raise ams_program.RunError(
            f"the program answered compile with text that is not JSON: {error}"
        ) from None
    if (
        not isinstance(answer, dict)
        or tuple(answer) != ("format", "fonts")
        or answer["format"] != ANSWER_FORMAT
    ):
        raise _refuse("an answer", answer)
    fonts = answer["fonts"]
    if not isinstance(fonts, list):
        raise _refuse("fonts", fonts)
    for font in fonts:
        if not isinstance(font, dict) or tuple(font) != FONT_KEYS:
            raise _refuse("a font", font)
    return Compiled(tuple(fonts))


def font_data(root: Path = REPO_ROOT) -> tuple[list[Path], Path]:
    """The glyph files the whole font is compiled with, in the order they merge, and the glyph-name map (`font_sources.font_data_paths`)."""
    *glyph_files, names = font_sources.font_data_paths(Path(root))
    return glyph_files, names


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
    """The compile request `engine/build-blood/compile.blood` reads: `variant` (`senior`, `junior` or `mono`), its `glyphs` (`glyph_entries`), each selector's sequences, the glyph files (None for a Senior of the runes alone) and the glyph-name map, the request's `layout` as it stands (`compiled_layout`, or None for no layout tables), and the paths of Regular and Bold."""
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


def run(request: Mapping[str, Any]) -> Compiled:
    """Build the program when its sources have moved, and compile `request`, which it writes into a scratch directory removed when the run ends, and return the answer. Raises as the module docstring says."""
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "request.json"
        path.write_text(json.dumps(request) + "\n")
        finished = ams_program.invoke("build", ["compile", str(path)])
    errors = finished.stderr.decode(errors="replace")
    if finished.returncode == 1:
        raise FontCompileError(errors.strip().removeprefix(ams_program.ERROR_PREFIX))
    if finished.returncode != 0:
        raise ams_program.RunError(f"the program exited {finished.returncode} on compile: {errors.strip()}")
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
    """Compile Senior from the glyph records `glyphs` (a mapping, its values in order, a later record of one name replacing an earlier one) and the Quikscript feature code `code`, a list of statements (`engine/build-blood/fea_code.blood`) or None for none, into `out_path`, with Bold at `bold_path` when one is given, and return `out_path`. `glyph_files` names the glyph files of the whole Senior (`font_data`), or None for a font of the runes alone; the glyph-name map is `root`'s."""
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


def _orthodox_letter_or_digit(codepoint: int | None) -> bool:
    """An ASCII or Latin letter or digit, as `is_orthodox_letter_or_digit` in `engine/build-blood/junior.blood` takes one."""
    if codepoint is None:
        return False
    in_latin_range = (
        0x30 <= codepoint <= 0x39
        or 0x41 <= codepoint <= 0x5A
        or 0x61 <= codepoint <= 0x7A
        or 0xC0 <= codepoint <= 0x24F
        or 0x1E00 <= codepoint <= 0x1EFF
    )
    return in_latin_range and chr(codepoint).isalnum()


def _code_point(name: str, glyph_names: dict[str, int]) -> int | None:
    """The code point the glyph name `name` stands for: a one-character name's character, `uniXXXX`'s and `uXXXXX`'s, or the glyph-name map's."""
    if len(name) == 1:
        return ord(name)
    for prefix, length in (("uni", 7), ("u", 6)):
        if name.startswith(prefix) and len(name) == length:
            try:
                return int(name[len(prefix) :], 16)
            except ValueError:
                break
    return glyph_names.get(name)


def midword_glyphs(root: Path = REPO_ROOT) -> tuple[str, ...]:
    """The namer dot's mid-word glyphs the glyph files of the checkout `root` give (`font_data`), as the font builder takes them for a build (`midword_glyphs` in `engine/build-blood/junior.blood`), for the tests that compile the whole font: every glyph name the proportional fonts hold whose code point is an ASCII or Latin letter or digit, sorted. A key that ends in `.prop`, or holds `.prop.`, names its glyph less that `.prop`, and a plain key whose name such a key takes is left out. engine/test_build_family.py holds them to the font builder's."""
    glyph_files, names_path = font_data(root)
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    keys = {
        key
        for path in glyph_files
        for document in yaml.load_all(path.read_text(), Loader=loader)
        for key in (document or {}).get("glyphs") or {}
    }
    names = {f"{key}.".replace(".prop.", ".", 1)[:-1] for key in keys}
    glyph_names = yaml.load(names_path.read_text(), Loader=loader)
    return tuple(sorted(name for name in names if _orthodox_letter_or_digit(_code_point(name, glyph_names))))
