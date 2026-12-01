"""Labels shared by the modules that read a settled stream: the spec's alphabet, a configuration's feature set, a formed stream's labels after the configuration's marker renaming, and the boundary glyph names.

This module imports only `model` and `settle` from the repository. That lets the review corpus build use these labels without importing the conformance sweep. `engine/test_review_code_closure.py` checks the import list.
"""

from __future__ import annotations

import sys

from engine.pipeline import settle
from engine.pipeline.model import (
    ResolvedSpec,
    locked_glyph_name,
    marker_glyph_name,
    relevant_marker_features,
)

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


def formed_labels(spec: ResolvedSpec, formed: list[settle.RightToken], features: frozenset[str]) -> list[str]:
    """Returns the formed stream's labels under the configuration's renaming: each letter becomes its marker copy when it has one for the configuration's features (`model.relevant_marker_features`: its unlock features plus the policy-only sets its own records are gated on), and a letter that follows a ZWNJ gets the `.noentry` suffix of the ZWNJ lock, whether or not its rune has an entry. Labels are interned so that window keys built from many texts share one string per label."""
    labels: list[str] = []
    for position, token in enumerate(formed):
        if token.kind != "letter":
            labels.append(_BOUNDARY_KIND_LABELS[token.kind])
            continue
        name = token.letter
        rune = spec.runes.get(name)
        label = name
        if rune is not None:
            relevant = frozenset(relevant_marker_features(spec, name)) & features
            label = marker_glyph_name(name, relevant)
        if position > 0 and formed[position - 1].kind == "zwnj" and rune is not None:
            label = locked_glyph_name(label)
        labels.append(sys.intern(label))
    return labels
