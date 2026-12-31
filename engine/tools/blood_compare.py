"""Make a whole build of the current sources twice, with the program (`ams`) of another Blood version or commit and with today's, and compare every file the two leave: `make blood-compare ARGS=0.0.21`. It is the check on a move to another version of Blood, and on a change to the packages that is meant to change no output.

The builds go into folders of their own under `HOME`, one after the other, and nothing under engine/out/ is read or written. Each is made in a child of its own, as a build of candidate rune files, which are this checkout's own (`ams build --rune-files`): every stage and gate of a build over tables made from scratch, and then Mono and Junior (`ams fonts`). No command of the sweeps and of the review is part of it. `AMS_RUNES` narrows both builds to a small alphabet, without Mono and Junior, which hold every rune. The files of such a build carry a stamp that names no sources and is the same whatever program made them, so a difference is one between what the two programs write.

A file that differs is named, and so, apart from those, is one that differs only where it records the folder it was built in. The command exits 1 when a file differs otherwise or only one build has it, 2 when a build failed or the sources moved between the two, and 0 when they agree. It ends with the largest process of each table build. The verdict names the two builds, and the alphabet where `AMS_RUNES` narrows it. Both folders stay for a look until the next run, which deletes what `MADE` lists, apart from the checkouts it keeps, what stands where its sides' builds or runs go, with `--runs` `INPUTS` and `WORK` too, its own checkout where `MADE` does not list it, and `GONE`, and nothing else under `HOME` outside a checkout it keeps, where `_make_checkout` says what it deletes.

The argument is a Blood version or a commit. A build with that one is made first, and then a build with today's packages and the version `engine/package.lock` pins:

- A version, such as `0.0.21`, compiles today's packages, with their lock made again for that version. It has to be installed beside the pinned one, and a line says how to install it when it is not. The HarfBuzz library both builds link is compiled by the one command `engine/bootstrap.sh` has, so the comparison does not cover how the other version compiles a C source.
- A commit, for packages that only one of the two versions compiles, gives the first build that commit's packages, its `engine/bootstrap.sh` where it has one, and the version its lock pins. The Python, the glyph data and the HarfBuzz source are today's in both builds, so a difference can come from the packages' own changes as well as from the compiler. The commit must hold the packages that `closure_record.PACKAGES` names, and its program must take the command lines that today's Python gives it, `ams build` and `ams fonts` for a whole build, since today's Python starts both sides. A commit that lacks one of the packages is refused, and so is one whose packages and lock are today's. One that differs in the packages alone is a check of that change, with one compiler on both sides, and the verdict says so.

The build with the other version is made in a checkout of its own under `HOME`, named by the version and what it is made from (`_checkout_name`): a copy of this checkout's files, with its own lock, compiler's store and `engine/blood-target`, and compiled without Blood's object cache. So nothing the other version compiles there stands where a build of this checkout looks for the program. That holds for the other version's checkout alone: the machine's `~/.cache/blood`, where the compiler keeps this checkout's store too, can hold work of both versions, from the compiles made here before and after a move, and the build with the pinned version uses them as any build here does. The script compiles with the version the checkout's lock names and no other. A run keeps the checkout for the next one that compiles the same packages, a commit's or today's, with the same version, and brings its files to what a copy made anew would hold (`_make_checkout`), so a repeat with no edit between compiles nothing there, by the same currency check as every compile here, or next to nothing for a commit whose program keeps no record of its sources, which Blood is asked to compile again (`_compile`). `MADE` lists the kept checkouts, and a run keeps its own and the one used last before it, if a run used that within `KEPT_DAYS` days. Under Blood 0.0.25 and later, a checkout's store is in the Blood cache, and the pruning that Blood does on its own covers the stores of deleted worktrees, so deleting a checkout here takes no step for its store.

Nothing is downloaded for the other version but the HarfBuzz source, where this checkout has none yet either: a compiler or a package that this machine lacks stops the run with the command that gets it.

With `--runs`, it makes the program of each side in the same way and runs both over the test inputs instead of making two builds: `make blood-compare ARGS=--runs`, or `ARGS='--runs <version|commit>'`, where the commit is `HEAD` when none is named. It is the check, in minutes, that a change to the packages meant to change no output leaves every font and answer of the test runs as it was. The inputs are laid once, from today's tree, under `HOME/inputs`, and both sides read them there, whatever the other commit holds: the runs that `program_runs(scratch)` gives in each module of `RUN_SOURCES`, and a line names a module that gives none. Those runs, which the comment above `RUN_SOURCES` lists, are what it checks: an output of the program that none of them makes, such as the read-back reports of `engine/build-blood/fixtures/readback/`, a passing check-sets report or the packed windows parts, has no byte check. A file a run reads that the side's own program makes (`compile:` in `engine/fixtures/program_runs.py`) is made by that side's earlier run. Each side records under its folder, for each run by its name, the run's `status`, its `stdout`, its `stderr` unless the run's `told` is false, each file of its folder that it wrote or changed under `wrote/`, and the files it deleted in `gone`, with the run's folder as `@AT@` and the values that the run's `masks` name, which a run measures or takes from the clock, as `0`. A font that differs is named with the tags of its tables that differ. The exit statuses are those of builds. A commit that differs from today's in the packages' tests and fixtures alone is refused, since its program is today's. It compares two commits on one machine, and no gate runs it.

Run as: uv run python -m engine.tools.blood_compare VERSION|COMMIT, or uv run python -m engine.tools.blood_compare --runs [VERSION|COMMIT]
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.tools import ams_program, closure_record
from engine.tools.peak_rss import format_gb

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "tmp" / "blood-compare"
# The variable that turns off, at `0`, the store of compiled objects that every Blood version on the machine shares.
OBJECT_CACHE_ENV = "BLOOD_OBJ_CACHE"
# How long, in seconds, `blood` may take to say its version or to find the packages of a lock.
BLOOD_TIMEOUT = 600
# What stands for a build's own folder when two files are compared again without it.
FOLDER = b"<the build's folder>"
# A Blood version, as the argument states it.
VERSION = re.compile(r"v?(\d+\.\d+\.\d+)")
# The file under `HOME` that lists what the last run made there and the checkouts it kept, one name a line.
MADE = "made.txt"
# The folder under `HOME` that `_start` moves each folder it deletes into before it deletes it, and that every run deletes.
GONE = "deleting"
# What the name of a side's checkout under `HOME` starts with.
CHECKOUT = "checkout-"
# How many checkouts a run keeps at most, its own among them, and for how many days it keeps another that no run has used.
KEPT_CHECKOUTS = 2
KEPT_DAYS = 7
# What a checkout keeps of what its compiles leave, which no copy of the files gives. `.blood` is the folder where Blood keeps a workspace's store in a version such as 0.0.21; 0.0.25 and later keep it in the Blood cache instead, under the path and identity of the checkout's `engine` folder, which `_make_checkout` therefore never makes anew. The rest is what `engine/bootstrap.sh` makes, which it checks before it uses it.
KEPT_FOLDERS = frozenset({".blood"})
KEPT_PATHS = frozenset(path.as_posix() for path in ams_program.MADE)
SCRIPT = ams_program.BOOTSTRAP.as_posix()
# What a checkout takes from the commit the argument names, beside the script where the commit has one (`_taken`).
PACKAGES = (
    *(name for name in closure_record.WORKSPACE_FILES if name != SCRIPT),
    *(f"engine/{package}" for package in closure_record.PACKAGES),
)
# The modules whose `program_runs(scratch: Path) -> list[ProgramRun]` gives the runs that `--runs` compares (`engine/fixtures/program_runs.py`). `program_runs` gives the runs of the case folders of its `LAID_HERE`, which need no build; `large_layouts` gives the compiles of layout tables past 64 KB; `output_runs` gives the runs of glyph-chain, the emission, kern-inventory, explain, probe, check-pins and the spec loader over the fixtures of their Blood tests. `make_readback_fixtures` gives the read-back of each read-back case over fonts that this tree's program builds, the same fonts for both sides, `readback_sources` the read-back of each font compiled otherwise than its sources say or edited since, made the same way, `sweep_cases` gives the sweep driver's runs over its session build `sweep-mini`, `sweep_commands` the runs of the other `ams sweep` commands in the case folders of `engine/sweep-blood/fixtures/runs/` and the driver's plans, over `sweep-mini`, its own session build `sweep-commands` and the pairs of builds of `sweep_corpora`'s session build `sweep-corpora`, and `mini_build` the run of `after-tables` over the mini build of `engine/build-blood/fixtures/mini-build/`: one that has no `program_runs`, or does not exist, gives no runs, and a line of the report names it. An output that no run of these makes has no byte check.
RUN_SOURCES = (
    "engine.fixtures.program_runs",
    "engine.fixtures.output_runs",
    "engine.fixtures.large_layouts",
    "engine.fixtures.make_readback_fixtures",
    "engine.fixtures.readback_sources",
    "engine.fixtures.sweep_commands",
    "engine.fixtures.mini_build",
)
# The folder under `HOME` where `--runs` lays the inputs both sides read, and the file there that lists the runs.
INPUTS = "inputs"
RUNS = "runs.json"
# The folder under `HOME` where each side's runs go on, one side after the other.
WORK = "work"
# The groups of commands (`ams_program.command`) whose runs are told to count what they copy, in `counts.tsv` of the run's folder, which a command writes to only where a case has the file.
COUNTED = frozenset({"sweep"})
# The variables a run does not take from this process: a cycle's counts file and its run id.
UNINHERITED = ("AMS_OUTPUT_COUNTS", "AMS_CYCLE_RUN")
# How long a run is waited for before it is killed and recorded as timed out.
RUN_TIMEOUT = 600
# What the first bytes of a font are.
FONT_TAGS = (b"OTTO", b"\x00\x01\x00\x00", b"true")


class CompareError(RuntimeError):
    """The two sides cannot be made. The message says why."""


@dataclass(frozen=True)
class Side:
    """One of the two builds: its name, which its folder under `HOME` has, what the verdict calls it, the Blood version that compiles its program, the checkout it is made in, what its child's environment holds beside this process's, and the commit its packages are from when they are not today's."""

    name: str
    what: str
    blood: str
    checkout: Path
    environment: Mapping[str, str]
    commit: str | None = None

    @property
    def other(self) -> bool:
        """Whether this is the build with the other version or commit, in a checkout made for it."""
        return self.checkout != ROOT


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


def report_lines(
    difference: Difference,
    compared: str = "",
    note: str = "",
    details: Mapping[str, str] | None = None,
    kind: str = "build",
) -> list[str]:
    """The lines that name what `compare` found, the verdict last, which says what was `compared` of the two `kind`s and ends with `note`. `details` holds what is said after the name of a file that differs."""
    details = details or {}
    lines = [f"only in {home}: {name}" for home, name in difference.only]
    lines += [f"differs: {name}{details.get(name, '')}" for name in difference.content]
    lines += [f"differs only in the folder it names: {name}" for name in difference.folder]
    verdict = f"the two {kind}s differ" if difference.real else f"the two {kind}s agree"
    return [
        *lines,
        f"blood-compare: {verdict}{compared}: {difference.files} files in both, {len(difference.content)} of them different, {len(difference.folder)} different only in the folder they name, {len(difference.only)} in one {kind} only{note}",
    ]


def font_tables(data: bytes) -> dict[str, bytes] | None:
    """The tables of the font `data`, by tag in the order of its table directory, or None when it is no font or its directory names bytes it does not hold."""
    if data[:4] not in FONT_TAGS or len(data) < 12:
        return None
    count = int.from_bytes(data[4:6], "big")
    tables: dict[str, bytes] = {}
    for place in range(count):
        record = data[12 + 16 * place : 28 + 16 * place]
        if len(record) < 16:
            return None
        start, length = int.from_bytes(record[8:12], "big"), int.from_bytes(record[12:], "big")
        if start + length > len(data):
            return None
        tables[record[:4].decode("latin-1")] = data[start : start + length]
    return tables


def font_detail(first: bytes, second: bytes) -> str:
    """What is said after the name of a font that differs: the tags of its tables that differ or that only one of the two holds, or, where every table agrees, that its table directory differs. Empty when either is no font."""
    one, two = font_tables(first), font_tables(second)
    if one is None or two is None:
        return ""
    tags = [tag for tag in {**one, **two} if one.get(tag) != two.get(tag)]
    if not tags:
        return ", in its table directory alone"
    return f", in its {'table' if len(tags) == 1 else 'tables'} {', '.join(repr(tag) for tag in tags)}"


def _compared(sides: tuple[Side, Side], runs: bool = False) -> tuple[str, str]:
    """What the verdict says of the two builds, or of the two sides' `runs`: what they are and, for builds, the alphabet when it is narrowed, and, where one Blood version compiled both, that they do not test another."""
    from engine.pipeline import spec_load

    first, second = sides
    runes = None if runs else spec_load.alphabet_token()
    alphabet = "" if runes is None else f", over the runes {runes} alone"
    which = "both sides' programs were" if runs else "both builds were"
    note = (
        f". {which.capitalize()} compiled with Blood {first.blood}, so this says nothing about a move to another version"
        if first.blood == second.blood
        else ""
    )
    return f" ({first.what}, and {second.what}{alphabet})", note


def build(directory: Path) -> dict:
    """Make a whole build of the sources on disk into `directory` with the program `_compile` left, and return its seconds and its table build's peaks. Raises `SystemExit` with the reason when the build is red."""
    from engine.pipeline import spec_load

    started = time.perf_counter()
    alphabet = spec_load.alphabet_token()
    answer = ams_program.answer(
        [
            "build",
            f"--root={ROOT}",
            f"--rune-files={spec_load.DEFAULT_RUNES_DIR}",
            f"--directory={directory}",
            *([] if alphabet is None else [f"--runes={alphabet}"]),
            "--answer",
        ]
    )
    if answer["red"] is not None:
        raise SystemExit(answer["red"]["message"])
    if alphabet is None:
        fonts = ams_program.run(["fonts", f"--root={ROOT}", f"--out={directory}", "--only=mono,junior"])
        if fonts.returncode != 0:
            raise SystemExit(ams_program.failure(fonts))
    return {"seconds": time.perf_counter() - started, "peaks": answer["peaks"]}


def _sources() -> str:
    """The digest of what both builds are made from: every file of the checkout's engine/ and glyph_data/ that git does not ignore, and the glyph-name map."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"]
        + ["engine", "glyph_data", "reference", "uv.lock", "postscript_glyph_names.yaml"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    digest = hashlib.sha256()
    for name in sorted(set(listed.split("\0")) - {""}):
        try:
            with (ROOT / name).open("rb") as file:
                held = hashlib.file_digest(file, "sha256").hexdigest()
        except OSError:
            held = "-"
        digest.update(f"{name}\t{held}\n".encode())
    return digest.hexdigest()


def _versions(against: str, command: str, runs: bool = False) -> tuple[Side, Side]:
    """The two sides of a comparison, of builds or of `runs`, the one `against` names first; `command` is the `blood` command. Raises `CompareError` when `against` names nothing to compare, or a version this machine lacks."""
    pinned = ams_program.pinned_blood((ROOT / ams_program.PACKAGE_LOCK).read_text(encoding="utf-8"))
    commit = None
    whose = "today's"
    if named := VERSION.fullmatch(against):
        name = version = named[1]
        if version == pinned:
            raise CompareError(
                f"{ams_program.PACKAGE_LOCK} pins Blood {pinned} itself: name another version, or a commit"
            )
    else:
        commit = name = _commit(against, runs)
        whose = f"commit {commit}'s"
        version = ams_program.pinned_blood(
            _git("show", f"{commit}:{ams_program.PACKAGE_LOCK.as_posix()}").decode()
        )
    environment = {"BLOOD_TOOLCHAIN": version, OBJECT_CACHE_ENV: "0"}
    _check_installed(command, version, environment)
    checkout = HOME / _checkout_name(version, commit)
    return (
        Side(name, f"{whose} packages under Blood {version}", version, checkout, environment, commit),
        Side(pinned, f"today's packages under Blood {pinned}", pinned, ROOT, {}),
    )


def _checkout_name(version: str, commit: str | None) -> str:
    """The name under `HOME` of the checkout where Blood `version` compiles the packages of `commit`, or today's when it names none. A commit's checkout is named by a digest of the packages' entries in it, so two commits whose packages differ never share a checkout or its store, and two whose packages agree do."""
    if commit is None:
        return f"{CHECKOUT}{version}-today"
    entries = _git("ls-tree", "-z", commit, "--", *PACKAGES, SCRIPT)
    return f"{CHECKOUT}{version}-{hashlib.sha256(entries).hexdigest()[:12]}"


def _taken(commit: str) -> tuple[str, ...]:
    """What a checkout takes from `commit`, as paths from the root: its packages, and the script that compiles them where it has one."""
    return (*PACKAGES, SCRIPT) if _git("ls-tree", "--name-only", commit, "--", SCRIPT) else PACKAGES


def program_source(name: str) -> bool:
    """Whether the path `name`, from the root, is one of the files the program is compiled from and by where a checkout takes it from a commit: the workspace's manifest and lock, the script, and the packages' Blood sources and manifests, their tests aside."""
    return name in closure_record.WORKSPACE_FILES or (
        name.endswith(".blood") and not name.endswith(closure_record.TEST_SUFFIX)
    )


def _commit(against: str, runs: bool = False) -> str:
    """The short id of the commit `against` names. Raises `CompareError` when it names none, or one without the Blood packages, or, for a comparison of builds, one whose program has no `ams build --answer`, or one whose packages and lock are today's, or, for `runs`, whose program's sources and lock are today's (`program_source`), since its program's runs cannot differ from today's."""
    try:
        commit = _git("rev-parse", "--short", "--verify", f"{against}^{{commit}}").decode().strip()
    except CompareError as error:
        raise CompareError(f"{against} names no Blood version and no commit: {error}") from None
    held = _git("ls-tree", "-z", "--name-only", commit, "--", *PACKAGES).decode().split("\0")
    if missing := [path for path in PACKAGES if path not in held]:
        raise CompareError(
            f"commit {commit} does not hold the Blood packages: it has no {', '.join(missing)}"
        )
    command = "engine/build-blood/build_command.blood"
    has_command = bool(_git("ls-tree", "--name-only", commit, "--", command))
    if not runs and not (has_command and b'"--answer"' in _git("show", f"{commit}:{command}")):
        raise CompareError(
            f"commit {commit}'s program has no `ams build --answer` to make a build with; `--runs` compares the two over the test inputs"
        )
    edited = _git("diff", "--name-only", commit, "--", *_taken(commit))
    edited += _git("ls-files", "--others", "--exclude-standard", "--", *PACKAGES)
    if runs and not any(program_source(name) for name in edited.decode().splitlines()):
        raise CompareError(
            f"commit {commit} has today's program sources and lock, so the programs' runs cannot differ: name a commit whose packages differ from today's outside their tests and fixtures"
        )
    if not edited:
        raise CompareError(
            f"commit {commit} has today's Blood packages and lock, so there is nothing to compare: name the commit before the one that moved {ams_program.PACKAGE_LOCK} to another version"
        )
    return commit


def _git(*arguments: str) -> bytes:
    """What a git command says about this repository. Raises `CompareError` with git's own first line when it fails."""
    ran = subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True)
    if ran.returncode != 0:
        said = ran.stderr.decode(errors="replace").strip().partition("\n")[0]
        raise CompareError(f"`git {' '.join(arguments)}`: {said}")
    return ran.stdout


def _command() -> str:
    """The `blood` command: the one on the PATH, or the one Blood's installer leaves."""
    return shutil.which("blood") or str(Path.home() / ".blood" / "bin" / "blood")


def _check_installed(command: str, version: str, environment: Mapping[str, str]) -> None:
    """Raise `CompareError`, with the command that installs `version`, unless `command` runs as that version under `environment`."""
    ran = _blood(command, ROOT, environment, "--version")
    found = re.match(r"blood (\d\S*)", ran.stdout)
    if found is None or found[1] != version:
        said = " ".join(ran.stdout.split()) or f"nothing, and exits {ran.returncode}"
        raise CompareError(
            f"{command} does not run as Blood {version} (it says: {said}): run `{command} toolchain install {version}`"
        )


def _blood(
    command: str, checkout: Path, environment: Mapping[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    """Run `blood` in `checkout`'s workspace with this checkout's own store, its two outputs in one. Raises `CompareError` when it does not start or gives no answer."""
    own = {**os.environ, **environment, "BLOOD_TOOLCHAIN_AUTO": "0"}
    try:
        return subprocess.run(
            [command, *arguments],
            cwd=checkout / "engine",
            env={name: value for name, value in own.items() if name != "BLOOD_DB"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=BLOOD_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise CompareError(
            f"`blood {' '.join(arguments)}` gave no answer within {BLOOD_TIMEOUT} seconds"
        ) from None
    except OSError as error:
        raise CompareError(f"`blood {' '.join(arguments)}` did not run: {error}") from None


def _start(sides: Sequence[Side], runs: bool = False) -> None:
    """Delete what the run before left under `HOME`, which `MADE` lists, apart from the checkouts `_kept` keeps, and what stands where `sides` go, with `runs` `INPUTS` and `WORK` too, and list the names this run makes before it makes any, with the kept checkouts: with `runs`, `INPUTS` and `WORK` among them. A side's checkout that `MADE` does not list is deleted, since no run here made it. A line of `MADE` that is not one name under `HOME`, an empty one among them, is passed over, and a link there is deleted, not what it points to. Each folder is moved into `GONE` before it is deleted, and `GONE` is deleted first, so a run cut off while it deletes leaves no part of a folder under the name a later run keeps."""
    listed = HOME / MADE
    names = [name for side in sides for name in (side.name, f"{side.name}.json")]
    mine = [side.checkout.name for side in sides if side.other]
    if runs:
        names += [INPUTS, WORK]
    earlier = listed.read_text(encoding="utf-8").splitlines() if listed.exists() else []
    earlier = [name for name in earlier if name not in {"", ".", "..", GONE} and "/" not in name]
    kept = _kept([name for name in earlier if name.startswith(CHECKOUT)], mine)
    gone = HOME / GONE
    _delete(gone)
    for name in {*earlier, *names, *mine} - set(kept):
        path = HOME / name
        if _is_folder(path):
            gone.mkdir(exist_ok=True)
            path.rename(gone / name)
        else:
            path.unlink(missing_ok=True)
    names += [*mine, *(name for name in kept if name not in mine)]
    listed.write_text("".join(f"{name}\n" for name in names), encoding="utf-8")
    _delete(gone)


def _delete(path: Path) -> None:
    """Delete `path`: a folder with all it holds, and a link rather than what it points to."""
    if _is_folder(path):
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _kept(held: Sequence[str], mine: Sequence[str]) -> list[str]:
    """Which of the checkouts `held`, which the run before listed, a run whose sides' checkouts are `mine` keeps: each of `mine` that `held` names, and the others that a run used last, newest first, within `KEPT_DAYS` days, up to `KEPT_CHECKOUTS` in all. A run marks the checkouts it uses by their folder's modification time (`_make_checkout`). A name that is a link is not a checkout, and none of these keeps it."""
    since = time.time() - KEPT_DAYS * 86400
    used: list[tuple[float, str]] = []
    for name in set(held) - set(mine):
        if _is_folder(HOME / name) and (when := (HOME / name).stat().st_mtime) >= since:
            used.append((when, name))
    own = [name for name in mine if name in held and _is_folder(HOME / name)]
    return own + [name for _when, name in sorted(used, reverse=True)][: max(KEPT_CHECKOUTS - len(mine), 0)]


def _is_folder(path: Path) -> bool:
    """Whether `path` is a folder and not a link to one."""
    return path.is_dir() and not path.is_symlink()


def _kept_place(name: str) -> bool:
    """Whether the folder `name`, from a checkout's root, holds what that checkout's compiles left, which `_make_checkout` keeps (`KEPT_FOLDERS`, `KEPT_PATHS`)."""
    return name.rpartition("/")[2] in KEPT_FOLDERS or name in KEPT_PATHS


def _clear(checkout: Path, wanted: set[str]) -> None:
    """Delete from `checkout` every symbolic link, every folder, with all it holds, that stands where `wanted` names a file by its path from the root, and every file that it does not name, outside the folders that `_kept_place` keeps, and then every folder that this leaves empty, outside those too."""
    folders: list[Path] = []
    for directory, below, files in os.walk(checkout):
        here = Path(directory)
        stay = []
        for name in below:
            path = here / name
            if path.is_symlink():
                path.unlink()
            elif (place := path.relative_to(checkout).as_posix()) in wanted:
                shutil.rmtree(path)
            elif not _kept_place(place):
                stay.append(name)
                folders.append(path)
        below[:] = stay
        for name in files:
            path = here / name
            if path.is_symlink() or path.relative_to(checkout).as_posix() not in wanted:
                path.unlink()
    for folder in sorted(folders, reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()


def _same_file(target: Path, mode: int, data: Callable[[], bytes], size: int) -> bool:
    """Whether `target` is a file, not a symbolic link, with no other hard link to it, the permission bits `mode`, the size `size` and the bytes `data` gives, which it reads only when the rest agree."""
    try:
        there = target.lstat()
    except FileNotFoundError:
        return False
    shape = (stat.S_IFMT(there.st_mode), stat.S_IMODE(there.st_mode), there.st_size, there.st_nlink)
    if shape != (stat.S_IFREG, mode, size, 1):
        return False
    return target.read_bytes() == data()


def _unpacked(archive: tarfile.TarFile, checkout: Path) -> list[tarfile.TarInfo]:
    """The members of `archive` that extracting it into `checkout` would change: each but a file that stands there already, with no other hard link to it, with the bytes and the permission bits its extraction gives (`tarfile.data_filter`)."""
    changed = []
    for member in archive.getmembers():
        if member.isreg():
            mode = tarfile.data_filter(member, str(checkout)).mode
            data = functools.partial(_member_bytes, archive, member)
            if mode is not None and _same_file(checkout / member.name, mode, data, member.size):
                continue
        changed.append(member)
    return changed


def _member_bytes(archive: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    """The bytes of the file `member` of `archive`."""
    extracted = archive.extractfile(member)
    return extracted.read() if extracted else b""


def _make_checkout(side: Side) -> None:
    """Make `side`'s checkout, or bring the one a run before kept to what a copy made anew would hold: every file of this checkout that git does not ignore, with the Blood packages and their lock from the commit `side` names, if it names one. A file there with the permission bits and bytes of its source and no other hard link to it stays (`_same_file`), and every other is deleted and copied again, or for a commit's package file deleted and extracted again (`_unpacked`), so nothing is written through a link into another place. Every symbolic link, every folder where a source file goes and every file that neither this checkout nor the commit gives is deleted (`_clear`), apart from what the compiles there left (`_kept_place`), which the next compile there reuses where it is current. The checkout's folder and its `engine` folder stay where they are, and the checkout's folder takes the time of the run as its modification time, which marks it used (`_kept`). Raises `CompareError` when the copy fails, on a full disk among others."""
    listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode()
    try:
        packed = None
        wanted: set[str] = set()
        taken = _taken(side.commit) if side.commit else ()
        if side.commit:
            packed = _git("archive", "--format=tar", side.commit, *taken)
            with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
                wanted = {member.name for member in archive.getmembers() if not member.isdir()}
        copied = [
            name
            for name in sorted(set(listed.split("\0")) - {""})
            # A file deleted in the work tree is listed until the deletion is committed.
            if not name.startswith(taken) and (ROOT / name).is_file()
        ]
        side.checkout.mkdir(parents=True, exist_ok=True)
        _clear(side.checkout, wanted | set(copied))
        for name in copied:
            source, target = ROOT / name, side.checkout / name
            here = source.stat()
            if _same_file(target, stat.S_IMODE(here.st_mode), source.read_bytes, here.st_size):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.unlink(missing_ok=True)
            source.copy(target, preserve_metadata=True)
        if packed is not None:
            with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
                changed = _unpacked(archive, side.checkout)
                for member in changed:
                    if not member.isdir():
                        (side.checkout / member.name).unlink(missing_ok=True)
                archive.extractall(side.checkout, members=changed, filter="data")
        os.utime(side.checkout)
    except (OSError, tarfile.TarError) as error:
        raise CompareError(
            f"the checkout {side.checkout.relative_to(ROOT)} could not be made: {error}"
        ) from None


def _have_packages(command: str, side: Side) -> None:
    """Check that this machine holds the packages the lock of `side`'s checkout pins, after making today's lock again for the version `side` compiles with, since a lock pins Blood's own packages at the release of the compiler. Raises `CompareError` with the command that downloads them when it does not, and when the lock then names another version, which `engine/bootstrap.sh` would compile with."""
    verb = "update" if side.commit is None else "fetch"
    ran = _blood(command, side.checkout, side.environment, "pkg", verb, "--offline")
    if ran.returncode != 0:
        raise CompareError(
            f"`blood pkg {verb} --offline` failed under Blood {side.blood} (it says: {' '.join(ran.stdout.split())}): if this machine lacks the packages of that version, run `cd {side.checkout / 'engine'} && env BLOOD_TOOLCHAIN={side.blood} {command} pkg {verb}`, which downloads them"
        )
    held = ams_program.pinned_blood((side.checkout / ams_program.PACKAGE_LOCK).read_text(encoding="utf-8"))
    if held != side.blood:
        raise CompareError(
            f"the lock of {side.checkout.relative_to(ROOT)} pins Blood {held} after `blood pkg {verb}`, not {side.blood}"
        )


def _compile(side: Side) -> None:
    """Compile this checkout's program where it is not current, and then the one of `side`'s checkout, which is lent what this one has compiled (`ams_program.lend`). A commit with no such script holds a program that does not take its own record (`ams record`), so today's script only runs `blood build` over it. Raises `CompareError` when it does not compile, which the compiler's own output explains."""
    ams_program.ensure_built()
    try:
        ams_program.lend(side.checkout, ROOT)
    except OSError as error:
        raise CompareError(
            f"what this checkout has compiled could not be copied into {side.checkout.relative_to(ROOT)}: {error}"
        ) from None
    plain = side.commit is not None and SCRIPT not in _taken(side.commit)
    arguments = ["blood", "build", "ams.main", "-o", "blood-target/ams"] if plain else []
    compiled = subprocess.run(
        [side.checkout / SCRIPT, *arguments],
        cwd=side.checkout / "engine",
        env={**os.environ, **side.environment},
    )
    if compiled.returncode != 0:
        hint = (
            ". Name a commit whose packages do, such as the one before the lock moved"
            if side.commit is None
            else ""
        )
        raise CompareError(f"{side.what} do not compile{hint}")


def _made(side: Side, inputs: Path | None = None) -> dict | None:
    """Make `side`'s build in a child, or with `inputs` run its program over the runs laid there, and return what it says of itself, or None when it failed, which the child's own output explains and a line here ends."""
    directory, answer = HOME / side.name, HOME / f"{side.name}.json"
    directory.mkdir(parents=True)
    what = "build" if inputs is None else "runs"
    print(
        f"blood-compare: the {side.name} {what}, {side.what}, into {directory.relative_to(ROOT)}", flush=True
    )
    mode = ["--build"] if inputs is None else ["--run-inputs", str(inputs)]
    status = subprocess.run(
        [sys.executable, "-m", "engine.tools.blood_compare", *mode, str(directory), str(answer)],
        cwd=side.checkout,
        env={**os.environ, **side.environment},
    ).returncode
    if status == 0:
        return json.loads(answer.read_text())
    print(f"blood-compare: the {side.name} {what} failed, so nothing was compared", file=sys.stderr)
    return None


def _peak(made: dict) -> str:
    tables = made["peaks"] or {}
    readings = [
        f"{format_gb(tables[name])} GB {name}" for name in ("resident", "footprint") if tables.get(name)
    ]
    return ", ".join(readings) or "not read"


def _compiled(made: str, case: str) -> tuple[str, str] | None:
    """Where the file that `made` names comes from when a side's own program makes it, a `compile:` file or an edit of one, and so each side's child rather than the laying of the inputs: the earlier run of the case `case`, by its name, and the file it writes. None for any other."""
    while made.startswith("edit:"):
        made = made.split(":", 2)[2]
    kind, _, rest = made.partition(":")
    if kind != "compile":
        return None
    run, _, name = rest.partition("/")
    return f"{case}/{run}", name


def _sources_of_runs() -> tuple[list[tuple[str, Callable[[Path], list]]], list[str]]:
    """The modules of `RUN_SOURCES` that give runs, each with its `program_runs`, and a line for each one that gives none."""
    found: list[tuple[str, Callable[[Path], list]]] = []
    lines: list[str] = []
    for source in RUN_SOURCES:
        try:
            module = importlib.import_module(source)
        except ModuleNotFoundError as error:
            if error.name != source:
                raise
            lines.append(f"blood-compare: {source} does not exist, so it gives no runs")
            continue
        give = getattr(module, "program_runs", None)
        if give is None:
            lines.append(f"blood-compare: {source} has no program_runs, so it gives no runs")
            continue
        found.append((source, give))
    return found, lines


def _made_by(scratch: Path, earlier: Mapping[str, bytes] | None = None) -> Callable[[str, str], bytes]:
    """What resolves a `made` string (`engine/fixtures/program_runs.py`): `<fixture>:<path>` as a file of a session build under `scratch`, `edit:<function>:<from>` through the edit registered under that name, `checkout:<path>` as the checkout's file (`program_runs.checkout_file`), and, given `earlier`, the files earlier runs wrote, by `<case>/<run>/<file>`, `compile:<run>/<file>` of the case `case`."""
    # `compile_edits` registers the edits that the compile case folders name. A side's child lays those runs without reading the folders, so it needs the module here.
    from engine.fixtures import compile_edits, program_runs  # noqa: F401

    def resolve(made: str, case: str) -> bytes:
        kind, _, rest = made.partition(":")
        if kind == "edit":
            name, _, source = rest.partition(":")
            if name not in program_runs.EDITS:
                raise ValueError(f"no edit is registered as {name}")
            return program_runs.EDITS[name](resolve(source, case))
        if kind == "checkout":
            return program_runs.checkout_file(rest)
        if kind == "compile":
            if earlier is None or f"{case}/{rest}" not in earlier:
                raise ValueError(f"no earlier run of {case} wrote {rest}")
            return earlier[f"{case}/{rest}"]
        path = scratch / kind / rest
        if not path.is_file():
            raise ValueError(f"the session build {kind} has no {rest}")
        return path.read_bytes()

    return resolve


def lay_inputs(inputs: Path) -> tuple[int, list[str]]:
    """Lay every run that `RUN_SOURCES` gives under `inputs`, each in a folder of its own with `@AT@` left in its files, and list them in `RUNS` there, with the files a side's own program makes left for its child. Return the number of runs and the lines that name the sources that give none. Raises `ValueError` when a run cannot be laid."""
    from engine.fixtures import program_runs

    scratch = inputs / "scratch"
    scratch.mkdir(parents=True)
    found, lines = _sources_of_runs()
    resolve = _made_by(scratch)
    listed: list[dict] = []
    names: set[str] = set()
    for _source, give in found:
        for run in give(scratch):
            if run.name in names:
                raise ValueError(f"two runs are named {run.name}")
            if run.goes_on and (not listed or listed[-1]["name"].rpartition("/")[0] != run.case):
                raise ValueError(f"{run.name} goes on in the folder of a run of another case")
            folder = inputs / f"{len(listed):05}"
            folder.mkdir()
            laid = {name: made for name, made in run.made.items() if _compiled(made, run.case) is None}
            for made in run.made.values():
                if (compiled := _compiled(made, run.case)) is not None and compiled[0] not in names:
                    raise ValueError(f"{run.name} reads {made}, which no earlier run of its case writes")
            program_runs.lay(
                dataclasses.replace(run, made=laid),
                folder,
                lambda made, case=run.case: resolve(made, case),
                place=program_runs.AT,
            )
            listed.append(
                {
                    "name": run.name,
                    "program": run.program,
                    "arguments": list(run.arguments),
                    "input": run.input,
                    "goes_on": run.goes_on,
                    "masks": list(run.masks),
                    "told": run.told,
                    "made": sorted(laid),
                    "deferred": {name: made for name, made in run.made.items() if name not in laid},
                }
            )
            names.add(run.name)
    (inputs / RUNS).write_text(json.dumps(listed, indent=1), encoding="utf-8")
    return len(listed), lines


def _tree(at: Path) -> dict[str, bytes]:
    return {
        path.relative_to(at).as_posix(): path.read_bytes() for path in sorted(at.rglob("*")) if path.is_file()
    }


def _without_key(text: str, key: str) -> str:
    """`text` with a 0 in place of the value of every `key`: an object without objects in it, a string, or a number."""
    return re.sub(rf'("{re.escape(key)}": *)(\{{[^}}]*\}}|"[^"]*"|[^,}}\n]*)', r"\g<1>0", text)


def as_recorded(data: bytes, at: Path, masks: Sequence[str]) -> bytes:
    """`data` as a side records it: with the run's folder `at` as `@AT@`, and, where it is UTF-8 text, without the lines that start with `[t] `, which tell times, and with a 0 for the value of each key of `masks`."""
    from engine.fixtures import program_runs

    data = data.replace(str(at).encode(), program_runs.AT.encode())
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return data
    text = re.sub(r"(?m)^\[t\] [^\n]*(\n|\Z)", "", text)
    for key in masks:
        text = _without_key(text, key)
    return text.encode()


def run_inputs(inputs: Path, directory: Path) -> int:
    """Run this checkout's program over every run laid under `inputs` (`lay_inputs`) and record under `directory`, by the run's name, its `status`, its `stdout`, its `stderr` unless the run's answer there differs from run to run, what it wrote or changed in its folder under `wrote/`, and the files it deleted in `gone`. The runs go on in folders under `WORK` beside `directory`, which both sides use in turn, so that an answer that tells its folder's path by its length tells the same one, and which are deleted at the end. Return the number of runs. Raises `ValueError` when a file a run reads cannot be made."""
    from engine.fixtures import program_runs

    _sources_of_runs()
    listed = json.loads((inputs / RUNS).read_text(encoding="utf-8"))
    read = {
        "/".join(compiled)
        for entry in listed
        for made in entry["deferred"].values()
        if (compiled := _compiled(made, entry["name"].rpartition("/")[0])) is not None
    }
    written: dict[str, bytes] = {}
    resolve = _made_by(inputs / "scratch", written)
    work = directory.parent / WORK
    environment = {name: value for name, value in os.environ.items() if name not in UNINHERITED}
    at = work
    for place, entry in enumerate(listed):
        if not entry["goes_on"]:
            at = (work / f"{place:05}").resolve()
            at.mkdir(parents=True)
        laid = inputs / f"{place:05}"
        for path in sorted(laid.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(laid).as_posix()
            data = path.read_bytes()
            if name not in entry["made"]:
                data = data.replace(program_runs.AT.encode(), str(at).encode())
            (at / name).parent.mkdir(parents=True, exist_ok=True)
            (at / name).write_bytes(data)
            shutil.copymode(path, at / name)
            os.utime(at / name, (program_runs.TIME, program_runs.TIME))
        case = entry["name"].rpartition("/")[0]
        for name, made in entry["deferred"].items():
            (at / name).parent.mkdir(parents=True, exist_ok=True)
            (at / name).write_bytes(resolve(made, case))
            os.utime(at / name, (program_runs.TIME, program_runs.TIME))
        before = _tree(at)
        own = dict(environment)
        if entry["program"] in COUNTED:
            own["AMS_OUTPUT_COUNTS"] = str(at / "counts.tsv")
        command = [
            *ams_program.command(entry["program"]),
            *(argument.replace(program_runs.AT, str(at)) for argument in entry["arguments"]),
        ]
        try:
            done = subprocess.run(
                command,
                input=entry["input"].replace(program_runs.AT, str(at)).encode(errors="surrogateescape"),
                capture_output=True,
                cwd=at,
                env=own,
                timeout=RUN_TIMEOUT,
            )
            status, stdout, stderr = f"{done.returncode}\n", done.stdout, done.stderr
        except subprocess.TimeoutExpired as stopped:
            status, stdout, stderr = (
                f"timed out after {RUN_TIMEOUT} seconds\n",
                stopped.stdout or b"",
                stopped.stderr or b"",
            )
        after = _tree(at)
        record = directory / entry["name"]
        record.mkdir(parents=True)
        masks = entry["masks"]
        (record / "status").write_text(status, encoding="utf-8")
        (record / "stdout").write_bytes(as_recorded(stdout, at, masks))
        if entry["told"]:
            (record / "stderr").write_bytes(as_recorded(stderr, at, masks))
        for name, data in after.items():
            if before.get(name) != data:
                (record / "wrote" / name).parent.mkdir(parents=True, exist_ok=True)
                (record / "wrote" / name).write_bytes(as_recorded(data, at, masks))
            if f"{entry['name']}/{name}" in read:
                written[f"{entry['name']}/{name}"] = data
        if gone := sorted(set(before) - set(after)):
            (record / "gone").write_text("".join(f"{name}\n" for name in gone), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return len(listed)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.blood_compare",
        description="Make a whole build with the program of another Blood version or commit and one with today's, and compare every file the two leave; with --runs, run each side's program over the test inputs instead.",
    )
    parser.add_argument(
        "against",
        nargs="?",
        metavar="VERSION|COMMIT",
        help="the Blood version to compile today's packages with, or the commit to take the Blood packages from, with the version its lock pins",
    )
    parser.add_argument(
        "--runs",
        nargs="?",
        const="HEAD",
        metavar="VERSION|COMMIT",
        help="compare the two sides' runs over the test inputs, not two whole builds; the commit is HEAD when none is named",
    )
    parser.add_argument(
        "--build", nargs=2, type=Path, metavar=("DIRECTORY", "ANSWER"), help=argparse.SUPPRESS
    )
    parser.add_argument(
        "--run-inputs", nargs=3, type=Path, metavar=("INPUTS", "DIRECTORY", "ANSWER"), help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if args.build is not None or args.run_inputs is not None:
        *_inputs, directory, answer = args.build or args.run_inputs
        if Path.cwd().resolve() != ROOT:
            # Python can be told to look for modules elsewhere first, and both builds would then run one checkout's program.
            print(f"blood-compare: a build in {Path.cwd()} runs the code of {ROOT}", file=sys.stderr)
            return 1
        # `_compile` left the program.
        ams_program.adopt_parent_build()
        try:
            if args.build is not None:
                made = build(directory)
            else:
                started = time.perf_counter()
                count = run_inputs(args.run_inputs[0], directory)
                made = {"runs": count, "seconds": time.perf_counter() - started}
            answer.write_text(json.dumps(made))
        except (RuntimeError, ValueError, OSError) as error:
            print(f"blood-compare: {error}", file=sys.stderr)
            return 1
        return 0
    if args.against is not None and args.runs is not None:
        parser.error("name what to compare with once, after --runs")
    if args.against is None and args.runs is None:
        parser.error("name a Blood version or a commit to compare with")
    from engine.review import store_lock

    HOME.mkdir(parents=True, exist_ok=True)
    try:
        with store_lock.hold_flock(store_lock.lock_path_for(HOME), blocking=False):
            if args.runs is not None:
                return _compare_runs(args.runs)
            assert args.against is not None
            return _compare(args.against)
    except store_lock.LockBusy:
        print(f"blood-compare: another run is using {HOME.relative_to(ROOT)}", file=sys.stderr)
        return 2
    except (CompareError, ams_program.BuildError, ValueError) as error:
        print(f"blood-compare: {error}", file=sys.stderr)
        return 2


def _compare_runs(against: str) -> int:
    command = _command()
    before = _sources()
    sides = _versions(against, command, runs=True)
    _start(sides, runs=True)
    count, lines = lay_inputs(HOME / INPUTS)
    for line in lines:
        print(line)
    print(f"blood-compare: {count} runs laid in {(HOME / INPUTS).relative_to(ROOT)}", flush=True)
    for side in sides:
        if side.other:
            _make_checkout(side)
            _have_packages(command, side)
            _compile(side)
    made: dict[str, dict] = {}
    for side in sides:
        answer = _made(side, HOME / INPUTS)
        if answer is None:
            return 2
        made[side.name] = answer
    if _sources() != before:
        print("blood-compare: the sources changed while the programs ran; run it again", file=sys.stderr)
        return 2
    first, second = (HOME / side.name for side in sides)
    difference = compare(first, second)
    details = {
        name: font_detail((first / name).read_bytes(), (second / name).read_bytes())
        for name in difference.content
    }
    for line in report_lines(difference, *_compared(sides, runs=True), details=details, kind="side"):
        print(line)
    for name, answer in made.items():
        print(f"blood-compare: {name}: {answer['runs']} runs in {answer['seconds']:.0f} s")
    return 1 if difference.real else 0


def _compare(against: str) -> int:
    command = _command()
    before = _sources()
    sides = _versions(against, command)
    _start(sides)
    for side in sides:
        if side.other:
            _make_checkout(side)
            _have_packages(command, side)
            _compile(side)
    made: dict[str, dict] = {}
    for side in sides:
        answer = _made(side)
        if answer is None:
            return 2
        made[side.name] = answer
    if _sources() != before:
        print("blood-compare: the sources changed while the builds ran; run it again", file=sys.stderr)
        return 2
    difference = compare(*(HOME / side.name for side in sides))
    for line in report_lines(difference, *_compared(sides)):
        print(line)
    for name, answer in made.items():
        print(
            f"blood-compare: {name}: {answer['seconds']:.0f} s, the table build's largest process {_peak(answer)}"
        )
    return 1 if difference.real else 0


if __name__ == "__main__":
    from engine.tools.command_line import end_with

    end_with(main)
