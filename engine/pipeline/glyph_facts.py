"""The name of the glyph-facts sidecar a build writes beside its Senior: for every glyph the glyph chain mints, the facts its name does not carry, which the `data-expect` checker reads (`read_fact_sheet` in `engine/sweep-blood/check_font.blood`). The builder makes and writes it (`engine/build-blood/glyph_facts.blood`, whose opening comment says what each entry holds, and `engine/build-blood/after_tables.blood`), and holds it to the compiled font's glyph order first (`check_coverage` in `engine/build-blood/readback_bold.blood`).

Every value is a function of the spec, so the sidecar is a function of the build's inputs and needs no stamp of its own: it is written and replaced with the font. It stays beside the build when `engine/tools/build_fonts.py` publishes the Senior into site/, and the font suite reads it there (`engine/tools/suite_fonts.py`).
"""

from __future__ import annotations

FILE_NAME = "Senior.glyph-facts.json"
