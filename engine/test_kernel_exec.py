"""Tests for `engine/pipeline/kernel_exec.py`, what the tests' runs of the kernel's commands share: the program built once per process and one dump of each live spec, and `one_break_table`, the table `engine/test_kernel_runs.py` runs the kernel's kern inventory over."""

from collections import OrderedDict
from dataclasses import replace

from engine.pipeline import fixtures, kernel_exec, kernel_io
from engine.pipeline import table as table_module
from engine.tools import ams_program

SPEC = fixtures.mini_spec()


class TestTheRuns:
    def test_the_program_is_built_once_per_process(self, monkeypatch):
        """`ensure_built` runs `build_binary` once per process. `_BUILT` is a module attribute so a test can reset it."""
        builds = []
        monkeypatch.setattr(ams_program, "_BUILT", False)
        monkeypatch.setattr(ams_program, "build_binary", lambda: builds.append(1))
        ams_program.ensure_built()
        ams_program.ensure_built()
        ams_program.ensure_built()
        assert builds == [1]

    def test_one_spec_is_dumped_once_however_many_calls_read_it(self, monkeypatch):
        """Every run over one spec reads one `spec.json`, written once per process and removed with its entry."""
        monkeypatch.setattr(kernel_exec, "_SPEC_DUMPS", OrderedDict())
        dump = kernel_exec._spec_dump(SPEC)
        assert kernel_exec._spec_dump(SPEC) == dump and dump.read_bytes() == kernel_io.spec_bytes(SPEC)
        held = [fixtures.mini_spec() for _ in range(kernel_exec._SPEC_DUMPS_CAP)]
        for spec in held:
            kernel_exec._spec_dump(spec)
        assert id(SPEC) not in kernel_exec._SPEC_DUMPS and not dump.exists()


def one_break_table(left: str = "qsPea.half") -> tuple[table_module.DecisionTable, table_module.JoinTable]:
    """The table with no sets, one break row between `left` and `qsTea.full`, and a head that lists the first before a ZWNJ and the second after one, which the mini spec, whose registry has the ZWNJ token, needs a cell on each side of; the product across the ZWNJ is the same break, so the table has the one."""
    beside = {"zwnj_before": frozenset({left}), "zwnj_after": frozenset({"qsTea.full"})}
    decision = replace(
        table_module.DecisionTable(
            config=table_module.TABLE,
            combinations=table_module.Combinations((), {key: (1,) for key in beside}),
        ),
        **beside,
    )
    joins = table_module.JoinTable(
        table_module.TABLE, (), (table_module.JoinRow(left, "qsTea.full", "break", 0, 1),)
    )
    return decision, joins
