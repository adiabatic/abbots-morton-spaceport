"""Read-back's failures. Read-back itself, the check that a compiled font holds exactly what its emission planned, runs in the build crate (`ams-build readback`, engine/build-rs/src/readback.rs, whose module docs say what it checks), through `readback_exec`.

`ReadbackError` is what a build raises for a report that does not pass, once `readback_summary.json` holds it, and `glyph_facts.GlyphFactsError`, a sidecar that does not cover the font, is one. Its message is the after-tables run's (`divergence_message` in engine/build-rs/src/after_tables/read_back.rs). `FontSourceError` is what a build raises for glyph files or a glyph-name map the build's intent cannot be computed from.
"""

from __future__ import annotations


class FontSourceError(Exception):
    """A glyph file or the glyph-name map holds what the build's intent for the font cannot be computed from (engine/build-rs/src/readback_intent/sources.rs and senior.rs), with a message that names the glyph and its file."""


class ReadbackError(Exception):
    """The compiled font diverges from the plan or from the build's intent, or the glyph-facts sidecar does not cover it."""
