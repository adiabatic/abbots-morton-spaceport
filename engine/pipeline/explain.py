"""The explain command line: settle rune sequences under a stylistic-set configuration and print, per position, the candidate table, every elimination with the file and record that caused it, and the ranking stage that chose the winner.

usage: uv run python -m engine.pipeline.explain <sequence>... [--features <list>]...
For example: uv run python -m engine.pipeline.explain E665:E670:E665 --features ss03

`ams explain` reads the arguments, settles and writes the report; `engine/build-blood/main.blood` gives the command line, and `engine/build-blood/explain.blood` the messages and the report. This module hands the binary the dump of the rune files the spec loader loads, the whole alphabet whatever the alphabet switch says (`spec_load.default_dump`, `build_exec.run_command_line`).
"""

from __future__ import annotations

from collections.abc import Sequence

from engine.pipeline import build_exec, spec_load

USAGE = "usage: uv run python -m engine.pipeline.explain <sequence>... [--features <list>]..."
HELP = """\
<sequence>  colon-separated positions, each a rune's name (qsMay), a boundary token (space, zwnj,
            namer-dot) or a hexadecimal code point (E665, U+E665, 0xE665)
--features  stylistic sets, comma-separated (ss03 or ss03,ss05); may be given more than once
"""


def _spec_dump() -> bytes:
    return spec_load.default_dump(switch=False)


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(build_exec.run_command_line("explain", argv, _spec_dump, USAGE, HELP))


if __name__ == "__main__":
    from engine.tools.command_line import end_with

    end_with(main)
