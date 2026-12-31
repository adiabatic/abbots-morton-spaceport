"""The session build `sweep-mini`: the mini fonts and their facts that whole units of the sweep run over (`engine/test_program_runs_units.py` and the case folders of `engine/sweep-blood/fixtures/runs/`), and the faults of the facts (`PERTURBED`), each registered as an edit `sweep-<fault>` of `engine/fixtures/program_runs.py`.

`build_into(directory)` writes the build into `directory`, from `engine/test_sweep_boundary.py`'s `build_mini` and `build_leaky`, whose docstrings say what each font holds:

- `mini/spec.json`, the spec's dump (`kernel_io.write_spec`); `mini/<font>.otf` for each font of `FONTS` (`built`, `doubled`, `swapped`, `uncosmetic`); `mini/<font>.json` for each font a run sweeps, the facts the font builder writes for it over the build's tables and its kern assignment (`sweep_facts.sweep_facts`).
- `leaky/spec.json`, the leaky spec's dump; `leaky/<font>.otf` for each font of `LEAKY_FONTS`, and for each of `LEAKY_FACTS` `leaky/<font>.json`, its facts over the build's tables with no kern assignment; and `leaky/leak.json`, the leak `_misordered` finds: its configuration, the glyph the row's input settles to before the ZWNJ (`settled`) and the glyph the misordered row gives it (`leaked`), the ligature's letters, and the texts that reach it.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from engine.fixtures import program_runs as runs_module, sweep_facts
from engine.pipeline import kernel_io

# The session build's name, which `made` strings and `build_once` both use.
NAME = "sweep-mini"
STAMP = "sweep-mini"
PIXEL = 50
TEA = "\ue652"
# The fonts of each build, by the attribute of `build_mini`'s and `build_leaky`'s answers that holds each.
FONTS = {"built": "font", "doubled": "doubled", "swapped": "swapped", "uncosmetic": "uncosmetic"}
LEAKY_FONTS = {
    "built": "font",
    "misordered": "misordered",
    "unlocked": "unlocked",
    "misordered_unlocked": "misordered_unlocked",
    "misordered_unlocked_whole": "misordered_unlocked_whole",
}
# The leaky fonts that `sweep-font` sweeps in `engine/sweep-blood/fixtures/runs/sweep-leak/`, each with the facts the font builder writes for it.
LEAKY_FACTS = ("misordered", "misordered_unlocked_whole")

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
# The perturbations that sweep another font of the build with its own facts.
OTHER_FONTS = ("doubled", "swapped")


def _edit_of(perturb: Callable[[Facts], None]) -> Callable[[bytes], bytes]:
    def edit(data: bytes) -> bytes:
        held = json.loads(data)
        perturb(held)
        return (json.dumps(held) + "\n").encode()

    return edit


for _name, _perturb in PERTURBED.items():
    runs_module.register_edit(f"sweep-{_name}")(_edit_of(_perturb))


def build_into(directory: Path) -> None:
    """Write the session build into `directory`, as the module docstring says."""
    from engine.test_kern_inventory import write_tables
    from engine.test_sweep_boundary import STAMP as BOUNDARY_STAMP
    from engine.test_sweep_boundary import build_leaky, build_mini

    with tempfile.TemporaryDirectory(prefix="ams-sweep-mini-", dir=directory) as scratch:
        mini = build_mini(Path(scratch) / "mini")
        leaky = build_leaky(Path(scratch) / "leaky")
        out = directory / "mini"
        kernel_io.write_spec(mini.spec, out / "spec.json")
        tables = Path(scratch) / "tables"
        write_tables(tables, mini.tables, STAMP)
        for name, attribute in FONTS.items():
            font = out / f"{name}.otf"
            font.write_bytes(getattr(mini, attribute).read_bytes())
            if name in ("built", *OTHER_FONTS):
                sweep_facts.sweep_facts(
                    out / f"{name}.json", font, mini.spec, tables, STAMP, mini.kern_classes
                )
        out = directory / "leaky"
        out.mkdir()
        kernel_io.write_spec(leaky.spec, out / "spec.json")
        for name, attribute in LEAKY_FONTS.items():
            (out / f"{name}.otf").write_bytes(getattr(leaky, attribute).read_bytes())
            if name in LEAKY_FACTS:
                tables = Path(scratch) / "leaky" / "tables"
                sweep_facts.sweep_facts(
                    out / f"{name}.json", out / f"{name}.otf", leaky.spec, tables, BOUNDARY_STAMP, None
                )
        leak = leaky.leak
        fields = {
            "config": leak.config,
            "settled": leak.settled,
            "leaked": leak.leaked,
            "ligature": leak.ligature,
        }
        (out / "leak.json").write_text(json.dumps({**fields, "texts": leak.texts}, indent=1) + "\n")


def made_by(root: Path) -> Callable[[str], bytes]:
    """What resolves a `made` string of `runs` over the session builds under `root`: `<build>:<path>` as a file of the build, `checkout:<path>` as a file of the checkout (`program_runs.checkout_file`), and `edit:<function>:<from>` through the edit registered under that name."""

    def resolve(made: str) -> bytes:
        kind, _, rest = made.partition(":")
        if kind == "checkout":
            return runs_module.checkout_file(rest)
        if kind == "edit":
            name, _, source = rest.partition(":")
            return runs_module.EDITS[name](resolve(source))
        return (root / kind / rest).read_bytes()

    return resolve
