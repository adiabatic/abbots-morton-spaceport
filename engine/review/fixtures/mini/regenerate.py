"""Regenerate the mini bundle beside this file from the live build output in `engine/out/build`.

The bundle gives the contracts lane a frozen workload without reading `engine/out/`. The tests that read it (the ink comparator's readings of a placed run, the conformance sweep's comparisons) make claims about the code that reads a workload, not about the current build, so a frozen one tests them as well as the live one and takes seconds instead of minutes.

The bundle holds `Senior-Regular.otf`, a copy of the live build's font, which is copied only while it is what the sources on disk make (`ams_program.status`).

Run it after `make build`:

    uv run python engine/review/fixtures/mini/regenerate.py
"""

import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from engine.pipeline import build_lock  # noqa: E402
from engine.tools import ams_program  # noqa: E402

LIVE = REPO_ROOT / "engine" / "out" / "build"
FILES = ("Senior-Regular.otf",)


def main() -> int:
    with build_lock.reading(LIVE):
        told = ams_program.status()["font"]["told"]
        if told:
            print(
                f"the font in {LIVE} is not what the sources make: {told}; run `make build` first",
                file=sys.stderr,
            )
            return 1
        for name in FILES:
            shutil.copyfile(LIVE / name, HERE / name)
    print(f"{', '.join(FILES)} copied", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
