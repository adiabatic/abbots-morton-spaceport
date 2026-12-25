"""A second statement of how a certificate's token stream is spelled as text. Tests are its users: engine/test_review_snapshot.py holds the text the snapshot writes for each certificate to `_token_text`. The kernel writes one certificate a settlement rule (`engine/kernel-blood/certificate.blood`) and checks that each rule fires on its own (`engine/kernel-blood/witness.blood`, the `witness-rules` subcommand, which the build's witness stage runs). `GUARD_MARKER` is the marker a guard rule's certificate starts with."""

from __future__ import annotations

from typing import Iterable

from engine.pipeline.model import ResolvedSpec

GUARD_MARKER = "#guard"
"""The first token of a guard rule's certificate (`GUARD_MARKER` in `engine/kernel-blood/certificate.blood`). The second names the configuration the rest of the stream settles under."""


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
