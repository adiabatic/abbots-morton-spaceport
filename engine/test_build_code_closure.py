"""Checks that the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names and the pin checker's files in the sweep crate, `fingerprint.PIN_CHECKER_FILES`) and `run_build.TABLE_BUILD_CODE_MODULES` match the import graph, and that the build runs no module outside the trees `fingerprint.pipeline_code_paths` hashes.

`GATE_SIDE_CODE_MODULES` lists, as repo-relative paths, the modules of `pipeline_code_paths` left out of a serialized window enumeration's stamp (`fingerprint.table_code_paths`, the code half of `tables_value`), beside the pin checker's files in the sweep crate, which are left out with them. Reusing the tables and Senior-Regular.otf on disk, as `run_build --gates-only` and `--conform-only` do, is safe only if no module on that list can change a table or the font. The first check walks the import graph from every build-side module and requires it to reach nothing on the list, nor the leaf that builds and spawns the sweep binary (`BINARY_LEAF`), through which alone Python reaches the crate. It works at module grain and follows `if TYPE_CHECKING:` imports, which errs toward including too much. The driver, `engine/pipeline/run_build.py`, reaches the gate side through engine/pipeline/run_build_gates.py from `full_run` and its `python -m` entry, because a full run also runs the gates, so it is checked at function grain instead: no expression in `run_build.run`, or in any module-level function it calls transitively, may name a gate-side module or anything imported from one.

The reverse also holds: every entry on the list must be a module the driver reaches, so the list names only modules the gates run, and the crate's files must be those of the crate whose binary the reached build-and-spawn leaf builds that the checker's subcommands reach in its sources (`checker_module_closure`).

The font compile is the build crate's (`engine/build-rs/src/compile.rs`) and its boundary a package module under engine/pipeline (`compile_exec`), which `pipeline_code_paths` and `table_code_paths` hash whole, so no roster names them. What would escape both is a module the build imports by bare name from a directory those trees leave out, so a check holds the build's Python (`pipeline_code_paths`) to importing no tools/ or test/ module by bare name, and another holds the review corpus build's Python (`fingerprint.review_code_paths` and the modules the build reaches under engine/pipeline) to the same, since engine/test_review_code_closure.py follows only package imports. Neither check covers the engine/tools modules the pipeline imports, which `pipeline_code_paths` does not hash, but for the pin checker's runner (engine/tools/pins_exec.py), which it hashes as gate-side code.

`artifact_cycle.GLYPH_CHAIN_CRATE_FILES` is the build crate's half of what the build runs to make the font's feature text, its read-back plan and its shipped order: the conformance sweep's and the deep sweep's keys hash it (`artifact_cycle.COMPILE_CODE_FILES`), and the fault kit's read-back and shipped-order gates cover it. A check holds it to the transitive `crate::` module closure of `engine/build-rs/src/glyph_chain.rs`, read from the sources outside their test modules, comments and literals, so a module the glyph chain comes to reach is in both keys and both gates, and one it stops reaching leaves them. `fault_kit.READBACK_CRATE_FILES` is read-back's half, which holds the compiled font to that plan, and the fault kit's read-back gate covers it too; a check holds it to the closure of `engine/build-rs/src/readback.rs` the same way.

`ams-build after-tables` (`engine/build-rs/src/after_tables.rs`) runs the glyph chain's stages, writes the fonts they compile and reads them back in one process. Its module is in the conformance and deep-sweep keys beside the binary's entry (`artifact_cycle.AFTER_TABLES_CRATE_FILE`), a check holds every module of the crate that calls the compile's writer to those keys, and another holds read-back inside that process as apart from the compile as it is in a process of its own: the run's read-back module reaches read-back's closure alone, and the run names no module of read-back's but through it. Another check holds the crate's unsafe code to its peak-memory module and its table build's process calls, by every line of every source that holds the keyword or names the lint, test modules included. A last pair holds the table build's driver (`engine/build-rs/src/table_build.rs`) apart from the glyph chain, the compile and read-back, so an edit to those is none to it, and holds its copies of the sweep crate's process calls to the sweep crate's text. The ligature outgoing check (`engine/build-rs/src/outgoing.rs`) is held apart from them the same way, and every kernel the crate starts to the one function that starts it under the relink lock, with its limits and its stops. `ams-build run` (`engine/build-rs/src/run_build.rs`) does a whole build in one process through those modules: its own two are in the conformance and deep-sweep keys (`artifact_cycle.RUN_CRATE_FILES`), and a check holds that they are all of it, that it copies none of what it runs, and that no step it runs reaches back to it.

`TABLE_BUILD_CODE_MODULES` is the Python half of `run_build.table_build_code_paths`, the code that the table build record's structure stamp (`run_build.memo_structure_stamp`) and its `code` hash. The crate reads nothing but the spec dump and its command line, so the roster is the module-grain import closure of the crate driver and the dump's writer (`kernel_exec`, `kernel_io`), stopping at engine/test_review_code_closure.py's `WIDTH_AND_TELEMETRY_MODULES`, with a check that every module the walk stops at imports only other members. A module the walk reaches that the roster misses could change what the crate reads while the stamp and `code` hold, so two builds of different inputs would pair as the same; a roster entry the walk never reaches moves both on an edit the crate cannot see. A second check holds the paths to the whole crate plus the roster, every one on disk, because `fingerprint.hash_paths` skips a missing file.
"""

from __future__ import annotations

import ast
import inspect
import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from engine.pipeline import compile_exec, fingerprint, font_sources, glyph_chain_exec, run_build
from engine.tools.artifact_cycle import (
    AFTER_TABLES_CRATE_FILE,
    BUILD_CRATE_ENTRY,
    COMPILE_CODE_FILES,
    GLYPH_CHAIN_CRATE_FILES,
    RUN_CRATE_FILES,
    SPEC_CRATE_COMPILE_FILES,
    SWEEP_CODE_FILES,
    SWEEP_CRATE_MODULES,
)
from engine.tools.fault_kit import READBACK_CRATE_FILES
from engine.test_review_code_closure import BUILD_ENTRY_MODULES as CORPUS_ENTRY_MODULES
from engine.test_review_code_closure import WIDTH_AND_TELEMETRY_MODULES

REPO_ROOT = Path(__file__).resolve().parent.parent
PIPELINE = REPO_ROOT / "engine" / "pipeline"
BUILD_DRIVER = PIPELINE / "run_build.py"
BUILD_ENTRY = "run"
TOOLS = REPO_ROOT / "tools"
TEST_DIR = REPO_ROOT / "test"
TABLE_BUILD_ENTRY_MODULES = ("engine.pipeline.kernel_exec", "engine.pipeline.kernel_io")


def _module_path(module: str) -> Path | None:
    path = REPO_ROOT / Path(*module.split("."))
    if path.with_suffix(".py").is_file():
        return path.with_suffix(".py")
    if (path / "__init__.py").is_file():
        return path / "__init__.py"
    return None


def _module_name(path: Path) -> str:
    return ".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)


def _imports(path: Path) -> set[str]:
    """Return every repo module the file imports. `from X import y` is recorded as both X and X.y, so a submodule import is followed. A relative import is resolved against the file's package first."""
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
    """Return the transitive closure of repo modules the entry points import, keyed by module name."""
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
        queue.extend(_imports(path))
    return seen


# The leaf that builds and spawns the sweep binary, the one module through which the repository's Python reaches the crate: the pin gate reaches it, and no build-side module may, so the build never runs the gate-side crate.
BINARY_LEAF = REPO_ROOT / "engine" / "tools" / "sweep_binary.py"
SWEEP_SRC = REPO_ROOT / fingerprint.GATE_SIDE_CRATE / "src"
# The subcommands of the two gate-side checks that run in the crate, the pin checker's and the kern inventory's position check, the modules their closure in the crate starts from.
CHECKER_ROOTS = ("check_pins", "check_texts", "check_inventory")
# The functions of the crate's root its modules call: they read a file or standard input and write to standard output, and name no module, and the root is in the sweeps' keys and the checker's files itself (`src/main.rs`).
ROOT_ITEMS = {"read_input", "write_out"}


# The one file a sweep crate's source includes outside its tests, the glyph-name map the pin grammar (`expect.rs`) embeds, as the source writes it and as the run record's key hashes it (`fingerprint.font_data_paths`).
EMBEDDED_MAP = ('include_str!("../../../postscript_glyph_names.yaml")', "postscript_glyph_names.yaml")


def _sweep_crate_closure(entries: Iterable[str]) -> set[str]:
    """The sweep crate's modules `entries` reach outside their tests, transitively, themselves among them: the ones a reached module names through `crate::` and `super::` paths (`_paths_named`, `_super_references`), and the ones it declares under itself (`_submodules_declared`). The crate's root is named and not walked, since it declares every module of the crate, so a path to an item of the root other than `ROOT_ITEMS` fails; and a source that includes a file other than `EMBEDDED_MAP` fails (`_code_text`)."""

    def is_module(module: str) -> bool:
        return (SWEEP_SRC / f"{module}.rs").is_file()

    reached: set[str] = set()
    pending = list(entries)
    while pending:
        module = pending.pop()
        if module in reached:
            continue
        reached.add(module)
        text = (SWEEP_SRC / f"{module}.rs").read_text(encoding="utf-8")
        code = _code_text(text.replace(EMBEDDED_MAP[0], '""'))
        named = _paths_named(code, "crate")
        items = {name for name in named if not is_module(name)}
        assert items <= ROOT_ITEMS, f"{module} names items of the crate's root: {sorted(items - ROOT_ITEMS)}"
        above = _super_references(module, code, "main", is_module)
        assert "main" not in above, f"{module} names an item of the crate's root through a `super::` path"
        pending.extend((named - items) | above)
        pending.extend(f"{module}/{name}" for name in _submodules_declared(code))
    return reached


def checker_module_closure() -> set[str]:
    """Return the sweep crate's modules the pin checker's and the position check's subcommands reach (`_sweep_crate_closure` of `CHECKER_ROOTS`)."""
    return _sweep_crate_closure(CHECKER_ROOTS)


def _gate_side_paths() -> set[Path]:
    """The gate-side Python modules, which the import walks below check; the crate's files are checked by `test_the_gate_side_crate_is_the_one_the_reached_leaf_builds`."""
    return {REPO_ROOT / relative for relative in fingerprint.GATE_SIDE_CODE_MODULES}


def _build_side_paths() -> list[Path]:
    """Return the Python files in `table_code_paths` except the driver: the build-side modules checked at module grain."""
    return [
        path
        for path in fingerprint.table_code_paths(REPO_ROOT)
        if path.suffix == ".py" and path != BUILD_DRIVER
    ]


def _tools_imports(tree: ast.AST) -> set[str]:
    """Return every name the tree imports at any nesting by an absolute name, the form a bare import of a module on `sys.path` takes."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module)
    return found


def _siblings(path: Path, directories: tuple[Path, ...] = (TOOLS,)) -> set[Path]:
    """Return the modules the file imports by bare name from the given `sys.path` directories. A name resolves only against <directory>/<head>.py, so stdlib, third-party, and `engine.*` imports are dropped. A name found in more than one directory yields every match, whatever the `sys.path` order."""
    found: set[Path] = set()
    for name in _tools_imports(ast.parse(path.read_text(encoding="utf-8"))):
        for directory in directories:
            sibling = directory / f"{name.split('.')[0]}.py"
            if sibling.is_file():
                found.add(sibling)
    return found


def test_the_build_imports_no_tools_or_test_module():
    """No Python module the build hashes (`pipeline_code_paths`) imports a tools/ or test/ module by bare name, at any nesting and including `if TYPE_CHECKING:` blocks. Such a module would run in the build while an edit to it moved no stamp, since `pipeline_code_paths` and `table_code_paths` hash engine/pipeline whole and nothing else of the repository's Python but the pin checker's runner."""
    build_code = [path for path in fingerprint.pipeline_code_paths(REPO_ROOT) if path.suffix == ".py"]
    assert build_code, "pipeline_code_paths holds no Python file; the trees moved"
    reached = sorted(
        f"{path.relative_to(REPO_ROOT).as_posix()} -> {sibling.relative_to(REPO_ROOT).as_posix()}"
        for path in build_code
        for sibling in _siblings(path, (TOOLS, TEST_DIR))
    )
    assert reached == [], (
        f"the build imports tools/ or test/ modules by bare name: {', '.join(reached)}. "
        "An edit to one of them would change the font while no stamp moves; the module belongs under engine/pipeline."
    )


def test_the_corpus_build_reaches_no_tools_or_test_module():
    """engine/test_review_code_closure.py's walk follows only package imports, so no Python module the review corpus build runs may import a tools/ or test/ module by bare name. Otherwise an edit to such a module could change a unit without restamping the corpus."""
    corpus_code = [path for path in reachable_modules(CORPUS_ENTRY_MODULES).values() if path.suffix == ".py"]
    assert corpus_code, "the walk from the corpus build found no Python file; the entry point moved"
    reached = sorted(
        f"{path.relative_to(REPO_ROOT).as_posix()} -> {sibling.relative_to(REPO_ROOT).as_posix()}"
        for path in corpus_code
        for sibling in _siblings(path, (TOOLS, TEST_DIR))
    )
    assert reached == [], (
        f"the corpus build imports tools/ or test/ modules by bare name: {', '.join(reached)}. "
        "An edit to one of them could change a unit without restamping the corpus."
    )


def test_the_font_compile_is_in_both_the_run_record_and_the_tables_stamp():
    """The compile is on the build side, so its boundary and the crate's compile modules belong in `table_code_paths` as well as `pipeline_code_paths`. A font-compile module left out of `table_code_paths` would let a serialized enumeration pass as current after its sources changed."""
    crate = REPO_ROOT / "engine" / "build-rs" / "src"
    paths = {PIPELINE / "compile_exec.py"} | {
        crate / name for name in ("compile.rs", "assembly.rs", "departure.rs")
    }
    assert all(path.is_file() for path in paths)
    assert paths <= set(fingerprint.pipeline_code_paths(REPO_ROOT))
    assert paths <= set(fingerprint.table_code_paths(REPO_ROOT))


def test_every_roster_entry_is_a_pipeline_module_on_disk():
    pipeline_code = set(fingerprint.pipeline_code_paths(REPO_ROOT))
    missing = sorted(
        str(path.relative_to(REPO_ROOT))
        for path in fingerprint.gate_side_paths(REPO_ROOT)
        if path not in pipeline_code or not path.is_file()
    )
    assert (
        missing == []
    ), f"the gate-side code names files that are not in pipeline_code_paths on disk: {', '.join(missing)}"


def test_table_code_paths_is_pipeline_code_minus_exactly_the_roster():
    pipeline_code = set(fingerprint.pipeline_code_paths(REPO_ROOT))
    table_code = set(fingerprint.table_code_paths(REPO_ROOT))
    assert table_code <= pipeline_code
    assert pipeline_code - table_code == fingerprint.gate_side_paths(REPO_ROOT)
    assert PIPELINE / "conform.py" in table_code, "the conformance sweep is still stamped"
    assert PIPELINE / "run_build.py" in table_code, "the driver is still stamped"


def test_no_build_side_module_reaches_the_gate_side():
    gate_side = _gate_side_paths() | {BINARY_LEAF}
    offenders: list[str] = []
    walked = 0
    for path in _build_side_paths():
        reached = set(reachable_modules((_module_name(path),)).values())
        walked += 1
        for hit in sorted(reached & gate_side):
            offenders.append(f"{path.relative_to(REPO_ROOT)} -> {hit.relative_to(REPO_ROOT)}")
    assert walked > 0, "the walk found nothing; table_code_paths moved"
    assert offenders == [], (
        "these build-side modules import a gate-side module, so an edit there could change a table or the font "
        "while the enumeration's stamp stays put: "
        + "; ".join(offenders)
        + ". Either the import has to go, or the "
        "module has to leave GATE_SIDE_CODE_MODULES in engine/pipeline/fingerprint.py."
    )


def _gate_side_bindings(tree: ast.Module) -> set[str]:
    """Return every name the driver binds to a gate-side module or to something imported from one, including names bound by function-local imports."""
    gate_side_modules = {_module_name(path) for path in _gate_side_paths()}
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in gate_side_modules:
                    bound.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                if node.module in gate_side_modules or f"{node.module}.{alias.name}" in gate_side_modules:
                    bound.add(alias.asname or alias.name)
    return bound


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return None if head is None else f"{head}.{node.attr}"
    return None


def _build_entry_reach(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Return the module-level functions `run` calls, transitively, and every dotted name any of them mentions."""
    functions = {
        node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert (
        BUILD_ENTRY in functions
    ), f"{BUILD_DRIVER.name} no longer defines {BUILD_ENTRY}; BUILD_ENTRY names the wrong function"
    reached: set[str] = set()
    mentioned: set[str] = set()
    queue = [BUILD_ENTRY]
    while queue:
        name = queue.pop()
        if name in reached:
            continue
        reached.add(name)
        for node in ast.walk(functions[name]):
            dotted = _dotted(node)
            if dotted is None:
                continue
            mentioned.add(dotted)
            head = dotted.split(".")[0]
            if head in functions and head not in reached:
                queue.append(head)
    return reached, mentioned


def test_the_build_entry_never_names_the_gate_side():
    tree = ast.parse(BUILD_DRIVER.read_text(encoding="utf-8"))
    bindings = _gate_side_bindings(tree)
    assert (
        bindings
    ), f"{BUILD_DRIVER.name} binds no gate-side name, so this check would be vacuous; the driver stopped importing the gates it runs"
    reached, mentioned = _build_entry_reach(tree)
    assert "build_tables" in reached, "the walk from `run` never reached build_tables; the build entry moved"
    assert (
        "_run_glyph_chain" in reached
    ), "the walk from `run` never reached _run_glyph_chain; what a build does once its tables are written has to stay inside this walk"
    offenders = sorted(name for name in mentioned if name.split(".")[0] in bindings)
    assert offenders == [], (
        f"the build entry `{BUILD_ENTRY}` reaches the gate side through {', '.join(offenders)} (via "
        f"{', '.join(sorted(reached))}), so a gate-side edit could move a table or the font while the "
        "enumeration's stamp stays put"
    )


def test_every_roster_entry_is_reached_from_the_driver():
    """Every entry on the list is a module the driver reaches, so the list names only modules the gates run. An extra entry causes no wrong result, but it excludes from the stamp a module that no gate runs."""
    reached = set(reachable_modules((_module_name(BUILD_DRIVER),)).values())
    strays = sorted(str(path.relative_to(REPO_ROOT)) for path in _gate_side_paths() if path not in reached)
    assert (
        strays == []
    ), f"named in GATE_SIDE_CODE_MODULES but unreachable from {BUILD_DRIVER.name}: {', '.join(strays)}"


def test_the_kern_inventory_s_position_check_is_gate_side():
    """The build's gates run the kern inventory's position check (`run_build_gates.kern_inventory_check_failure`) through engine/tools/check_inventory_exec.py in the sweep crate's `check-inventory`, so both are gate-side as the pin checker's runner and files are: in the run_build key's code and out of the tables' stamp, so an edit to either plans a gates-only rerun, which runs the check again, and no build-side module reaches the runner."""
    from engine.tools import artifact_cycle

    code = set(fingerprint.pipeline_code_paths(REPO_ROOT))
    table_code = set(fingerprint.table_code_paths(REPO_ROOT))
    for label in ("engine/tools/check_inventory_exec.py", "engine/sweep-rs/src/check_inventory.rs"):
        assert REPO_ROOT / label in code, label
        assert REPO_ROOT / label not in table_code, label
        assert artifact_cycle.gate_side_label(label), label
    assert "engine.tools.check_inventory_exec" in reachable_modules(("engine.pipeline.run_build_gates",))


def test_the_pipeline_code_holds_exactly_the_gate_side_tools_modules():
    """The engine/tools modules `fingerprint.pipeline_code_paths` hashes are exactly the gate-side ones (`GATE_SIDE_CODE_MODULES` under engine/tools), each once. A tools module listed in `pipeline_code_paths` alone would be hashed into the tables' stamp, so an edit to a gate's runner would force a table build; one listed in `GATE_SIDE_CODE_MODULES` alone would be in no run_build key, so an edit to it would rerun no gate."""
    tools = REPO_ROOT / "engine" / "tools"
    hashed = [path for path in fingerprint.pipeline_code_paths(REPO_ROOT) if path.parent == tools]
    assert len(hashed) == len(set(hashed)), "a tools module hashed twice"
    gate_side = {
        REPO_ROOT / module
        for module in fingerprint.GATE_SIDE_CODE_MODULES
        if module.startswith("engine/tools/")
    }
    assert set(hashed) == gate_side, (
        f"hashed but not gate-side: {sorted(p.name for p in set(hashed) - gate_side)}; "
        f"gate-side but not hashed: {sorted(p.name for p in gate_side - set(hashed))}"
    )
    assert {path for path in fingerprint.gate_side_paths(REPO_ROOT) if path.parent == tools} == gate_side


def test_the_gate_side_crate_files_are_the_pin_checkers_closure():
    """The gate-side crate (`fingerprint.GATE_SIDE_CRATE`) is the crate whose binary the build-and-spawn leaf builds, which the driver reaches through the pin gate's runner, and its gate-side files (`fingerprint.PIN_CHECKER_FILES`) are its manifest, lock, build script and `main.rs` beside exactly the modules the checker's subcommands reach (`checker_module_closure`): a new `use crate::…` in the checker of a module the list leaves out fails here, as does a module the list names that the checker no longer reaches. The one file the checker's sources include (`EMBEDDED_MAP`) is one the run_build key hashes as font data."""
    from engine.tools import sweep_binary

    reached = set(reachable_modules((_module_name(BUILD_DRIVER),)))
    assert {"engine.tools.pins_exec", "engine.tools.sweep_binary"} <= reached
    assert sweep_binary.MANIFEST == REPO_ROOT / fingerprint.GATE_SIDE_CRATE / "Cargo.toml"
    expected = {"Cargo.toml", "Cargo.lock", "build.rs", "src/main.rs"} | {
        f"src/{module}.rs" for module in checker_module_closure()
    }
    assert set(fingerprint.PIN_CHECKER_FILES) == expected
    assert (
        set(fingerprint.pin_checker_paths(REPO_ROOT)) | set(fingerprint.sweep_facts_paths(REPO_ROOT))
        == fingerprint.gate_side_paths(REPO_ROOT) - _gate_side_paths()
    )
    assert all(path.is_file() for path in fingerprint.pin_checker_paths(REPO_ROOT))
    assert "review_scan" not in checker_module_closure()
    assert REPO_ROOT / EMBEDDED_MAP[1] in fingerprint.font_data_paths(REPO_ROOT)


def _table_build_reach() -> tuple[set[Path], set[str]]:
    """Return the files `TABLE_BUILD_ENTRY_MODULES` import transitively, without packages' empty `__init__.py`, and the members of `WIDTH_AND_TELEMETRY_MODULES` the walk reached and stopped at."""
    seen: dict[str, Path] = {}
    stopped: set[str] = set()
    queue: list[str] = list(TABLE_BUILD_ENTRY_MODULES)
    while queue:
        module = queue.pop()
        if module in WIDTH_AND_TELEMETRY_MODULES:
            stopped.add(module)
            continue
        if module in seen:
            continue
        path = _module_path(module)
        if path is None:
            continue
        seen[module] = path
        queue.extend(_imports(path))
    return {path for path in seen.values() if path.name != "__init__.py"}, stopped


def test_the_table_build_roster_is_the_import_closure_of_the_crate_driver_and_the_dump_writer():
    """The modules `run_build.TABLE_BUILD_CODE_MODULES` names are exactly the ones the crate driver and the spec dump's writer reach, outside the stop-set, and every module the walk stops at imports only other members of it."""
    reached, stopped = _table_build_reach()
    assert (
        PIPELINE / "kernel_io.py" in reached
    ), "the walk found nothing; the crate driver or the dump writer moved"
    named = {REPO_ROOT / relative for relative in run_build.TABLE_BUILD_CODE_MODULES}
    missing = sorted(path.relative_to(REPO_ROOT).as_posix() for path in reached - named)
    assert missing == [], (
        f"the crate driver or the spec dump's writer reaches modules TABLE_BUILD_CODE_MODULES does not name: {', '.join(missing)}. "
        "An edit to one could change what the crate reads while the structure stamp and `code` hold, so two builds of "
        "different inputs would pair as the same. Add each to TABLE_BUILD_CODE_MODULES in engine/pipeline/run_build.py, or move the code out of reach."
    )
    strays = sorted(
        relative for relative in run_build.TABLE_BUILD_CODE_MODULES if REPO_ROOT / relative not in reached
    )
    assert strays == [], (
        f"named in TABLE_BUILD_CODE_MODULES but unreachable from {', '.join(TABLE_BUILD_ENTRY_MODULES)}, so an edit to "
        f"one moves the structure stamp and `code` although the crate cannot see it: {', '.join(strays)}"
    )
    queue = sorted(stopped)
    checked: set[str] = set()
    while queue:
        module = queue.pop()
        if module in checked:
            continue
        checked.add(module)
        path = _module_path(module)
        assert path is not None, f"{module} is in WIDTH_AND_TELEMETRY_MODULES but is not on disk"
        onward = {name for name in _imports(path) if _module_path(name) is not None}
        outside = sorted(onward - WIDTH_AND_TELEMETRY_MODULES)
        assert outside == [], (
            f"the walk from {', '.join(TABLE_BUILD_ENTRY_MODULES)} stops at {module}, which imports {', '.join(outside)} "
            "outside WIDTH_AND_TELEMETRY_MODULES, so neither the structure stamp nor `code` hashes that code although the table build runs it."
        )
        queue.extend(onward)


def test_the_table_build_code_is_the_whole_crate_and_the_roster_on_disk():
    """`run_build.table_build_code_paths` is the crate's manifest, lock and every Rust source, plus the modules the roster names, and every one of them is on disk, because `fingerprint.hash_paths` skips a missing file and a renamed module would drop out of the structure stamp and the record's `code` without a failure."""
    kernel = REPO_ROOT / "engine" / "kernel-rs"
    paths = run_build.table_build_code_paths(REPO_ROOT)
    assert set(paths) == {
        kernel / "Cargo.toml",
        kernel / "Cargo.lock",
        *(kernel / "src").rglob("*.rs"),
        *(REPO_ROOT / relative for relative in run_build.TABLE_BUILD_CODE_MODULES),
    }
    missing = sorted(path.relative_to(REPO_ROOT).as_posix() for path in paths if not path.is_file())
    assert missing == [], f"the table build's code names files that are not there: {', '.join(missing)}"


BUILD_CRATE_SOURCES = REPO_ROOT / "engine" / "build-rs" / "src"
# The crate roots: the module each crate's `crate::` names, by the stem of its file.
BUILD_CRATE_ROOT = "main"
SPEC_CRATE_ROOT = "lib"
# A Rust comment, string, byte string, C string, raw string or character literal: what a source's text holds that is not its code. A lifetime (`'a`) is none, since no quote closes it.
_NOT_CODE = re.compile(
    r"""//[^\n]*
    |/\*.*?\*/
    |\b(?:b|c)?r(?P<hashes>\#*)"(?:.*?)"(?P=hashes)
    |"(?:[^"\\]|\\.)*"
    |'(?:[^'\\\n]|\\(?:u\{[0-9a-fA-F_]+\}|x[0-9a-fA-F]{2}|.))'""",
    re.S | re.X,
)
_CRATE_TESTS = re.compile(r"^#\[cfg\(test\)\]\nmod tests \{", re.M)
# What brings in what a path does not name: a macro's body, an included file, as code, text or bytes, and a module in a file of another name.
_UNREAD_FORM = re.compile(r"\bmacro_rules\s*!|\binclude(?:_str|_bytes)?\s*!|#\s*!?\[[^\]]*\bpath\s*=")


def _blank(text: str) -> str:
    """Spaces in place of `text`, its line breaks kept, so what surrounds it keeps its offset and its line."""
    return re.sub(r"[^\n]", " ", text)


def _closing_brace(code: str, at: int) -> int:
    """The offset of the brace that closes the one at `code[at]`, in code whose comments and literals are blanked."""
    depth = 0
    for brace in re.compile(r"[{}]").finditer(code, at):
        depth += 1 if brace.group() == "{" else -1
        if depth == 0:
            return brace.start()
    raise AssertionError(f"the brace that opens at `{code[max(0, at - 40) : at + 1].strip()}` is not closed")


def _code_text(text: str) -> str:
    """The code of a Rust source's `text`: its comments, its string and character literals and its test module (`#[cfg(test)]` and `mod tests { … }` at the start of their lines, to the brace that closes it) blanked, every other character at its own offset, code after the test module among them. Fails on a form that brings in what no path names (`_UNREAD_FORM`), and on a block comment that holds another."""

    def blanked(found: re.Match[str]) -> str:
        nested = found.group().startswith("/*") and "/*" in found.group()[2:]
        assert not nested, f"a block comment holds another, which this does not read: `{found.group()[:60]}`"
        return _blank(found.group())

    code = _NOT_CODE.sub(blanked, text)
    while (tests := _CRATE_TESTS.search(code)) is not None:
        end = _closing_brace(code, tests.end() - 1) + 1
        code = code[: tests.start()] + _blank(code[tests.start() : end]) + code[end:]
    unread = _UNREAD_FORM.search(code)
    assert unread is None, f"`{unread.group()}` brings in what no path names"
    return code


def _code_of(path: Path) -> str:
    """A source file's code (`_code_text`)."""
    return _code_text(path.read_text(encoding="utf-8"))


def _assert_only_in_paths(code: str, root: str) -> None:
    """Hold every `root` in `code` (`crate`, `super` or a crate's name) to the start of a `root::` path or a `pub(root)`, so nothing names the module or crate another way: `use crate as other;`, `use super::super as other;` and `extern crate other;` give it a name whose paths no reader here would follow."""
    for found in re.finditer(rf"\b{root}\b(?!::)", code):
        assert (
            code[max(0, found.start() - 4) : found.end() + 1] == f"pub({root})"
        ), f"a `{root}` is of no form this reads: `{code[max(0, found.start() - 20) : found.end() + 20].strip()}`"


def _group_members(text: str, at: int) -> tuple[list[str], int]:
    """The members of the `{…}` group of a use tree that opens at `text[at]`, split at its own commas, each without the comment that ends its line, and the offset past the brace that closes it, wherever in the text that is: rustfmt writes a long group a member to a line."""
    assert text[at] == "{"
    depth, start, members = 0, at + 1, []
    for position in range(at, len(text)):
        if text[position] == "{":
            depth += 1
        elif text[position] == "}":
            depth -= 1
        if depth == 0 or (depth == 1 and text[position] == ","):
            members.append(re.sub(r"//[^\n]*", "", text[start:position]).strip())
            start = position + 1
        if depth == 0:
            return [member for member in members if member], position + 1
    raise AssertionError(f"the group that opens at `{text[at : at + 40]}` is not closed")


_NAME_OR_GLOB = re.compile(r"\w+|\*")


def _paths_named(code: str, root: str) -> set[str]:
    """The modules `code` names through `root::` paths: `root::name…`, and the first segment of each member of a `root::{…}` group, on one line or many, a member's own nested group left unread, since its first segment names the module. Fails on a `root::` followed by anything else, on a member that starts with no name, and on a `root` that starts no path, an alias of it (`use crate as other;`) among them (`_assert_only_in_paths`), so no path is passed over unread."""
    _assert_only_in_paths(code, root)
    named: set[str] = set()
    for found in re.finditer(rf"\b{root}::", code):
        at = found.end()
        members, _end = _group_members(code, at) if code.startswith("{", at) else ([code[at : at + 80]], at)
        for member in members:
            first = re.match(r"\w+", member)
            assert first is not None, f"a `{root}::` path is of no form this reads: `{root}::{member[:60]}`"
            named.add(first.group())
    return named


_INLINE_MODULE = re.compile(r"\bmod\s+\w+\s*\{")
_SUPER_HEAD = re.compile(r"(?<![\w:])(?:self::)*(?=super::)")
# What stands for an inline module of a file in the module path a `super::` chain steps up.
_INLINE = "{inline}"


def _inline_modules(code: str) -> list[tuple[int, int]]:
    """The offsets of the braces that open and close each inline module of `code` (`mod name { … }`), which is code as `_code_text` gives it."""
    return [
        (found.end() - 1, _closing_brace(code, found.end() - 1)) for found in _INLINE_MODULE.finditer(code)
    ]


def _super_references(module: str, code: str, root: str, is_module: Callable[[str], bool]) -> set[str]:
    """The modules `code`, the source of `module`, names through `super::` paths, as `_crate_closure` names a module: `a/b` for the module `b` that the module `a` declares, and `root` for the crate root. Each `super::` steps one module up from where the path is written, an inline module of the file (`mod name { … }`, to the brace that closes it, whatever stands beside either brace) counting as a step, so a chain that stays inside the file names nothing; a `self::` before a step changes nothing. The name after the chain is the module of that name under the one reached when `is_module` says the crate holds it, and otherwise an item of the module reached, which is then the one named; `*` and `self` name the module reached; and a `{…}` group, on one line or many, names what each of its members names from the module reached, a member that steps further up (`super::{super::name, …}`) among them. `code` is a source's code as `_code_text` gives it, so each of its braces is one of the code's. Fails on a chain that steps above the crate root, on an inline module that is not closed, on a `super` that starts no path, an alias of it (`use super::super as other;`) among them (`_assert_only_in_paths`), and when a `super::` in the code is part of no path this resolved (a `super::` that follows a name in its path, say), so a form it does not read hides no module."""
    _assert_only_in_paths(code, "super")
    parts = [] if module == root else module.split("/")
    named: set[str] = set()
    resolved = 0

    def resolve(reached: list[str], tree: str) -> None:
        nonlocal resolved
        tree = tree.strip()
        while tree.startswith(("self::", "super::")):
            if tree.startswith("super::"):
                assert reached, f"{module}: a `super::` path steps above the crate root"
                reached = reached[:-1]
                resolved += 1
            tree = tree.split("::", 1)[1].lstrip()
        if tree.startswith("{"):
            for member in _group_members(tree, 0)[0]:
                resolve(reached, member)
            return
        first = _NAME_OR_GLOB.match(tree)
        assert first is not None, f"{module}: a `super::` path is of no form this reads: `{tree[:60]}`"
        if len(reached) >= len(parts):
            return
        under = "/".join([*reached, first.group()])
        if first.group() not in ("*", "self") and is_module(under):
            named.add(under)
        else:
            named.add("/".join(reached) or root)

    inline = _inline_modules(code)
    position = 0
    while (found := _SUPER_HEAD.search(code, position)) is not None:
        end = found.end()
        while code.startswith("super::", end):
            end += len("super::")
        if code.startswith("{", end):
            _members, end = _group_members(code, end)
        else:
            target = _NAME_OR_GLOB.match(code, end)
            assert (
                target is not None
            ), f"{module}: a `super::` path is of no form this reads: `{code[end : end + 60]}`"
            end = target.end()
        depth = sum(opened < found.start() < closed for opened, closed in inline)
        resolve(parts + [_INLINE] * depth, code[found.end() : end])
        position = end
    written = [
        number for number, line in enumerate(code.splitlines(), 1) if re.search(r"(?<!\w)super::", line)
    ]
    assert resolved == len(re.findall(r"(?<!\w)super::", code)), (
        f"{module}: {len(re.findall(r'(?<!\w)super::', code))} `super::` are written (on lines {written} of its code) and "
        f"{resolved} are part of a path this resolved; the rest are of a form this does not read"
    )
    return named


_CRATE_SUBMODULE = re.compile(
    r"(^#\[cfg\(test\)\]\n[ \t]*(?:pub(?:\([^)]*\))?[ \t]+)?)?\bmod\s+(\w+)\s*;", re.M
)


def _submodules_declared(code: str) -> set[str]:
    """The modules `code`, a source's code as `_code_text` gives it, declares under itself (`mod name;`), but those it declares for its tests alone (`#[cfg(test)]` on the line before). Fails on one declared inside an inline module, whose file is under that module's name, and on a `mod` that opens no inline module and declares none."""
    declared = list(_CRATE_SUBMODULE.finditer(code))
    inline = _inline_modules(code)
    for found in declared:
        assert not any(
            opened < found.start() < closed for opened, closed in inline
        ), f"`mod {found.group(2)};` is declared inside an inline module, which this does not read"
    written = len(re.findall(r"\bmod\b", code))
    assert written == len(declared) + len(
        inline
    ), f"{written} `mod` are written and {len(declared) + len(inline)} declare a module in a form this reads"
    return {found.group(2) for found in declared if not found.group(1)}


def _crate_submodules(path: Path) -> set[str]:
    """The modules a source file declares under itself (`_submodules_declared`)."""
    return _submodules_declared(_code_of(path))


def _module_closure(sources: Path, entries: Iterable[str], root: str) -> set[str]:
    """The modules of the crate under `sources` that `entries` reach outside their tests, transitively, themselves among them, each named `a/b` for the module `b` that the module `a` declares and `root` for the crate root: the modules a reached file names through `crate::` and `super::` paths (`_paths_named`, `_super_references`), a name the crate root holds as no module being an item of the root, and so the root; and the modules it declares (`mod name;`), each `<module>/<name>.rs`, or `<name>.rs` under the root, which it compiles in whether or not a path names them."""

    def is_module(module: str) -> bool:
        assert not (
            sources / module / "mod.rs"
        ).exists(), f"{module} is a `mod.rs` module, which this walk does not read"
        return (sources / f"{module}.rs").is_file()

    reached: set[str] = set()
    pending = list(entries)
    while pending:
        module = pending.pop()
        if module in reached:
            continue
        reached.add(module)
        path = sources / f"{module}.rs"
        assert (
            path.is_file()
        ), f"crate::{module.replace('/', '::')} names no single-file module under {sources}"
        code = _code_of(path)
        pending.extend(name if is_module(name) else root for name in _paths_named(code, "crate"))
        pending.extend(_super_references(module, code, root, is_module))
        prefix = "" if module == root else f"{module}/"
        pending.extend(f"{prefix}{name}" for name in _submodules_declared(code))
    return reached


def _crate_closure(entry: str) -> set[str]:
    """The build crate's sources `entry`'s module reaches (`_module_closure`), as repo-relative paths; `BUILD_CRATE_ROOT` names the binary's entry, whose closure is the crate but for what it declares for its tests alone."""
    return {
        f"engine/build-rs/src/{module}.rs"
        for module in _module_closure(BUILD_CRATE_SOURCES, [entry], BUILD_CRATE_ROOT)
    }


def test_a_source_s_code_is_read_without_its_tests_comments_and_literals():
    """`_code_text` blanks comments, string and character literals and the test module, each to its own end, and keeps every other character at its offset: code after the test module is read, a brace or a path in a literal or a comment is not, and a lifetime opens no literal. It fails on a form that brings in what no path names, on a block comment inside another, and on a test module no brace closes."""
    source = (
        "use crate::text; // not `crate::font_data`\n"
        "/* nor crate::font_data:\n   { */\n"
        'const HELD: [&str; 3] = ["crate::font_data \\" {", r#"super::a "{"#, b"}"];\n'
        "fn at<'a>(brace: &'a str) -> char { '{' }\n"
        "const MARKS: [char; 4] = ['\\'', '\\\\', '\\u{7b}', '\"'];\n"
        "#[cfg(test)]\nmod tests {\n    use crate::font_data;\n    const OPEN: char = '{';\n    mod deeper {\n    }\n}\n"
        "fn after() { crate::assembly::at(1) }\n"
    )
    code = _code_text(source)
    assert len(code) == len(source) and code.count("\n") == source.count("\n")
    assert _paths_named(code, "crate") == {"text", "assembly"}
    assert code.count("{") == code.count("}") == 2
    assert "&'a str" in code and "tests" not in code and "super" not in code
    for unread in (
        "macro_rules! held { () => {} }",
        'include!("held.rs");',
        'const HELD: &str = include_str!("held.json");',
        'const HELD: &[u8] = include_bytes!("held.bin");',
        '#[path = "held.rs"]\nmod other;',
        '#[cfg_attr(unix, path = "held.rs")]\nmod other;',
    ):
        with pytest.raises(AssertionError, match="brings in what no path names"):
            _code_text(unread)
    with pytest.raises(AssertionError, match="a block comment holds another"):
        _code_text("/* one /* two */ */")
    with pytest.raises(AssertionError, match="is not closed"):
        _code_text("#[cfg(test)]\nmod tests {\n    fn held() {\n}\n")


def test_an_alias_of_a_crate_or_a_module_above_is_refused():
    """A `crate`, a `super` or a crate's name that starts no path of its own names a module under another name, which no path reader follows, so each reader fails on it; `pub(crate)` and `pub(super)` name none."""
    for alias in (
        "use crate as compiler;",
        "use {crate as compiler};",
        "extern crate self as compiler;",
        "use crate ::font_data::at;",
    ):
        with pytest.raises(AssertionError, match="a `crate` is of no form this reads"):
            _paths_named(alias, "crate")
    for alias in ("use ams_spec as loader;", "extern crate ams_spec;"):
        with pytest.raises(AssertionError, match="a `ams_spec` is of no form this reads"):
            _paths_named(alias, "ams_spec")
    for alias in (
        "use super as compiler;",
        "use super::super as compiler;",
        "use super::{super as compiler};",
    ):
        with pytest.raises(AssertionError, match="a `super` is of no form this reads"):
            _super_references("readback_intent/senior", alias, "main", {"font_data"}.__contains__)
    held = "pub(crate) fn one() {}\npub(super) fn two() {}"
    assert _paths_named(held, "crate") == set()
    assert _super_references("readback_intent/senior", held, "main", {"font_data"}.__contains__) == set()


def test_a_source_declares_its_submodules_in_forms_the_walk_reads():
    """`_submodules_declared` reads each `mod name;` wherever it stands on its line but the ones declared for tests alone, passes over an inline module, and fails on one declared inside an inline module and on a `mod` of another form."""
    code = (
        "mod one;\npub(crate) mod two; mod three;\n#[cfg(test)]\nmod fixture;\nmod inline { fn held() {} }\n"
    )
    assert _submodules_declared(code) == {"one", "two", "three"}
    with pytest.raises(AssertionError, match="is declared inside an inline module"):
        _submodules_declared("mod inline { mod deeper; }")
    with pytest.raises(AssertionError, match="declare a module in a form this reads"):
        _submodules_declared("mod r#fn;")


def test_a_super_path_names_the_module_it_reaches():
    """`_super_references` resolves each `super::` chain from the module it is written in: to a sibling or an ancestor's sibling when the crate holds that module, to the module reached when the name is an item of it, to each member of a group, on one line or wrapped over many, a member that steps further up among them, through a `self::` before it, to nothing when the chain stays inside the file's inline modules, and never for `pub(super)`. It fails on a chain above the crate root and on a `super::` it does not resolve."""
    held = {"assembly", "font_data", "readback_intent", "readback_intent/sources", "readback_intent/senior"}

    def named(module: str, code: str) -> set[str]:
        return _super_references(module, code, "main", held.__contains__)

    assert named("readback_intent", "use super::font_data::resolve_codepoint;") == {"font_data"}
    assert named("readback_intent/senior", "use super::super::assembly::Variant;") == {"assembly"}
    assert named("readback_intent/senior", "use super::sources::{Advance, Bitmap};") == {
        "readback_intent/sources"
    }
    assert named("readback_intent/senior", "use super::{sources::Advance, RawIntent, self};") == {
        "readback_intent/sources",
        "readback_intent",
    }
    assert named("readback_intent/senior", "use super::*;\nlet held = super::super::font_data::at(1);") == {
        "readback_intent",
        "font_data",
    }
    assert named("readback_intent", "    super::usage()") == {"main"}
    assert named("main", "use crate::readback;") == set()
    wrapped = "use super::super::{\n    assembly::Variant,\n    font_data::GlyphDef, // the compile's\n};\n"
    assert named("readback_intent/senior", wrapped) == {"assembly", "font_data"}
    assert named("readback_intent", "use self::super::font_data::resolve_codepoint;") == {"font_data"}
    nested = "use super::{super::assembly::Variant, sources::{Advance, Bitmap}, self::super::font_data};"
    assert named("readback_intent/senior", nested) == {"assembly", "readback_intent/sources", "font_data"}
    assert named(
        "readback_intent/senior", "use super::{\n    super::{assembly, font_data::{self, at}},\n};"
    ) == {
        "assembly",
        "font_data",
    }
    inline = "mod reader {\n    use super::{Labels, Rule};\n    mod deeper {\n        use super::super::Shipping;\n        use super::super::super::{\n            font_data::at,\n        };\n    }\n}\nuse super::assembly;\n"
    assert named("readback_intent", inline) == {"font_data", "assembly"}
    commented = _code_text(
        "mod planted {\n    pub fn held() {}\n} // planted\nuse super::super::font_data::at;\nmod one { use super::super::super::assembly::at; } /* one */\n"
    )
    assert named("readback_intent/senior", commented) == {"font_data", "assembly"}
    with pytest.raises(AssertionError, match="is not closed"):
        named("readback_intent/senior", "mod planted {\n    use super::super::super::assembly;\n")
    assert named("readback_intent", "pub(super) fn held() {}\nlet supervisor::x = 1;") == set()
    with pytest.raises(AssertionError, match="steps above the crate root"):
        named("readback_intent", "use super::super::assembly;")
    with pytest.raises(AssertionError, match="steps above the crate root"):
        named("readback_intent", "use super::{super::assembly::Variant};")
    for unread in (
        "use crate::readback_intent::super::font_data::at;",
        "use super::sources::super::super::assembly;",
        "use super::{sources::{super::super::assembly}};",
    ):
        with pytest.raises(AssertionError, match="are part of a path this resolved"):
            named("readback_intent/senior", unread)
    with pytest.raises(AssertionError, match="is of no form this reads"):
        named("readback_intent/senior", "let held = super::<Advance>::new();")


def test_a_crate_path_names_its_first_module_in_a_group_of_any_shape():
    """`_paths_named` reads `root::name…` and each member of a `root::{…}` group, wrapped over lines or holding groups of its own, and fails on a path of another form."""
    assert _paths_named(
        "use crate::readback::{fields, text};\nlet held = crate::pyjson::compact(&x);", "crate"
    ) == {
        "readback",
        "pyjson",
    }
    wrapped = "use crate::{\n    font_data::{GlyphDef, Metadata}, // the compile's\n    assembly as laid,\n    outline,\n};\n"
    assert _paths_named(wrapped, "crate") == {"font_data", "assembly", "outline"}
    assert _paths_named("use ams_spec::yaml::{Node, NodeData};\npub(crate) fn held() {}", "ams_spec") == {
        "yaml"
    }
    assert _paths_named("pub(crate) fn held() {}\nlet my_crate::x = 1;", "crate") == set()
    for unread in ("use crate::*;", "use crate::{*, readback};"):
        with pytest.raises(AssertionError, match="is of no form this reads"):
            _paths_named(unread, "crate")


def test_the_binary_s_entry_reaches_the_whole_crate_but_its_test_fixture():
    """The crate root's closure is every source of the crate but the module it declares for its tests alone: its `mod name;` lines name siblings, `<name>.rs`, where another module's name `<module>/<name>.rs`."""
    every = {path.relative_to(REPO_ROOT).as_posix() for path in BUILD_CRATE_SOURCES.rglob("*.rs")}
    assert _crate_closure(BUILD_CRATE_ROOT) == every - {"engine/build-rs/src/fixture.rs"}


def test_the_glyph_chain_s_crate_roster_is_its_module_closure():
    closure = _crate_closure("glyph_chain")
    assert set(GLYPH_CHAIN_CRATE_FILES) == closure, (
        f"missing {sorted(closure - set(GLYPH_CHAIN_CRATE_FILES))}, "
        f"beyond the closure {sorted(set(GLYPH_CHAIN_CRATE_FILES) - closure)}"
    )
    assert len(GLYPH_CHAIN_CRATE_FILES) == len(set(GLYPH_CHAIN_CRATE_FILES))


SPEC_CRATE_SOURCES = REPO_ROOT / "engine" / "spec-rs" / "src"


def _spec_closure(build_files: set[str]) -> set[str]:
    """The spec crate's sources the build crate's files `build_files` reach: the crate root, the modules they name through `ams_spec::` paths, and those modules' closure in the spec crate (`_module_closure`), as repo-relative paths."""
    named = {
        module for path in build_files for module in _paths_named(_code_of(REPO_ROOT / path), "ams_spec")
    }
    reached = _module_closure(SPEC_CRATE_SOURCES, named, SPEC_CRATE_ROOT)
    return {f"engine/spec-rs/src/{module}.rs" for module in reached | {SPEC_CRATE_ROOT}}


def test_the_compile_s_spec_crate_roster_is_what_the_glyph_chain_reaches():
    """The conformance and deep-sweep keys hash the spec crate's modules the compile reads the glyph files through (`artifact_cycle.SPEC_CRATE_COMPILE_FILES`): exactly the spec crate's closure of the glyph chain's `ams_spec::` paths, with the crate root."""
    closure = _spec_closure(set(GLYPH_CHAIN_CRATE_FILES))
    assert set(SPEC_CRATE_COMPILE_FILES) == closure, (
        f"missing {sorted(closure - set(SPEC_CRATE_COMPILE_FILES))}, "
        f"beyond the closure {sorted(set(SPEC_CRATE_COMPILE_FILES) - closure)}"
    )
    assert "engine/spec-rs/src/yaml.rs" in closure


def test_the_binary_s_entry_writes_the_compile_s_files_and_is_in_the_compile_key():
    """The binary's entry runs the glyph chain and writes the files the chain compiles, which no crate module's closure reaches, so the conformance and deep-sweep keys hash it beside the roster."""
    code = _code_of(REPO_ROOT / BUILD_CRATE_ENTRY)
    assert "glyph_chain::run(" in code and "compile::write_files(" in code
    assert BUILD_CRATE_ENTRY not in GLYPH_CHAIN_CRATE_FILES
    assert {BUILD_CRATE_ENTRY, *GLYPH_CHAIN_CRATE_FILES, *SPEC_CRATE_COMPILE_FILES} <= set(COMPILE_CODE_FILES)


def test_the_namer_dot_s_drawings_come_from_a_module_in_the_compile_key():
    """Both Seniors draw the namer dot from the records the request carries, which `glyph_chain_exec.namer_dot_glyphs` makes and every run is handed, so the module it is written in is in the conformance and deep-sweep keys, and run_build.py, which is not, makes none of its own."""
    module = Path(inspect.getfile(glyph_chain_exec.namer_dot_glyphs)).relative_to(REPO_ROOT)
    assert module.as_posix() in COMPILE_CODE_FILES
    handed = [
        keyword.value
        for node in ast.walk(ast.parse((REPO_ROOT / "engine/pipeline/run_build.py").read_text()))
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "namer_dots"
    ]
    assert [ast.unparse(value) for value in handed] == ["glyph_chain_exec.namer_dot_glyphs()"] * 2


def test_the_choice_of_the_compile_s_glyph_files_is_in_the_compile_key_and_fingerprint_is_not():
    """Every request that compiles the whole font takes its glyph files from `compile_exec.font_data`, so the module that lists them is in the conformance and deep-sweep keys: a list that drops a file drops its glyphs. fingerprint.py, which reads the list for the run_build key, is not, since an edit to it would then make both sweeps due."""
    module = Path(inspect.getfile(font_sources.font_data_paths)).relative_to(REPO_ROOT)
    assert module.as_posix() in COMPILE_CODE_FILES
    assert "engine/pipeline/fingerprint.py" not in COMPILE_CODE_FILES
    assert fingerprint.font_data_paths is font_sources.font_data_paths
    listed = font_sources.font_data_paths(REPO_ROOT)
    assert compile_exec.font_data() == (listed[:-1], listed[-1])


def test_the_after_tables_run_writes_the_compile_s_files_and_is_in_the_compile_key():
    """`ams-build after-tables` runs the glyph chain's stages and writes the files they compile itself, as the binary's entry does for `glyph-chain`, so the conformance and deep-sweep keys hash its module beside the roster; the glyph chain does not reach it, so the chain's roster does not grow by it."""
    code = _code_of(REPO_ROOT / AFTER_TABLES_CRATE_FILE)
    assert "glyph_chain::stages(" in code and "compile::write_files(" in code
    assert AFTER_TABLES_CRATE_FILE in COMPILE_CODE_FILES
    # The modules that write the run's request, which names what the fonts are compiled from.
    for module in ("after_tables_exec", "compile_exec", "glyph_chain_exec"):
        assert f"engine/pipeline/{module}.py" in COMPILE_CODE_FILES, module
    assert AFTER_TABLES_CRATE_FILE not in GLYPH_CHAIN_CRATE_FILES
    assert AFTER_TABLES_CRATE_FILE not in _crate_closure("glyph_chain")
    assert len(COMPILE_CODE_FILES) == len(set(COMPILE_CODE_FILES))


def test_the_whole_run_is_in_the_compile_key_and_reached_by_no_step_it_runs():
    """`ams-build run` hands the after-tables run its request and puts its files, so the conformance and deep-sweep keys hash the run's modules, which are all it has of its own. It reaches every step through the module that has it, naming neither the compile's writer nor a kernel's process, and no step reaches it, so neither the glyph chain's roster nor a table build's driver grows by it."""
    root = "engine/build-rs/src"
    source = REPO_ROOT / RUN_CRATE_FILES[0]
    assert set(RUN_CRATE_FILES) == {f"{root}/run_build.rs"} | {
        f"{root}/run_build/{module}.rs" for module in _crate_submodules(source)
    }
    assert set(RUN_CRATE_FILES) <= set(COMPILE_CODE_FILES)
    closure = _crate_closure("run_build")
    steps = ("after_tables", "glyph_chain", "kern_inventory", "outgoing", "table_build", "table_gates")
    for step in steps:
        assert f"{root}/{step}.rs" in closure, step
        assert _crate_closure(step).isdisjoint(RUN_CRATE_FILES), step
    code = _code_of(source)
    for call in ("outgoing::check(", "table_build::build_telling(", "after_tables::"):
        assert call in code, call
    assert not _names_the_font_writer(code) and "kernel_proc" not in code


def _names_the_font_writer(code: str) -> bool:
    """Whether `code`, a source's code as `_code_text` gives it, names the compile's writer (`compile::write_files`): in a call, an import under its own name or another, or as a value. Fails on an import that gives it another name, since a module that takes it by that name holds none of this one's."""
    alias = re.search(r"\bwrite_files\s+as\b[^,;}]*", code)
    assert alias is None, f"`{alias.group()}` names the compile's writer another way"
    return re.search(r"\bwrite_files\b", code) is not None


def test_every_module_that_writes_a_font_is_in_the_compile_key():
    """Every source of the build crate whose code names the compile's writer (`compile::write_files`, the one function that puts a font the crate compiled on disk) outside its tests is in the conformance and deep-sweep keys, so no module writes a font while an edit to it leaves gate:conform's green standing."""
    writers = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in BUILD_CRATE_SOURCES.rglob("*.rs")
        if _names_the_font_writer(_code_of(path))
    }
    assert {
        BUILD_CRATE_ENTRY,
        AFTER_TABLES_CRATE_FILE,
        "engine/build-rs/src/compile.rs",
        "engine/build-rs/src/kern_compile.rs",
    } == writers
    assert writers <= set(COMPILE_CODE_FILES)


def test_the_font_writer_is_found_however_a_module_names_it():
    """What the check above reads finds the writer called through its module or an alias of it, imported on its own, in a group or by a glob, and passed as a value; it refuses the writer under another name; and it passes over a comment, a literal, a test module and a longer name."""
    for source in (
        "fn at() { crate::compile::write_files(&files) }",
        "use crate::compile as fonts;\nfn at() { fonts::write_files (&files) }",
        "use crate::compile::{self, write_files};",
        "use crate::compile::*;\nfn at() { write_files(&files) }",
        "fn at() { let publish = crate::compile::write_files; publish(&files) }",
    ):
        assert _names_the_font_writer(_code_text(source)), source
    for source in (
        "use crate::compile::write_files as publish;\nfn at() { publish(&files) }",
        "pub use crate::compile::{Font, write_files\n    as publish};",
    ):
        with pytest.raises(AssertionError, match="names the compile's writer another way"):
            _names_the_font_writer(_code_text(source))
    unnamed = '/// [`crate::compile::write_files`]\nconst HELD: &str = "write_files(";\nfn overwrite_files() {}\n#[cfg(test)]\nmod tests {\n    use crate::compile::write_files;\n}\n'
    assert not _names_the_font_writer(_code_text(unnamed))


# The module of the after-tables run that runs read-back: the boundary between it and the compile that ran before it in the same process.
AFTER_TABLES_READ_BACK = "after_tables/read_back"


def test_read_back_inside_the_after_tables_run_runs_none_of_the_compile_s_modules():
    """`ams-build after-tables` compiles the fonts and reads them back in one process, and read-back stays apart from that compile as it is in a process of its own: the run's read-back module (`after_tables/read_back.rs`) reaches read-back's closure and nothing else of the crate, shares the JSON writer alone with the glyph chain, and names nothing of the run around it, so its inputs are no type of the compile's or the chain's; and the run's own module names no module of read-back's but through it, so no record or font the compile holds reaches read-back but as the paths, texts and numbers that module takes."""
    boundary = f"engine/build-rs/src/{AFTER_TABLES_READ_BACK}.rs"
    closure = _crate_closure(AFTER_TABLES_READ_BACK)
    readback = _crate_closure("readback")
    assert closure == readback | {boundary}
    assert closure & _crate_closure("glyph_chain") == SHARED_WITH_THE_COMPILE
    assert closure & set(COMPILE_CODE_FILES) == SHARED_WITH_THE_COMPILE
    source = REPO_ROOT / boundary
    assert (
        _super_references(AFTER_TABLES_READ_BACK, _code_of(source), BUILD_CRATE_ROOT, lambda _: True) == set()
    )
    assert _crate_submodules(REPO_ROOT / AFTER_TABLES_CRATE_FILE) == {"read_back"}
    named = {
        f"engine/build-rs/src/{module}.rs"
        for module in _paths_named(_code_of(REPO_ROOT / AFTER_TABLES_CRATE_FILE), "crate")
    }
    assert (
        named & readback == SHARED_WITH_THE_COMPILE
    ), f"the after-tables run names read-back's modules outside its read-back module: {sorted(named & readback - SHARED_WITH_THE_COMPILE)}"
    assert "engine/build-rs/src/glyph_chain.rs" in named and "engine/build-rs/src/compile.rs" in named


def _unsafe_mentions(text: str) -> list[str]:
    """The lines of a Rust source's text that hold the `unsafe` keyword or name the `unsafe_code` lint, each stripped: every line but a whole-line comment, whose prose may say what a shaper flags unsafe to break. A test module's lines, a trailing comment and a string count, so a line that only mentions either is found too, which errs toward finding."""
    return [
        line.strip()
        for line in text.splitlines()
        if not line.lstrip().startswith("//") and re.search(r"\bunsafe\b|unsafe_code", line)
    ]


def test_the_build_crate_allows_unsafe_code_in_its_two_modules_over_the_c_library_alone():
    """The build crate denies unsafe code at its root and allows it in two modules, the one that reads this process's peak memory from the C library and the one that makes the table build's process, pipe and signal calls: no other source of the crate, its test modules included, holds the `unsafe` keyword or names the lint, but for the root's one `deny` line, so neither an `unsafe impl` under an `allow` or an `expect` of the lint nor a block in a test module passes."""
    root = "#![deny(unsafe_code)]"
    found = {
        path.relative_to(BUILD_CRATE_SOURCES).as_posix(): _unsafe_mentions(path.read_text(encoding="utf-8"))
        for path in BUILD_CRATE_SOURCES.rglob("*.rs")
    }
    assert found.pop("main.rs") == [root]
    for allowed in ("peak.rs", "kernel_proc.rs"):
        lines = found.pop(allowed)
        assert "#![allow(unsafe_code)]" in lines and any("unsafe {" in line for line in lines), allowed
    assert {name: lines for name, lines in found.items() if lines} == {}


def test_the_table_build_s_driver_reaches_none_of_the_glyph_chain():
    """The table build's driver reaches its own modules, the windows writer, the tables' reader and what those read and write by, and neither the glyph chain, the compile, read-back nor the kern inventory: its closure is what decides what a table build writes, so a module of another step in it would run the kernel again for that step's edits."""
    root = "engine/build-rs/src"
    closure = _crate_closure("table_build")
    own = {f"{root}/table_build/{name}.rs" for name in ("files", "kernel_run", "request", "watch")}
    assert own | {
        f"{root}/{name}.rs" for name in ("kernel_proc", "table_build", "tables", "windows_parts")
    } <= (closure)
    for step in ("glyph_chain", "after_tables", "compile", "emit", "readback", "kern_inventory", "mint"):
        assert f"{root}/{step}.rs" not in closure, step


def test_the_outgoing_check_s_driver_reaches_none_of_the_glyph_chain():
    """The ligature outgoing check's driver reaches the table build's modules, which start and watch its kernel, and no step that makes the font, which a build makes only once the check has passed."""
    root = "engine/build-rs/src"
    closure = _crate_closure("outgoing")
    assert {
        f"{root}/{name}.rs" for name in ("kernel_proc", "outgoing", "table_build", "table_build/ask")
    } <= (closure)
    for step in (
        "glyph_chain",
        "after_tables",
        "compile",
        "emit",
        "readback",
        "kern_inventory",
        "table_gates",
    ):
        assert f"{root}/{step}.rs" not in closure, step


def test_every_kernel_is_started_in_one_place():
    """Outside its test modules the build crate names `std::process::Command` in two modules: `kernel_proc`, whose `spawn` hands a child its descriptors, and `table_build/kernel_run`, the one caller of it, so no command starts a kernel without the relink lock, the limits and the stops that module holds a child to."""
    root = "engine/build-rs/src"
    naming, spawning = set(), set()
    for path in BUILD_CRATE_SOURCES.rglob("*.rs"):
        code = _code_text(path.read_text(encoding="utf-8"))
        name = path.relative_to(REPO_ROOT).as_posix()
        if re.search(r"\bCommand\b", code):
            naming.add(name)
        if re.search(r"\bkernel_proc::spawn\b", code):
            spawning.add(name)
    assert naming == {f"{root}/kernel_proc.rs", f"{root}/table_build/kernel_run.rs"}
    assert spawning == {f"{root}/table_build/kernel_run.rs"}


# The process calls the two crates each hold a copy of.
PROCESS_CALLS = (
    "pub struct Shared",
    "pub fn try_shared",
    "pub fn default_child_signal",
    "pub fn kill",
    "pub fn wait_exit",
    "pub fn peak_footprint",
    "fn rusage_info",
    "pub struct Reaped",
    "pub fn reap",
)


def _rust_item(source: Path, opening: str) -> str:
    """The code of the item of `source` that opens with `opening`, through the closing brace in its first column, without its docs."""
    found = re.findall(
        rf"^{re.escape(opening)}\b.*?^}}$", source.read_text(encoding="utf-8"), re.DOTALL | re.MULTILINE
    )
    assert len(found) == 1, f"{source}: {opening}"
    return found[0]


def test_the_table_build_s_process_calls_are_the_sweep_crate_s():
    """`engine/build-rs/src/kernel_proc.rs` holds copies of the sweep driver's process calls (`engine/sweep-rs/src/sweep_proc.rs`), since a source the two crates shared would join the sweeps' keys: each copy is the original's text, so a fix to one is made to both."""
    sweep = REPO_ROOT / "engine" / "sweep-rs" / "src" / "sweep_proc.rs"
    for opening in PROCESS_CALLS:
        copy, original = _rust_item(BUILD_CRATE_SOURCES / "kernel_proc.rs", opening), _rust_item(
            sweep, opening
        )
        assert copy == original, opening


def test_an_unsafe_item_under_any_attribute_or_in_a_test_module_is_found():
    """What the check above reads finds each way unsafe code could enter another module: an `unsafe impl` under `#[allow(unsafe_code, reason = …)]` or `#[expect(unsafe_code)]`, a block inside a `#[cfg(test)]` module, and an `unsafe fn`; and it passes over prose in a whole-line comment."""
    allowed = '#[allow(unsafe_code, reason = "a marker")]\nunsafe impl Send for Held {}\n'
    assert _unsafe_mentions(allowed) == [
        '#[allow(unsafe_code, reason = "a marker")]',
        "unsafe impl Send for Held {}",
    ]
    expected = "#[expect(unsafe_code)]\nunsafe impl Sync for Held {}\n"
    assert _unsafe_mentions(expected) == ["#[expect(unsafe_code)]", "unsafe impl Sync for Held {}"]
    tested = "#[cfg(test)]\nmod tests {\n    fn read() -> u8 {\n        unsafe { held() }\n    }\n}\n"
    assert _unsafe_mentions(tested) == ["unsafe { held() }"]
    assert _unsafe_mentions("pub unsafe fn held() {}\n") == ["pub unsafe fn held() {}"]
    assert _unsafe_mentions("//! HarfBuzz flags the input unsafe to break.\nfn safe() {}\n") == []


def test_read_back_s_crate_roster_is_its_module_closure():
    """The roster holds read-back's whole closure, the modules that compute the build's intent among them, which `readback_intent.rs` declares under itself and no `crate::` path names."""
    closure = _crate_closure("readback")
    assert set(READBACK_CRATE_FILES) == closure, (
        f"missing {sorted(closure - set(READBACK_CRATE_FILES))}, "
        f"beyond the closure {sorted(set(READBACK_CRATE_FILES) - closure)}"
    )
    assert len(READBACK_CRATE_FILES) == len(set(READBACK_CRATE_FILES))
    declared = _crate_submodules(BUILD_CRATE_SOURCES / "readback_intent.rs")
    assert declared == {"face", "ink", "latin", "senior", "sources"}
    assert {f"engine/build-rs/src/readback_intent/{name}.rs" for name in declared} <= closure


# The one module read-back and the glyph chain both run: the JSON writer.
SHARED_WITH_THE_COMPILE = {"engine/build-rs/src/pyjson.rs"}


def test_read_back_runs_none_of_the_compile_s_modules():
    """Read-back holds the font to an intent it computes by rules it restates, and reads none of the compile's structures: its closure and the glyph chain's share the JSON writer alone, so no module of read-back's, the intent's computation among them, is in the conformance and deep-sweep keys' roster beyond it, and the spec crate's modules it reaches are among those the compile reads the glyph files through, the YAML reader and what it reads with."""
    readback = _crate_closure("readback")
    assert readback & _crate_closure("glyph_chain") == SHARED_WITH_THE_COMPILE
    assert readback & set(COMPILE_CODE_FILES) == SHARED_WITH_THE_COMPILE
    assert BUILD_CRATE_ENTRY not in readback
    spec = _spec_closure(readback)
    assert "engine/spec-rs/src/yaml.rs" in spec
    beyond = sorted(spec - set(SPEC_CRATE_COMPILE_FILES))
    assert beyond == [], f"read-back reaches spec crate modules the compile does not: {beyond}"


def _facts_closure() -> set[str]:
    """The build crate's sources the facts modules reach (`_crate_closure`), the font reader `sweep_facts` declares under itself among them. The spec crate's modules they name are `_spec_closure`'s of these."""
    return _crate_closure("sweep_facts")


def test_the_facts_modules_are_gate_side_and_reach_only_what_the_compile_key_hashes():
    """The build crate's facts modules (`fingerprint.SWEEP_FACTS_FILES`) are gate-side: no module of the crate names them but the binary's entry, which dispatches `sweep-facts` to them, so an edit to them changes no table and no font and reruns only the gates. Every other module they reach is the glyph chain's, which the sweeps' keys hash through `COMPILE_CODE_FILES`, and the facts modules themselves are in `SWEEP_CODE_FILES`, so an edit anywhere the facts reach makes both sweeps due. That holds across crates too: the spec crate's modules the facts' closure names through `ams_spec::` paths, with their own closure (`_spec_closure`), are the compile's (`SPEC_CRATE_COMPILE_FILES`, in `COMPILE_CODE_FILES`), so a constant the facts took from the spec loader, which the compile does not read, would fail here rather than leave the loader out of the keys."""
    facts = {f"{fingerprint.BUILD_CRATE}/{relative}" for relative in fingerprint.SWEEP_FACTS_FILES}
    assert all((REPO_ROOT / path).is_file() for path in facts)
    namers = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in BUILD_CRATE_SOURCES.rglob("*.rs")
        if path.relative_to(REPO_ROOT).as_posix() not in facts
        and re.search(r"\bsweep_facts\b", _code_of(path)) is not None
        and path != REPO_ROOT / BUILD_CRATE_ENTRY
    )
    assert namers == [], f"build-side modules name the facts modules: {namers}"
    entry = _code_of(REPO_ROOT / BUILD_CRATE_ENTRY)
    assert "sweep_facts::main(" in entry
    closure = _facts_closure()
    assert facts <= closure
    outside = sorted(closure - facts - set(COMPILE_CODE_FILES))
    assert outside == [], f"the facts reach modules no sweep key hashes: {outside}"
    assert facts <= set(SWEEP_CODE_FILES)
    spec_outside = sorted(_spec_closure(closure) - set(COMPILE_CODE_FILES))
    assert spec_outside == [], f"the facts reach spec-crate modules no sweep key hashes: {spec_outside}"


def _sweep_closure() -> set[str]:
    """The sweep crate's modules the unit and the driver reach (`_sweep_crate_closure`), from `sweep` and each `sweep_*` module, the heads' reader the targeted mode reads the tables through (`windows`) among them."""
    return _sweep_crate_closure([path.stem for path in SWEEP_SRC.glob("sweep*.rs")])


def test_the_sweep_crate_roster_is_the_units_and_the_drivers_closure():
    """`artifact_cycle.SWEEP_CRATE_MODULES` is exactly the sweep crate's modules the unit and the driver reach (`_sweep_closure`), so a module either comes to reach is in both sweeps' keys and one they stop reaching leaves them, and none of them is the review side's, whose edits would otherwise make both sweeps due; the sweep crate's manifest, lock, build script and entry are in `SWEEP_CODE_FILES` beside them, with the two modules that run the facts and the driver and the Python that plans the sweeps and reads their answers (`conform.py`, `deep_sweep.py`). No file is in both `SWEEP_CODE_FILES` and `COMPILE_CODE_FILES`, which the sweeps' keys hash together, so none is two lines of one key."""
    closure = _sweep_closure()
    assert {
        "sweep",
        "sweep_run",
        "sweep_proc",
        "sweep_report",
        "sweep_targeted",
        "hb",
        "windows",
        "gzip",
    } <= closure
    review_side = sorted(
        module
        for module in closure
        if module.startswith(("review_", "accept_"))
        or module in {"snapshot", "table_diff", "window_diff", "land"}
    )
    assert (
        "expect" not in closure
    ), f"the sweeps reach the grammar that embeds {EMBEDDED_MAP[1]}, which no sweep key hashes"
    assert review_side == [], (
        f"the sweeps reach the review side's modules {review_side}, so every edit to them would make both sweeps due; "
        "move what the sweeps share with them to the sweep's side, as `reading.rs` and `spelling.rs` hold what the targeted mode shares with the table diff"
    )
    assert (
        set(SWEEP_CRATE_MODULES) == closure
    ), f"missing {sorted(closure - set(SWEEP_CRATE_MODULES))}, beyond {sorted(set(SWEEP_CRATE_MODULES) - closure)}"
    crate = fingerprint.GATE_SIDE_CRATE
    assert {
        f"{crate}/Cargo.toml",
        f"{crate}/Cargo.lock",
        f"{crate}/build.rs",
        f"{crate}/src/main.rs",
        "engine/tools/sweep_facts_exec.py",
        "engine/tools/sweep_run_exec.py",
        "engine/pipeline/conform.py",
        "engine/tools/deep_sweep.py",
        *(f"{crate}/src/{module}.rs" for module in SWEEP_CRATE_MODULES),
    } <= set(SWEEP_CODE_FILES)
    assert all((REPO_ROOT / path).is_file() for path in SWEEP_CODE_FILES)
    assert len(SWEEP_CODE_FILES) == len(set(SWEEP_CODE_FILES))
    assert not set(SWEEP_CODE_FILES) & set(
        COMPILE_CODE_FILES
    ), "a file in both rosters would be two lines of one key"


def test_an_edit_to_the_sweeps_own_code_makes_both_sweeps_due_and_reruns_only_the_gates(tmp_path):
    """Over a tree holding a behavior-class sidecar, every file of the sweep keys and the pipeline code, a code edit to the facts modules, to either module that runs the facts or the driver, to the driver, the unit or the heads' readers the targeted mode reads the tables through, or to the Python that plans the sweeps and reads their answers (`conform.py`, `deep_sweep.py`) moves the per-edit sweep's key and the deep sweep's, so neither skips on a green its own code has outgrown. An edit to the facts modules or to the two runners moves the run_build key through gate-side labels alone (`artifact_cycle.gate_side_label`) and leaves the tables' stamp where it was, so the cycle reruns the gates over the build on disk and builds nothing. An edit to `deep_sweep.py`, which no build or gate runs, moves no run_build label and leaves the tables' stamp where it was; one to `conform.py`, which the table build reads too, moves it as a build-side label."""
    import shutil

    from engine.pipeline.emit_gsub import BEHAVIOR_CLASSES_FORMAT
    from engine.tools import artifact_cycle

    sidecar = tmp_path / "engine" / "out" / "build" / "behavior_classes.json"
    sidecar.parent.mkdir(parents=True)
    sidecar.write_text(json.dumps({"format": BEHAVIOR_CLASSES_FORMAT, "classes": ["settle:bk0-la2"]}))
    copied = (
        {
            path.relative_to(REPO_ROOT).as_posix()
            for path in fingerprint.pipeline_code_paths(REPO_ROOT)
            if path.is_file()
        }
        | set(COMPILE_CODE_FILES)
        | set(SWEEP_CODE_FILES)
    )
    for relative in copied:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / relative, tmp_path / relative)

    def keys() -> tuple[str | None, str | None, str, dict[str, str]]:
        return (
            artifact_cycle.conform_skip_fingerprint(tmp_path),
            artifact_cycle.deep_sweep_skip_fingerprint(tmp_path),
            fingerprint.hash_paths(tmp_path, fingerprint.table_code_paths(tmp_path)),
            dict(
                line.split("\t", 1)
                for line in fingerprint.path_lines(tmp_path, fingerprint.pipeline_code_paths(tmp_path))
            ),
        )

    edits = {
        "engine/build-rs/src/sweep_facts.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/build-rs/src/sweep_facts/font.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/tools/sweep_facts_exec.py": "\nEDITED = 0\n",
        "engine/tools/sweep_run_exec.py": "\nEDITED = 0\n",
        "engine/sweep-rs/src/sweep_run.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/sweep-rs/src/sweep.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/sweep-rs/src/windows.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/sweep-rs/src/gzip.rs": "\nconst EDITED: u8 = 0;\n",
        "engine/tools/deep_sweep.py": "\nEDITED = 0\n",
        "engine/pipeline/conform.py": "\nEDITED = 0\n",
    }
    for relative, edit in edits.items():
        conform, deep, tables, pipeline = keys()
        path = tmp_path / relative
        original = path.read_text()
        path.write_text(original + edit)
        moved_conform, moved_deep, moved_tables, moved_pipeline = keys()
        assert moved_conform != conform and moved_deep != deep, relative
        labels = [
            label
            for label in {*pipeline, *moved_pipeline}
            if pipeline.get(label) != moved_pipeline.get(label)
        ]
        if relative == "engine/pipeline/conform.py":
            assert (
                moved_tables != tables
                and labels == [relative]
                and not artifact_cycle.gate_side_label(relative)
            )
        elif relative == "engine/tools/deep_sweep.py":
            assert moved_tables == tables and labels == []
        else:
            assert moved_tables == tables, relative
            if relative.startswith(("engine/build-rs/", "engine/tools/")):
                assert labels == [relative] and all(artifact_cycle.gate_side_label(label) for label in labels)
        path.write_text(original)
