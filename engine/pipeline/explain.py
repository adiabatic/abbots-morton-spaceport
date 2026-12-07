"""The explain command line: settle rune sequences under a stylistic-set configuration and print, per position, the candidate table, every elimination with the file and record that caused it, and the ranking stage that chose the winner.

usage: uv run python -m engine.pipeline.explain <sequence>... [--features <list>]...
For example: uv run python -m engine.pipeline.explain E665:E670:E665 --features ss03

`ams-build explain` (`engine/build-rs`) reads the arguments, settles and writes the report; its `main.rs` gives the command line and the messages, and its `explain.rs` the report. This module loads the rune files and hands the binary their dump (`build_exec.run_command_line`).
"""

from __future__ import annotations

from collections.abc import Sequence

from engine.pipeline import spec_load
from engine.tools import build_exec

USAGE = "usage: uv run python -m engine.pipeline.explain <sequence>... [--features <list>]..."
HELP = """\
<sequence>  colon-separated positions, each a rune's name (qsMay), a boundary token (space, zwnj,
            namer-dot) or a hexadecimal code point (E665, U+E665, 0xE665)
--features  stylistic sets, comma-separated (ss03 or ss03,ss05); may be given more than once
"""


def _load_spec():
    return spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(build_exec.run_command_line("explain", argv, _load_spec, USAGE, HELP))


if __name__ == "__main__":
    main()
