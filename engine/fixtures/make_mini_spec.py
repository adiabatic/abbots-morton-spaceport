"""Write `engine/build-blood/fixtures/mini-spec.json`, the pipeline's mini fixture spec's dump (`kernel_io.spec_bytes` of `fixtures.mini_spec`), which tests of the build package and the accept's tests read. `engine/test_review_accept_sweep.py` holds the file to what `data` makes.

Run it from the repository root, after a change to the mini fixture spec, with `uv run python -m engine.fixtures.make_mini_spec`.
"""

from __future__ import annotations

from pathlib import Path

from engine.pipeline import fixtures, kernel_io

OUT = Path(__file__).resolve().parents[1] / "build-blood" / "fixtures" / "mini-spec.json"


def data() -> bytes:
    """What the file holds."""
    return kernel_io.spec_bytes(fixtures.mini_spec())


def main() -> None:
    OUT.write_bytes(data())


if __name__ == "__main__":
    main()
