"""Write the answers of `fixtures/kept/*.json.gz` again, which `kept_answers_tests.blood` holds the program to.

    uv run python engine/build-blood/fixtures/make_kept_answers.py PROGRAM [CASE...]

runs `PROGRAM compile` (PROGRAM is an `ams-build` binary) over the requests each case keeps and puts its answers in place of the kept ones, for every case or the named ones. It prints each run whose answer changed; `--show` prints what changed too. With `--check` it writes nothing and exits 1 when an answer differs.

A case is one gzipped JSON object:

- `about`: what the case holds;
- `files`: the input files every run of it starts from, by name, each a string with one character for each byte. `@AT@` stands for the folder of the run;
- `runs`: each with its `name`, its own `files`, which stand over the case's, and its answer. The request is the file `request.json`;
- `program`: the SHA-256 of the program the answers are from.

The answer of a run is `refused`, whether the program ends with another status than 0, `printed` (standard output) and `wrote`, the files it wrote. What it says on standard error is not kept. A feature file is kept as a string, as the inputs are. A font is kept as its `size`, its `sha256` and its `tables` by tag in the order of the file, each as its bytes in hexadecimal, or as its length and SHA-256 when it is longer than WHOLE bytes.

The checked-in answers are those of the Rust program `ams-build` built from commit 0ce1e4de (`engine/build-rs/`). To move an answer on purpose, run this with a new build of the Blood program and read every line `--show` prints against the change. Then run the package's tests: this writes an answer without looking at any test, and the tests hold what is stated by hand.
"""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

KEPT = Path(__file__).resolve().parent / "kept"
WHOLE = 1000


def lay(files: dict[str, str], at: str) -> None:
    for name, text in files.items():
        (Path(at) / name).write_bytes(text.replace("@AT@", at).encode("latin-1"))


def kept_table(data: bytes) -> str:
    if len(data) <= WHOLE:
        return data.hex()
    return f"{len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}"


def kept_font(path: Path) -> dict[str, Any]:
    tables: dict[str, str] = {}
    with open(path, "rb") as font:
        digest = hashlib.file_digest(font, "sha256").hexdigest()
        size = font.tell()
        font.seek(4)
        count = int.from_bytes(font.read(2), "big")
        for place in range(count):
            font.seek(12 + 16 * place)
            record = font.read(16)
            font.seek(int.from_bytes(record[8:12], "big"))
            tables[record[:4].decode("latin-1")] = kept_table(font.read(int.from_bytes(record[12:], "big")))
    return {"size": size, "sha256": digest, "tables": tables}


def kept_file(path: Path, at: str) -> str | dict[str, Any]:
    """A file as it is kept: a font by its tables, and any other as text."""
    if path.suffix == ".otf":
        return kept_font(path)
    return path.read_bytes().decode("latin-1").replace(at, "@AT@")


def answer(program: str, shared: dict[str, str], run: dict[str, Any], at: str) -> dict[str, Any]:
    """`run` with what `program` answers in `at`, an empty folder."""
    lay({**shared, **run["files"]}, at)
    before = set(os.listdir(at))
    done = subprocess.run(
        [program, "compile", f"{at}/request.json"], stdin=subprocess.DEVNULL, capture_output=True, timeout=120
    )
    if done.returncode not in (0, 1, 2):
        sys.exit(
            f"{program} ends with status {done.returncode} on the run '{run['name']}', which is no answer"
        )
    wrote = {name: kept_file(Path(at) / name, at) for name in sorted(set(os.listdir(at)) - before)}
    return {
        "name": run["name"],
        "files": run["files"],
        "refused": done.returncode != 0,
        "printed": done.stdout.decode("latin-1").replace(at, "@AT@"),
        "wrote": wrote,
    }


def answered(program: str, case: dict[str, Any]) -> dict[str, Any]:
    """`case` with the answers of `program`."""
    runs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="ams-build-kept-") as scratch:
        for place, run in enumerate(case["runs"]):
            at = f"{os.path.realpath(scratch)}/{place}"
            os.makedirs(at)
            runs.append(answer(program, case["files"], run, at))
    with open(program, "rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    return dict(case, runs=runs, program=digest)


def differences(before: Any, after: Any, path: str = "") -> list[tuple[str, Any, Any]]:
    """Each place where two answers differ, by its path."""
    if isinstance(before, dict) and isinstance(after, dict):
        out: list[tuple[str, Any, Any]] = []
        for key in {**before, **after}:
            out += differences(before.get(key), after.get(key), f"{path}, {key}" if path else str(key))
        return out
    return [] if before == after else [(path, before, after)]


def read(path: Path) -> dict[str, Any]:
    return json.loads(gzip.decompress(path.read_bytes()))


def write(path: Path, case: dict[str, Any]) -> None:
    path.write_bytes(
        gzip.compress(json.dumps(case, ensure_ascii=False, indent=1).encode(), compresslevel=9, mtime=0)
    )


def main(arguments: list[str]) -> int:
    flags = {argument for argument in arguments if argument in ("--check", "--show")}
    program, *names = [argument for argument in arguments if argument not in flags]
    program = shutil.which(program) or sys.exit(f"{program} is not a program")
    changed = 0
    for path in sorted(KEPT.glob("*.json.gz")):
        name = path.name.removesuffix(".json.gz")
        if names and name not in names:
            continue
        old = read(path)
        new = answered(os.path.realpath(program), old)
        for before, after in zip(old["runs"], new["runs"]):
            found = differences(before, after)
            if found:
                changed += 1
                print(f"{name}, {after['name']}: {'; '.join(place for place, _, _ in found)} changed")
            if "--show" in flags:
                for place, was, now in found:
                    print(f"- {place}: {str(was)[:4000]}\n+ {place}: {str(now)[:4000]}")
        if "--check" not in flags and new != old:
            write(path, new)
    return 1 if changed and "--check" in flags else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
