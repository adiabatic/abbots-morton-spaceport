"""Put HarfBuzz where the Blood sweep package (`engine/sweep-blood`) links it from: the `harfbuzz` folder inside the package, which git ignores, holds the source tree and a static library compiled from it.

A Blood package names the files it compiles and links in its `package.blood`, and they have to lie inside the package. So the tree that `harfbuzz_source.ensure_source` keeps, the one `uv.lock` pins, is copied into the package as `harfbuzz/src`, with a stamp beside it that holds the pin's hash and a digest of the tree's file names and sizes (`ensure_tree`). A call that finds the tree its stamp describes copies nothing; any other tree, one with a file missing among them, is copied again. The copy is made whole in that tree's store and renamed into place, stamp and all.

The manifest does not name HarfBuzz in `c_sources`, since Blood 0.0.26 compiles a C++ source there again in every build (`anomalyco/blood#9233`). `ensure_archive` compiles the tree's `harfbuzz.cc` once into `harfbuzz/lib/libharfbuzz_ams.a`, which the manifest links through `lib_dirs` and `libs`, with the compiler Blood runs (`blood_compiler`) and the command lines of `commands`: a compile line that follows the command Blood `COMMAND_BLOOD` runs for a `c_sources` entry, then `ar`. That command names Blood's default CPU, so a call refuses while Blood's BLOOD_CPU variable is set, and on macOS Blood's default target version, which Blood raises to the one MACOSX_DEPLOYMENT_TARGET names, so a call there refuses while that variable is set. The archive's stamp holds that release, the tree's stamp, the digest of the tree's contents, the command lines, the compiler's identity (its `--version` output and the digest of the binary it resolves to), the digest of the archive itself, and the path and digest of every file outside the tree that the compile read, the system's and the compiler's headers among them, by the list the compile line's `-MD -MF` writes (`_headers_read`), and every call checks all of them and that the library's folder holds the archive and its stamp alone, so a new pin, source, flag, command line, compiler, header or Blood release, a header the compile read that is gone, an archive that is not the one compiled, or another file in that folder, which the link would search first, compiles it again, and every `blood build` links the archive as it stands. The archive needs the C++ runtime, which Blood does not link, and on Linux the math library, which Blood links under `--as-needed` before the archive, where nothing has asked for it yet, so the manifest's `libs` names both after the archive. The keys name the archive by the pin and by the command lines on every host (`recipe_digest`), beside the Blood version the lock pins.

The caller holds the workspace's store lock (`blood_build.store_lock`), as `blood_build.build` and the command here do, so no compile reads the tree or the archive while it is replaced and no two copies run at once.

Run as: uv run python -m engine.tools.blood_harfbuzz, which prints the archive's path. A `blood` command in the workspace that builds or tests the sweep package needs it once per checkout, and again after a uharfbuzz bump, a new compiler or a Blood bump.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from engine.tools import harfbuzz_source

# The folder `blood_build` runs Blood in (`blood_build.WORKSPACE`).
WORKSPACE = Path("engine")
PACKAGE_HOME = WORKSPACE / "sweep-blood" / "harfbuzz"
# The folder of the HarfBuzz home that the manifest's `lib_dirs` names, and the library's name in its `libs`.
LIB_DIR = "lib"
LIBRARY = "harfbuzz_ams"
ARCHIVE_STAMP_NAME = "archive.stamp"
# HarfBuzz's flags for its single-file build.
SOURCE_FLAGS = (
    "-std=c++11",
    "-DHB_EXPERIMENTAL_API=1",
    "-DHAVE_MMAP=1",
    "-DHAVE_UNISTD_H=1",
    "-DHAVE_SYS_MMAN_H=1",
    "-O3",
    "-w",
)
# The Blood release whose command for a `c_sources` entry `HOSTS` and `commands` follow (the `commands` docstring says which of its words they leave out), and whose choice of compiler on Linux `blood_compiler` and `VERSIONED_CLANG` copy. engine/test_blood_build.py holds it to the version `engine/package.lock` pins, so a Blood bump fails that test until they are taken again from the new release. To read a release's command on a host, build a package whose manifest names a C++ file in `c_sources` with `BLOOD_CC` naming a wrapper that logs its arguments and runs `clang`, on each host `HOSTS` names; to read its choice of compiler, build that package without `BLOOD_CC` and read the compile's first word in `ps`.
COMMAND_BLOOD = "0.0.26"
# What Blood puts around a `c_sources` entry's flags on each host this archive is compiled on, by `sys.platform` and machine, while BLOOD_CPU and, on macOS, MACOSX_DEPLOYMENT_TARGET are unset: the target before them and Blood's default CPU after. The macOS target names the lowest version Blood compiles for; Blood takes a later one from MACOSX_DEPLOYMENT_TARGET, which `ensure_archive` refuses. A host it lacks cannot build the sweep package.
HOSTS = {
    ("linux", "x86_64"): ("--target=x86_64-unknown-linux-gnu", "-march=x86-64-v3"),
    ("linux", "aarch64"): ("--target=aarch64-unknown-linux-gnu", "-march=armv8.2-a+dotprod+lse"),
    ("darwin", "arm64"): ("--target=arm64-apple-macosx15.0", "-mcpu=apple-m1"),
}
# The variable that names the C compiler Blood runs (`blood_compiler`).
COMPILER_ENV = "BLOOD_CC"
# The variable that names the CPU Blood compiles for, which `ensure_archive` refuses (the module docstring).
CPU_ENV = "BLOOD_CPU"
# The variable that names the macOS version Blood compiles for where it is later than the one in `HOSTS`, which `ensure_archive` refuses on macOS at any value.
DEPLOYMENT_ENV = "MACOSX_DEPLOYMENT_TARGET"
# The words of `commands` that `ensure_archive` fills in: the compiler, `ar`, the object, the list of the files the compile reads and the archive.
COMPILER, AR, OBJECT, DEPFILE, ARCHIVE = "<cc>", "<ar>", "<object>", "<depfile>", "<archive>"
# The versioned Clang drivers Blood prefers on Linux when `COMPILER_ENV` is not set.
VERSIONED_CLANG = re.compile(r"clang-([0-9]+)")
COMPILE_TIMEOUT = 1800


def _host() -> tuple[str, str]:
    return sys.platform, platform.machine()


def commands(host: tuple[str, str]) -> list[list[str]]:
    """The command lines that make the archive on `host`, run in order from the HarfBuzz home, with `COMPILER`, `AR`, `OBJECT`, `DEPFILE` and `ARCHIVE` where `ensure_archive` puts the compiler, `ar`, the object, the list of the files the compile reads and the archive: Blood's command for a `c_sources` entry, with the source's paths relative to that folder, which changes only the file names in HarfBuzz's assertion messages and keeps them the same in every checkout, and without the four `-Xclang` pairs that pass `-header-include-file <file>`, `-header-include-filtering=none` and `-header-include-format=textual`, a second list of the headers the compile reads, which changes no byte of the object; then `ar`. Raises `HarfBuzzSourceError` for a host `HOSTS` lacks."""
    if host not in HOSTS:
        raise harfbuzz_source.HarfBuzzSourceError(f"no command compiles HarfBuzz on {host[0]} {host[1]}")
    target, cpu = HOSTS[host]
    return [
        [
            COMPILER,
            "-c",
            "-MD",
            "-MF",
            DEPFILE,
            target,
            *SOURCE_FLAGS,
            "-Isrc",
            cpu,
            "-ffile-compilation-dir=.",
            "-fdebug-compilation-dir=.",
            "-o",
            OBJECT,
            "--",
            f"src/{harfbuzz_source.AMALGAMATION}",
        ],
        [AR, "rcs", ARCHIVE, OBJECT],
    ]


def _lines(host: tuple[str, str]) -> str:
    return "".join(f"{' '.join(line)}\n" for line in commands(host))


def recipe_digest() -> str:
    """The digest of the command lines that make the archive on every host of `HOSTS`, each under its host's name, the same on each machine."""
    lines = "".join(f"{system} {machine}\n{_lines((system, machine))}" for system, machine in sorted(HOSTS))
    return hashlib.sha256(lines.encode()).hexdigest()


def _stamp_text(pin: harfbuzz_source.SdistPin, tree: Path) -> str:
    """The stamp of `tree` as a copy of the source `pin` names: the pin's hash, then the digest of every file's path below the tree and size."""
    files = sorted(
        f"{path.relative_to(tree).as_posix()}\t{path.stat().st_size}\n"
        for path in tree.rglob("*")
        if path.is_file()
    )
    return f"{pin.sha256}\n{hashlib.sha256(''.join(files).encode()).hexdigest()}\n"


def ensure_tree(root: Path = harfbuzz_source.ROOT) -> Path:
    """Return the package's HarfBuzz tree under `root`, copying it from `harfbuzz_source.STORE` first unless the tree there is whole and of the hash `root`'s `uv.lock` pins. A copy replaces the whole home, the archive with it. The caller holds the store lock."""
    pin = harfbuzz_source.locked_pin(root / "uv.lock")
    home = root / PACKAGE_HOME
    target = home / "src"
    stamp = home / harfbuzz_source.STAMP_NAME
    if stamp.is_file() and stamp.read_bytes() == _stamp_text(pin, target).encode():
        return target
    source = harfbuzz_source.ensure_source(root)
    store = root / harfbuzz_source.STORE
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store, prefix=".package.") as scratch:
        staged = Path(scratch) / "tree"
        shutil.copytree(source, staged / "src")
        (staged / harfbuzz_source.STAMP_NAME).write_text(_stamp_text(pin, staged / "src"))
        if home.exists():
            shutil.rmtree(home)
        staged.rename(home)
    return target


def _tool(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise harfbuzz_source.HarfBuzzSourceError(f"no {name} on PATH to compile HarfBuzz with")
    return found


def _newest_versioned_clang() -> str | None:
    """The `clang-<N>` on the PATH with the highest N, the first of that N on the PATH, or None where there is none."""
    best: tuple[int, str] | None = None
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        try:
            entries = list(os.scandir(folder or "."))
        except OSError:
            continue
        for entry in sorted(entries, key=lambda entry: entry.name):
            matched = VERSIONED_CLANG.fullmatch(entry.name)
            if matched is None or not os.access(entry.path, os.X_OK) or not os.path.isfile(entry.path):
                continue
            if best is None or int(matched[1]) > best[0]:
                best = (int(matched[1]), entry.path)
    return None if best is None else best[1]


def blood_compiler(root: Path = harfbuzz_source.ROOT) -> str:
    """The C compiler Blood runs for a `c_sources` entry in `root`'s workspace, as a path that is started under the name Blood starts it by: the one `BLOOD_CC` names where it is set, a name looked up on the PATH and a path with a folder in it taken from the workspace folder, where `blood_build` runs Blood, without following a symbolic link and without checking that it exists; without it, on Linux, the highest-numbered `clang-<N>` on the PATH, and `clang` on the PATH where there is none; on macOS, `clang` on the PATH, a rule not read from Blood. Raises `HarfBuzzSourceError` where a name it looks up on the PATH is not there."""
    named = os.environ.get(COMPILER_ENV)
    if named:
        if os.sep not in named:
            return _tool(named)
        return os.path.abspath(root / WORKSPACE / named)
    if _host()[0] == "linux" and (versioned := _newest_versioned_clang()) is not None:
        return versioned
    return _tool("clang")


def _file_digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _compiler_identity(compiler: str) -> str:
    """What says which compiler `compiler` is: its `--version` output and the digest of the binary it resolves to through symbolic links. Raises `HarfBuzzSourceError` when `--version` fails."""
    try:
        ran = subprocess.run(
            [compiler, "--version"], capture_output=True, text=True, errors="replace", timeout=60
        )
        binary = _file_digest(Path(compiler).resolve())
    except (OSError, subprocess.TimeoutExpired) as error:
        raise harfbuzz_source.HarfBuzzSourceError(f"{compiler} does not say its version: {error}") from None
    if ran.returncode != 0:
        raise harfbuzz_source.HarfBuzzSourceError(
            f"{compiler} does not say its version: `--version` exits {ran.returncode}"
        )
    return f"{ran.stdout}{binary}\n"


def compiler_digest(root: Path = harfbuzz_source.ROOT) -> str:
    """The digest of which C compiler `blood_compiler` names (`_compiler_identity`), which a build of the program records (`build_record`). Raises `HarfBuzzSourceError` where there is none or it does not say its version."""
    return hashlib.sha256(_compiler_identity(blood_compiler(root)).encode()).hexdigest()


def _tree_digest(tree: Path) -> str:
    """The digest of every file's path below `tree` and the digest of its contents."""
    files = sorted((path.relative_to(tree).as_posix(), path) for path in tree.rglob("*") if path.is_file())
    return hashlib.sha256(
        "".join(f"{name}\t{_file_digest(path)}\n" for name, path in files).encode()
    ).hexdigest()


def _depfile_words(text: str) -> list[str]:
    """The words of the Make rule a compiler's `-MD -MF` file holds, in order, unescaped as Clang escapes them: a backslash before a space or `#` stands for that character, `$$` for `$`, and a backslash before a line break joins the lines."""
    words: list[str] = []
    word: list[str] = []
    at = 0
    while at < len(text):
        char, after = text[at], text[at + 1 : at + 2]
        if char == "\\" and after in (" ", "#"):
            word.append(after)
            at += 2
            continue
        if char == "$" and after == "$":
            word.append("$")
            at += 2
            continue
        if char.isspace() or (char == "\\" and after in ("\n", "\r")):
            if word:
                words.append("".join(word))
                word = []
            at += 1 if char.isspace() else 2
            continue
        word.append(char)
        at += 1
    if word:
        words.append("".join(word))
    return words


def _headers_read(depfile: Path, home: Path) -> list[str]:
    """The files the compile run in `home` read, by the list `depfile` holds, outside the tree `home / 'src'` that `_tree_digest` covers: each as the list names it, a relative path joined to `home`, sorted, without repeats. Raises `HarfBuzzSourceError` where the list cannot be read or holds no rule."""
    try:
        words = _depfile_words(os.fsdecode(depfile.read_bytes()))
    except OSError as error:
        raise harfbuzz_source.HarfBuzzSourceError(
            f"the compiler wrote no list of the files HarfBuzz reads: {error}"
        ) from None
    target = next((at for at, word in enumerate(words) if word.endswith(":")), None)
    if target is None:
        raise harfbuzz_source.HarfBuzzSourceError(
            f"the compiler's list of the files HarfBuzz reads holds no rule: {depfile}"
        )
    tree = os.path.abspath(home / "src")
    found = set()
    for word in words[target + 1 :]:
        path = os.path.join(home, word)
        if os.path.commonpath([tree, os.path.abspath(path)]) != tree:
            found.add(path)
    return sorted(found)


def _headers_text(paths: list[str]) -> str | None:
    """A line for each of `paths`, in order: the digest of its contents and the path. None where one cannot be read."""
    try:
        return "".join(f"{_file_digest(Path(path))}\t{path}\n" for path in paths)
    except OSError:
        return None


def _run(command: list[str], cwd: Path) -> None:
    """Run `command` in `cwd`, raising `HarfBuzzSourceError` with the end of what it said, in one line, when it fails."""
    try:
        ran = subprocess.run(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=COMPILE_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise harfbuzz_source.HarfBuzzSourceError(f"{Path(command[0]).name} did not run: {error}") from None
    if ran.returncode != 0:
        said = " ".join(ran.stdout.split())[-400:] or "it says nothing"
        raise harfbuzz_source.HarfBuzzSourceError(
            f"{Path(command[0]).name} exits {ran.returncode} on HarfBuzz ({said})"
        )


def archive_path(root: Path = harfbuzz_source.ROOT) -> Path:
    """Where the package's HarfBuzz library stands under `root`."""
    return root / PACKAGE_HOME / LIB_DIR / f"lib{LIBRARY}.a"


def ensure_archive(root: Path = harfbuzz_source.ROOT) -> Path:
    """Return the package's HarfBuzz library under `root`, compiling it from the package's tree first unless its stamp is the one that `COMMAND_BLOOD`, the tree's stamp and contents, the command lines, the compiler, the library on disk and the files outside the tree that the compile read give and its folder holds nothing else (the module docstring). The library is made in a temporary folder of the home and renamed into place with its stamp, so a compile that fails or is stopped leaves the library that was there, and a stop between the deletion of the old library's folder and the rename leaves none, which the next call compiles; before a compile, a temporary folder that a killed compile left is deleted. Raises `HarfBuzzSourceError` while BLOOD_CPU is set, on macOS while MACOSX_DEPLOYMENT_TARGET is, and where the compile writes no list of the files it read or lists one that cannot be read. The caller holds the store lock and has put the tree in place (`ensure_tree`)."""
    if os.environ.get(CPU_ENV):
        raise harfbuzz_source.HarfBuzzSourceError(
            f"{CPU_ENV} is set, and the library is compiled for Blood's default CPU alone; unset it"
        )
    if _host()[0] == "darwin" and os.environ.get(DEPLOYMENT_ENV):
        raise harfbuzz_source.HarfBuzzSourceError(
            f"{DEPLOYMENT_ENV} is set, and the library is compiled for Blood's default macOS version alone; unset it"
        )
    home = root / PACKAGE_HOME
    compiler = blood_compiler(root)
    host = _host()
    lines = _lines(host)
    try:
        tree_stamp = (home / harfbuzz_source.STAMP_NAME).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise harfbuzz_source.HarfBuzzSourceError(
            f"the package's HarfBuzz tree has no stamp: {error}"
        ) from None
    inputs = f"blood {COMMAND_BLOOD}\n{tree_stamp}{_tree_digest(home / 'src')}\n{lines}{_compiler_identity(compiler)}"
    archive = archive_path(root)
    stamp = archive.parent / ARCHIVE_STAMP_NAME
    if archive.is_file() and stamp.is_file():
        alone = sorted(path.name for path in archive.parent.iterdir()) == sorted((archive.name, stamp.name))
        held = stamp.read_bytes().decode("utf-8", errors="surrogateescape")
        made = f"{inputs}{_file_digest(archive)}\n"
        if alone and held.startswith(made):
            paths = [line.partition("\t")[2] for line in held[len(made) :].split("\n")[:-1]]
            read = _headers_text(paths)
            if read is not None and held == f"{made}{read}":
                return archive
    for leftover in home.glob(f".{LIB_DIR}.*"):
        shutil.rmtree(leftover, ignore_errors=True)
    print(f"compiling HarfBuzz into {archive.relative_to(root)}", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory(dir=home, prefix=f".{LIB_DIR}.") as scratch:
        staged = Path(scratch) / LIB_DIR
        staged.mkdir()
        words = {
            COMPILER: compiler,
            AR: _tool("ar"),
            OBJECT: str(Path(scratch) / "harfbuzz.o"),
            DEPFILE: str(Path(scratch) / "harfbuzz.d"),
            ARCHIVE: str(staged / archive.name),
        }
        for line in commands(host):
            _run([words.get(word, word) for word in line], home)
        read = _headers_text(_headers_read(Path(words[DEPFILE]), home))
        if read is None:
            raise harfbuzz_source.HarfBuzzSourceError(
                "a file the compiler lists as read for HarfBuzz cannot be read"
            )
        (staged / ARCHIVE_STAMP_NAME).write_bytes(
            f"{inputs}{_file_digest(staged / archive.name)}\n{read}".encode("utf-8", errors="surrogateescape")
        )
        if archive.parent.exists():
            shutil.rmtree(archive.parent)
        staged.rename(archive.parent)
    return archive


def ensure_package_source(root: Path = harfbuzz_source.ROOT) -> Path:
    """Put the package's HarfBuzz tree and library in place under `root` (`ensure_tree`, `ensure_archive`) and return the library. The caller holds the store lock."""
    ensure_tree(root)
    return ensure_archive(root)


def main() -> int:
    from engine.tools import blood_build

    try:
        with blood_build.store_lock(harfbuzz_source.ROOT):
            print(ensure_package_source())
    except harfbuzz_source.HarfBuzzSourceError as error:
        raise SystemExit(f"harfbuzz source: {error}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
