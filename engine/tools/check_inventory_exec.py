"""Run the kern inventory's position check in the sweep binary, `ams-sweep check-inventory` (`engine/sweep-blood/check_inventory.blood`, whose head says what it reads and answers): every text of an inventory shaped with HarfBuzz over the compiled font with `kern` off, and each glyph's name and pen position held to the inventory's. A build's gates and a `--kern-only` pass run it over what the build wrote (`run_build_gates.kern_inventory_check_failure`), so a disagreement is a red check line naming the first three texts that differ (`disagreement`).

It is gate-side code, as the pin checker's runner (`pins_exec`) is: `fingerprint.GATE_SIDE_CODE_MODULES` names this module, so an edit to it is outside the tables' stamp and in the run_build key, and the next build, which runs the check again, reuses the tables. An edit to the check's own source (`engine/sweep-blood/check_inventory.blood`) is an edit to a program, which the run_build key carries (`blood_build.key_lines`), so the next pass runs the check again.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from engine.pipeline.model import ResolvedSpec, ss10_copy_name
from engine.tools import sweep_binary

CHECK_FORMAT = "ams-inventory-check/1"


class CheckRunError(sweep_binary.SweepRunError):
    """The binary answered something other than what check_inventory.blood specifies."""


def letter_copies(spec: ResolvedSpec) -> dict[str, str]:
    """Each letter's ss10 copy name, for the letters the glyph chain gives a copy: the runes with a code point, which leaves out the ligatures (the third part of `minting.mint_raw_glyphs`, which engine/test_kern_inventory.py holds equal)."""
    return {
        name: ss10_copy_name(name)
        for name, rune in spec.runes.items()
        if not rune.sequence and rune.codepoint is not None
    }


def check_positions(
    font: Path, inventory: Path, copies: Mapping[str, str], overlay: Iterable[str], *, texts: int
) -> list[str]:
    """The sweep binary's position check of the inventory at `inventory`, which holds `texts` texts, over `font`, with each letter's ss10 copy `copies` (`letter_copies`) and the overlay configurations `overlay` (`kern.overlay_configs`): each text HarfBuzz sets otherwise than the inventory says, in the binary's words. Raises `sweep_binary.SweepRunError` for the binary's refusal or failure, and `CheckRunError`, one of those, for an answer outside its specification, one that counts other than `texts` texts among them."""
    sweep_binary.ensure_built()
    overlays = list(overlay)
    with tempfile.TemporaryDirectory() as scratch:
        copies_path = Path(scratch) / "copies.json"
        copies_path.write_text(json.dumps(dict(copies)) + "\n")
        arguments = ["check-inventory", str(font), str(inventory), f"--copies={copies_path}"]
        if overlays:
            arguments.append(f"--overlay={','.join(overlays)}")
        stdout = sweep_binary.run(arguments)
    try:
        answer = json.loads(stdout)
    except UnicodeDecodeError, json.JSONDecodeError:
        answer = None
    if (
        not isinstance(answer, dict)
        or answer.keys() != {"format", "texts", "problems"}
        or answer["format"] != CHECK_FORMAT
        or type(answer["texts"]) is not int
        or not isinstance(answer["problems"], list)
        or not all(isinstance(problem, str) for problem in answer["problems"])
    ):
        raise CheckRunError(f"check-inventory answered {stdout[:200]!r}, which is no position check")
    if answer["texts"] != texts:
        raise CheckRunError(
            f"check-inventory checked {answer['texts']} texts of an inventory that holds {texts}"
        )
    return answer["problems"]


def disagreement(problems: Sequence[str], font: Path) -> str:
    """The failure for texts HarfBuzz sets otherwise than the inventory says: how many, the font, and the first three."""
    return (
        f"{len(problems)} kern inventory text(s) disagree with HarfBuzz on {font} with kern off: "
        + "; ".join(problems[:3])
    )
