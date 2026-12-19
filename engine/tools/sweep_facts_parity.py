"""Hold the sweep facts in the build binary (`ams-build sweep-facts`, through `engine/tools/sweep_facts_exec.py`) to the Python they stand beside, `sweep_exec.sweep_facts` over the glyphs `run_build.mint_cell_glyphs` mints and the kern sides `conform.load_kern_sides` reads: over the same tables, font and kern assignment, the two write the same facts byte for byte.

`python_facts` mints and writes the facts as the conformance gate does (`run_build_gates.run_font_conformance` and `_sweep`: every configuration's table read from its head as `run_build.serialized_tables` reads it, through `table.read_windows_head`, and held to the stamp the request names), and `rust_facts` runs the binary over the same directory; each returns the bytes it wrote, its wall time and, for the binary, its process's resident peak. `font_half` runs both over a font alone (no table, no kern assignment), which compares the glyph order, the advances and the outline classes over any font the build crate's compile wrote, and gives the binary's refusal of any other.

`uv run python -m engine.tools.sweep_facts_parity --build <dir> --out <dir> [--fonts <path>…]` runs the comparisons over a build directory, a copy of `engine/out/build` (it reads the tables, `Senior-Regular.otf` and `kern-classes.json` there and writes only under `--out`), with the rune files of this checkout: the facts with the kern assignment and without it, and the font half of each font `--fonts` names (a directory names every `.otf` under it). It prints one line a comparison and exits 1 when any differs. `--side python` writes the Python's facts with the kern assignment alone and prints its time and this process's resident peak, so a run of its own measures the Python's memory.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import conform, run_build
from engine.pipeline import table as table_module
from engine.pipeline.model import ResolvedSpec
from engine.tools import sweep_exec
from engine.tools import sweep_facts_exec as exec_
from engine.tools.peak_rss import peak_rss_self_bytes

FONT = "Senior-Regular.otf"
# The stamp a request over no table names, which no head is held to.
NO_TABLES = "no-tables"


@dataclass(frozen=True)
class Side:
    """What one side wrote: the facts' bytes, its wall time in seconds, and the process's resident peak in bytes when it ran in a process of its own and the peak reads."""

    data: bytes
    seconds: float
    resident: int | None = None


def head_stamp(build: Path, config: str = "default") -> str:
    """The stamp `config`'s windows head under `build` carries, which every head of one build carries."""
    stamp, _decision = table_module.read_windows_head(Path(build), config, cells_only=True)
    return stamp


def python_facts(
    spec: ResolvedSpec,
    build: Path,
    configs: Sequence[str],
    stamp: str,
    font: Path,
    kern_classes: Path | None,
    path: Path,
) -> Side:
    """The facts `sweep_exec.sweep_facts` writes at `path` for `font`, over `configs`' tables under `build` read as the conformance gate reads them, refused unless each head carries `stamp`, and the kern sides at `kern_classes` (None for none)."""
    started = time.perf_counter()
    tables = {}
    for config in configs:
        found, decision = table_module.read_windows_head(Path(build), config)
        if found != stamp:
            raise ValueError(f"{config}'s windows head is stamped {found!r}, not {stamp!r}")
        tables[config] = decision
    glyphs = run_build.mint_cell_glyphs(spec, tables)
    del tables
    sides = None if kern_classes is None else conform.load_kern_sides(kern_classes)
    sweep_exec.sweep_facts(Path(path), Path(font), spec, glyphs, sides)
    return Side(Path(path).read_bytes(), time.perf_counter() - started)


def rust_facts(
    spec: ResolvedSpec,
    build: Path,
    configs: Sequence[str],
    stamp: str,
    font: Path,
    kern_classes: Path | None,
    path: Path,
) -> Side:
    """The facts the binary writes at `path` over the same inputs as `python_facts`, with its process's resident peak."""
    started = time.perf_counter()
    request = exec_.request_document(spec, build, configs, stamp, font, kern_classes, path)
    ran = exec_.run(spec, request)
    exec_.decode(ran.stdout)
    return Side(Path(path).read_bytes(), time.perf_counter() - started, ran.peaks.resident)


def font_half(spec: ResolvedSpec, font: Path, scratch: Path) -> tuple[bytes | str, bytes | str]:
    """Each side's facts for `font` alone, over no table and no kern assignment, or the error it raises, as text: the Python's (`sweep_exec.sweep_facts` with no glyphs) and the binary's (an empty `tables`)."""
    scratch = Path(scratch)
    try:
        python: bytes | str = sweep_exec.sweep_facts(
            scratch / "python.json", Path(font), spec, None, None
        ).read_bytes()
    except Exception as error:
        python = f"{type(error).__name__}: {error}"
    try:
        rust: bytes | str = rust_facts(spec, scratch, (), NO_TABLES, font, None, scratch / "rust.json").data
    except exec_.SweepFactsRunError as error:
        rust = f"refused: {error}"
    return python, rust


def first_difference(python: bytes, rust: bytes) -> str:
    """Where two facts files first differ, by key when both parse."""
    try:
        left, right = json.loads(python), json.loads(rust)
    except ValueError:
        return f"the bytes differ at {next((at for at, (a, b) in enumerate(zip(python, rust)) if a != b), min(len(python), len(rust)))}"
    for key in dict.fromkeys([*left, *right]):
        if left.get(key) != right.get(key):
            return f"{key} differs"
    return "the bytes differ where the values do not"


def _fonts(paths: Sequence[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        found.extend(sorted(path.rglob("*.otf")) if path.is_dir() else [path])
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.tools.sweep_facts_parity", description=__doc__)
    parser.add_argument("--build", type=Path, required=True, help="a copy of engine/out/build, read only")
    parser.add_argument("--out", type=Path, required=True, help="where each side's facts are written")
    parser.add_argument("--fonts", type=Path, nargs="*", default=(), help="fonts, or directories of them")
    parser.add_argument("--side", choices=("python",), help="run the Python's facts alone, for its memory")
    options = parser.parse_args(argv)
    from engine.pipeline.spec_load import load_default_spec

    spec = load_default_spec()
    build, out = options.build, options.out
    out.mkdir(parents=True, exist_ok=True)
    stamp = head_stamp(build)
    font = build / FONT
    kern_classes = build / conform.KERN_CLASSES_JSON
    configs = conform.SETTLEMENT_CONFIGS
    if options.side == "python":
        side = python_facts(spec, build, configs, stamp, font, kern_classes, out / "python-alone.json")
        peak = peak_rss_self_bytes()
        shown = f"{peak / 1e9:.3f} GB"
        print(
            f"python facts {len(side.data)} bytes in {side.seconds:.2f}s, this process's resident peak {shown}"
        )
        return 0
    failed = False
    for label, kern in (("kerned", kern_classes), ("unkerned", None)):
        python = python_facts(spec, build, configs, stamp, font, kern, out / f"python-{label}.json")
        rust = rust_facts(spec, build, configs, stamp, font, kern, out / f"rust-{label}.json")
        same = python.data == rust.data
        failed |= not same
        resident = "unread" if rust.resident is None else f"{rust.resident / 1e9:.3f} GB"
        print(
            f"facts {label}: {'equal' if same else 'DIFFER: ' + first_difference(python.data, rust.data)}, {len(python.data)} bytes; python {python.seconds:.2f}s, rust {rust.seconds:.2f}s at {resident} resident"
        )
    for path in _fonts(options.fonts):
        with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-font-") as scratch:
            python_half, rust_half = font_half(spec, path, Path(scratch))
        if isinstance(python_half, bytes) and isinstance(rust_half, bytes):
            same = python_half == rust_half
            failed |= not same
            outcome = "equal" if same else "DIFFER: " + first_difference(python_half, rust_half)
        elif isinstance(python_half, str) and isinstance(rust_half, str):
            outcome = f"both refuse: python {python_half}; rust {rust_half}"
        else:
            failed = True
            outcome = f"DIFFER: python {python_half if isinstance(python_half, str) else 'writes facts'}; rust {rust_half if isinstance(rust_half, str) else 'writes facts'}"
        print(f"font half {path.name}: {outcome}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
