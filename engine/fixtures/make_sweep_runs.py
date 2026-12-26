"""Write into `sweep-runs/` beside this file the answers of whole runs of the sweep driver, real `sweep-font` units over the `mini` build of `sweep-mini/`, one file a run, named `<mode>-<perturbation>.json`: its summary, the texts each configuration shaped, each configuration's merged result and the targeted mode's counts, as the driver answers them, and the text of the summary file with the font's path written `<font>`. `engine/test_sweep_boundary.py` decodes them and counts their texts.

The modes (`MODES`): `conform`, gate:conform's sweep of every text up to three symbols; `deep`, the deep sweep with ss03 shaping only the texts that name ·Tea, the rune it renames, and every walk releasing its memos every seven windows; and `targeted`, the targeted mode over the build's heads, cut into units of at least 60 texts. `built` is the build as built, and every other perturbation edits its facts (`PERTURBED`) or sweeps another of its fonts (`doubled`, `swapped`), so its units diverge.

Run it from the repository root, after a change to `sweep-mini/` or to what a sweep finds or reports, with `uv run python -m engine.fixtures.make_sweep_runs`, and read every line that moves against the change.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from unittest import mock
from pathlib import Path
from typing import Any

from engine.fixtures import make_sweep_mini
from engine.pipeline import conform, kernel_io
from engine.tools import sweep_run_exec

OUT = Path(__file__).resolve().parent / "sweep-runs"
PIXEL = 50
TEA = "\ue652"
JOBS = 4

Facts = dict[str, Any]


def _misnamed(facts: Facts) -> None:
    """The first `qsTea` cell is minted as `qsTea.misnamed`, a name the font does not hold, so its old glyph is no minted cell's and has no anchor."""
    cells = facts["cells"]
    cell = next(cell for cell in cells if cell[0].split(".")[0] == "qsTea")
    old, cell[1] = cell[1], "qsTea.misnamed"
    if facts["anchors"] is not None and all(other[1] != old for other in cells):
        facts["anchors"][facts["glyphs"].index(old)] = [None, None]


def _shifted(facts: Facts) -> None:
    """Every exit anchor is a pixel to the right."""
    for _entry, leaving in facts["anchors"]:
        if leaving is not None:
            leaving[0] += PIXEL


def _zeroed(facts: Facts) -> None:
    """Every kern value is zero."""
    for value in facts["kern"]["values"]:
        value[2] = 0


def _unled(facts: Facts) -> None:
    """The kern assignment has no leading side."""
    facts["kern"]["leading"] = {}


def _unkerned(facts: Facts) -> None:
    """There is no kern assignment, so no kerned advance is checked."""
    facts["kern"] = None


def _renamed(facts: Facts) -> None:
    """Every cosmetic copy's name is spelled wrong in each cosmetic configuration's renames."""
    for entry in facts["cosmetic"]:
        for pair in entry[1]:
            pair[1] = f"{pair[1]}.wrong"


PERTURBED: dict[str, Callable[[Facts], None]] = {
    "misnamed": _misnamed,
    "shifted": _shifted,
    "zeroed": _zeroed,
    "unled": _unled,
    "unkerned": _unkerned,
    "renamed": _renamed,
}
FONTS = ("doubled", "swapped")
# Each mode's perturbations.
MODES = {
    "conform": ("built", *PERTURBED, *FONTS),
    "deep": ("built", "shifted"),
    "targeted": ("built", "shifted"),
}


def _request(mode: str, perturbation: str, scratch: Path) -> dict:
    """The request for a run, its files unpacked into `scratch`."""
    manifest = json.loads(make_sweep_mini.MANIFEST.read_text())["mini"]

    def unpacked(digest: str, kind: str) -> bytes:
        return make_sweep_mini.unpack(make_sweep_mini.STORE, digest, kind)

    variant = perturbation if perturbation in FONTS else "built"
    font = scratch / "Senior-Regular.otf"
    font.write_bytes(unpacked(manifest["fonts"][variant], "otf"))
    held = json.loads(unpacked(manifest["facts"][variant], "json"))
    if perturbation in PERTURBED:
        PERTURBED[perturbation](held)
    facts = scratch / "facts.json"
    facts.write_text(json.dumps(held) + "\n")
    deep: dict[str, Any] = {"driver": "deep", "memo_windows": 7, "report_seconds": 60.0}
    if mode == "targeted":
        heads = scratch / "heads"
        heads.mkdir()
        for name, digest in manifest["heads"].items():
            (heads / name).write_bytes(unpacked(digest, "bin"))
        how = {**deep, "texts": {"kind": "targeted", "build": str(heads), "unit_texts": 60}}
    elif mode == "deep":
        how = {**deep, "texts": sweep_run_exec.exhaustive_texts(3, {"ss03": (frozenset(TEA),)})}
    else:
        how = {"driver": "conform", "texts": sweep_run_exec.exhaustive_texts(3)}
    spec = kernel_io.spec_of(unpacked(manifest["spec"], "json").decode())
    return sweep_run_exec.request_document(spec, facts, font, scratch / "summary.json", jobs=JOBS, **how)


# The configurations the sweeps cover as `conform` gives them, taken at import, so a caller that narrows them for its own requests leaves the targeted mode's alone.
_EVERY = {
    "swept_configs": conform.swept_configs,
    "combined_configs": conform.combined_configs,
    "combined_triggers": conform.combined_triggers,
}
# The acceptance configurations alone, which the conform and deep modes' goldens cover: the combinations' sweeps are engine/test_combined_sweep.py's.
_ACCEPTANCE = {
    "swept_configs": lambda spec: conform.ACCEPTANCE_CONFIGS,
    "combined_configs": lambda spec: (),
    "combined_triggers": lambda spec: {},
}


@contextmanager
def _swept(mode: str) -> Iterator[None]:
    """Sweep the configurations `mode` covers: every combination of the table's sets in the targeted mode, which the driver requires, and the acceptance configurations otherwise."""
    with mock.patch.multiple(conform, **(_EVERY if mode == "targeted" else _ACCEPTANCE)):
        yield


def answer(mode: str, perturbation: str) -> str:
    """The text of a run's file, from a run of the driver over the configurations its mode covers (`_swept`)."""
    with _swept(mode), tempfile.TemporaryDirectory(prefix="ams-sweep-runs-") as directory:
        request = _request(mode, perturbation, Path(directory))
        found = sweep_run_exec.run(request, say=None)
        placed = f'"font": {json.dumps(request["font"])}'
        summary = Path(request["summary"]).read_text()
        assert placed in summary
    kept = {key: found[key] for key in ("summary", "sequences_by_config", "results", "targeted")}
    kept["summary_file"] = summary.replace(placed, '"font": "<font>"')
    return json.dumps(kept, indent=2) + "\n"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for mode, perturbations in MODES.items():
        for perturbation in perturbations:
            (OUT / f"{mode}-{perturbation}.json").write_text(answer(mode, perturbation), encoding="utf-8")


if __name__ == "__main__":
    main()
