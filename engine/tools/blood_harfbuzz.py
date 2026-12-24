"""Put the HarfBuzz source where the Blood sweep package (`engine/sweep-blood`) compiles it from: the `harfbuzz` folder inside the package, which git ignores.

A Blood package names the C sources it compiles in its `package.blood`, and they have to lie inside the package. So the tree that `harfbuzz_source.ensure_source` keeps for the Rust crate, the one `uv.lock` pins, is copied into the package, with a stamp beside it that holds the pin's hash and a digest of the tree's file names and sizes. A call that finds the tree its stamp describes copies nothing; any other tree, one with a file missing among them, is copied again. The copy is made whole beside the crate's store and renamed into place, stamp and all.

The caller holds the workspace's store lock (`blood_build.store_lock`), as `blood_build.build` and the command here do, so no compile reads the tree while it is replaced and no two copies run at once.

Run as: uv run python -m engine.tools.blood_harfbuzz, which prints the tree's path. `blood build` in the package needs it once per checkout, and again after a uharfbuzz bump.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path

from engine.tools import harfbuzz_source

PACKAGE_HOME = Path("engine") / "sweep-blood" / "harfbuzz"


def _stamp_text(pin: harfbuzz_source.SdistPin, tree: Path) -> str:
    """The stamp of `tree` as a copy of the source `pin` names: the pin's hash, then the digest of every file's path below the tree and size."""
    files = sorted(
        f"{path.relative_to(tree).as_posix()}\t{path.stat().st_size}\n"
        for path in tree.rglob("*")
        if path.is_file()
    )
    return f"{pin.sha256}\n{hashlib.sha256(''.join(files).encode()).hexdigest()}\n"


def ensure_package_source(root: Path = harfbuzz_source.ROOT) -> Path:
    """Return the package's HarfBuzz tree under `root`, copying it from the Rust crate's store first unless the tree there is whole and of the hash `root`'s `uv.lock` pins. The caller holds the store lock."""
    pin = harfbuzz_source.locked_pin(root / "uv.lock")
    home = root / PACKAGE_HOME
    target = home / "src"
    stamp = home / harfbuzz_source.STAMP_NAME
    if stamp.is_file() and stamp.read_text() == _stamp_text(pin, target):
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
