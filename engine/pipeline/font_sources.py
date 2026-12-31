"""Which files under glyph_data/ the full font compile reads beside the runes, and which one there it does not, for a request that asks for a compile (`compile_runs.font_data`) and for the watch on the files whose digests a process keeps (`fingerprint._data_digests`).

A build of the checkout lists the same files itself (`Checkout.glyph_files` in `engine/build-blood/build_inputs.blood`), and its keys take their digests from the program (`data_digests` in `engine/spec-blood/digests.blood`), so an edit here changes no font.
"""

from __future__ import annotations

from pathlib import Path

from engine.pipeline import spec_load


def registry_path(repo_root: Path) -> Path:
    """Return the registry (`spec_load.DEFAULT_REGISTRY_PATH`) under `repo_root`. It sits in glyph_data/ beside the glyph files and holds no glyph records: it is a table-side input (`fingerprint.data_paths`), and `font_data_paths` leaves it out by name."""
    return Path(repo_root) / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT)


def font_data_paths(repo_root: Path) -> list[Path]:
    """Return the files the full font compile reads beside the runes, in the order it merges them: every glyph_data/*.yaml but the registry (the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, and the Latin `kern` rules), then postscript_glyph_names.yaml, which maps the glyph names to code points. The program reads the same ones of a checkout (`Checkout.glyph_files` in `engine/build-blood/build_inputs.blood`). The registry (`registry_path`) is left out by name, because the compile refuses a document whose top-level keys are not a glyph file's (`engine/build-blood/font_data.blood`)."""
    root = Path(repo_root)
    registry = registry_path(root).name
    glyph_files = sorted(path for path in (root / "glyph_data").glob("*.yaml") if path.name != registry)
    return glyph_files + [root / "postscript_glyph_names.yaml"]
