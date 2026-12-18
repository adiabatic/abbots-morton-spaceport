"""Read-back's failure and the figures a report gives the build's `[t] readback` line. Read-back itself, the check that a compiled font holds exactly what its emission planned, runs in the build crate (`ams-build readback`, engine/build-rs/src/readback.rs, whose module docs say what it checks), through `readback_exec`.

`ReadbackError` is what a build raises once it has written a report that does not pass to `readback_summary.json` (`run_build._run_glyph_chain`, `engine/tools/scratch_build.py`), and `glyph_facts.GlyphFactsError`, a sidecar that does not cover the font, is one; `divergence_message` writes its message. `budget_figures` takes the settlement lookup's size figures from a report.
"""

from __future__ import annotations

from typing import Mapping

# The line `divergence_message` adds when a divergence holds the font to the build's intent, so an author who changed a compile's rule on purpose learns where the other statement of the rule lives.
INTENT_NOTE = "the summary's advance, glyphs, cmap and GDEF lines compare the font with what engine/pipeline/font_intent.py states the build intends, which restates the compile's rules"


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


def budget_figures(report: Mapping) -> dict[str, int]:
    """Return the settlement dispatch's size figures from a read-back report, under the names the timings journal records them by (`cycle_timings.READBACK_TOKENS`): the format-2 and format-3 subtable counts of its outer and nested lookups together, the subtable-offset headroom of the GSUB's tightest lookup, which each lookup spends on its own subtables, the GSUB lookup count, the merged rule count, and the largest packed group's rule bytes. A figure the report lacks, as when the font has no settlement lookup, is left out."""
    checked = report.get("checked") or {}
    budget = checked.get("gsub_budget") or {}
    formats = checked.get("settle_subtable_formats") or {}
    figures = {
        "settle_format2": formats.get("format2"),
        "settle_format3": formats.get("format3"),
        "subtable_offset_headroom": budget.get("subtable_offset_headroom"),
        "gsub_lookups": budget.get("lookups"),
        "settle_rules": checked.get("settle_rules"),
        "largest_group_rule_bytes": budget.get("largest_group_rule_bytes"),
    }
    return {name: int(value) for name, value in figures.items() if isinstance(value, int)}
