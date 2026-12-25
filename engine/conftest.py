"""Shared fixtures for the engine suite, and the guard that keeps every test in it off live build artifacts.

Every test reads only checked-in inputs and what it builds itself, so the suite runs at full xdist width. The builds check their own artifacts (the review corpus's contract check, `check_output_dir` in `engine/review/build.py`; the build binary's witness stage, `engine/build-blood/table_gates.blood`, for the tables' rule certificates), so no test needs to read `engine/out/`. The root conftest resolves `-n auto` to every usable core and honors `PYTEST_XDIST_AUTO_NUM_WORKERS` for every collection mode.

A `sys.addaudithook` guard enforces that boundary. It is installed once per process and is active only during the setup, call, and teardown of an item this conftest governs. While it is active, any audited file operation on a path under the live trees (`engine/out/`, all of `tmp/` and `var/`, the fonts published under `site/`, the gate's exempt prefixes that are not source, and the root `verdicts-*` stores) raises `ContractsLaneViolation`, naming the test and the path. A phase that catches that exception still fails through `pytest_runtest_makereport`. The guard does not see subprocess children or `Path.exists()` and `os.stat`; `_audit` describes both gaps.

The same hook records each contracts item's input closure. `engine.tools.contracts_closure` reads the record and decides when a closure lets a test be skipped. The recorder adds to an item's closure every repo file the item opens, including a font `uharfbuzz` maps (`_wrap_blob_reads` reports that read as an `open` event), and every module the item imports for the first time in this process. A child process leaves the item's inputs untraced, with two exceptions: the git commands `closure_record.hermetic_child` accepts, and the binary of a crate `closure_record.CRATES` lists or its cargo build (`closure_record.crate_child`), which names the crate on the item so the crate's inputs are added to its closure. A multiprocessing worker raises no audit event, so `BaseProcess.start` is wrapped to report it. A file a module opens while its body is being imported is credited to that module (`_attribute_import_read`), so every test whose closure includes the module gets the read. What a fixture scoped wider than a function reads during its setup is credited to the fixture and added to every item that requests it, because the fixture sets up once, under a single item. The hook that records that setup is a plugin of its own (`_FixtureRecorder`), because pytest sets up a session fixture through a hook proxy that leaves this conftest out. A fixture built once a run (`build_once`) sets up in every worker but builds in one, so the worker that builds it records what the build added to the closure and every other worker adds that record to its own. `--closure-record PATH` makes the controller write every worker's closures to a sidecar at session end, and `--closure-skip PATH` deselects the contracts items a selection file names. The gate passes both options, and a bare `uv run pytest engine/` neither records nor skips.

The autouse fixture `_redirect_cycle_writes` points every cycle write under `tmp_path` for every test under engine/, so running the suite never changes a file in the working repo.

This file imports only leaf modules, and must keep doing so; `engine.tools.cycle_paths` says why. The redirect therefore patches that module, the leaf the cycle driver (`engine.tools.artifact_cycle`) reads its paths from at call time. The recorder's helpers come from `engine.tools.closure_record` and not from `contracts_closure`, which imports the driver. The fixtures below load review-tree modules through `announced_import`, which imports the module at fixture setup and adds it to the closure of every test that requests the fixture. `engine/test_contracts_closure.py` checks both conftests' direct imports.

Tests that need a real font read the frozen mini bundle under `engine/review/fixtures/mini/`, a copy of one build's font, never today's corpus or build, which also lets them run at full width.
"""

import functools
import importlib
import json
import multiprocessing.process
import os
import shutil
import signal
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest

from engine.tools import closure_record, cycle_paths, cycle_timings, programs

LIVE_DELETION_TARGETS = (
    *cycle_paths.BUILD_SUMMARY_FILES.values(),
    cycle_paths.CONFORM_SUMMARY,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
GREEN_RECORDS = (
    "CONFORM_GREEN",
    "ENGINE_CONTRACTS_GREEN",
    "BUILD_GREEN",
    "MAKE_TEST_GREEN",
    "PYRIGHT_GREEN",
    "DEEP_REPLAY_EVERY_SET_GREEN",
)

ENGINE_DIR = Path(__file__).resolve().parent
# Collection skips the kernel crate, the sweep crate, the build crate and the spec crate, whose target/ trees are nearly every entry the walk would otherwise visit, the HarfBuzz source, and the build output; `engine/test_contracts.py` pins the list. Every visited entry costs each xdist worker a `collect_ignore_glob` lookup that misses on each conftest, since none defines it, and on CPython 3.13+ a module attribute miss formats its error through getcwd() when sys.path[0] is empty, as it is in xdist's `python -c` workers, so without these entries the walk is most of a narrowed run's fixed startup cost.
collect_ignore = ["kernel-rs", "sweep-rs", "build-rs", "spec-rs", "harfbuzz", "out"]
# The live trees: engine/out/, all of tmp/ and var/, the fonts `engine/tools/build_fonts.py` publishes under site/ (each named `AbbotsMortonSpaceport…`), the root verdicts-* stores, and the engine gate's exempt prefixes, minus `_EXEMPT_SOURCE`. The gate exempts engine/review/jstests/ (the JS suite) and engine/contact-allow.yaml (read only by the defect gate) only because it has no reason to hash them. Those two are checked-in source, which a contracts test may read. A test that needs a scratch directory takes `tmp_path`.
_EXEMPT_SOURCE = ("engine/review/jstests/", "engine/contact-allow.yaml")
_FORBIDDEN = tuple(
    os.path.join(str(REPO_ROOT), rel)
    for rel in (
        "engine/out/",
        "tmp/",
        "var/",
        "site/AbbotsMortonSpaceport",
        "verdicts-",
        *(rel for rel in cycle_paths.ENGINE_GATE_EXEMPT_PREFIXES if rel not in _EXEMPT_SOURCE),
    )
)
_FORBIDDEN_TREES = frozenset(prefix.rstrip(os.sep) for prefix in _FORBIDDEN if prefix.endswith(os.sep))
_ROOT_PREFIX = str(REPO_ROOT) + os.sep
# Events whose first argument is a path the process reads, which the closure records. os.scandir and os.listdir are checked for violations but not recorded, because a listing changes only when an input is added or removed, and that diff runs the whole suite.
_READ_EVENTS = frozenset(("open", "shutil.copyfile", "shutil.copytree", "shutil.move"))
# Every way this interpreter starts a child that the hook can see. The events in `_ARGV_EVENTS` carry the child's argv as their second argument, which is passed to `closure_record.hermetic_child` and `crate_child`; every other os.* event marks the item's inputs untraced. `subprocess` raises both of them for one child where it starts the child through `os.posix_spawn`, as it does on Linux for a child with no working directory of its own, so the second event has to classify the child as the first did.
_SPAWN_EVENTS = frozenset(
    ("subprocess.Popen", "os.fork", "os.forkpty", "os.posix_spawn", "os.exec", "os.spawn", "os.system")
)
_ARGV_EVENTS = frozenset(("subprocess.Popen", "os.posix_spawn"))
_AUDITED_EVENTS = frozenset(
    (
        "open",
        "os.scandir",
        "os.listdir",
        "os.remove",
        "os.unlink",
        "os.rename",
        "os.replace",
        "os.mkdir",
        "os.rmdir",
        "shutil.rmtree",
        "shutil.copyfile",
        "shutil.copytree",
        "shutil.move",
    )
)


def _normalized(candidate: object) -> str | None:
    """Return an audited argument as an absolute, normalized path, or None when it is not a path (audit events pass whatever the caller passed, such as a file descriptor or None). There is no `realpath`, because resolving symlinks would cost a stat on every open in the worker to catch a case this repo does not have."""
    if isinstance(candidate, (str, bytes, os.PathLike)):
        try:
            path = os.fsdecode(candidate)
        except TypeError, ValueError, UnicodeDecodeError:
            return None
    else:
        return None
    if not path:
        return None
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    return os.path.normpath(path)


def is_live_artifact_path(candidate: object) -> bool:
    """Whether an audited argument names something under the live trees."""
    path = _normalized(candidate)
    return path is not None and (path.startswith(_FORBIDDEN) or path in _FORBIDDEN_TREES)


def repo_relative_read(candidate: object) -> str | None:
    """Return the repo-relative path a read names, for the closure, or None when the read is outside the repo or `closure_record.recordable` excludes it (a prefix in `closure_record.IGNORED_PREFIXES`, such as `.venv/` or the crate's `target/`). A bytecode file is mapped to the module it was compiled from (`closure_record.source_of`)."""
    path = _normalized(candidate)
    if path is None or not path.startswith(_ROOT_PREFIX):
        return None
    rel = closure_record.source_of(path[len(_ROOT_PREFIX) :].replace(os.sep, "/"))
    return rel if closure_record.recordable(rel) else None


class ContractsLaneViolation(RuntimeError):
    """Raised from the audit hook, inside the call that tried to reach a live path."""


@dataclass
class _Sink:
    """What one item, or one fixture's setup, depends on: the repo files it read, the modules it loaded for the first time in this process, the directories of the crates whose binaries or builds it spawned, and whether it started a child the hook cannot follow."""

    reads: set[str] = field(default_factory=set)
    module_names: set[str] = field(default_factory=set)
    crates: set[str] = field(default_factory=set)
    untraced_inputs: bool = False


class _Guard:
    def __init__(self) -> None:
        self.active = False
        self.nodeid = ""
        self.violations: list[tuple[str, str]] = []
        self.item = _Sink()
        self.fixtures: list[_Sink] = []

    def begin(self, nodeid: str) -> None:
        self.nodeid = nodeid
        self.violations.clear()
        self.item = _Sink()
        self.fixtures.clear()
        self.active = True

    def sinks(self) -> Iterable[_Sink]:
        yield self.item
        yield from self.fixtures

    def read(self, rel: str) -> None:
        for sink in self.sinks():
            sink.reads.add(rel)

    def module(self, name: str) -> None:
        for sink in self.sinks():
            sink.module_names.add(name)

    def spawn(self) -> None:
        for sink in self.sinks():
            sink.untraced_inputs = True

    def crate(self, prefix: str) -> None:
        for sink in self.sinks():
            sink.crates.add(prefix)


_guard = _Guard()
_guard_installed = False
# Per process: each non-function fixture's setup sink, keyed by fixture name (two fixtures with the same name share a sink, which can only widen a closure); the closure of every finished contracts item; every contracts id collected before the selection file deselected any; and the cached repo file of each imported module.
_fixture_sinks: dict[str, _Sink] = {}
_item_closures: dict[str, dict] = {}
_collected_contracts: list[str] = []
_module_files: dict[str, str | None] = {}
# Import-time reads, keyed by the repo module whose body was executing. A module opens such a file once per process, under whichever item or collection imported it first, so the read is credited to the module and added to every test whose closure includes it. `_pending_imports` holds the module names the import event reported whose load may still be running; each read drops the ones that have finished.
_pending_imports: set[str] = set()
_import_reads: dict[str, set[str]] = {}
# The closures each worker returns at session end, collected on the controller as each node shuts down.
_worker_closures: list[dict] = []


def _audit(event: str, args: tuple[object, ...]) -> None:
    """Check and record one audit event. It runs on every audited event in the process, so the inactive path stays cheap.

    The guard has two gaps. A subprocess child runs without this hook, so nothing a test spawns is checked, which is why a spawn leaves the item's inputs untraced. `Path.exists()` and `os.stat` raise no audit event, so a contracts test may still ask whether a live artifact exists. The guard catches content reads, which are what would make a test depend on today's artifacts.
    """
    if event == "import":
        if args and isinstance(args[0], str):
            _pending_imports.add(args[0])
            if _guard.active:
                _guard.module(args[0])
        return
    if not _guard.active:
        if _pending_imports and event in _READ_EVENTS and args:
            rel = repo_relative_read(args[0])
            if rel is not None:
                _attribute_import_read(rel)
        return
    if event in _AUDITED_EVENTS:
        for arg in args:
            if is_live_artifact_path(arg):
                path = os.fsdecode(arg)  # pyright: ignore[reportArgumentType]
                _guard.violations.append((event, path))
                raise ContractsLaneViolation(
                    f"{_guard.nodeid} is an engine-suite test but reached a live build artifact: {event} on {path}. "
                    f"A claim about live build output belongs in the build itself (a run_build stage or a corpus check), "
                    f"and a test that only needed *a* directory should build one under `tmp_path`."
                )
        if event in _READ_EVENTS and args:
            rel = repo_relative_read(args[0])
            if rel is not None:
                _guard.read(rel)
                if _pending_imports:
                    _attribute_import_read(rel)
    elif event in _SPAWN_EVENTS:
        argv = args[1] if event in _ARGV_EVENTS and len(args) > 1 else None
        if closure_record.hermetic_child(argv):
            return
        crate = closure_record.crate_child(argv)
        if crate is not None:
            _guard.crate(crate.prefix)
        else:
            _guard.spawn()


def _module_file(name: str) -> str | None:
    """Return the repo-relative file of an imported module, or None for a module outside the repo or not in `sys.modules`. Only a result for a module found in `sys.modules` is cached."""
    if name in _module_files:
        return _module_files[name]
    module = sys.modules.get(name)
    if module is None:
        return None
    origin = getattr(module, "__file__", None)
    _module_files[name] = repo_relative_read(origin) if origin else None
    return _module_files[name]


def _attribute_import_read(rel: str) -> None:
    """Credit a read to every repo module whose body is executing, and forget the pending names whose load has finished. importlib sets a module's `__spec__._initializing` from when it enters `sys.modules` until its body returns."""
    for name in list(_pending_imports):
        module = sys.modules.get(name)
        if module is None:
            continue
        if getattr(getattr(module, "__spec__", None), "_initializing", False):
            file = _module_file(name)
            if file is not None:
                _import_reads.setdefault(file, set()).add(rel)
        else:
            _pending_imports.discard(name)


def _finish_item(item: pytest.Item) -> None:
    """Merge the item's sink and the sinks of every fixture it requested into one closure entry. `item.fixturenames` is the transitive set pytest resolved, so the entry includes what a fixture's own fixtures read when they were set up under an earlier item."""
    sinks = [
        _guard.item,
        *(
            sink
            for name in getattr(item, "fixturenames", ())
            if (sink := _fixture_sinks.get(name)) is not None
        ),
    ]
    reads: set[str] = set()
    modules: set[str] = set()
    for sink in sinks:
        reads.update(sink.reads)
        modules.update(path for name in sink.module_names if (path := _module_file(name)) is not None)
    _item_closures[item.nodeid] = {
        "reads": sorted(reads),
        "modules": sorted(modules),
        "crates": sorted(set().union(*(sink.crates for sink in sinks))),
        "untraced_inputs": any(sink.untraced_inputs for sink in sinks),
    }


def _wrap_process_start() -> None:
    """Mark the item's inputs untraced when it starts a multiprocessing worker. Under the spawn start method a worker starts through `_posixsubprocess.fork_exec` and raises no audit event, so the hook alone would treat a pooled build's inputs as traced. Every start method, `Pool`, and `ProcessPoolExecutor` go through `BaseProcess.start`."""
    original = multiprocessing.process.BaseProcess.start

    def start(self, *args, **kwargs):
        if _guard.active:
            _guard.spawn()
        return original(self, *args, **kwargs)

    multiprocessing.process.BaseProcess.start = start


def _wrap_blob_reads() -> None:
    """Report each `uharfbuzz.Blob.from_file_path` read to the hook as an `open` event. The function reads the file in C and raises no audit event, so without this a shaping test's font read would be invisible to the guard and the recorder. With it, a font under a live tree fails the test and a font under the repo is added to its closure."""
    import uharfbuzz as hb

    original = hb.Blob.from_file_path

    def from_file_path(cls, path):
        sys.audit("open", path, "rb", 0)
        return original(path)

    hb.Blob.from_file_path = classmethod(from_file_path)  # pyright: ignore[reportAttributeAccessIssue]


def announced_import(name: str) -> ModuleType:
    """Import a module at fixture setup and record it in the current closure as if an import statement had loaded it. `importlib.import_module` raises no `import` audit event, and a module already imported during collection raises none on a later import, so without this the fixture's dependency would be recorded only in the worker that loaded the module first. With it, the module and, through `merge_closures`, its static import closure are in the closure of every test that requests the fixture. This lets this file keep its own imports to leaf modules; the module docstring says why."""
    module = importlib.import_module(name)
    if _guard.active:
        _guard.module(name)
    return module


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--closure-record",
        action="store",
        default=None,
        metavar="PATH",
        help="Write every item's recorded input closure to this sidecar at session end (engine.tools.contracts_closure reads it into the suite's green record).",
    )
    parser.addoption(
        "--closure-skip",
        action="store",
        default=None,
        metavar="PATH",
        help="Deselect the items this selection file names as shown unaffected by the diff since the suite's last green run.",
    )
    parser.addoption(
        "--leave-goldens",
        action="store",
        default=None,
        metavar="FOLDER",
        help="Leave in this folder what a test would hold to a golden of the Blood packages, instead of comparing (engine.tools.goldens passes it).",
    )


def pytest_configure(config: pytest.Config) -> None:
    global _guard_installed
    os.environ.pop(cycle_timings.OUTPUT_COUNTS_ENV, None)
    config.pluginmanager.register(_FixtureRecorder(), "engine-fixture-recorder")
    if _guard_installed:
        return
    _guard_installed = True
    sys.addaudithook(_audit)
    _wrap_process_start()
    _wrap_blob_reads()


def governs(path: Path) -> bool:
    """Return whether this conftest governs a collected file: everything under engine/, plus anything collected outside the repo. The second case lets the pytester subprocesses in test_contracts.py, which load this module with `-p engine.conftest` and collect from their own temp directory, see the same selection the real suite does. The rest of the repo's suite is excluded, so a combined `pytest engine/ test/` never guards or deselects the font tests."""
    if ENGINE_DIR == path.parent or ENGINE_DIR in path.parents:
        return True
    return REPO_ROOT != path.parent and REPO_ROOT not in path.parents


def _governed(item: pytest.Item) -> bool:
    path = getattr(item, "path", None)
    return path is not None and governs(Path(path))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Deselect the governed items the `--closure-skip` selection file names. Every governed id is recorded as collected first, because `merge_closures` keeps a skipped test's previous closure only when the sidecar lists the test as collected."""
    skip_path = config.getoption("closure_skip", default=None)
    skip = closure_record.read_selection(Path(skip_path)) if skip_path else frozenset()
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        governed = _governed(item)
        if governed:
            _collected_contracts.append(item.nodeid)
        if governed and item.nodeid in skip:
            dropped.append(item)
        else:
            kept.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item):
    """Activate the guard before setup, because a module- or session-scoped fixture that reads a live artifact is set up here, and a whole module of tests would depend on that one read."""
    if _governed(item):
        _guard.begin(item.nodeid)
    return (yield)


class _FixtureRecorder:
    """The fixture-setup hook, which `pytest_configure` registers as a plugin of its own. pytest calls a fixture's setup through the hook proxy of the node its scope names: the session for a session fixture, and also for a package fixture defined outside a Python package, as one in this file would be. The session's proxy leaves out every conftest below the rootdir, this one among them, so a hook defined here never sees those setups. A plugin is in every proxy."""

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(self, fixturedef, request):
        """Record the setup of a fixture scoped wider than a function into its own sink as well as the item's, so what it reads during its one setup can be credited to every later item that requests it. A cached fixture value does not re-enter this hook. A function-scoped fixture sets up inside each requesting item's window and gets no sink, because one would pool its reads across items, which for a parametrized fixture means every parameter's file in every test."""
        if not _guard.active or fixturedef.scope == "function":
            return (yield)
        sink = _fixture_sinks.setdefault(fixturedef.argname, _Sink())
        _guard.fixtures.append(sink)
        try:
            return (yield)
        finally:
            _guard.fixtures.remove(sink)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    try:
        return (yield)
    finally:
        if _guard.active and _governed(item):
            _finish_item(item)
        _guard.active = False


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Return a worker's closures through workeroutput, or, on the controller or in an unpooled run, write the `--closure-record` sidecar after every node has reported. Nothing is written without the option, so a bare run and the pytester children of test_contracts leave no file behind."""
    config = session.config
    local = {
        "collected": list(_collected_contracts),
        "tests": dict(_item_closures),
        "module_reads": {module: sorted(reads) for module, reads in _import_reads.items()},
    }
    if hasattr(config, "workerinput"):
        config.workeroutput["contracts_closures"] = local  # pyright: ignore[reportAttributeAccessIssue]
        return
    record = config.getoption("closure_record", default=None)
    if not record:
        return
    collected: list[str] = []
    tests: dict[str, dict] = {}
    module_reads: dict[str, set[str]] = {}
    for payload in (*_worker_closures, local):
        collected.extend(payload["collected"])
        tests.update(payload["tests"])
        for module, reads in payload.get("module_reads", {}).items():
            module_reads.setdefault(module, set()).update(reads)
    closure_record.write_sidecar(Path(record), collected, tests, module_reads)


# Optional, as the root conftest's xdist hooks are, so a session run with `-p no:xdist` registers it without the plugin that defines it.
@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error) -> None:
    payload = getattr(node, "workeroutput", None) or {}
    closures = payload.get("contracts_closures")
    if isinstance(closures, dict):
        _worker_closures.append(closures)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]):
    """Fail a phase that caught a `ContractsLaneViolation` and carried on, for example through a `try: ... except OSError` around the read or a helper that treats any failure as "absent". The recorded violation turns the phase's passing report into a failure. The list is cleared per phase, so a setup violation does not also fail the call report."""
    report = yield
    pending = _guard.violations[:]
    _guard.violations.clear()
    if pending and report.passed and _governed(item):
        report.outcome = "failed"
        report.longrepr = "\n".join(
            [
                f"{item.nodeid} is an engine-suite test but reached a live build artifact:",
                *(f"  {event} on {path}" for event, path in pending),
                "A claim about live build output belongs in the build itself, never in this suite.",
            ]
        )
    return report


@pytest.fixture(autouse=True)
def _redirect_cycle_writes(monkeypatch, tmp_path):
    """Point the cycle's writes and deletes under `tmp_path`, so no test changes a file in the live repo.

    Every cycle stage resolves its paths at call time, so a test that forgets to redirect one still passes while the repo gains or loses a file. The fixture is autouse and lives here so that every module under engine/ gets it, including modules written later. Each patch is a default: a test that wants the real behavior patches over it, because the test's own monkeypatch is applied after this one.

    The green records in `GREEN_RECORDS` and the cycle summary are redirected because a test driving `_run_cycle` over mocked stages would otherwise leave a record in engine/out that the next real cycle reads as a pass. The build-log root is redirected because `main` creates a run directory and a `latest` symlink under it, which the next reader would take for the newest real pass. The cycle directory (`cycle_paths.CYCLE_VAR`) is redirected because `main` takes the pass lock there and creates a scratch directory under it, and a real pass holds that lock while the engine suite runs as its child, so a test driving `main` against the live one would wait on its own parent. The machine's gate lock (`cycle_paths.GATE_LOCK`) is redirected for the same reason and because every checkout on the machine shares it, and `cycle_paths.GATE_LOCK_HOLDER_ENV` is removed from the environment, because a real gate that runs the suite names itself there.

    The build directory (`cycle_paths.BUILD_OUT`) is redirected because the cycle takes the lock beside it as it settles a build's green (engine/pipeline/build_lock.py), which a real build may hold while the suite runs.

    The timings journal (`cycle_timings.JOURNAL`) is redirected because most of its writers are not the cycle. run_build records its pool records there, so a test that runs one of its pools would record a fixture's peaks as measurements of the real build, which `make job-costs` reports beside the `*_BYTES` constants. Every evaluated check records its outcome there too, so a test driving either gate wrapper or run_build's CLI would add a stubbed suite's outcome to what `make cycle-timings --by-outcome` reports. `record_pool` and `record_check` read the constant at call time, so this redirect reaches every writer. The suite's own pool record is unaffected, because the root conftest writes it on the controller from `pytest_terminal_summary`, after every fixture is torn down.

    `cycle_timings.CYCLE_RUN_ENV` (AMS_CYCLE_RUN) is removed from the environment, because run_build's CLI and the make-test gate wrapper skip recording their check line when it is set. It can come from outside, because the engine suite runs as a cycle child and inherits a real pass's run id, or from inside, because `artifact_cycle.main` sets it on this process and it would stay set for whatever test the xdist worker runs next. `setenv` comes before `delenv` so that `delenv` cannot raise on an absent variable and so that teardown restores the variable's original state, removing any value the test set. A test that wants to be a cycle's child sets the variable itself.

    `cycle_timings.OUTPUT_COUNTS_ENV` (AMS_OUTPUT_COUNTS) is removed the same way, and `pytest_configure` removes it before any fixture runs, the session fixtures among them. An engine suite a cycle runs inherits the pass's counts file, which is under var/cycle/, so a test's write through `output_sink`'s helper would count toward the pass and trip the guard; `artifact_cycle.main` sets it on this process too.

    The power mode that run and check lines record (`cycle_timings.power_mode`) is pinned to null, because reading it spawns a command (`pmset`, and `powerprofilesctl` where that gives no mode) and a spawn marks the item's inputs untraced (`_audit`). The mode is read once per process, so without the pin the item marked would be whichever one first wrote a run or check line in its worker, and which items the contracts lane can skip would depend on the order the tests ran in. A test that reads the mode patches `cycle_timings._power_mode_read` back to an empty list.

    Three steps delete stale artifacts before rebuilding them: the unlink of run_build's three summaries and of gate:conform's summary, each just before its subprocess spawns, and the retention pass. Redirecting the constants covers the unlinks. Retention prunes the build logs under `cycle_paths.BUILD_LOGS_ROOT`, which the redirect covers, and it is switched off as well (`cycle_paths.RETENTION_ENABLED`), so `_finish` records a retention result with no lines and a test reaching a green finish with `record_greens` set prunes nothing. A test that wants the real retention calls `artifact_cycle.run_retention` with a plan whose `artifact_cycle.ROOT` points somewhere disposable, and a test asserting that `_finish` reaches retention sets the switch back on and patches `run_retention`. The readiness checklist is switched off the same way (`cycle_paths.READINESS_ENABLED`), because it reads the served corpus and the root autosave; a test asserting that `_finish` prints it sets the switch and patches `readiness_block`. The reload the cycle sends to a listening review server after an assets refresh or a pass that moved the served corpus is switched off too (`cycle_paths.REVIEW_RELOAD_ENABLED`), because it goes to the live port and would reload the reviewer's open tabs.

    Every constant is patched on `cycle_paths` and not on the cycle driver, because this file must not import the driver (the module docstring says why). The driver reads each of these through `cycle_paths.<NAME>` at call time, so the patch reaches it.
    """
    monkeypatch.setattr(cycle_paths, "CYCLE_SUMMARY", tmp_path / "cycle_summary.json")
    for name in GREEN_RECORDS:
        monkeypatch.setattr(cycle_paths, name, tmp_path / f"{name.lower().replace('_', '-')}.json")
    monkeypatch.setattr(
        cycle_paths,
        "BUILD_SUMMARY_FILES",
        {name: tmp_path / path.name for name, path in cycle_paths.BUILD_SUMMARY_FILES.items()},
    )
    monkeypatch.setattr(
        cycle_paths, "BUILD_FONTS", tuple(tmp_path / path.name for path in cycle_paths.BUILD_FONTS)
    )
    monkeypatch.setattr(cycle_paths, "BUILD_OUT", tmp_path / "build")
    monkeypatch.setattr(cycle_paths, "CONFORM_SUMMARY", tmp_path / cycle_paths.CONFORM_SUMMARY.name)
    monkeypatch.setattr(cycle_paths, "BUILD_LOGS_ROOT", tmp_path / "build-logs")
    monkeypatch.setattr(cycle_paths, "CYCLE_VAR", tmp_path / "cycle")
    monkeypatch.setattr(cycle_paths, "GATE_LOCK", tmp_path / "gate.lock")
    monkeypatch.setattr(cycle_paths, "RETENTION_ENABLED", False)
    monkeypatch.setattr(cycle_paths, "READINESS_ENABLED", False)
    monkeypatch.setattr(cycle_paths, "SNAPSHOT_INSTALL_ENABLED", False)
    monkeypatch.setattr(cycle_paths, "REVIEW_RELOAD_ENABLED", False)
    monkeypatch.setattr(cycle_timings, "JOURNAL", tmp_path / "cycle-timings.ndjson")
    monkeypatch.setattr(cycle_timings, "_power_mode_read", [None])
    for name in (
        cycle_timings.CYCLE_RUN_ENV,
        cycle_timings.OUTPUT_COUNTS_ENV,
        cycle_paths.GATE_LOCK_HOLDER_ENV,
    ):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def rust_programs(monkeypatch):
    """Have this process answer as it does while the Rust programs run (`engine/tools/programs.py`), for a test of what a key, a journal line or a command says then, in a suite run under either setting. The modules that spawn a program keep the binaries they loaded with."""
    monkeypatch.setattr(programs, "LANGUAGE", programs.RUST)


@pytest.fixture
def default_programs(monkeypatch):
    """Have this process answer as it does while the tree's default programs run, for a test of a command that refuses with the others (`programs.refusal`), in a suite run under either setting. The modules that spawn a program keep the binaries they loaded with."""
    monkeypatch.setattr(programs, "LANGUAGE", programs.DEFAULT)


@pytest.fixture
def run_crates(monkeypatch, rust_programs) -> Callable[..., None]:
    """Point the modules given that build and spawn a program at their Rust crates, as they stand once loaded under `AMS_PROGRAMS=rust`, for a test of how they build one, in a suite run under either setting."""

    def point(*modules) -> None:
        for module in modules:
            target = module.MANIFEST.parent / "target"
            monkeypatch.setattr(module, "BLOOD", False)
            monkeypatch.setattr(module, "BINARY", target / "release" / module.PACKAGE)
            monkeypatch.setattr(module, "LOCK_PATH", target / f".{module.PACKAGE}-relink.lock")

    return point


@pytest.fixture
def stop_dispositions():
    """Set SIGINT, SIGTERM and SIGHUP to the dispositions a process started from a terminal inherits, and restore the ones they had afterwards. A suite run inside a detached pass is under `nohup` and inherits SIGHUP ignored, and one in the background of a shell without job control inherits SIGINT ignored. The code that catches these signals (`artifact_cycle.stop_signals`, `kernel_exec._stop_signals_interrupt`) leaves an ignored one alone, so a test that stops this process with one of them, or asks what they are set to, takes this fixture."""
    stops = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {signum: signal.getsignal(signum) for signum in stops}
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    yield
    for signum, handler in before.items():
        signal.signal(signum, signal.SIG_DFL if handler is None else handler)


@pytest.fixture
def live_deletion_targets():
    """Return the live paths of the summaries a cycle unlinks before spawning run_build and gate:conform, which the autouse fixture redirects."""
    return list(LIVE_DELETION_TARGETS)


def run_temp_root(tmp_path_factory: pytest.TempPathFactory, config: pytest.Config) -> Path:
    """Return the base temporary directory the whole run shares. An xdist worker's basetemp is a directory inside the controller's, so under xdist the run's is its parent; a run without workers has only its own."""
    basetemp = tmp_path_factory.getbasetemp()
    return basetemp.parent if hasattr(config, "workerinput") else basetemp


def _build_once(
    tmp_path_factory: pytest.TempPathFactory,
    config: pytest.Config,
    name: str,
    build: Callable[[Path], object],
) -> Path:
    """Return the directory `name` under `run_temp_root`, which the first process of the run to ask for it fills by calling `build` on it and every other process reads as it stands, so a fixture scoped wider than a function is built once a run and not once an xdist worker.

    An exclusive lock beside the directory (`store_lock.hold_flock`) holds the other processes off until the build returns, and a record beside it, written last, marks the build done. For the length of the build the timings journal (`cycle_timings.JOURNAL`) is a file beside the record, as `_redirect_cycle_writes` points a test's, since a fixture scoped wider than a function is set up before that redirect: a corpus build's pool record, which the Rust build writes at any width, lands there and not in the live journal. A build that raised leaves no record, so the next process to ask removes what it left and builds again. The record holds what the build added to the input closure: its repo reads, the files of the modules it imported, and the crates and untraced children it spawned. A process that finds the build done adds the same to its own closure, so a test's recorded closure does not depend on which worker built the fixture.

    Every worker reads the one copy, so nothing writes into it once it is built; a test that changes a fixture's files works on its own copy.
    """
    if not _guard_installed:
        raise RuntimeError(
            "build_once runs only in the conftest pytest loaded; request the `build_once` fixture instead of importing it."
        )
    store_lock = announced_import("engine.review.store_lock")
    root = run_temp_root(tmp_path_factory, config)
    directory = root / name
    record = root / f"{name}.built.json"
    with store_lock.hold_flock(root / f"{name}.lock"):
        if record.is_file():
            built = json.loads(record.read_text(encoding="utf-8"))
            if _guard.active:
                for rel in built["reads"]:
                    _guard.read(rel)
                for prefix in built["crates"]:
                    _guard.crate(prefix)
                if built["untraced_inputs"]:
                    _guard.spawn()
            return directory
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()
        sink = _Sink()
        _guard.fixtures.append(sink)
        journal = cycle_timings.JOURNAL
        cycle_timings.JOURNAL = root / f"{name}.cycle-timings.ndjson"
        try:
            build(directory)
        finally:
            cycle_timings.JOURNAL = journal
            _guard.fixtures.pop()
        modules = {path for module in sink.module_names if (path := _module_file(module)) is not None}
        record.write_text(
            json.dumps(
                {
                    "reads": sorted(sink.reads | modules),
                    "crates": sorted(sink.crates),
                    "untraced_inputs": sink.untraced_inputs,
                }
            ),
            encoding="utf-8",
        )
    return directory


@pytest.fixture(scope="session")
def build_once(tmp_path_factory, pytestconfig) -> Callable[[str, Callable[[Path], object]], Path]:
    """Return `_build_once` bound to the run's temp-path factory and config, so a fixture calls `build_once(name, build)`. A test module requests this fixture instead of importing the function: pytest loads this file as the module `conftest`, so `import engine.conftest` executes a second copy whose audit guard pytest never configured, and a build through that copy would record an empty closure and replay none. `_build_once` refuses to run in such a copy."""
    return functools.partial(_build_once, tmp_path_factory, pytestconfig)
