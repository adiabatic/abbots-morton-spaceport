"""Build the pipeline from any runes directory into any out dir and run the defect gates, so candidate policy records can be build-tested without touching glyph_data/runes/ or the shared engine/out/build/ artifacts.

Usage:
    uv run python engine/tools/scratch_build.py <runes_dir> <out_dir>

The out dir may not resolve under engine/out/build (`scratch_out_dir`). A build there would rewrite the table and `Senior-Regular.otf` from the candidate's runes under a stamp no fingerprint gives. The artifact cycle's run_build skip key hashes the repo's inputs and only checks that those files exist, so the next pass would build the review corpus over the candidate's font.

The last line it prints is a JSON line with the defect gate's errors (`defect_errors`). The build is run_build's own two stages over other sources: the build binary's table build and its after-tables run (`build_font`), which leave the table, the emitted files, both fonts and the summaries in the out dir as a build leaves them. What run_build adds, it leaves out: the outgoing check, the gates over the table, the kern inventory, the Manual pins and every record of a green build.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.pipeline import after_tables_exec, defects, glyph_chain_exec, run_build, table_build_exec
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import (
    DEFAULT_REGISTRY_PATH,
    DEFAULT_SCHEMA_DIR,
    load_spec,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"


def scratch_out_dir(requested: str) -> Path:
    """Return the resolved out dir, and exit when it is under engine/out/build."""
    out_dir = Path(requested).resolve()
    if out_dir == BUILD_OUT or BUILD_OUT in out_dir.parents:
        raise SystemExit(
            f"refusing out_dir {out_dir}: a scratch build under {BUILD_OUT} rewrites the live table and Senior-Regular.otf from the candidate's runes, and the artifact cycle's run_build skip key cannot see that, so the next pass would build the review corpus over the candidate's font"
        )
    return out_dir


def build_font(spec: ResolvedSpec, out_dir: Path) -> dict:
    """Build `spec`'s table into `out_dir` (`table_build_exec.write_tables`), stamped `table_build_exec.UNNAMED_INPUTS`, since no fingerprint names a scratch build's sources, then run the build binary's after-tables run over it (`after_tables_exec.run`) with the reviewed contact allow-list, as run_build does, less the kern inventory. It writes the emitted files, both fonts whole and the summaries there, and this returns the pipeline summary. Raises `table_build_exec.TableBuildError` for a table build that fails, the exception of each class the binary refuses with (`after_tables_exec.REFUSED`), and `after_tables_exec.AfterTablesRunError` for a run that gives no answer."""
    out_dir.mkdir(parents=True, exist_ok=True)
    inputs = table_build_exec.UNNAMED_INPUTS
    table_build_exec.write_tables(spec, out_dir, inputs)
    return after_tables_exec.run(
        spec,
        out_dir,
        inputs,
        out_dir,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
    ).summary


def build_and_check(runes_dir: Path, out_dir: Path) -> dict:
    spec = load_spec(runes_dir, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR)
    return {"defect_errors": build_font(spec, out_dir)["defect_errors"]}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("runes_dir")
    ap.add_argument("out_dir")
    args = ap.parse_args(argv)
    out_dir = scratch_out_dir(args.out_dir)
    runes_dir = Path(args.runes_dir).resolve()
    print(json.dumps(build_and_check(runes_dir, out_dir)))


if __name__ == "__main__":
    main()
