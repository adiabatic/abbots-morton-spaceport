"""The resolved spec of a checkout (`load_spec`), over which the corpus build and a snapshot's take spell a build's rule certificates out."""

from __future__ import annotations

from pathlib import Path

from engine.pipeline import spec_load
from engine.pipeline.model import ResolvedSpec

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def load_spec(repo_root: Path = REPO_ROOT) -> ResolvedSpec:
    return spec_load.load_spec(
        repo_root / "glyph_data" / "runes",
        repo_root / "glyph_data" / "script.yaml",
        repo_root / "engine" / "schema",
    )
