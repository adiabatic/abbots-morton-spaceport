"""What the kernel gives over the mini fixture's spec, as the tests run it (`engine/fixtures/kernel_runs.py`, `engine/fixtures/table_runs.py`): the settlement of a window after a forged left, the late-formation guard's verdicts, the table and its digest, the window payload, the record a table build names in its timing line, and the kernel's own kern inventory. What the kernel says through its command line is engine/test_kernel_cli.py's to test."""

import itertools
import os
import sys
from dataclasses import replace

import pytest

from engine.fixtures import kernel_runs, spec_facts, table_readings, table_runs
from engine.fixtures.settlement import (
    EDGE,
    NAMER_DOT,
    SPACE,
    UNKNOWN,
    ZWNJ,
    LeftContext,
    RightToken,
    SettleError,
    Settled,
)
from engine.pipeline import fixtures, kernel_exec, spec_load
from engine.pipeline import table as table_module
from engine.pipeline.model import CellId, GlyphRecord
from engine.test_kernel_exec import one_break_table
from engine.tools import cycle_timings
from engine.tools.cores import usable_cores

SPEC = fixtures.mini_spec()
STAMP = "kernel-pinned-stamp"


def test_a_forged_left_record_survives_the_case_line():
    """The seven left-record fields pass through the case line intact, and the kernel settles the window after that left: ·It enters at the x-height, which it does after this ·May only when the left's record says the junction is there (with no junction, ·It settles with no entry). Where the kernel refuses such a left, the E-UNACCEPTED-EXIT message, the only place the left's full `cell_label` is written out with its adjustments, names every adjustment."""

    def settled(left: Settled):
        case = kernel_runs.case_line(LeftContext("letter", left), RightToken("letter", "qsIt"), (EDGE,) * 4)
        return case, kernel_runs.settle_cases(SPEC, [case])[0]

    cell = CellId("qsMay", "full", None, "x-height", ("locked", "en-ext-1"))
    forged = Settled(cell, junction="x-height", extension=1)
    case, result = settled(forged)
    record = ["letter", "qsMay", "full", "", "x-height", "locked,en-ext-1", "x-height", "1"]
    assert case.split("\t")[: kernel_runs.CASE_INPUT_FIELD + 1] == [*record, "qsIt"]
    assert kernel_runs.trace_of(result).settled.cell == CellId("qsIt", "sole", "x-height", None, ())
    _case, result = settled(replace(forged, junction=None))
    assert kernel_runs.trace_of(result).settled.cell == CellId("qsIt", "sole", None, None, ())
    unaccepted = CellId("qsTea", "full", None, "top", ("locked", "en-ext-1"))
    _case, result = settled(Settled(unaccepted, junction="top", extension=1))
    with pytest.raises(SettleError, match=r"locked.*en-ext-1") as refused:
        kernel_runs.trace_of(result)
    assert refused.value.bucket == "E-UNREACHABLE"


def test_guard_sweep_returns_the_complete_guard_verdict_map():
    verdicts = kernel_runs.guard_sweep(SPEC)
    letters = [RightToken("letter", name) for name in SPEC.runes]
    ligatures = [name for name, rune in SPEC.runes.items() if rune.sequence]
    second_slots = (*letters, EDGE, SPACE, ZWNJ, NAMER_DOT, UNKNOWN)
    assert ligatures and verdicts.keys() == set(itertools.product(ligatures, letters, second_slots))
    assert set(verdicts.values()) == {False, True}


def test_one_configuration_sweeps_the_same_keys_and_the_quantified_verdict_needs_every_one_to_block():
    """`guard_sweep_under` returns one configuration's guard verdict map with the same keys as the quantified map from `guard_sweep`. A quantified verdict blocks only where the verdict under every subset of the capability-unlock features blocks; `guard.blood` quantifies over the same powerset."""
    quantified = kernel_runs.guard_sweep(SPEC)
    features = spec_facts.capability_features(SPEC)
    maps = [
        kernel_runs.guard_sweep_under(SPEC, subset)
        for size in range(len(features) + 1)
        for subset in itertools.combinations(features, size)
    ]
    assert len(maps) == 2 ** len(features)
    assert all(verdict_map.keys() == quantified.keys() for verdict_map in maps)
    for key, blocked in quantified.items():
        assert blocked == all(verdict_map[key] for verdict_map in maps), key


def test_the_table_holds_deep_classes():
    """The mini fixture's table carries deep classes, each a content-addressed `#C` id standing for more than one letter."""
    decision, _joins = table_runs.build_every_set(SPEC)
    assert decision.deep_classes
    for token, members in decision.deep_classes.items():
        assert token.startswith(table_readings.DEEP_CLASS_PREFIX)
        assert len(members) > 1


def test_the_digest_and_every_class_id_match_python_hashlib(tmp_path):
    """The digest a table build answers and the deep-class tokens of its table match Python's independent `hashlib` contracts. The returned table holds only its head, so the digest comparison reads the build's retained windows to include every row the kernel hashes."""
    (head, joins), digest = table_runs.build_tables(SPEC, tmp_path, STAMP)
    assert head.deep_classes
    stamp, decision = table_module.read_materialized_windows(tmp_path)
    assert stamp == STAMP
    assert decision.transitions
    assert digest == table_module.table_digest(decision, joins)
    for token, members in decision.deep_classes.items():
        assert token == table_readings.deep_class_id(members), (token, members)


def test_a_build_with_a_record_says_what_pairs_it_with_another(tmp_path):
    """A build whose request holds a record ends its `[t] kernel_build_tables` line with it, which `cycle_timings.parse_inner_timings` reads back: the structure stamp, the digest of the code the table build runs, the width and the rune count, then the kernel's own resident peak and, on Darwin, its peak footprint. The answer's lines, which a build keeps for its check line, hold the kernel's phase lines and end with that one."""
    record = {"structure": "5" * 64, "code": "c" * 64, "width": usable_cores(), "runes": len(SPEC.runes)}
    said: list[str] = []
    request = table_runs.request_document(SPEC, tmp_path, STAMP, record=record)
    answer = table_runs.answer(["build-tables", "--timings"], request, say=said.append)
    (entry,) = [
        phase
        for phase in cycle_timings.parse_inner_timings("\n".join(said))
        if phase["label"] == "kernel_build_tables"
    ]
    assert {name: entry[name] for name in record} == record
    assert "rss_gb" in entry and ("footprint_gb" in entry or sys.platform != "darwin")
    labels = [phase["label"] for phase in cycle_timings.parse_inner_timings("\n".join(answer["lines"]))]
    assert f"enumerate[{table_module.TABLE}]" in labels and labels[-1] == "kernel_build_tables"


def test_the_kernel_writes_its_payload_through_what_the_caller_put_at_the_path(tmp_path):
    """With nothing at the path, as a test leaves it, the kernel writes the payload as a file whose head reads back under the build's stamp. With a symbolic link to the null device there, as a caller that wants no file there puts, the link is left as it was and nothing is written through it, and the build answers with the same digest and settlement table. The build is the table over the mini fixture narrowed to ·Tea, ·May and ·It."""
    spec = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
    built = {}
    for put in ("nothing", "null device"):
        out_dir = tmp_path / put
        out_dir.mkdir()
        if put == "null device":
            table_runs.windows_payload(out_dir).symlink_to(os.devnull)
        built[put] = table_runs.kernel_tables(spec, out_dir, inputs=STAMP)
    written = table_runs.windows_payload(tmp_path / "nothing")
    assert written.is_file() and not written.is_symlink()
    with written.open("rt", encoding="utf-8") as handle:
        stamp, head = table_module.read_windows(handle, windows=False)
    assert stamp == STAMP and head.rules
    linked = table_runs.windows_payload(tmp_path / "null device")
    assert linked.is_symlink() and os.readlink(linked) == os.devnull
    assert built["null device"] == built["nothing"]
    assert (tmp_path / "null device" / "settlement-every-set.tsv").read_bytes() == (
        tmp_path / "nothing" / "settlement-every-set.tsv"
    ).read_bytes()


def test_the_kernel_makes_an_inventory_of_the_mini_spec():
    """The kernel builds the mini spec's inventory over one break, from canned answers and through its own walks: from the answers, ·Pea·Tea settles to the half ·Pea and witnesses the pair, written with its stance's `half` trait, and a text the answers lack fails the run; the walks settle ·Pea·Tea to the full ·Pea, which witnesses a pair of full ·Pea and refuses a table whose only break is the half ·Pea's, since no facing pair holds the break the text settles to."""
    tea = CellId("qsTea", "full", None, None, ())
    half, full = (CellId("qsPea", stance, None, None, ()) for stance in ("half", "full"))

    def inventory(pea: CellId, answers=None):
        label = f"qsPea.{pea.stance}"
        cells = [(pea, GlyphRecord(label, ("#",))), (tea, GlyphRecord("qsTea.full", ("##",)))]
        return kernel_runs.kern_inventory(SPEC, cells, ["default"], one_break_table(label), answers=answers)

    summary, document = inventory(half, [(None, (0xE650, 0xE652), [half, tea])])
    assert document is not None and (summary["pairs"], summary["sources"]) == (1, {"letters": 1})
    assert document["texts"][0]["notation"] == "·Pea.half | ·Tea"
    with pytest.raises(kernel_exec.KernelRunError, match="the canned answers hold no answer"):
        inventory(half, [])
    summary, document = inventory(full)
    assert document is not None and (summary["pairs"], summary["sources"]) == (1, {"letters": 1})
    assert document["texts"][0]["notation"] == "·Pea | ·Tea"
    assert inventory(half) == (
        {
            "inventory_error": "E650:E652 breaks between qsPea.full and qsTea.full under default, which no facing pair holds"
        },
        None,
    )
