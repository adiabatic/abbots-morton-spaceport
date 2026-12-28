"""The form of a run of a Blood program over readable inputs, a case folder's reader, the reader of the gzipped kept runs, and the runs of both for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`), which runs them with the programs of two commits and compares what they leave.

A case is a folder: `base/` holds the files every run starts from, as real files, and `runs.json` holds the runs, as a list. One run:

    {"name": "a format of 3 is refused",
     "set": [{"file": "request.json", "path": ["format"], "value": 3}],
     "replace": [{"file": "letters.yaml", "old": "advance: 5", "new": "advance: 5.5"}],
     "files": {"extra.yaml": "text written as it is"},
     "made": {"base.otf": "compile:gold/R.otf"},
     "arguments": ["compile", "@AT@/request.json"],
     "input": "",
     "goes_on": false,
     "expect": {"status": 1, "refused": "its format is 3"}}

- `set` puts `value` at a JSON `path` of keys and list positions, or takes the member out where it has no `value`; `replace` replaces text that occurs exactly once in the file. Both edit the file of `base/`, so a run that `goes_on` in the folder of the run before it lays only the files it edits or writes, and a run that does not starts from all of `base/`.
- `files` holds text written as it is, over the base's.
- `made` names a binary input that is made or kept elsewhere, not in the case: `compile:<run>/<file>` is a file that an earlier run of the same case wrote, `edit:<function>:<from>` is what the function `EDITS` registers under that name makes of the input `<from>`, `checkout:<path>` is a file of the checkout by its path from the repository's root (`checkout_file`), and `<fixture>:<path>` is a file of a session build. `lay` resolves each through its caller.
- `@AT@` stands for the run's folder in arguments, input and files.
- `program` names the program, by default the one of the package whose `fixtures/` holds the case (`ams-build` or `ams-sweep`); `masks` names the keys whose values a run measures or takes from the clock, and `told: false` marks a run whose standard error says what differs from run to run.
- `expect` states what the run is for. This module does not read it.

`program_runs` gives every case under the folders of `LAID_HERE` and every kept case of `KEPT`, the gzipped whole runs of the sweep program that `engine/sweep-blood/kept_answers_tests.blood` holds it to, as runs of this form. The sweep cases under `engine/sweep-blood/fixtures/runs/` read files of session builds, so `engine/fixtures/sweep_commands.py`, which makes those builds, gives them. `engine/fixtures/large_layouts.py` gives the compiles of generated layout tables in this form too. The edits that the compile case folders name are those of `engine/fixtures/compile_edits.py`, which `program_runs` imports. `engine/fixtures/output_runs.py` makes runs of this form from the fixtures of other Blood tests.
"""

from __future__ import annotations

import copy
import gzip
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENGINE = Path(__file__).resolve().parents[1]
ROOT = ENGINE.parent
# What stands for the folder of a run.
AT = "@AT@"
# The time every laid file carries, which the programs' answers may tell.
TIME = 1767225600
# The folders that hold cases, each with the program its cases run by default.
CASES = {
    ENGINE / "build-blood" / "fixtures" / "compile-runs": "ams-build",
    ENGINE / "sweep-blood" / "fixtures" / "runs": "ams-sweep",
}
# The folders of `CASES` whose cases `program_runs` gives, which read no file of a session build.
LAID_HERE = (ENGINE / "build-blood" / "fixtures" / "compile-runs",)
# The folders of gzipped whole runs, with the program each runs.
KEPT = {
    ENGINE / "sweep-blood" / "fixtures" / "kept": "ams-sweep",
}
# The edits that a `made` of the form `edit:<function>:<from>` names, filled by `register_edit` in the modules that define them.
EDITS: dict[str, Callable[[bytes], bytes]] = {}


class CaseError(ValueError):
    """A case that cannot be read: its file, its run and what is wrong, in one line."""


@dataclass(frozen=True)
class ProgramRun:
    """One run of a program: its name, `<case>/<run>` with the case by its folder under engine/, the program, its arguments and standard input, whether it goes on in the folder of the run before it, the files it lays, as bytes by path, the files it has made (`made`), unresolved, and what it is expected to do, as written. `masks` and `told` say what of its answer differs from run to run of one program, and `executable` names the files it lays that can be run."""

    name: str
    program: str
    arguments: tuple[str, ...]
    input: str
    goes_on: bool
    files: Mapping[str, bytes]
    made: Mapping[str, str]
    expect: Mapping[str, Any]
    masks: tuple[str, ...] = ()
    told: bool = True
    executable: frozenset[str] = field(default_factory=frozenset)

    @property
    def case(self) -> str:
        """The case's name, what `name` holds before the run's own."""
        return self.name.rpartition("/")[0]


def register_edit(name: str) -> Callable[[Callable[[bytes], bytes]], Callable[[bytes], bytes]]:
    """Register the decorated function in `EDITS` under `name`. Raises `ValueError` when another holds the name."""

    def registered(edit: Callable[[bytes], bytes]) -> Callable[[bytes], bytes]:
        if EDITS.get(name, edit) is not edit:
            raise ValueError(f"two edits are registered as {name}")
        EDITS[name] = edit
        return edit

    return registered


def checkout_file(path: str) -> bytes:
    """The bytes of the checkout's file at `path`, from the repository's root, which a `made` of the form `checkout:<path>` names. Raises `CaseError` for a path outside the checkout or one that names no file."""
    file = (ROOT / path).resolve()
    if not file.is_relative_to(ROOT) or not file.is_file():
        raise CaseError(f"checkout:{path} names no file of the checkout")
    return file.read_bytes()


def _case_name(folder: Path) -> str:
    folder = folder.resolve()
    return folder.relative_to(ENGINE).as_posix() if folder.is_relative_to(ENGINE) else folder.name


def _program_of(folder: Path) -> str | None:
    folder = folder.resolve()
    return next((program for home, program in CASES.items() if folder.is_relative_to(home)), None)


def _set(text: bytes, path: list[Any], edit: Mapping[str, Any], where: str) -> bytes:
    data = json.loads(text)
    held = data
    try:
        for key in path[:-1]:
            held = held[key]
        if "value" in edit:
            held[path[-1]] = copy.deepcopy(edit["value"])
        else:
            del held[path[-1]]
    except (KeyError, IndexError, TypeError) as error:
        raise CaseError(f"{where}: the path {path} names nothing: {error!r}") from None
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def _edited(base: Mapping[str, bytes], run: Mapping[str, Any], where: str) -> dict[str, bytes]:
    """The files `run` edits or writes, by path, each as its edit leaves it."""
    edited: dict[str, bytes] = {}

    def current(name: str) -> bytes:
        if name in edited:
            return edited[name]
        if name not in base:
            raise CaseError(f"{where}: base/ has no {name}")
        return base[name]

    for edit in run.get("set", ()):
        path = list(edit["path"])
        if not path:
            raise CaseError(f"{where}: a set with an empty path")
        edited[edit["file"]] = _set(current(edit["file"]), path, edit, where)
    for edit in run.get("replace", ()):
        text = current(edit["file"])
        old = edit["old"].encode()
        if text.count(old) != 1:
            raise CaseError(
                f"{where}: {edit['old']!r} occurs {text.count(old)} times in {edit['file']}, not once"
            )
        edited[edit["file"]] = text.replace(old, edit["new"].encode())
    for name, text in run.get("files", {}).items():
        edited[name] = text.encode()
    return edited


def read_case(folder: Path) -> list[ProgramRun]:
    """The runs of the case in `folder`. Raises `CaseError` when one cannot be read."""
    base_folder = folder / "base"
    base = (
        {
            path.relative_to(base_folder).as_posix(): path.read_bytes()
            for path in sorted(base_folder.rglob("*"))
            if path.is_file()
        }
        if base_folder.is_dir()
        else {}
    )
    case = _case_name(folder)
    runs: list[ProgramRun] = []
    names: set[str] = set()
    for place, run in enumerate(json.loads((folder / "runs.json").read_text(encoding="utf-8"))):
        name = run.get("name", "")
        where = f"{case}/runs.json, run {place} ({name or 'with no name'})"
        if not name or "/" in name or name in names or name.startswith("."):
            raise CaseError(f"{where}: a run needs a name of its own, without a slash and not after a dot")
        names.add(name)
        program = run.get("program") or _program_of(folder)
        if program is None:
            raise CaseError(f"{where}: it names no program, and its folder is no package's")
        goes_on = bool(run.get("goes_on", False))
        if goes_on and not runs:
            raise CaseError(f"{where}: the first run cannot go on in the folder of the run before it")
        edited = _edited(base, run, where)
        files = edited if goes_on else {**base, **edited}
        executable = frozenset(
            name
            for name in files
            if ((base_folder / name).is_file() and os.access(base_folder / name, os.X_OK))
            or files[name].startswith(b"#!")
        )
        runs.append(
            ProgramRun(
                name=f"{case}/{name}",
                program=program,
                arguments=tuple(run.get("arguments", ())),
                input=run.get("input", ""),
                goes_on=goes_on,
                files=files,
                made=dict(run.get("made", {})),
                expect=run.get("expect", {}),
                masks=tuple(run.get("masks", ())),
                told=run.get("told", True) is not False,
                executable=executable,
            )
        )
    return runs


def lay(run: ProgramRun, at: Path, made_by: Callable[[str], bytes], *, place: str | None = None) -> None:
    """Lay `run`'s files under `at`, with `@AT@` as `place`, by default `at` itself, each with the time `TIME`, and those that start with `#!` or were executable in `base/` executable; then each file `made` names, as `made_by` resolves its string, unchanged."""
    place = str(at) if place is None else place
    for name, data in run.files.items():
        path = at / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.replace(AT.encode(), place.encode()))
        if name in run.executable:
            path.chmod(0o755)
        os.utime(path, (TIME, TIME))
    for name, made in run.made.items():
        path = at / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(made_by(made))
        os.utime(path, (TIME, TIME))


def read_kept(path: Path, program: str) -> list[ProgramRun]:
    """The runs of the kept case `path`, a gzipped JSON object whose files and standard input hold one character for each byte (`make_kept_answers.py` beside it describes it), with what it keeps of each answer left out. The input is read back as UTF-8, with any other byte as a lone surrogate."""
    kept = json.loads(gzip.decompress(path.read_bytes()))
    case = f"{_case_name(path.parent)}/{path.name.removesuffix('.json.gz')}"
    shared = {name: text.encode("latin-1") for name, text in kept["files"].items()}
    runs = []
    for run in kept["runs"]:
        own = {name: text.encode("latin-1") for name, text in run["files"].items()}
        goes_on = bool(run.get("goes_on", False))
        files = own if goes_on else {**shared, **own}
        runs.append(
            ProgramRun(
                name=f"{case}/{run['name']}",
                program=program,
                arguments=tuple(run["arguments"]),
                input=run.get("input", "").encode("latin-1").decode(errors="surrogateescape"),
                goes_on=goes_on,
                files=files,
                made={},
                expect={},
                masks=tuple(kept.get("masks", ())),
                told=run.get("told", "") is not None,
                executable=frozenset(name for name, data in files.items() if data.startswith(b"#!")),
            )
        )
    return runs


def program_runs(scratch: Path) -> list[ProgramRun]:
    """Every run of the case folders under `LAID_HERE` and of the kept cases under `KEPT`, case by case in the order of their names. `scratch` is unused: these cases need no build."""
    del scratch
    # The edits the compile case folders name in `made`, which this registers.
    from engine.fixtures import compile_edits  # noqa: F401

    runs: list[ProgramRun] = []
    for home in LAID_HERE:
        for folder in sorted(home.glob("*/runs.json")):
            runs += read_case(folder.parent)
    for home, program in KEPT.items():
        for path in sorted(home.glob("*.json.gz")):
            runs += read_kept(path, program)
    return runs
