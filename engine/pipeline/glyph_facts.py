"""The glyph-facts sidecar the build writes beside the build's Senior (`Senior.glyph-facts.json`): for every glyph the glyph chain mints, the facts its name does not carry, which the `data-expect` checker reads (`pin_check::read_glyph_facts` in `engine/sweep-rs/src/pin_check.rs`). The build crate's glyph chain makes it (`engine/build-rs/src/glyph_facts.rs`, whose module docs say what each entry holds), and this module publishes it.

Every value is a function of the spec, so the sidecar is a function of the build's inputs and needs no stamp of its own: it is written and replaced with the font (`publish`), and `check_coverage` holds it to the font's glyph order (every glyph that draws a rune, and no glyph the font lacks) before the build publishes it. It stays beside the build when `engine/tools/build_fonts.py` publishes the Senior into site/, and the font suite reads it there (`engine/tools/suite_fonts.py`). The pin gate reads it beside the font it checks (`manual_pins.run_gate`). `GLYPH_FACTS_FORMAT` restates the pin checker's (`GLYPH_FACTS_FORMAT` in `engine/sweep-rs/src/pin_check.rs`) and the build crate's (`FORMAT` in `engine/build-rs/src/glyph_facts.rs`), and the checker's reader refuses any other format and any entry of another shape; `engine/test_glyph_facts.py` holds the reader to what the build crate writes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from fontTools.ttLib import TTFont

from engine.pipeline import output_sink, readback

GLYPH_FACTS_FORMAT = "ams-glyph-facts/1"
FILE_NAME = "Senior.glyph-facts.json"


class GlyphFactsError(readback.ReadbackError):
    """The sidecar does not cover the compiled font. It is a read-back failure, so the build stops red and a kern-only pass publishes nothing."""


def check_coverage(glyph_order: Iterable[str], facts: Mapping, runes: Iterable[str]) -> None:
    """Raise `GlyphFactsError` unless the sidecar names every glyph of the font that draws a rune (whose name up to its first dot is one of `runes`) and only glyphs the font holds."""
    order = set(glyph_order)
    named = set(facts["glyphs"])
    rune_names = set(runes)
    missing = sorted(name for name in order if name.split(".", 1)[0] in rune_names and name not in named)
    extra = sorted(named - order)
    if missing or extra:
        parts = []
        if missing:
            parts.append(f"no facts for {len(missing)} rune glyph(s) of the font, {missing[:5]}")
        if extra:
            parts.append(f"facts for {len(extra)} glyph(s) the font lacks, {extra[:5]}")
        raise GlyphFactsError("the glyph-facts sidecar does not cover the font: " + "; ".join(parts))


def publish(out_dir: Path, font_path: Path, text: str, runes: Iterable[str]) -> Path:
    """Hold the sidecar's text, as the build crate's glyph chain answers it, to the glyph order of the font the glyph chain has just compiled at `font_path` (`check_coverage`), and write it under `out_dir` as `FILE_NAME`, leaving the file in place when its bytes come out the same (`output_sink.write_output`); return its path. Raises `GlyphFactsError`, a read-back failure, when it does not cover the font, before anything is written."""
    check_coverage(TTFont(str(font_path)).getGlyphOrder(), json.loads(text), runes)
    path = Path(out_dir) / FILE_NAME
    output_sink.write_output(path, text, keep_if_equal=True)
    return path
