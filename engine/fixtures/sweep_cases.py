"""The session build `sweep-mini`, the mini builds that the sweep driver's runs in the tests are over, and those runs of the driver, real `sweep-font` units over the `mini` build, as built and with faults, for `engine/test_program_runs_sweep.py` and for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`).

`build_into(directory)` writes the build into `directory`, from `engine/test_sweep_boundary.py`'s `build_mini` and `build_leaky`, whose docstrings say what each font holds:

- `mini/spec.json`, the spec's dump (`kernel_io.write_spec`); `mini/<font>.otf` for each font of `FONTS` (`built`, `doubled`, `swapped`, `uncosmetic`); `mini/<font>.json` for each font a run sweeps, the facts the font builder writes for it over the build's tables and its kern assignment (`sweep_facts_exec.sweep_facts`); and `mini/heads/`, the targeted mode's build directory: the windows head and head file holding the head line's rules and certificates (`rules_head_line`) of the table the font builder builds for the mini spec.
- `leaky/spec.json`, the leaky spec's dump; `leaky/<font>.otf` for each font of `LEAKY_FONTS`, and for each of `LEAKY_FACTS` `leaky/<font>.json`, its facts over the build's tables with no kern assignment; and `leaky/leak.json`, the leak `_misordered` finds: its configuration, the glyph the row's input settles to before the ZWNJ (`settled`) and the glyph the misordered row gives it (`leaked`), the ligature's letters, and the texts that reach it.

`runs(build)` gives the driver's runs over a build that `build_into` wrote, one for each perturbation of each mode of `MODES`, as runs of `engine/fixtures/program_runs.py`'s form, `sweep-mini/<mode>-<perturbation>`: `request.json` is the request, and the run's `made` names its spec, font, facts and heads as files of the session build (`sweep-mini:<path>`). The modes: `conform`, gate:conform's sweep of every text up to three symbols; `deep`, the deep sweep with ss03 shaping only the texts that name ·Tea, the rune it renames, and every walk releasing its memos every seven windows; and `targeted`, the targeted mode over the build's heads, cut into units of at least 60 texts. `built` is the build as built, and every other perturbation edits its facts (`PERTURBED`, through the edits registered as `sweep-<perturbation>`) or sweeps another of its fonts (`doubled`, `swapped`), so its units diverge. The conform and deep modes sweep the acceptance configurations and the targeted mode every combination of the table's sets (`swept`). `program_runs(scratch)` builds into `scratch/sweep-mini` and gives those runs.
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

from engine.fixtures import program_runs as runs_module, spec_dumps, table_readings
from engine.fixtures import table_runs
from engine.fixtures.program_runs import ProgramRun
from engine.pipeline import conform, kernel_io
from engine.pipeline import table as table_module
from engine.pipeline.table import DecisionTable
from engine.tools import sweep_facts_exec, sweep_run_exec

# The session build's name, which `made` strings and `build_once` both use.
NAME = "sweep-mini"
STAMP = "sweep-mini"
PIXEL = 50
TEA = "\ue652"
JOBS = 4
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
# What the driver measures or takes from the clock, kept as 0 where `make blood-compare` compares two answers.
MASKS = ("peaks", "driver_peak", "total_seconds", "seconds")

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
# Each mode's perturbations.
MODES = {
    "conform": ("built", *PERTURBED, *OTHER_FONTS),
    "deep": ("built", "shifted"),
    "targeted": ("built", "shifted"),
}


def _edit_of(perturb: Callable[[Facts], None]) -> Callable[[bytes], bytes]:
    def edit(data: bytes) -> bytes:
        held = json.loads(data)
        perturb(held)
        return (json.dumps(held) + "\n").encode()

    return edit


for _name, _perturb in PERTURBED.items():
    runs_module.register_edit(f"sweep-{_name}")(_edit_of(_perturb))


def rules_head_line(decision: DecisionTable, stamp: str) -> str:
    """The table's head line holding the decision table's rules and certificates and no cell: what the targeted mode reads of a head."""
    head = {
        "inputs": stamp,
        "config": table_module.TABLE,
        "rules": [table_readings.rule_row(rule) for rule in decision.rules],
        "identity_guard_rules": 0,
        "cited_provenance": [],
        "deep_classes": [],
        "certificates": [list(tokens) for tokens in decision.certificates],
        "cells": [],
        "combinations": {
            "sets": list(decision.combinations.sets),
            "beside": {},
            "rules": list(decision.combinations.rules),
        },
    }
    return f"# {table_module.WINDOWS_FORMAT}\t{json.dumps(head)}\n"


def build_into(directory: Path) -> None:
    """Write the session build into `directory`, as the module docstring says."""
    from engine.test_kern_inventory import write_head, write_tables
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
                sweep_facts_exec.sweep_facts(
                    out / f"{name}.json", font, mini.spec, tables, STAMP, mini.kern_classes
                )
        (decision, _joins), _digest = table_runs.build_tables(mini.spec)
        write_head(out / "heads", rules_head_line(decision, STAMP), STAMP)
        out = directory / "leaky"
        out.mkdir()
        kernel_io.write_spec(leaky.spec, out / "spec.json")
        for name, attribute in LEAKY_FONTS.items():
            (out / f"{name}.otf").write_bytes(getattr(leaky, attribute).read_bytes())
            if name in LEAKY_FACTS:
                tables = Path(scratch) / "leaky" / "tables"
                sweep_facts_exec.sweep_facts(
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


# The configurations the sweeps cover as `conform` gives them, taken at import, so a caller that narrows them for its own requests leaves the targeted mode's alone.
_EVERY = {
    "swept_configs": conform.swept_configs,
    "combined_configs": conform.combined_configs,
    "combined_triggers": conform.combined_triggers,
}
# The acceptance configurations alone, which the conform and deep modes cover: the combinations' sweeps are engine/test_combined_sweep.py's.
_ACCEPTANCE = {
    "swept_configs": lambda spec: conform.ACCEPTANCE_CONFIGS,
    "combined_configs": lambda spec: (),
    "combined_triggers": lambda spec: {},
}


@contextmanager
def swept(mode: str) -> Iterator[None]:
    """Sweep the configurations `mode` covers: every combination of the table's sets in the targeted mode, which the driver requires, and the acceptance configurations otherwise."""
    with mock.patch.multiple(conform, **(_EVERY if mode == "targeted" else _ACCEPTANCE)):
        yield


def _request(spec, mode: str) -> dict:
    """The request of a run of `mode`, its files in the run's folder, `@AT@`."""
    at = Path(runs_module.AT)
    deep: dict[str, Any] = {"driver": "deep", "memo_windows": 7, "report_seconds": 60.0}
    if mode == "targeted":
        how = {**deep, "texts": sweep_run_exec.targeted_texts(at / "heads", 60)}
    elif mode == "deep":
        how = {**deep, "texts": sweep_run_exec.exhaustive_texts(3, {"ss03": (frozenset(TEA),)})}
    else:
        how = {"driver": "conform", "texts": sweep_run_exec.exhaustive_texts(3)}
    with swept(mode):
        request = sweep_run_exec.request_document(
            spec, at / "facts.json", at / "font.otf", at / "summary.json", jobs=JOBS, **how
        )
    return {**request, "spec": str(at / "spec.json"), "relink_lock": str(at / "relink.lock")}


def runs(build: Path) -> list[ProgramRun]:
    """The driver's runs over the session build `build`, which `build_into` wrote, as the module docstring says."""
    spec = spec_dumps.read_spec(build / "mini" / "spec.json")
    found: list[ProgramRun] = []
    for mode, perturbations in MODES.items():
        request = (json.dumps(_request(spec, mode), indent=1) + "\n").encode()
        heads = sorted(
            path.relative_to(build / "mini").as_posix()
            for path in (build / "mini" / "heads").rglob("*")
            if path.is_file()
        )
        for perturbation in perturbations:
            font = perturbation if perturbation in OTHER_FONTS else "built"
            facts = f"{NAME}:mini/{font}.json"
            made = {
                "spec.json": f"{NAME}:mini/spec.json",
                "font.otf": f"{NAME}:mini/{font}.otf",
                "facts.json": f"edit:sweep-{perturbation}:{facts}" if perturbation in PERTURBED else facts,
            }
            if mode == "targeted":
                made.update({name: f"{NAME}:mini/{name}" for name in heads})
            found.append(
                ProgramRun(
                    name=f"{NAME}/{mode}-{perturbation}",
                    program="sweep",
                    arguments=("sweep-run", f"{runs_module.AT}/request.json"),
                    input="",
                    goes_on=False,
                    files={"request.json": request},
                    made=made,
                    expect={},
                    masks=MASKS,
                    told=False,
                )
            )
    return found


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


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The driver's runs of `runs`, over a session build that this writes into `scratch/sweep-mini` (`build_into`)."""
    build = scratch / NAME
    build.mkdir(parents=True)
    build_into(build)
    return runs(build)
