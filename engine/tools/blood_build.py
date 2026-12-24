"""Build the Blood programs, which the tools run in the Rust programs' place while `AMS_PROGRAMS=blood` is set (`engine/tools/programs.py`), and say what they are built from.

The four modules that build and spawn a program (`engine/pipeline/spec_exec.py`, `engine/pipeline/kernel_exec.py`, `engine/pipeline/build_exec.py`, `engine/tools/sweep_binary.py`) take its binary, its relink lock, its sources and its build from here under that setting, and from their crate otherwise. The binaries, their locks and the records beside them stand in `TARGET`, which git ignores, apart from the packages, whose directories hold sources.

`build` leaves the record beside the binary that `crate_build` specifies, and while it matches compiles nothing and starts no compiler. A compile needs the Blood version that `engine/package.lock` pins (`pinned_version`), on the PATH or in `~/.blood/bin`; it never downloads a compiler. The two programs that shape text compile HarfBuzz too, whose source it puts in place first (`blood_harfbuzz.ensure_package_source`).

The module imports only the standard library and leaves of `engine/tools`, so the root conftest can import the modules that use it.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
import subprocess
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
WORKER_VARIABLES = ("BLOOD_JOBS", "BLOOD_THREADS")
# Where Blood's installer puts the command under the home directory, for a process whose PATH lacks it.
INSTALLED = Path(".blood") / "bin" / "blood"
# What names a file that Blood compiles for `blood test` alone.
TEST_SUFFIX = "_tests.blood"
# The glyph-name map that the pin grammar reads, and the package's source that holds its text: a Blood program embeds no file, so the text is there by hand.
GLYPH_NAMES = Path("postscript_glyph_names.yaml")
GLYPH_NAMES_HOME = "sweep-blood"
GLYPH_NAMES_SOURCE = WORKSPACE / GLYPH_NAMES_HOME / "glyph_names.blood"


class BloodError(RuntimeError):
    """A Blood program cannot be built here: the compiler is missing or of another version, the HarfBuzz source is not at hand, or the glyph-name map the package holds is not the repository's. The message is one line."""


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
    """Every Blood source and manifest under the package directory `home` that a build of a program compiles, sorted. The directories left out are the compiler's stores and the HarfBuzz tree, which the pin names."""
    skipped = blood_harfbuzz.PACKAGE_HOME.name
    found: list[Path] = []
    for directory, below, files in os.walk(home):
        below[:] = [name for name in below if name != skipped and not name.startswith(".")]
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


def sources_digest(root: Path, name: str) -> str:
    """The digest of what the program `name` is built from: `source_paths`, and the HarfBuzz pin where it compiles HarfBuzz."""
    extra = (_harfbuzz_line(root),) if PROGRAMS[name].harfbuzz else ()
    return crate_build.digest(root, source_paths(root, name), extra=extra)


def key_lines(root: Path, *names: str) -> list[str]:
    """The `label\\tdigest` lines that every key, stamp and green record over the programs' code carries while the Blood programs run, beside the lines it always has; none while the Rust programs run, so such a key is then the one it would be without this module. They name the language with the compiler version the workspace's lock pins, the workspace's own files, each source of the packages the programs `names` are built from by its raw bytes, and the HarfBuzz pin. Without `names` they cover every program, which most keys take: that costs a run after an edit to a program the key does not cover, and leaves no list to go stale."""
    if not programs.blood():
        return []
    root = Path(root)
    packages = sorted({package for name in names for package in PROGRAMS[name].packages}) or PACKAGES
    return [
        f"{programs.ENV}\t{language_version(root)}",
        *(
            f"{path.relative_to(root).as_posix()}\t{crate_build._file_digest(path)}"
            for path in _sources_of(root, packages)
        ),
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
    versions = {
        ref
        for url, ref in re.findall(r'url: "([^"]*)"[^}]*?ref: "refs/tags/v([^"]+)"', text)
        if url.endswith("/blood.git")
    }
    if len(versions) != 1:
        raise BloodError(f"{path} pins no one Blood release")
    return versions.pop()


def build_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a compile runs in: `environ` with the workers capped at `BUILD_WORKERS` unless it states a number, without another project's store, and with the download of a compiler switched off."""
    environment = {key: value for key, value in environ.items() if key != "BLOOD_DB"}
    for name in WORKER_VARIABLES:
        environment.setdefault(name, str(BUILD_WORKERS))
    environment["BLOOD_TOOLCHAIN_AUTO"] = "0"
    return environment


def find_compiler(root: Path, environ: Mapping[str, str] | None = None) -> str:
    """The `blood` command to build with, checked to be of the version `root`'s lock pins. Raises `BloodError` when there is none, or it is another."""
    environ = os.environ if environ is None else environ
    pinned = pinned_version(root)
    otherwise = f"or unset {programs.ENV} to run the Rust programs"
    command = shutil.which("blood", path=environ.get("PATH", ""))
    if command is None and (home := environ.get("HOME")):
        command = shutil.which(str(Path(home) / INSTALLED))
    if command is None:
        raise BloodError(f"no blood on PATH or at ~/{INSTALLED}: install Blood {pinned}, {otherwise}")
    try:
        answered = subprocess.run(
            [command, "--version"],
            cwd=root / WORKSPACE,
            env=build_environment(environ),
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.TimeoutExpired) as error:
        raise BloodError(f"{command} does not say its version: {error}") from None
    found = re.match(r"blood (\d\S*)", answered)
    if found is None:
        raise BloodError(f"{command} does not say its version, and {LOCK_FILE} pins Blood {pinned}")
    if found[1] != pinned:
        raise BloodError(
            f"{command} is Blood {found[1]}, and {LOCK_FILE} pins {pinned}: make {pinned} the default toolchain, {otherwise}"
        )
    return command


def _check_glyph_names(root: Path) -> None:
    """Raise `BloodError` unless the package holds the text of the repository's glyph-name map, which the Rust crate embeds from the file itself."""
    try:
        held = (root / GLYPH_NAMES_SOURCE).read_text(encoding="utf-8")
        text = (root / GLYPH_NAMES).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BloodError(f"the glyph-name map does not read: {error}") from None
    if f'r#"{text}"#' not in held:
        raise BloodError(
            f"{GLYPH_NAMES_SOURCE} does not hold the text of {GLYPH_NAMES}: copy the file's text into its GLYPH_NAMES_YAML, or unset {programs.ENV} to run the Rust programs"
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
        arguments = [command, "build", program.entry, "-o", str(staged)]
        with store_lock(REPO_ROOT):
            if program.harfbuzz:
                try:
                    blood_harfbuzz.ensure_package_source(REPO_ROOT)
                except (harfbuzz_source.HarfBuzzSourceError, OSError) as error:
                    raise BloodError(f"its HarfBuzz source is not available: {error}") from None
            finished = subprocess.run(
                arguments,
                cwd=REPO_ROOT / WORKSPACE,
                env=build_environment(os.environ),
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
