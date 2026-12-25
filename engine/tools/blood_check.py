"""The gate of the four Blood packages (`engine/spec-blood`, `engine/kernel-blood`, `engine/sweep-blood`, `engine/build-blood`): `make blood-check`.

It runs, and stops at the first that fails: `blood pkg fetch`, `blood check`, `blood lint`, every test of the four packages once, and a release build of each program, which it deletes again. The compiler is the one that `engine/package.lock` pins (`blood_build.find_compiler`), its workers are capped as a build's are unless the environment states a number (`blood_build.build_environment`), and the HarfBuzz source that two of the programs compile is put in place first (`blood_harfbuzz.ensure_package_source`).

A lint warning does not fail the gate, since a new Blood release can bring new rules: the warnings are counted by rule, and only a finding of a higher severity fails it.

Every command runs in `HOME`, because the tests name their fixtures relative to a package's directory. Blood takes the whole workspace from there, so one `blood test` runs the tests of all four packages.

Run as: uv run python -m engine.tools.blood_check
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections import Counter

from engine.tools import blood_build, blood_harfbuzz, goldens, harfbuzz_source

ROOT = blood_build.REPO_ROOT
HOME = ROOT / blood_build.WORKSPACE / "build-blood"
# The severities of a lint finding that do not fail the gate.
WARNING = "warning"
ADVICE = "advice"


class CheckError(RuntimeError):
    """A step of the gate failed. The message says which."""


def _run(command: str, *arguments: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    """Run `blood` with `arguments` in `HOME`, its output on the terminal, or its stdout in the result when `capture`. Under `goldens.VARIABLE` the tests would compare nothing with a golden, so it is taken out of the environment."""
    print(f"blood {' '.join(arguments)}", flush=True)
    environment = {key: value for key, value in os.environ.items() if key != goldens.VARIABLE}
    return subprocess.run(
        [command, *arguments],
        cwd=HOME,
        env=blood_build.build_environment(environment, blood_build.pinned_version(ROOT)),
        stdout=subprocess.PIPE if capture else None,
        encoding="utf-8",
    )


def _step(command: str, *arguments: str) -> None:
    status = _run(command, *arguments).returncode
    if status != 0:
        raise CheckError(f"blood {arguments[0]} ended with status {status}")


def lint_summary(answer: str) -> tuple[str, list[str]]:
    """What `blood --json lint` answered: one line that counts the findings, the warnings by rule, and a line for each finding that fails the gate, which is one of any severity but a warning or an advice. Raises `CheckError` when the answer is not a lint's, as when the packages do not load."""
    try:
        findings = json.loads(answer)["findings"]
        severities = Counter(finding["severity"] for finding in findings)
        rules = Counter(finding["rule"] for finding in findings if finding["severity"] == WARNING)
        failing = [
            f"{finding['severity']}: {finding['rule']} in {finding['def_name']}: {finding['message']}"
            for finding in findings
            if finding["severity"] not in (WARNING, ADVICE)
        ]
    except ValueError, KeyError, TypeError:
        raise CheckError(f"blood lint did not answer with its findings:\n{answer}") from None
    counted = ", ".join(f"{count} {rule}" for rule, count in rules.most_common())
    return (
        f"lint: {len(failing)} errors, {severities[WARNING]} warnings{f' ({counted})' if counted else ''}, {severities[ADVICE]} advices",
        failing,
    )


def _lint(command: str) -> None:
    summary, failing = lint_summary(_run(command, "--json", "lint", capture=True).stdout)
    print("\n".join([*failing, summary]), flush=True)
    if failing:
        raise CheckError("blood lint found errors")


def check() -> None:
    """Run the whole gate. Raises `CheckError` at the first step that fails, `BloodError` when the pinned compiler is not here and `HarfBuzzSourceError` when the HarfBuzz source is not."""
    command = blood_build.find_compiler(ROOT)
    with blood_build.store_lock(ROOT):
        blood_harfbuzz.ensure_package_source(ROOT)
    _step(command, "pkg", "fetch")
    _step(command, "check")
    _lint(command)
    # The flag lifts Blood's limit on how many tests one command may run.
    _step(command, "test", "--all-reaching")
    with tempfile.TemporaryDirectory(dir=ROOT / blood_build.TARGET, prefix=".check.") as scratch:
        for name, program in blood_build.PROGRAMS.items():
            _step(command, "build", program.entry, "-o", f"{scratch}/{name}")


def main() -> int:
    try:
        check()
    except (CheckError, blood_build.BloodError, harfbuzz_source.HarfBuzzSourceError) as error:
        raise SystemExit(f"blood-check: {error}") from None
    print("blood-check: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
