"""Which pins a font of a narrowed alphabet can be held to, by the letters of their texts, as the build's pin gate counts them (`missing_letters` in `engine/build-blood/pin_gate.blood`), for the test of the fault kit's alphabets."""

from __future__ import annotations

from engine.fixtures.spec_dumps import spec_alphabet
from engine.pipeline.model import ResolvedSpec

QUIKSCRIPT_CODEPOINTS = range(0xE650, 0xE680)


def spec_codepoints(spec: ResolvedSpec) -> frozenset[int]:
    """The code points of the spec's alphabet (`spec_dumps.spec_alphabet`): its letters' and its boundary tokens'."""
    return frozenset(ord(ch) for ch in spec_alphabet(spec))


def missing_letters(text: str, alphabet: frozenset[int]) -> set[int]:
    """The Quikscript letters of a pin's text that `alphabet` lacks. Every other character is in the font whatever the alphabet."""
    return {ord(ch) for ch in text if ord(ch) in QUIKSCRIPT_CODEPOINTS and ord(ch) not in alphabet}
