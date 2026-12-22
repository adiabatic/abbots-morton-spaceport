"""Write into `sweep-run/` beside this file the mini font the inventory check's command-line tests read (`engine/sweep-rs/tests/check_inventory.rs`): `Senior.otf`, the font `engine/test_sweep_boundary.py`'s `build_mini` compiles, with the kern lookup, two ligatures, the ZWNJ lock, the ss10 copies and a cosmetic set. The sweep's own tests read the same build from `sweep-mini/` (`make_sweep_mini.py`).

Run it from the repository root, after a change to the mini fixture, with `uv run python engine/sweep-rs/tests/fixtures/make_sweep_run.py`; it compiles the font anew.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = HERE / "sweep-run"
FONT = OUT / "Senior.otf"


def main() -> None:
    from engine.test_sweep_boundary import build_mini

    with tempfile.TemporaryDirectory(prefix="ams-sweep-run-mini-") as scratch:
        mini = build_mini(Path(scratch) / "mini")
        OUT.mkdir(exist_ok=True)
        shutil.copyfile(mini.font, FONT)


if __name__ == "__main__":
    main()
