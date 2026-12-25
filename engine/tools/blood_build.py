"""Build the Blood programs, which the tools run unless `AMS_PROGRAMS=rust` puts the Rust ones in their place (`engine/tools/programs.py`), and say what they are built from.

The four modules that build and spawn a program (`engine/pipeline/spec_exec.py`, `engine/pipeline/kernel_exec.py`, `engine/pipeline/build_exec.py`, `engine/tools/sweep_binary.py`) take its binary, its relink lock, its sources and its build from here while the Blood programs run, and from its crate otherwise. The binaries, their locks and the records beside them stand in `TARGET`, which git ignores, apart from the packages, whose directories hold sources.

`build` leaves the record beside the binary that `crate_build` specifies, and while it matches compiles nothing and starts no compiler. A compile needs the Blood version that `engine/package.lock` pins (`pinned_version`), installed for the `blood` on the PATH or in `~/.blood/bin`; it never downloads a compiler. It does download the packages that lock pins where this machine lacks them (`_ensure_packages`), as cargo downloads a crate, and the lock's hash decides what it takes. The two programs that shape text compile HarfBuzz too, whose source it puts in place first (`blood_harfbuzz.ensure_package_source`).

The module imports only the standard library and leaves of `engine/tools`, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from engine.tools import blood_harfbuzz, crate_build, harfbuzz_source, programs

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = Path("engine")
TARGET = WORKSPACE / "blood-target"
# Held through every compile (`store_lock`), since the packages' builds share the workspace's store and the HarfBuzz tree.
STORE_LOCK_NAME = ".build.lock"
LOCK_FILE = WORKSPACE / "package.lock"
WORKSPACE_FILES = (WORKSPACE / "workspace.blood", LOCK_FILE)
# How many workers a compile runs, unless the environment states a number: a compile often runs beside other work.
BUILD_WORKERS = 2
# How long, in seconds, the download of the pinned packages may take.
FETCH_TIMEOUT = 600
# The variable that says which of the installed versions a `blood` runs as.
TOOLCHAIN_ENV = "BLOOD_TOOLCHAIN"
WORKER_VARIABLES = ("BLOOD_JOBS", "BLOOD_THREADS")
# Where Blood's installer puts the command under the home directory, for a process whose PATH lacks it.
INSTALLED = Path(".blood") / "bin" / "blood"
INSTALL_PAGE = "https://github.com/anomalyco/blood"
# What names a file that Blood compiles for `blood test` alone.
TEST_SUFFIX = "_tests.blood"
# The files that hold a manifest, which the keys read whole, comments included, as they read a crate's `Cargo.toml`.
MANIFEST_NAMES = frozenset({"package.blood", "workspace.blood"})
# What the reader of a Blood source stops at (`_without_comments`): a comment, the opening of a string, a character literal, or a quote that begins none, and inside a string's hole a brace as well.
_TOKENS = r"""//[^\n]*|(?<![\w.#])r(?P<hashes>#*)"|\"{3}|"|'(?:\\.|[^'\\\n])[^'\n]*'|'"""
_IN_CODE = re.compile(_TOKENS)
_IN_HOLE = re.compile(rf"{_TOKENS}|[{{}}]")
_BYTES_PREFIX = re.compile(r"(?<![\w.#])[bc]")
_IN_BYTES = re.compile(r'\\.|"', re.DOTALL)
_IN_STRING = re.compile(r'\\.|\$\$|\$\{|"', re.DOTALL)
_IN_BLOCK_STRING = re.compile(r'\\.|\$\$|\$\{|"{3}', re.DOTALL)
# The glyph-name map that the pin grammar reads, and the package's source that holds its text: a Blood program embeds no file, so the text is there by hand.
GLYPH_NAMES = Path("postscript_glyph_names.yaml")
GLYPH_NAMES_HOME = "sweep-blood"
GLYPH_NAMES_SOURCE = WORKSPACE / GLYPH_NAMES_HOME / "glyph_names.blood"


class BloodError(RuntimeError):
    """A Blood program cannot be built here: the compiler is missing or of another version, the packages the lock pins or the HarfBuzz source are not at hand, or the glyph-name map the package holds is not the repository's. The message is one line."""


@dataclass(frozen=True)
class Program:
    """One program: its entry, the packages it is compiled from, by directory under engine/, and whether HarfBuzz is compiled into it."""

    entry: str
    packages: tuple[str, ...]
    harfbuzz: bool = False


PROGRAMS = {
    "ams-spec": Program("ams_spec.main", ("spec-blood", "kernel-blood")),
    "ams-kernel": Program("ams_kernel.main", ("kernel-blood",)),
    "ams-sweep": Program("ams_sweep.main", ("sweep-blood", "kernel-blood"), harfbuzz=True),
    "ams-build": Program(
        "ams_build.main", ("build-blood", "kernel-blood", "spec-blood", "sweep-blood"), harfbuzz=True
    ),
}
PACKAGES = tuple(sorted({package for program in PROGRAMS.values() for package in program.packages}))


def binary(name: str, crate_binary: Path) -> Path:
    """Where the program `name` stands: its crate's `crate_binary`, or under Blood its place in `TARGET`."""
    return REPO_ROOT / TARGET / name if programs.blood() else crate_binary


def relink_lock(name: str, crate_lock: Path) -> Path:
    """The relink lock of the program `name`: its crate's `crate_lock`, or under Blood its own in `TARGET`."""
    return REPO_ROOT / TARGET / f".{name}-relink.lock" if programs.blood() else crate_lock


def _package_sources(home: Path) -> list[Path]:
    """Every Blood source and manifest under the package directory `home` that a build of a program compiles, sorted. The directories left out are the compiler's stores and the HarfBuzz source, which the pin names (`_harfbuzz_line`). The compiler reads a Blood source that stands beside the HarfBuzz one, so it counts."""
    vendored = home.parents[1] / blood_harfbuzz.PACKAGE_HOME / "src"
    found: list[Path] = []
    for directory, below, files in os.walk(home):
        below[:] = [name for name in below if not name.startswith(".") and Path(directory) / name != vendored]
        found += [
            Path(directory) / name
            for name in files
            if name.endswith(".blood") and not name.endswith(TEST_SUFFIX)
        ]
    return sorted(found)


def _sources_of(root: Path, packages: Iterable[str]) -> list[Path]:
    return [root / name for name in WORKSPACE_FILES] + [
        path for package in packages for path in _package_sources(root / WORKSPACE / package)
    ]


def _harfbuzz_line(root: Path) -> str:
    """The line that names the HarfBuzz source the programs compile, by the pin in `uv.lock`."""
    label = blood_harfbuzz.PACKAGE_HOME.as_posix()
    try:
        pin = harfbuzz_source.locked_pin(root / "uv.lock")
    except harfbuzz_source.HarfBuzzSourceError:
        return f"{label}\tunpinned"
    return f"{label}\t{pin.version} {pin.sha256}"


def source_paths(root: Path, name: str) -> list[Path]:
    """The files under `root` that the program `name` is built from: the workspace's manifest and lock, which pins the compiler, its packages' manifests and sources, tests aside, and the glyph-name map where a package holds its text (`_check_glyph_names`)."""
    packages = PROGRAMS[name].packages
    return _sources_of(root, packages) + ([root / GLYPH_NAMES] if GLYPH_NAMES_HOME in packages else [])


def _string_end(text: str, at: int, tokens: re.Pattern[str]) -> int | None:
    """Where the string whose content begins at `at` ends, past its closing quotes, or None when it does not. `tokens` finds what its form gives a meaning: an escape, a dollar written `$$`, a hole, the closing quotes."""
    while found := tokens.search(text, at):
        if found[0] == "${":
            end = _hole_end(text, found.end())
            if end is None:
                return None
            at = end
        elif found[0].startswith('"'):
            return found.end()
        else:
            at = found.end()
    return None


def _hole_end(text: str, at: int) -> int | None:
    """Where the `${...}` whose expression begins at `at` ends, past its brace, or None when it does not, or holds a comment, which Blood refuses there."""
    depth = 0
    while found := _IN_HOLE.search(text, at):
        if found[0] == "{":
            depth += 1
            at = found.end()
        elif found[0] == "}":
            if depth == 0:
                return found.end()
            depth -= 1
            at = found.end()
        elif found[0].startswith("//") or (end := _literal_end(text, found)) is None:
            return None
        else:
            at = end
    return None


def _literal_end(text: str, opened: re.Match[str]) -> int | None:
    """Where the string or character literal that `opened` begins ends, or None for one this does not read: one without an end, or a string behind a name, whose interpolator says what its text means."""
    if opened[0].startswith("'"):
        return opened.end() if len(opened[0]) > 1 else None
    if opened["hashes"] is not None:
        closing = f'"{opened["hashes"]}'
        end = text.find(closing, opened.end())
        return None if end < 0 else end + len(closing)
    before = opened.start() - 1
    if before >= 0 and (text[before].isalnum() or text[before] in "_.#"):
        if len(opened[0]) > 1 or not _BYTES_PREFIX.match(text, before):
            return None
        return _string_end(text, opened.end(), _IN_BYTES)
    return _string_end(text, opened.end(), _IN_STRING if len(opened[0]) == 1 else _IN_BLOCK_STRING)


def _without_comments(text: str) -> str | None:
    """A Blood source without its whole-line `//` and `///` comments, or None for one this does not read with confidence. A trailing comment stays with its line. Every form of a Blood string runs over line ends, so the source is read from its start, literal by literal, and a line inside a string stays whatever it begins with. A carriage return ends a line in Blood too, and the compiler skips a first line that starts with `#!`, so a source with either is not read. This assumes that no derive the packages name takes the text of a `///` comment, as `cli.Command` does for a program's help. Turning a `//` into a `///` where a doc comment may not stand stops a source compiling without moving the keys."""
    if "\r" in text or text.startswith("#!"):
        return None
    kept: list[str] = []
    start = at = 0
    while found := _IN_CODE.search(text, at):
        if not found[0].startswith("//"):
            end = _literal_end(text, found)
            if end is None:
                return None
            at = end
            continue
        at = min(found.end() + 1, len(text))
        line = text.rfind("\n", 0, found.start()) + 1
        if not text[line : found.start()].strip(" \t"):
            kept.append(text[start:line])
            start = at
    return "".join((*kept, text[start:]))


_CODE_DIGESTS: dict[str, str] = {}


def _code_digest(path: Path) -> str:
    """The digest of the file at `path` as the keys read it: a Blood source without its whole-line comments (`_without_comments`), and any other file, a manifest among them, by its bytes, as is a source that is not read with confidence. Kept for the process by the digest of the bytes, as `fingerprint.code_file_digest` keeps its own."""
    if path.suffix != ".blood" or path.name in MANIFEST_NAMES:
        return crate_build._file_digest(path)
    try:
        raw = path.read_bytes()
    except OSError:
        return "-"
    whole = hashlib.sha256(raw).hexdigest()
    digest = _CODE_DIGESTS.get(whole)
    if digest is None:
        try:
            code = _without_comments(raw.decode())
        except UnicodeDecodeError:
            code = None
        digest = whole if code is None else hashlib.sha256(code.encode()).hexdigest()
        _CODE_DIGESTS[whole] = digest
    return digest


def _code_lines(root: Path, paths: Iterable[Path]) -> list[str]:
    """The `label\\tdigest` line of each of `paths`, each digest from `_code_digest`."""
    return [f"{path.relative_to(root).as_posix()}\t{_code_digest(path)}" for path in paths]


def _extra_lines(root: Path, name: str) -> tuple[str, ...]:
    return (_harfbuzz_line(root),) if PROGRAMS[name].harfbuzz else ()


def _arguments(name: str, output: str) -> list[str]:
    """What the compiler is given to build the program `name` at `output`."""
    return ["build", PROGRAMS[name].entry, "-o", output]


def sources_digest(root: Path, name: str) -> str:
    """The digest of what the program `name` is built from: `source_paths`, the HarfBuzz pin where it compiles HarfBuzz, and the compiler's arguments."""
    arguments = f"arguments\t{' '.join(_arguments(name, name))}"
    return crate_build.digest(root, source_paths(root, name), extra=(*_extra_lines(root, name), arguments))


def code_digest(root: Path, name: str) -> str:
    """`sources_digest` without what `key_lines` leaves out, the sources' whole-line comments and the compiler's arguments: what `crate_build.same_code` compares."""
    lines = _code_lines(root, source_paths(root, name))
    return crate_build.digest(root, (), extra=(*lines, *_extra_lines(root, name)))


def key_lines(root: Path, *names: str) -> list[str]:
    """The `label\\tdigest` lines that every key, stamp and green record over the programs' code carries while the Blood programs run, beside the lines it always has; none while the Rust programs run, so such a key is then the one it would be without this module. They name the language with the compiler version the workspace's lock pins, the workspace's own files, each source of the packages the programs `names` are built from, without its whole-line comments as the keys read a crate's sources (`_code_lines`), and the HarfBuzz pin. Without `names` they cover every program, which most keys take: that costs a run after an edit to a program the key does not cover, and leaves no list to go stale."""
    if not programs.blood():
        return []
    root = Path(root)
    packages = sorted({package for name in names for package in PROGRAMS[name].packages}) or PACKAGES
    return [
        f"{programs.ENV}\t{language_version(root)}",
        *_code_lines(root, _sources_of(root, packages)),
        _harfbuzz_line(root),
    ]


def labels(files: Iterable[str]) -> frozenset[str]:
    """Which labels of a green record's `files` a test that ran a program depends on beyond the crate's: every label of `key_lines` when the record was written under Blood, and none when it was not."""
    files = frozenset(files)
    if programs.ENV not in files:
        return frozenset()
    homes = tuple(f"{(WORKSPACE / package).as_posix()}/" for package in PACKAGES)
    named = {programs.ENV, *(name.as_posix() for name in WORKSPACE_FILES)}
    return frozenset(label for label in files if label in named or label.startswith(homes))


def language_version(root: Path) -> str:
    """The language and the compiler version `root`'s lock pins, as the keys name them."""
    try:
        return f"{programs.BLOOD} {pinned_version(root)}"
    except BloodError:
        return f"{programs.BLOOD} unpinned"


def pinned_version(root: Path) -> str:
    """The Blood version `engine/package.lock` pins: the release its packages from Blood's own repository are locked to, which is the release of the compiler that wrote the lock."""
    path = root / LOCK_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BloodError(f"{path} does not read: {error}") from None
    return locked_version(text, str(path))


def locked_version(text: str, name: str) -> str:
    """The Blood version the lock whose text is `text` pins (`pinned_version`); `name` is what an error calls the lock."""
    versions = {
        ref
        for url, ref in re.findall(r'url: "([^"]*)"[^}]*?ref: "refs/tags/v([^"]+)"', text)
        if url.endswith("/blood.git")
    }
    if len(versions) != 1:
        raise BloodError(f"{name} pins no one Blood release")
    return versions.pop()


def _otherwise() -> str:
    """The clause this module's errors end with, which says how to go on without Blood."""
    return f"or {programs.asking_for(programs.RUST)} to run the Rust programs"


def build_environment(environ: Mapping[str, str], pinned: str | None = None) -> dict[str, str]:
    """The environment a compile runs in: `environ` with the workers capped at `BUILD_WORKERS` unless it states a number, without another project's store, with the download of a compiler switched off, and with `pinned`, when it is given, as the version that runs unless `environ` names one, so another project's default toolchain does not stop the build."""
    environment = {key: value for key, value in environ.items() if key != "BLOOD_DB"}
    for name in WORKER_VARIABLES:
        environment.setdefault(name, str(BUILD_WORKERS))
    environment["BLOOD_TOOLCHAIN_AUTO"] = "0"
    if pinned is not None:
        environment.setdefault(TOOLCHAIN_ENV, pinned)
    return environment


def find_compiler(root: Path, environ: Mapping[str, str] | None = None) -> str:
    """The `blood` command to build with, checked to be of the version `root`'s lock pins. Raises `BloodError` when there is none, or it is another. A `blood` that has the pinned version installed beside its default one runs the pinned one (`build_environment`)."""
    environ = os.environ if environ is None else environ
    pinned = pinned_version(root)
    command = shutil.which("blood", path=environ.get("PATH", ""))
    if command is None and (home := environ.get("HOME")):
        command = shutil.which(str(Path(home) / INSTALLED))
    if command is None:
        raise BloodError(
            f"no blood on PATH or at ~/{INSTALLED}: install Blood {pinned} ({INSTALL_PAGE}), {_otherwise()}"
        )
    try:
        ran = subprocess.run(
            [command, "--version"],
            cwd=root / WORKSPACE,
            env=build_environment(environ, pinned),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BloodError(f"{command} does not say its version: {error}") from None
    found = re.match(r"blood (\d\S*)", ran.stdout)
    if found is not None and found[1] == pinned:
        return command
    remedy = f"run `{command} toolchain install {pinned}`"
    if (stated := environ.get(TOOLCHAIN_ENV, pinned)) != pinned:
        remedy = f"unset {TOOLCHAIN_ENV}, which names {stated}"
    if found is None:
        said = " ".join(f"{ran.stdout} {ran.stderr}".split()) or f"nothing, and exits {ran.returncode}"
        raise BloodError(
            f"{command} does not run as Blood {pinned}, which {LOCK_FILE} pins (it says: {said}): {remedy}, {_otherwise()}"
        )
    raise BloodError(
        f"{command} is Blood {found[1]}, and {LOCK_FILE} pins {pinned}: {remedy}, {_otherwise()}"
    )


def _ensure_packages(command: str, root: Path) -> None:
    """Have `command` download the packages `root`'s lock pins when this machine does not hold them, with one line on stderr that says so, and raise `BloodError` when it cannot. `blood pkg fetch --offline` answers whether it holds them, by the lock's hash, in a few milliseconds and without the network. The caller holds the store lock."""

    def fetch(*flags: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [command, "pkg", "fetch", *flags],
            cwd=root / WORKSPACE,
            env=build_environment(os.environ, pinned_version(root)),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=FETCH_TIMEOUT,
        )

    try:
        if fetch("--offline").returncode == 0:
            return
        print(f"downloading the Blood packages that {LOCK_FILE} pins", file=sys.stderr, flush=True)
        fetched = fetch()
        failure = None if fetched.returncode == 0 else " ".join(fetched.stdout.split()) or "it says nothing"
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = str(error)
    if failure is not None:
        raise BloodError(
            f"this machine lacks the packages that {LOCK_FILE} pins, and `{command} pkg fetch` did not get them ({failure}): try again with a network connection, {_otherwise()}"
        )


def _check_glyph_names(root: Path) -> None:
    """Raise `BloodError` unless the package holds the text of the repository's glyph-name map, which the Rust crate embeds from the file itself."""
    try:
        held = (root / GLYPH_NAMES_SOURCE).read_text(encoding="utf-8")
        text = (root / GLYPH_NAMES).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BloodError(f"the glyph-name map does not read: {error}") from None
    if f'r#"{text}"#' not in held:
        raise BloodError(
            f"{GLYPH_NAMES_SOURCE} does not hold the text of {GLYPH_NAMES}: copy the file's text into its GLYPH_NAMES_YAML, {_otherwise()}"
        )


@contextlib.contextmanager
def store_lock(root: Path) -> Iterator[None]:
    """Hold the lock of `root`'s workspace store: one compile at a time, and none while the HarfBuzz tree is put in place."""
    path = root / TARGET / STORE_LOCK_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def build(
    *,
    manifest: Path,
    binary: Path,
    record: Path,
    package: str,
    linked: Mapping[str, Path],
    sources: Callable[[], str],
    paths: Callable[[], Iterable[Path]],
    first_run: Callable[[], None],
    capture: bool,
    timeout: float,
    code: Callable[[], str] | None = None,
) -> subprocess.CompletedProcess:
    """Build the program `package` as `crate_build.build` builds its crate, taking the same arguments, of which the crate's `manifest` and `linked` name nothing here, and return the compiler's result, the failed one when it fails, with all it wrote on `stderr`. The caller holds the program's relink lock exclusively.

    A binary its record vouches for is left alone, and no compiler starts. Otherwise the compiler writes the new one beside its place, under a name with this process's id, and it is renamed there, so a failed or stopped build leaves none half-written, and a compiler that outlives a killed build writes nothing a later one takes; what such a compiler left is deleted. The record, removed before the compile, is written after the binary's first run. A compile the sources moved under is made again. Raises `BloodError` where the program cannot be built here, `crate_build.SourcesMovedError` after `crate_build.ATTEMPTS` compiles and `crate_build.NoBinaryError` when the compiler left no binary.
    """
    del manifest, linked
    program = PROGRAMS[package]
    for _attempt in range(crate_build.ATTEMPTS):
        held = crate_build._signature(paths())
        built_from = sources()
        if crate_build.current(binary, record, built_from):
            return subprocess.CompletedProcess([], 0, b"", b"")
        built_code = None if code is None else code()
        command = find_compiler(REPO_ROOT)
        if GLYPH_NAMES_HOME in program.packages:
            _check_glyph_names(REPO_ROOT)
        binary.parent.mkdir(parents=True, exist_ok=True)
        record.unlink(missing_ok=True)
        for left in binary.parent.glob(f".{binary.name}.*new"):
            left.unlink(missing_ok=True)
        staged = binary.with_name(f".{binary.name}.{os.getpid()}.new")
        arguments = [command, *_arguments(package, str(staged))]
        with store_lock(REPO_ROOT):
            _ensure_packages(command, REPO_ROOT)
            if program.harfbuzz:
                try:
                    blood_harfbuzz.ensure_package_source(REPO_ROOT)
                except (harfbuzz_source.HarfBuzzSourceError, OSError) as error:
                    raise BloodError(f"its HarfBuzz source is not available: {error}") from None
            finished = subprocess.run(
                arguments,
                cwd=REPO_ROOT / WORKSPACE,
                env=build_environment(os.environ, pinned_version(REPO_ROOT)),
                stdout=subprocess.PIPE if capture else None,
                stderr=subprocess.STDOUT if capture else None,
                timeout=timeout,
            )
        if finished.returncode != 0:
            return subprocess.CompletedProcess(arguments, finished.returncode, b"", finished.stdout or b"")
        if not staged.is_file():
            raise crate_build.NoBinaryError(f"blood left no binary at {staged}")
        if crate_build._signature(paths()) != held:
            continue
        staged.replace(binary)
        first_run()
        record.write_text(crate_build.record_text(binary, built_from, built_code), encoding="utf-8")
        return subprocess.CompletedProcess(arguments, 0, b"", b"")
    raise crate_build.SourcesMovedError(
        f"the sources of {package} changed during each of {crate_build.ATTEMPTS} builds"
    )


def builder(of_blood: bool) -> Callable[..., subprocess.CompletedProcess]:
    """What builds a Blood program, `build`, or a Rust one, `crate_build.build`."""
    return build if of_blood else crate_build.build
