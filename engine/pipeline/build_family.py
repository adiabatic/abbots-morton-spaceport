"""Build Mono and Junior, Regular and Bold, from the rune files and the non-Quikscript glyph files (`build_mono_and_junior`). The command that publishes the six shipped fonts into site/, engine/tools/build_fonts.py (`make all`), builds these two through it and takes Senior from run_build's build.

Mono and Junior read the spec (`load_family_spec`), the font's non-Quikscript part (the glyph files `compile_exec.font_data` names) and, for Mono, Departure Mono's glyphs and layout tables, and nothing else: no settlement table, so they build while the tables are stale or absent. The font builder makes both fonts in one family request (`compile_exec.run`): it draws their Quikscript glyphs with the functions that draw Senior's, resolves Junior's kerning and compiles each font, Regular and Bold. The opening comment of `engine/build-blood/family.blood` says what each font holds and what the request refuses, and `engine/build-blood/junior.blood` gives Junior's Quikscript feature code.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Sequence

from engine.pipeline import compile_exec, glyph_chain_exec, kernel_io, spec_load
from engine.pipeline.model import ResolvedSpec, feature_labels

REPO_ROOT = Path(__file__).resolve().parents[2]
FILE_PREFIXES = {
    "mono": "AbbotsMortonSpaceportMono",
    "junior": "AbbotsMortonSpaceportSansJunior",
    "senior": "AbbotsMortonSpaceportSansSenior",
}
STYLES = (("Regular", False), ("Bold", True))
FAMILY_REQUEST_FORMAT = "ams-compile-family-request/1"


class FamilyBuildError(Exception):
    pass


def font_file_name(font: str, style: str) -> str:
    """The shipped file name of one font (`mono`, `junior` or `senior`) and style, `AbbotsMortonSpaceportSansJunior-Bold.otf` for Junior Bold."""
    return f"{FILE_PREFIXES[font]}-{style}.otf"


def load_family_spec(root: Path = REPO_ROOT) -> ResolvedSpec:
    """Load the rune files, the registry and the schemas under `root`. It refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set, since the shipped fonts hold every rune."""
    if spec_load.switch_runes() is not None:
        raise FamilyBuildError(
            f"the alphabet switch ({spec_load.RUNES_ENV}) narrows the spec, and the shipped fonts hold every rune"
        )
    root = Path(root)
    return spec_load.load_spec(
        root / spec_load.DEFAULT_RUNES_DIR.relative_to(spec_load.REPO_ROOT),
        root / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT),
        root / spec_load.DEFAULT_SCHEMA_DIR.relative_to(spec_load.REPO_ROOT),
    )


def family_request(spec: ResolvedSpec, dump: Path, outputs: dict, root: Path = REPO_ROOT) -> dict:
    """The family request `engine/build-blood/family.blood` reads over the spec dumped at `dump`, with the glyph files, the glyph-name map and Departure Mono under `root`, writing the fonts `outputs` names (`{"mono": {"regular", "bold"} or None, "junior": ...}`)."""
    glyph_files, names = compile_exec.font_data(root)
    return {
        "format": FAMILY_REQUEST_FORMAT,
        "spec": str(dump),
        **glyph_chain_exec.spec_extras(spec),
        "labels": feature_labels(spec),
        "glyph_files": [str(path) for path in glyph_files],
        "glyph_names": str(names),
        "departure": str(Path(root) / compile_exec.DEPARTURE_MONO),
        "outputs": outputs,
    }


def build_mono_and_junior(
    out_dir: Path, fonts: Sequence[str] = ("mono", "junior"), root: Path = REPO_ROOT
) -> list[Path]:
    """Build the fonts `fonts` names of Mono and Junior, Regular and Bold, from the runes and glyph files under `root` into `out_dir` under their shipped file names, in one family request, and return the font paths, Mono's first. A font whose bytes are already on disk is left alone, and the request replaces every font it writes or none (`write_files` in `engine/build-blood/compile.blood`). Raises `FamilyBuildError` while the alphabet switch is set, `compile_exec.FontCompileError` for what the binary refuses (`engine/build-blood/family.blood`), and `ams_program.RunError` for a binary that cannot answer."""
    if not fonts:
        return []
    out_dir, root = Path(out_dir), Path(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = load_family_spec(root)
    outputs: dict[str, dict[str, str] | None] = {"mono": None, "junior": None}
    written: list[Path] = []
    for font in outputs:
        if font in fonts:
            regular, bold = (out_dir / font_file_name(font, style) for style, _bold in STYLES)
            outputs[font] = {"regular": str(regular), "bold": str(bold)}
            written += [regular, bold]
    with tempfile.TemporaryDirectory() as scratch:
        dump = Path(scratch) / "spec.json"
        kernel_io.write_spec(spec, dump)
        compile_exec.run(family_request(spec, dump, outputs, root))
    return written
