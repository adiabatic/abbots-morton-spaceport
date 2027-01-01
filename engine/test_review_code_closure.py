"""Checks the code roster that stamps the review corpus against the import closure it is meant to cover.

`fingerprint.review_code_paths` hashes engine/review/ minus `REVIEW_NON_BUILD_MODULES`, and that exclusion list must name exactly the modules the corpus build never imports. An excluded module that the build starts importing would leave the corpus stale after an edit to it. A hashed module that the build never imports forces a corpus rebuild for an edit that cannot change the corpus. These tests walk the import graph from `engine.review.build` and check the list in both directions, at module granularity. The build's units are made by `ams sweep review-corpus`, whose code `review_code_lines` holds by its digest (`ams_program.record`); the Python the walk reaches is the command line, the binary's caller (`engine/review/review_corpus.py`) and what the caller puts in the request.

The program loads the alphabet and the spec from the rune files, so no module of engine/pipeline that the walk reaches decides anything of the corpus; a test holds each to `PIPELINE_BYSTANDERS`.

The walk expands engine/review and engine/pipeline, and records, without expanding, the modules the build reaches under engine/tools. Each must be in `WIDTH_AND_TELEMETRY_MODULES`, the set of engine/tools modules that cannot change a unit's output, or in `fingerprint.REVIEW_TOOL_MODULES`, the modules that have the program compiled and start it, which `review_code_paths` hashes. A test checks that, so a new import of a module that could change output fails, and another that the build reaches every module `REVIEW_TOOL_MODULES` names.

The modules of engine/pipeline that only the tests import (`TEST_ONLY_PIPELINE`) are held out of every production module's imports.
"""

from __future__ import annotations

import ast
from pathlib import Path

from engine.pipeline import fingerprint

REPO_ROOT = Path(__file__).resolve().parent.parent
REVIEW_DIR = REPO_ROOT / "engine" / "review"
PIPELINE_DIR = REPO_ROOT / "engine" / "pipeline"
EXPANDED_DIRS = (REVIEW_DIR, PIPELINE_DIR)

BUILD_ENTRY_MODULES = ("engine.review.build",)
# The engine/tools modules a code-closure walk records without expanding, because none can change what the code it stamps produces. The fan-out width: `cores`. The cost and progress readings: `peak_rss`, and the `console` phase and progress lines the cycle reads back. A leaf module the fingerprints read: `lock_digest`, the `uv.lock` digest, a leaf because the pyright gate, which the root conftest imports, hashes the lock with it. The audit event a closure recorder reads: `closure_record`. A leaf module of paths, `cycle_paths`, for the pass's fold claim (`engine/build-blood/windows_route.blood`), which decides whether an output held as a base and segments folds or writes a segment this pass, never its materialized form. The corpus build reaches some of them, so a new module here needs the argument that it cannot move a unit's bytes.
WIDTH_AND_TELEMETRY_MODULES = frozenset(
    {
        "engine.tools.closure_record",
        "engine.tools.console",
        "engine.tools.cores",
        "engine.tools.cycle_paths",
        "engine.tools.lock_digest",
        "engine.tools.peak_rss",
    }
)


# The modules of engine/pipeline the corpus build reaches, none of which decides anything of the corpus: `fingerprint` and the list of glyph files it watches, `font_sources`, give the components of the corpus's stamp, which the readiness check works out again; `table`, with `row_delta` and `model`, which it imports, reads the stamp of the tables a snapshot holds; and `build_lock` and `output_sink` hold the build directory and put whole files in place.
PIPELINE_BYSTANDERS = frozenset(
    {
        "engine/pipeline/build_lock.py",
        "engine/pipeline/fingerprint.py",
        "engine/pipeline/font_sources.py",
        "engine/pipeline/model.py",
        "engine/pipeline/output_sink.py",
        "engine/pipeline/row_delta.py",
        "engine/pipeline/table.py",
    }
)


# The modules of engine/pipeline that only the tests import: the Python spec, its loader and its dump, the kernel runs' shared parts and the draw of a spec's glyphs (`test_no_production_module_imports_a_test_only_one`).
TEST_ONLY_PIPELINE = frozenset({"fixtures", "kernel_exec", "kernel_io", "minting", "model", "spec_load"})


def _module_path(module: str) -> Path | None:
    path = REPO_ROOT / Path(*module.split("."))
    if path.with_suffix(".py").is_file():
        return path.with_suffix(".py")
    if (path / "__init__.py").is_file():
        return path / "__init__.py"
    return None


def _imports(path: Path) -> set[str]:
    """Return every repo module (under `engine` or `tools`) that the file imports, at any nesting level. A `from X import y` is recorded as both X and X.y, so a submodule import is followed. A relative import is resolved against the file's package first."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = path.parent
                for _ in range(node.level - 1):
                    base = base.parent
                package = ".".join(base.relative_to(REPO_ROOT).parts)
                module = f"{package}.{node.module}" if node.module else package
            elif node.module:
                module = node.module
            else:
                continue
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return {name for name in found if name.split(".")[0] in ("engine", "tools")}


def reachable_modules(entry_points: tuple[str, ...]) -> dict[str, Path]:
    """Return the repo modules the entry points import, transitively, keyed by module name. Modules under engine/review and engine/pipeline are expanded; modules elsewhere are recorded but not expanded (the module docstring says why)."""
    seen: dict[str, Path] = {}
    queue = list(entry_points)
    while queue:
        module = queue.pop()
        if module in seen:
            continue
        path = _module_path(module)
        if path is None:
            continue
        seen[module] = path
        if path.parent in EXPANDED_DIRS:
            queue.extend(_imports(path))
    return seen


def _reached() -> dict[str, Path]:
    reached = reachable_modules(BUILD_ENTRY_MODULES)
    assert "engine.review.review_corpus" in reached, "the walk found nothing; the entry point moved"
    return reached


def _reached_files_under(directory: Path) -> set[Path]:
    # A package's empty __init__.py carries no behavior for a fingerprint to protect.
    return {path for path in _reached().values() if path.parent == directory and path.name != "__init__.py"}


def _relative(paths) -> list[str]:
    return sorted(str(path.relative_to(REPO_ROOT)) for path in paths)


def test_every_review_module_the_build_reaches_is_stamped():
    """Every engine/review module the build reaches is hashed, since no other component holds them."""
    stamped = set(fingerprint.review_code_paths(REPO_ROOT))
    unstamped = _relative(_reached_files_under(REVIEW_DIR) - stamped)
    assert unstamped == [], (
        "these modules run in the corpus build but review_code does not hash them, so an edit "
        "to them would leave the corpus stale — remove them from REVIEW_NON_BUILD_MODULES: "
        + ", ".join(unstamped)
    )


def test_no_stamped_review_module_is_outside_the_builds_reach():
    """Of what `review_code_paths` hashes, the engine/review modules are the ones held to the import graph here; the engine/tools modules are `REVIEW_TOOL_MODULES`, which `test_the_build_reaches_every_stamped_tool_and_each_is_on_disk` checks."""
    reached = _reached_files_under(REVIEW_DIR)
    strays = _relative(
        path
        for path in fingerprint.review_code_paths(REPO_ROOT)
        if path.parent == REVIEW_DIR and path not in reached and path.name != "__init__.py"
    )
    assert strays == [], (
        "review_code hashes these modules but the corpus build never imports them, so an edit to one costs "
        "a corpus rebuild while proving nothing — add them to REVIEW_NON_BUILD_MODULES: " + ", ".join(strays)
    )


def test_every_pipeline_module_the_build_reaches_decides_nothing_of_the_corpus():
    """An edit to one off the list could change the corpus with no component moving, and one on the list and out of the build's reach would be vouched for for nothing."""
    assert set(_relative(_reached_files_under(PIPELINE_DIR))) == PIPELINE_BYSTANDERS


def _stamped_tools() -> frozenset[str]:
    """`fingerprint.REVIEW_TOOL_MODULES` as module names."""
    return frozenset(
        ".".join(Path(relative).with_suffix("").parts) for relative in fingerprint.REVIEW_TOOL_MODULES
    )


def test_the_build_reaches_nothing_outside_the_two_trees_but_width_telemetry_and_the_stamped_tools():
    """Every module the build reaches outside the two expanded trees is in `WIDTH_AND_TELEMETRY_MODULES` or is a module `review_code_paths` hashes (`fingerprint.REVIEW_TOOL_MODULES`), so a new import of a module that could change a unit's output while no component moves fails here."""
    outside = {name for name, path in _reached().items() if path.parent not in EXPANDED_DIRS}
    assert "engine.tools.console" in outside, (
        "the walk no longer crosses the engine/tools boundary at all, so this check exercises nothing; "
        "the build stopped printing its progress through console"
    )
    allowed = WIDTH_AND_TELEMETRY_MODULES | _stamped_tools()
    assert outside <= allowed, (
        "the corpus build reaches modules outside engine/review and engine/pipeline that "
        "neither WIDTH_AND_TELEMETRY_MODULES vouches for nor review_code_paths hashes — argue that each cannot "
        "move a unit's bytes before adding it to the first, or add it to fingerprint.REVIEW_TOOL_MODULES: "
        f"{sorted(outside - allowed)}"
    )


def test_the_build_reaches_every_stamped_tool_and_each_is_on_disk():
    """`fingerprint.REVIEW_TOOL_MODULES` names only modules the corpus build reaches, so an edit to one that the build stopped running costs no corpus rebuild, and each is on disk, since `fingerprint.hash_paths` skips a missing file."""
    reached = set(_reached())
    stamped = _stamped_tools()
    assert stamped, "REVIEW_TOOL_MODULES names no module, so this check exercises nothing"
    assert sorted(stamped - reached) == []
    assert sorted(name for name in stamped if _module_path(name) is None) == []


def test_the_build_s_python_imports_no_tools_or_test_module_by_its_bare_name():
    """The walk follows package imports alone. A module of tools/ or test/ on `sys.path` imported by its bare name would run in the build with no component holding it."""
    code = [path for path in _reached().values() if path.parent in EXPANDED_DIRS]
    siblings = {path.stem for name in ("tools", "test") for path in (REPO_ROOT / name).glob("*.py")}
    assert code and siblings
    named = {
        f"{path.relative_to(REPO_ROOT)} -> {name}"
        for path in code
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        for name in (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
        )
        if name.split(".")[0] in siblings
    }
    assert named == set()


def test_every_module_in_width_and_telemetry_is_on_disk():
    """The set is a stop list three walks share, so a renamed member would stop no walk and fail none of them."""
    missing = sorted(name for name in WIDTH_AND_TELEMETRY_MODULES if _module_path(name) is None)
    assert (
        missing == []
    ), f"WIDTH_AND_TELEMETRY_MODULES names modules that are not on disk: {', '.join(missing)}"


def test_no_production_module_imports_a_test_only_one():
    """No module of engine/review or engine/tools, and no module of engine/pipeline outside `TEST_ONLY_PIPELINE`, imports one of `TEST_ONLY_PIPELINE`, itself or through the modules of engine/fixtures it imports, but `table`, which takes only `CellId` and `RIGHT_WINDOW_SLOTS` from `model`."""
    only = {f"engine.pipeline.{name}" for name in TEST_ONLY_PIPELINE}
    assert all(_module_path(name) is not None for name in only)
    production = [
        *(REPO_ROOT / "engine" / "review").rglob("*.py"),
        *(REPO_ROOT / "engine" / "tools").rglob("*.py"),
        *(path for path in PIPELINE_DIR.glob("*.py") if path.stem not in TEST_ONLY_PIPELINE),
    ]
    found: set[str] = set()
    for path in production:
        reached = _imports(path)
        queue = [name for name in reached if name.startswith("engine.fixtures.")]
        while queue:
            fixture = _module_path(queue.pop())
            if fixture is not None:
                more = _imports(fixture) - reached
                reached |= more
                queue.extend(name for name in more if name.startswith("engine.fixtures."))
        found.update(f"{path.relative_to(REPO_ROOT)} -> {name}" for name in reached & only)
    assert found == {"engine/pipeline/table.py -> engine.pipeline.model"}
    taken = {
        name.removeprefix("engine.pipeline.model.")
        for name in _imports(PIPELINE_DIR / "table.py")
        if name.startswith("engine.pipeline.model.")
    }
    assert taken == {"CellId", "RIGHT_WINDOW_SLOTS"}
