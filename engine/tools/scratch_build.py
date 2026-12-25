"""Build the pipeline from any runes directory into any out dir and run the defect gates, so candidate policy records can be build-tested without touching glyph_data/runes/ or the shared engine/out/build/ artifacts.

Usage:
    uv run python engine/tools/scratch_build.py <runes_dir> <out_dir> [--configs a,b]

`--configs` narrows the table build to that list, in the order given (`request_configs`). Its names are the settlement configurations `configs_from` accepts, checked before the spec is resolved and dumped. Without it, the build covers the settlement set. A run whose search reads only `default`'s rows can pass `--configs default` and pay for one configuration's enumeration. A narrowed build writes the same window enumerations and join tables as the whole set, but its settlement tables can differ, because the whole set's fold takes in the windows each configuration keeps live that another's rules would answer wrongly in the shipped order (`engine/kernel-blood/crossconfig.blood`), and a narrowed build has fewer configurations to take them from. The Blood kernel enumerates every configuration from scratch, so a narrowed build saves the enumerations of the ones it leaves out, whether or not it includes `default`.

The out dir may not resolve under engine/out/build (`scratch_out_dir`), whether or not the run is narrowed. A narrowed build there would rewrite the settlement and join files of the configurations it names and leave the others as the last whole build wrote them, because a table build deletes no file of a configuration it was not asked for. The directory's readers (the snapshot take and the review corpus's table diff read it as one build) cannot tell that mixed set from a whole one. A whole-set build there would rewrite every table and `Senior-Regular.otf` from the candidate's runes under a stamp no fingerprint gives. The artifact cycle's run_build skip key hashes the repo's inputs and only checks that those files exist, so the next pass would build the review corpus over the candidate's font.

The last line it prints is a JSON line with the configurations built (`configs`) and the defect gate's errors (`defect_errors`). The build is run_build's own two stages over other sources: the build binary's table build and its after-tables run (`build_font`), which leave the tables, the emitted files, both fonts and the summaries in the out dir as a build leaves them. What run_build adds, it leaves out: the outgoing check, the gates over the tables, the kern inventory, the Manual pins and every record of a green build.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.pipeline import after_tables_exec, conform, defects, glyph_chain_exec, run_build, table_build_exec
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.spec_load import (
    DEFAULT_REGISTRY_PATH,
    DEFAULT_SCHEMA_DIR,
    load_spec,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"


def configs_from(requested: str) -> list[str]:
    """Return the configurations `--configs` names, in its order. An unknown name exits here, before the spec is resolved and dumped, with a message that lists the valid names. `engine/tools/memory_series.py` reads its `--configs` through this too."""
    offered = dict.fromkeys((*conform.SETTLEMENT_CONFIGS, "default"))
    tokens = [token.strip() for token in requested.split(",") if token.strip()]
    unknown = [token for token in tokens if token not in offered]
    if not tokens:
        raise SystemExit(
            f"--configs {requested!r} names no configuration; the tokens are {', '.join(offered)}"
        )
    if unknown:
        raise SystemExit(f"no such configuration: {', '.join(unknown)}; the tokens are {', '.join(offered)}")
    return tokens


def request_configs(requested: str) -> list[str]:
    """Return the configurations for the build. An empty request gives the settlement set, and a named request that list, in the order named."""
    if not requested:
        return list(conform.SETTLEMENT_CONFIGS)
    return list(configs_from(requested))


def scratch_out_dir(requested: str) -> Path:
    """Return the resolved out dir, and exit when it is under engine/out/build."""
    out_dir = Path(requested).resolve()
    if out_dir == BUILD_OUT or BUILD_OUT in out_dir.parents:
        raise SystemExit(
            f"refusing out_dir {out_dir}: a scratch build under {BUILD_OUT} rewrites the live tables and Senior-Regular.otf from the candidate's runes, and the artifact cycle's run_build skip key cannot see that, so the next pass would build the review corpus over the candidate's font"
        )
    return out_dir


def build_font(spec: ResolvedSpec, out_dir: Path, build_configs: Sequence[str]) -> dict:
    """Build `spec`'s tables for `build_configs` into `out_dir` (`table_build_exec.write_tables`), stamped `table_build_exec.UNNAMED_INPUTS`, since no fingerprint names a scratch build's sources, then run the build binary's after-tables run over them (`after_tables_exec.run`) with the reviewed contact allow-list, as run_build does, less the kern inventory. It writes the emitted files, both fonts whole and the summaries there, and this returns the pipeline summary. Raises `table_build_exec.TableBuildError` for a table build that fails, the exception of each class the binary refuses with (`after_tables_exec.REFUSED`), and `after_tables_exec.AfterTablesRunError` for a run that gives no answer."""
    out_dir.mkdir(parents=True, exist_ok=True)
    inputs = table_build_exec.UNNAMED_INPUTS
    table_build_exec.write_tables(spec, out_dir, inputs, configs=build_configs)
    return after_tables_exec.run(
        spec,
        out_dir,
        build_configs,
        inputs,
        out_dir,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
    ).summary


def build_and_check(runes_dir: Path, out_dir: Path, build_configs: Sequence[str]) -> dict:
    spec = load_spec(runes_dir, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR)
    summary = build_font(spec, out_dir, build_configs)
    return {"configs": list(build_configs), "defect_errors": summary["defect_errors"]}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("runes_dir")
    ap.add_argument("out_dir")
    ap.add_argument(
        "--configs",
        default="",
        help=f"comma-separated settlement configurations to build, from {', '.join(conform.SETTLEMENT_CONFIGS)}; the default builds the settlement set; a set that does not name default enumerates from scratch and saves far less than `default` alone",
    )
    args = ap.parse_args(argv)
    build_configs = request_configs(args.configs)
    out_dir = scratch_out_dir(args.out_dir)
    runes_dir = Path(args.runes_dir).resolve()
    print(json.dumps(build_and_check(runes_dir, out_dir, build_configs)))


if __name__ == "__main__":
    main()
