"""The build's alphabet: the code points of the letters with rune files and the three boundary tokens (`0x0020` space, `0x00B7` namer dot, `0x200C` ZWNJ).

`ALPHABET` is the set written out below. While the alphabet switch (`ams_program.RUNES_ENV`) is set, it is instead the alphabet of the spec the loader narrows to (`ams spec dump --runes=`), computed when this module is imported, so every module that imports the name takes the narrowed set.
"""

from __future__ import annotations

import json

from engine.tools import ams_program


def _switch_alphabet() -> frozenset[int] | None:
    """Return the code points of the runes and boundary tokens of the spec `ams spec dump` narrows the checkout's store to while the alphabet switch is set (`ams_program.alphabet_token`), or None when it is unset. Raises `ams_program.RunError` for a store or a switch the loader refuses."""
    token = ams_program.alphabet_token()
    if token is None:
        return None
    root = ams_program.REPO_ROOT
    ams_program.ensure_built()
    dump = json.loads(
        ams_program.output(
            "spec",
            [
                "dump",
                str(root / "glyph_data" / "runes"),
                str(root / "glyph_data" / "script.yaml"),
                str(root / "engine" / "schema"),
                f"--glyphs={root / 'glyph_data' / 'punctuation.yaml'}",
                f"--omissions={root / 'engine' / 'ligature-omissions.yaml'}",
                f"--root={root}",
                f"--runes={token}",
            ],
        )
    )
    symbols = [*dump["runes"].values(), *dump["registry"]["boundary_tokens"].values()]
    return frozenset(symbol["codepoint"] for symbol in symbols if symbol["codepoint"] is not None)


ALPHABET = _switch_alphabet() or frozenset(
    {
        0x0020,
        0x00B7,
        0x200C,
        0xE650,
        0xE651,
        0xE652,
        0xE653,
        0xE654,
        0xE655,
        0xE656,
        0xE657,
        0xE658,
        0xE659,
        0xE65A,
        0xE65B,
        0xE65C,
        0xE65D,
        0xE65E,
        0xE65F,
        0xE660,
        0xE661,
        0xE662,
        0xE663,
        0xE664,
        0xE665,
        0xE666,
        0xE667,
        0xE668,
        0xE669,
        0xE66A,
        0xE66B,
        0xE66C,
        0xE670,
        0xE671,
        0xE672,
        0xE673,
        0xE674,
        0xE675,
        0xE676,
        0xE677,
        0xE678,
        0xE679,
        0xE67A,
        0xE67B,
        0xE67C,
        0xE67D,
        0xE67E,
    }
)
