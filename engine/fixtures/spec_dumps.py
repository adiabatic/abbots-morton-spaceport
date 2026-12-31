"""Read a spec dump back into the `ResolvedSpec` it was written from (`kernel_io.write_spec`), for the tests that hold the dump to the spec, and for those whose build left one. What loads a checkout's runes is `spec_load`."""

from __future__ import annotations

import json
from pathlib import Path

from engine.pipeline import kernel_io
from engine.pipeline.model import ResolvedSpec


def spec_of(text: str) -> ResolvedSpec:
    """Parses a `kernel_io.spec_json` dump back into the dataclass tree, with the container types `model.py` declares: tuples, frozensets, and dicts in the dump's key order. Raises ValueError when the format marker is missing or wrong, or when a record's fields are not exactly its dataclass's fields, so a dump from an older `model.py` fails instead of loading partially."""
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError(f"not an {kernel_io.SPEC_FORMAT} dump: the text is not a JSON object")
    if payload.get("format") != kernel_io.SPEC_FORMAT:
        raise ValueError(f"not an {kernel_io.SPEC_FORMAT} dump: format marker is {payload.get('format')!r}")
    return kernel_io._decode(ResolvedSpec, {key: item for key, item in payload.items() if key != "format"})


def read_spec(path: Path) -> ResolvedSpec:
    """The inverse of `kernel_io.write_spec`. Raises OSError when the file is absent and ValueError when its contents are not a dump this build understands."""
    return spec_of(path.read_text())
