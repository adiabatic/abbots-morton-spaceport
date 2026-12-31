"""The shipped fonts' names, and the ones of them the font suite checks: the six fonts under site/ that `engine/tools/build_fonts.py` publishes, which the root conftest publishes at the start of a session that collects the suite and reads here, and the glyph-facts sidecar the `data-expect` checker reads for the Senior, which stays beside the build under engine/out/build. gate:make-test's key hashes what they are published from (`make_test_key.make_test_font_lines`).

The module imports nothing from the repo, so the root conftest can name the fonts without adding engine.pipeline to every engine test's closure (`engine.tools.cycle_paths` explains why that matters). The names restate `build_fonts.SITE_DIR` and `glyph_facts.FILE_NAME`, to which engine/test_build_fonts.py holds them, and the ones the program gives the Mono and Junior it writes (`Variant.file_name` in engine/build-blood/assembly.blood), to which engine/test_build_family.py does.
"""

from __future__ import annotations

from pathlib import Path

FONTS_DIR = Path("site")
FILE_PREFIXES = {
    "mono": "AbbotsMortonSpaceportMono",
    "junior": "AbbotsMortonSpaceportSansJunior",
    "senior": "AbbotsMortonSpaceportSansSenior",
}
STYLES = ("Regular", "Bold")


def font_file_name(font: str, style: str) -> str:
    """The shipped file name of one font (`mono`, `junior` or `senior`) and style, `AbbotsMortonSpaceportSansJunior-Bold.otf` for Junior Bold."""
    return f"{FILE_PREFIXES[font]}-{style}.otf"


# Each pin font's file by the run font it shapes.
FONT_FILES = {font: font_file_name(font, "Regular") for font in ("senior", "junior")}
SENIOR_GLYPH_FACTS = Path("engine") / "out" / "build" / "Senior.glyph-facts.json"


def fonts_dir(repo_root: Path) -> Path:
    return Path(repo_root) / FONTS_DIR


def font_paths(repo_root: Path) -> dict[str, Path]:
    """Return each pin font's path by the run font it shapes (`senior`, `junior`)."""
    return {font: fonts_dir(repo_root) / name for font, name in FONT_FILES.items()}


def glyph_facts_path(repo_root: Path) -> Path:
    return Path(repo_root) / SENIOR_GLYPH_FACTS
