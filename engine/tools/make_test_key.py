"""gate:make-test's key and its green record: the content hash of every file `make test` can read (`make_test_closure_fingerprint`), with the Makefile rule it runs (`make_test_recipe_lines`) and the inputs of the six fonts its session publishes (`make_test_font_lines`), and the shared record that `make test` (engine/tools/make_test_gate.py) and the artifact cycle's gate:make-test skip on (`make_test_skippable`)."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import posixpath
import subprocess
from pathlib import Path

from engine.tools import blood_build, build_fonts, cycle_paths
from engine.tools import contracts_closure as contracts
from engine.tools.green_record import _sha256_path, read_green_record, record_green

ROOT = Path(__file__).resolve().parents[2]
MAKE_TEST_EXEMPT_PREFIXES = (
    "engine/",
    "glyph_data/runes/",
    "doc/",
    "tmp/",
    "var/",
    ".claude/",
    ".vscode/",
    ".github/",
    "reference/csur/",
)
MAKE_TEST_EXEMPT_FILES = (
    "Makefile",
    ".gitignore",
    ".markdownlint-cli2.yaml",
    ".pre-commit-config.yaml",
    ".prettierrc",
    ".git-blame-ignore-revs",
    "LICENSE-OFL-1.1.txt",
    "glyph_data/script.yaml",
    "site/print.typ",
)
MAKE_TEST_EXEMPT_NAME_GLOBS = (("reference", "*.pdf"), ("reference", "*.png"), ("site", "*.svg"))
# The files under engine/ the font suite runs to check the `data-expect` pins and the any-of and contextual regression checks, which `make_test_exempt` keeps in the closure: the names of the fonts it checks (engine/tools/suite_fonts.py); the module that runs and decodes the pin checker (engine/tools/pins_exec.py), the leaf that starts it (engine/tools/sweep_binary.py), what builds and starts the program (engine/tools/ams_program.py, engine/tools/blood_build.py, engine/tools/blood_harfbuzz.py), the record its build leaves (engine/tools/build_record.py), and the fetch of the HarfBuzz source the program's HarfBuzz library is compiled from (engine/tools/harfbuzz_source.py). The program's sources are in the key through `make_test_font_lines`. The HarfBuzz the lock pins is in the closure through uv.lock, which it holds as a file. engine/test_skip_keys.py holds the Python modules to the root conftest's import closure.
MAKE_TEST_ENGINE_FILES = (
    "engine/tools/ams_program.py",
    "engine/tools/blood_build.py",
    "engine/tools/blood_harfbuzz.py",
    "engine/tools/build_record.py",
    "engine/tools/harfbuzz_source.py",
    "engine/tools/pins_exec.py",
    "engine/tools/suite_fonts.py",
    "engine/tools/sweep_binary.py",
)
# The files outside those the font suite's own tests read and compare with a page of the site: the review app's preview module, of which site/type-preview.js is a copy, and README.md, whose list of stylistic sets the Overview page repeats (test/test_shared.py). engine/test_skip_keys.py holds every file a test/ module names to the closure.
MAKE_TEST_COMPARED_FILES = ("README.md", "engine/review/static/preview.js")
# The exempt files a test/ module reads that `make_test_font_lines` keys by their parsed document, key order kept, so every edit a test can see moves the key while a comment-only edit does not: the registry, whose `features:` keys test/test_shared.py checks README's list of stylistic sets against. engine/test_skip_keys.py checks that each is among the font lines' `family_data` lines, that a comment-only edit to the registry leaves its line alone and that a swap of two `features:` keys moves it.
MAKE_TEST_PARSED_FILES = ("glyph_data/script.yaml",)
# The modules whose import closure under engine/ decides the bytes of the Mono and Junior the session publishes (`build_fonts.build` over `build_family.build_mono_and_junior`); `make_test_font_lines` hashes that closure, beside the program's sources (`blood_build.key_lines`), through which the closure loads the rune files and compiles.
MAKE_TEST_FAMILY_CODE_ROOTS = ("engine/pipeline/build_family.py", "engine/tools/build_fonts.py")
MAKE_TEST_RECIPES = ("test",)
MAKE_TEST_RECIPE_PINS = ("FORCE=",)


def make_test_exempt(path: str) -> bool:
    """Return whether a repo-relative path is outside gate:make-test's input closure. Each exemption follows from what the gate runs: pyright, and pytest test/ site/, whose session publishes the six fonts into site/ before it collects (engine/tools/build_fonts.py).

    Nothing the gate runs reads the exempt trees as files, apart from `MAKE_TEST_ENGINE_FILES` and `MAKE_TEST_COMPARED_FILES`, which the exemption leaves in the closure, and the inputs of the published fonts, which `make_test_font_lines` covers. test/, site/, tools/ and conftest.py read no rune file; test/test_shared.py reads the registry (glyph_data/script.yaml) to check README's list of stylistic sets, and the registry stays exempt as a file because `make_test_font_lines` keys it by its parsed document (`MAKE_TEST_PARSED_FILES`). They reach the rest of engine/ through the root conftest's imports of engine/tools/ leaf modules (`CONFTEST_EDGES` in engine/test_contracts_closure.py lists them), through the program those leaves build and run, and through the publish, which runs in a child. The leaf modules are blood_scratch for the RAM disk of a direct run over engine/, cores for the pool width, pyright_gate for the type check's own skip, and pytest_guards for the refusals a session raises before it runs a test, none of which can change what the suite asserts, and the pin checker's (`MAKE_TEST_ENGINE_FILES`); the engine suite tests each of them. The publish reads the runes and the pipeline, but the fonts it writes change only with what `make_test_font_lines` keys on (the build's Senior, and Mono's and Junior's code and data), so every other edit under engine/ or glyph_data/runes/ or to the registry stays outside the closure; `make_test_font_lines` keys the registry by its parsed document, so a comment in it does not trigger the gate. Markdown is no input of this gate, README.md aside. .vscode/ is editor configuration, which no test reads. .github/ is CI, which runs the suite and is not read by it.

    reference/csur/ and the reference PDFs and PNGs are human reference material that nothing compiles. reference/DepartureMono-Regular.otf stays in the closure, because the font compile bundles it into Mono (engine/build-blood/departure.blood) and test/test_mono_matches_departure_mono.py shapes against it. site/*.svg are images the served pages load, and site/print.typ is the source `make all` typesets; nothing the gate runs reads any of them. site/'s scripts and site/shared.css stay, because test/test_shared.py and test/test_site_pages.py run or read them. The dotfile configs and the OFL text are read by git, the linters and the formatters, not by the suite.

    The name globs match only in their own directory, so site/*.svg does not match in a nested directory and reference/*.pdf does not match in reference/csur/. The Makefile is exempt as a file because the rule the suite runs is keyed by its `make -n` output instead (`make_test_recipe_lines`), so a comment, `all`, or a cycle or kernel target does not trigger the gate, while an edit to `test`, or one that stops the file parsing, still does.
    """
    if path in (*MAKE_TEST_ENGINE_FILES, *MAKE_TEST_COMPARED_FILES):
        return False
    if path.endswith(".md") or path in MAKE_TEST_EXEMPT_FILES:
        return True
    if any(path.startswith(prefix) for prefix in MAKE_TEST_EXEMPT_PREFIXES):
        return True
    directory, name = posixpath.dirname(path), posixpath.basename(path)
    return any(
        directory == parent and fnmatch.fnmatchcase(name, pattern)
        for parent, pattern in MAKE_TEST_EXEMPT_NAME_GLOBS
    )


def make_test_closure_files(root: Path) -> list[str] | None:
    """Every tracked or untracked-unignored file that could affect gate:make-test, repo-relative and sorted. None when git is unavailable, in which case the caller must run the gate unconditionally."""
    try:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        return None
    paths = {entry for entry in result.stdout.split("\0") if entry}
    return sorted(path for path in paths if not make_test_exempt(path))


def make_test_recipe_lines(root: Path) -> list[str] | None:
    """Return one hash line per Makefile rule the suite runs, in place of the Makefile's bytes. `make -n <target>` prints the recipe with every variable and function expanded, so hashing its output keys the gate on the `test` rule and nothing else in the file. stderr and the return code are hashed too, so a Makefile that no longer parses changes the key instead of hashing an empty recipe.

    The probe must return the same result whoever calls it. GNU make passes a caller's overrides to this child two ways. MAKEFLAGS and MFLAGS carry -j and command-line assignments to a sub-make, and both the cycle's gate and `make test`'s wrapper reach this as sub-makes, so those two variables are removed from the environment. So is MAKELEVEL, the caller's depth, since a sub-make prints lines that name its level and its directory around the recipe, and the callers run at different depths: `make draft-release` one make deep, the cycle's gate two. The second way is the plain exported variable, which removing the flags does not reach: `make test FORCE=1` also puts FORCE=1 in the recipe's environment. So every variable the executed rules read is set on the probe's command line (MAKE_TEST_RECIPE_PINS), where an assignment overrides both the environment and MAKEFLAGS. Otherwise a forced run would record a fingerprint no plain run ever matches, so the override meant to run the suite once would make every later run re-run it, and a forced red would leave in place a green record it had just contradicted.

    Returns None when make is missing, which makes the caller run the gate, as a missing git does. A nonzero exit is hashed like any other output, not treated as None.
    """
    env = {key: value for key, value in os.environ.items() if key not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")}
    lines = []
    for target in MAKE_TEST_RECIPES:
        try:
            result = subprocess.run(
                ["make", "-n", target, *MAKE_TEST_RECIPE_PINS],
                cwd=root,
                capture_output=True,
                check=False,
                env=env,
            )
        except OSError:
            return None
        digest = hashlib.sha256(
            b"\0".join((result.stdout, result.stderr, str(result.returncode).encode()))
        ).hexdigest()
        lines.append(f"make -n {target}\t{digest}")
    return lines


def make_test_font_lines(root: Path = ROOT) -> list[str]:
    """Return the lines gate:make-test's key carries for the six fonts the session publishes into site/ before it collects (`engine.tools.build_fonts`), so their bytes are not on disk to hash when the key is taken:

    - the Senior the session copies: engine/out/build/Senior-Regular.otf and Senior-Bold.otf by `fingerprint.font_content_digest`, which leaves out the version tables no shaper reads, and the glyph-facts sidecar beside them, which the checker reads in place, raw;
    - whether that Senior is current (`build_fonts.senior_staleness`), since the session refuses a stale one, so a key taken over a stale Senior never matches a green one;
    - what Mono and Junior are built from: the import closure under engine/ of `MAKE_TEST_FAMILY_CODE_ROOTS`, by `fingerprint.path_lines`, the program's sources, which load the rune files and compile the fonts, by `blood_build.key_lines`, the spec's data (the rune files, the registry and the schemas) by `fingerprint.data_path_lines`, and the kern records, which Junior's letters are kerned by and the data lines leave out, by `fingerprint.kern_lines`, all prose-insensitive. Their other inputs, the other glyph_data/*.yaml files, postscript_glyph_names.yaml, reference/DepartureMono-Regular.otf and tools/, are in the closure as files.

    A rune or pipeline edit therefore moves the key only through the fonts the suite checks: an edit that leaves the Senior, its sidecar and Mono's and Junior's inputs as they were, as a gate-side or review-side edit does, leaves the key alone.
    """
    from engine.pipeline import fingerprint, glyph_facts
    from engine.tools import build_fonts

    build_out = root / build_fonts.BUILD_OUT
    graph = contracts.ImportGraph(root)
    code = sorted(
        {
            rel
            for start in MAKE_TEST_FAMILY_CODE_ROOTS
            for rel in graph.closure(start)
            if rel.startswith("engine/") and rel.endswith(".py")
        }
    )
    data = [
        *fingerprint.rune_paths(root),
        *sorted((root / "engine" / "schema").glob("*.json")),
        fingerprint.registry_path(root),
    ]
    lines = []
    for style, name in build_fonts.SENIOR_SOURCES.items():
        senior = build_out / name
        lines.append(
            f"senior {style}\t{fingerprint.font_content_digest(senior) if senior.is_file() else 'missing'}"
        )
    lines += [
        f"senior_glyph_facts\t{_sha256_path(build_out / glyph_facts.FILE_NAME)}",
        f"senior_current\t{build_fonts.senior_staleness(root) or 'current'}",
    ]
    lines += [f"family_code {line}" for line in fingerprint.path_lines(root, [root / rel for rel in code])]
    lines += [f"family_data {line}" for line in fingerprint.data_path_lines(root, data)]
    lines += [f"family_kern {line}" for line in fingerprint.kern_lines(root)]
    lines += blood_build.key_lines(root)
    return lines


def make_test_closure_fingerprint(root: Path = ROOT) -> str | None:
    """Return the content hash of gate:make-test's input closure: every file `make_test_exempt` keeps, read from the worktree (not the index) so uncommitted edits count, then the Makefile rule as `make_test_recipe_lines` hashes it, then the published fonts' lines (`make_test_font_lines`). A deleted tracked file hashes as absent, so deletions change the fingerprint too. None when git or make is unavailable, in which case the caller must run the gate."""
    files = make_test_closure_files(root)
    recipes = make_test_recipe_lines(root)
    if files is None or recipes is None:
        return None
    digest = hashlib.sha256()
    for rel in files:
        digest.update(f"{rel}\t{_sha256_path(root / rel)}\n".encode())
    for line in recipes:
        digest.update(f"{line}\n".encode())
    for line in make_test_font_lines(root):
        digest.update(f"{line}\n".encode())
    return digest.hexdigest()


def read_make_test_green(path: Path | None = None) -> dict | None:
    """Return the shared green record for `make test`, which engine.tools.make_test_gate writes on every green run, interactive or as gate:make-test."""
    return read_green_record(path if path is not None else cycle_paths.MAKE_TEST_GREEN)


def record_make_test_green(fingerprint: str, path: Path | None = None) -> None:
    record_green(path if path is not None else cycle_paths.MAKE_TEST_GREEN, fingerprint)


def prior_make_test_fingerprint(green_path: Path | None = None) -> str | None:
    """Return the closure fingerprint of the last green `make test` run, from the shared green record only. Every green run rewrites that record and `clear_contradicted_green` deletes it after a red one, so a copy anywhere else (the cycle summary keeps one for display) could bring back a fingerprint whose last run was red."""
    record = read_make_test_green(green_path)
    return record["fingerprint"] if record is not None else None


def make_test_skippable(fingerprint: str | None, recorded: str | None, *, force: bool) -> bool:
    """Return whether `make test` would check nothing: the pass is not forced and the closure's fingerprint equals the one in the shared green record. A fingerprint of None (no git or no make) never skips. The cycle's plan and engine.tools.make_test_gate both use this predicate. The plan reserves gate:make-test's cores beside the corpus build only when it returns False, and its argv (`artifact_cycle.make_test_gate_argv`) passes the wrapper --force only when the plan was forced. So both decisions come from one fingerprint and one record, and no pass reserves cores for a gate that then skips."""
    return not force and fingerprint is not None and fingerprint == recorded
