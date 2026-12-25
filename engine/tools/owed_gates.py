"""The gates the artifact cycle never runs, and the changed paths that call for each.

The cycle builds, lands and runs its four gates. The kernel crate's, the sweep crate's, the build crate's, the spec crate's and the Blood packages' own suites run only by hand (`make kernel-gate`, `make sweep-check`, `make build-check`, `make spec-check`, `make blood-check`) and in CI, on the paths `.github/workflows/kernel.yml`, `sweep.yml`, `build.yml`, `spec.yml` and `blood.yml` filter on, which `engine/test_owed_gates.py` holds equal to their `OWED_GATES` entries, each workflow's own file aside. The other gates there run only by hand: the comparison of the Blood programs with the Rust ones, the table-diff accept's dry run, the six-font publish, the release upload's dry runs and the nested-lookup kit. A green pass that is not a staging one ends by naming each such gate whose paths the working tree changes (`summary_lines`), so a change is not committed with a gate nobody ran. A pass cannot tell whether the gate already ran over these changes, so it names it every time until they are committed.

The changed paths are the working tree's changes against `HEAD`, staged or not, and the untracked files `.gitignore` leaves (`changed_paths`): what a commit made now would add. A glob's `**` matches across directories and `*` within one, as a workflow's `paths` filter does.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

# Each gate the cycle does not run, and the paths that call for it. The sweep crate links the kernel crate by path and compiles the HarfBuzz source that uv.lock's uharfbuzz pins (engine/tools/harfbuzz_source.py fetches it), so a change to either runs its gate too, and so does a change to the files outside the crate that it embeds or its tests read: the glyph-name map its pin grammar compiles in, the mini bundle's Senior, the ink comparison's other font, Departure Mono, the letter table of doc/glyph-names.md, which the corpus build's notation is held to, the verdict record samples the verdict store's reader is held to, and the build crate's sweep facts fixtures and goldens, which a unit reads to hold the facts' format to the writer's. The build crate links the kernel crate and the spec loader's crate by path, so a change to either runs its gate as well, and so does a change to Departure Mono, which its compile bundles into Mono and its tests read, and to the review app's kern inventory fixture, which a unit holds to the inventory's shape. The spec crate's tests read the schemas under engine/schema/, so a schema change runs its gate. The Blood packages have one gate for all four, whose tests read, beside the packages, the schemas, the glyph-name map, the letter table of doc/glyph-names.md, Departure Mono and the review app's fixtures that the sweep and build crates' tests read, and two of whose programs compile the HarfBuzz source uv.lock pins. No other gate runs a release build of the packages beside the crates' own, so `make blood-compare`, a whole build with each language, is owed for a change to what either set is compiled from, the lock that pins the Blood compiler included. Bare `make review-accept` and `make draft-release` are dry runs: the accept writes only its sweep's record and builds nothing, and the release check writes nothing. The accept's dry run is owed for the Python that runs it, and for the modules of the sweep crate and of its Blood package that only the accept runs and no cycle pass runs over the live checkout, whose own gates hold them to small fixtures: its sweep's (accept_sweep.rs, window_diff.rs, and in the package changed_windows.blood too) and its plan's (accept_apply.rs). The plan reads the store through verdict_store.rs and pyform.rs, which every land runs too, and writes the baseline line of review_status.rs, the readiness check every green pass and the review server's /status run; the section's writes, its lock and its lifeline run in no dry run. No gate runs the nested-lookup kit's script, which needs PowerShell on a Windows machine.
OWED_GATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("make kernel-gate", ("engine/kernel-rs/**",)),
    (
        "make sweep-check",
        (
            "engine/sweep-rs/**",
            "engine/kernel-rs/**",
            "engine/tools/harfbuzz_source.py",
            "uv.lock",
            "postscript_glyph_names.yaml",
            "engine/review/fixtures/mini/Senior-Regular.otf",
            "engine/review/fixtures/ink/before.otf",
            "reference/DepartureMono-Regular.otf",
            "doc/glyph-names.md",
            "engine/review/fixtures/verdict-record-samples.json",
            "engine/build-rs/tests/fixtures/sweep-facts/**",
            "engine/build-rs/tests/golden/sweep-facts/**",
        ),
    ),
    (
        "make build-check",
        (
            "engine/build-rs/**",
            "engine/kernel-rs/**",
            "engine/spec-rs/**",
            "reference/DepartureMono-Regular.otf",
            "engine/review/fixtures/kern-inventory.json",
        ),
    ),
    ("make spec-check", ("engine/spec-rs/**", "engine/schema/**")),
    (
        "make blood-check",
        (
            "engine/spec-blood/**",
            "engine/kernel-blood/**",
            "engine/sweep-blood/**",
            "engine/build-blood/**",
            "engine/workspace.blood",
            "engine/package.lock",
            "engine/schema/**",
            "postscript_glyph_names.yaml",
            "engine/review/fixtures/mini/Senior-Regular.otf",
            "engine/review/fixtures/ink/before.otf",
            "engine/review/fixtures/kern-inventory.json",
            "engine/review/fixtures/verdict-record-samples.json",
            "reference/DepartureMono-Regular.otf",
            "doc/glyph-names.md",
            "engine/tools/blood_build.py",
            "engine/tools/blood_check.py",
            "engine/tools/blood_harfbuzz.py",
            "engine/tools/harfbuzz_source.py",
            "uv.lock",
        ),
    ),
    (
        "make blood-compare",
        (
            "engine/spec-blood/**.blood",
            "engine/kernel-blood/**.blood",
            "engine/sweep-blood/**.blood",
            "engine/build-blood/**.blood",
            "engine/workspace.blood",
            "engine/package.lock",
            "engine/spec-rs/src/**",
            "engine/kernel-rs/src/**",
            "engine/sweep-rs/src/**",
            "engine/build-rs/src/**",
            "engine/sweep-rs/build.rs",
            "engine/*-rs/Cargo.toml",
            "engine/*-rs/Cargo.lock",
        ),
    ),
    (
        "make review-accept",
        (
            "engine/review/accept.py",
            "engine/review/accept_sweep.py",
            "engine/review/snapshot_exec.py",
            "engine/sweep-rs/src/accept_apply.rs",
            "engine/sweep-rs/src/accept_sweep.rs",
            "engine/sweep-rs/src/window_diff.rs",
            "engine/sweep-blood/accept_apply.blood",
            "engine/sweep-blood/accept_sweep.blood",
            "engine/sweep-blood/changed_windows.blood",
            "engine/sweep-blood/window_diff.blood",
            "engine/tools/store_guards.py",
        ),
    ),
    (
        "make all",
        ("engine/pipeline/build_family.py", "engine/pipeline/compile_exec.py", "engine/tools/build_fonts.py"),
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


def owed(paths: Iterable[str]) -> list[tuple[str, list[str]]]:
    """Return each gate of `OWED_GATES` that `paths` call for, with the paths that do."""
    paths = list(paths)
    gates: list[tuple[str, list[str]]] = []
    for gate, globs in OWED_GATES:
        patterns = [glob_pattern(glob) for glob in globs]
        hits = [path for path in paths if any(pattern.match(path) for pattern in patterns)]
        if hits:
            gates.append((gate, hits))
    return gates


def _shown(paths: Sequence[str]) -> str:
    shown = ", ".join(paths[:SHOWN_PATHS])
    return shown if len(paths) <= SHOWN_PATHS else f"{shown} and {len(paths) - SHOWN_PATHS} more"


def summary_lines(root: Path) -> list[str]:
    """Return the cycle summary's lines naming each gate the cycle did not run that the working tree's changes call for, none when there is none or `root` is no git checkout."""
    paths = changed_paths(root)
    gates = owed(paths or [])
    if not gates:
        return []
    width = max(len(gate) for gate, _ in gates)
    return [
        "",
        "Owed outside the cycle, which runs none of these, for what changed since HEAD:",
        *(f"  {gate:<{width}}  ({_shown(hits)})" for gate, hits in gates),
    ]
