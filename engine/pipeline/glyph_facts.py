"""The glyph-facts sidecar the build writes beside the build's Senior (`Senior.glyph-facts.json`): for every glyph the glyph chain mints, the facts its name does not carry, which the `data-expect` checker reads (`pin_check::read_glyph_facts` in `engine/sweep-rs/src/pin_check.rs`). The build crate's glyph chain makes it (`engine/build-rs/src/glyph_facts.rs`, whose module docs say what each entry holds), and this module publishes it.

Every value is a function of the spec, so the sidecar is a function of the build's inputs and needs no stamp of its own: it is written and replaced with the font (`publish`). Before the build publishes it, read-back holds it to the compiled font's glyph order (every glyph that draws a rune, and no glyph the font lacks; `check_coverage` in `engine/build-rs/src/readback_bold.rs`), and the build raises `GlyphFactsError` with the message read-back answers when it does not cover the font (`run_build._run_glyph_chain`). It stays beside the build when `engine/tools/build_fonts.py` publishes the Senior into site/, and the font suite reads it there (`engine/tools/suite_fonts.py`). The pin gate reads it beside the font it checks (`manual_pins.run_gate`). `GLYPH_FACTS_FORMAT` restates the pin checker's (`GLYPH_FACTS_FORMAT` in `engine/sweep-rs/src/pin_check.rs`) and the build crate's (`FORMAT` in `engine/build-rs/src/glyph_facts.rs`), and the checker's reader refuses any other format and any entry of another shape; `engine/test_glyph_facts.py` holds the reader to what the build crate writes.
"""

from __future__ import annotations

from pathlib import Path

from engine.pipeline import output_sink, readback

GLYPH_FACTS_FORMAT = "ams-glyph-facts/1"
FILE_NAME = "Senior.glyph-facts.json"


class GlyphFactsError(readback.ReadbackError):
    """The sidecar does not cover the compiled font. It is a read-back failure, so the build stops red and a kern-only pass publishes nothing."""


def publish(out_dir: Path, text: str) -> Path:
    """Write the sidecar's text, as the build crate's glyph chain answers it, under `out_dir` as `FILE_NAME`, leaving the file in place when its bytes come out the same (`output_sink.write_output`), and return its path. The build calls it once read-back has held the sidecar to the compiled font's glyph order."""
    path = Path(out_dir) / FILE_NAME
    output_sink.write_output(path, text, keep_if_equal=True)
    return path
