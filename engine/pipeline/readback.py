"""Read-back's failures. Read-back itself, the check that a compiled font holds exactly what its emission planned, runs in the build crate (`ams-build readback`, engine/build-rs/src/readback.rs, whose module docs say what it checks), through `readback_exec`.

`ReadbackError` is what a build raises for a report that does not pass, once `readback_summary.json` holds it, and `glyph_facts.GlyphFactsError`, a sidecar that does not cover the font, is one; `divergence_message` writes a scratch build's message (`engine/tools/scratch_build.py`), as the after-tables run writes a build's (`divergence_message` in engine/build-rs/src/after_tables/read_back.rs). `FontSourceError` is what a build raises for glyph files or a glyph-name map the build's intent cannot be computed from.
"""

from __future__ import annotations

from typing import Mapping

# The line `divergence_message` adds when a divergence holds the font to the build's intent, so an author who changed a compile's rule on purpose learns where the other statement of the rule lives.
INTENT_NOTE = "the summary's advance, glyphs, cmap, GDEF, ink, Latin kern, ccmp, mark and tables lines compare the font with the build's intent, which engine/build-rs/src/readback_intent/senior.rs, and ink.rs, latin.rs and face.rs beside it, compute by their own statement of the compile's rules"


class FontSourceError(Exception):
    """A glyph file or the glyph-name map holds what the build's intent for the font cannot be computed from (engine/build-rs/src/readback_intent/sources.rs and senior.rs), with a message that names the glyph and its file."""


class ReadbackError(Exception):
    """The compiled font diverges from the plan or from the build's intent, or the glyph-facts sidecar does not cover it."""


def divergence_message(report: Mapping, font: str, summary: object) -> str:
    """The message of the `ReadbackError` a build raises for `report`, a report that does not pass, over `font` (`the compiled font`, `the scratch font`) with its summary at `summary`: one line counting the divergences and naming the summary, then `INTENT_NOTE` when any of them holds the font to the build's intent (the report's `checked.intent_divergences`, which counts them whether or not the report lists them)."""
    message = (
        f"{report['divergence_count']} read-back divergence(s) between {font} and the plan; see {summary}"
    )
    if (report.get("checked") or {}).get("intent_divergences"):
        message += f"\n{INTENT_NOTE}"
    return message
