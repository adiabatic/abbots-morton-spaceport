"""The kern inventory's position check over an inventory and a font a test has made: `ams sweep check-inventory` (`engine/sweep-blood/check_inventory.blood`, whose head says what it reads and answers), every text of the inventory shaped with HarfBuzz over the font with `kern` off, and each glyph's name and pen position held to the inventory's. A build makes the same check in its own process (`engine/build-blood/inventory_gate.blood`)."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from engine.pipeline.model import ResolvedSpec
from engine.tools import ams_program

SS10_COPY_SUFFIX = ".ss10"


def ss10_copy_name(raw_name: str) -> str:
    """Returns the name of the ss10 copy of a letter's raw cmap glyph. The copy is drawn like the bare glyph but has no cursive anchors and no cmap entry, and no formation, marker, ZWNJ lock, or settlement lookup takes it as input. Substituting it before formation therefore keeps the letter out of every join: no ligature forms, nothing settles, and each letter stays its own cluster."""
    return f"{raw_name}{SS10_COPY_SUFFIX}"


def letter_copies(spec: ResolvedSpec) -> dict[str, str]:
    """Each letter's ss10 copy name, for the letters the glyph chain gives a copy: the runes with a code point, which leaves out the ligatures."""
    return {
        name: ss10_copy_name(name)
        for name, rune in spec.runes.items()
        if not rune.sequence and rune.codepoint is not None
    }


def check_positions(
    font: Path, inventory: Path, copies: Mapping[str, str], overlay: Sequence[str]
) -> list[str]:
    """Each text of the inventory at `inventory` that HarfBuzz sets otherwise over `font` than the inventory says, in the program's words, with each letter's ss10 copy `copies` (`letter_copies`) and the overlay configurations `overlay` (`labels.OVERLAY_CONFIGS`). Raises `ams_program.RunError` for the program's refusal or failure."""
    ams_program.ensure_built()
    with tempfile.TemporaryDirectory() as scratch:
        named = Path(scratch) / "copies.json"
        named.write_text(json.dumps(dict(copies)) + "\n")
        flags = [f"--overlay={','.join(overlay)}"] if overlay else []
        answer = json.loads(
            ams_program.output(
                "sweep", ["check-inventory", str(font), str(inventory), f"--copies={named}", *flags]
            )
        )
    assert answer["texts"] == len(json.loads(inventory.read_text(encoding="utf-8"))["texts"])
    return answer["problems"]
