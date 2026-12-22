"""`ams-build after-tables` (`engine/build-rs/src/after_tables.rs`), which runs in one process what a build runs once its tables are written, held to the Python it stands beside, `run_build._run_glyph_chain`, through `engine/tools/after_tables_parity.py`, over kernel builds of the pipeline's mini fixture compiled with this checkout's glyph files:

- the two write the same files, byte for byte, hand over the same shipped order and contexts, print the same lines but for seconds and peaks, count the same writes and return the same summary; a second run over the same outputs keeps every file on both sides; a run with no shipped order and no inventory, as a `--kern-only` pass runs, and a run over a layout-base leftover, are the same too; the Python's files come to stand in its directory in the order the binary's own tests hold its writes to (`parity.WRITE_ORDER`);
- each refusal a doctored input reaches (`REFUSALS`) is the same exception by class and message on both sides, with the same files written before it, which the case states: the chain's refusal of a table and of a glyph file, the kern stage's authoring error and broken invariant, the emission's two refusals, the compile's two, the intent's sources', and the kern inventory's of a Manual page;
- the request, the shipped order's framing, the answer's form, the masking of a line and the watchdog are held on their own.

A report that does not pass, a sidecar that does not cover the font and a font, plan or sidecar read-back refuses need the plan or the sidecar changed between the emission and read-back, inside the one process, so no input reaches them: the crate's own tests hold those three (`after_tables.rs`'s unit tests), each with the files written before it.

Every test that runs a binary takes `one_run`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one comparison of these tests runs at a time across the whole run.
"""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from engine.pipeline import build_exec, fixtures, kern_inventory, run_build
from engine.review import store_lock
from engine.test_glyph_chain_exec import REFUSALS as KERN_REFUSALS
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.tools import after_tables_parity as parity

REPO_ROOT = Path(__file__).resolve().parent.parent
# The files a run writes, in the order it writes them.
CHAIN_FILES = ("behavior_classes.json", "Senior-Regular.otf", "Senior-Bold.otf", "Senior.fea")
WRITTEN = (
    *CHAIN_FILES,
    "kern.tsv",
    "readback_summary.json",
    "kern-classes.json",
    "Senior.glyph-facts.json",
    "kern-inventory.json",
    "pipeline_summary.json",
)
# A glyph file whose glyph advances past the 16 bits a font and the intent hold.
WIDE_ADVANCE = "glyphs:\n  uniE000.prop:\n    advance_width: 2000\n"
DOCTORED = parity.DOCTORED_GLYPH_FILE


@pytest.fixture(scope="module")
def builds(tmp_path_factory) -> dict[str, parity.Subject]:
    """The mini fixture's tables, as `engine/test_glyph_chain_exec.py` builds them: `kernable`, with ·May's x-height exit declined `safe`, and `mini`, the fixture as it stands, whose kern stage refuses."""
    root = tmp_path_factory.mktemp("after-tables-parity")
    return {
        "kernable": parity.mini_subject(root / "kernable", kernable_spec(), commit="95521363"),
        "mini": parity.mini_subject(root / "mini", fixtures.mini_spec()),
    }


@pytest.fixture
def one_run(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide lock for the length of a test, as the module docstring says, the binary built before it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    build_exec.ensure_built()
    with store_lock.hold_flock(root / "after-tables-parity-one.lock"):
        yield


@pytest.mark.usefixtures("one_run")
def test_the_two_write_the_same_files_lines_and_counts_and_keep_them_on_a_second_run(builds, tmp_path):
    """Over the kernable mini build, the binary writes every file `_run_glyph_chain` writes, byte for byte, hands over the same shipped order, prints the same lines and counts the same writes, on a first run and on a second, which keeps every file on both sides."""
    compared = parity.compare(builds["kernable"], tmp_path, twice=True)
    assert compared.differences == ()
    assert set(compared.files) == set(WRITTEN)
    # The Python's files came to stand in its directory in the write order: the chain's four before `kern.tsv`, and each later one at a write of its own.
    assert compared.python[0].appeared == [sorted(CHAIN_FILES), *([name] for name in parity.WRITE_ORDER[4:])]
    first, second = compared.crate
    assert [phase["name"] for phase in first.phases] == list(parity.PHASES)
    assert first.summary is not None and first.summary == compared.python[0].summary
    assert first.summary["font"] == str(tmp_path / "out" / "Senior-Regular.otf")
    assert first.shipped is not None and set(first.shipped.contexts) == set(builds["kernable"].configs)
    assert [line.split("\t")[0] for line in first.counts] == ["changed"] * 6
    # The second run keeps the inventory by its stamp, which counts nothing, and every other file by its bytes.
    assert [line.split("\t")[0] for line in second.counts] == ["kept"] * 5
    labels = [line.split()[1] for line in first.lines if line.startswith("[t] ")]
    assert labels[-4:] == ["glyph_chain", "font_intent", "readback", "kern_inventory"]
    assert "commit=95521363" in next(line for line in first.lines if line.startswith("[t] readback "))
    assert next(line for line in second.lines if line.startswith("[t] kern_inventory ")).endswith("kept=true")


@pytest.mark.usefixtures("one_run")
def test_a_run_with_no_shipped_order_and_no_inventory_is_the_same(builds, tmp_path):
    """A `--kern-only` pass's chain hands over no shipped order and writes no inventory, and both sides leave the same files."""
    subject = dataclasses.replace(builds["kernable"], ship=False, inventory=False, commit=None)
    compared = parity.compare(subject, tmp_path)
    assert compared.differences == ()
    assert set(compared.files) == set(WRITTEN) - {"kern-inventory.json"}
    assert compared.crate[0].shipped is None
    assert [phase["name"] for phase in compared.crate[0].phases] == list(parity.PHASES[:3])


@pytest.mark.usefixtures("one_run")
def test_both_remove_the_layout_base_leftover(builds, tmp_path):
    """A layout-base file a build directory still holds is gone once the fonts are compiled, on both sides."""

    def prepare(out: Path) -> None:
        (out / run_build.LAYOUT_BASE_LEFTOVER).write_text("{}\n")

    compared = parity.compare(builds["kernable"], tmp_path, prepare=prepare)
    assert compared.differences == ()
    assert set(compared.files) == set(WRITTEN)


def _glyphs(directory: Path, text: str) -> parity.Doctor:
    return parity.Doctor(glyph_root=parity.glyph_checkout(directory, {DOCTORED: text}))


def _edited_tables(subject: parity.Subject, directory: Path) -> parity.Subject:
    """`subject` over a copy of its tables whose `ss05` head holds one bucket fewer than its rules, which the emission's fold refuses."""
    copied = parity.tables_copy(subject, directory)
    parity.edit_head(copied.tables_dir, "ss05", lambda head: head["buckets"].pop())
    return copied


# Each refusal: the build it is made of, how its comparison is made, the class it raises, how its message starts, or ends where it starts with a scratch path, and the files written before it.
REFUSALS: dict[
    str, tuple[str, Callable[[parity.Subject, Path], parity.Subject], str, str, tuple[str, ...]]
] = {
    "a stamp the heads do not carry": (
        "kernable",
        lambda subject, work: dataclasses.replace(subject, inputs="another-stamp"),
        "GlyphChainError",
        'windows-default.tsv.gz.head: the head is stamped "after-tables-parity" where the build is stamped "another-stamp"',
        (),
    ),
    "a glyph file's document that is a list": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject, doctor=_glyphs(work / "glyphs", parity.LIST_DOCUMENT)
        ),
        "GlyphChainError",
        f"{DOCTORED}: a document is not a mapping of glyphs, kern_groups, kerning, metadata",
        (),
    ),
    "a kern record that matches no break": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject, spec=_with_kern(subject.spec, "qsIt", *KERN_REFUSALS["E-KERN-UNMATCHED"])
        ),
        "KernError",
        "E-KERN-UNMATCHED: ",
        (),
    ),
    "an isolated cell that exits live": (
        "mini",
        lambda subject, work: subject,
        "KernInternalError",
        "qsMay.ss10 copies qsMay.loop.ex-y5",
        (),
    ),
    "a kern record that would move a join": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject, spec=_with_kern(subject.spec, "qsIt", _record("qsIt", -1, 0, family=("qsTea",)))
        ),
        "KernPlanError",
        "qsTea.half",
        ("kern.tsv",),
    ),
    "a table the fold refuses": (
        "kernable",
        lambda subject, work: _edited_tables(subject, work / "tables"),
        "EmitError",
        "ss05: the table carries",
        ("kern.tsv",),
    ),
    "a composite whose accent no record draws": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject, doctor=_glyphs(work / "glyphs", parity.UNDRAWN_ACCENT)
        ),
        "FontCompileError",
        "Composite glyph 'uniE000' references top accent 'undrawnaccent'",
        ("behavior_classes.json", "kern.tsv"),
    ),
    "a glyph that advances past 16 bits": (
        "kernable",
        lambda subject, work: dataclasses.replace(subject, doctor=_glyphs(work / "glyphs", WIDE_ADVANCE)),
        "FontCompileError",
        "glyph 'uniE000': its advance 100000 does not fit its table field",
        ("behavior_classes.json", "kern.tsv"),
    ),
    "two proportional keys of one name": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject, doctor=_glyphs(work / "glyphs", parity.PROPORTIONAL_TWICE)
        ),
        "FontSourceError",
        f"{DOCTORED}: glyph uniE000.alt.prop and {DOCTORED}: glyph uniE000.prop.alt both name uniE000.alt",
        (*CHAIN_FILES, "kern.tsv"),
    ),
    "a Manual page reference the inventory does not read": (
        "kernable",
        lambda subject, work: dataclasses.replace(
            subject,
            doctor=parity.Doctor(
                pages_root=parity.pages_checkout(
                    work / "pages", {kern_inventory.MANUAL_PAGES[0]: parity.UNREAD_REFERENCE}
                )
            ),
        ),
        "KernInventoryRefusal",
        f"{kern_inventory.MANUAL_PAGES[0]}:1: ",
        tuple(name for name in WRITTEN if name not in ("kern-inventory.json", "pipeline_summary.json")),
    ),
}


@pytest.mark.usefixtures("one_run")
@pytest.mark.parametrize("label", list(REFUSALS))
def test_each_refusal_is_the_python_s_with_the_same_files_before_it(builds, tmp_path, label):
    """A doctored input for each refusal: both sides raise the one class with the one message, print the same lines up to it, hand over the shipped order or not alike, and leave the same files, the ones the case states."""
    build, make, raised, starts, files = REFUSALS[label]
    compared = parity.compare(make(builds[build], tmp_path / "doctored"), tmp_path / "work")
    assert compared.differences == ()
    refused = compared.crate[0].refused
    assert refused is not None and refused[0] == raised
    assert starts and (refused[1].startswith(starts) or refused[1].endswith(starts)), refused[1]
    assert set(compared.files) == set(files)
    # The order is handed over once the emission has not refused, whatever the compile then says.
    emitted = "behavior_classes.json" in files
    assert (compared.crate[0].shipped is not None) == emitted


@pytest.mark.usefixtures("one_run")
def test_a_kern_authoring_error_carries_its_issues(builds, tmp_path):
    """The kern stage's authoring errors come as `kern.KernError` carries them, code and message apart, on both sides."""
    subject = dataclasses.replace(
        builds["kernable"],
        spec=_with_kern(builds["kernable"].spec, "qsIt", *KERN_REFUSALS["E-KERN-INCOMPARABLE"]),
    )
    compared = parity.compare(subject, tmp_path)
    assert compared.differences == ()
    issues = compared.crate[0].issues
    assert issues is not None and issues == compared.python[0].issues
    assert issues[0][0] == "E-KERN-INCOMPARABLE"
    refused = compared.crate[0].refused
    assert refused is not None
    assert refused[1] == "\n".join(f"{code}: {message}" for code, message in issues)


def test_the_request_names_what_the_python_chain_writes(builds, tmp_path):
    """The request holds the glyph chain's request with the build's emission and compile, the five files the chain's caller writes, the leftover, the commit, the checkout and the inventory's section; without a shipped order the emission answers the plan alone, and without an inventory the section is null."""
    subject = builds["kernable"]
    request = parity.request_document(subject, tmp_path, ship="/dev/fd/9")
    assert list(request) == [
        "format",
        "chain",
        "outputs",
        "leftover",
        "ship",
        "commit",
        "root",
        "inventory",
    ]
    chain = request["chain"]
    assert chain["outputs"] == dict.fromkeys(("kern_tsv", "kern_classes", "glyph_facts", "summary"))
    assert chain["answered"] == []
    assert chain["emit"]["answered"] == ["emitted_order", "plan"] and chain["emit"]["contexts"] is True
    assert chain["emit"]["outputs"]["behavior_classes"] == str(tmp_path / "behavior_classes.json")
    assert chain["compile"]["outputs"] == {
        "regular": str(tmp_path / "Senior-Regular.otf"),
        "bold": str(tmp_path / "Senior-Bold.otf"),
    }
    assert request["outputs"] == {
        "kern_tsv": str(tmp_path / "kern.tsv"),
        "readback_summary": str(tmp_path / "readback_summary.json"),
        "kern_classes": str(tmp_path / "kern-classes.json"),
        "glyph_facts": str(tmp_path / "Senior.glyph-facts.json"),
        "pipeline_summary": str(tmp_path / "pipeline_summary.json"),
    }
    assert request["leftover"] == str(tmp_path / run_build.LAYOUT_BASE_LEFTOVER)
    assert request["commit"] == "95521363" and request["root"] == str(REPO_ROOT)
    assert request["inventory"] == {
        "pages": [{"name": name, "path": str(REPO_ROOT / name)} for name in kern_inventory.MANUAL_PAGES],
        "glyph_names": str(kern_inventory.GLYPH_NAMES),
        "target": str(tmp_path / "kern-inventory.json"),
    }
    alone = parity.request_document(
        dataclasses.replace(subject, ship=False, inventory=False), tmp_path, ship=None
    )
    assert alone["chain"]["emit"]["answered"] == ["plan"] and alone["chain"]["emit"]["contexts"] is False
    assert alone["ship"] is None and alone["inventory"] is None


def test_the_two_write_orders_are_one():
    """The order the harness holds the Python to (`parity.WRITE_ORDER`) is the order `after_tables.rs`'s unit test holds the binary's recorded sequence to (its `WRITE_ORDER`), less the shipped order's hand-off and the leftover's removal, which leave no file."""
    source = (REPO_ROOT / "engine" / "build-rs" / "src" / "after_tables.rs").read_text(encoding="utf-8")
    listed = re.search(r"const WRITE_ORDER: \[&str; \d+\] = \[(.*?)\];", source, re.S)
    assert listed is not None
    names = re.findall(r'"([^"]+)"', listed.group(1))
    assert [name for name in names if name in parity.WRITE_ORDER] == list(parity.WRITE_ORDER)
    assert [name for name in names if name not in parity.WRITE_ORDER] == [
        "shipped-order",
        run_build.LAYOUT_BASE_LEFTOVER,
    ]
    assert (
        names.index("kern.tsv") < names.index("shipped-order") < names.index(run_build.LAYOUT_BASE_LEFTOVER)
    )
    assert names.index(run_build.LAYOUT_BASE_LEFTOVER) < names.index("readback_summary.json")


def test_files_that_stand_out_of_the_write_order_are_named():
    """Files that first stand in the directory at one write are in no order among themselves; a file that stands there before one the order puts first, as `kern.tsv` before the fonts, and a file the order does not list, are named."""
    chain = ["Senior-Bold.otf", "Senior-Regular.otf", "Senior.fea", "behavior_classes.json"]
    rest = [[name] for name in parity.WRITE_ORDER[4:]]
    assert parity.order_differences([chain, *rest]) == []
    assert parity.order_differences([["kern.tsv"], chain, *rest[1:]]) == [
        "kern.tsv is written before behavior_classes.json, which the write order puts first"
    ]
    assert parity.order_differences(
        [chain, ["kern.tsv"], ["kern-classes.json"], ["readback_summary.json"]]
    ) == ["kern-classes.json is written before readback_summary.json, which the write order puts first"]
    assert parity.order_differences([chain, ["stray.json"]]) == [
        "stray.json is written, which the write order does not list"
    ]


def test_a_shipped_order_is_read_by_its_line_s_counts():
    """The order and the contexts are the bytes the first line counts, in its order, and bytes of any other form are refused."""
    line = json.dumps(
        {"format": parity.SHIPPED_FORMAT, "order": 5, "contexts": [["default", 2], ["ss03", 0]]}
    )
    shipped = parity.decode_shipped(line.encode() + b"\norderab")
    assert shipped == parity.Shipped(b"order", {"default": b"ab", "ss03": b""})
    for data in (
        b"",
        b"order",
        line.encode() + b"\norder",
        line.encode() + b"\norderabc",
        json.dumps({"format": "other", "order": 0, "contexts": []}).encode() + b"\n",
        json.dumps({"format": parity.SHIPPED_FORMAT, "order": 0, "contexts": [["a", 0], ["a", 0]]}).encode()
        + b"\n",
        *(
            json.dumps({"format": parity.SHIPPED_FORMAT, "order": order, "contexts": contexts}).encode()
            + b"\nab"
            for order, contexts in (
                (-1, [["default", 3]]),
                (-1, [["default", 1]]),
                (0, [["default", -1], ["ss03", 1]]),
                (3, [["default", -1]]),
                (0, [["default", 3], ["ss03", -1]]),
                (True, [["default", 1]]),
                (1, [[None, 1]]),
            )
        ),
    ):
        with pytest.raises(parity.AnswerError):
            parity.decode_shipped(data)


def _ran(*names: str) -> list[dict]:
    return [{"name": name, "seconds": 1.5, "resident": 3, "footprint": None} for name in names]


def test_an_answer_outside_the_specification_is_refused():
    """An answer holds its format, a summary with every phase of the run or a refusal with the phases its class ends the run after, in the run's order, and a kern error's issues; anything else is refused, a run short of a phase and a null refusal among them."""

    def decoded(answer: dict, **rest) -> dict:
        return parity.decode_answer(json.dumps(answer).encode() + b"\n", **rest)

    good = {"format": parity.ANSWER_FORMAT, "phases": _ran(*parity.PHASES), "summary": {"configs": []}}
    bare = {**good, "phases": _ran(*parity.PHASES[:3])}
    assert decoded(good) == good
    assert decoded(bare, inventory=False) == bare
    refused = {
        "format": parity.ANSWER_FORMAT,
        "phases": [],
        "refused": {"class": "KernError", "message": "E: m", "issues": [["E", "m"]]},
    }
    assert decoded(refused) == refused
    of_inventory = {**refused, "phases": _ran(*parity.PHASES[:3])}
    assert decoded(of_inventory) == of_inventory
    emission = {**refused, "phases": _ran("glyph_chain"), "refused": {"class": "EmitError", "message": "m"}}
    assert decoded(emission) == emission
    for answer in (
        {**good, "format": "ams-after-tables/0"},
        {"format": parity.ANSWER_FORMAT, "phases": _ran(*parity.PHASES)},
        {**good, "refused": {"class": "EmitError", "message": "m"}},
        {**good, "phases": []},
        bare,
        {**good, "phases": _ran("glyph_chain", "readback", "font_intent", "kern_inventory")},
        {**good, "phases": [{**phase, "resident": 1.5} for phase in good["phases"]]},
        {**good, "phases": [{**phase, "seconds": True} for phase in good["phases"]]},
        {**good, "phases": [{**phase, "name": None} for phase in good["phases"]]},
        {**good, "summary": None},
        {"format": parity.ANSWER_FORMAT, "phases": [], "refused": None},
        {**refused, "phases": _ran("glyph_chain")},
        {**refused, "refused": {"class": "KernError", "message": "E: m"}},
        {**emission, "phases": []},
        {**emission, "refused": {"class": "EmitError", "message": "m", "issues": []}},
        {**emission, "refused": {"class": "OtherError", "message": "m"}},
    ):
        with pytest.raises(parity.AnswerError):
            decoded(answer)
    with pytest.raises(parity.AnswerError):
        decoded(good, inventory=False)
    with pytest.raises(parity.AnswerError):
        parity.decode_answer(json.dumps(good).encode())


def test_a_line_s_seconds_and_peaks_are_masked_and_nothing_else():
    assert parity.masked("[t] readback 0.2s commit=95521363 settle_rules=4 rss_gb=0.43") == (
        "[t] readback *s commit=95521363 settle_rules=4 rss_gb=*"
    )
    assert parity.masked("[t] font_intent 12.0s") == "[t] font_intent *s"
    assert parity.masked("[phase] readback") == "[phase] readback"
    assert (
        parity.masked("[warn] the feature text: 0.2s rss_gb=1.00")
        == "[warn] the feature text: 0.2s rss_gb=1.00"
    )


def test_the_watchdog_kills_a_binary_that_runs_too_long_or_holds_too_much(monkeypatch, tmp_path):
    """`run_request` kills the process it started once it runs past its seconds or holds more than its bytes resident, and raises `Watched`."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)

    def spawn(arguments, *, stdin, pass_fds=()):
        return subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    monkeypatch.setattr(build_exec, "spawn", spawn)
    with pytest.raises(parity.Watched, match="ran past 0.2 seconds"):
        parity.run_request(tmp_path / "spec.json", {}, seconds=0.2)
    with pytest.raises(parity.Watched, match="bytes resident, past 1000"):
        parity.run_request(tmp_path / "spec.json", {}, most_bytes=1000)


def test_the_watchdog_keeps_its_time_limit_when_no_resident_set_reads(monkeypatch):
    """A resident set that does not read leaves the time limit standing over a process still running, and a process that has exited is watched no further, reaped or not, and is left for its caller to reap."""
    monkeypatch.setattr(parity.peak_rss, "resident_bytes", lambda pid: None)
    watchdog = parity._Watchdog(0.2, parity.WATCH_RESIDENT_LIMIT)
    waiting = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    watchdog.watch(waiting, "a process that waits")
    try:
        assert waiting.wait(timeout=30) != 0
    finally:
        waiting.kill()
        waiting.communicate()
        watchdog.close()
    with pytest.raises(parity.Watched, match="a process that waits ran past 0.2 seconds"):
        watchdog.check()

    watchdog = parity._Watchdog(30.0, parity.WATCH_RESIDENT_LIMIT)
    exited = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
    watchdog.watch(exited, "a process that exits")
    watchdog._threads[0].join(timeout=20)
    assert not watchdog._threads[0].is_alive() and exited.returncode is None
    assert exited.wait() == 3
    watchdog.close()
    watchdog.check()


def test_a_directory_a_comparison_empties_may_not_overlap_one_it_reads(builds, monkeypatch, tmp_path, capsys):
    """`--build` and `--out` are refused when either lies in the other, before anything is built or removed, and `compare` refuses tables that lie in a directory it empties, reached by a link too, with every file left."""
    monkeypatch.setattr(build_exec, "ensure_built", lambda: pytest.fail("the overlap is refused first"))
    build = tmp_path / "scratch" / "live" / "out"
    build.mkdir(parents=True)
    (build / "held").write_text("held")
    for given, out in ((build, tmp_path / "scratch"), (build, build), (build, build / "deeper")):
        with pytest.raises(SystemExit) as stopped:
            parity.main(["--build", str(given), "--out", str(out)])
        assert stopped.value.code == 2
        assert "--build and --out overlap" in capsys.readouterr().err
    linked = tmp_path / "linked"
    linked.symlink_to(tmp_path / "scratch" / "live", target_is_directory=True)
    for work in (tmp_path / "scratch" / "live", linked):
        with pytest.raises(ValueError, match="is only read"):
            parity.compare(dataclasses.replace(builds["kernable"], tables_dir=build), work)
    assert [path.name for path in tmp_path.rglob("*") if path.is_file()] == ["held"]
    parity.refuse_overlap(build, tmp_path / "scratch" / "live" / "python")
    parity.refuse_overlap(tmp_path / "absent", tmp_path / "scratch")


def test_a_file_that_is_not_the_build_directory_s_fails_the_live_comparison(monkeypatch, tmp_path, capsys):
    """The live comparison exits 1 when a font or the inventory the binary writes is not the build directory's own, one the build lacks among them, though the two sides agree, and 0 when each is."""
    build, out = tmp_path / "build", tmp_path / "out"
    made = out / "live" / "crate"
    for directory in (build, made):
        directory.mkdir(parents=True)
        for name in parity.BUILD_OUTPUTS:
            (directory / name).write_text(name)
    side = parity.Side({"total_glyphs": 3}, None, None, [], None, [])
    monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
    monkeypatch.setattr(parity.spec_load, "load_default_spec", lambda: None)
    monkeypatch.setattr(parity, "live_subject", lambda spec, build, *, commit: None)
    monkeypatch.setattr(
        parity,
        "compare",
        lambda subject, work, *, twice: parity.Compared((), side.ended(), (), (side,), (side,)),
    )
    argv = ["--build", str(build), "--out", str(out)]
    assert parity.main(argv) == 0
    (build / run_build.BOLD_FONT).unlink()
    assert parity.main(argv) == 1
    (build / run_build.BOLD_FONT).write_text("another font")
    assert parity.main(argv) == 1
    assert f"live {run_build.BOLD_FONT}: the binary's is NOT the build directory's" in capsys.readouterr().out
