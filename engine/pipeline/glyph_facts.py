"""The glyph-facts sidecar the build writes beside the build's Senior (`Senior.glyph-facts.json`): for every glyph the glyph chain mints, the facts its name does not carry, which the `data-expect` checker reads (`read_fact_sheet` in `engine/sweep-blood/check_font.blood`). `ams-build`'s after-tables run makes and writes it (`engine/build-blood/glyph_facts.blood`, whose opening comment says what each entry holds, and `engine/build-blood/after_tables.blood`); this module names it.

Every value is a function of the spec, so the sidecar is a function of the build's inputs and needs no stamp of its own: it is written and replaced with the font. Before the run writes it, read-back holds it to the compiled font's glyph order (every glyph that draws a rune, and no glyph the font lacks; `check_coverage` in `engine/build-blood/readback_bold.blood`), and a sidecar that does not cover the font ends the run, which the build raises as `GlyphFactsError` with the message read-back gives (`after_tables_exec.run`). It stays beside the build when `engine/tools/build_fonts.py` publishes the Senior into site/, and the font suite reads it there (`engine/tools/suite_fonts.py`). The pin gate reads it beside the font it checks (`manual_pins.run_gate`). `GLYPH_FACTS_FORMAT` restates the pin checker's (`GLYPH_FACTS_FORMAT` in `engine/sweep-blood/check_font.blood`) and `ams-build`'s (`GLYPH_FACTS_FORMAT` in `engine/build-blood/glyph_facts.blood`), and the checker's reader refuses any other format and any entry of another shape; `engine/test_glyph_facts.py` holds the reader to what `ams-build` writes.
"""

from __future__ import annotations

from engine.pipeline import readback

GLYPH_FACTS_FORMAT = "ams-glyph-facts/1"
FILE_NAME = "Senior.glyph-facts.json"


class GlyphFactsError(readback.ReadbackError):
    """The sidecar does not cover the compiled font. It is a read-back failure, so the build stops red and a kern-only pass publishes nothing."""
