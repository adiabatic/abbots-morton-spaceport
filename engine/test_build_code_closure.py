"""Checks that the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names and the pin checker's files in the sweep crate, `fingerprint.PIN_CHECKER_FILES`) and `run_build.TABLE_BUILD_CODE_MODULES` match the import graph, and that the build runs no module outside the trees `fingerprint.pipeline_code_paths` hashes.

`GATE_SIDE_CODE_MODULES` lists, as repo-relative paths, the modules of `pipeline_code_paths` left out of a serialized window enumeration's stamp (`fingerprint.table_code_paths`, the code half of `tables_value`), beside the pin checker's files in the sweep crate, which are left out with them. Reusing the tables and Senior-Regular.otf on disk, as `run_build --gates-only` and `--conform-only` do, is safe only if no module on that list can change a table or the font. The first check walks the import graph from every build-side module and requires it to reach nothing on the list, nor the leaf that builds and spawns the sweep binary (`BINARY_LEAF`), through which alone Python reaches the crate. It works at module grain and follows `if TYPE_CHECKING:` imports, which errs toward including too much. The driver, `engine/pipeline/run_build.py`, reaches the gate side through engine/pipeline/run_build_gates.py from `full_run` and its `python -m` entry, because a full run also runs the gates, so it is checked at function grain instead: no expression in `run_build.run`, or in any module-level function it calls transitively, may name a gate-side module or anything imported from one.

The reverse also holds: every entry on the list must be a module the driver reaches, so the list names only modules the gates run, and the crate's files must be those of the crate whose binary the reached build-and-spawn leaf builds that the checker's subcommands reach in its sources (`checker_module_closure`).

The font compile is the build crate's (`engine/build-rs/src/compile.rs`) and its boundary a package module under engine/pipeline (`compile_exec`), which `pipeline_code_paths` and `table_code_paths` hash whole, so no roster names them. What would escape both is a module the build imports by bare name from a directory those trees leave out, so a check holds the build's Python (`pipeline_code_paths`) to importing no tools/ or test/ module by bare name, and another holds the review corpus build's Python (`fingerprint.review_code_paths` and the modules the build reaches under engine/pipeline) to the same, since engine/test_review_code_closure.py follows only package imports. Neither check covers the engine/tools modules the pipeline imports, which `pipeline_code_paths` does not hash, but for the pin checker's runner (engine/tools/pins_exec.py), which it hashes as gate-side code.

`artifact_cycle.GLYPH_CHAIN_CRATE_FILES` is the build crate's half of what the build runs to make the font's feature text, its read-back plan and its shipped order: the conformance sweep's and the deep sweep's keys hash it (`artifact_cycle.COMPILE_CODE_FILES`), and the fault kit's read-back and shipped-order gates cover it. A check holds it to the transitive `crate::` module closure of `engine/build-rs/src/glyph_chain.rs`, read from the sources outside their test modules and comments, so a module the glyph chain comes to reach is in both keys and both gates, and one it stops reaching leaves them. `fault_kit.READBACK_CRATE_FILES` is read-back's half, which holds the compiled font to that plan, and the fault kit's read-back gate covers it too; a check holds it to the closure of `engine/build-rs/src/readback.rs` the same way.

`TABLE_BUILD_CODE_MODULES` is the Python half of `run_build.table_build_code_paths`, the code that the table build record's structure stamp (`run_build.memo_structure_stamp`) and its `code` hash. The crate reads nothing but the spec dump and its command line, so the roster is the module-grain import closure of the crate driver and the dump's writer (`kernel_exec`, `kernel_io`), stopping at engine/test_review_code_closure.py's `WIDTH_AND_TELEMETRY_MODULES`, with a check that every module the walk stops at imports only other members. A module the walk reaches that the roster misses could change what the crate reads while the stamp and `code` hold, so two builds of different inputs would pair as the same; a roster entry the walk never reaches moves both on an edit the crate cannot see. A second check holds the paths to the whole crate plus the roster, every one on disk, because `fingerprint.hash_paths` skips a missing file.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from engine.pipeline import fingerprint, run_build
from engine.tools.artifact_cycle import (
    BUILD_CRATE_ENTRY,
    COMPILE_CODE_FILES,
    GLYPH_CHAIN_CRATE_FILES,
    SPEC_CRATE_COMPILE_FILES,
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


def checker_module_closure() -> set[str]:
    """Return the sweep crate's modules the pin checker's subcommands reach: `CHECKER_ROOTS` and every module a `crate::` reference names in the code of one already reached (`crate::x::…` or `crate::{x, …}`), transitively. A whole-line comment is left out, since a doc link runs nothing; a trailing comment stays, which can only add a module."""
    reached: set[str] = set()
    queue = list(CHECKER_ROOTS)
    while queue:
        module = queue.pop()
        if module in reached:
            continue
        reached.add(module)
        code = "\n".join(
            line
            for line in (SWEEP_SRC / f"{module}.rs").read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("//")
        )
        named = set(re.findall(r"crate::([a-z_][a-z0-9_]*)", code))
        for group in re.findall(r"crate::\{([^}]*)\}", code):
            named.update(re.findall(r"\b([a-z_][a-z0-9_]*)\b", group))
        queue.extend(name for name in named if (SWEEP_SRC / f"{name}.rs").is_file())
    return reached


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
        "crate_glyph_chain" in reached
    ), "the walk from `run` never reached crate_glyph_chain; the defect gate a gates-only rerun shares with the build has to stay inside this walk, or a helper both entry points call could reach the gate side unchecked"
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


def test_the_gate_side_crate_files_are_the_pin_checkers_closure():
    """The gate-side crate (`fingerprint.GATE_SIDE_CRATE`) is the crate whose binary the build-and-spawn leaf builds, which the driver reaches through the pin gate's runner, and its gate-side files (`fingerprint.PIN_CHECKER_FILES`) are its manifest, lock, build script and `main.rs` beside exactly the modules the checker's subcommands reach (`checker_module_closure`): a new `use crate::…` in the checker of a module the list leaves out fails here, as does a module the list names that the checker no longer reaches."""
    from engine.tools import sweep_binary

    reached = set(reachable_modules((_module_name(BUILD_DRIVER),)))
    assert {"engine.tools.pins_exec", "engine.tools.sweep_binary"} <= reached
    assert sweep_binary.MANIFEST == REPO_ROOT / fingerprint.GATE_SIDE_CRATE / "Cargo.toml"
    expected = {"Cargo.toml", "Cargo.lock", "build.rs", "src/main.rs"} | {
        f"src/{module}.rs" for module in checker_module_closure()
    }
    assert set(fingerprint.PIN_CHECKER_FILES) == expected
    assert (
        set(fingerprint.pin_checker_paths(REPO_ROOT))
        == fingerprint.gate_side_paths(REPO_ROOT) - _gate_side_paths()
    )
    assert all(path.is_file() for path in fingerprint.pin_checker_paths(REPO_ROOT))
    assert "review_scan" not in checker_module_closure()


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
_CRATE_TESTS = re.compile(r"^#\[cfg\(test\)\]\nmod tests \{", re.M)


def _crate_references(path: Path) -> set[str]:
    """The build crate's modules a source file names through a `crate::` path, `crate::name…` or the first segment of each member of a `crate::{…}` group, outside its test module and its comments."""
    text = path.read_text(encoding="utf-8")
    tests = _CRATE_TESTS.search(text)
    if tests is not None:
        text = text[: tests.start()]
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
    named = set(re.findall(r"\bcrate::(\w+)", code))
    for group in re.findall(r"\bcrate::\{([^}]*)\}", code):
        named.update(member.strip().split("::")[0] for member in group.split(",") if member.strip())
    return named


def _crate_closure(entry: str) -> set[str]:
    """The build crate's sources `entry`'s module reaches through `crate::` paths outside its tests, transitively, itself among them, as repo-relative paths."""
    reached: set[str] = set()
    pending = [entry]
    while pending:
        module = pending.pop()
        if module in reached:
            continue
        reached.add(module)
        path = BUILD_CRATE_SOURCES / f"{module}.rs"
        assert path.is_file(), f"crate::{module} names no single-file module of the build crate"
        pending.extend(_crate_references(path) - reached)
    return {f"engine/build-rs/src/{module}.rs" for module in reached}


def test_the_glyph_chain_s_crate_roster_is_its_module_closure():
    closure = _crate_closure("glyph_chain")
    assert set(GLYPH_CHAIN_CRATE_FILES) == closure, (
        f"missing {sorted(closure - set(GLYPH_CHAIN_CRATE_FILES))}, "
        f"beyond the closure {sorted(set(GLYPH_CHAIN_CRATE_FILES) - closure)}"
    )
    assert len(GLYPH_CHAIN_CRATE_FILES) == len(set(GLYPH_CHAIN_CRATE_FILES))


SPEC_CRATE_SOURCES = REPO_ROOT / "engine" / "spec-rs" / "src"


def _code_of(path: Path) -> str:
    """A source file's text outside its test module and its comments."""
    text = path.read_text(encoding="utf-8")
    tests = _CRATE_TESTS.search(text)
    if tests is not None:
        text = text[: tests.start()]
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))


def _paths_named(code: str, root: str) -> set[str]:
    """The modules `code` names through `root::` paths: `root::name…` and the first segment of each member of a `root::{…}` group."""
    named = set(re.findall(rf"\b{root}::(\w+)", code))
    for group in re.findall(rf"\b{root}::\{{([^}}]*)\}}", code):
        named.update(member.strip().split("::")[0] for member in group.split(",") if member.strip())
    return named


def _spec_closure(build_files: set[str]) -> set[str]:
    """The spec crate's sources the build crate's files `build_files` reach: the crate root, the modules they name through `ams_spec::` paths, and those modules' `crate::` closure in the spec crate, as repo-relative paths."""
    pending = [
        module for path in build_files for module in _paths_named(_code_of(REPO_ROOT / path), "ams_spec")
    ]
    reached: set[str] = set()
    while pending:
        module = pending.pop()
        if module in reached:
            continue
        reached.add(module)
        path = SPEC_CRATE_SOURCES / f"{module}.rs"
        assert path.is_file(), f"ams_spec::{module} names no single-file module of the spec crate"
        pending.extend(_paths_named(_code_of(path), "crate") - reached)
    return {f"engine/spec-rs/src/{module}.rs" for module in reached | {"lib"}}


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


def test_read_back_s_crate_roster_is_its_module_closure():
    closure = _crate_closure("readback")
    assert set(READBACK_CRATE_FILES) == closure, (
        f"missing {sorted(closure - set(READBACK_CRATE_FILES))}, "
        f"beyond the closure {sorted(set(READBACK_CRATE_FILES) - closure)}"
    )
    assert len(READBACK_CRATE_FILES) == len(set(READBACK_CRATE_FILES))
