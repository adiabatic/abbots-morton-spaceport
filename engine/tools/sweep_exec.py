"""Run the shaping subcommands of `ams-sweep` (`engine/sweep-rs`), the Rust binary of the font-versus-settlement sweeps, which shapes with HarfBuzz at the version uharfbuzz bundles: `shape` and `harfbuzz-version`. Its `main.rs` lists the subcommands and what each reads and writes. The sweeps themselves run in the binary's driver (`engine/tools/sweep_run_exec.py`); the engine suite holds `shape` equal to uharfbuzz (`engine/test_compile_exec.py`). `engine/tools/sweep_binary.py` builds and spawns the binary for every caller, this one among them, under the binary's relink lock."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from pathlib import Path
from typing import NamedTuple

from engine.tools import sweep_binary


def harfbuzz_version() -> str:
    """The version of the HarfBuzz the binary links."""
    sweep_binary.ensure_built()
    return sweep_binary.run(["harfbuzz-version"]).decode().strip()


class _Spellings(dict[int, str]):
    """Each code point's spelling in `_texts_input`'s form, its hexadecimal digits and a space, made the first time `str.translate` asks for it."""

    def __missing__(self, codepoint: int) -> str:
        spelling = self[codepoint] = f"{codepoint:X} "
        return spelling


def _texts_input(texts: Sequence[str]) -> bytes:
    """The texts as the binary reads them, `shape`'s input: one text a line, its code points in hexadecimal separated by spaces. One `str.translate` spells a text, its last space giving way to the newline."""
    spellings = _Spellings()
    return "".join(text.translate(spellings)[:-1] + "\n" for text in texts).encode()


class ShapedSlot(NamedTuple):
    """One shaped slot as `ams-sweep shape` writes it: the fields uharfbuzz gives a slot less the glyph name, which is the font's glyph order at `gid`."""

    gid: int
    cluster: int
    x_advance: int
    x_offset: int
    y_offset: int


def shape(
    font_path: Path, texts: Sequence[str], features: Collection[str] = (), kern: bool = True
) -> list[list[ShapedSlot]]:
    """Shape each of `texts` over the font with the binary's HarfBuzz, with `features` on and, with `kern` False, `kern` off, as uharfbuzz shapes them at `MONOTONE_CHARACTERS`, and return each text's slots."""
    sweep_binary.ensure_built()
    arguments = ["shape", str(font_path), "-"]
    if features:
        arguments.append(f"--features={','.join(sorted(features))}")
    if not kern:
        arguments.append("--no-kern")
    lines = sweep_binary.run(arguments, _texts_input(texts)).decode().split("\n")[:-1]
    if len(lines) != len(texts):
        raise sweep_binary.SweepRunError(f"shape returned {len(lines)} lines for {len(texts)} texts")
    return [
        [ShapedSlot(*(int(field) for field in slot.split(":"))) for slot in line.split("\t") if slot]
        for line in lines
    ]
