import os
import re
import subprocess
import sys
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any, TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from engine.tools.pins_exec import CheckedPin, TextChecker
    from engine.tools.pyright_gate import Check

ROOT = Path(__file__).resolve().parent

# The session's state: `_published` once the session has published the six fonts into site/ (`_publish_fonts`), in this process or, on a worker, in the controller; `_sweep_built` once a controller has built the sweep binary for its workers (`_build_sweep`); and each root's pins as the checker found them, by page, once that root's one check has run (`_checked_pin`).
_font_cache: dict[Any, Any] = {}

# The key of a worker's input that says its controller built the sweep binary before starting it (`pytest_configure_node`).
SWEEP_BUILT_INPUT = "ams_sweep_built"

# The pyright check that pytest_configure starts on an engine-only run, for pytest_sessionfinish to join. It is popped, not read, so nothing is waited on twice.
_deferred_pyright: list["Check"] = []


def _join_deferred_pyright(interrupted: bool) -> int:
    if not _deferred_pyright:
        return 0
    check = _deferred_pyright.pop()
    if interrupted:
        check.abandon()
        return 0
    return check.wait()


def _make_env() -> dict[str, str]:
    # The children this file starts, pyright and the publish, run without the MAKEFLAGS and MFLAGS a parent make exports to its recipe. subprocess.run closes inherited fds by default, so a make one of them started would get the jobserver auth string without its fds and print "jobserver unavailable: using -j1".
    env = os.environ.copy()
    env.pop("MAKEFLAGS", None)
    env.pop("MFLAGS", None)
    return env


def _is_engine_only(config: pytest.Config) -> bool:
    engine = (ROOT / "engine").resolve()
    invocation_dir = Path(config.invocation_params.dir)
    targets = [(invocation_dir / arg.split("::", 1)[0]).resolve() for arg in config.args]
    return bool(targets) and all(target == engine or engine in target.parents for target in targets)


def _publish_fonts() -> None:
    """Publish the six fonts the font suite checks into site/ through engine/tools/build_fonts.py's command in a child, which writes nothing when the fonts on disk already hold the bytes. It is a child because that module reaches engine.pipeline, which no import of this file may (`TestTheConftestsStayLeaves` in engine/test_contracts_closure.py). A session never starts a table build, so the command runs without `--build`: when the build's Senior is stale it refuses, naming the build command, and the session fails with its message."""
    result = subprocess.run(
        [sys.executable, "-m", "engine.tools.build_fonts"],
        cwd=ROOT,
        check=False,
        env=_make_env(),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise pytest.UsageError(f"the fonts the suite checks did not publish into site/: {message}")
    _font_cache["_published"] = True


def _pin_pages() -> list[Path]:
    """Return the pin pages under the repository, the pages whose `data-expect` pins the session collects as items (`pins_exec.PIN_PAGES`, which engine/test_pin_checker_runs.py holds to the checker's)."""
    from engine.tools import pins_exec

    return [ROOT / page for page in pins_exec.PIN_PAGES]


def _collects_pin_pages(config: pytest.Config) -> bool:
    """Return whether the session's targets reach a pin page: a target that is one, or a directory that holds one. Deselection is not read, so a session that deselects every pin still counts, which costs it only the binary's build."""
    invocation_dir = Path(config.invocation_params.dir)
    targets = [(invocation_dir / arg.split("::", 1)[0]).resolve() for arg in config.args]
    return any(target == page or target in page.parents for target in targets for page in _pin_pages())


def _build_sweep() -> None:
    """Build the sweep binary the pin items check the pins in (`sweep_binary.ensure_built`), so the workers this controller starts find it built (`pytest_configure_node`) and compile nothing of their own. A build that fails stops the session with its message. A session whose targets reach no pin page builds nothing here; a test of it that runs the binary builds it in its own process."""
    from engine.tools import sweep_binary

    try:
        sweep_binary.ensure_built()
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        raise pytest.UsageError(
            f"the sweep binary the suite checks the pins with did not build: {error}"
        ) from None
    _font_cache["_sweep_built"] = True


# The earliest hook a conftest runs, before pytest parses the command line whole, so a session in another interpreter stops here even when that interpreter lacks pytest-xdist and would otherwise stop on `-n` as an unknown argument (`pytest_guards.foreign_environment`).
def pytest_addoption(parser: pytest.Parser) -> None:
    from engine.tools import pytest_guards

    refusal = pytest_guards.foreign_environment(ROOT, os.environ, sys.prefix, sys.path)
    if refusal is not None:
        raise pytest.UsageError(refusal)


def pytest_configure(config: pytest.Config) -> None:
    # Under xdist the controller runs no tests, so it never triggers the lazy publish in _pin_font_paths. Publish once here, and build the sweep binary when the session's targets reach a pin page (`_collects_pin_pages`), before the workers spawn, and mark the fonts published so each worker skips the publish it would otherwise run before its first pin; a worker whose controller built the binary takes that build instead of looking at the sources again.
    if hasattr(config, "workerinput"):
        _font_cache["_published"] = True
        if config.workerinput.get(SWEEP_BUILT_INPUT):  # pyright: ignore[reportAttributeAccessIssue]
            from engine.tools import sweep_binary

            sweep_binary.adopt_parent_build()
        return
    if config.getoption("dist", "no") == "no":
        return
    # An engine-only run reads no site font, so it publishes nothing and builds no binary for its workers, and its pyright check is deferred for pytest_sessionfinish to join, so it runs beside the xdist pool instead of before it. Any other run publishes the fonts, and builds the binary when it collects a pin page, with the check running beside them.
    from engine.tools import pyright_gate

    pyright = pyright_gate.begin(os.environ, ROOT, env=_make_env())
    if _is_engine_only(config):
        if pyright is not None:
            _deferred_pyright.append(pyright)
        return
    try:
        _publish_fonts()
        if _collects_pin_pages(config):
            _build_sweep()
    except pytest.UsageError:
        if pyright is not None:
            pyright.abandon()
        raise
    if pyright is not None and pyright.wait() != 0:
        raise pytest.UsageError("pyright type check failed (see output above)")


# Only a session that runs its tests in its own process collects here: an xdist controller collects nothing, and a worker has `workerinput`. A collect-only session runs nothing, so it is never refused. The count is of the files whose items survived deselection (`-k`, `-m`, node ids), so `-n 0` on one id in a large file passes (`pytest_guards.serial_session`).
def pytest_collection_finish(session: pytest.Session) -> None:
    config = session.config
    if hasattr(config, "workerinput") or config.option.collectonly:
        return
    from engine.tools import pytest_guards

    files = len({item.path for item in session.items})
    refusal = pytest_guards.serial_session(files, os.environ, xdist=config.pluginmanager.has_plugin("xdist"))
    if refusal is not None:
        raise pytest.UsageError(refusal)


# What one font-suite worker holds at its peak. Nothing here divides by it, because the cores limit this pool before memory does (see the hook below). The artifact cycle reads it to estimate `make test`'s pool as a co-resident term when another step shares the machine. Its measurement set is the peak-RSS summary line below, which measured these workers at 0.08–0.10 GB each across runs. Each worker also waits on an `ams-sweep` child of about 0.01 GB while it checks pins or shapes texts (`pins_exec`), which the line, a worker's own peak, leaves out. The constant is the highest worker reading plus the child's, rounded up to the tenth of a gigabyte, for the reason kernel_exec.DELTA_SLOT_BYTES errs high: a per-unit cost that errs low can put the machine into swap, while one that errs high only narrows a pool.
FONT_SUITE_WORKER_BYTES = 200_000_000


# Returns the machine's usable cores for `-n auto` everywhere in the repo: the cores this process may run on, counting the affinity mask and any cgroup CPU quota, which os.cpu_count() ignores. A font-suite worker costs only FONT_SUITE_WORKER_BYTES, so the cores limit that pool before memory does. No engine-suite worker reads a live build artifact (engine/conftest.py's audit guard checks this), so `uv run pytest engine/`, a single engine test file, a mixed `pytest engine/ test/`, and `pytest .` all get the same width. memory_budget is imported inside the hook because every pytest run loads this file but only runs that request `-n auto` call the hook. This firstresult hook overrides xdist's own, which is where PYTEST_XDIST_AUTO_NUM_WORKERS is normally read, so this hook reads the variable itself. The variable overrides the default in every collection mode. This hook and `pytest_testnodedown` are optional, as is engine/conftest.py's, so a session run with `-p no:xdist` registers them without the plugin that defines them and runs serially.
@pytest.hookimpl(optionalhook=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> int:
    override = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if override:
        return max(1, int(override))
    from engine.tools.memory_budget import usable_cores

    return usable_cores()


# Peak RSS per xdist worker. Each worker reports its own peak at session finish through workeroutput, the controller collects them as nodes shut down, and the terminal summary prints one line, so every run measures what `-n auto` costs in memory. Figures are decimal GB, formatted by engine.tools.peak_rss.
_worker_peak_rss: dict[str, int] = {}


# tryfirst makes the controller's half the outermost wrapper, outside the terminal reporter's and xdist's, so the `pyright:` line prints below the pytest summary and the wait for pyright is not counted in the summary's time. test_pyright_gate checks the flag. The worker's half writes its peak before yielding, because xdist's wrapper, nested inside this one, sends workeroutput before this one resumes.
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> Generator[None, object, object]:
    if hasattr(session.config, "workerinput"):
        from engine.tools.peak_rss import peak_rss_self_bytes

        workeroutput = session.config.workeroutput  # pyright: ignore[reportAttributeAccessIssue]
        workeroutput["peak_rss_bytes"] = peak_rss_self_bytes()
        return (yield)
    interrupted = True
    try:
        result = yield
        interrupted = exitstatus == pytest.ExitCode.INTERRUPTED
    finally:
        returncode = _join_deferred_pyright(interrupted)
    if returncode != 0:
        pytest.exit("pyright type check failed (see output above)", returncode=pytest.ExitCode.USAGE_ERROR)
    return result


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node) -> None:
    if _font_cache.get("_sweep_built"):
        node.workerinput[SWEEP_BUILT_INPUT] = True


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error) -> None:
    payload = getattr(node, "workeroutput", None) or {}
    peak = payload.get("peak_rss_bytes")
    if isinstance(peak, int):
        _worker_peak_rss[str(node.gateway.id)] = peak


def pytest_terminal_summary(terminalreporter, exitstatus, config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        return
    from engine.tools.cycle_timings import POOL_UNIT_ENV, gateway_order, record_pool
    from engine.tools.peak_rss import format_gb, peak_rss_self_bytes

    controller_peak = peak_rss_self_bytes()
    line = f"peak RSS (GB): controller {format_gb(controller_peak)}"
    if _worker_peak_rss:
        workers = ", ".join(
            f"{ident} {format_gb(peak)}"
            for ident, peak in sorted(_worker_peak_rss.items(), key=gateway_order)
        )
        line += f"; workers {workers}"
    terminalreporter.write_line(line)

    # Records the same measurement in the cycle-timings journal so `make job-costs` can compare it with the checked-in constants (FONT_SUITE_WORKER_BYTES above, the corpus build's constants in engine/tools/artifact_cycle.py). Only a pool whose caller set POOL_UNIT_ENV is recorded, so an unlabeled `uv run pytest` writes nothing. The width comes from the resolved numprocesses, not len(_worker_peak_rss): xdist resolves "auto" through the hook above during pytest_cmdline_main, so the option holds the width the pool ran at, while the peaks dict is one short whenever a node dies without returning its workeroutput. cycle_timings is imported inside the hook because this file is loaded by every pytest run and by tools that are not pytest, while only a controller reaches this line. Its `gateway_order` also sorts the printed line above, so both list the workers in the same order. POOL_UNIT_ENV is only ever set on a child's own environment dict, never on os.environ, so a nested pytest cannot inherit a stale unit name and record its pool under another name.
    unit = os.environ.get(POOL_UNIT_ENV, "").strip()
    width = getattr(config.option, "numprocesses", None)
    if unit and _worker_peak_rss and isinstance(width, int) and width >= 1:
        record_pool(
            unit,
            width=width,
            worker_peaks=dict(_worker_peak_rss),
            controller_peak_bytes=controller_peak,
        )


def _pin_font_paths() -> dict[str, Path]:
    """Return the paths the pin items and the regression checks read: each pin font's by the run font it shapes (`senior`, `junior`), and the Senior's glyph-facts sidecar (`glyph_facts`), read beside the build it was copied from (`suite_fonts.glyph_facts_path`). The fonts are published first when this process has not published them (a run without xdist)."""
    if "_published" not in _font_cache:
        _publish_fonts()
    from engine.tools import suite_fonts

    return {**suite_fonts.font_paths(ROOT), "glyph_facts": suite_fonts.glyph_facts_path(ROOT)}


# The Senior under site/ with its glyph-facts sidecar, as the pin checker's text check reads them, for the any-of regression checks in test/test_any_of_expectations.py and the contextual checks in test/test_contextual_shaping.py.
@pytest.fixture(scope="session")
def senior_checker() -> "TextChecker":
    from engine.tools import pins_exec

    paths = _pin_font_paths()
    return pins_exec.TextChecker(paths["senior"], paths["glyph_facts"])


# Only a pin page is collected for its pins: no other page is read by the pin checker's strict scanner, and a session that collects none never runs the binary at collection.
def pytest_collect_file(parent: pytest.Collector, file_path: Path) -> "ShapingFile | None":
    if file_path.suffix == ".html" and file_path.resolve() in _pin_pages():
        return ShapingFile.from_parent(parent, path=file_path)
    return None


class ShapingFile(pytest.File):
    """A pin page: one item per `data-expect` pin, as the pin checker's collector reads the page (`pins_exec.check_pins` given no font, which checks nothing)."""

    def collect(self) -> Iterator["ShapingItem"]:
        from engine.tools import pins_exec

        root, page = ROOT, self.path.resolve().relative_to(ROOT).as_posix()
        seen_ids: dict[str, int] = {}
        for index, pin in enumerate(pins_exec.check_pins(root, pages=[page])):
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", pin.text).strip("_")[:40]
            if not slug:
                slug = re.sub(r"[^a-zA-Z0-9]+", "_", pin.expect).strip("_")[:40]
            slug = f"{pin.line}:{slug}"
            if slug in seen_ids:
                seen_ids[slug] += 1
                slug = f"{slug}_{seen_ids[slug]}"
            else:
                seen_ids[slug] = 0
            yield ShapingItem.from_parent(self, name=slug, root=root, index=index, pin=pin)


def _checked_pin(item: "ShapingItem") -> "CheckedPin":
    """Return the item's pin as the checker found it against the fonts under site/. The first item of a root checks every pin page the session collected under that root in one run of the binary (`pins_exec.check_pins`), and the answer is kept for the rest of the session. A page's checked pins must be the ones its collection read, in the same order, or the item fails, since the page changed in between."""
    key = ("checked", item.root)
    if key not in _font_cache:
        from engine.tools import pins_exec

        paths = _pin_font_paths()
        pages = list(
            dict.fromkeys(
                other.pin.page
                for other in item.session.items
                if isinstance(other, ShapingItem) and other.root == item.root
            )
        )
        by_page: dict[str, list["CheckedPin"]] = {page: [] for page in pages}
        for pin in pins_exec.check_pins(
            item.root,
            pages=pages,
            senior=paths["senior"],
            glyph_facts=paths["glyph_facts"],
            junior=paths["junior"],
        ):
            by_page[pin.page].append(pin)
        _font_cache[key] = by_page
    checked = _font_cache[key][item.pin.page]
    pin = checked[item.index] if item.index < len(checked) else None
    collected = item.pin
    if pin is None or (pin.line, pin.text, pin.expect, pin.features, pin.runs, pin.pending) != (
        collected.line,
        collected.text,
        collected.expect,
        collected.features,
        collected.runs,
        collected.pending,
    ):
        raise AssertionError(f"{collected.source}: the page changed between the collection and the check")
    return pin


class ShapingItem(pytest.Item):
    """One pin, checked against the fonts under site/ by the checker the build's pin gate runs (`pins_exec.check_pins`, `_checked_pin`). A pending pin (`pins_exec.PENDING_ATTRIBUTE`) is an expected failure, and fails once it passes, so its mark cannot outlive the disagreement it records. A pin the checker finds invalid, or whose shaping it refuses, fails whether or not it is pending."""

    def __init__(self, name: str, parent: pytest.Item, root: Path, index: int, pin: "CheckedPin") -> None:
        super().__init__(name, parent)
        self.root = root
        self.index = index
        self.pin = pin

    def setup(self) -> None:
        _pin_font_paths()

    def runtest(self) -> None:
        from engine.tools.pins_exec import PENDING_ATTRIBUTE

        pin = _checked_pin(self)
        status = pin.status
        if status == "pass":
            return
        if status == "pending":
            pytest.xfail(f"pending ({pin.pending}): {pin.message()}")
        if status == "pending-passes":
            raise AssertionError(
                f"{pin.source}: {pin.expect!r} passes on the fonts but carries {PENDING_ATTRIBUTE}={pin.pending!r}; remove the attribute, and any mention of the pin in an open GitHub issue"
            )
        raise AssertionError(pin.message())

    def reportinfo(self) -> tuple[Path, int, str]:
        return self.path, self.pin.line - 1, self.name

    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException], style: str | None = None) -> str:
        return str(excinfo.value)
