"""Write the goldens of the Blood packages again, the expected outputs that their tests hold the code to, from the code's own answers.

Run as: uv run python -m engine.tools.goldens [GROUP...]

It writes every group, or the named ones, and prints each file that is new, changed or removed; `--list` prints the groups with the files of the tests that write them. Read the diff of what it changes: the code answers for itself, so a golden holds an output in place and does not say that it is right.

Whether a case passes or is refused is written by hand, in its file of cases or in its test, and the goldens hold only what is said of it. A test whose case comes to another verdict fails, so nothing is written, and it names the case and the place to change the verdict in where the change is meant.

A test that writes goldens has two tags, `@tag("golden", "golden-<group>")`. With `VARIABLE` naming an empty folder, such a test leaves there what it would hold to its golden (`engine/build-blood/golden_files_tests.blood`), and this module puts it in place only once every one of them has compiled and passed. A file in a folder of goldens (`_FOLDER`) that no test of the group left is one whose case is gone, and it is deleted. Then the same tests run again without the variable, against what is written. A few other tests read some of the goldens too, and `make blood-check` runs those. A Python test of `PYTHON_GROUPS` gets the folder as `--leave-goldens`: the group `mini-build` comes from one, whose goldens are of the whole program `ams-build`, and `whole-read-backs` from one and its Blood tests, the Python test writing the goldens of the read-back cases whose fonts are built when the tests run. All of it runs the Blood sources as they stand.

What is left is one JSON object to a file. `file` is the golden, by its path from `engine/`, and its `text` is the whole of it, unpacked where the golden's name ends in `.gz`. A file of cases holds answers among its inputs, so an answer names the object at `at`, a path of keys and list positions, and either the members to `set` there and the ones it is to be `without`, or a member, `edits`, that holds `text` as edits of the golden `base`. Such a file cannot be made anew when it is gone, because the inputs are nobody's answer.

Other expected values have another origin and are not written here: the kept answers of the sweep program's whole runs (`engine/sweep-blood/fixtures/make_kept_answers.py`), the spec loader's cases, the `expect` members in `readback/cases.json`, whose `said` phrases are clauses taken from the read-back's report when each case was written and kept by hand, and the ones that say what is right whatever the code answers, such as `engine/build-blood/fixtures/windows-parts/*.json`, the phrases of refusals, the `expect` members in `whole-read-backs/cases.json` and in the `runs.json` of each case folder of `engine/build-blood/fixtures/compile-runs/`, the verdicts of the pins (`engine/sweep-blood/fixtures/pins/verdicts.txt`), or a text in a test's source.
"""

from __future__ import annotations

import argparse
import difflib
import gzip
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from engine.tools import blood_build, blood_harfbuzz, harfbuzz_source

ROOT = blood_build.REPO_ROOT
HOME = blood_build.WORKSPACE / "build-blood"
VARIABLE = "AMS_LEAVE_GOLDENS"
# The tag of every test that writes goldens. Each has another, `<TAG>-<group>`.
TAG = "golden"
_TAGGED = re.compile(rf'^@tag\("{TAG}", "{TAG}-([a-z0-9-]+)"\)$', re.MULTILINE)
# The groups that a Python test writes, each with its test. A group may have Blood tests too, and then both write it.
PYTHON_GROUPS = {
    "mini-build": "engine/test_after_tables_cli.py::test_a_run_writes_what_its_parts_write_in_processes_of_their_own",
    "whole-read-backs": "engine/test_program_runs_readback.py::test_a_built_case_reads_back_as_its_case_says",
}
_PLACES = re.compile(r"(?:build|sweep)-blood/fixtures/(?!.*\.\.)[^\0]+")
# The folder of goldens that a file is in, which holds nothing else.
_FOLDER = re.compile(r"((?:[^/]+/)+?(?:golden|mini-build-golden))/")
# The pieces of a text that an edit takes out or puts in whole.
_PIECES = re.compile(r"[^\n,{\[]*[\n,{\[]|[^\n,{\[]+")


class GoldenError(RuntimeError):
    """The goldens cannot be written, or do not hold once they are. The message says why, and what is written."""


def groups(root: Path) -> dict[str, list[str]]:
    """Each group, with the test files that write it, by their paths from `root`."""
    found: dict[str, set[str]] = {name: {test.split("::")[0]} for name, test in PYTHON_GROUPS.items()}
    for path in sorted((root / blood_build.WORKSPACE).glob(f"*-blood/*{blood_build.TEST_SUFFIX}")):
        for name in _TAGGED.findall(path.read_text(encoding="utf-8")):
            found.setdefault(name, set()).add(path.relative_to(root).as_posix())
    return {name: sorted(files) for name, files in sorted(found.items())}


def leave(folder: str | None, file: str, text: str) -> bool:
    """Leave `text` in `folder` as the whole of the golden `file`, by its path from `engine/`, for a Python test, and answer whether goldens are asked for, which they are when there is a folder."""
    if folder is None:
        return False
    name = hashlib.sha256(file.encode()).hexdigest()
    (Path(folder) / f"{name}.json").write_text(json.dumps({"file": file, "text": text}), encoding="utf-8")
    return True


def _written(value: Mapping[str, Any], by_line: bool) -> str:
    """A file of cases as this module writes it: compact JSON with a newline after it, on one line, or `by_line` with each item of its lists on a line of its own."""

    def line(held: Any) -> str:
        return json.dumps(held, ensure_ascii=False, separators=(",", ":"))

    members = (
        f"{line(key)}:"
        + ("[\n" + ",\n".join(map(line, held)) + "\n]" if by_line and isinstance(held, list) else line(held))
        for key, held in value.items()
    )
    return "{" + ",".join(members) + "}\n"


def _is_by_line(file: str, text: str) -> bool:
    """Whether the file of cases `text` has a line for each case. Raises `GoldenError` when it is in neither form of `_written`, since writing it would change more than its answers."""
    value = json.loads(text)
    for by_line in (True, False):
        if isinstance(value, dict) and _written(value, by_line) == text:
            return by_line
    raise GoldenError(
        f"{file} is not in the form this tool keeps it in: one JSON object with no space between its parts and each case on a line of its own, "
        + 'as in {"cases":[<newline>{"name":"a"},<newline>{"name":"b"}<newline>]}<newline>'
    )


def edited(base: str, edits: Sequence[Sequence[Any]]) -> str | None:
    """`base` with its edits made, each the byte where it stands, what is there and what takes its place, or None where something else is there."""
    whole, out, at = base.encode(), b"", 0
    for place, old, new in edits:
        end = place + len(old.encode())
        if place < at or whole[place:end] != old.encode():
            return None
        out += whole[at:place] + new.encode()
        at = end
    return (out + whole[at:]).decode()


def edits_of(base: str, text: str) -> list[list[Any]]:
    """The edits that make `base` into `text`."""
    old, new = _PIECES.findall(base), _PIECES.findall(text)
    places = [0]
    for piece in old:
        places.append(places[-1] + len(piece.encode()))
    return [
        [places[i], "".join(old[i:j]), "".join(new[k:m])]
        for kind, i, j, k, m in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
        if kind != "equal"
    ]


def _unpacked(path: Path) -> str | None:
    """The text of the file at `path`, or None when it is not there or does not unpack."""
    try:
        held = path.read_bytes()
        return (gzip.decompress(held) if path.suffix == ".gz" else held).decode()
    except OSError, EOFError, ValueError:
        return None


def _object_at(file: str, value: Any, at: Sequence[str]) -> dict[str, Any]:
    for step in at:
        value = value[int(step) if isinstance(value, list) else step]
    if not isinstance(value, dict):
        raise GoldenError(f"{file} holds no object at {' '.join(at)}")
    return value


def texts(root: Path, left: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """The whole text of each file that the items `left` speak of, by its path from `engine/`."""
    out: dict[str, str] = {}
    answers: dict[str, list[Mapping[str, Any]]] = {}
    for item in left:
        for name in (item["file"], item.get("base", item["file"])):
            if not _PLACES.fullmatch(name):
                raise GoldenError(f"{name} is no place for a golden")
        if "at" in item:
            answers.setdefault(item["file"], []).append(item)
        else:
            out[item["file"]] = item["text"]
    for file, items in answers.items():
        text = _unpacked(root / blood_build.WORKSPACE / file)
        if text is None:
            raise GoldenError(
                f"{file} holds the inputs of its cases, and it is missing or does not read: restore it with git first"
            )
        try:
            by_line, value = _is_by_line(file, text), json.loads(text)
        except ValueError as error:
            raise GoldenError(
                f"{file} holds the inputs of its cases, and it is not JSON ({error}): restore it with git first"
            ) from None
        for item in items:
            held = _object_at(file, value, item["at"])
            held.update(item.get("set", {}))
            for name in item.get("without", ()):
                held.pop(name, None)
            if "edits" in item:
                name, base = item["edits"], out.get(item["base"])
                if base is None and (base := _unpacked(root / blood_build.WORKSPACE / item["base"])) is None:
                    raise GoldenError(f"{item['base']}, which {file} edits, is missing")
                if edited(base, held.get(name, [])) != item["text"]:
                    held[name] = edits_of(base, item["text"])
                if not held.get(name):
                    held.pop(name, None)
        out[file] = _written(value, by_line)
    return out


def left_over(root: Path, made: Iterable[str]) -> set[str]:
    """The files that are in the folders of the goldens `made` and are none of them, by their paths from `engine/`."""
    home = root / blood_build.WORKSPACE
    folders = {found[1] for file in made if (found := _FOLDER.match(file))}
    return {
        path.relative_to(home).as_posix()
        for folder in folders
        for path in (home / folder).rglob("*")
        if path.is_file()
    }.difference(made)


def put(root: Path, made: Mapping[str, str | None]) -> list[str]:
    """Put each text in place where the file's is another, whole or not at all, delete each file whose text is None, and return a line for each file that is new, changed or removed."""
    lines: list[str] = []
    for file, text in sorted(made.items()):
        path = root / blood_build.WORKSPACE / file
        there = path.exists()
        if text is None:
            if there:
                path.unlink()
                lines.append(f"removed: {path.relative_to(root)}")
        elif not there or _unpacked(path) != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = text.encode()
            beside = path.with_name(f"{path.name}.new")
            beside.write_bytes(
                gzip.compress(data, compresslevel=9, mtime=0) if path.suffix == ".gz" else data
            )
            beside.replace(path)
            lines.append(f"{'changed' if there else 'new'}: {path.relative_to(root)}")
    return lines


def _ran(command: Sequence[str], cwd: Path, environment: Mapping[str, str]) -> None:
    """Run `command`. Raises `GoldenError` with what it said when it fails."""
    ran = subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    if ran.returncode != 0:
        raise GoldenError(ran.stdout.rstrip())


def run_tests(root: Path, names: Sequence[str], folder: Path | None) -> None:
    """Run the tests that write the groups `names`, which leave their goldens in `folder`, or without a folder hold to them. Raises `GoldenError` with what was said when a test fails or does not compile."""
    environment = {key: value for key, value in os.environ.items() if key != VARIABLE}
    if folder is not None:
        environment[VARIABLE] = str(folder)
    known = groups(root)
    if blood := [
        name for name in names if any(file.endswith(blood_build.TEST_SUFFIX) for file in known.get(name, ()))
    ]:
        command = blood_build.find_compiler(root)
        settings = blood_build.build_environment(environment, blood_build.pinned_version(root))
        # A verdict kept from another run would leave nothing.
        settings["BLOOD_NO_VERDICT_CACHE"] = "1"
        with blood_build.store_lock(root):
            blood_build._ensure_packages(command, root)
            blood_harfbuzz.ensure_package_source(root)
            # Several tags on one command pick the tests that have them all, so it takes a command for each group unless every group is named.
            whole = set(known) <= set(names)
            for tag in [TAG] if whole else [f"{TAG}-{name}" for name in blood]:
                _ran([command, "test", "--all-reaching", "--tag", tag], root / HOME, settings)
    if tests := [PYTHON_GROUPS[name] for name in names if name in PYTHON_GROUPS]:
        leaving = [] if folder is None else [f"--leave-goldens={folder}"]
        _ran([sys.executable, "-m", "pytest", "-q", *leaving, *tests], root, environment)


def write(root: Path, names: Sequence[str]) -> list[str]:
    """Write the goldens of the groups `names`, or of every group when there are none, and return the lines that say what is new, changed or removed."""
    known = groups(root)
    names = sorted(set(names)) or list(known)
    if unknown := [name for name in names if name not in known]:
        raise GoldenError(f"no group {', '.join(unknown)}: the groups are {', '.join(known)}")
    with tempfile.TemporaryDirectory(prefix="ams-goldens-") as folder:
        try:
            run_tests(root, names, Path(folder))
        except GoldenError as error:
            raise GoldenError(f"{error}\na test that writes goldens failed: nothing is written") from None
        left = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(Path(folder).iterdir())]
    if not left:
        raise GoldenError("the tests passed and left no golden: nothing is written")
    made = texts(root, left)
    lines = put(root, {**made, **dict.fromkeys(left_over(root, made))})
    try:
        run_tests(root, names, None)
    except GoldenError as error:
        raise GoldenError(
            "\n".join(
                [
                    str(error),
                    *lines,
                    "the goldens are written, and a test fails with them",
                ]
            )
        ) from None
    return [
        *lines,
        f"files held: {len(made)}; new, changed or removed: {len(lines)}",
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the goldens of the Blood packages again.")
    parser.add_argument(
        "groups",
        nargs="*",
        metavar="GROUP",
        help="a group of goldens (default: every group)",
    )
    parser.add_argument("--list", action="store_true", help="print the groups and write nothing")
    arguments = parser.parse_args(argv)
    # An exit unwinds: it kills the test run that is waited for and deletes the folder the goldens are left in.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))
    if arguments.list:
        print("\n".join(f"{name}: {' '.join(files)}" for name, files in groups(ROOT).items()))
        return 0
    try:
        print("\n".join(write(ROOT, arguments.groups)))
    except (
        GoldenError,
        blood_build.BloodError,
        harfbuzz_source.HarfBuzzSourceError,
    ) as error:
        raise SystemExit(f"goldens: {error}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
