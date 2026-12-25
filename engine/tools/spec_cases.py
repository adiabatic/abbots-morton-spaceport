"""Write the answers of the spec loader's pinned cases, `expected.json` in each folder of `engine/spec-blood/fixtures/cases/`, from the Blood loader's own answers. The head of `engine/spec-blood/case_tests.blood` says what a case holds.

Run as: uv run python -m engine.tools.spec_cases [CASE...]

It writes every case, or the named ones, and prints each answer that is new or changed. For a new case, make its folder without an `expected.json` and run this: the case's name also gets its line in `CASE_NAMES` of `engine/spec-blood/case_tests.blood`. A name that is no case's folder, and a folder that lacks a file it needs, stop the command before it writes anything.

The answers come from the package's test that writes them (`TEST`), which reads the names in `VARIABLE`, and not from `ams-spec`: with a ledger the program holds a store to a rune file for every family of its registry, and a case's store has a few of them. So the sources as they stand answer, whatever `AMS_PROGRAMS` says.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from engine.tools import blood_build, blood_harfbuzz, harfbuzz_source

ROOT = blood_build.REPO_ROOT
PACKAGE = blood_build.WORKSPACE / "spec-blood"
CASES = PACKAGE / "fixtures" / "cases"
TESTS = PACKAGE / "case_tests.blood"
TEST = "the answers of the named cases are written"
VARIABLE = "AMS_SPEC_WRITE_CASES"
ANSWER = "expected.json"
# What `blood test` ends with when it ran no test, as when the sources do not compile.
NOTHING_RAN = 2
_LISTED = re.compile(r'(?<=priv const CASE_NAMES: str = """\n)(?:    \w+\n)*(?=    """\n)')


class CaseError(RuntimeError):
    """The answers cannot be written. The message says why."""


def case_names(root: Path) -> list[str]:
    """The name of every case, sorted: everything in the cases' folder but a dotfile, as the tests count them."""
    return sorted(path.name for path in (root / CASES).iterdir() if not path.name.startswith("."))


def lacks(folder: Path) -> list[str]:
    """What the case in `folder` needs and does not have. A `punctuation.yaml` is not among it, because the loader's answer to a missing one is a case too."""
    missing: list[str] = []
    ledger: object = None
    try:
        ledger = json.loads((folder / "case.json").read_text(encoding="utf-8"))["omissions"]
    except OSError, ValueError, KeyError, TypeError:
        pass
    if not isinstance(ledger, bool):
        missing.append('a case.json whose "omissions" is true or false')
    if not (folder / "script.yaml").is_file():
        missing.append("script.yaml")
    if not any((folder / "runes").glob("*.yaml")):
        missing.append("a rune file in runes/")
    if ledger is True and not (folder / "ligature-omissions.yaml").is_file():
        missing.append("ligature-omissions.yaml")
    return missing


def _check(root: Path, names: Sequence[str]) -> None:
    """Raise `CaseError` unless each of `names` is a case with all it needs."""
    problems: list[str] = []
    # A disk that ignores case also finds a folder by a name that is not its own.
    held = case_names(root)
    for name in names:
        folder = root / CASES / name
        if not re.fullmatch(r"\w+", name):
            problems.append(f"{name!r} is no case's name, which holds letters, digits and underscores alone")
        elif name not in held or not folder.is_dir():
            problems.append(f"{CASES} holds no folder named {name}")
        elif missing := lacks(folder):
            problems.append(f"{CASES / name} lacks {', '.join(missing)}")
    if problems:
        raise CaseError("\n".join([*problems, "nothing is written"]))


def _answers(root: Path, names: Sequence[str]) -> dict[str, bytes | None]:
    paths = {name: root / CASES / name / ANSWER for name in names}
    return {name: path.read_bytes() if path.is_file() else None for name, path in paths.items()}


def _run_writer(root: Path, names: Sequence[str]) -> None:
    """Run the test that writes the answers of `names`. Raises `CaseError` with what the compiler or the test said when it fails."""
    command = blood_build.find_compiler(root)
    environment = blood_build.build_environment(os.environ, blood_build.pinned_version(root))
    with blood_build.store_lock(root):
        blood_build._ensure_packages(command, root)
        blood_harfbuzz.ensure_package_source(root)
        ran = subprocess.run(
            [command, "test", "--exact", "-k", TEST],
            cwd=root / PACKAGE,
            env={**environment, VARIABLE: "\n".join(names)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
    if ran.returncode != 0:
        outcome = (
            "the writing test did not run: nothing is written"
            if ran.returncode == NOTHING_RAN
            else "the writing test failed: some answers may be written"
        )
        raise CaseError(f"{ran.stdout.rstrip()}\n{outcome}")


def list_cases(root: Path, names: Sequence[str]) -> list[str]:
    """Give each of `names` its line in `CASE_NAMES`, and return the ones that had none."""
    path = root / TESTS
    text = path.read_text(encoding="utf-8")
    found = _LISTED.search(text)
    if found is None:
        raise CaseError(f"{TESTS} holds no CASE_NAMES to list the cases in")
    listed = found[0].split()
    added = sorted(set(names) - set(listed))
    if added:
        lines = "".join(f"    {name}\n" for name in sorted([*listed, *added]))
        path.write_text(text[: found.start()] + lines + text[found.end() :], encoding="utf-8")
    return added


def write(root: Path, names: Sequence[str]) -> list[str]:
    """Write the answers of the cases `names`, or of every case when there are none, and return the lines that say what is new or changed."""
    names = sorted(set(names)) or case_names(root)
    _check(root, names)
    before = _answers(root, names)
    _run_writer(root, names)
    after = _answers(root, names)
    if unwritten := [name for name, answer in after.items() if answer is None]:
        raise CaseError(f"the writing test left no {ANSWER} for {', '.join(unwritten)}")
    lines = [
        f"{'new' if before[name] is None else 'changed'}: {CASES / name / ANSWER}"
        for name in names
        if after[name] != before[name]
    ]
    lines += [f"listed in {TESTS}: {name}" for name in list_cases(root, names)]
    return [*lines, f"cases answered: {len(names)}"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the answers of the spec loader's pinned cases.")
    parser.add_argument("cases", nargs="*", metavar="CASE", help="a case's folder name (default: every case)")
    try:
        print("\n".join(write(ROOT, parser.parse_args(argv).cases)))
    except (CaseError, blood_build.BloodError, harfbuzz_source.HarfBuzzSourceError) as error:
        raise SystemExit(f"spec-cases: {error}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
