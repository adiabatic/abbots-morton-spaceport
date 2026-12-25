"""Write the answers of `fixtures/kept/*.json.gz` again, which `kept_answers_tests.blood` holds the program to.

    uv run python engine/sweep-blood/fixtures/make_kept_answers.py PROGRAM [CASE...]

runs PROGRAM (an `ams-sweep` binary) over the inputs each case keeps and puts its answers in place of the kept ones, for every case or the named ones. It prints each run whose answer changed; `--show` prints what changed too. With `--check` it writes nothing and exits 1 when an answer differs.

A case is one gzipped JSON object:

- `about`: what the case holds;
- `files`: the input files every run of it starts from, by path, each a string with one character for each byte. `@AT@` stands for the folder of the run. A file that starts with `#!` can be run;
- `masks`: the keys whose values a run measures or takes from the clock, kept as `0`. Lines that start with `[t] `, which tell times, are left out;
- `runs`: each with its `name`, its own `files`, its `arguments` and standard `input`, whether it `goes_on` in the folder of the run before it, and its answer: `status`, `printed` (standard output), `told` (standard error, null where it is not compared), `wrote` (each file it wrote, with its content), `copied` (each file it wrote whose bytes are those of an input, with the input's path) and `gone` (the files it deleted);
- `program`: the SHA-256 of the program the answers are from.

Every run is told to count what it copies in `counts.tsv` of its folder, which the program writes to only where a case has the file.

The checked-in answers are those of the Rust program `ams-sweep` built from commit 0ce1e4de (`engine/sweep-rs/`). To move an answer on purpose, run this with a new build of the Blood program and read every line `--show` prints against the change. Then run the package's tests: this writes an answer without looking at any test, and the tests hold what is stated by hand.
"""

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

KEPT = Path(__file__).resolve().parent / "kept"
TIME = 1767225600


def lay(files: dict[str, str], at: str) -> None:
    """Write `files` under `at`, all with one time."""
    for name, text in files.items():
        path = Path(at) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.replace("@AT@", at).encode("latin-1"))
        if text.startswith("#!"):
            path.chmod(0o755)
        os.utime(path, (TIME, TIME))


def tree(at: str) -> dict[str, bytes]:
    return {
        str(path.relative_to(at)): path.read_bytes() for path in sorted(Path(at).rglob("*")) if path.is_file()
    }


def without_key(text: str, key: str) -> str:
    """`text` with a 0 in place of the value of every `key`: an object without objects in it, a string, or a number."""
    return re.sub(rf'("{re.escape(key)}": *)(\{{[^}}]*\}}|"[^"]*"|[^,}}\n]*)', r"\g<1>0", text)


def as_kept(data: bytes, at: str, masks: list[str]) -> str:
    text = re.sub(r"(?m)^\[t\] [^\n]*(\n|\Z)", "", data.decode("latin-1").replace(at, "@AT@"))
    for key in masks:
        text = without_key(text, key)
    return text


def answer(program: str, masks: list[str], run: dict[str, Any], at: str) -> dict[str, Any]:
    """`run` with what `program` answers in `at`, where the files of the case are."""
    lay(run["files"], at)
    before = tree(at)
    command = [program, *(argument.replace("@AT@", at) for argument in run["arguments"])]
    done = subprocess.run(
        command,
        input=run["input"].replace("@AT@", at).encode("latin-1"),
        capture_output=True,
        timeout=120,
        env=dict(os.environ, AMS_OUTPUT_COUNTS=f"{at}/counts.tsv"),
    )
    after = tree(at)
    sources = {data: name for name, data in reversed(before.items()) if len(data) > 200}
    told = None if run.get("told", "") is None else as_kept(done.stderr, at, masks)
    new: dict[str, Any] = dict(
        run,
        status=done.returncode,
        printed=as_kept(done.stdout, at, masks),
        told=told,
        wrote={},
        copied={},
        gone=sorted(set(before) - set(after)),
    )
    for name, data in after.items():
        if before.get(name) == data:
            continue
        if data in sources:
            new["copied"][name] = sources[data]
        else:
            new["wrote"][name] = as_kept(data, at, masks)
    return new


def answered(program: str, case: dict[str, Any]) -> dict[str, Any]:
    """`case` with the answers of `program`."""
    runs = []
    with tempfile.TemporaryDirectory(prefix="ams-sweep-kept-") as scratch:
        at = ""
        for place, run in enumerate(case["runs"]):
            if not run["goes_on"]:
                at = f"{os.path.realpath(scratch)}/{place}"
                os.makedirs(at)
                lay(case["files"], at)
            runs.append(answer(program, case["masks"], run, at))
    with open(program, "rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    return dict(case, runs=runs, program=digest)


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
            keys = [key for key in after if before.get(key) != after[key]]
            if keys:
                changed += 1
                print(f"{name}, {after['name']}: {', '.join(keys)} changed")
            if "--show" in flags:
                for key in keys:
                    print(f"- {key}: {str(before.get(key))[:4000]}\n+ {key}: {str(after[key])[:4000]}")
        if "--check" not in flags and new != old:
            write(path, new)
    return 1 if changed and "--check" in flags else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
