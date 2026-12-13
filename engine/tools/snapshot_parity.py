"""Hold the snapshot side the sweep binary runs (`engine/tools/snapshot_exec.py`) to the Python it stands beside, over the same inputs: a snapshot taken into a home (`snapshot.take` and `snapshot_exec.take`), a snapshot checked (`snapshot.load` and `snapshot_exec.load`), a configuration's window diff (`window_diff.diff_config` and `snapshot_exec.diff_config`), and the accept's sweep and its record (`accept_sweep.ensure` and `snapshot_exec.ensure`).

`compare_homes` lists every way two homes differ: a snapshot directory, `current`, or a file in one and not the other, or a file whose bytes, mode or link differ. Two snapshots' files hold the same bytes but for three things: `snapshot.json`'s `taken_at`, which is the clock's; the packed bytes of a gzipped file, which `snapshot.py` packs with zlib and the crate with `miniz_oxide`, so their unpacked bytes are compared and the packed ones counted apart (`HomeComparison.packed`); and nothing else. A windows file both homes link must be the same file. `compare_records` lists how two sweep records differ, but for `ran_at` and the cost's times and peaks (`TIMING_FIELDS`). `compare_diffs` lists how two window diffs differ, but for their times and peaks. `stand_in_build` makes a build directory of a snapshot, its windows parts hard links to the snapshot's, so one snapshot can be taken again or swept against another.

`engine/test_snapshot_exec.py` runs it over the mini fixture's builds, and the command line over real builds and snapshots, which no engine test may read:

    uv run python -m engine.tools.snapshot_parity take --tables <dir> [--seed-home <home>] [--work <dir>] [--repo-root <root>]
    uv run python -m engine.tools.snapshot_parity load <snapshot-dir>
    uv run python -m engine.tools.snapshot_parity diff <old-windows> <new-build> <config>
    uv run python -m engine.tools.snapshot_parity sweep --snapshot <dir> --tables <dir> [--context N] [--work <dir>] [--repo-root <root>] [--scan-threads N]
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from engine.pipeline import table
from engine.review import accept_sweep, snapshot, tablediff, window_diff
from engine.review.enrich import load_spec
from engine.tools import snapshot_exec

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
# The cost fields that are times or peaks, which no two runs share.
TIMING_FIELDS = ("diff_seconds", "seconds", "peak_diff_bytes", "peak_scan_bytes")


@dataclass(frozen=True)
class HomeComparison:
    """How two homes differ (`differences`, empty when they agree but for what the module docstring allows), and how many gzipped files hold the same content in other packed bytes."""

    differences: tuple[str, ...]
    packed: int

    @property
    def agrees(self) -> bool:
        return not self.differences


def _files(root: Path) -> dict[str, Path]:
    return (
        {path.relative_to(root).as_posix(): path for path in sorted(root.rglob("*"))} if root.is_dir() else {}
    )


def _without_time(text: bytes) -> bytes:
    record = json.loads(text)
    if isinstance(record, dict) and "taken_at" in record:
        record["taken_at"] = None
    return json.dumps(record, indent=1).encode()


def compare_homes(python: Path, rust: Path) -> HomeComparison:
    """Every way the home `python` differs from the home `rust`, as the module docstring says."""
    files = [_files(Path(python)), _files(Path(rust))]
    differences: list[str] = []
    packed = 0
    for name in sorted(set(files[0]) | set(files[1])):
        if name not in files[0] or name not in files[1]:
            differences.append(f"{name}: only in the {'Rust' if name in files[1] else 'Python'} home")
            continue
        left, right = files[0][name], files[1][name]
        if left.is_dir() != right.is_dir():
            differences.append(f"{name}: a directory in one home only")
            continue
        if (os.stat(left).st_mode & 0o7777) != (os.stat(right).st_mode & 0o7777):
            differences.append(
                f"{name}: mode {oct(os.stat(left).st_mode & 0o7777)} in the Python home, {oct(os.stat(right).st_mode & 0o7777)} in the Rust home"
            )
        if left.is_dir():
            continue
        if Path(name).parts[-2:-1] == (snapshot.WINDOWS_DIR,) and os.stat(left).st_nlink > 1:
            if os.stat(left).st_ino != os.stat(right).st_ino:
                differences.append(f"{name}: the Python home links one file and the Rust home another")
            continue
        left_bytes, right_bytes = left.read_bytes(), right.read_bytes()
        if name.endswith(snapshot.RECORD_NAME):
            if _without_time(left_bytes) != _without_time(right_bytes):
                differences.append(f"{name}: the records differ beyond taken_at")
            elif left_bytes.count(b"\n") != right_bytes.count(b"\n") or len(left_bytes) != len(right_bytes):
                differences.append(f"{name}: the records are not written alike")
            continue
        if name.endswith(".gz"):
            try:
                same = gzip.decompress(left_bytes) == gzip.decompress(right_bytes)
            except (OSError, EOFError) as error:
                differences.append(f"{name}: does not unpack ({error})")
                continue
            if not same:
                differences.append(f"{name}: the unpacked bytes differ")
            elif left_bytes != right_bytes:
                packed += 1
            continue
        if left_bytes != right_bytes:
            differences.append(f"{name}: the bytes differ")
    return HomeComparison(tuple(differences), packed)


def compare_records(python: dict | None, rust: dict | None) -> list[str]:
    """How two sweep records differ, but for `ran_at` and the cost's `TIMING_FIELDS`."""

    def stripped(record: dict | None) -> dict | None:
        if record is None:
            return None
        copied: dict = json.loads(json.dumps(record))
        copied.pop("ran_at", None)
        for field in TIMING_FIELDS:
            (copied.get("cost") or {}).pop(field, None)
        return copied

    left, right = stripped(python), stripped(rust)
    if left == right:
        return []
    if left is None or right is None:
        return [f"only the {'Python' if left is not None else 'Rust'} sweep holds a record"]
    return [
        f"{key}: {json.dumps(left.get(key))[:300]} != {json.dumps(right.get(key))[:300]}"
        for key in sorted(set(left) | set(right))
        if left.get(key) != right.get(key)
    ]


def compare_diffs(python: window_diff.ConfigDiff, rust: window_diff.ConfigDiff) -> list[str]:
    """How two window diffs differ, but for their times and peaks."""
    left = dataclasses.replace(python, seconds=0.0, peak_bytes=0)
    right = dataclasses.replace(rust, seconds=0.0, peak_bytes=0)
    if left == right:
        return []
    differences = [
        f"{field}: {getattr(left, field)} != {getattr(right, field)}"
        for field in ("config", "groups", "differing", "one_sided", "windows")
        if getattr(left, field) != getattr(right, field)
    ]
    for at, (one, other) in enumerate(zip(left.cells, right.cells)):
        if one != other:
            differences.append(f"cell {at}: {one} != {other}")
    if len(left.cells) != len(right.cells):
        differences.append(f"{len(left.cells)} cells != {len(right.cells)} cells")
    return differences


def stand_in_build(snapshot_dir: Path, directory: Path) -> Path:
    """A build directory standing for the snapshot in `snapshot_dir`: its tables and kern table unpacked under the names a build gives them, its font copied, and every file of its windows outputs hard-linked beside them, with no kerning inventory."""
    other = snapshot.load(Path(snapshot_dir))
    directory.mkdir(parents=True, exist_ok=True)
    unpacked = [(snapshot.KERN_SOURCE, other.kern)]
    for config in other.configs:
        unpacked += [
            (f"settlement-{config}.tsv", other.settlement_path(config)),
            (f"joins-{config}.tsv", other.joins_path(config)),
        ]
    for path in sorted(other.windows.iterdir()):
        os.link(path, directory / path.name)
    for name, path in unpacked:
        (directory / name).write_bytes(gzip.decompress(path.read_bytes()))
    shutil.copyfile(other.font, directory / snapshot.FONT_NAME)
    return directory


def clone_into(source: Path, target: Path) -> None:
    """Copy the tree at `source` into `target` as clones of its files (`cp -c`, which APFS makes without copying a byte), so a home seeded from a checkout's snapshots leaves the checkout's files and their link counts as they were."""
    target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-cR", f"{source}/.", str(target)], check=True)


def _outcome(run: Callable[[], object]) -> tuple[object | None, str | None, float]:
    """`run`'s value, or the message of the refusal it raised, and its wall time."""
    started = time.perf_counter()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return run(), None, time.perf_counter() - started
    except (snapshot.SnapshotError, accept_sweep.SweepError, ValueError, OSError) as error:
        return None, str(error) or type(error).__name__, time.perf_counter() - started


@dataclass(frozen=True)
class TakeResult:
    """Both takes' ends, each a refusal's message or None, and how the two homes compare."""

    python: str | None
    rust: str | None
    comparison: HomeComparison

    @property
    def agrees(self) -> bool:
        return (self.python is None) == (self.rust is None) and self.comparison.agrees


def run_take(
    work: Path,
    tables: Path,
    *,
    spec,
    repo_root: Path = REPO_ROOT,
    seed: Callable[[Path], object] | None = None,
    configs=tablediff.SETTLED_CONFIGS,
) -> TakeResult:
    """Take a snapshot of `tables` into `work/python/home` with `snapshot.take` and into `work/rust/home` with the binary, each home emptied first and given `seed`'s contents when it is given, and compare the two homes, which a take that refuses must leave as they were seeded."""
    homes = {side: Path(work) / side / "home" for side in ("python", "rust")}
    for home in homes.values():
        shutil.rmtree(home.parent, ignore_errors=True)
        home.mkdir(parents=True)
        if seed is not None:
            seed(home)
    _, python, _ = _outcome(
        lambda: snapshot.take(tables, homes["python"], spec=spec, repo_root=repo_root, configs=configs)
    )
    _, rust, _ = _outcome(
        lambda: snapshot_exec.take(tables, homes["rust"], spec=spec, repo_root=repo_root, configs=configs)
    )
    return TakeResult(python, rust, compare_homes(homes["python"], homes["rust"]))


@dataclass(frozen=True)
class SweepResult:
    """Both sweeps' ends, each a refusal's message or None, their outcomes, and how their records and record files differ."""

    python: str | None
    rust: str | None
    python_outcome: accept_sweep.Outcome | None
    rust_outcome: accept_sweep.Outcome | None
    differences: tuple[str, ...]

    @property
    def agrees(self) -> bool:
        return (self.python is None) == (self.rust is None) and not self.differences


def run_sweep(
    work: Path,
    home: Path,
    tables: Path,
    *,
    spec,
    repo_root: Path = REPO_ROOT,
    context: int,
    seed: Callable[[Path], object] | None = None,
    run: bool = True,
    diff=None,
    threads: int = 1,
) -> SweepResult:
    """Run `accept_sweep.ensure` with its record at `work/python/accept-sweep.json` and the binary's sweep with its record at `work/rust/accept-sweep.json`, over `home`'s current snapshot and `tables`, each record's directory emptied first and given `seed`'s contents when it is given, and compare the two outcomes and the two record files. `diff` replaces the Python sweep's pool of window diffs, as a test runs them in its own process."""
    paths = {side: Path(work) / side / "accept-sweep.json" for side in ("python", "rust")}
    for path in paths.values():
        shutil.rmtree(path.parent, ignore_errors=True)
        path.parent.mkdir(parents=True)
        if seed is not None:
            seed(path)
    arguments = {
        "store": paths["python"],
        "tables": tables,
        "home": home,
        "run": run,
        "spec": spec,
        "repo_root": repo_root,
        "ordinary_context": context,
    }
    python_value, python, _ = _outcome(
        lambda: accept_sweep.ensure(
            **arguments,
            record_path=paths["python"],
            say=lambda _line: None,
            **({"diff": diff} if diff is not None else {}),
            scan=lambda work_: accept_sweep.run_scan(work_, threads=threads),
        )
    )
    rust_value, rust, _ = _outcome(
        lambda: snapshot_exec.ensure(
            **arguments, record_path=paths["rust"], threads=threads, say=lambda _line: None
        )
    )
    differences: list[str] = []
    python_outcome = python_value if isinstance(python_value, accept_sweep.Outcome) else None
    rust_outcome = rust_value if isinstance(rust_value, accept_sweep.Outcome) else None
    if python_outcome is not None and rust_outcome is not None:
        differences += compare_records(python_outcome.record, rust_outcome.record)
        if python_outcome.swept != rust_outcome.swept:
            differences.append(f"swept {python_outcome.swept} != {rust_outcome.swept}")
        files = [path.read_bytes() if path.is_file() else None for path in paths.values()]
        if (files[0] is None) != (files[1] is None):
            differences.append("only one side wrote a record file")
        elif files[0] is not None and files[1] is not None:
            differences += [
                f"record file: {line}" for line in compare_records(json.loads(files[0]), json.loads(files[1]))
            ]
            if files[0].count(b"\n") != files[1].count(b"\n"):
                differences.append("record file: the two are not written alike")
    elif (python is None) != (rust is None):
        differences.append(
            f"only the {'Python' if python is not None else 'Rust'} sweep refused: {python or rust}"
        )
    return SweepResult(python, rust, python_outcome, rust_outcome, tuple(differences))


def _spec(repo_root: Path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return load_spec(repo_root)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    taking = commands.add_parser("take")
    taking.add_argument("--tables", type=Path, required=True)
    taking.add_argument(
        "--seed-home", type=Path, help="a home whose snapshots and current both homes start with"
    )
    taking.add_argument("--work", type=Path, default=Path("tmp") / "snapshot-parity")
    taking.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    loading = commands.add_parser("load")
    loading.add_argument("directory", type=Path)
    diffing = commands.add_parser("diff")
    diffing.add_argument("old", type=Path)
    diffing.add_argument("new", type=Path)
    diffing.add_argument("config")
    sweeping = commands.add_parser("sweep")
    sweeping.add_argument("--snapshot", type=Path, required=True)
    sweeping.add_argument("--tables", type=Path, required=True)
    sweeping.add_argument("--context", type=int, default=2)
    sweeping.add_argument("--work", type=Path, default=Path("tmp") / "snapshot-parity")
    sweeping.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    sweeping.add_argument("--scan-threads", type=int, default=1)
    args = parser.parse_args(argv)
    if args.command == "take":
        seed = None
        if args.seed_home is not None:
            seed = lambda home: clone_into(args.seed_home, home)  # noqa: E731
        result = run_take(
            args.work, args.tables, spec=_spec(args.repo_root), repo_root=args.repo_root, seed=seed
        )
        print(
            f"Python: {result.python or 'took'}; Rust: {result.rust or 'took'}; {result.comparison.packed} gzipped files packed differently",
            file=sys.stderr,
        )
        for line in result.comparison.differences:
            print(line)
        if not result.agrees:
            raise SystemExit("the two homes differ")
        return
    if args.command == "load":
        python, python_refusal, python_seconds = _outcome(lambda: snapshot.load(args.directory))
        rust, rust_refusal, rust_seconds = _outcome(lambda: snapshot_exec.load(args.directory))
        print(f"Python {python_seconds:.2f}s, Rust {rust_seconds:.2f}s", file=sys.stderr)
        records = [found.record if isinstance(found, snapshot.Snapshot) else None for found in (python, rust)]
        if (python_refusal is None) != (rust_refusal is None) or records[0] != records[1]:
            raise SystemExit(f"the loads differ: {python_refusal!r} / {rust_refusal!r}")
        return
    if args.command == "diff":
        python = window_diff.diff_config(args.old, args.new, args.config)
        rust = snapshot_exec.diff_config(args.old, args.new, args.config)
        for line in compare_diffs(python, rust):
            print(line)
        return
    home = args.work / "home"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    name = json.loads((args.snapshot / snapshot.RECORD_NAME).read_text(encoding="utf-8"))["digest"][
        : snapshot.DIGEST_NAME_LENGTH
    ]
    clone_into(args.snapshot, home / name)
    (home / "current").write_text(name + "\n", encoding="utf-8")
    result = run_sweep(
        args.work,
        home,
        args.tables,
        spec=_spec(args.repo_root),
        repo_root=args.repo_root,
        context=args.context,
        threads=args.scan_threads,
    )
    print(f"Python: {result.python or 'answered'}; Rust: {result.rust or 'answered'}", file=sys.stderr)
    for line in result.differences:
        print(line)
    if not result.agrees:
        raise SystemExit("the two sweeps differ")


if __name__ == "__main__":
    main()
