"""Put the HarfBuzz source where the Blood sweep package (`engine/sweep-blood`) compiles it from: the `harfbuzz` folder inside the package, which git ignores.

A Blood package names the C sources it compiles in its `package.blood`, and they have to lie inside the package. So the tree that `harfbuzz_source.ensure_source` keeps for the Rust crate, the one `uv.lock` pins, is copied into the package, with the pin's hash in a stamp beside it. A call that finds a tree with the lock's hash copies nothing. The stamp is written last, so a copy that is interrupted is made again.

Run as: uv run python -m engine.tools.blood_harfbuzz, which prints the tree's path. `blood build` in the package needs it once per checkout, and again after a uharfbuzz bump.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from engine.tools import harfbuzz_source

PACKAGE_HOME = Path("engine") / "sweep-blood" / "harfbuzz"


def ensure_package_source(root: Path = harfbuzz_source.ROOT) -> Path:
    """Return the package's HarfBuzz tree under `root`, copying it from the Rust crate's store first unless the tree there is stamped with the hash `root`'s `uv.lock` pins."""
    pin = harfbuzz_source.locked_pin(root / "uv.lock")
    home = root / PACKAGE_HOME
    target = home / "src"
    stamp = home / harfbuzz_source.STAMP_NAME
    if (
        stamp.is_file()
        and stamp.read_text().strip() == pin.sha256
        and (target / harfbuzz_source.AMALGAMATION).is_file()
    ):
        return target
    source = harfbuzz_source.ensure_source(root)
    if home.exists():
        shutil.rmtree(home)
    shutil.copytree(source, target)
    stamp.write_text(pin.sha256 + "\n")
    return target


def main() -> int:
    try:
        print(ensure_package_source())
    except harfbuzz_source.HarfBuzzSourceError as error:
        raise SystemExit(f"harfbuzz source: {error}") from None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
