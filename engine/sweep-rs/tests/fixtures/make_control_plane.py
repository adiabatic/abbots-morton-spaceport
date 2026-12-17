"""Write `control-plane/py-float-repr.txt` beside this file: one float a line as its IEEE 754 bits in hexadecimal and CPython's `repr` of it, which `src/pyform.rs`'s `py_float` is held to: floats of random bits, floats exactly halfway between the two shortest candidates of their length, where CPython takes the even one, and the edges of the switch to exponent form.

The land's cases beside it, `control-plane/land/<case>/`, are the land's specification by example, which `tests/control_plane.rs` holds the binary to: `before/`, the checkout's files the land reads (the store, the served corpus and the one beside it, the orphan documents); `after/`, the files the land leaves there with the clock fixed at `2026-12-17T12:00:00Z`, the report's `locked_s` written 0; `args.json`, the land's arguments, each path relative to the tree; `stdout.txt`, what it prints, the `[t] land-locked` line left out; and `exit.txt`, its exit status. In every file the tree's own path is written `<root>`. A change to what the land writes is a change to these files, made by hand beside the change to `src/land.rs` or `src/verdict_store.rs`.

Run it from the repository root with `uv run python engine/sweep-rs/tests/fixtures/make_control_plane.py`; it rewrites `control-plane/py-float-repr.txt`.
"""

from __future__ import annotations

import math
import random
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "control-plane" / "py-float-repr.txt"


def floats() -> list[float]:
    """The floats `py-float-repr.txt` holds, as the module docstring says, from a fixed seed."""
    rng = random.Random(20261217)
    found: list[float] = []
    while len(found) < 2000:
        value = struct.unpack("<d", rng.getrandbits(64).to_bytes(8, "little"))[0]
        if math.isfinite(value):
            found.append(value)
    for low, fractions in (
        (2**50, (0.25, 0.75)),
        (2**47, (0.125, 0.375, 0.625, 0.875)),
        (2**44, (0.0625, 0.1875, 0.8125)),
    ):
        for _ in range(300):
            found.append(rng.randrange(low, 2 * low) + rng.choice(fractions))
    found += [
        1216170762708389.25,
        0.0001,
        9.999999999999999e-05,
        1e-05,
        1e16,
        9999999999999998.0,
        123456789012345680.0,
    ]
    found += [5e-324, 1.7976931348623157e308, 0.1, 0.5, 2.5, 1.0, 1234.5, 0.012]
    found += [-value for value in found[:50]]
    return found


def main() -> None:
    lines = [f"{struct.unpack('<Q', struct.pack('<d', value))[0]:016x} {value!r}\n" for value in floats()]
    OUT.write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
