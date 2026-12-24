"""Make a whole build of the current sources with the Rust programs and another with the Blood ones, and compare every file the two leave: `make blood-compare`.

The builds go into `rust` and `blood` under `HOME`, one after the other, and nothing under engine/out/ is read or written. Each is made in a child of its own under `AMS_PROGRAMS` (`engine/tools/programs.py`) and runs what a build runs: the build crate's or package's own whole run over tables made from scratch, the four fonts of Mono and Junior, the Manual-pin gate and the kern inventory's position check, so all four programs take part. `AMS_RUNES` narrows both builds to a small alphabet, without Mono and Junior, which hold every rune. The stamps a build takes of its programs' sources differ between the languages by design, so both builds carry `STAMP` in their place, and a difference that is left is one between what the programs write.

A file that differs is named, and so, apart from those, is one that differs only where it records the folder it was built in. The command exits 1 when a file differs otherwise or only one build has it, 2 when a build failed or the sources moved between the two, and 0 when they agree. It ends with the largest process of each table build, which `kernel_exec.TABLE_BUILD_PEAK_BYTES` bounds. Both folders stay for a look until the next run.

Run as: uv run python -m engine.tools.blood_compare
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.tools import blood_build, crate_build, programs, sweep_binary
from engine.tools.peak_rss import format_gb

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "tmp" / "blood-compare"
# What both builds carry where a build records a digest of its programs' sources: the tables' stamp, the table build record's digests and the replay's structure stamp.
STAMP = hashlib.sha256(b"blood-compare").hexdigest()
LANGUAGES = (programs.RUST, programs.BLOOD)
# What stands for a build's own folder when two files are compared again without it.
FOLDER = b"<the build's folder>"


@dataclass(frozen=True)
class Difference:
    """What tells two builds' folders apart, by relative path: files only one holds, files whose content differs, and files that differ only in the folder's name."""

    only: tuple[tuple[str, str], ...]
    content: tuple[str, ...]
    folder: tuple[str, ...]
    files: int

    @property
    def real(self) -> bool:
        return bool(self.only or self.content)


def _files(home: Path) -> set[str]:
    return {path.relative_to(home).as_posix() for path in home.rglob("*") if path.is_file()}


def _without_folder(data: bytes, home: Path) -> bytes:
    """`data` with the folder it was built in, by its absolute path or its path in the checkout, replaced by `FOLDER`."""
    names = [str(home)]
    if home.is_relative_to(ROOT):
        names.append(home.relative_to(ROOT).as_posix())
    for name in names:
        data = data.replace(name.encode(), FOLDER)
    return data


def compare(first: Path, second: Path) -> Difference:
    """Compare every file under two builds' folders, byte for byte, and those that differ again without each folder's own name."""
    held = {first: _files(first), second: _files(second)}
    only = [
        (home.name, name)
        for home, other in ((first, second), (second, first))
        for name in sorted(held[home] - held[other])
    ]
    content: list[str] = []
    folder: list[str] = []
    both = sorted(held[first] & held[second])
    for name in both:
        one, two = (first / name).read_bytes(), (second / name).read_bytes()
        if one == two:
            continue
        same = _without_folder(one, first) == _without_folder(two, second)
        (folder if same else content).append(name)
    return Difference(tuple(only), tuple(content), tuple(folder), len(both))


def report_lines(difference: Difference) -> list[str]:
    """The lines that name what `compare` found, the verdict last."""
    lines = [f"only in {home}: {name}" for home, name in difference.only]
    lines += [f"differs: {name}" for name in difference.content]
    lines += [f"differs only in the folder it names: {name}" for name in difference.folder]
    verdict = "the two builds differ" if difference.real else "the two builds agree"
    return [
        *lines,
        f"blood-compare: {verdict}: {difference.files} files in both, {len(difference.content)} of them different, {len(difference.folder)} different only in the folder they name, {len(difference.only)} in one build only",
    ]


def build(directory: Path) -> dict:
    """Make a whole build of the sources on disk into `directory` with the programs this process runs, and return its seconds, the programs' own compiles left out, and its table build's peaks. Raises `SystemExit` with the reason when the build is red."""
    from engine.pipeline import (
        build_family,
        run_build,
        run_build_exec,
        run_build_gates,
        spec_load,
        table_build_exec,
    )

    spec = spec_load.load_default_spec()
    table_build_exec.ensure_built()
    sweep_binary.ensure_built()
    started = time.perf_counter()
    request = run_build.run_request(spec, directory, STAMP, commit=run_build.head_commit(), fresh_tables=True)
    request["tables"]["record"].update(structure=STAMP, code=STAMP)
    request["tables"]["reuse"]["lines"]["structure"] = STAMP
    request["gates"]["structure"] = STAMP
    answer = run_build_exec.run(request)
    if answer.red is not None:
        raise SystemExit(answer.red.text)
    if spec_load.alphabet_token() is None:
        build_family.build_mono_and_junior(directory)
    for failure in (
        run_build_gates.manual_pin_gate_failure(run_build_gates.run_manual_pin_gate(directory, spec)),
        run_build_gates.kern_inventory_check_failure(directory, STAMP, spec),
    ):
        if failure is not None:
            raise SystemExit(failure)
    return {"seconds": time.perf_counter() - started, "peaks": dict(answer.peaks)}


def _sources() -> str:
    """The digest of what both builds are made from: every file of the checkout's engine/ and glyph_data/ that git does not ignore, and the glyph-name map."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"]
        + ["engine", "glyph_data", "reference", "uv.lock", "postscript_glyph_names.yaml"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return crate_build.digest(ROOT, [ROOT / name for name in sorted(set(listed.split("\0")) - {""})])


def _made(language: str) -> dict | None:
    """Make `language`'s build in a child and return what it says of itself, or None when it failed, which the child's own output explains."""
    directory, answer = HOME / language, HOME / f"{language}.json"
    shutil.rmtree(directory, ignore_errors=True)
    answer.unlink(missing_ok=True)
    directory.mkdir(parents=True)
    print(f"blood-compare: the {language} build, into {directory.relative_to(ROOT)}", flush=True)
    finished = subprocess.run(
        [sys.executable, "-m", "engine.tools.blood_compare", "--build", str(directory), str(answer)],
        cwd=ROOT,
        env={**os.environ, programs.ENV: language},
    )
    return json.loads(answer.read_text()) if finished.returncode == 0 else None


def _peak(made: dict) -> str:
    tables = made["peaks"].get("tables") or {}
    readings = [
        f"{format_gb(tables[name])} GB {name}" for name in ("resident", "footprint") if tables.get(name)
    ]
    return ", ".join(readings) or "not read"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.blood_compare",
        description="Make a whole build with the Rust programs and another with the Blood ones, and compare every file the two leave.",
    )
    parser.add_argument(
        "--build", nargs=2, type=Path, metavar=("DIRECTORY", "ANSWER"), help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if args.build is not None:
        directory, answer = args.build
        try:
            answer.write_text(json.dumps(build(directory)))
        except RuntimeError as error:
            print(f"blood-compare: {error}", file=sys.stderr)
            return 1
        return 0
    from engine.review import store_lock

    HOME.mkdir(parents=True, exist_ok=True)
    try:
        with store_lock.hold_flock(store_lock.lock_path_for(HOME), blocking=False):
            return _compare_languages()
    except store_lock.LockBusy:
        print(f"blood-compare: another run is using {HOME.relative_to(ROOT)}", file=sys.stderr)
        return 2
    except blood_build.BloodError as error:
        print(f"blood-compare: {error}", file=sys.stderr)
        return 2


def _compare_languages() -> int:
    blood_build.find_compiler(ROOT)
    before = _sources()
    made: dict[str, dict] = {}
    for language in LANGUAGES:
        answer = _made(language)
        if answer is None:
            print(f"blood-compare: the {language} build failed, so nothing was compared", file=sys.stderr)
            return 2
        made[language] = answer
    if _sources() != before:
        print("blood-compare: the sources changed while the builds ran; run it again", file=sys.stderr)
        return 2
    difference = compare(*(HOME / language for language in LANGUAGES))
    for line in report_lines(difference):
        print(line)
    for language, answer in made.items():
        print(
            f"blood-compare: {language}: {answer['seconds']:.0f} s, the table build's largest process {_peak(answer)}"
        )
    return 1 if difference.real else 0


if __name__ == "__main__":
    sys.exit(main())
