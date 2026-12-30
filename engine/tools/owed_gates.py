"""The gates the artifact cycle never runs, and the changed paths that call for each.

The cycle builds, lands and runs its four gates. The Blood packages' own suites run only by hand (`make blood-check`) and in CI, on the paths `.github/workflows/blood.yml` filters on, which `engine/test_owed_gates.py` holds equal to the gate's `OWED_GATES` entry, the workflow's own file aside. The other gates there run only by hand: the table-diff accept's dry run, the six-font publish, the release upload's dry runs and the nested-lookup kit. A green pass that is not a staging one ends by naming each such gate whose paths the working tree changes (`summary_lines`), so a change is not committed with a gate nobody ran. A pass cannot tell whether the gate already ran over these changes, so it names it every time until they are committed.

The changed paths are the working tree's changes against `HEAD`, staged or not, and the untracked files `.gitignore` leaves (`changed_paths`): what a commit made now would add. A glob's `**` matches across directories and `*` within one, as a workflow's `paths` filter does.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

# Each gate the cycle does not run, and the paths that call for it. The Blood packages have one gate for all of them, whose tests read, beside the packages, the schemas under engine/schema/, the glyph-name map whose text the sweep package holds, the letter table of doc/glyph-names.md, which the corpus build's notation is held to, Departure Mono, which the compile bundles into Mono, and the review app's fixtures: the mini bundle's Senior, the ink comparison's other font, the kern inventory, which a test holds to the inventory's shape, and the verdict record samples the verdict store's reader is held to. Two of the programs link a library compiled from the HarfBuzz source that uv.lock's uharfbuzz pins (engine/tools/harfbuzz_source.py fetches it), so a change to either runs the gate too, and so does one to the modules that compile the programs and run their tests. The gate ends with the pytest modules that run the release programs over readable cases (`blood_check.PYTEST_MODULES`), so it is owed for those modules, the fixtures and writers under engine/fixtures/ that they read, both conftest files, and every other module whose functions the step calls: the ones the gate builds the programs through and the tests start them through, those the sweep runs take their expectations from (conform.py, whose configurations the runs sweep, labels.py, whose alphabet conform.py gives them, kernel_io.py, which writes and reads the spec a sweep build holds, table.py, whose windows head the targeted runs read back, and `engine/tools/deep_sweep.py`, whose targeted rules they count), the test modules and pipeline modules whose builders make the sweeps' session builds and the read-back cases' fonts (`engine/test_sweep_boundary.py`, `engine/test_kern_inventory.py`, `engine/test_mini_fonts.py` and the specs, kern records and tables they build on, and `glyph_facts.py`, whose format the read-back cases' sidecars carry), the variable of `engine/tools/cycle_timings.py` that names where the corpus runs count their writes, the paths of `engine/tools/cycle_paths.py`, which engine/conftest.py reads when it is imported, every module of the tree that a Python file the gate is owed for imports at module level, and so on in turn, since an edit to one can break the import of a pytest module of the step (`engine/test_owed_gates.py` works that closure out and holds the list to it; through `deep_sweep.py` it holds `engine/tools/artifact_cycle.py` and the review server modules that one imports, and through `engine/test_review_snapshot.py` `engine/pipeline/witness.py`), the shaper and the snapshot digests that check them (`engine/test_shaper.py`, `engine/test_review_snapshot.py`), and the helpers that the starters and the conftest's session builds call (the build lock, the closure recorder, the console, the core count and the peak memory reader), and the guards and the pyright starter the root conftest.py runs in every pytest session (`engine/tools/pytest_guards.py`, and `engine/tools/pyright_gate.py`, whose `begin` every session over xdist calls, the gate's included). They are named one by one rather than as all of engine/pipeline/ and engine/tools/, so that an edit those tests do not reach does not call for it. No glyph file is among them: the one the tests' closures record, glyph_data/punctuation.yaml, is read when engine/test_glyph_chain_exec.py is imported, for namer dots that only that module's own tests use. The lock alone calls for `make blood-compare`: a move to another Blood version is meant to change no byte of a build, and the comparison is what shows it. Bare `make review-accept` and `make draft-release` are dry runs: the accept writes only its sweep's record and builds nothing, and the release check writes nothing. The accept's dry run is owed for the Python that runs it, and for the modules of the sweep package that only the accept runs and no cycle pass runs over the live checkout, whose own gate holds them to small fixtures: its sweep's (accept_sweep.blood, window_diff.blood and changed_windows.blood) and its plan's (accept_apply.blood). The plan reads the store through verdict_store.blood and pyform.blood, which every land runs too, and writes the baseline line of review_status.blood, the readiness check every green pass and the review server's /status run; the section's writes, its lock and its lifeline run in no dry run. No gate runs the nested-lookup kit's script, which needs PowerShell on a Windows machine.
OWED_GATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "make blood-check",
        (
            "engine/spec-blood/**",
            "engine/kernel-blood/**",
            "engine/sweep-blood/**",
            "engine/build-blood/**",
            "engine/spec-main-blood/**",
            "engine/kernel-main-blood/**",
            "engine/sweep-main-blood/**",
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
            "engine/tools/blood_scratch.py",
            "engine/tools/build_record.py",
            "engine/tools/harfbuzz_source.py",
            "engine/fixtures/**",
            "engine/test_program_runs_*.py",
            "engine/test_compile_readings.py",
            "engine/conftest.py",
            "conftest.py",
            "engine/pipeline/build_exec.py",
            "engine/pipeline/compile_exec.py",
            "engine/pipeline/kernel_exec.py",
            "engine/pipeline/readback_exec.py",
            "engine/pipeline/spec_exec.py",
            "engine/pipeline/table_build_exec.py",
            "engine/pipeline/conform.py",
            "engine/pipeline/kernel_io.py",
            "engine/pipeline/labels.py",
            "engine/pipeline/table.py",
            "engine/pipeline/fixtures.py",
            "engine/pipeline/font_sources.py",
            "engine/pipeline/geometry.py",
            "engine/pipeline/glyph_chain_exec.py",
            "engine/pipeline/kern.py",
            "engine/pipeline/minting.py",
            "engine/pipeline/model.py",
            "engine/pipeline/row_delta.py",
            "engine/pipeline/settle.py",
            "engine/pipeline/spec_load.py",
            "engine/pipeline/surface.py",
            "engine/pipeline/glyph_facts.py",
            "engine/pipeline/readback.py",
            "engine/pipeline/defects.py",
            "engine/tools/sweep_binary.py",
            "engine/tools/sweep_facts_exec.py",
            "engine/tools/sweep_run_exec.py",
            "engine/tools/cycle_timings.py",
            "engine/tools/write_meter.py",
            "engine/tools/cycle_paths.py",
            "engine/review/snapshot.py",
            "engine/review/snapshot_exec.py",
            "engine/review/kern_changes.py",
            "engine/review/kern_routes.py",
            "engine/review/kern_writer.py",
            "engine/review/store_lock.py",
            "engine/test_sweep_boundary.py",
            "engine/test_kern_inventory.py",
            "engine/test_shaper.py",
            "engine/tools/deep_sweep.py",
            "engine/test_review_snapshot.py",
            "engine/test_mini_fonts.py",
            "engine/test_cosmetic.py",
            "engine/test_glyph_chain_exec.py",
            "engine/test_kern.py",
            "engine/test_kern_glyphs.py",
            "engine/tools/gsub_rules.py",
            "engine/tools/closure_record.py",
            "engine/tools/console.py",
            "engine/tools/cores.py",
            "engine/tools/peak_rss.py",
            "engine/tools/pytest_guards.py",
            "engine/tools/pyright_gate.py",
            "engine/pipeline/__init__.py",
            "engine/pipeline/after_tables_exec.py",
            "engine/pipeline/build_lock.py",
            "engine/pipeline/fingerprint.py",
            "engine/pipeline/kern_inventory.py",
            "engine/pipeline/output_sink.py",
            "engine/pipeline/run_build.py",
            "engine/pipeline/run_build_exec.py",
            "engine/pipeline/witness.py",
            "engine/review/__init__.py",
            "engine/review/enrich.py",
            "engine/review/landing.py",
            "engine/review/serve.py",
            "engine/review/shards.py",
            "engine/review/verdict_store.py",
            "engine/tools/artifact_cycle.py",
            "engine/tools/check_inventory_exec.py",
            "engine/tools/contracts_closure.py",
            "engine/tools/goldens.py",
            "engine/tools/green_record.py",
            "engine/tools/lock_digest.py",
            "engine/tools/pins_exec.py",
            "engine/tools/review_server.py",
            "uv.lock",
        ),
    ),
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
