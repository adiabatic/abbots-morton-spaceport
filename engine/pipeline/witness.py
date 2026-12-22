"""What the Python side shares with the witness stage's certificates. The crate writes one certificate a settlement rule (`engine/kernel-rs/src/certificate.rs`) and checks that each rule fires on its own (`engine/kernel-rs/src/witness.rs`, the `witness-rules` subcommand, which the build's witness stage runs). This module spells a certificate's token stream as text (`_token_text`), for the callers that shape certificates through a font, the deep sweep's targeted mode (`engine/tools/deep_sweep.py`) among them, and names the marker a guard rule's certificate starts with (`GUARD_MARKER`)."""

from __future__ import annotations

from typing import Iterable

from engine.pipeline.model import ResolvedSpec

GUARD_MARKER = "#guard"
"""The first token of a guard rule's certificate (`certificate::GUARD_MARKER`). The second names the configuration the rest of the stream settles under."""


def _token_text(spec: ResolvedSpec, tokens: Iterable[str]) -> str:
    """Return the text for a certificate's token stream (rune, ligature-rune, or boundary-label tokens). A ligature rune expands to its components, which the font's formation lookup forms back into the ligature."""
    boundary_codepoints = {
        {"space": "space", "zwnj": "uni200C", "namer-dot": "periodcentered"}[name]: token.codepoint
        for name, token in spec.registry.boundary_tokens.items()
    }
    chars: list[str] = []
    for token in tokens:
        if token in boundary_codepoints:
            chars.append(chr(boundary_codepoints[token]))
            continue
        rune = spec.runes[token]
        for part in rune.sequence or (token,):
            codepoint = spec.runes[part].codepoint
            if codepoint is None:
                raise ValueError(
                    f"ligature rune {token} names {part}, which carries no codepoint — this expansion is one level deep only"
                )
            chars.append(chr(codepoint))
    return "".join(chars)
