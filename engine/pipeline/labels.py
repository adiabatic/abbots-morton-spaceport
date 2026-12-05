"""Labels shared by the modules that read a settled stream: the spec's alphabet, a configuration's feature set, and the boundary glyph names.

This module imports only `model` from the repository. That lets the review corpus build use these labels without importing the conformance sweep. `engine/test_review_code_closure.py` checks the import list.
"""

from __future__ import annotations

from engine.pipeline.model import ResolvedSpec

BOUNDARY_GLYPH_NAMES = {"space", "uni200C", "periodcentered", "periodcentered.lowered"}
_BOUNDARY_KIND_LABELS = {"space": "space", "zwnj": "uni200C", "namer-dot": "periodcentered"}


def spec_alphabet(spec: ResolvedSpec) -> tuple[str, ...]:
    codepoints = sorted(
        [rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None]
        + [token.codepoint for token in spec.registry.boundary_tokens.values()]
    )
    return tuple(chr(cp) for cp in codepoints)


def features_for_config(config: str) -> frozenset[str]:
    return frozenset() if config == "default" else frozenset(config.split("+"))
