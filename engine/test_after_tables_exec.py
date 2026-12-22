"""Tests for the boundary between the build and the build crate's after-tables run (`engine/pipeline/after_tables_exec.py`): the request it writes, the shipped order it hands over while the run goes on, the console lines it passes on, the answer it decodes, the exception each refusal is raised as, the deadline, and what a process that dies leaves. What a run writes, in which order, and which files stand when each refusal ends it are held by the crate's own tests (`engine/build-rs/tests/after_tables.rs` and the unit tests of `engine/build-rs/src/after_tables.rs`).

The first tests run the binary over a kernel build of the pipeline's mini fixture. The rest hand the module a stand-in process: a Python script that reads the request, writes lines, an order and an answer as its test says, and exits or does not.
"""

from __future__ import annotations

import errno
import gzip
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import (
    after_tables_exec,
    build_exec,
    compile_exec,
    conform,
    defects,
    fixtures,
    glyph_chain_exec,
    kern,
    kern_inventory,
    kernel_exec,
    run_build,
    table_build_exec,
)
from engine.pipeline import table as table_module
from engine.pipeline.after_tables_exec import AfterTablesRunError, ShippedOrder
from engine.test_glyph_chain_exec import _record, _with_kern, kernable_spec
from engine.tools import cycle_timings, peak_rss

STAMP = "after-tables-exec"
CONFIGS = conform.SETTLEMENT_CONFIGS
CHAIN_FILES = {"behavior_classes.json", "Senior-Regular.otf", "Senior-Bold.otf", "Senior.fea", "kern.tsv"}
READ_BACK_FILES = {"readback_summary.json", "kern-classes.json", "Senior.glyph-facts.json"}


@pytest.fixture(scope="module")
def build(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("after-tables-exec") / "build"
    table_build_exec.build_tables(kernable_spec(), directory, inputs=STAMP)
    return directory


def _run(spec, tables: Path, out: Path, *, inputs: str = STAMP, **rest) -> after_tables_exec.Answer:
    out.mkdir(exist_ok=True)
    return after_tables_exec.run(
        spec,
        tables,
        list(CONFIGS),
        inputs,
        out,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(run_build.CONTACT_ALLOW_YAML),
        **rest,
    )


def _names(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def _checkout(directory: Path, edits: dict[str, str]) -> Path:
    """A checkout under `directory` of what a run reads beside the spec and the tables, the glyph files, the glyph-name map and the Manual pages of this one, with `edits` written over or beside them."""
    glyph_files, names = compile_exec.font_data()
    pages = [compile_exec.REPO_ROOT / page for page in kern_inventory.MANUAL_PAGES]
    for path in (*glyph_files, names, *pages):
        target = directory / path.relative_to(compile_exec.REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    for relative, text in edits.items():
        (directory / relative).write_text(text)
    return directory


def test_the_request_names_what_the_run_reads_and_where_it_writes(build, tmp_path):
    """The request is after_tables.rs's: the glyph chain's request, writing and answering nothing of its own, with the emission the run needs (the plan, and the order and contexts only for a run that ships them), the compile over every glyph file, each file's path under the build directory, the leftover, the commit, the checkout and the kern inventory's section."""

    def document(**rest: Any) -> dict[str, Any]:
        return after_tables_exec.request_document(
            kernable_spec(),
            build,
            ["default", "ss03"],
            STAMP,
            tmp_path,
            namer_dots=glyph_chain_exec.namer_dot_glyphs(),
            allow={"b", "a"},
            **rest,
        )

    whole = document(commit="95521363", inventory=True, ship="/dev/fd/9")
    chain = whole.pop("chain")
    glyph_files, names = compile_exec.font_data()
    root = compile_exec.REPO_ROOT
    at = lambda name: str(tmp_path / name)  # noqa: E731
    assert whole == {
        "format": "ams-after-tables-request/1",
        "outputs": {
            "kern_tsv": at("kern.tsv"),
            "readback_summary": at("readback_summary.json"),
            "kern_classes": at("kern-classes.json"),
            "glyph_facts": at("Senior.glyph-facts.json"),
            "pipeline_summary": at("pipeline_summary.json"),
        },
        "leftover": at("Senior-Regular.layout-base.json"),
        "ship": "/dev/fd/9",
        "commit": "95521363",
        "root": str(root),
        "inventory": {
            "pages": [
                {"name": page, "path": str(root / page)}
                for page in ("site/the-manual.html", "site/index.html")
            ],
            "glyph_names": str(root / "postscript_glyph_names.yaml"),
            "target": at("kern-inventory.json"),
        },
    }
    emit, compiled = chain.pop("emit"), chain.pop("compile")
    assert chain == glyph_chain_exec.request_document(
        kernable_spec(),
        build,
        ["default", "ss03"],
        STAMP,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow={"a", "b"},
    )
    assert emit["midword"] is None and emit["contexts"] is True
    assert emit["answered"] == ["emitted_order", "plan"]
    assert {name: path for name, path in emit["outputs"].items() if path is not None} == {
        "behavior_classes": at("behavior_classes.json")
    }
    assert compiled == {
        "glyph_files": [str(path) for path in glyph_files],
        "glyph_names": str(names),
        "outputs": {"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")},
        "fea": at("Senior.fea"),
    }
    bare = document(commit=None, inventory=False, ship=None)
    assert (bare["ship"], bare["commit"], bare["inventory"]) == (None, None, None)
    assert (bare["chain"]["emit"]["answered"], bare["chain"]["emit"]["contexts"]) == (["plan"], False)


def test_a_build_s_run_hands_over_its_order_prints_its_lines_and_answers_its_summary(build, tmp_path):
    """Over the mini build with everything asked for, the run writes every file, hands over the order and contexts the tables fold into, and answers the object `pipeline_summary.json` holds with each phase's peaks, which only rise. Its lines are the console's: `[t] readback` carries the commit and exactly the figures the timings journal reads (`cycle_timings.READBACK_TOKENS`), and a second run keeps the inventory and every file, and hands the order over again."""
    spec, out = kernable_spec(), tmp_path / "out"
    lines: list[str] = []
    shipped: list[ShippedOrder | None] = []
    answer = _run(spec, build, out, commit="95521363", inventory=True, ship=shipped.append, say=lines.append)
    assert _names(out) == CHAIN_FILES | READ_BACK_FILES | {"kern-inventory.json", "pipeline_summary.json"}
    assert json.loads((out / "pipeline_summary.json").read_text()) == answer.summary
    tables = {
        config: (
            table_module.read_windows_head(build, config)[1],
            table_module.read_join_tsv(build / f"joins-{config}.tsv"),
        )
        for config in CONFIGS
    }
    assert shipped == [
        ShippedOrder(
            fixtures.emitted_order_tsv(spec, tables).encode(),
            {
                config: fixtures.emitted_context_tsv(spec, config, decision).encode()
                for config, (decision, _joins) in tables.items()
            },
        )
    ]
    assert [phase.name for phase in answer.phases] == list(after_tables_exec.PHASES)
    residents = [phase.resident or 0 for phase in answer.phases]
    assert residents == sorted(residents) and residents[0] > 0
    assert answer.peaks.resident is not None and answer.peaks.resident >= residents[-1]
    assert [line.split(" ")[1] for line in lines if line.startswith("[phase] ")] == list(
        after_tables_exec.PHASES
    )
    phases = {phase["label"]: phase for phase in cycle_timings.parse_inner_timings("\n".join(lines))}
    assert set(cycle_timings.READBACK_TOKENS) <= set(phases["readback"])
    assert phases["readback"]["commit"] == "95521363" and phases["readback"]["rss_gb"] > 0
    assert set(phases["readback"]) == {*cycle_timings.READBACK_TOKENS, "label", "elapsed_s", "rss_gb"}

    signatures = {path.name: (path.stat().st_ino, path.stat().st_mtime_ns) for path in out.iterdir()}
    again: list[str] = []
    second = _run(spec, build, out, inventory=True, ship=shipped.append, say=again.append)
    assert second.summary == answer.summary and shipped[1] == shipped[0]
    assert {path.name: (path.stat().st_ino, path.stat().st_mtime_ns) for path in out.iterdir()} == signatures
    assert again[-1].endswith("s kept=true")


def _bucket_fewer(build: Path, directory: Path) -> Path:
    """The build's tables under `directory`, with the last configuration's head a rule bucket short, stamped as a committed one."""
    shutil.copytree(build, directory)
    head_path = table_module.windows_head_path(directory, CONFIGS[-1])
    head = json.loads(head_path.read_text())
    stamp = head["stamps"][table_module.HEAD_FILE_STAMP]
    head_file = directory / stamp["name"]
    marker, payload = gzip.decompress(head_file.read_bytes()).decode().rstrip("\n").split("\t", 1)
    document = json.loads(payload)
    document["buckets"].pop()
    packed = gzip.compress(f"{marker}\t{json.dumps(document, separators=(',', ':'))}\n".encode(), mtime=0)
    head_file.write_bytes(packed)
    stamp.update(size=len(packed), sha256=hashlib.sha256(packed).hexdigest())
    head_path.write_text(json.dumps(head))
    return directory


UNREAL = "glyph_data/zzz_doctored.yaml"
REFUSED_INPUTS: dict[str, dict[str, Any]] = {
    "a stamp the heads do not carry": {
        "raised": "GlyphChainError",
        "says": "stamped",
        "inputs": "other",
        "files": set(),
    },
    "a kern record that matches no break": {
        "raised": "KernError",
        "says": "E-KERN-UNMATCHED: ",
        "spec": lambda: _with_kern(
            kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",), exit="top")
        ),
        "files": set(),
    },
    "an ss10 copy of a cell that exits live": {
        "raised": "KernInternalError",
        "says": "which has a live side",
        "spec": fixtures.mini_spec,
        "files": set(),
    },
    "a kern record that would move a join": {
        "raised": "KernPlanError",
        "says": "selectable: true",
        "spec": lambda: _with_kern(kernable_spec(), "qsIt", _record("qsIt", -1, 0, family=("qsTea",))),
        "files": {"kern.tsv"},
    },
    "a table the fold refuses": {
        "raised": "EmitError",
        "says": "rule buckets",
        "tables": _bucket_fewer,
        "files": {"kern.tsv"},
    },
    "a composite whose accent no record draws": {
        "raised": "FontCompileError",
        "says": "undrawnaccent",
        "edits": {UNREAL: "glyphs:\n  uniE000.prop:\n    base: A\n    top: undrawnaccent\n"},
        "files": {"behavior_classes.json", "kern.tsv"},
    },
    "a glyph that advances past 16 bits": {
        "raised": "FontCompileError",
        "says": "glyph 'uniE000': its advance 100000 does not fit its table field",
        "edits": {UNREAL: "glyphs:\n  uniE000.prop:\n    advance_width: 2000\n"},
        "files": {"behavior_classes.json", "kern.tsv"},
    },
    "two proportional keys of one name": {
        "raised": "FontSourceError",
        "says": f"{UNREAL}: glyph uniE000.alt.prop and ",
        "edits": {
            UNREAL: 'glyphs:\n  uniE000.alt.prop:\n    bitmap: ["#"]\n  uniE000.prop.alt:\n    bitmap: ["##"]\n'
        },
        "files": CHAIN_FILES,
    },
    "a Manual page reference the inventory does not read": {
        "raised": "KernInventoryRefusal",
        "says": "site/the-manual.html:1: ",
        "edits": {"site/the-manual.html": "<p>&#1;</p>\n"},
        "files": CHAIN_FILES | READ_BACK_FILES,
    },
}


@pytest.mark.parametrize("label", REFUSED_INPUTS)
def test_an_input_the_binary_refuses_raises_the_exception_its_class_names(build, tmp_path, label):
    """Each input the binary refuses raises exactly its class, `kern.KernError` with its issues, and the walks are handed the order a run that got past its emission gave, or None."""
    case = REFUSED_INPUTS[label]
    spec = case.get("spec", kernable_spec)()
    tables = case["tables"](build, tmp_path / "tables") if "tables" in case else build
    root = _checkout(tmp_path / "root", case["edits"]) if "edits" in case else compile_exec.REPO_ROOT
    shipped: list[ShippedOrder | None] = []
    with pytest.raises(after_tables_exec.REFUSED) as refused:
        _run(
            spec,
            tables,
            tmp_path / "out",
            inputs=case.get("inputs", STAMP),
            inventory=True,
            ship=shipped.append,
            say=lambda line: None,
            root=root,
        )
    assert type(refused.value).__name__ == case["raised"] and case["says"] in str(refused.value)
    if isinstance(refused.value, kern.KernError):
        assert [code for code, _message in refused.value.issues] == ["E-KERN-UNMATCHED"]
    assert len(shipped) == 1
    assert (shipped[0] is not None) == ("behavior_classes.json" in case["files"])
    assert _names(tmp_path / "out") == case["files"]


# What a stand-in process starts with: the request it was handed and what it writes with.
PREAMBLE = """
import json, os, sys, time
request = json.load(open(sys.argv[3]))

def say(line):
    sys.stderr.write(line + "\\n")
    sys.stderr.flush()

def ship(data):
    with open(request["ship"], "wb") as pipe:
        pipe.write(data)

def until(path):
    while not os.path.exists(path):
        time.sleep(0.01)

def answer(phases, seconds=0.5, twice=None, **ending):
    names = ("glyph_chain", "font_intent", "readback", "kern_inventory")[:phases]
    held = [{"name": name, "seconds": seconds, "resident": 10, "footprint": None} for name in names]
    line = json.dumps({"format": "ams-after-tables/1", "phases": held, **ending})
    if twice is not None:
        # The field `twice` spells, given first with another value.
        kept, first = twice
        assert line.count(kept) == 1
        line = line.replace(kept, first + ", " + kept)
    sys.stdout.write(line + "\\n")
    sys.stdout.flush()

ORDER = b'{"format":"ams-shipped-order/1","order":5,"contexts":[["default",3]]}\\nrows\\nctx'
"""
HANDED = ShippedOrder(b"rows\n", {"default": b"ctx"})


class StandIn:
    """Runs `after_tables_exec.run` over a stand-in process, a script of `PREAMBLE` and a test's own lines, into `out`: what `ship` and `say` were called with, and the process and environment of the spawn."""

    def __init__(self, monkeypatch, tmp_path: Path) -> None:
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.flag = tmp_path / "flag"
        self.shipped: list[ShippedOrder | None] = []
        self.lines: list[str] = []
        self.arguments: list[str] = []
        self.env: dict[str, str] | None = None
        self.process: subprocess.Popen | None = None
        self._script = tmp_path / "stand_in.py"
        monkeypatch.setattr(build_exec, "ensure_built", lambda: None)
        monkeypatch.setattr(build_exec, "spawn", self._spawn)
        monkeypatch.setattr(kernel_exec, "_spec_dump", lambda spec: tmp_path / "spec.json")
        monkeypatch.setattr(
            after_tables_exec, "request_document", lambda *_args, ship, **_rest: {"ship": ship}
        )

    def summary(self, **changed: Any) -> dict[str, Any]:
        return {
            "configs": ["default"],
            "rules_per_config": {"default": 3},
            "settled_cell_glyphs": 1,
            "total_glyphs": 2,
            "gsub_rule_count": 3,
            "kern_facing_pairs": 4,
            "kern_rules": 5,
            "defect_errors": [],
            "defect_flags": [],
            "unused_records": [],
            "waiting_on_absent_family": [],
            "unmatched_allows": [],
            "notes": [],
            "variation_sequences": [],
            "font": str(self.out / "Senior-Regular.otf"),
            "bold_font": str(self.out / "Senior-Bold.otf"),
            **changed,
        }

    def _spawn(self, arguments, *, stdin, pass_fds=(), env=None):
        self.arguments, self.env = list(arguments), env
        self.process = subprocess.Popen(
            [sys.executable, "-S", str(self._script), *arguments],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=tuple(pass_fds),
            env=env,
        )
        return self.process

    def run(self, script: str, *, ship=None, say=None, **rest: Any) -> after_tables_exec.Answer:
        held = f"SUMMARY = json.loads({json.dumps(self.summary())!r})\nFLAG = {str(self.flag)!r}\n"
        self._script.write_text(PREAMBLE + held + textwrap.dedent(script))
        return after_tables_exec.run(
            kernable_spec(),
            self.out,
            ["default"],
            STAMP,
            self.out,
            namer_dots={},
            allow=(),
            ship=self.shipped.append if ship is None else ship,
            say=self.lines.append if say is None else say,
            **{"inventory": True, **rest},
        )

    def fails(self, script: str, **rest: Any) -> AfterTablesRunError:
        """The run's error, once it is one that no caller takes for a refusal and the process is reaped."""
        with pytest.raises(AfterTablesRunError) as failed:
            self.run(script, **rest)
        assert not isinstance(failed.value, after_tables_exec.REFUSED)
        self.reaped()
        return failed.value

    def reaped(self) -> None:
        assert self.process is not None and self.process.returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(self.process.pid, 0)


@pytest.fixture
def stand_in(monkeypatch, tmp_path) -> StandIn:
    return StandIn(monkeypatch, tmp_path)


def test_the_process_is_spawned_with_the_settlement_modes_and_the_allocator_environment(
    stand_in, monkeypatch
):
    """This process's settlement modes go on the command line, where the kern inventory's walks read them, and the process runs with the allocator's cache of freed large allocations off on macOS, as the kernel verbs do."""
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", False)
    monkeypatch.setattr(sys, "platform", "darwin")
    answer = stand_in.run("ship(ORDER)\nanswer(4, summary=SUMMARY)")
    assert stand_in.arguments[0] == "after-tables"
    assert stand_in.arguments[3:] == ["--candidacy-prospect", "--timings"]
    assert stand_in.env == {**os.environ, "MallocLargeCache": "0"}
    assert answer.summary == stand_in.summary()
    assert answer.phases[0] == after_tables_exec.Phase("glyph_chain", 0.5, 10, None)
    assert isinstance(answer.peaks, peak_rss.ReapedPeaks)
    stand_in.reaped()


def test_the_order_is_handed_over_while_the_run_goes_on(stand_in):
    """`ship` is called once the counted bytes are in, while the process still runs: this one answers only when the call has been made, and the pipe it wrote through stays open in it until it exits."""

    def ship(order):
        stand_in.shipped.append(order)
        stand_in.flag.touch()

    stand_in.run("ship(ORDER)\nuntil(FLAG)\nanswer(4, summary=SUMMARY)", ship=ship, timeout=30)
    assert stand_in.shipped == [HANDED]


def test_a_line_is_passed_on_as_it_comes(stand_in):
    """Each console line reaches `say` while the process still runs, in order, the feature compiler's warnings among them."""

    def say(line):
        stand_in.lines.append(line)
        stand_in.flag.touch()

    stand_in.run(
        """
        say("[phase] glyph_chain")
        until(FLAG)
        say("[t] glyph_chain 1.0s rss_gb=0.30")
        say("[warn] the feature text: 3:7: ·Tea")
        ship(ORDER)
        answer(4, summary=SUMMARY)
        """,
        say=say,
        timeout=30,
    )
    assert stand_in.lines == [
        "[phase] glyph_chain",
        "[t] glyph_chain 1.0s rss_gb=0.30",
        "[warn] the feature text: 3:7: ·Tea",
    ]


def test_a_run_that_hands_no_order_over_says_so_as_soon_as_its_pipe_ends(stand_in):
    """A pipe that ends with no byte tells what waits for the order there is none, while the process still runs."""

    def ship(order):
        stand_in.shipped.append(order)
        stand_in.flag.touch()

    with pytest.raises(after_tables_exec.REFUSALS["EmitError"]):
        stand_in.run(
            """
            os.close(int(request["ship"].rsplit("/", 1)[1]))
            until(FLAG)
            answer(1, refused={"class": "EmitError", "message": "why"})
            """,
            ship=ship,
            timeout=30,
        )
    assert stand_in.shipped == [None]


# Each way a run refuses, as `chain_phase`, `later_phases` and `phases` in engine/build-rs/src/after_tables.rs return it: the class, how many phases have ended by then, and whether the shipped order has been handed over. It restates the crate's run, and takes nothing from the tables the decoder holds an answer to.
REFUSALS_ANSWERED = [
    ("GlyphChainError", 0, False),
    ("KernError", 0, False),
    ("KernInternalError", 0, False),
    ("KernPlanError", 1, False),
    ("EmitError", 1, False),
    ("FontCompileError", 1, True),
    ("FontSourceError", 1, True),
    ("ReadbackRunError", 2, True),
    ("ReadbackError", 3, True),
    ("GlyphFactsError", 3, True),
]
# The ones the kern inventory's phase refuses with, once the three before it have ended, which a run asked for no inventory cannot answer.
INVENTORY_REFUSALS_ANSWERED = [
    ("KernError", 3, True),
    ("KernInternalError", 3, True),
    ("KernInventoryRefusal", 3, True),
    ("KernInventoryError", 3, True),
]


def _refusing(name: str, phases: int, handed: bool) -> str:
    """The stand-in lines of a run that refuses with `name` once `phases` have ended."""
    refused: dict[str, Any] = {"class": name, "message": "E-KERN: why"}
    if name == "KernError":
        refused["issues"] = [["E-KERN", "why"]]
    return f"{'ship(ORDER)' if handed else ''}\nanswer({phases}, refused={refused!r})"


@pytest.mark.parametrize(
    ("name", "phases", "handed", "inventory"),
    [(*case, inventory) for case in REFUSALS_ANSWERED for inventory in (True, False)]
    + [(*case, True) for case in INVENTORY_REFUSALS_ANSWERED],
)
def test_each_refusal_is_raised_as_its_class(stand_in, name, phases, handed, inventory):
    """Every class the crate answers is raised as the exception of that name, with its message, after the phases it comes after, with or without an inventory asked for; a refusal the process answered leaves whatever summary it wrote."""
    summary = stand_in.out / "readback_summary.json"
    summary.write_text("the process's own\n")
    with pytest.raises(after_tables_exec.REFUSED) as raised:
        stand_in.run(
            f'say("[phase] readback")\n{_refusing(name, phases, handed)}',
            inventory=inventory,
        )
    assert type(raised.value).__name__ == name and str(raised.value) == "E-KERN: why"
    assert stand_in.shipped == [HANDED if handed else None]
    assert summary.read_text() == "the process's own\n"


def test_every_class_a_caller_records_red_is_one_the_crate_answers():
    assert {error.__name__ for error in after_tables_exec.REFUSED} == {
        name for name, _phases, _handed in (*REFUSALS_ANSWERED, *INVENTORY_REFUSALS_ANSWERED)
    }


@pytest.mark.parametrize(("name", "phases", "handed"), INVENTORY_REFUSALS_ANSWERED)
def test_a_run_asked_for_no_inventory_cannot_refuse_in_its_phase(stand_in, name, phases, handed):
    """The accept's remake asks for no inventory, so an answer that blames the sources for one is outside the specification."""
    failed = stand_in.fails(_refusing(name, phases, handed), inventory=False)
    assert str(failed).startswith(f"after-tables answered a {name} after the phases ")


@pytest.mark.parametrize(
    ("script", "said"),
    [
        (
            'say("ams-build: request.json: no such file")\nsys.exit(1)',
            "exited 1 on after-tables: request.json: no",
        ),
        ('say("ams-build: unknown flag --x")\nsys.exit(2)', "exited 2 on after-tables: unknown flag --x"),
        ("os.kill(os.getpid(), 9)", "exited -9 on after-tables"),
        ("ship(ORDER[:-2])\nos.kill(os.getpid(), 9)", "exited -9 on after-tables"),
        ('say("a stray line")\nship(ORDER)\nanswer(4, summary=SUMMARY)', "wrote to stderr on a clean"),
        ("", "answered a line"),
    ],
    ids=["exit-1", "usage", "signal", "killed-mid-order", "stderr", "silent"],
)
def test_a_process_that_does_not_answer_is_a_run_error(stand_in, script, said):
    """An exit other than 0, exit 1 among them, a signal, a line on stderr beside a clean exit, and a clean exit with no answer are each a failure of the run and of no source, with what the process wrote, and the walks are told there is no order."""
    assert said in str(stand_in.fails(script))
    assert stand_in.shipped in ([None], [HANDED])
    assert (stand_in.shipped == [HANDED]) == ("stray" in script)


@pytest.mark.parametrize(
    "script",
    [
        "print('no')",
        "answer(4, summary=SUMMARY); answer(4, summary=SUMMARY)",
        "answer(4)",
        "answer(4, summary=SUMMARY, refused={})",
        "answer(4, summary={})",
        "answer(4, summary={**SUMMARY, 'configs': ['ss03'], 'rules_per_config': {'ss03': 3}})",
        "answer(4, summary={**SUMMARY, 'defect_errors': None})",
        "answer(4, summary={**SUMMARY, 'kern_rules': True})",
        "answer(4, summary={**SUMMARY, 'font': '/elsewhere.otf'})",
        "answer(4, summary={**SUMMARY, 'rules_per_config': {'default': -1}})",
        *(
            f"answer(4, summary={{**SUMMARY, '{key}': -1}})"
            for key in (
                "settled_cell_glyphs",
                "total_glyphs",
                "gsub_rule_count",
                "kern_facing_pairs",
                "kern_rules",
            )
        ),
        *(
            f"answer(4, seconds={seconds}, summary=SUMMARY)"
            for seconds in ("float('nan')", "float('inf')", "-0.5", "True", "'1'")
        ),
        'answer(4, twice=(\'"defect_errors": []\', \'"defect_errors": ["collision"]\'), summary=SUMMARY)',
        "answer(4, twice=('\"default\": 3', '\"default\": 4'), summary=SUMMARY)",
        "answer(3, summary=SUMMARY)",
        "answer(2, refused={'class': 'ReadbackError', 'message': 'why'})",
        "answer(3, refused={'class': 'ValueError', 'message': 'why'})",
        "answer(3, refused={'class': 'ReadbackError', 'message': 3})",
        "answer(3, refused={'class': 'ReadbackError'})",
        "answer(3, refused=None)",
        "answer(3, refused={'class': [], 'message': 'why'})",
        "answer(3, refused={'class': 'KernError', 'message': 'why'})",
        "answer(3, refused={'class': 'KernError', 'message': 'why', 'issues': []})",
        "answer(3, refused={'class': 'KernError', 'message': 'why', 'issues': [['E-KERN']]})",
        "answer(3, refused={'class': 'ReadbackError', 'message': 'why', 'issues': []})",
    ],
)
def test_an_answer_outside_the_specification_is_a_run_error(stand_in, script):
    """Anything but one line of the answer's form is refused: another shape, a summary of another run or whose fields a gate would read as clean, a field given twice, of which a reader would keep the last, a count or a time that is no count or no time, phases its ending does not come after, and a refusal of a class or a shape the crate does not answer."""
    stand_in.fails(f"ship(ORDER)\n{script}")
    assert stand_in.shipped == [HANDED]


@pytest.mark.parametrize(
    ("script", "said", "handed"),
    [
        (
            "answer(4, summary=SUMMARY)",
            "handed no shipped order over in a run that ended with a summary",
            None,
        ),
        (
            "ship(ORDER)\nanswer(1, refused={'class': 'EmitError', 'message': 'why'})",
            "handed a shipped order over in a run that ended with EmitError",
            HANDED,
        ),
        ("ship(ORDER + b'!')\nanswer(4, summary=SUMMARY)", "holds more bytes than its line counts", HANDED),
        ("ship(ORDER[:-1])\nanswer(4, summary=SUMMARY)", "3 bytes of the context of default", None),
        ("ship(ORDER[:20])\nanswer(4, summary=SUMMARY)", "ends inside its first line", None),
        ("ship(ORDER.replace(b'default', b'ss03'))\nanswer(4, summary=SUMMARY)", "over default", None),
        ("ship(ORDER.replace(b'5', b'-5'))\nanswer(4, summary=SUMMARY)", "starts with no", None),
        ("ship(ORDER.replace(b'5', b'9' * 18))\nanswer(4, summary=SUMMARY)", "starts with no", None),
        (
            'ship(ORDER.replace(b\'"order":5\', b\'"order":4,"order":5\'))\nanswer(4, summary=SUMMARY)',
            "starts with no",
            None,
        ),
        ("ship(b'x' * 200000)\nanswer(4, summary=SUMMARY)", "starts with no", None),
    ],
)
def test_an_order_other_than_the_run_s_is_a_run_error(stand_in, script, said, handed):
    """A run that ends with a summary and no order would leave the shipped-order walk unmade over a green build, so it fails, and so does an order of another form, over other configurations, or longer or shorter than its line counts. What was not read whole is never handed over."""
    assert said in str(stand_in.fails(script))
    assert stand_in.shipped == [handed]


@pytest.mark.parametrize(
    "script",
    [
        "time.sleep(60)",
        "ship(ORDER)\nanswer(4, summary=SUMMARY)\ntime.sleep(60)",
        "for descriptor in (1, 2, int(request['ship'].rsplit('/', 1)[1])):\n    os.close(descriptor)\ntime.sleep(60)",
        "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)",
    ],
    ids=["silent", "answers-and-lingers", "closes-its-pipes", "ignores-a-stop"],
)
def test_a_process_past_its_deadline_is_killed_and_reaped(stand_in, script):
    """The timeout bounds the whole exchange, the exit included, so a process that hangs, one that answers and lingers, and one that closes its pipes and keeps running are each killed, and the error names the limit."""
    started = time.monotonic()
    failed = stand_in.fails(script, timeout=1)
    assert str(failed) == "the build binary gave no answer within 1 seconds on after-tables"
    assert time.monotonic() - started < 30
    assert len(stand_in.shipped) == 1


READBACK_LINE = 'say("[t] readback 0.3s settle_rules=4")'


@pytest.mark.parametrize(
    "ending",
    ["os.kill(os.getpid(), 9)", "sys.exit(1)", "time.sleep(60)", "print('no')"],
    ids=["signal", "exit-1", "hangs", "malformed"],
)
def test_a_run_that_ends_inside_read_back_leaves_a_summary_that_says_so(stand_in, ending):
    """A process that dies, hangs or answers nonsense once its read-back has begun leaves a `readback_summary.json` that does not pass and holds the failure under `error`, in place of an earlier build's."""
    summary = stand_in.out / "readback_summary.json"
    summary.write_text('{\n  "pass": true\n}\n')
    failed = stand_in.fails(f'ship(ORDER)\nsay("[phase] readback")\n{ending}', timeout=2)
    assert json.loads(summary.read_text()) == {
        "pass": False,
        "font": str(stand_in.out / "Senior-Regular.otf"),
        "error": str(failed),
        "checked": {},
        "divergences": [],
        "divergence_count": 0,
    }


@pytest.mark.parametrize("lines", ["", f'say("[phase] readback")\n{READBACK_LINE}'], ids=["before", "after"])
def test_a_run_that_ends_outside_read_back_leaves_the_summary_that_is_there(stand_in, lines):
    """A process that dies before its read-back, or after the `[t] readback` line that follows its own summary, leaves the file alone."""
    summary = stand_in.out / "readback_summary.json"
    summary.write_text("the one there\n")
    stand_in.fails(f"ship(ORDER)\n{lines}\nos.kill(os.getpid(), 9)")
    assert summary.read_text() == "the one there\n"


def test_a_summary_that_cannot_be_written_is_noted_on_the_failure(stand_in):
    """When the summary cannot be written, which may be what stopped the process, the process's failure is still the one raised."""
    (stand_in.out / "readback_summary.json").mkdir()
    failed = stand_in.fails('say("[phase] readback")\nsay("ams-build: disk full")\nsys.exit(1)')
    assert str(failed) == "the build binary exited 1 on after-tables: disk full"
    (note,) = failed.__notes__
    assert note.startswith(f"{stand_in.out / 'readback_summary.json'} could not be written: ")


@pytest.mark.parametrize("where", ["say", "ship"])
def test_a_caller_that_fails_stops_the_process(stand_in, where):
    """An error in `say`, as a stdout that has gone away gives, or in `ship` is raised as it is, and the process, whose answer nobody can use, is killed rather than waited for."""

    def fail(_what):
        raise BrokenPipeError(errno.EPIPE, "gone")

    with pytest.raises(BrokenPipeError):
        stand_in.run('say("[phase] glyph_chain")\nship(ORDER)\ntime.sleep(60)', **{where: fail}, timeout=30)
    stand_in.reaped()
    assert stand_in.shipped == ([] if where == "ship" else stand_in.shipped[:1])


def test_a_binary_that_does_not_start_leaves_the_walks_no_order(stand_in, monkeypatch):
    """The walks are told there is no order when nothing was spawned, and no descriptor of the pipe is left open."""

    def missing(*_args, **_rest):
        raise build_exec.RunError("no build binary")

    monkeypatch.setattr(build_exec, "spawn", missing)
    # A descriptor an earlier test left to be closed late can go during this one, so the count may fall; a leak raises it.
    before = len(os.listdir("/dev/fd"))
    with pytest.raises(build_exec.RunError, match="no build binary"):
        stand_in.run("")
    assert stand_in.shipped == [None]
    assert len(os.listdir("/dev/fd")) <= before


class _Interrupting:
    """A trace function that raises KeyboardInterrupt before the `nth` line of the module `run` lies in that this thread runs once a process has been spawned, as a stop signal's handler does between two of its lines."""

    def __init__(self, stand_in: StandIn, nth: int) -> None:
        self._stand_in = stand_in
        self._left = nth
        self.raised_before_the_reap = False

    def __call__(self, frame, event, _argument):
        if frame.f_code.co_filename != after_tables_exec.__file__:
            return None
        process = self._stand_in.process
        if event == "line" and process is not None:
            if self._left == 0:
                self.raised_before_the_reap = process.returncode is None
                raise KeyboardInterrupt
            self._left -= 1
        return self


def test_an_interrupt_between_any_two_lines_leaves_no_process_and_no_descriptor(stand_in):
    """An interrupt at each line the caller runs between the spawn and the reap ends the run with the process reaped, the pipes closed and `ship` called once."""
    # A descriptor an earlier test left to be closed late can go during this one, so the count may fall; a leak raises it.
    before = len(os.listdir("/dev/fd"))
    interrupted = 0
    while True:
        stand_in.process = None
        stand_in.shipped.clear()
        interrupting = _Interrupting(stand_in, interrupted)
        outer = sys.gettrace()
        sys.settrace(interrupting)
        try:
            with pytest.raises(KeyboardInterrupt):
                stand_in.run("ship(ORDER)\nanswer(4, summary=SUMMARY)")
        finally:
            sys.settrace(outer)
        stand_in.reaped()
        assert len(os.listdir("/dev/fd")) <= before
        assert stand_in.shipped in ([None], [HANDED])
        if not interrupting.raised_before_the_reap:
            break
        interrupted += 1
    assert interrupted > 5


# Forks a descendant that holds the pipes this process was given and lives on, and leaves its process id in the flag file.
DESCENDANT = """
descendant = os.fork()
if descendant == 0:
    time.sleep(40)
    os._exit(0)
with open(FLAG, "w") as flag:
    flag.write(str(descendant))
"""


@pytest.mark.parametrize("ending", ["sys.exit(0)", "time.sleep(60)"])
def test_a_pipe_a_descendant_holds_open_does_not_hold_the_caller(stand_in, monkeypatch, ending):
    """A descendant that keeps the pipes open keeps their readers waiting after the process itself is dead, and the caller gives up on them."""
    monkeypatch.setattr(after_tables_exec, "_DRAIN_SECONDS", 2)
    started = time.monotonic()
    try:
        failed = stand_in.fails(f"{DESCENDANT}\n{ending}", timeout=10)
        assert str(failed) == "the build binary gave no answer within 10 seconds on after-tables"
        assert time.monotonic() - started < 30
        assert len(stand_in.shipped) == 1
    finally:
        if stand_in.flag.exists():
            os.kill(int(stand_in.flag.read_text()), signal.SIGKILL)


@pytest.mark.parametrize(
    ("script", "said"),
    [
        ("ship(ORDER[:20])\nanswer(4, summary=SUMMARY)", "ends inside its first line"),
        ("os.kill(os.getpid(), 9)", "exited -9 on after-tables"),
        ("ship(ORDER)\nanswer(4, summary=SUMMARY)", "gave no answer within 10 seconds"),
    ],
    ids=["truncated-order", "signal", "order"],
)
def test_a_ship_that_never_returns_does_not_hold_the_caller(stand_in, monkeypatch, script, said):
    """`ship` is waited for no longer than the run's bounds, whether it is handed an order or told there is none, and the run's own failure is the one raised."""
    monkeypatch.setattr(after_tables_exec, "_DRAIN_SECONDS", 2)
    release, calls = threading.Event(), []

    def ship(order):
        calls.append(order)
        release.wait(60)

    started = time.monotonic()
    try:
        failed = stand_in.fails(script, ship=ship, timeout=10)
        assert said in str(failed)
        assert time.monotonic() - started < 30
        assert len(calls) == 1
    finally:
        release.set()


def test_a_ship_that_fails_when_told_there_is_no_order_is_noted_on_the_failure(stand_in):
    """An error `ship` raises over the news of a failed run is a note on that failure, which is the one raised."""

    def ship(order):
        raise ValueError(f"no walk over {order}")

    failed = stand_in.fails("ship(ORDER[:20])\nanswer(4, summary=SUMMARY)", ship=ship)
    assert "ends inside its first line" in str(failed)
    (note,) = failed.__notes__
    assert "no walk over None" in note


@pytest.mark.parametrize("raised", [BrokenPipeError(errno.EPIPE, "gone"), KeyboardInterrupt()], ids=repr)
def test_a_caller_that_fails_inside_read_back_leaves_a_summary_that_says_so(stand_in, raised):
    """An error in `say` over the `[phase] readback` line stops a process whose fonts are in place and not yet read back, so an earlier build's summary is replaced with one that does not pass, and the error is raised as it is."""
    summary = stand_in.out / "readback_summary.json"
    summary.write_text('{\n  "pass": true\n}\n')

    def say(line):
        if line == "[phase] readback":
            raise raised

    with pytest.raises(type(raised)) as failed:
        stand_in.run('ship(ORDER)\nsay("[phase] readback")\ntime.sleep(60)', say=say, timeout=30)
    assert failed.value is raised
    stand_in.reaped()
    left = json.loads(summary.read_text())
    assert left["pass"] is False and type(raised).__name__ in left["error"]
