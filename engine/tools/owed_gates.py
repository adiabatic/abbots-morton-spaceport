"""The gates the artifact cycle never runs, and the changed paths that call for each.

The cycle builds, lands and runs its four gates. The Blood packages' own suites run only by hand (`make blood-check`) and in CI, on the paths `.github/workflows/blood.yml` filters on, which `gates` reads. The other gates there run only by hand: the table-diff accept's dry run, the six-font publish, the release upload's dry runs and the nested-lookup kit. A green pass that is not a staging one ends by naming each such gate whose paths the working tree changes (`summary_lines`), so a change is not committed with a gate nobody ran. A pass cannot tell whether the gate already ran over these changes, so it names it every time until they are committed.

The changed paths are the working tree's changes against `HEAD`, staged or not, and the untracked files `.gitignore` leaves (`changed_paths`): what a commit made now would add. A glob's `**` matches across directories and `*` within one, as a workflow's `paths` filter does.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

import yaml

# The workflow that runs `make blood-check` in CI, whose push filter is the list of paths that call for that gate (`gates`); its comment says why each is there.
BLOOD_WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "blood.yml"
BLOOD_GATE = "make blood-check"

# Each other gate the cycle does not run, and the paths that call for it. The lock alone calls for `make blood-compare`: a move to another Blood version is meant to change no byte of a build, and the comparison is what shows it. Bare `make review-accept` and `make draft-release` are dry runs: the accept writes only its sweep's record and builds nothing, and the release check writes nothing. The accept's dry run is owed for the Python that runs it, and for the modules of the sweep package that only the accept runs and no cycle pass runs over the live checkout, whose own gate holds them to small fixtures: its sweep's (accept_sweep.blood, window_diff.blood and changed_windows.blood) and its plan's (accept_apply.blood). The plan reads the store through verdict_store.blood and pyform.blood, which every land runs too, and writes the baseline line of review_status.blood, the readiness check every green pass and the review server's /status run; the section's writes, its lock and its lifeline run in no dry run. No gate runs the nested-lookup kit's script, which needs PowerShell on a Windows machine.
OTHER_GATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("make blood-compare, against the version the lock moved from", ("engine/package.lock",)),
    (
        "make review-accept",
        (
            "engine/review/accept.py",
            "engine/review/accept_sweep.py",
            "engine/review/snapshot_exec.py",
            "engine/sweep-blood/accept_apply.blood",
            "engine/sweep-blood/accept_sweep.blood",
            "engine/sweep-blood/changed_windows.blood",
            "engine/sweep-blood/window_diff.blood",
            "engine/tools/store_guards.py",
        ),
    ),
    (
        "make all",
        ("engine/build-blood/family.blood",),
    ),
    (
        "make draft-release, and with ARGS=--rehearse",
        ("engine/tools/release_fonts.py", ".github/workflows/deploy.yml"),
    ),
    (
        "uv run python -m engine.tools.nested_lookup_kit, then its script on Windows",
        (
            "engine/tools/nested_lookup_kit.py",
            "engine/tools/nested_lookup_kit.ps1",
            "engine/tools/nested_lookup_kit_readme.txt",
        ),
    ),
)
SHOWN_PATHS = 3


def glob_pattern(glob: str) -> re.Pattern[str]:
    """Return the regular expression a workflow `paths` glob stands for: `**` any run of characters, `*` any run without a slash, `?` one character but a slash."""
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def changed_paths(root: Path) -> list[str] | None:
    """Return the paths a commit made now would change, or None outside a git checkout."""
    found: set[str] = set()
    for argv in (
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
    ):
        result = subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            return None
        found.update(path for path in result.stdout.split("\0") if path)
    return sorted(found)


def gates() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Each gate the cycle does not run and the paths that call for it: `BLOOD_GATE` for the push filter of `BLOOD_WORKFLOW`, read on each call, then `OTHER_GATES`."""
    document = yaml.safe_load(BLOOD_WORKFLOW.read_text(encoding="utf-8"))
    return ((BLOOD_GATE, tuple(document.get("on", document.get(True))["push"]["paths"])), *OTHER_GATES)


def owed(paths: Iterable[str]) -> list[tuple[str, list[str]]]:
    """Return each gate of `gates` that `paths` call for, with the paths that do."""
    paths = list(paths)
    owing: list[tuple[str, list[str]]] = []
    for gate, globs in gates():
        patterns = [glob_pattern(glob) for glob in globs]
        hits = [path for path in paths if any(pattern.match(path) for pattern in patterns)]
        if hits:
            owing.append((gate, hits))
    return owing


def _shown(paths: Sequence[str]) -> str:
    shown = ", ".join(paths[:SHOWN_PATHS])
    return shown if len(paths) <= SHOWN_PATHS else f"{shown} and {len(paths) - SHOWN_PATHS} more"


def summary_lines(root: Path) -> list[str]:
    """Return the cycle summary's lines naming each gate the cycle did not run that the working tree's changes call for, none when there is none or `root` is no git checkout."""
    paths = changed_paths(root)
    owing = owed(paths or [])
    if not owing:
        return []
    width = max(len(gate) for gate, _ in owing)
    return [
        "",
        "Owed outside the cycle, which runs none of these, for what changed since HEAD:",
        *(f"  {gate:<{width}}  ({_shown(hits)})" for gate, hits in owing),
    ]
