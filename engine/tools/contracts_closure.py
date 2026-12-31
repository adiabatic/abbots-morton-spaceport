"""The contracts lane's key over its input closure (`contracts_closure`, over `engine_gate_closure_files`), its per-test input closures, and the selection that skips a test whose closure the diff does not reach. `engine/conftest.py` records the closures while the tests run.

A test's closure is the union of these:

- Its reads: every repo file the audit hook saw opened during the test's setup, call, and teardown. This includes a font HarfBuzz maps, which the conftest reports to the hook. A `.pyc` is mapped back to its source. What a fixture scoped wider than a function reads during its setup is credited to every test that requests the fixture, because the setup runs once, under one test.
- The static import closure of the test module: the repo modules reachable through `import` statements at any nesting, absolute or relative, `if TYPE_CHECKING:` included, resolved against the repo root and the importer's directory.
- The static import closure of every module the test imported dynamically, and of both conftests. The `import` audit event fires on a module's first load in a worker. `importlib.import_module` raises no such event but opens the module's `.pyc` or source file, so every `.py` file a test read is also treated as an imported module.
- The import-time reads of every module in that closure. A module's body runs once per process, under whichever test imported it first, so the recorder credits what the body reads to the module, and every test that can reach the module gets those reads.
- The labels in `GLOBAL_LABELS`, which every test depends on without opening: the two conftests, pyproject.toml, uv.lock, and .python-version, which picks the Python the suite runs on.

Selection runs a test whenever skipping it cannot be shown safe. A test with no recorded closure runs, which covers a new or renamed test id. A test that spawned a child runs, because the hook sees nothing a subprocess or multiprocessing worker reads, with two exceptions. A `git` command that reads only the object store or a ref (`hermetic_child`) cannot see the diff. A command of a group `PROGRAMS` lists (`program_child`) reads only the group's inputs beyond the files the parent wrote or read itself, so every input of each group whose commands the test spawned (`program_inputs`) is added to its closure. A diff that adds or removes any input runs the whole lane, because `Path.exists()` and `os.stat` raise no audit event and a test may depend on a directory listing or an existence check. A diff that touches a global label runs the whole lane. Any other test whose closure contains no changed file is skipped, because every input it reads is byte-identical to the run it passed.

The record is stored beside the roster key in the contracts green record. `prepare_run`, `start_run`, and `finish_run` own the selection snapshot, its recorder files, and publication for both `engine_gate` and the artifact cycle. `files` is the per-label digest map the selection diffs against: the lane's roster plus any path a test read outside it. `closures` holds `format` (`CLOSURES_FORMAT`), `static` (module file to its import closure), `module_reads` (module file to what its body reads when imported), `entries` (the distinct test entries, each a test's reads, its dynamically imported modules, the groups of commands it spawned, and whether its inputs are untraced), and `index` (test id to the index of its entry in `entries`, `closure_record.pack_tests`). A `closures` without that `format` counts as no closures, so the whole lane runs once and its green records closures of this shape. The record holds no `tests` key, so code that predates this shape and reads `closures["tests"]` finds no tests: it skips none, names no extra path, and keeps no previous entry, and the whole lane runs. The sidecar stores the same table under `entries` and the index map under `tests`; its `SIDECAR_FORMAT` makes older readers refuse it. A narrowed run merges its sidecar into the previous record: tests that ran replace their entries, tests the selection skipped keep theirs, and ids the run did not collect are dropped.

The recorder's helpers (read normalization, the two spawn checks, and the selection and sidecar files) are defined in `engine.tools.closure_record` and re-exported here. The conftests import that leaf module, not this one, because the suite's key here reaches engine/pipeline/ (`_closure_digest`, and `engine.tools.skip_keys`, which the selection compares records with); `engine.tools.cycle_paths` says why a conftest may import only leaf modules, and `TestTheConftestsStayLeaves` in engine/test_contracts_closure.py checks it.
"""

from __future__ import annotations

import ast
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, TypeGuard

from engine.tools import blood_build, cycle_paths
from engine.tools.closure_record import (
    CLOSURES_FORMAT,
    PROGRAMS,
    SIDECAR_FORMAT,
    hermetic_child,
    pack_tests,
    program_child,
    read_selection,
    read_sidecar,
    recordable,
    selection_path,
    sidecar_path,
    source_of,
    unpack_tests,
    write_selection,
    write_sidecar,
)
from engine.tools.green_record import (
    _digest_lines,
    _sha256_path,
    clear_contradicted_green,
    read_green_record,
    record_green,
)
from engine.tools.skip_keys import capped_labels, moved_input_labels

CONFTEST_PATHS = ("conftest.py", "engine/conftest.py")
GLOBAL_LABELS = frozenset((*CONFTEST_PATHS, "pyproject.toml", "uv.lock", ".python-version"))


def program_inputs(files: dict[str, str]) -> dict[str, frozenset[str]]:
    """Return the inputs of each entry of `PROGRAMS` among a record's labels, by its name, which a test that spawned one of its commands depends on beyond its own reads: the code the commands run (`blood_build.labels`: the compiler version, the workspace's own files, and every file but the Blood tests of the packages `blood_build.GROUPS` gives their group) and what they read from the tree (`Program.inputs`). An input added since the record counts as an added input, so it runs the whole lane before these sets are used."""
    return {
        program.group: blood_build.labels(files, program.code or program.group)
        | frozenset(label for label in files if program.inputs(label))
        for program in PROGRAMS
    }


def _module_files(name: str, importer: Path, root: Path, level: int) -> list[Path]:
    """Return every file that importing `name` from `importer` can execute: the module itself (a `.py` or a package's `__init__.py`) and each package `__init__.py` above it. An absolute name is resolved against the repo root and the importer's own directory (a bare sibling import inside `tools/`, whose scripts import each other by bare name). A relative name walks up `level - 1` directories from the importer's package. Every match is kept, not only the one `sys.path` order would pick, because an extra file in a closure can only make a test run."""
    parts = [part for part in name.split(".") if part]
    if level:
        base = importer.parent
        for _ in range(level - 1):
            base = base.parent
        bases = [base]
    else:
        bases = [root, importer.parent]
    hits: list[Path] = []
    for base in bases:
        for depth in range(1, len(parts)):
            init = base.joinpath(*parts[:depth]) / "__init__.py"
            if init.is_file():
                hits.append(init)
        target = base.joinpath(*parts) if parts else base
        if parts and target.with_suffix(".py").is_file():
            hits.append(target.with_suffix(".py"))
        elif (target / "__init__.py").is_file():
            hits.append(target / "__init__.py")
    return hits


def direct_imports(root: Path, rel: str) -> frozenset[str]:
    """Return the repo files one module's `import` statements can load, at any nesting. `from X import y` is resolved as both X and X.y, so a submodule import is followed. A file that cannot be read or parsed has no edges, so its closure is the file itself."""
    path = root / rel
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError, SyntaxError, UnicodeDecodeError:
        return frozenset()
    found: set[Path] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.update(_module_files(alias.name, path, root, 0))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found.update(_module_files(module, path, root, node.level))
            for alias in node.names:
                joined = f"{module}.{alias.name}" if module else alias.name
                found.update(_module_files(joined, path, root, node.level))
    return frozenset(_relative(root, hit) for hit in found if _inside(root, hit))


def _inside(root: Path, path: Path) -> bool:
    return root == path.parent or root in path.parents


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


class ImportGraph:
    """Memoized reachability over `direct_imports` for one tree, so a module shared by many closures is parsed once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._edges: dict[str, frozenset[str]] = {}

    def edges(self, rel: str) -> frozenset[str]:
        cached = self._edges.get(rel)
        if cached is None:
            cached = self._edges[rel] = direct_imports(self.root, rel)
        return cached

    def closure(self, rel: str) -> frozenset[str]:
        """Every repo file reachable from `rel` through import statements, `rel` itself included."""
        seen: set[str] = set()
        queue = [rel]
        while queue:
            current = queue.pop()
            if current in seen:
                continue
            seen.add(current)
            queue.extend(self.edges(current))
        return frozenset(seen)


def untraced_inputs(entry: dict) -> bool:
    """Whether a recorded test entry started a child the hook cannot follow. An entry without the flag counts as untraced, so its test runs."""
    return bool(entry.get("untraced_inputs", True))


def test_file_of(nodeid: str) -> str:
    return nodeid.split("::", 1)[0]


def current_closures(closures: object) -> TypeGuard[dict]:
    """Whether a record's `closures` is of `CLOSURES_FORMAT`. Every reader treats one that is not as no closures."""
    return isinstance(closures, dict) and closures.get("format") == CLOSURES_FORMAT


def entries_by_test(closures: object) -> dict[str, dict]:
    """Return each test id's entry from a record's `closures`, or an empty map when it is not of `CLOSURES_FORMAT` (`current_closures`). A test id whose index names no entry is left out (`closure_record.unpack_tests`)."""
    if not current_closures(closures):
        return {}
    return unpack_tests(closures.get("entries"), closures.get("index")) or {}


def entry_of(closures: dict, nodeid: str) -> dict | None:
    """Return one test's entry from a record's `closures`, or None when the record has none for it: the test id is not in `index`, its index names no entry, or `closures` is not of `CLOSURES_FORMAT`."""
    index = closures.get("index") if current_closures(closures) else None
    if not isinstance(index, dict) or nodeid not in index:
        return None
    return (unpack_tests(closures.get("entries"), {nodeid: index[nodeid]}) or {}).get(nodeid)


def closure_of(
    closures: dict, nodeid: str, programs: dict[str, frozenset[str]] | None = None
) -> frozenset[str] | None:
    """Return one test's closure from a record, or None when the test must run: its inputs are untraced or its entry does not record whether they are, it has no entry (`entry_of`), it names a group of commands `programs` does not hold, or a static closure it needs is missing. `programs` is each group's inputs (`program_inputs`), added for every group whose commands the test spawned."""
    entry = entry_of(closures, nodeid)
    static = closures.get("static", {})
    module_reads = closures.get("module_reads", {})
    if not isinstance(entry, dict) or untraced_inputs(entry):
        return None
    paths: set[str] = set(entry.get("reads", ()))
    for name in entry.get("programs", ()):
        if programs is None or name not in programs:
            return None
        paths.update(programs[name])
    reachable: set[str] = set()
    for module in (test_file_of(nodeid), *CONFTEST_PATHS, *entry.get("modules", ())):
        closure = static.get(module)
        if not isinstance(closure, list):
            return None
        reachable.update(closure)
    paths.update(reachable)
    for module in reachable:
        paths.update(module_reads.get(module, ()))
    return frozenset(paths)


@dataclass(frozen=True)
class Selection:
    """What a narrowed run skips: `skip` is the test ids the diff cannot affect, `changed` is the labels that moved, and `reason` says why nothing was skipped when `skip` is empty. `known` is the number of test ids the record has entries for."""

    skip: frozenset[str] = frozenset()
    changed: tuple[str, ...] = ()
    known: int = 0
    reason: str = ""

    def describe(self) -> str:
        if self.reason:
            return f"every test runs ({self.reason})"
        running = self.known - len(self.skip)
        moved = capped_labels(list(self.changed)) if self.changed else "nothing"
        return f"{running} of {self.known} recorded tests run, plus any test the record has no closure for; {len(self.skip)} shown unaffected by the diff ({moved})"


def select(record: dict | None, current: dict[str, str]) -> Selection:
    """Return the tests the diff between a green record's `files` and `current` cannot affect. The selection is empty, with a reason, when there is no record or it has no closures of `CLOSURES_FORMAT`, when an input was added or removed, or when a global label moved."""
    if (
        record is None
        or not current_closures(record.get("closures"))
        or not isinstance(record.get("files"), dict)
    ):
        return Selection(reason="no per-test closures recorded yet")
    closures = record["closures"]
    tests = entries_by_test(closures)
    known = len(tests)
    moved = moved_input_labels(record, current) or []
    stored = record["files"]
    structural = sorted(
        label
        for label in moved
        if label not in stored or label not in current or "absent" in (stored[label], current[label])
    )
    if structural:
        return Selection(
            changed=tuple(moved), known=known, reason=f"inputs added or removed: {capped_labels(structural)}"
        )
    global_moved = sorted(label for label in moved if label in GLOBAL_LABELS)
    if global_moved:
        return Selection(
            changed=tuple(moved), known=known, reason=f"a global input moved: {capped_labels(global_moved)}"
        )
    changed = frozenset(moved)
    programs = program_inputs(stored)
    skip = {
        nodeid
        for nodeid in tests
        if (closure := closure_of(closures, nodeid, programs)) is not None and not (closure & changed)
    }
    return Selection(skip=frozenset(skip), changed=tuple(sorted(changed)), known=known)


def merge_closures(root: Path, previous: dict | None, sidecar: dict | None) -> dict | None:
    """Return the `closures` payload a green run records, of `CLOSURES_FORMAT`. It holds the sidecar's entries for the tests that ran, the previous record's entries for the collected tests the selection skipped, a fresh static closure for every module any entry names, and the import-time reads of every module those closures reach, with each distinct entry stored once in `entries` and each test id mapped to its index in `index` (`closure_record.pack_tests`). Import-time reads are the union of the previous record's and this run's, so a module this run did not import keeps its recorded reads. A previous `closures` not of `CLOSURES_FORMAT` counts as none. Returns None when the run left no sidecar; the green is then recorded without closures and the next run runs the whole lane."""
    if sidecar is None:
        return None
    if not current_closures(previous):
        previous = None
    stale = entries_by_test(previous)
    ran = sidecar["tests"]
    tests: dict[str, dict] = {}
    for nodeid in sidecar["collected"]:
        entry = ran.get(nodeid, stale.get(nodeid))
        if isinstance(entry, dict):
            reads = set(entry.get("reads", ()))
            tests[nodeid] = {
                "reads": sorted(reads),
                "modules": sorted(
                    set(entry.get("modules", ())) | {rel for rel in reads if rel.endswith(".py")}
                ),
                "programs": sorted(set(entry.get("programs", ()))),
                "untraced_inputs": untraced_inputs(entry),
            }
    graph = ImportGraph(root)
    modules: set[str] = set(CONFTEST_PATHS)
    for nodeid, entry in tests.items():
        modules.add(test_file_of(nodeid))
        modules.update(entry["modules"])
    static = {module: sorted(graph.closure(module)) for module in sorted(modules)}
    reachable = set().union(*static.values()) if static else set()
    module_reads: dict[str, set[str]] = {}
    stale_reads = previous.get("module_reads", {}) if isinstance(previous, dict) else {}
    for source in (stale_reads, sidecar.get("module_reads", {})):
        for module, reads in source.items():
            if module in reachable:
                module_reads.setdefault(module, set()).update(reads)
    entries, index = pack_tests(tests)
    return {
        "format": CLOSURES_FORMAT,
        "static": static,
        "module_reads": {module: sorted(reads) for module, reads in sorted(module_reads.items())},
        "entries": entries,
        "index": index,
    }


def extra_paths(closures: dict | None, roster: dict[str, str]) -> list[str]:
    """Return every path a recorded closure names that the lane's roster does not hash, so the selection can see those paths change. A `closures` not of `CLOSURES_FORMAT` names none."""
    if not current_closures(closures):
        return []
    named: set[str] = set()
    for entry in entries_by_test(closures).values():
        named.update(entry.get("reads", ()))
    for reachable in closures.get("static", {}).values():
        named.update(reachable)
    for reads in closures.get("module_reads", {}).values():
        named.update(reads)
    return sorted(named - roster.keys())


def current_files(root: Path, roster: dict[str, str], record: dict | None) -> dict[str, str]:
    """Return the roster digests plus each extra path a previous record names, through either its closures or its file projection. Keeping the latter preserves known extra inputs when a passing run left no sidecar. A record written with closures stores only the paths they name beyond its roster (`record_payload`), so for such a record the file projection adds only paths that have left the roster since."""
    closures = record.get("closures") if isinstance(record, dict) else None
    files = dict(roster)
    recorded_files = record.get("files", {}) if isinstance(record, dict) else {}
    extras = set(extra_paths(closures, roster))
    if isinstance(recorded_files, dict):
        extras.update(recorded_files.keys() - roster.keys())
    for rel in sorted(extras):
        files[rel] = _closure_digest(root, rel)
    return files


@dataclass(frozen=True)
class RecordPayload:
    files: dict[str, str]
    closures: dict | None = None
    moved: tuple[str, ...] = field(default_factory=tuple)


def record_payload(
    root: Path, before: dict[str, str], after_roster: dict[str, str], previous: dict | None, sidecar: Path
) -> RecordPayload:
    """Return what a green contracts run writes beside its key. `before` is the digest map the selection was taken over, and `after_roster` is the lane's roster now. Every label in `before` must still have the same digest; `moved` names any that changed, because the run tested content no longer on disk and the caller should not record a green. Paths the run read for the first time outside the roster are digested here, since the sidecar is the first place they appear. With merged closures, the stored `files` is the roster plus every path the closures name, and a label of `before` outside the roster that no closure names is checked for `moved` but not stored: the closures hold an entry for every test the lane runs and every test its selection skipped (`merge_closures`), so they name every extra input the audit hook saw the lane read, and a path no recorded closure names keys nothing. Without closures, every label of `before` is stored, because nothing else records the extra inputs the previous record knew."""
    closures = merge_closures(
        root, previous.get("closures") if isinstance(previous, dict) else None, read_sidecar(sidecar)
    )
    files = current_files(root, after_roster, {"closures": closures} if closures else None)
    digests = files | {rel: _closure_digest(root, rel) for rel in before if rel not in files}
    moved = tuple(sorted(rel for rel in before if digests[rel] != before[rel]))
    return RecordPayload(files=files if closures else digests, closures=closures, moved=moved)


@dataclass(frozen=True)
class ContractsRun:
    """The read-only snapshot a contracts selection and its completion share. The roster key covers the suite's declared inputs; `files` also covers the extra paths the previous record names."""

    record_path: Path
    key: str | None
    previous: dict | None
    files: dict[str, str] | None
    selection: Selection
    skippable: bool


def prepare_run(root: Path, force: bool = False) -> ContractsRun:
    """Read the contracts record and input digests, and decide whether the suite or any recorded tests can be skipped. This writes nothing, so the cycle can use the same preparation for a dry-run plan. A matching roster key skips the suite only when its recorded extra paths also retain their bytes."""
    record = contracts_green()
    key, roster = contracts_closure(root)
    previous = read_green_record(record)
    files = current_files(root, roster, previous) if roster is not None else None
    if force:
        selection = Selection(reason="forced run of the whole suite")
    elif files is None:
        selection = Selection(reason="closure fingerprint unavailable without git")
    else:
        selection = select(previous, files)
    skippable = (
        not force
        and key is not None
        and previous is not None
        and key == previous["fingerprint"]
        and files is not None
        and not moved_input_labels(previous, files)
    )
    return ContractsRun(record, key, previous, files, selection, skippable)


def start_run(run: ContractsRun) -> None:
    """Write the prepared test selection and remove the previous sidecar before a spawn, so a failed or interrupted suite cannot publish stale closures."""
    sidecar_path(run.record_path).unlink(missing_ok=True)
    write_selection(selection_path(run.record_path), run.selection.skip)


@dataclass(frozen=True)
class FinishOutcome:
    status: Literal["recorded", "failed", "unavailable", "drifted"]
    payload: RecordPayload | None = None


def finish_run(root: Path, run: ContractsRun, green: bool) -> FinishOutcome:
    """Finish one contracts invocation. A failure clears only a green for the tested roster key; a pass records only when that key and every pre-run projected path still match. The closure merge uses the record captured by preparation, including on a forced run, and a missing sidecar records no per-test closures. A recorded green holds what the sidecar held, so the sidecar is deleted once the green is written."""
    if not green:
        clear_contradicted_green(run.record_path, run.key)
        return FinishOutcome("failed")
    if run.key is None:
        return FinishOutcome("unavailable")
    key, roster = contracts_closure(root)
    if key != run.key or roster is None:
        return FinishOutcome("drifted")
    payload = record_payload(root, run.files or {}, roster, run.previous, sidecar_path(run.record_path))
    if payload.moved:
        return FinishOutcome("drifted", payload)
    record_green(run.record_path, run.key, files=payload.files, closures=payload.closures)
    sidecar_path(run.record_path).unlink(missing_ok=True)
    return FinishOutcome("recorded", payload)


def contracts_green() -> Path:
    """Return the contracts green-record path from `cycle_paths` at call time, so the engine conftest's synthetic-root redirect reaches both callers."""
    return cycle_paths.ENGINE_CONTRACTS_GREEN


ENGINE_GATE_HARNESS_PATHS = (
    ".claude/hooks/bare_python.py",
    ".claude/hooks/scratch_paths.py",
    ".claude/settings.json",
    ".github/workflows/deploy.yml",
    ".python-version",
    "README.md",
    "doc/glyph-names.md",
    "postscript_glyph_names.yaml",
    "reference/DepartureMono-Regular.otf",
    "site/index.html",
    "site/the-manual.html",
    "tools/reflow_yaml.py",
)


def _closure_digest(root: Path, rel: str) -> str:
    """Return one file's digest for the engine suite's closure. Rune YAMLs get prose-insensitive hashes (`fingerprint.rune_document_digest`, which keeps the `kern` block's records), so a documentation edit does not re-run the gate. uv.lock is hashed by its dependency pins (`fingerprint.lock_digest`), so a changed pin re-runs the lane and the lock's copy of the project version does not; no test reads the project's own block, and the pinned packages decide the environment the lane runs in. A version bump still re-runs the whole lane, because it rewrites pyproject.toml, a global label (`contracts_closure.GLOBAL_LABELS`) hashed raw. Leaving the prose out is safe because of what the tests read from those files. The contracts tests that load the live runes check structure, settlement outcomes and round-trip identity, never the text of a `why`."""
    from engine.pipeline import fingerprint

    prose_insensitive = {
        "uv.lock": fingerprint.lock_digest,
    }
    digest = prose_insensitive.get(rel)
    if digest is None and rel.startswith("glyph_data/runes/") and rel.endswith(".yaml"):
        digest = fingerprint.rune_document_digest
    if digest is None:
        return _sha256_path(root / rel)
    try:
        return digest(root / rel)
    except OSError:
        return "absent"


def engine_gate_closure_files(root: Path) -> list[str] | None:
    """Return every tracked or untracked-unignored repo file on disk that the engine pytest suite can read, the base of the suite's input closure; a tracked file deleted in the working tree has nothing to read, so it is left out. That is engine/ and glyph_data/ (without Markdown and the paths in `cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES`: the JS-only jstests and the contact allow-list), the root conftest.py, pyproject.toml and uv.lock, and the harness list ENGINE_GATE_HARNESS_PATHS. The harness list is what the suite, or uv for it, reads outside those trees, and it is why the Markdown filter has an exception: the filter drops prose no test opens, but engine/test_review_enrich.py checks the corpus's letter table against doc/glyph-names.md.

    The harness list comes from an audit of every file the suite opens over a green run, not from the tree, and every entry has a named reader. engine/test_fault_kit.py reads the two pin pages to collect their pins through the pin checker, and engine/tools/pins_exec.py reads postscript_glyph_names.yaml at the repo root for the glyph-name map (`pins_exec.glyph_characters`), which engine/test_pins_exec.py checks. Its one tools/ entry is the runes' reflow, which engine/test_review_kern_writer.py imports to hold the kern editor's form to it; the font compile is the font builder's (engine/build-blood/compile.blood), which the tree covers, and its boundary is under engine/pipeline/ (`compile_exec`). The Mono builds in engine/test_build_family.py read reference/DepartureMono-Regular.otf, whose glyphs and layout tables the font compile takes into Mono (engine/build-blood/departure.blood). engine/test_review_build.py checks the review corpus's feature descriptions against README.md's stylistic-set list, and engine/test_release_fonts.py holds .github/workflows/deploy.yml's calls of the release upload tool (`engine/tools/release_fonts.py`) to the names the tool uses. engine/test_bare_python_hook.py loads .claude/hooks/bare_python.py, the Claude Code hook that refuses a bare `python`, and engine/test_scratch_paths_hook.py loads .claude/hooks/scratch_paths.py, the hook that refuses a scratch path into the checkout, which imports the first; each reads .claude/settings.json for the line that runs it, as engine/test_repo_lint.py reads it for the hooks that run after an edit and engine/test_pyright_hook.py for the one that runs when a turn ends. uv reads .python-version, for the Python every test runs on.

    The allow-list is exempt because no test reads the live file (only a fake repo writes one), so a bless would re-run the whole suite for nothing. None when git is unavailable, in which case the caller must run the gate.
    """
    try:
        result = subprocess.run(
            [
                "git",
                "ls-files",
                "--cached",
                "--others",
                "--exclude-standard",
                "-z",
                "--",
                "engine/",
                "glyph_data/",
                "conftest.py",
                "pyproject.toml",
                "uv.lock",
                *ENGINE_GATE_HARNESS_PATHS,
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        return None
    paths = {entry for entry in result.stdout.split("\0") if entry}
    harness = set(ENGINE_GATE_HARNESS_PATHS)
    return sorted(
        path
        for path in paths
        if (path in harness or not path.endswith(".md"))
        and not any(path.startswith(prefix) for prefix in cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES)
        and (Path(root) / path).exists()
    )


def contracts_closure(root: Path) -> tuple[str | None, dict[str, str] | None]:
    """Return the engine suite's input closure as the key and the per-label digest map the key is computed from. One pass over the files produces both, and because the map is the key's only source, every input that can change the key is a label the per-test selection can see change. The closure covers the repo files from `engine_gate_closure_files`, which has already dropped the exempt paths, so a contact-signature bless changes nothing here. The closure contains no build artifact (the audit guard in engine/conftest.py keeps every test off the site fonts too), so an artifact-only cycle re-runs nothing here, and a rebuild, which writes only under engine/out, cannot change the key during a pass. A version bump re-runs the whole lane through pyproject.toml, which is hashed raw. The harness list is included because the suite reads those files outside engine/ and glyph_data/. The rune files get prose-insensitive hashes, because the tests that load the live spec read structure, not prose. The program's lines follow (`blood_build.key_lines`), and a package's source among the files keeps the digest of its bytes, because a test can read a comment. The verdict store is not in the closure (the suite uses it only through fixtures), so a verdict leaves the suite's key as it was. None when git is unavailable, in which case the caller must run the suite."""

    files = engine_gate_closure_files(root)
    if files is None:
        return None, None
    labels = {rel: _closure_digest(root, rel) for rel in files}
    for line in blood_build.key_lines(root):
        label, digest = line.split("\t", 1)
        labels.setdefault(label, digest)
    return _digest_lines([f"{label}\t{digest}" for label, digest in labels.items()]), labels
