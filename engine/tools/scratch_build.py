"""Build the pipeline from any runes directory into any out dir and run the defect gates, so candidate policy records can be build-tested without touching glyph_data/runes/ or the shared engine/out/build/ artifacts.

Usage:
    uv run python engine/tools/scratch_build.py <runes_dir> <out_dir>

The out dir may be neither engine/out/build nor a directory under it (`scratch_out_dir`). A build into engine/out/build overwrites the live table, both Senior fonts and the summaries with the candidate's. The artifact cycle's next pass sees that, since the fonts no longer have the digests the run_build green record holds (`green_record.artifacts_replaced`) and the tables carry a stamp that is not the current inputs' (`run_build.serialized_tables`), and the stamp leaves it only a full build to repair them with. A pass already running when the scratch build writes is not protected: it can read the candidate's files once its run_build stage is past. A directory under engine/out/build overwrites none of those files; it is refused to keep candidate output out of the directory that holds the live build.

The last line it prints is a JSON line with the defect gate's errors (`defect_errors`) and the first thing that kept the build from passing (`red`), which may be a pin of the Manual's that the candidates change. The build is `ams build --rune-files` (`engine/build-blood/build_command.blood`): every stage and gate of a build, which leave the table, both fonts and the summaries in the out dir as a build leaves them. Nothing vouches for the files.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.pipeline import run_build  # noqa: E402
from engine.tools import ams_program  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"


def scratch_out_dir(requested: str) -> Path:
    """Return the resolved out dir, and exit when it is engine/out/build or under it, giving the reason that holds for which of the two it is (the module docstring)."""
    out_dir = Path(requested).resolve()
    if out_dir == BUILD_OUT:
        raise SystemExit(
            f"refusing out_dir {out_dir}: a scratch build into {BUILD_OUT} overwrites the live table, both Senior fonts and the summaries with the candidate's; the artifact cycle's next pass detects that and repairs it only with a full build, since the tables' stamp no longer matches the current inputs, and a pass already running can read the candidate's files"
        )
    if BUILD_OUT in out_dir.parents:
        raise SystemExit(
            f"refusing out_dir {out_dir}: a scratch build under {BUILD_OUT} would put candidate output in the directory that holds the live build"
        )
    return out_dir


def build_and_check(runes_dir: Path, out_dir: Path) -> dict:
    """Build the font from the rune files in `runes_dir` into `out_dir` and return the defect gate's errors and the build's first red, None for one that passed every gate. A build that stops before its gates raises `SystemExit` with what stopped it."""
    ams_program.ensure_built()
    answer = run_build.build_candidates(runes_dir, out_dir)
    if answer.summary is None:
        assert answer.red is not None
        raise SystemExit(answer.red.message)
    return {
        "defect_errors": answer.summary["defect_errors"],
        "red": None if answer.red is None else answer.red.message,
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("runes_dir")
    ap.add_argument("out_dir")
    args = ap.parse_args(argv)
    out_dir = scratch_out_dir(args.out_dir)
    runes_dir = Path(args.runes_dir).resolve()
    print(json.dumps(build_and_check(runes_dir, out_dir)))


if __name__ == "__main__":
    from engine.tools.command_line import end_with

    end_with(main)
