"""Print the engine's settlement of codepoint windows in every probed configuration, or under any one combination of the stylistic sets: each window's settled cells and the junctions between them.

usage: uv run python engine/tools/probe.py <window>... [--features ss03,ss07]
For example: uv run python engine/tools/probe.py E653:E666:E652 E652:E67A

Every argument is a window, and the output is one `=== window X ===` block per argument, in argument order, each what that window prints when probed alone. The windows settle from the rune files as they stand, never from a build's tables, so `--features` takes any combination, and a note in the block says when the build has no table for it. `ams-build probe` (`engine/build-rs`) reads the windows, settles and writes the blocks; its `probe.rs` gives the output. This script hands the binary the dump of the rune files the spec loader loads, narrowed by the alphabet switch when it is set (`spec_load.default_dump`, `build_exec.run_command_line`).
"""

import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.pipeline import build_exec, spec_load

USAGE = "usage: uv run python engine/tools/probe.py <window>... [--features ss03,ss07]"
HELP = """\
<window>    colon-separated hexadecimal code points (E653:E666:E652), settled in each settlement
            configuration and the isolated overlay
--features  comma-separated stylistic sets (ss03,ss07): settle under that one combination instead,
            whether or not the build has a table for it
"""


def _spec_dump() -> bytes:
    return spec_load.default_dump(switch=True)


def main(argv: Sequence[str] | None = None) -> None:
    raise SystemExit(build_exec.run_command_line("probe", argv, _spec_dump, USAGE, HELP))


if __name__ == "__main__":
    main()
