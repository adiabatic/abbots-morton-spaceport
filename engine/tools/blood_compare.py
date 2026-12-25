"""Make a whole build of the current sources with the Rust programs and another with the Blood ones, and compare every file the two leave: `make blood-compare`. With `--against`, both builds run the Blood programs, compiled by two versions of Blood, which is the check on a move to another one: `make blood-compare ARGS='--against 0.0.21'`.

The builds go into `rust` and `blood` under `HOME`, one after the other, and nothing under engine/out/ is read or written. Each is made in a child of its own under `AMS_PROGRAMS` (`engine/tools/programs.py`) and runs what a build runs: the build crate's or package's own whole run over tables made from scratch, the four fonts of Mono and Junior, the Manual-pin gate and the kern inventory's position check, so all four programs take part. `AMS_RUNES` narrows both builds to a small alphabet, without Mono and Junior, which hold every rune. The stamps a build takes of its programs' sources differ between the languages by design, so both builds carry `STAMP` in their place, and a difference that is left is one between what the programs write.

A file that differs is named, and so, apart from those, is one that differs only where it records the folder it was built in. The command exits 1 when a file differs otherwise or only one build has it, 2 when a build failed or the sources moved between the two, and 0 when they agree. It ends with the largest process of each table build, which `kernel_exec.TABLE_BUILD_PEAK_BYTES` bounds. The verdict names the two builds, and the alphabet where `AMS_RUNES` narrows it. Both folders stay for a look until the next run, which deletes what `MADE` lists and nothing else under `HOME`.

`--against` takes a Blood version or a commit, and compares a build with that one, made first, to a build with the version `engine/package.lock` pins:

- A version, such as `0.0.21`, compiles today's packages, with their lock made again for that version. It has to be installed beside the pinned one, and a line says how to install it when it is not.
- A commit, for packages that only one of the two versions compiles, gives the first build that commit's packages and the version its lock pins. The Python, the glyph data and the HarfBuzz source are today's in both builds, so a difference can come from the packages' own changes as well as from the compiler. A commit whose packages and lock are today's is refused. One that differs in the packages alone is a check of that change, with one compiler on both sides, and the verdict says so.

The build with the other version is made in a checkout of its own, `HOME/checkout-<version>`, which each run makes anew: a copy of this checkout's files, with its own lock, compiler's store and `engine/blood-target`, and compiled without Blood's object cache. So nothing the other version compiles there stands where a build of this checkout looks for a program. That holds for the other version's checkout alone: this checkout's own store (`.blood` in engine/) and the machine's `~/.cache/blood` can hold work of both versions, from the compiles made here before and after a move, and the build with the pinned version uses them as any build here does. Each build's child says which version its programs were compiled with, and any but the one meant fails it.

Nothing is downloaded for the other version but the HarfBuzz source, where this checkout has none yet either: a compiler or a package that this machine lacks stops the run with the command that gets it.

Run as: uv run python -m engine.tools.blood_compare [--against VERSION|COMMIT]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from engine.tools import blood_build, crate_build, harfbuzz_source, programs, sweep_binary
from engine.tools.peak_rss import format_gb

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "tmp" / "blood-compare"
# What both builds carry where a build records a digest of its programs' sources: the tables' stamp, the table build record's digests and the replay's structure stamp.
STAMP = hashlib.sha256(b"blood-compare").hexdigest()
LANGUAGES = (programs.RUST, programs.BLOOD)
# The variable that turns off, at `0`, the store of compiled objects that every Blood version on the machine shares.
OBJECT_CACHE_ENV = "BLOOD_OBJ_CACHE"
# The exit status of a child whose programs did not compile.
UNCOMPILED = 3
# What stands for a build's own folder when two files are compared again without it.
FOLDER = b"<the build's folder>"
# A Blood version, as `--against` takes it.
VERSION = re.compile(r"v?(\d+\.\d+\.\d+)")
# The file under `HOME` that lists what the last run made there, one name a line.
MADE = "made.txt"
# What a checkout takes from the commit `--against` names.
PACKAGES = (
    *(path.as_posix() for path in blood_build.WORKSPACE_FILES),
    *((blood_build.WORKSPACE / package).as_posix() for package in blood_build.PACKAGES),
)


@dataclass(frozen=True)
class Side:
    """One of the two builds: its name, which its folder under `HOME` has, what the verdict calls it, the Blood version that compiles its programs (None for the Rust ones), the checkout it is made in, what its child's environment holds beside this process's, and the commit its packages are from when they are not today's."""

    name: str
    what: str
    blood: str | None
    checkout: Path
    environment: Mapping[str, str]
    commit: str | None = None

    @property
    def other(self) -> bool:
        """Whether this is the build with the version `--against` asks for, in a checkout made for it."""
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


def report_lines(difference: Difference, compared: str = "", note: str = "") -> list[str]:
    """The lines that name what `compare` found, the verdict last, which says what was `compared` and ends with `note`."""
    lines = [f"only in {home}: {name}" for home, name in difference.only]
    lines += [f"differs: {name}" for name in difference.content]
    lines += [f"differs only in the folder it names: {name}" for name in difference.folder]
    verdict = "the two builds differ" if difference.real else "the two builds agree"
    return [
        *lines,
        f"blood-compare: {verdict}{compared}: {difference.files} files in both, {len(difference.content)} of them different, {len(difference.folder)} different only in the folder they name, {len(difference.only)} in one build only{note}",
    ]


def _compared(sides: tuple[Side, Side]) -> tuple[str, str]:
    """What the verdict says of the two builds: what they are and the alphabet when it is narrowed, and, where one Blood version compiled both, that they do not test another."""
    from engine.pipeline import spec_load

    first, second = sides
    runes = spec_load.alphabet_token()
    alphabet = "" if runes is None else f", over the runes {runes} alone"
    note = (
        f". Both builds were compiled with Blood {first.blood}, so this says nothing about a move to another version"
        if first.blood == second.blood
        else ""
    )
    return f" ({first.what}, and {second.what}{alphabet})", note


def compile_programs() -> None:
    """Compile each of the four programs this process runs, unless the binary on disk is current. Raises `RuntimeError` when one does not compile."""
    from engine.pipeline import spec_exec, table_build_exec

    spec_exec.ensure_built()
    table_build_exec.ensure_built()
    sweep_binary.ensure_built()


def _compiler() -> str | None:
    """The Blood version that compiled this process's programs, or None for the Rust ones. It is the version this checkout's lock pins: a compile starts only after `blood` has answered with that version in the environment the compile gets, and a program from an earlier compile is current only for the lock it was compiled under (`blood_build.build`). `blood` is asked once more here, since every program may be current."""
    if not programs.blood():
        return None
    blood_build.find_compiler(ROOT)
    return blood_build.pinned_version(ROOT)


def build(directory: Path) -> dict:
    """Make a whole build of the sources on disk into `directory` with the programs `compile_programs` left, and return its seconds, the programs' own compiles left out, and its table build's peaks. Raises `SystemExit` with the reason when the build is red."""
    from engine.pipeline import (
        build_family,
        run_build,
        run_build_exec,
        run_build_gates,
        spec_load,
    )

    spec = spec_load.load_default_spec()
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


def _languages() -> tuple[Side, Side]:
    """The two builds of a comparison of the languages."""
    pinned = blood_build.pinned_version(ROOT)
    return (
        Side(programs.RUST, "the Rust programs", None, ROOT, {programs.ENV: programs.RUST}),
        Side(
            programs.BLOOD,
            f"the Blood programs under Blood {pinned}",
            pinned,
            ROOT,
            {programs.ENV: programs.BLOOD},
        ),
    )


def _versions(against: str, command: str) -> tuple[Side, Side]:
    """The two builds of a comparison of two Blood versions, the one `against` names first; `command` is the `blood` command. Raises `BloodError` when `against` names nothing to compare, or a version this machine lacks."""
    pinned = blood_build.pinned_version(ROOT)
    commit = None
    whose = "today's"
    if named := VERSION.fullmatch(against):
        name = version = named[1]
        if version == pinned:
            raise blood_build.BloodError(
                f"{blood_build.LOCK_FILE} pins Blood {pinned} itself: --against takes another version, or a commit"
            )
    else:
        commit = name = _commit(against)
        whose = f"commit {commit}'s"
        lock = f"{commit}:{blood_build.LOCK_FILE.as_posix()}"
        version = blood_build.locked_version(_git("show", lock).decode(), lock)
    environment = {programs.ENV: programs.BLOOD, blood_build.TOOLCHAIN_ENV: version, OBJECT_CACHE_ENV: "0"}
    _check_installed(command, version, environment)
    checkout = HOME / f"checkout-{version}"
    return (
        Side(name, f"{whose} packages under Blood {version}", version, checkout, environment, commit),
        Side(
            pinned,
            f"today's packages under Blood {pinned}",
            pinned,
            ROOT,
            {programs.ENV: programs.BLOOD},
        ),
    )


def _commit(against: str) -> str:
    """The short id of the commit `against` names. Raises `BloodError` when it names none, or one without the Blood packages, or one whose packages and lock are today's."""
    try:
        commit = _git("rev-parse", "--short", "--verify", f"{against}^{{commit}}").decode().strip()
    except blood_build.BloodError as error:
        raise blood_build.BloodError(
            f"--against {against} names no Blood version and no commit: {error}"
        ) from None
    held = _git("ls-tree", "-z", "--name-only", commit, "--", *PACKAGES).decode().split("\0")
    if missing := [path for path in PACKAGES if path not in held]:
        raise blood_build.BloodError(
            f"commit {commit} does not hold the Blood packages: it has no {', '.join(missing)}"
        )
    edited = _git("diff", "--name-only", commit, "--", *PACKAGES)
    if not edited + _git("ls-files", "--others", "--exclude-standard", "--", *PACKAGES):
        raise blood_build.BloodError(
            f"commit {commit} has today's Blood packages and lock, so there is nothing to compare: name the commit before the one that moved {blood_build.LOCK_FILE} to another version"
        )
    return commit


def _git(*arguments: str) -> bytes:
    """What a git command says about this repository. Raises `BloodError` with git's own first line when it fails."""
    ran = subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True)
    if ran.returncode != 0:
        said = ran.stderr.decode(errors="replace").strip().partition("\n")[0]
        raise blood_build.BloodError(f"`git {' '.join(arguments)}`: {said}")
    return ran.stdout


def _check_installed(command: str, version: str, environment: Mapping[str, str]) -> None:
    """Raise `BloodError`, with the command that installs `version`, unless `command` runs as that version under `environment`."""
    ran = _blood(command, ROOT, environment, "--version")
    found = re.match(r"blood (\d\S*)", ran.stdout)
    if found is None or found[1] != version:
        said = " ".join(ran.stdout.split()) or f"nothing, and exits {ran.returncode}"
        raise blood_build.BloodError(
            f"{command} does not run as Blood {version} (it says: {said}): run `{command} toolchain install {version}`"
        )


def _blood(
    command: str, checkout: Path, environment: Mapping[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    """Run `blood` in `checkout`'s workspace as a compile there does (`blood_build.build_environment`), its two outputs in one. Raises `BloodError` when it does not start or gives no answer."""
    try:
        return subprocess.run(
            [command, *arguments],
            cwd=checkout / blood_build.WORKSPACE,
            env=blood_build.build_environment({**os.environ, **environment}),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=blood_build.FETCH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise blood_build.BloodError(
            f"`blood {' '.join(arguments)}` gave no answer within {blood_build.FETCH_TIMEOUT} seconds"
        ) from None
    except OSError as error:
        raise blood_build.BloodError(f"`blood {' '.join(arguments)}` did not run: {error}") from None


def _start(sides: Sequence[Side]) -> None:
    """Delete what the run before left under `HOME`, which `MADE` lists, and what stands where `sides` go, and list the names this run makes before it makes any. The names of a comparison of the languages are the tool's own whether the list has them or not."""
    listed = HOME / MADE
    names = [name for side in sides for name in (side.name, f"{side.name}.json")]
    names += [side.checkout.name for side in sides if side.other]
    earlier = listed.read_text(encoding="utf-8").splitlines() if listed.exists() else []
    earlier += [name for language in LANGUAGES for name in (language, f"{language}.json")]
    for name in {*earlier, *names}:
        path = HOME / name
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    listed.write_text("".join(f"{name}\n" for name in names), encoding="utf-8")


def _make_checkout(side: Side) -> None:
    """Make `side`'s checkout, which `_start` cleared: a copy of every file of this checkout that git does not ignore, with the Blood packages and their lock from the commit `side` names, if it names one. Raises `BloodError` when the copy fails, on a full disk among others."""
    listed = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode()
    try:
        for name in sorted(set(listed.split("\0")) - {""}):
            if side.commit and name.startswith(PACKAGES):
                continue
            # A file deleted in the work tree is listed until the deletion is committed.
            if (ROOT / name).is_file():
                (side.checkout / name).parent.mkdir(parents=True, exist_ok=True)
                (ROOT / name).copy(side.checkout / name)
        if side.commit:
            packed = io.BytesIO(_git("archive", "--format=tar", side.commit, *PACKAGES))
            with tarfile.open(fileobj=packed) as archive:
                archive.extractall(side.checkout, filter="data")
    except (OSError, tarfile.TarError) as error:
        raise blood_build.BloodError(
            f"the checkout {side.checkout.relative_to(ROOT)} could not be made: {error}"
        ) from None
    harfbuzz_source.seed_source(side.checkout, ROOT)


def _have_packages(command: str, side: Side) -> None:
    """Check that this machine holds the packages the lock of `side`'s checkout pins, after making today's lock again for the version `side` compiles with, since a lock pins Blood's own packages at the release of the compiler. Raises `BloodError` with the command that downloads them when it does not."""
    verb = "update" if side.commit is None else "fetch"
    ran = _blood(command, side.checkout, side.environment, "pkg", verb, "--offline")
    if ran.returncode != 0:
        raise blood_build.BloodError(
            f"`blood pkg {verb} --offline` failed under Blood {side.blood} (it says: {' '.join(ran.stdout.split())}): if this machine lacks the packages of that version, run `cd {side.checkout / blood_build.WORKSPACE} && env {blood_build.TOOLCHAIN_ENV}={side.blood} {command} pkg {verb}`, which downloads them"
        )


def _made(side: Side) -> dict | None:
    """Make `side`'s build in a child and return what it says of itself, or None when it failed, which the child's own output explains and a line here ends."""
    directory, answer = HOME / side.name, HOME / f"{side.name}.json"
    directory.mkdir(parents=True)
    print(
        f"blood-compare: the {side.name} build, {side.what}, into {directory.relative_to(ROOT)}", flush=True
    )
    status = subprocess.run(
        [sys.executable, "-m", "engine.tools.blood_compare", "--build", str(directory), str(answer)],
        cwd=side.checkout,
        env={**os.environ, **side.environment},
    ).returncode
    made = json.loads(answer.read_text()) if status == 0 else None
    if made is not None and made["blood"] == side.blood:
        return made
    why = ""
    if made is not None:
        why = f": its programs were compiled with Blood {made['blood']}, not {side.blood}"
    elif status == UNCOMPILED and side.other and side.commit is None:
        why = f": today's packages do not compile with Blood {side.blood}. Name a commit whose packages do, such as the one before the lock moved: --against COMMIT"
    print(f"blood-compare: the {side.name} build failed, so nothing was compared{why}", file=sys.stderr)
    return None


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
        "--against",
        metavar="VERSION|COMMIT",
        help="compare two Blood versions instead: the one engine/package.lock pins and this one, or a commit's Blood packages with the version its lock pins",
    )
    parser.add_argument(
        "--build", nargs=2, type=Path, metavar=("DIRECTORY", "ANSWER"), help=argparse.SUPPRESS
    )
    args = parser.parse_args(argv)
    if args.build is not None:
        directory, answer = args.build
        if Path.cwd().resolve() != ROOT:
            # Python can be told to look for modules elsewhere first, and both builds would then run one checkout's programs.
            print(f"blood-compare: a build in {Path.cwd()} runs the code of {ROOT}", file=sys.stderr)
            return 1
        try:
            compile_programs()
            compiler = _compiler()
        except RuntimeError as error:
            print(f"blood-compare: {error}", file=sys.stderr)
            return UNCOMPILED
        try:
            answer.write_text(json.dumps({**build(directory), "blood": compiler}))
        except RuntimeError as error:
            print(f"blood-compare: {error}", file=sys.stderr)
            return 1
        return 0
    from engine.review import store_lock

    HOME.mkdir(parents=True, exist_ok=True)
    try:
        with store_lock.hold_flock(store_lock.lock_path_for(HOME), blocking=False):
            return _compare(args.against)
    except store_lock.LockBusy:
        print(f"blood-compare: another run is using {HOME.relative_to(ROOT)}", file=sys.stderr)
        return 2
    except (blood_build.BloodError, harfbuzz_source.HarfBuzzSourceError) as error:
        print(f"blood-compare: {error}", file=sys.stderr)
        return 2


def _compare(against: str | None) -> int:
    command = blood_build.find_compiler(ROOT)
    before = _sources()
    sides = _languages() if against is None else _versions(against, command)
    _start(sides)
    for side in sides:
        if side.other:
            _make_checkout(side)
            _have_packages(command, side)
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
    sys.exit(main())
