"""Fetch the HarfBuzz source the programs that shape text are compiled against: the `harfbuzz/src` tree inside the uharfbuzz sdist that `uv.lock` pins. `uv.lock` is the one authority on the HarfBuzz version, for the Python `Shaper` through the uharfbuzz wheel and for the programs through this tree, so a uharfbuzz bump moves both.

`ensure_source` downloads the sdist from the URL the lock names, refuses it unless its SHA-256 is the lock's, and unpacks the tree to `engine/harfbuzz/uharfbuzz-<version>/src`, beside a `sdist.sha256` stamp that holds the hash. The stamp is written last, so a tree with the lock's hash in its stamp is whole, and a call that finds one does nothing and reaches no network. The Blood packages compile a copy of it inside `engine/sweep-blood` (`engine/tools/blood_harfbuzz.py`).

The Rust sweep crate's build script (`engine/sweep-rs/build.rs`) reads the same version and hash from the lock, compiles the tree it finds under the crate's own `target/`, and fails with this module's command when the tree is missing or stamped with another hash. `ensure_crate_source` puts a copy there, for a build of the crate alone.

`seed_source` copies a stamped tree from one checkout to another that pins the same sdist, so a tree the review snapshot's remake exports (`engine/review/accept.py`), at whatever commit, builds its programs without the network.

The module imports only the standard library.

Run as: uv run python -m engine.tools.harfbuzz_source, which prints the tree's path and, in a checkout that has the crate, puts the crate's copy in place too.
"""

from __future__ import annotations

import contextlib
import hashlib
import shutil
import tarfile
import tempfile
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
# A cache of a download the lock pins by hash, so deleting it costs one fetch. Git, the engine suite's collection and the contracts lane's closures leave it alone.
STORE = Path("engine") / "harfbuzz"
CRATE = Path("engine") / "sweep-rs"
# Where the crate's build script reads the tree. The code of older commits keeps its download there, so `ensure_source` takes a tree it finds there and `seed_source` puts one there.
CRATE_STORE = CRATE / "target" / "harfbuzz"
PACKAGE = "uharfbuzz"
STAMP_NAME = "sdist.sha256"
# The file the build script compiles: HarfBuzz's own single-file build of the shaping library.
AMALGAMATION = "harfbuzz.cc"
FETCH_TIMEOUT = 120


class HarfBuzzSourceError(RuntimeError):
    """The pinned HarfBuzz source could not be read from the lock, fetched, verified, or unpacked."""


@dataclass(frozen=True)
class SdistPin:
    """The uharfbuzz sdist `uv.lock` pins: its version, its URL, and its SHA-256 in hexadecimal."""

    version: str
    url: str
    sha256: str


def locked_pin(lock_path: Path) -> SdistPin:
    """Return the uharfbuzz sdist `lock_path` pins. Raises `HarfBuzzSourceError` when the lock has no uharfbuzz package or the package names no sdist with a SHA-256 hash."""
    try:
        lock = tomllib.loads(lock_path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise HarfBuzzSourceError(f"{lock_path} does not read: {error}") from None
    for package in lock.get("package", []):
        if package.get("name") != PACKAGE:
            continue
        sdist = package.get("sdist") or {}
        url, digest, version = sdist.get("url"), sdist.get("hash", ""), package.get("version")
        if not url or not version or not digest.startswith("sha256:"):
            raise HarfBuzzSourceError(f"{lock_path} pins {PACKAGE} without an sdist URL and SHA-256 hash")
        return SdistPin(version=version, url=url, sha256=digest.removeprefix("sha256:"))
    raise HarfBuzzSourceError(f"{lock_path} pins no {PACKAGE} package")


def source_dir(root: Path, pin: SdistPin, store: Path = STORE) -> Path:
    """The directory `pin`'s HarfBuzz tree stands in under `root`'s `store`. The crate's build script computes the path in `CRATE_STORE` from the lock."""
    return root / store / f"{PACKAGE}-{pin.version}" / "src"


def _stamped(target: Path, pin: SdistPin) -> bool:
    try:
        stamp = (target.parent / STAMP_NAME).read_text().strip()
    except OSError:
        return False
    return stamp == pin.sha256 and (target / AMALGAMATION).is_file()


def _fetch(pin: SdistPin, destination: Path) -> None:
    """Download `pin`'s sdist to `destination` and check its hash, deleting nothing on failure: the caller's temporary directory holds the file."""
    digest = hashlib.sha256()
    try:
        with (
            urllib.request.urlopen(pin.url, timeout=FETCH_TIMEOUT) as response,
            destination.open("wb") as out,
        ):
            while chunk := response.read(1 << 16):
                digest.update(chunk)
                out.write(chunk)
    except OSError as error:
        raise HarfBuzzSourceError(
            f"could not fetch {pin.url} ({error}) — the sweep binary is compiled against the HarfBuzz source in that sdist, so its first build after a {PACKAGE} bump needs the network"
        ) from None
    if digest.hexdigest() != pin.sha256:
        raise HarfBuzzSourceError(
            f"{pin.url} has SHA-256 {digest.hexdigest()}, not the {pin.sha256} that uv.lock pins"
        )


def _unpack(archive: Path, pin: SdistPin, target: Path) -> None:
    """Write the regular files under the sdist's `harfbuzz/src` to `target`, keeping their paths below it. A member whose path leaves the tree is refused, and a link is skipped, so nothing is written outside `target`."""
    prefix = PurePosixPath(f"{PACKAGE}-{pin.version}") / "harfbuzz" / "src"
    written = 0
    with tarfile.open(archive, "r:gz") as sdist:
        for member in sdist:
            path = PurePosixPath(member.name)
            if not member.isfile() or not path.is_relative_to(prefix):
                continue
            relative = path.relative_to(prefix)
            if ".." in relative.parts:
                raise HarfBuzzSourceError(f"{archive.name} holds a path that leaves its tree: {member.name}")
            source = sdist.extractfile(member)
            assert source is not None, member.name
            destination = target.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source, destination.open("wb") as out:
                shutil.copyfileobj(source, out)
            written += 1
    if not (target / AMALGAMATION).is_file():
        raise HarfBuzzSourceError(
            f"{archive.name} unpacked {written} files under {prefix} and no {AMALGAMATION} among them"
        )


def _copy(source: Path, target: Path, pin: SdistPin) -> None:
    """Copy the stamped tree `source` to `target` and stamp it. The copy is made in a temporary directory beside its home and renamed into place, and the stamp is written after the rename, as `ensure_source` does. A copy that fails, on a full disk among others (`OSError`, `shutil.Error` among them), raises `HarfBuzzSourceError` and leaves no stamped tree: the temporary directory goes with its context, and a stamp written in part is removed."""
    home = target.parent
    try:
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home.parent, prefix=f".{home.name}.") as scratch:
            staged = Path(scratch) / "tree"
            shutil.copytree(source, staged / "src", symlinks=False)
            if home.exists():
                shutil.rmtree(home)
            staged.rename(home)
        (home / STAMP_NAME).write_text(pin.sha256 + "\n")
    except OSError as error:
        with contextlib.suppress(OSError):
            (home / STAMP_NAME).unlink(missing_ok=True)
        raise HarfBuzzSourceError(
            f"could not copy {source} to {home} ({error}); make room there and run it again"
        ) from None


def ensure_source(root: Path = ROOT) -> Path:
    """Return the HarfBuzz source tree for the uharfbuzz that `root`'s `uv.lock` pins, unless a tree stamped with the lock's hash is already in `STORE` first copying one from `CRATE_STORE`, or, with none there either, fetching and unpacking it. The tree is built in a temporary directory beside its home and renamed into place, and the stamp is written after the rename, so a call that is interrupted leaves no stamped tree and the next call starts over."""
    pin = locked_pin(root / "uv.lock")
    target = source_dir(root, pin)
    if _stamped(target, pin):
        return target
    held = source_dir(root, pin, CRATE_STORE)
    if _stamped(held, pin):
        _copy(held, target, pin)
        return target
    home = target.parent
    home.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home.parent, prefix=f".{home.name}.") as scratch:
        archive = Path(scratch) / "sdist.tar.gz"
        _fetch(pin, archive)
        staged = Path(scratch) / "tree"
        _unpack(archive, pin, staged / "src")
        if home.exists():
            shutil.rmtree(home)
        staged.rename(home)
    (home / STAMP_NAME).write_text(pin.sha256 + "\n")
    return target


def ensure_crate_source(root: Path = ROOT) -> Path:
    """Return the tree in `CRATE_STORE`, where the sweep crate's build script compiles it, copying it there from `STORE` first (`ensure_source`) unless a tree stamped with the lock's hash is already there. Only a build of the crate needs it: `sweep_binary.cargo_build` for the crate, and `main`, the command the build script's error names."""
    pin = locked_pin(root / "uv.lock")
    target = source_dir(root, pin, CRATE_STORE)
    if not _stamped(target, pin):
        _copy(ensure_source(root), target, pin)
    return target


def seed_source(root: Path, from_root: Path = ROOT) -> Path | None:
    """Copy `from_root`'s HarfBuzz tree to `root` when both `uv.lock`s pin the same sdist, fetching `from_root`'s first if it has none (`ensure_source`), and return the tree in `root`'s `STORE`; return None, copying nothing, when the pins differ or `root`'s lock names none, which leaves `root`'s own build to fetch its sdist. The copy goes to `STORE`, and to `CRATE_STORE` too when `root` holds the sweep crate, since the code of a tree exported at an older commit may look for it only there. A place that has a stamped tree keeps it. A copy that fails raises `HarfBuzzSourceError` and leaves no stamped tree (`_copy`)."""
    try:
        pin = locked_pin(root / "uv.lock")
    except HarfBuzzSourceError:
        return None
    stores = [STORE, CRATE_STORE] if (root / CRATE).is_dir() else [STORE]
    missing = [
        target for target in (source_dir(root, pin, store) for store in stores) if not _stamped(target, pin)
    ]
    if missing:
        if locked_pin(from_root / "uv.lock") != pin:
            return None
        source = ensure_source(from_root)
        for target in missing:
            _copy(source, target, pin)
    return source_dir(root, pin)


def main() -> int:
    try:
        print(ensure_source())
        if (ROOT / CRATE).is_dir():
            ensure_crate_source()
    except HarfBuzzSourceError as error:
        raise SystemExit(f"harfbuzz source: {error}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
