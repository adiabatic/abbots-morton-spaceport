"""Which files under glyph_data/ the full font compile reads beside the runes, and which one there it does not. The compile's requests take their glyph files from here (`compile_exec.font_data`), and the run_build key its font-data lines (`fingerprint.font_data_lines`).

The module holds nothing else, because the conformance sweeps' keys hash it with the rest of the compile's code (`artifact_cycle.COMPILE_CODE_FILES`): an edit that drops a file from the list drops its glyphs from the font, so it makes both sweeps due, while an edit to engine/pipeline/fingerprint.py, which reads the list, does not.
"""

from __future__ import annotations

from pathlib import Path

from engine.pipeline import spec_load


def registry_path(repo_root: Path) -> Path:
    """Return the registry (`spec_load.DEFAULT_REGISTRY_PATH`) under `repo_root`. It sits in glyph_data/ beside the glyph files and holds no glyph records: it is a table-side input (`fingerprint.data_paths`), and `font_data_paths` leaves it out by name."""
    return Path(repo_root) / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT)


def font_data_paths(repo_root: Path) -> list[Path]:
    """Return the files the full font compile reads beside the runes, in the order it merges them: every glyph_data/*.yaml but the registry (the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, and the Latin `kern` rules), then postscript_glyph_names.yaml, which maps the glyph names to code points. The compile reads exactly these (`compile_exec.font_data` names them in its requests), so the list is the one authority on what the compile reads, for Senior and for Mono and Junior (`build_family`). The registry (`registry_path`) is left out by name, because the compile refuses a document whose top-level keys are not a glyph file's (`engine/build-blood/font_data.blood`)."""
    root = Path(repo_root)
    registry = registry_path(root).name
    glyph_files = sorted(path for path in (root / "glyph_data").glob("*.yaml") if path.name != registry)
    return glyph_files + [root / "postscript_glyph_names.yaml"]
