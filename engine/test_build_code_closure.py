"""Checks that the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names) matches the import graph, and that the build runs no module outside the trees `fingerprint.pipeline_code_paths` hashes. The programs' sources are none of this file's: the keys over code carry the lines of every program's sources or of the kernel's alone (`blood_build.key_lines`), or of the sources some definitions reach (`blood_build.reach_lines`), which engine/test_blood_sources.py and engine/test_blood_code_closure.py check, and all of them are build-side.

`GATE_SIDE_CODE_MODULES` lists, as repo-relative paths, the modules of `pipeline_code_paths` left out of a serialized window enumeration's stamp (`fingerprint.table_code_paths`, the code half of `tables_value`). Taking the tables and Senior-Regular.otf on disk for current after an edit to one, as `--conform-only` and `build_fonts.senior_staleness` do, is safe only if no module on that list can change a table or the font. The first check walks the import graph from every build-side module and requires it to reach nothing on the list, nor the leaf that builds and spawns the sweep binary (`BINARY_LEAF`), through which alone Python reaches that program. It works at module grain and follows `if TYPE_CHECKING:` imports, which errs toward including too much. The driver, `engine/pipeline/run_build.py`, reaches the gate side through engine/pipeline/run_build_gates.py from `full_run` and its `python -m` entry, because a full run also runs the gates, so it is checked at function grain instead: no expression in `run_build.run_request` or `run_build._run_glyph_chain` (`BUILD_ENTRIES`), or in any module-level function it calls transitively, may name a gate-side module or anything imported from one.

The reverse also holds: every entry on the list must be a module the driver reaches, so the list names only modules the gates run.

The font compile is the build binary's (`engine/build-blood/compile.blood`) and its boundary a package module under engine/pipeline (`compile_exec`), which `pipeline_code_paths` and `table_code_paths` hash whole, so no roster names them. What would escape both is a module the build imports by bare name from a directory those trees leave out, so a check holds the build's Python (`pipeline_code_paths`) to importing no tools/ or test/ module by bare name, and another holds the review corpus build's Python (`fingerprint.review_code_paths` and the modules the build reaches under engine/pipeline) to the same, since engine/test_review_code_closure.py follows only package imports. Neither check covers the engine/tools modules the pipeline imports, which `pipeline_code_paths` does not hash, but for the gate-side ones (`fingerprint.GATE_SIDE_TOOLS_MODULES`), which it hashes.

The last pair holds the sweeps' keys to the Python that plans the sweeps and compiles the font (`artifact_cycle.SWEEP_CODE_FILES`, `artifact_cycle.COMPILE_CODE_FILES`).
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path


from engine.pipeline import compile_exec, fingerprint, font_sources, glyph_chain_exec
from engine.tools.artifact_cycle import COMPILE_CODE_FILES, SWEEP_CODE_FILES
from engine.test_review_code_closure import BUILD_ENTRY_MODULES as CORPUS_ENTRY_MODULES

REPO_ROOT = Path(__file__).resolve().parent.parent
PIPELINE = REPO_ROOT / "engine" / "pipeline"
BUILD_DRIVER = PIPELINE / "run_build.py"
# The functions of the driver that decide what the build binary makes: the request of a whole build, and the run a `--kern-only` pass and the accept make over tables on disk.
BUILD_ENTRIES = ("run_request", "_run_glyph_chain")
TOOLS = REPO_ROOT / "tools"
TEST_DIR = REPO_ROOT / "test"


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


# The leaf that builds and spawns the sweep binary, the one module through which the repository's Python reaches that program: the pin gate reaches it, and no build-side module may, so the build never runs a gate.
BINARY_LEAF = REPO_ROOT / "engine" / "tools" / "sweep_binary.py"


def _gate_side_paths() -> set[Path]:
    """The gate-side Python modules, which the import walks below check."""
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
    """The compile's boundary is on the build side, so it belongs in `table_code_paths` as well as `pipeline_code_paths`. A font-compile module left out of `table_code_paths` would let a serialized enumeration pass as current after its source changed."""
    path = PIPELINE / "compile_exec.py"
    assert path.is_file()
    assert path in fingerprint.pipeline_code_paths(REPO_ROOT)
    assert path in fingerprint.table_code_paths(REPO_ROOT)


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
    """Return the module-level functions the build entries call, transitively, and every dotted name any of them mentions."""
    functions = {
        node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for entry in BUILD_ENTRIES:
        assert (
            entry in functions
        ), f"{BUILD_DRIVER.name} does not define {entry}; BUILD_ENTRIES names the wrong function"
    reached: set[str] = set()
    mentioned: set[str] = set()
    queue: list[str] = list(BUILD_ENTRIES)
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


def test_the_build_entries_never_name_the_gate_side():
    tree = ast.parse(BUILD_DRIVER.read_text(encoding="utf-8"))
    bindings = _gate_side_bindings(tree)
    assert (
        bindings
    ), f"{BUILD_DRIVER.name} binds no gate-side name, so this check would be vacuous; the driver stopped importing the gates it runs"
    reached, mentioned = _build_entry_reach(tree)
    offenders = sorted(name for name in mentioned if name.split(".")[0] in bindings)
    assert offenders == [], (
        f"{' and '.join(BUILD_ENTRIES)} reach the gate side through {', '.join(offenders)} (via "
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
    """The build's gates run the kern inventory's position check (`run_build_gates.kern_inventory_check_failure`) through engine/tools/check_inventory_exec.py in the sweep binary's `check-inventory`, so that module is gate-side as the pin checker's runner is: in the run_build key's code and out of the tables' stamp, so the build after an edit to it reuses the tables and runs the check again, and no build-side module reaches the runner."""
    from engine.tools import artifact_cycle

    code = set(fingerprint.pipeline_code_paths(REPO_ROOT))
    table_code = set(fingerprint.table_code_paths(REPO_ROOT))
    label = "engine/tools/check_inventory_exec.py"
    assert REPO_ROOT / label in code
    assert REPO_ROOT / label not in table_code
    assert artifact_cycle.gate_side_label(label)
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


def test_the_sweeps_python_is_on_disk_and_in_one_roster():
    """A file the rosters name that is gone would drop out of the keys without a failure, and one in both would be two lines of one key."""
    for roster in (COMPILE_CODE_FILES, SWEEP_CODE_FILES):
        assert [path for path in roster if not (REPO_ROOT / path).is_file()] == []
        assert len(roster) == len(set(roster))
    assert {
        "engine/tools/sweep_facts_exec.py",
        "engine/tools/sweep_run_exec.py",
        "engine/pipeline/conform.py",
        "engine/tools/deep_sweep.py",
    } <= set(SWEEP_CODE_FILES)
    # The modules that write the after-tables run's request, which names what the fonts are compiled from, and the one that lists the glyph files.
    for module in ("after_tables_exec", "compile_exec", "font_sources", "glyph_chain_exec"):
        assert f"engine/pipeline/{module}.py" in COMPILE_CODE_FILES, module
    assert not set(SWEEP_CODE_FILES) & set(COMPILE_CODE_FILES)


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
    assert [ast.unparse(value) for value in handed] == ["glyph_chain_exec.namer_dot_glyphs()"]


def test_the_choice_of_the_compile_s_glyph_files_is_in_the_compile_key_and_fingerprint_is_not():
    """Every request that compiles the whole font takes its glyph files from `compile_exec.font_data`, so the module that lists them is in the conformance and deep-sweep keys: a list that drops a file drops its glyphs. fingerprint.py, which reads the list for the run_build key, is not, since an edit to it would then make both sweeps due."""
    module = Path(inspect.getfile(font_sources.font_data_paths)).relative_to(REPO_ROOT)
    assert module.as_posix() in COMPILE_CODE_FILES
    assert "engine/pipeline/fingerprint.py" not in COMPILE_CODE_FILES
    assert fingerprint.font_data_paths is font_sources.font_data_paths
    listed = font_sources.font_data_paths(REPO_ROOT)
    assert compile_exec.font_data() == (listed[:-1], listed[-1])


def test_an_edit_to_the_sweeps_own_code_makes_both_sweeps_due_and_leaves_the_tables_stamp(tmp_path):
    """Over a tree holding a behavior-class sidecar, every file of the sweep keys and the pipeline code, a code edit to either module that runs the facts or the driver, or to the Python that plans the sweeps and reads their answers (`conform.py`, `deep_sweep.py`) moves the per-edit sweep's key and the deep sweep's, so neither skips on a green its own code has outgrown. An edit to the two runners moves the run_build key through gate-side labels alone (`artifact_cycle.gate_side_label`) and leaves the tables' stamp where it was, so the font on disk stays current. An edit to `deep_sweep.py`, which no build or gate runs, moves no run_build label and leaves the tables' stamp where it was; one to `conform.py`, which the table build reads too, moves it as a build-side label."""
    import shutil

    from engine.tools import artifact_cycle

    sidecar = tmp_path / "engine" / "out" / "build" / "behavior_classes.json"
    sidecar.parent.mkdir(parents=True)
    sidecar.write_text(
        json.dumps({"format": artifact_cycle.BEHAVIOR_CLASSES_FORMAT, "classes": ["settle:bk0-la2"]})
    )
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
        "engine/tools/sweep_facts_exec.py": "\nEDITED = 0\n",
        "engine/tools/sweep_run_exec.py": "\nEDITED = 0\n",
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
            assert labels == [relative] and artifact_cycle.gate_side_label(relative)
        path.write_text(original)
