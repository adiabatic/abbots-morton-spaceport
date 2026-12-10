"""Hold the review corpus the sweep binary builds (`review_corpus_exec.build_corpus`) to the one `build.build_table_diff` builds over the same inputs, byte for byte. `run_case` builds both into sibling directories of one work directory, from the same seeded contents when a case gives any, and `compare_dirs` lists every file that is in one directory and not the other or holds other bytes. Two builds that both refuse their inputs agree whatever their messages say; a build that refuses where the other writes a corpus is a difference. `stand_in_build` makes a build directory of a snapshot, so a snapshot can be compared with another.

`engine/test_review_corpus.py` runs it over the mini fixture's builds, and the command line over real snapshots and builds, which no engine test may read:

    uv run python -m engine.tools.review_corpus_parity --snapshot <dir> (--new <dir> | --new-from-snapshot <dir>) [--after-font <otf>] [--sweep <record>] [--work <dir>] [--scan-threads N]
"""

from __future__ import annotations

import argparse
import contextlib
import io
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import table
from engine.review import build, snapshot, tablediff
from engine.tools import review_corpus_exec


@dataclass(frozen=True)
class Outcome:
    """One build's end: `built`, or the refusal's message, and its wall time."""

    refusal: str | None
    seconds: float


@dataclass(frozen=True)
class CaseResult:
    """Both builds' ends and the files their directories differ in, empty when they agree."""

    python: Outcome
    rust: Outcome
    differences: tuple[str, ...]

    @property
    def agrees(self) -> bool:
        return not self.differences


def stand_in_build(snapshot_dir: Path, directory: Path) -> Path:
    """A build directory standing for the snapshot in `snapshot_dir`: its tables and kern table unpacked under the names a build gives them, its font copied, and its windows heads and head files linked beside them, with no kerning inventory."""
    other = snapshot.load(Path(snapshot_dir))
    directory.mkdir(parents=True, exist_ok=True)
    unpacked = [(snapshot.KERN_SOURCE, other.kern)]
    for config in other.configs:
        unpacked += [
            (f"settlement-{config}.tsv", other.settlement_path(config)),
            (f"joins-{config}.tsv", other.joins_path(config)),
        ]
        for source in (
            table.windows_head_path(other.windows, config),
            table.windows_head_file(other.windows, config),
        ):
            (directory / source.name).symlink_to(source)
    for name, path in unpacked:
        with tablediff.open_table(path) as source:
            (directory / name).write_text(source.read(), encoding="utf-8")
    shutil.copyfile(other.font, directory / snapshot.FONT_NAME)
    return directory


def compare_dirs(left: Path, right: Path) -> list[str]:
    """Every file under `left` or `right`, by its path relative to its directory, that the other lacks or holds with other bytes, sorted."""
    files = [
        (
            {path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()}
            if root.is_dir()
            else {}
        )
        for root in (left, right)
    ]
    differences: list[str] = []
    for name in sorted(set(files[0]) | set(files[1])):
        if name not in files[0] or name not in files[1]:
            differences.append(f"{name}: only in {'the Rust' if name in files[1] else 'the Python'} corpus")
        elif files[0][name].read_bytes() != files[1][name].read_bytes():
            differences.append(f"{name}: the bytes differ")
    return differences


def _timed(build_one: Callable[[], object]) -> Outcome:
    started = time.perf_counter()
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            build_one()
    except SystemExit as error:
        return Outcome(str(error), time.perf_counter() - started)
    except review_corpus_exec.CorpusRefusal as error:
        return Outcome(str(error) or "refused", time.perf_counter() - started)
    return Outcome(None, time.perf_counter() - started)


def run_case(
    work: Path,
    snapshot_dir: Path | None,
    new_dir: Path,
    *,
    seed: Callable[[Path], None] | None = None,
    **arguments,
) -> CaseResult:
    """Build the Python corpus into `work/python` and the crate's into `work/rust`, each emptied first and then given `seed`'s contents when it is given, over `snapshot_dir`, `new_dir` and `build.build_table_diff`'s keyword `arguments`, and compare them. A build that raises `SystemExit` or `CorpusRefusal` refused; any other exception propagates."""
    work = Path(work)
    sides = {"python": work / "python", "rust": work / "rust"}
    for out in sides.values():
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        if seed is not None:
            seed(out)
    python = _timed(lambda: build.build_table_diff(sides["python"], snapshot_dir, new_dir, **arguments))
    rust = _timed(lambda: review_corpus_exec.build_corpus(sides["rust"], snapshot_dir, new_dir, **arguments))
    if python.refusal is not None or rust.refusal is not None:
        differences = (
            ()
            if python.refusal is not None and rust.refusal is not None
            else (f"only the {'Python' if python.refusal is not None else 'Rust'} build refused",)
        )
    else:
        differences = tuple(compare_dirs(sides["python"], sides["rust"]))
    return CaseResult(python, rust, differences)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--snapshot",
        type=Path,
        help="the snapshot directory; none builds the corpus of a machine with no snapshot",
    )
    parser.add_argument("--new", type=Path, help="the build directory")
    parser.add_argument(
        "--new-from-snapshot",
        type=Path,
        help="a snapshot directory to stand in for the build (`stand_in_build`), in place of --new",
    )
    parser.add_argument("--after-font", type=Path)
    parser.add_argument("--sweep", type=Path, help="the accept sweep's record, read when it applies")
    parser.add_argument("--work", type=Path, default=Path("tmp") / "review-corpus-parity")
    parser.add_argument("--scan-threads", type=int)
    args = parser.parse_args(argv)
    if (args.new is None) == (args.new_from_snapshot is None):
        parser.error("name the build with exactly one of --new and --new-from-snapshot")
    new = args.new
    if new is None:
        new = args.work / "stand-in"
        shutil.rmtree(new, ignore_errors=True)
        stand_in_build(args.new_from_snapshot, new)
    result = run_case(
        args.work,
        args.snapshot,
        new,
        after_font=args.after_font,
        sweep_path=args.sweep,
        scan_threads=args.scan_threads,
    )
    for side, outcome in (("Python", result.python), ("Rust", result.rust)):
        state = "built" if outcome.refusal is None else f"refused: {outcome.refusal}"
        print(f"{side}: {state} in {outcome.seconds:.2f}s", file=sys.stderr)
    for line in result.differences:
        print(line)
    if not result.agrees:
        raise SystemExit(f"{len(result.differences)} difference(s) between the two corpora under {args.work}")
    print(f"the two corpora under {args.work} are byte for byte the same", file=sys.stderr)


if __name__ == "__main__":
    main()
