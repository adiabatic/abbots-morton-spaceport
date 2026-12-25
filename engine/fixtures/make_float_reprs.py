"""Write `engine/sweep-blood/fixtures/py-float-repr.txt`: one float a line as its IEEE 754 bits in hexadecimal and CPython's `repr` of it, which the sweep binary's `py_float` (`engine/sweep-blood/pyform.blood`) is held to: floats of random bits, floats exactly halfway between the two shortest candidates of their length, where CPython takes the even one, and the edges of the switch to exponent form.

Run it from the repository root with `uv run python -m engine.fixtures.make_float_reprs`; `engine/test_fixture_writers.py` holds the file to it.
"""

from __future__ import annotations

import math
import random
import struct
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "sweep-blood" / "fixtures" / "py-float-repr.txt"


def floats() -> list[float]:
    """The floats the file holds, as the module docstring says, from a fixed seed."""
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
