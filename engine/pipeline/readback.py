"""Read-back's failures. Read-back itself, the check that a compiled font holds exactly what its emission planned, runs in the build binary (`ams-build readback`, `engine/build-blood/readback.blood`, and the `readback_*.blood` files beside it, whose opening comments say what each checks), through `readback_exec`.

`ReadbackError` is what a build raises for a report that does not pass, once `readback_summary.json` holds it, and `glyph_facts.GlyphFactsError`, a sidecar that does not cover the font, is one. Its message is the after-tables run's (`divergence_message` in `engine/build-blood/after_read_back.blood`). `FontSourceError` is what a build raises for glyph files or a glyph-name map the build's intent cannot be computed from.
"""

from __future__ import annotations


class FontSourceError(Exception):
    """A glyph file or the glyph-name map holds what the build's intent for the font cannot be computed from (`engine/build-blood/readback_sources.blood` and `engine/build-blood/readback_senior.blood`), with a message that names the glyph and its file."""


class ReadbackError(Exception):
    """The compiled font diverges from the plan or from the build's intent, or the glyph-facts sidecar does not cover it."""
