import hashlib
import json
import os
import re
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools import cycle_timings as ct
from engine.tools import write_meter
from engine.tools.write_meter import Member, WriteReading


def _result(name="build", rc=0, stdout="", stderr="", elapsed=1.0):
    return SimpleNamespace(name=name, returncode=rc, stdout=stdout, stderr=stderr, elapsed=elapsed)


def _check_result(
    check="make-test",
    outcome="green",
    status="green",
    failures=None,
    failed_ids=None,
    recordable=False,
):
    return ct.CheckResult(
        check=check,
        outcome=outcome,
        status=status,
        failures=list(failures or []),
        failed_ids=list(failed_ids or []),
        recordable=recordable,
    )


def _lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write_journal(path, entries):
    """Write `entries` as a journal, each naming the Blood program as `ct._append_entry` has it do."""
    lines = [json.dumps({ct.PROGRAMS_LABEL: ct.PROGRAMS, **entry}) for entry in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


OUTSIDER = 50
SERVER = 60


class _Meter:
    """A write meter over one coalition whose counters the test moves by hand: the pass's own writes (`own`), an outsider's (`outsider`, a member that is neither the reader nor its kin) and the named review server's (`server`), the device's and swap's counters, and a self-check failure to report. Each reading is taken as `write_meter.read` takes one, with the device only when asked."""

    def __init__(self, *, outsider=False):
        self.own = 0
        self.outsider = 0 if outsider else None
        self.server = 0
        self.device = 0
        self.swap = 0
        self.check: str | None = None

    def __call__(self, device):
        members = [Member(1, 0, 0.0, 0)]
        if self.outsider is not None:
            members.append(Member(OUTSIDER, 0, 0.0, self.outsider))
        server = Member(SERVER, 0, 0.0, self.server)
        members.append(server)
        usage: dict[str, int] = dict.fromkeys(write_meter._COALITION_FIELDS, 0)
        usage |= {
            "tasks_started": len(members),
            "logical_deferred_writes": self.own + (self.outsider or 0) + self.server,
        }
        return WriteReading(
            pid=1,
            at=0.0,
            wall=0.0,
            coalition=7,
            usage=usage,
            members=tuple(members),
            check=self.check,
            named=server,
            device=self.device if device else None,
            swap=self.swap if device else None,
        )


def test_parse_inner_timings_reads_label_and_seconds():
    assert ct.parse_inner_timings("[t] run_build 12.3s") == [{"label": "run_build", "elapsed_s": 12.3}]


def test_parse_inner_timings_accepts_integer_seconds():
    assert ct.parse_inner_timings("[t] gate:js 3s") == [{"label": "gate:js", "elapsed_s": 3.0}]


def test_parse_inner_timings_strips_trailing_extras():
    text = "\n".join(
        [
            "[t] conform[default] 5.5s shaping_runs=123",
            "[t] build_tables 2.0s (refiltered)",
            "[t] settle 1.5s\tqueued=4",
        ]
    )
    assert ct.parse_inner_timings(text) == [
        {"label": "conform[default]", "elapsed_s": 5.5},
        {"label": "build_tables", "elapsed_s": 2.0},
        {"label": "settle", "elapsed_s": 1.5},
    ]


def test_parse_inner_timings_reads_a_trailing_rss_token():
    assert ct.parse_inner_timings("[t] build_tables_total 243.1s rss_gb=8.94") == [
        {"label": "build_tables_total", "elapsed_s": 243.1, "rss_gb": 8.94}
    ]
    assert ct.parse_inner_timings("[t] conform[default] 5.5s shaping_runs=123 rss_gb=0.80") == [
        {"label": "conform[default]", "elapsed_s": 5.5, "rss_gb": 0.8}
    ]
    assert ct.parse_inner_timings("[t] conform default 9.9s rss_gb=5.28 rss_now_gb=4.02") == [
        {"label": "conform default", "elapsed_s": 9.9, "rss_gb": 5.28, "rss_now_gb": 4.02}
    ]
    assert ct.parse_inner_timings("[t] conform default 9.9s rss_now_gb=4.02") == [
        {"label": "conform default", "elapsed_s": 9.9, "rss_now_gb": 4.02}
    ]


def test_parse_inner_timings_reads_the_peak_and_current_rss_tokens():
    """A phase line carries the peak token, then the current-RSS token when the platform reports one, then a tab-separated note. `--inner` reads each phase's peak and current RSS from this form; a token no reader names, such as a note's `build=blood`, is left out."""
    text = (
        "[t] conform default 12.3s rss_gb=1.23 rss_now_gb=1.20\tbuild=blood (units: 40 cached)\n"
        "[t] conform ss03 300.5s rss_gb=17.10\n"
    )
    assert ct.parse_inner_timings(text) == [
        {"label": "conform default", "elapsed_s": 12.3, "rss_gb": 1.23, "rss_now_gb": 1.2},
        {"label": "conform ss03", "elapsed_s": 300.5, "rss_gb": 17.1},
    ]


def test_parse_inner_timings_reads_the_table_builds_record():
    """run_build's `kernel_build_tables` line ends with the table build's record, and each token is kept under its key, typed by its reader: the stamps as text and the counts as integers. A value its reader rejects is left out, and so is a token no reader names, such as an older line's `memos_read`. A run that reused the tables on disk ends the line with `reused=true` alone, kept as a boolean."""
    text = "\n".join(
        [
            "[t] kernel_build_tables 220.2s structure=454ec84a code=4a63df81 width=5 runes=44",
            "[t] kernel_build_tables 3.0s memos_read=5 width=all runes=44",
            "[t] kernel_build_tables 0.6s reused=true",
            "[t] kernel_build_tables 0.5s reused=maybe",
        ]
    )
    assert ct.parse_inner_timings(text) == [
        {
            "label": "kernel_build_tables",
            "elapsed_s": 220.2,
            "structure": "454ec84a",
            "code": "4a63df81",
            "width": 5,
            "runes": 44,
        },
        {"label": "kernel_build_tables", "elapsed_s": 3.0, "runes": 44},
        {"label": "kernel_build_tables", "elapsed_s": 0.6, "reused": True},
        {"label": "kernel_build_tables", "elapsed_s": 0.5},
    ]


def test_parse_inner_timings_reads_the_readback_figures():
    """run_build's `readback` line ends with the commit HEAD was at and the settlement lookup's figures; the commit is kept as text and each figure as an integer."""
    text = "[t] readback 41.2s commit=95521363 settle_format2=2298 settle_format3=927 subtable_offset_headroom=27997 gsub_lookups=549 settle_rules=29214 largest_group_rule_bytes=33542"
    assert ct.parse_inner_timings(text) == [
        {
            "label": "readback",
            "elapsed_s": 41.2,
            "commit": "95521363",
            "settle_format2": 2298,
            "settle_format3": 927,
            "subtable_offset_headroom": 27997,
            "gsub_lookups": 549,
            "settle_rules": 29214,
            "largest_group_rule_bytes": 33542,
        }
    ]


def test_parse_inner_timings_reads_the_replay_scope():
    """run_build's `replay_strings` line names the replay's scope, kept as text. A line written before the token existed still parses and lacks the key, and a value the reader does not know is left out."""
    text = "\n".join(
        [
            "[t] replay_strings 26.0s scope=full rss_gb=3.10",
            "[t] replay_strings 2.0s scope=narrowed rss_gb=1.20",
            "[t] replay_strings 25.0s rss_gb=3.00",
            "[t] replay_strings 1.0s scope=partial",
        ]
    )
    assert ct.parse_inner_timings(text) == [
        {"label": "replay_strings", "elapsed_s": 26.0, "rss_gb": 3.1, "scope": "full"},
        {"label": "replay_strings", "elapsed_s": 2.0, "rss_gb": 1.2, "scope": "narrowed"},
        {"label": "replay_strings", "elapsed_s": 25.0, "rss_gb": 3.0},
        {"label": "replay_strings", "elapsed_s": 1.0},
    ]


def test_parse_inner_timings_ignores_lines_without_seconds():
    assert ct.parse_inner_timings("[t] build_tables[default] done") == []
    assert ct.parse_inner_timings("plain noise\nnot a [t] line 3.0s") == []


def test_parse_inner_timings_consecutive_lines_both_match():
    assert ct.parse_inner_timings("[t] a 1.0s\n[t] b 2.0s") == [
        {"label": "a", "elapsed_s": 1.0},
        {"label": "b", "elapsed_s": 2.0},
    ]


def test_parse_inner_timings_finds_lines_amid_other_output():
    text = "building...\n[t] phase-a 3.5s\n1234 rows written\n[t] phase-b 0.5s\ndone\n"
    assert [item["label"] for item in ct.parse_inner_timings(text)] == ["phase-a", "phase-b"]


def test_record_step_writes_one_step_line(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    timings.record_step(_result(elapsed=12.34), ["uv", "run", "fake"])
    (entry,) = _lines(path)
    assert entry == {
        "format": ct.FORMAT,
        "kind": "step",
        "run": timings.run_id,
        "host": timings.host,
        "name": "build",
        "argv": ["uv", "run", "fake"],
        "rc": 0,
        "elapsed_s": 12.3,
        "finished_at": entry["finished_at"],
        "programs": "blood",
    }
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", entry["finished_at"])


def test_record_step_carries_inner_timings_from_both_streams(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    timings.record_step(_result(stdout="[t] phase-a 3.5s", stderr="[t] phase-b 2s"), [])
    (entry,) = _lines(path)
    assert entry["inner"] == [
        {"label": "phase-a", "elapsed_s": 3.5},
        {"label": "phase-b", "elapsed_s": 2.0},
    ]


def test_record_step_carries_the_step_peak_rss_when_measured(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    result = _result()
    result.peak_rss_bytes = 8_940_000_000
    timings.record_step(result, [])
    (entry,) = _lines(path)
    assert entry["peak_rss_bytes"] == 8_940_000_000
    timings.record_step(_result(), [])
    assert "peak_rss_bytes" not in _lines(path)[1]


def test_record_step_carries_the_steps_own_writes_when_the_reap_gave_them(tmp_path):
    """On Linux the driver's reap gives the step's own writes beside its window; a step line without them, as on Darwin, carries the window alone."""
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    result = _result()
    result.written_bytes, result.written_overlap = 278_700_000, ("corpus-build",)
    result.own_written_bytes = 4_096
    timings.record_step(result, [])
    timings.record_step(_result(), [])
    first, second = _lines(path)
    assert (first["written_bytes"], first["written_overlap"], first["own_written_bytes"]) == (
        278_700_000,
        ["corpus-build"],
        4_096,
    )
    assert "own_written_bytes" not in second


def test_wrap_spawn_passes_through_and_records(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    seen = {}

    def spawn(name, argv, *, emit, registry, stream):
        seen.update(name=name, argv=argv, emit=emit, registry=registry, stream=stream)
        return _result(name=name, rc=3, elapsed=0.0)

    timed = timings.wrap_spawn(spawn)
    result = timed("gate:js", ["cmd"], emit="E", registry="R", stream=True)
    assert result.returncode == 3
    assert seen == {"name": "gate:js", "argv": ["cmd"], "emit": "E", "registry": "R", "stream": True}
    (entry,) = _lines(path)
    assert (entry["name"], entry["rc"], entry["elapsed_s"]) == ("gate:js", 3, 0.0)


def test_wrap_spawn_skips_only_the_never_started_sentinel(tmp_path):
    path = tmp_path / "j.ndjson"
    timed = ct.CycleTimings(path).wrap_spawn(
        lambda name, argv, **kwargs: _result(name=name, rc=130, elapsed=0.0)
    )
    timed("build", [], emit=None, registry=None, stream=False)
    assert not path.exists()
    timed = ct.CycleTimings(path).wrap_spawn(
        lambda name, argv, **kwargs: _result(name=name, rc=130, elapsed=2.5)
    )
    timed("build", [], emit=None, registry=None, stream=False)
    (entry,) = _lines(path)
    assert (entry["rc"], entry["elapsed_s"]) == (130, 2.5)


def test_finish_copies_the_summary_blocks(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    payload = {
        "exit": "ok",
        "interrupted": False,
        "failures": [],
        "gates": {"js": {"status": "green"}},
        "plan": {"short_id": "abc"},
        "argv": ["prog", "--fresh"],
        "facts_status": "clean",
    }
    timings.finish(payload)
    (entry,) = _lines(path)
    assert entry["kind"] == "run"
    assert entry["format"] == ct.FORMAT
    assert entry["run"] == timings.run_id
    assert entry["host"] == timings.host
    assert entry["cpu_count"] == os.cpu_count()
    assert entry["power_mode"] == ct.power_mode()
    assert entry["started_at"] == timings.started_at
    assert entry["wall_s"] >= 0.0
    for key in ("exit", "interrupted", "failures", "gates", "plan", "argv"):
        assert entry[key] == payload[key]
    assert "facts_status" not in entry


def test_finish_defaults_missing_summary_keys_to_null(tmp_path):
    path = tmp_path / "j.ndjson"
    ct.CycleTimings(path).finish({})
    (entry,) = _lines(path)
    assert all(
        entry[key] is None
        for key in (
            "exit",
            "interrupted",
            "failures",
            "gates",
            "plan",
            "argv",
            "written",
            "alphabet",
        )
    )


# What `pmset -g` prints on the M5 Pro MacBook Pro in Low Power Mode. The other shapes swap its `powermode` line (`_POWERMODE_LINE`) for another.
PMSET_TEXT = """System-wide power settings:
Currently in use:
 standby              1
 Sleep On Power Button 1
 hibernatefile        /var/vm/sleepimage
 powernap             1
 networkoversleep     0
 disksleep            10
 sleep                0 (sleep prevented by caffeinate, powerd)
 hibernatemode        3
 ttyskeepawake        1
 displaysleep         10
 tcpkeepalive         1
 powermode            1
 womp                 1
"""
_POWERMODE_LINE = " powermode            1\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(PMSET_TEXT, 1, id="low-power"),
        pytest.param(PMSET_TEXT.replace(_POWERMODE_LINE, " powermode            0\n"), 0, id="normal"),
        pytest.param(PMSET_TEXT.replace(_POWERMODE_LINE, " powermode            2\n"), 2, id="high-power"),
        pytest.param(PMSET_TEXT.replace(_POWERMODE_LINE, ""), None, id="no-powermode-line"),
        pytest.param(
            PMSET_TEXT.replace(_POWERMODE_LINE, " lowpowermode         1\n"), None, id="lowpowermode"
        ),
        pytest.param(
            PMSET_TEXT.replace(_POWERMODE_LINE, " powermode            high\n"), None, id="not-a-number"
        ),
        pytest.param(PMSET_TEXT.replace(_POWERMODE_LINE, " powermode\n"), None, id="no-value"),
        pytest.param("pmset: command not found\n", None, id="garbage"),
        pytest.param("", None, id="empty"),
        pytest.param(None, None, id="no-text"),
    ],
)
def test_parse_power_mode_reads_the_powermode_line(text, expected):
    """The mode is the whole number on the line whose first word is `powermode`, whatever the settings around it: 0 normal, 1 Low Power Mode, 2 High Power Mode. A text without that line, or with a value that is not a whole number, has no mode, and a `lowpowermode` line is not read as one."""
    assert ct.parse_power_mode(text) == expected


@pytest.mark.parametrize(
    ("argv", "timeout_s"),
    [
        pytest.param(("{tmp}/missing-pmset", "-g"), ct.PMSET_TIMEOUT_S, id="missing"),
        pytest.param((sys.executable, "-c", "raise SystemExit(1)"), ct.PMSET_TIMEOUT_S, id="fails"),
        pytest.param((sys.executable, "-c", "import time; time.sleep(30)"), 0.5, id="times-out"),
    ],
)
def test_the_pmset_shim_reads_nothing_from_a_command_that_is_missing_fails_or_hangs(
    tmp_path, monkeypatch, argv, timeout_s
):
    """A machine without `pmset`, or a sandbox that blocks it, gives no text, and neither does a run that fails or does not finish in time, so the line records the mode as null and the writer never raises."""
    monkeypatch.setattr(ct, "PMSET", tuple(part.format(tmp=tmp_path) for part in argv))
    monkeypatch.setattr(ct, "PMSET_TIMEOUT_S", timeout_s)
    assert ct._pmset_text() is None


def test_power_mode_reads_what_pmset_prints(monkeypatch):
    monkeypatch.setattr(ct, "_power_mode_read", [])
    monkeypatch.setattr(ct, "PMSET", (sys.executable, "-c", "print(' powermode            2')"))
    assert ct._pmset_text() == " powermode            2\n"
    assert ct.power_mode() == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("balanced\n", 0, id="balanced"),
        pytest.param("power-saver\n", 1, id="power-saver"),
        pytest.param("performance\n", 2, id="performance"),
        pytest.param("quiet\n", None, id="another-profile"),
        pytest.param("", None, id="empty"),
        pytest.param(None, None, id="no-text"),
    ],
)
def test_parse_power_profile_reads_the_profile_as_a_power_mode(text, expected):
    """A Linux machine's power profile is recorded as the mode a Mac in the matching state records, so the reports group the two machines' lines by the same names; a profile outside the three has no mode."""
    assert ct.parse_power_profile(text) == expected


def test_power_mode_reads_the_power_profile_where_pmset_gives_no_mode(monkeypatch):
    """A machine without `pmset` reads its mode from `powerprofilesctl get`, and a machine with neither command reads none."""
    monkeypatch.setattr(ct, "_pmset_text", lambda: None)
    monkeypatch.setattr(ct, "POWER_PROFILE", (sys.executable, "-c", "print('power-saver')"))
    monkeypatch.setattr(ct, "_power_mode_read", [])
    assert ct._power_profile_text() == "power-saver\n"
    assert ct.power_mode() == 1
    monkeypatch.setattr(ct, "POWER_PROFILE", (sys.executable, "-c", "raise SystemExit(1)"))
    monkeypatch.setattr(ct, "_power_mode_read", [])
    assert ct._power_profile_text() is None
    assert ct.power_mode() is None


def test_power_mode_asks_for_no_power_profile_once_pmset_gives_a_mode(monkeypatch):
    def unasked():
        raise AssertionError("pmset gave a mode, so the profile is not read")

    monkeypatch.setattr(ct, "_pmset_text", lambda: PMSET_TEXT)
    monkeypatch.setattr(ct, "_power_profile_text", unasked)
    monkeypatch.setattr(ct, "_power_mode_read", [])
    assert ct.power_mode() == 1


def test_power_mode_runs_pmset_once_per_process_and_only_run_and_check_lines_carry_it(tmp_path, monkeypatch):
    """The first call reads the mode and every later call returns that reading, so a pass's run line and its check lines record one mode and no line spawns a command of its own. A step line takes its run line's mode and a pool line has no use for it, so neither carries the field. engine/conftest.py pins the reading for every other test, because a spawn marks a test's inputs untraced."""
    calls: list[None] = []

    def pmset_text():
        calls.append(None)
        return PMSET_TEXT

    monkeypatch.setattr(ct, "_power_mode_read", [])
    monkeypatch.setattr(ct, "_pmset_text", pmset_text)
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    timings.record_step(_result(), ["prog"])
    timings.record_check(_check_result())
    ct.record_check(_check_result(check="engine-contracts"), path=path)
    timings.finish({})
    assert ct.power_mode() == 1
    assert len(calls) == 1
    assert [(entry["kind"], entry.get("power_mode", "absent")) for entry in _lines(path)] == [
        ("step", "absent"),
        ("check", 1),
        ("check", 1),
        ("run", 1),
    ]


def test_a_power_mode_that_cannot_be_read_is_recorded_as_null(tmp_path, monkeypatch):
    """A run or check line whose mode could not be read records the field as null, which the reports keep apart from a line that predates the field."""
    monkeypatch.setattr(ct, "_power_mode_read", [])
    monkeypatch.setattr(ct, "_pmset_text", lambda: None)
    monkeypatch.setattr(ct, "_power_profile_text", lambda: None)
    path = tmp_path / "j.ndjson"
    ct.record_check(_check_result(), path=path)
    ct.CycleTimings(path).finish({})
    recorded = [(entry["kind"], entry["power_mode"]) for entry in _lines(path)]
    assert recorded == [("check", None), ("run", None)]


def test_wrap_spawn_records_each_steps_written_window_and_the_steps_that_overlapped_it(tmp_path):
    """A step's window runs from its spawn to its reap, so a gate that runs inside a build step's window is in that window's figure, and each names the other. A step whose window nothing overlapped reads only its own writes. The figures go on the result too, where the driver's summary table reads them."""
    path = tmp_path / "j.ndjson"
    meter = _Meter()
    timings = ct.CycleTimings(path, meter=meter)

    def spawn(name, argv, **kwargs):
        meter.own += {"corpus-build": 1_000, "gate:js": 30, "land": 5}[name]
        if name == "corpus-build":
            timed("gate:js", [], emit=None, registry=None, stream=False)
        return _result(name=name)

    timed = timings.wrap_spawn(spawn)
    corpus = timed("corpus-build", [], emit=None, registry=None, stream=False)
    timed("land", [], emit=None, registry=None, stream=False)
    windows = {entry["name"]: (entry["written_bytes"], entry["written_overlap"]) for entry in _lines(path)}
    assert windows == {
        "gate:js": (30, ["corpus-build"]),
        "corpus-build": (1_030, ["gate:js"]),
        "land": (5, []),
    }
    assert (corpus.written_bytes, corpus.written_overlap) == (1_030, ("gate:js",))


def test_finish_records_what_the_pass_wrote_with_its_basis_and_write_class(tmp_path):
    """The run line's `written` block is the meter's delta from the pass's start to its finish. In a shared coalition the outsiders' writes come out of `bytes`, and the named review server's are reported apart; the device and swap counters are the machine's. The class comes from the pass's step lines, here a run_build whose replay walked only the changed runes' texts."""
    path = tmp_path / "j.ndjson"
    meter = _Meter(outsider=True)
    timings = ct.CycleTimings(path, meter=meter)

    def run_build(name, argv, **kwargs):
        meter.own += 4_000
        meter.outsider = 700
        meter.server = 20
        meter.device += 9_000
        return _result(name=name, stdout="[t] replay_strings 2.0s scope=narrowed rss_gb=1.20")

    timings.wrap_spawn(run_build)("build", [], emit=None, registry=None, stream=False)
    meter.swap = 16_384
    writes = timings.finish({"exit": "ok", "plan": {"skip_run_build": False}})
    run = _lines(path)[-1]
    assert run["written"] == {
        "basis": "shared",
        "bytes": 4_000,
        "diskio_bytes": 0,
        "outsiders_bytes": 700,
        "outsiders_unread": 0,
        "review_server_bytes": 20,
        "device_bytes": 9_000,
        "swap_bytes": 16_384,
        "machine_wide": ["device_bytes", "swap_bytes"],
        "class": "narrowed",
    }
    assert writes is not None and writes.block == run["written"] and writes.ceiling is None


# One process's writes through `output_sink`'s helper: an output written fresh, written again with the same bytes, which it leaves in place, and replaced with other bytes.
HELPER_CALLS = """
import sys
from pathlib import Path
from engine.pipeline import output_sink
target = Path(sys.argv[1])
output_sink.write_output(target, b"same", keep_if_equal=True)
output_sink.write_output(target, b"same", keep_if_equal=True)
output_sink.replace_output(target, b"other!", keep_if_equal=True)
"""


def test_the_run_lines_outputs_block_sums_every_processs_helper_calls_and_removes_the_counts_file(tmp_path):
    """Every process of a pass inherits the counts file the cycle names (`OUTPUT_COUNTS_ENV`, `CycleTimings.open_output_counts`), and each call through `output_sink`'s helper appends its line there. The run line's `written` block sums them all as `outputs`, here three processes' four bytes written and kept and six replaced, and the file is gone once the run line is written. A pass with no helper call has no `outputs` block."""
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path, meter=_Meter())
    counts = timings.open_output_counts(tmp_path / "cycle")
    env = {**os.environ, ct.OUTPUT_COUNTS_ENV: str(counts)}
    root = Path(__file__).resolve().parent.parent
    for index in range(3):
        target = tmp_path / f"output-{index}"
        subprocess.run([sys.executable, "-c", HELPER_CALLS, str(target)], env=env, cwd=root, check=True)
    timings.finish({"exit": "ok", "plan": {}})
    assert _lines(path)[-1]["written"]["outputs"] == {
        "files": 6,
        "bytes": 30,
        "changed_bytes": 30,
        "kept_bytes": 12,
    }
    assert not counts.exists()

    quiet = ct.CycleTimings(path, meter=_Meter())
    unused = quiet.open_output_counts(tmp_path / "cycle")
    quiet.finish({"exit": "ok", "plan": {}})
    assert "outputs" not in _lines(path)[-1]["written"]
    assert not unused.exists()


def test_a_pass_whose_writes_are_unclassed_has_no_write_class(tmp_path):
    """A pass the cycle marks with `unclass_writes`, one that ran the accepted snapshot's remake after its run_build, records its writes with a null `class`, where the same pass unmarked has its plan's class."""
    path = tmp_path / "j.ndjson"
    plan = {"skip_run_build": True, "skip_corpus": True}
    ct.CycleTimings(path, meter=_Meter()).finish({"exit": "ok", "plan": plan})
    assert _lines(path)[-1]["written"]["class"] == "nothing"
    unclassed = ct.CycleTimings(path, meter=_Meter())
    unclassed.unclass_writes()
    writes = unclassed.finish({"exit": "ok", "plan": plan})
    assert _lines(path)[-1]["written"]["class"] is None
    assert writes is not None and writes.write_class is None and writes.ceiling is None


@pytest.mark.parametrize("fault", ["raises", "self-check"])
def test_a_failing_write_meter_never_fails_the_pass(tmp_path, capsys, fault):
    """A reading that raises is dropped, so its windows have no figure and the run line no `written` block. A reading that fails its self-check sends the pass's figure to the device's machine-wide count. Each says why on a `[warn]` line, and the step and run lines are still written."""
    path = tmp_path / "j.ndjson"
    meter = _Meter()
    if fault == "raises":

        def broken(device):
            raise OSError("no coalition")

        timings = ct.CycleTimings(path, meter=broken)
    else:
        meter.check = "the scan did not find the reader in its own coalition"
        timings = ct.CycleTimings(path, meter=meter)
    meter.device += 5_000
    timings.wrap_spawn(lambda name, argv, **kwargs: _result(name=name))(
        "gate:js", [], emit=None, registry=None, stream=False
    )
    timings.finish({"exit": "ok", "plan": {}})
    step, run = _lines(path)
    assert "written_bytes" not in step
    out = capsys.readouterr().out
    if fault == "raises":
        assert run["written"] is None
        assert "[warn] write meter: a reading raised OSError('no coalition')" in out
    else:
        assert (run["written"]["basis"], run["written"]["bytes"]) == ("device", 5_000)
        assert "the scan did not find the reader" in run["written"]["warning"]
        assert f"[warn] {run['written']['warning']}\n" in out


def _phases(*lines):
    return [{"name": "build", "inner": ct.parse_inner_timings("\n".join(lines))}]


@pytest.mark.parametrize(
    ("plan", "steps", "expected"),
    [
        (
            {"skip_run_build": False},
            _phases("[t] replay_strings 26.0s scope=full"),
            "full-replay",
        ),
        ({"skip_run_build": False}, _phases("[t] replay_strings 2.0s scope=narrowed"), "narrowed"),
        ({"skip_run_build": True, "skip_corpus": False}, [], "corpus-only"),
        ({"skip_run_build": True, "skip_corpus": True, "refresh_assets": True}, [], "corpus-only"),
        ({"skip_run_build": True, "skip_corpus": True}, [{"name": "gate:js"}], "nothing"),
        (
            {"skip_run_build": True, "skip_corpus": True},
            [{"name": "gate:js"}, {"name": "gate:engine-contracts"}],
            "tests-only",
        ),
        ({"skip_run_build": False}, _phases("[t] replay_strings 25.0s rss_gb=3.0"), None),
        (None, [], None),
    ],
)
def test_write_class_takes_the_first_class_that_applies(plan, steps, expected):
    """Without an alphabet to compare, the run_build tokens decide first, full replay before narrowed replay, and the plan flags decide the rest. A pass that ran run_build without a replay scope, such as one that stopped before the replay, has no class. A pass whose only heavy work was a test gate is `tests-only`."""
    assert ct.write_class({"plan": plan}, steps) == expected


def test_a_pass_whose_alphabet_differs_from_the_previous_finished_passs_is_a_letter_batch(tmp_path):
    """The run line records the alphabet the cycle hands it (`alphabet_record` over `alphabet.ALPHABET`), so a letter batch shows even on a pass that skips run_build. The pass is a letter batch, ahead of the class its plan gives it, when that alphabet differs from the one the latest run line from this host that finished ok records (`previous_pass_alphabet`); a failed pass, another host's and a run line with no record are passed over. With no such run line, or no alphabet of its own, the pass takes its class from the other rules."""
    path = tmp_path / "j.ndjson"

    def finish(codepoints):
        timings = ct.CycleTimings(path, meter=_Meter(), alphabet=codepoints)
        timings.finish({"exit": "ok", "plan": {"skip_run_build": True, "skip_corpus": False}})
        run = _lines(path)[-1]
        return run["alphabet"], run["written"]["class"]

    before = ct.alphabet_record([0xE650, 0x0020, 0xE650])
    assert before == {"sha256": hashlib.sha256(b"0020,E650").hexdigest(), "codepoints": 2}
    assert finish([0x0020, 0xE650]) == (before, "corpus-only")
    grown = [0x0020, 0xE650, 0xE651]
    after = ct.alphabet_record(grown)
    host = socket.gethostname()
    _write_journal(
        path,
        [
            *_lines(path),
            {"kind": "run", "run": "failed", "host": host, "exit": "failed", "alphabet": after},
            {"kind": "run", "run": "elsewhere", "host": "elsewhere", "exit": "ok", "alphabet": after},
            {"kind": "run", "run": "unrecorded", "host": host, "exit": "ok", "alphabet": None},
        ],
    )
    assert finish(grown) == (after, "letter-batch")
    assert finish(grown) == (after, "corpus-only")
    assert finish(None) == (None, "corpus-only")


def test_write_ceiling_is_this_hosts_first_three_metered_passes_plus_a_quarter(monkeypatch):
    """Only this host's passes of the class that finished ok and read the pass's own figure count, and the first three of them set the ceiling, so a later pass cannot raise it. Until three exist the class has none, and a number in `PASS_WRITE_CEILING_BYTES` overrides the journal."""

    def run(written, *, host="h1", exit="ok", basis="own", write_class="narrowed"):
        return {
            "host": host,
            "exit": exit,
            "written": {"basis": basis, "bytes": written, "class": write_class},
        }

    runs = [
        run(100),
        run(9_000, host="h2"),
        run(9_000, exit="failed"),
        run(9_000, basis="device"),
        run(9_000, write_class="full-replay"),
        run(400),
        {"host": "h1", "exit": "ok"},
    ]
    assert ct.write_ceiling("narrowed", "h1", runs) is None
    runs += [run(200), run(9_000)]
    assert ct.write_ceiling("narrowed", "h1", runs) == 500
    assert ct.write_ceiling(None, "h1", runs) is None
    monkeypatch.setitem(ct.PASS_WRITE_CEILING_BYTES, "narrowed", 300)
    assert ct.write_ceiling("narrowed", "h1", runs) == 300


def test_finish_warns_when_the_pass_wrote_over_its_class_ceiling(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path, meter=(meter := _Meter()))
    _write_journal(
        path,
        [
            {"kind": "run", "run": f"r{index}", "host": timings.host, "exit": "ok", "written": block}
            for index, block in enumerate(
                [{"basis": "own", "bytes": written, "class": "nothing"} for written in (100, 400, 200)]
            )
        ],
    )
    meter.own = 600
    writes = timings.finish({"exit": "ok", "plan": {"skip_run_build": True, "skip_corpus": True}})
    assert writes is not None and (writes.write_class, writes.ceiling, writes.over) == ("nothing", 500, True)
    assert (
        "[warn] this pass wrote 600 B, over the nothing class's write ceiling of 500 B"
        in capsys.readouterr().out
    )


def test_append_warns_once_and_never_raises(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("")
    timings = ct.CycleTimings(blocker / "j.ndjson")
    timings.record_step(_result(), [])
    timings.finish({})
    err = capsys.readouterr().err
    assert err.count("warning: failed to append") == 1


def test_the_format_stamp_names_the_check_keyed_shape():
    assert ct.FORMAT == "ams-cycle-timings/2"


def test_check_result_ok_is_green_and_nothing_else():
    assert _check_result(outcome="green").ok
    assert not _check_result(outcome="red").ok
    assert not _check_result(outcome="skipped").ok


def test_record_check_writes_one_parentless_check_line(tmp_path):
    path = tmp_path / "j.ndjson"
    ct.record_check(_check_result(), path=path)
    (entry,) = _lines(path)
    assert entry == {
        "format": ct.FORMAT,
        "kind": "check",
        "check": "make-test",
        "outcome": "green",
        "status": "green",
        "failures": [],
        "failed_ids": [],
        "host": socket.gethostname(),
        "cpu_count": os.cpu_count(),
        "power_mode": ct.power_mode(),
        "finished_at": entry["finished_at"],
        "programs": "blood",
    }
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", entry["finished_at"])


def test_a_check_line_carries_its_own_machine_context(tmp_path):
    """A check line records its own host, cores, and power mode, because an interactive check has no run line to say which machine it ran on or in which mode."""
    path = tmp_path / "j.ndjson"
    ct.record_check(_check_result(), path=path)
    (entry,) = _lines(path)
    assert entry["host"] == socket.gethostname()
    assert entry["cpu_count"] == os.cpu_count()
    assert entry["power_mode"] == ct.power_mode()


def test_record_check_carries_the_parent_and_the_cost_when_given_them(tmp_path):
    path = tmp_path / "j.ndjson"
    ct.record_check(
        _check_result(
            check="engine-contracts",
            outcome="red",
            status="FAILED (2 unexplained)",
            failures=["engine suite: 2 unexplained failure(s)"],
            failed_ids=["engine/test_a.py::test_x", "engine/test_b.py::test_y"],
        ),
        run="abc123def456",
        argv=["uv", "run", "pytest", "engine/"],
        elapsed_s=112.349,
        peak_rss_bytes=5_560_000_000,
        path=path,
    )
    (entry,) = _lines(path)
    assert entry["check"] == "engine-contracts"
    assert entry["outcome"] == "red"
    assert entry["status"] == "FAILED (2 unexplained)"
    assert entry["failures"] == ["engine suite: 2 unexplained failure(s)"]
    assert entry["failed_ids"] == ["engine/test_a.py::test_x", "engine/test_b.py::test_y"]
    assert entry["run"] == "abc123def456"
    assert entry["argv"] == ["uv", "run", "pytest", "engine/"]
    assert entry["elapsed_s"] == 112.3
    assert entry["peak_rss_bytes"] == 5_560_000_000


@pytest.mark.parametrize(
    ("figure", "fields"),
    [
        (
            write_meter.WriteFigure("reaped", 15 << 20),
            {"written_bytes": 15 << 20, "written_basis": "reaped"},
        ),
        (
            write_meter.WriteFigure("shared", 9_000, 400, 2),
            {
                "written_bytes": 9_000,
                "written_basis": "shared",
                "written_outsiders_bytes": 400,
                "written_outsiders_unread": 2,
            },
        ),
        (write_meter.WriteFigure("own", 0), {"written_bytes": 0, "written_basis": "own"}),
    ],
)
def test_record_check_carries_the_written_figure_it_is_given(tmp_path, figure, fields):
    """A figure's bytes and basis go on the check line, and the outsiders only in the shared basis."""
    path = tmp_path / "j.ndjson"
    ct.record_check(_check_result(), written=figure, path=path)
    (entry,) = _lines(path)
    assert {key: value for key, value in entry.items() if key.startswith("written")} == fields


def test_a_check_line_whose_tally_failed_has_no_written_fields_and_warns(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    ct.record_check(
        _check_result(),
        written=write_meter.WriteFigure(None, None, warning="write meter: it broke"),
        path=path,
    )
    ct.record_check(_check_result(), path=path)
    assert all(not key.startswith("written") for entry in _lines(path) for key in entry)
    assert capsys.readouterr().out.count("write meter: it broke") == 1


def test_a_line_s_phases_are_read_from_what_the_program_wrote_or_from_what_the_cycle_did():
    """The program's check line holds the `[t]` lines of its build as it wrote them (`CheckEnd.tell` in `engine/build-blood/journal.blood`), and a cycle's step line holds them read, so a build by hand can be compared with a pass's. A line with neither has no phases."""
    lines = ["[t] kernel_build_tables 220.2s width=5", "[t] readback 0.5s commit=abc1234"]
    read = ct.parse_inner_timings("\n".join(lines))
    assert [phase["label"] for phase in read] == ["kernel_build_tables", "readback"]
    assert ct.phases({"lines": [*lines, 3]}) == ct.phases({"inner": [*read, "x"]}) == read
    assert ct.phases({"inner": None}) == ct.phases({}) == []


def test_a_check_line_never_journals_recordable(tmp_path):
    """`recordable` only tells the current pass whether it may write a green record, so it is not journaled."""
    path = tmp_path / "j.ndjson"
    ct.record_check(_check_result(recordable=True), path=path)
    (entry,) = _lines(path)
    assert "recordable" not in entry


def test_record_check_resolves_the_journal_when_the_call_is_made(tmp_path, monkeypatch):
    """engine/conftest.py's autouse redirect patches `JOURNAL`, which works only because no default argument binds it at import."""
    journal = tmp_path / "redirected.ndjson"
    monkeypatch.setattr(ct, "JOURNAL", journal)
    ct.record_check(_check_result())
    assert [entry["check"] for entry in _lines(journal)] == ["make-test"]


def test_cycle_record_check_tags_the_run_and_writes_to_the_instance_journal(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    timings.record_check(_check_result(check="conform"), elapsed_s=3.04)
    (entry,) = _lines(path)
    assert entry["kind"] == "check"
    assert entry["check"] == "conform"
    assert entry["run"] == timings.run_id
    assert entry["elapsed_s"] == 3.0


def test_record_check_warns_once_when_the_journal_cannot_be_written(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ct, "_check_warn_state", [False])
    blocker = tmp_path / "notadir"
    blocker.write_text("")
    for _ in range(2):
        ct.record_check(_check_result(), path=blocker / "j.ndjson")
    err = capsys.readouterr().err
    assert err.count("warning: failed to append") == 1


def test_load_checks_returns_every_check_line_in_file_order(tmp_path):
    path = tmp_path / "j.ndjson"
    timings = ct.CycleTimings(path)
    ct.record_check(_check_result(check="engine-contracts"), path=path)
    timings.record_step(_result(), [])
    timings.record_check(_check_result(check="build"))
    ct.record_check(_check_result(check="make-test", outcome="skipped", status="skipped"), path=path)
    timings.finish({})
    checks = ct.load_checks(path)
    assert [check["check"] for check in checks] == ["engine-contracts", "build", "make-test"]
    assert [check.get("run") for check in checks] == [None, timings.run_id, None]


def test_load_checks_skips_a_torn_line(tmp_path):
    path = tmp_path / "j.ndjson"
    torn = json.dumps({"kind": "check", "check": "torn", "failed_ids": ["a"]})[:24]
    path.write_text(
        "\n".join(
            [
                json.dumps({"kind": "check", "check": "first"}),
                torn,
                json.dumps({"kind": "check", "check": "second"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert [check["check"] for check in ct.load_checks(path)] == ["first", "second"]


def test_load_checks_reads_a_missing_journal_as_no_checks(tmp_path):
    assert ct.load_checks(tmp_path / "absent.ndjson") == []


def test_load_journal_ignores_check_lines_parented_or_not(tmp_path):
    """Check lines are not steps, and a check line that names a run does not create a run entry."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "gate:make-test", "elapsed_s": 1.0},
            {"kind": "check", "run": "r1", "check": "make-test", "outcome": "green", "elapsed_s": 1.0},
            {"kind": "check", "check": "engine-contracts", "outcome": "red", "elapsed_s": 2.0},
            {"kind": "check", "run": "r9", "check": "conform", "outcome": "green"},
        ],
    )
    runs, steps, order = ct.load_journal(path)
    assert order == ["r1"]
    assert runs == {}
    assert [step["name"] for step in steps["r1"]] == ["gate:make-test"]


def test_the_readers_pass_over_the_lines_and_fields_an_older_journal_holds(tmp_path, capsys):
    """An older journal holds `pool` lines and a `mem_total_bytes` on its run and check lines. No reader counts the one or needs the other."""
    path = tmp_path / "j.ndjson"
    memory = {"mem_total_bytes": 51_539_607_552}
    _write_journal(
        path,
        [
            {"kind": "pool", "host": "h1", "unit": "corpus", "worker_peak_rss_bytes": {"gw0": 5_560_000_000}},
            {"kind": "step", "run": "r1", "host": "h1", "name": "build", "rc": 0, "elapsed_s": 1.0},
            {"kind": "check", "host": "h1", "check": "conform", "outcome": "green", "elapsed_s": 2.0}
            | memory,
            {"kind": "run", "run": "r1", "host": "h1", "cpu_count": 8, "wall_s": 10.5, "exit": "ok"} | memory,
        ],
    )
    runs, steps, order = ct.load_journal(path)
    assert (set(runs), order) == ({"r1"}, ["r1"])
    assert [step["name"] for step in steps["r1"]] == ["build"]
    assert [check["check"] for check in ct.load_checks(path)] == ["conform"]
    for view in ([], ["--by-step"], ["--by-outcome"], ["--critical-path"]):
        assert ct.main(["--journal", str(path), *view]) == 0
    assert "1 runs recorded" in capsys.readouterr().out


def test_load_journal_missing_file(tmp_path):
    assert ct.load_journal(tmp_path / "absent.ndjson") == ({}, {}, [])


def test_load_journal_tolerates_junk_and_orphan_steps(tmp_path):
    path = tmp_path / "j.ndjson"
    path.write_text(
        "\n".join(
            [
                json.dumps({"kind": "step", "run": "r1", "name": "a", "elapsed_s": 1.0}),
                "",
                "{not json",
                json.dumps([1, 2, 3]),
                json.dumps({"kind": "step", "name": "no-run-key"}),
                json.dumps({"kind": "run", "run": "r2", "exit": "ok"}),
                json.dumps({"kind": "step", "run": "r1", "name": "b", "elapsed_s": 2.0}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    runs, steps, order = ct.load_journal(path)
    assert order == ["r1", "r2"]
    assert set(runs) == {"r2"}
    assert [step["name"] for step in steps["r1"]] == ["a", "b"]
    assert steps["r2"] == []


def test_main_reports_a_missing_journal(tmp_path, capsys):
    assert ct.main(["--journal", str(tmp_path / "absent.ndjson")]) == 0
    out = capsys.readouterr().out
    assert "No timing journal at" in out
    assert "absent.ndjson" in out


def test_main_does_not_report_an_empty_journal_when_only_checks_are_recorded(tmp_path, capsys):
    """The empty-journal message is only for a journal with no records, and a journal with only check lines is not empty."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [{"kind": "check", "host": "h1", "check": "make-test", "outcome": "green", "elapsed_s": 90.0}],
    )
    assert ct.main(["--journal", str(path), "--by-outcome"]) == 0
    out = capsys.readouterr().out
    assert "No timing journal" not in out
    assert "make-test" in out


def _view_journal(tmp_path):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "fast", "rc": 1, "elapsed_s": 1.0},
            {
                "kind": "step",
                "run": "r1",
                "host": "h1",
                "name": "slow",
                "rc": 0,
                "elapsed_s": 9.0,
                "peak_rss_bytes": 8_940_000_000,
                "inner": [{"label": "phase-a", "elapsed_s": 3.5, "rss_gb": 8.12}],
            },
            {
                "kind": "run",
                "run": "r1",
                "host": "h1",
                "cpu_count": 8,
                "started_at": "2026-01-01T00:00:00Z",
                "wall_s": 10.5,
                "exit": "ok",
                "plan": {"short_id": "abc"},
            },
        ],
    )
    return path


def test_main_default_view_lists_steps_slowest_first(tmp_path, capsys):
    path = _view_journal(tmp_path)
    assert ct.main(["--journal", str(path)]) == 0
    out = capsys.readouterr().out
    assert "1 runs recorded" in out
    assert "host=h1" in out
    assert "cpus=8" in out
    assert "wall=10.5s" in out
    assert "exit=ok" in out
    assert out.index("slow") < out.index("fast")
    assert "(rc 1)" in out
    assert "rss=8.94GB" in out
    assert "phase-a" not in out


def test_main_default_view_prints_what_each_run_and_step_wrote(tmp_path, capsys):
    """A run header carries the pass's `written=` bytes, with its basis when it is not `own`, and a step row its window's, marked `+` when another step overlapped it. A run line from before the meter shows neither."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "corpus-build", "elapsed_s": 9.0, "rc": 0}
            | {"written_bytes": 46_300_000, "written_overlap": ["gate:js"]},
            {"kind": "step", "run": "r1", "host": "h1", "name": "land", "elapsed_s": 1.0, "rc": 0}
            | {"written_bytes": 512, "written_overlap": []},
            {"kind": "run", "run": "r1", "host": "h1", "wall_s": 10.0, "exit": "ok"}
            | {"written": {"basis": "shared", "bytes": 47_000_000}},
            {"kind": "run", "run": "r2", "host": "h1", "wall_s": 5.0, "exit": "ok"},
        ],
    )
    assert ct.main(["--journal", str(path)]) == 0
    out = capsys.readouterr().out
    assert "exit=ok  written=47.0MB  basis=shared" in out
    assert "corpus-build  written=46.3MB+" in out
    assert re.search(r"land  written=512B$", out, re.MULTILINE)
    assert out.count("written=") == 3


def test_main_default_view_names_a_power_mode_other_than_normal(tmp_path, capsys):
    """A run header names Low Power Mode and High Power Mode plainly and says when the mode could not be read. A normal pass and a run line that predates the field show nothing."""

    def run(index, **power):
        return {
            "kind": "run",
            "run": f"r{index}",
            "host": "h1",
            "cpu_count": 8,
            "started_at": f"2026-01-0{index}T00:00:00Z",
            "wall_s": 1.0,
            "exit": "ok",
            **power,
        }

    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [run(1, power_mode=1), run(2, power_mode=2), run(3, power_mode=0), run(4, power_mode=None), run(5)],
    )
    assert ct.main(["--journal", str(path)]) == 0
    headers = [line for line in capsys.readouterr().out.splitlines() if "host=h1" in line]
    assert headers == [
        "2026-01-01T00:00:00Z  host=h1  cpus=8  low power  wall=1.0s  exit=ok",
        "2026-01-02T00:00:00Z  host=h1  cpus=8  high power  wall=1.0s  exit=ok",
        "2026-01-03T00:00:00Z  host=h1  cpus=8  wall=1.0s  exit=ok",
        "2026-01-04T00:00:00Z  host=h1  cpus=8  power mode unread  wall=1.0s  exit=ok",
        "2026-01-05T00:00:00Z  host=h1  cpus=8  wall=1.0s  exit=ok",
    ]


def test_main_inner_flag_expands_phase_lines(tmp_path, capsys):
    path = _view_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--inner"]) == 0
    out = capsys.readouterr().out
    assert "phase-a" in out
    assert "3.5s" in out
    assert "rss=8.12GB" in out


def test_main_default_view_flags_a_run_with_no_run_record(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {
                "kind": "step",
                "run": "r1",
                "host": "h1",
                "name": "build",
                "rc": 0,
                "elapsed_s": 5.0,
                "finished_at": "2026-01-01T00:05:00Z",
            }
        ],
    )
    assert ct.main(["--journal", str(path)]) == 0
    out = capsys.readouterr().out
    assert "no run record" in out
    assert "host=h1" in out
    assert "2026-01-01T00:05:00Z" in out


def _build_phases(commit, format2, headroom):
    return [
        {"label": "kernel_build_tables", "elapsed_s": 220.2, "runes": 44},
        {
            "label": "readback",
            "elapsed_s": 41.2,
            "commit": commit,
            "settle_format2": format2,
            "settle_format3": 927,
            "subtable_offset_headroom": headroom,
            "gsub_lookups": 549,
            "settle_rules": 29_214,
            "largest_group_rule_bytes": 33_542,
        },
    ]


def test_main_by_commit_lists_each_builds_figures_under_its_commit(tmp_path, capsys):
    """The view reads the cycle's build step lines and the run_build check lines recorded outside a cycle, oldest first by finish time. A rebuild that reproduces a row's figures adds to its count, and builds under one commit that disagree get a row each, since the tree can hold edits HEAD does not. A cycle's own check line and a read-back line without figures are not readings."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {
                "kind": "step",
                "run": "r1",
                "name": "build",
                "finished_at": "2026-10-04T08:00:00Z",
                "inner": _build_phases("779dcad4", 2_100, 29_000),
            },
            {
                "kind": "check",
                "check": "build",
                "run": "r1",
                "finished_at": "2026-10-04T08:00:01Z",
                "inner": _build_phases("779dcad4", 9_999, 1),
            },
            {
                "kind": "check",
                "check": "build",
                "finished_at": "2026-10-05T09:00:00Z",
                "inner": _build_phases("95521363", 2_298, 27_997),
            },
            {
                "kind": "step",
                "run": "r2",
                "name": "build",
                "finished_at": "2026-10-05T10:00:00Z",
                "inner": _build_phases("95521363", 2_298, 27_997),
            },
            {
                "kind": "step",
                "run": "r3",
                "name": "build",
                "finished_at": "2026-10-04T09:00:00Z",
                "inner": _build_phases("779dcad4", 2_200, 28_500),
            },
            {
                "kind": "step",
                "run": "r4",
                "name": "build",
                "finished_at": "2026-10-05T11:00:00Z",
                "inner": [{"label": "readback", "elapsed_s": 40.0}],
            },
        ],
    )
    assert ct.main(["--journal", str(path), "--by-commit"]) == 0
    rows = [line.split() for line in capsys.readouterr().out.splitlines() if re.match(r"^[0-9a-f]{8} ", line)]
    assert rows == [
        [
            "779dcad4",
            "44",
            "3,027",
            "2,100",
            "927",
            "29,000",
            "549",
            "29,214",
            "33,542",
            "1",
            "2026-10-04T08:00:00Z",
        ],
        [
            "779dcad4",
            "44",
            "3,127",
            "2,200",
            "927",
            "28,500",
            "549",
            "29,214",
            "33,542",
            "1",
            "2026-10-04T09:00:00Z",
        ],
        [
            "95521363",
            "44",
            "3,225",
            "2,298",
            "927",
            "27,997",
            "549",
            "29,214",
            "33,542",
            "2",
            "2026-10-05T09:00:00Z",
        ],
    ]


def test_main_by_step_aggregates_median_max_latest(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": f"r{i}", "host": "h1", "name": "gate:conform", "rc": 0, "elapsed_s": s}
            for i, s in enumerate([1.0, 2.0, 8.0, 3.0], start=1)
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"step\s+host\s+power\s+runs\s+median\s+max\s+latest\s+maxrss", out)
    assert re.search(r"gate:conform\s+h1\s+unrecorded\s+4\s+2\.5s\s+8\.0s\s+3\.0s", out)


def test_main_by_step_reports_the_max_recorded_rss_per_step(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "build", "rc": 0, "elapsed_s": 1.0},
            {
                "kind": "step",
                "run": "r2",
                "host": "h1",
                "name": "build",
                "rc": 0,
                "elapsed_s": 2.0,
                "peak_rss_bytes": 8_940_000_000,
            },
            {
                "kind": "step",
                "run": "r3",
                "host": "h1",
                "name": "build",
                "rc": 0,
                "elapsed_s": 3.0,
                "peak_rss_bytes": 2_000_000_000,
            },
            {"kind": "step", "run": "r1", "host": "h1", "name": "merge", "rc": 0, "elapsed_s": 0.5},
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"build\s+h1\s+unrecorded\s+3\s+2\.0s\s+3\.0s\s+3\.0s\s+8\.94GB", out)
    assert re.search(r"merge\s+h1\s+unrecorded\s+1\s+0\.5s\s+0\.5s\s+0\.5s\s*$", out, re.MULTILINE)


def test_main_by_step_reports_each_steps_median_and_largest_written_window(tmp_path, capsys):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": f"r{index}", "host": "h1", "name": "land", "rc": 0, "elapsed_s": 1.0}
            | ({} if written is None else {"written_bytes": written})
            for index, written in enumerate([None, 3_000_000, 1_000_000, 50_000_000])
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"maxrss\s+written\s+maxwritten$", out, re.MULTILINE)
    assert re.search(
        r"^land\s+h1\s+unrecorded\s+4\s+1\.0s\s+1\.0s\s+1\.0s\s+3\.0MB\s+50\.0MB$", out, re.MULTILINE
    )


def test_main_by_step_prefers_a_steps_own_writes_to_its_window(tmp_path, capsys):
    """A step line that carries `own_written_bytes` counts those, and one without counts its window."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "gate:js", "rc": 0, "elapsed_s": 1.0}
            | {
                "written_bytes": 278_700_000,
                "written_overlap": ["corpus-build"],
                "own_written_bytes": 2_000_000,
            },
            {"kind": "step", "run": "r2", "host": "h1", "name": "gate:js", "rc": 0, "elapsed_s": 1.0}
            | {"written_bytes": 6_000_000, "written_overlap": []},
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(
        r"^gate:js\s+h1\s+unrecorded\s+2\s+1\.0s\s+1\.0s\s+1\.0s\s+4\.0MB\s+6\.0MB$", out, re.MULTILINE
    )


def test_main_writes_lists_the_check_lines_figures_by_host_and_check(tmp_path, capsys):
    """Each host and check gets a row with its lines, median, largest and latest bytes and the bases they rest on; a check line without a figure is left out."""

    def check(name, written, *, host="h1", basis="reaped"):
        return {"kind": "check", "check": name, "host": host, "outcome": "green"} | (
            {} if written is None else {"written_bytes": written, "written_basis": basis}
        )

    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            check("make-test", 3_000_000),
            check("make-test", 1_000_000),
            check("make-test", None),
            check("engine-contracts", 90_000_000, basis="shared"),
            check("engine-contracts", 10_000_000, basis="own"),
            check("blood-check", 7_000_000, host="h0"),
        ],
    )
    assert ct.main(["--journal", str(path), "--writes"]) == 0
    rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["No", "run", "line"] == rows[
        rows.index(["host", "check", "lines", "median", "largest", "latest", "basis"]) - 2
    ][:3]
    assert [row for row in rows if row and row[0] in ("h0", "h1")] == [
        ["h0", "blood-check", "1", "7.0MB", "7.0MB", "7.0MB", "reaped"],
        ["h1", "engine-contracts", "2", "50.0MB", "90.0MB", "10.0MB", "own,shared"],
        ["h1", "make-test", "2", "2.0MB", "3.0MB", "1.0MB", "reaped"],
    ]


def test_main_writes_groups_metered_runs_by_host_and_class_against_each_ceiling(tmp_path, capsys):
    """`--writes` reads only run lines whose `written` block holds the pass's own figure: one from before the meter is left out, and one in the device basis is counted in a closing line instead. Each host and class gets a row with its runs, median, largest and latest bytes, its ceiling, and how many runs went over it."""

    def run(index, written, *, host="h1", write_class: str | None = "narrowed", basis="own"):
        return {
            "kind": "run",
            "run": f"r{index}",
            "host": host,
            "exit": "ok",
            "written": {"basis": basis, "bytes": written, "class": write_class},
        }

    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            run(1, 100_000_000),
            run(2, 400_000_000),
            run(3, 200_000_000),
            run(4, 900_000_000),
            run(5, 7_000_000, write_class="nothing"),
            run(6, 2_000_000_000, host="h0", write_class=None),
            run(7, 9_000_000_000, basis="device"),
            {"kind": "run", "run": "r8", "host": "h1", "exit": "ok"},
        ],
    )
    assert ct.main(["--journal", str(path), "--writes"]) == 0
    rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert ["host", "class", "runs", "median", "largest", "latest", "ceiling", "over"] in rows
    body = [row for row in rows if row and row[0] in ("h0", "h1")]
    assert body == [
        ["h0", "unclassified", "1", "2.0GB", "2.0GB", "2.0GB", "-", "-"],
        ["h1", "narrowed", "4", "300.0MB", "900.0MB", "900.0MB", "500.0MB", "1"],
        ["h1", "nothing", "1", "7.0MB", "7.0MB", "7.0MB", "-", "-"],
    ]
    assert ["1", "run", "line(s)", "read", "only", "the", "device's"] == rows[-3][:7]
    assert (
        rows[-1]
        == "No check line in this journal that is neither refused nor overtaken carries a written figure yet.".split()
    )


def _check_timing_journal(tmp_path):
    """One cycle's gate:make-test step with its check line, plus three interactive runs of the same suite: two with an elapsed time and one skipped."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {
                "kind": "step",
                "run": "r1",
                "host": "h1",
                "name": "gate:make-test",
                "rc": 0,
                "elapsed_s": 200.0,
            },
            {
                "kind": "check",
                "run": "r1",
                "host": "h1",
                "check": "make-test",
                "outcome": "green",
                "elapsed_s": 200.0,
            },
            {"kind": "check", "host": "h1", "check": "make-test", "outcome": "green", "elapsed_s": 100.0},
            {"kind": "check", "host": "h1", "check": "make-test", "outcome": "green", "elapsed_s": 120.0},
            {"kind": "check", "host": "h1", "check": "make-test", "outcome": "skipped"},
        ],
    )
    return path


def test_main_by_step_gives_an_interactive_check_a_row_of_its_own(tmp_path, capsys):
    """A gate that shares the machine with a cycle pass and the same suite run alone are different measurements, so the gate:* row and the check's row are kept separate."""
    path = _check_timing_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(
        r"^gate:make-test\s+h1\s+unrecorded\s+1\s+200\.0s\s+200\.0s\s+200\.0s", out, re.MULTILINE
    )
    assert re.search(
        r"^check:make-test\s+h1\s+unrecorded\s+2\s+110\.0s\s+120\.0s\s+120\.0s", out, re.MULTILINE
    )


def test_main_by_step_counts_neither_a_parented_check_nor_a_skipped_one(tmp_path, capsys):
    """The parented check's seconds are already in its step line. The skipped check has none, and counting it as zero would pull the median down."""
    path = _check_timing_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    row = re.search(r"^check:make-test\s+h1\s+unrecorded\s+(\d+)\s", out, re.MULTILINE)
    assert row is not None and row.group(1) == "2"


@pytest.mark.parametrize("status", [ct.REFUSED_STATUS, ct.OVERTAKEN_STATUS])
def test_main_by_step_leaves_out_a_run_that_checked_nothing(tmp_path, capsys, status):
    path = tmp_path / "j.ndjson"
    line = {"kind": "check", "host": "h1", "check": "build", "outcome": "red"}
    _write_journal(
        path,
        [{**line, "status": "FAILED", "elapsed_s": 9.0}, {**line, "status": status, "elapsed_s": 1.0}],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^check:build\s+h1\s+unrecorded\s+1\s+9\.0s\s+9\.0s\s+9\.0s", out, re.MULTILINE)


def test_main_by_step_keeps_the_run_build_check_out_of_the_run_build_build_row(tmp_path, capsys):
    """`run_build` is both a step name and a check name, and an interactive `--kern-only` run records the check with no step. Merging the rows would inflate the build row's count and report the `--kern-only` run as the latest full build's cost."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "build", "rc": 0, "elapsed_s": 600.0},
            {"kind": "step", "run": "r2", "host": "h1", "name": "build", "rc": 0, "elapsed_s": 620.0},
            {"kind": "check", "host": "h1", "check": "build", "outcome": "green", "elapsed_s": 9.0},
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^build\s+h1\s+unrecorded\s+2\s+610\.0s\s+620\.0s\s+620\.0s", out, re.MULTILINE)
    assert re.search(r"^check:build\s+h1\s+unrecorded\s+1\s+9\.0s\s+9\.0s\s+9\.0s", out, re.MULTILINE)


def test_main_by_step_keeps_each_power_mode_apart(tmp_path, capsys):
    """Low Power Mode slows every step, so each mode gets rows of its own beside the host. A step takes its run line's mode and an interactive check carries its own. A null mode groups as unread, and lines that predate the field, with the steps of a pass that left no run line, group as unrecorded."""

    def step(run_id, elapsed):
        return {"kind": "step", "run": run_id, "host": "h1", "name": "build", "rc": 0, "elapsed_s": elapsed}

    def check(elapsed, **power):
        return {
            "kind": "check",
            "host": "h1",
            "check": "make-test",
            "outcome": "green",
            "elapsed_s": elapsed,
            **power,
        }

    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            step("r1", 100.0),
            {"kind": "run", "run": "r1", "host": "h1", "power_mode": 0},
            step("r2", 300.0),
            {"kind": "run", "run": "r2", "host": "h1", "power_mode": 1},
            step("r3", 120.0),
            {"kind": "run", "run": "r3", "host": "h1", "power_mode": 0},
            step("r4", 200.0),
            {"kind": "run", "run": "r4", "host": "h1"},
            step("r5", 210.0),
            step("r6", 150.0),
            {"kind": "run", "run": "r6", "host": "h1", "power_mode": None},
            check(90.0, power_mode=1),
            check(60.0, power_mode=0),
            check(70.0),
        ],
    )
    assert ct.main(["--journal", str(path), "--by-step"]) == 0
    rows = [
        re.split(r"\s{2,}", line)
        for line in capsys.readouterr().out.splitlines()
        if line.startswith(("build", "check:"))
    ]
    assert rows == [
        ["build", "h1", "low power", "1", "300.0s", "300.0s", "300.0s"],
        ["build", "h1", "unrecorded", "2", "205.0s", "210.0s", "210.0s"],
        ["build", "h1", "unread", "1", "150.0s", "150.0s", "150.0s"],
        ["build", "h1", "normal", "2", "110.0s", "120.0s", "120.0s"],
        ["check:make-test", "h1", "low power", "1", "90.0s", "90.0s", "90.0s"],
        ["check:make-test", "h1", "unrecorded", "1", "70.0s", "70.0s", "70.0s"],
        ["check:make-test", "h1", "normal", "1", "60.0s", "60.0s", "60.0s"],
    ]


@pytest.mark.parametrize("view", ["--by-step", "--critical-path"])
def test_the_aggregate_views_name_the_power_mode_the_machine_is_in_now(tmp_path, capsys, monkeypatch, view):
    """A finish time quoted from past timings reads the rows of the mode the machine is in now, so the views that keep the modes apart name it; the default view does not."""
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "step", "run": "r1", "host": "h1", "name": "build", "rc": 0, "elapsed_s": 1.0},
            {"kind": "run", "run": "r1", "host": "h1", "power_mode": 0},
        ],
    )
    monkeypatch.setattr(ct, "_power_mode_read", [1])
    assert ct.main(["--journal", str(path), view]) == 0
    assert "This machine's power mode now: low power." in capsys.readouterr().out
    monkeypatch.setattr(ct, "_power_mode_read", [None])
    assert ct.main(["--journal", str(path), view]) == 0
    assert "This machine's power mode now: unread." in capsys.readouterr().out
    assert ct.main(["--journal", str(path)]) == 0
    assert "power mode now" not in capsys.readouterr().out


def _outcome_journal(tmp_path):
    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            {"kind": "check", "host": "h1", "check": "make-test", "outcome": "green", "failed_ids": []},
            {
                "kind": "check",
                "host": "h1",
                "check": "make-test",
                "outcome": "red",
                "status": "FAILED (rc 1)",
                "failed_ids": ["test/test_a.py::test_x", "test/test_b.py::test_y"],
            },
            {
                "kind": "check",
                "run": "r1",
                "host": "h2",
                "check": "make-test",
                "outcome": "red",
                "failed_ids": ["test/test_b.py::test_y"],
            },
            {"kind": "check", "host": "h1", "check": "make-test", "outcome": "skipped"},
            {"kind": "check", "run": "r1", "host": "h2", "check": "conform", "outcome": "green"},
            {"kind": "step", "run": "r1", "host": "h2", "name": "gate:conform", "rc": 0, "elapsed_s": 60.0},
        ],
    )
    return path


def test_main_by_outcome_counts_every_invocation_across_hosts_and_parents(tmp_path, capsys):
    path = _outcome_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--by-outcome"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^check\s+runs\s+green\s+red\s+skipped$", out, re.MULTILINE)
    assert re.search(r"^conform\s+1\s+1\s+0\s+0$", out, re.MULTILINE)
    assert re.search(r"^make-test\s+4\s+1\s+2\s+1$", out, re.MULTILINE)
    assert out.index("conform") < out.index("make-test")


def test_main_by_outcome_ranks_the_failed_ids_under_their_check(tmp_path, capsys):
    path = _outcome_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--by-outcome"]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^\s+2\s+test/test_b\.py::test_y$", out, re.MULTILINE)
    assert re.search(r"^\s+1\s+test/test_a\.py::test_x$", out, re.MULTILINE)
    assert out.index("test/test_b.py::test_y") < out.index("test/test_a.py::test_x")


def test_main_by_outcome_reads_check_lines_only(tmp_path, capsys):
    path = _outcome_journal(tmp_path)
    assert ct.main(["--journal", str(path), "--by-outcome"]) == 0
    out = capsys.readouterr().out
    assert "gate:conform" not in out


def test_critical_path_names_the_step_that_ended_each_pass_and_groups_passes_by_policy_and_shape(
    tmp_path, capsys
):
    """The last step and its margin come from the step lines alone, leaving out an older journal's job-costs step, which ran once every lane had joined. The margin runs to the other lane's last step, so a queued gate is measured against the build lane rather than against gate:make-test before it, and a build-lane step against the gates rather than against the build step before it. Passes group by host, power mode, pool policy and pass shape, and a run whose plan block predates `make_test_workers` reads as unrecorded. These run lines carry no power mode, so every row's power column reads unrecorded too."""

    def stamp(seconds):
        return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def run(run_id, policy, wall, workers, spans):
        plan = (
            {"pool_policy": policy}
            if workers == "absent"
            else {"pool_policy": policy, "make_test_workers": workers}
        )
        steps = [
            {
                "kind": "step",
                "run": run_id,
                "host": "h1",
                "name": name,
                "elapsed_s": end - start,
                "finished_at": stamp(end),
            }
            for name, start, end in [*spans, ("job-costs", wall - 1, wall)]
        ]
        return [
            *steps,
            {
                "kind": "run",
                "run": run_id,
                "host": "h1",
                "started_at": stamp(0),
                "wall_s": wall,
                "plan": plan,
            },
        ]

    full = [("build", 0, 240), ("corpus-build", 240, 530)]
    entries = [
        *run("a", "overlap", 701, 9, [*full, ("gate:make-test", 0, 700)]),
        *run("b", "queue", 721, 2, [*full, ("gate:make-test", 0, 690), ("gate:engine-contracts", 690, 720)]),
        *run("c", "queue", 801, 4, [*full, ("gate:make-test", 0, 800)]),
        *run(
            "d",
            "queue",
            151,
            "absent",
            [("corpus-build", 0, 120), ("land", 120, 150), ("gate:js", 0, 40)],
        ),
    ]
    path = tmp_path / "j.ndjson"
    _write_journal(path, entries)
    runs, steps, _ = ct.load_journal(path)
    assert ct.critical_path(runs["a"], steps["a"]) == {
        "last": "gate:make-test",
        "last_end_s": 700.0,
        "runner_up": "corpus-build",
        "runner_up_end_s": 530.0,
        "margin_s": 170.0,
        "shape": ("build", "corpus-build", "gate:make-test"),
    }
    assert ct.main(["--journal", str(path), "--critical-path"]) == 0
    rows = [line.split() for line in capsys.readouterr().out.splitlines() if line.startswith("h1")]
    assert rows == [
        [
            "h1",
            "unrecorded",
            "overlap",
            "build+corpus-build+gate:make-test",
            "1",
            "170.0s",
            "701.0s",
            "9",
            "gate:make-test",
            "1",
        ],
        [
            "h1",
            "unrecorded",
            "queue",
            "build+corpus-build+gate:make-test",
            "2",
            "230.0s",
            "761.0s",
            "3",
            "gate:engine-contracts",
            "1,",
            "gate:make-test",
            "1",
        ],
        ["h1", "unrecorded", "queue", "corpus-build", "1", "110.0s", "151.0s", "unrecorded", "land", "1"],
    ]


def test_critical_path_ranks_overlapping_build_lane_steps_by_their_ends(tmp_path):
    """Two build-lane steps can overlap in a journal, so the build step can end after the step that started after it. Each lane is ranked by its steps' ends: on a pass that does not land, the corpus build ends the build lane, and on one that lands, the land does, whatever order the steps started in."""

    def stamp(seconds):
        return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def run(run_id, spans):
        return [
            *(
                {
                    "kind": "step",
                    "run": run_id,
                    "host": "h1",
                    "name": name,
                    "elapsed_s": end - start,
                    "finished_at": stamp(end),
                }
                for name, start, end in spans
            ),
            {
                "kind": "run",
                "run": run_id,
                "host": "h1",
                "started_at": stamp(0),
                "plan": {"pool_policy": "overlap"},
            },
        ]

    overlapping = [("corpus-build", 0, 300), ("assets-refresh", 270, 290), ("gate:engine-contracts", 0, 250)]
    path = tmp_path / "j.ndjson"
    _write_journal(path, [*run("staged", overlapping), *run("landed", [*overlapping, ("land", 300, 303)])])
    runs, steps, _ = ct.load_journal(path)
    staged = ct.critical_path(runs["staged"], steps["staged"])
    assert staged is not None
    assert (staged["last"], staged["last_end_s"], staged["runner_up"], staged["margin_s"]) == (
        "corpus-build",
        300.0,
        "gate:engine-contracts",
        50.0,
    )
    landed = ct.critical_path(runs["landed"], steps["landed"])
    assert landed is not None
    assert (landed["last"], landed["last_end_s"], landed["runner_up"], landed["margin_s"]) == (
        "land",
        303.0,
        "gate:engine-contracts",
        53.0,
    )


def test_critical_path_keeps_each_power_mode_apart(tmp_path, capsys):
    """Passes of one host, pool policy and shape group by power mode too, in a column beside the host, because a median wall over two modes measures neither. A run line that predates the field groups as unrecorded."""

    def stamp(seconds):
        return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def run(run_id, wall, **power):
        return [
            {
                "kind": "step",
                "run": run_id,
                "host": "h1",
                "name": "build",
                "elapsed_s": wall - 1,
                "finished_at": stamp(wall - 1),
            },
            {
                "kind": "step",
                "run": run_id,
                "host": "h1",
                "name": "gate:js",
                "elapsed_s": 10,
                "finished_at": stamp(10),
            },
            {
                "kind": "run",
                "run": run_id,
                "host": "h1",
                "started_at": stamp(0),
                "wall_s": wall,
                "plan": {"pool_policy": "queue"},
                **power,
            },
        ]

    path = tmp_path / "j.ndjson"
    _write_journal(
        path,
        [
            *run("a", 100, power_mode=0),
            *run("b", 300, power_mode=1),
            *run("c", 120, power_mode=0),
            *run("d", 200),
        ],
    )
    assert ct.main(["--journal", str(path), "--critical-path"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert re.match(r"host\s+power\s+policy\s+shape\s+runs", lines[lines.index("") + 1])
    rows = [re.split(r"\s{2,}", line) for line in lines if line.startswith("h1")]
    assert rows == [
        ["h1", "low power", "queue", "build", "1", "289.0s", "300.0s", "unrecorded", "build 1"],
        ["h1", "normal", "queue", "build", "2", "99.0s", "110.0s", "unrecorded", "build 2"],
        ["h1", "unrecorded", "queue", "build", "1", "189.0s", "200.0s", "unrecorded", "build 1"],
    ]


def test_parse_inner_timings_finds_every_label_when_two_branches_interleave():
    """run_build's table-only branch and its glyph chain print to one step log at the same time. Each producer writes whole lines in one write, so every label is found however the lines interleave."""
    text = "\n".join(
        [
            "[t] build_tables_total 247.9s rss_gb=16.13",
            "[phase] replay_strings",
            "[phase] glyph_minting",
            "[t] glyph_minting 0.0s",
            "[progress] 1/5 packed configurations",
            "[phase] glyph_chain",
            "[t] pack_windows[ss04] 7.1s",
            "[t] compile_font 10.3s",
            "[t] emitted_order[ss04] 8.6s rows=7623532 checked_per_member=182",
            "[t] readback 1.0s",
            "[t] replay_strings 26.1s rss_gb=16.13",
            "replay_strings: maximum length 4, every text",
            "[t] run_total 260.0s rss_gb=16.13",
            "[t] rule_witnesses 18.2s",
            "[t] run_manual_pin_gate 4.2s",
            "[t] emitted_order 17.1s",
            "[t] pack_windows_total 22.7s",
        ]
    )
    assert [item["label"] for item in ct.parse_inner_timings(text)] == [
        "build_tables_total",
        "glyph_minting",
        "pack_windows[ss04]",
        "compile_font",
        "emitted_order[ss04]",
        "readback",
        "replay_strings",
        "run_total",
        "rule_witnesses",
        "run_manual_pin_gate",
        "emitted_order",
        "pack_windows_total",
    ]


def test_each_reader_of_the_journal_leaves_out_lines_over_other_programs(monkeypatch, tmp_path, capsys):
    """The reporter and the write meter's ceiling: a run whose lines do not name the Blood program moves no figure any of them gives, and the reporter says what it leaves out."""
    journal = tmp_path / "timings.ndjson"
    host = "h"
    for run, seconds in (("other", 100.0), ("mine", 900.0)):
        for entry in (
            {"kind": "run", "run": run, "host": host, "elapsed_s": seconds},
            {
                "kind": "step",
                "run": run,
                "host": host,
                "name": "make-test",
                "elapsed_s": seconds,
                "peak_rss_bytes": int(seconds),
            },
            {
                "kind": "check",
                "run": None,
                "host": host,
                "check": "make-test",
                "outcome": "green",
                "elapsed_s": seconds,
            },
            {
                "kind": "step",
                "run": run,
                "host": host,
                "name": "build",
                "elapsed_s": 0.0,
                "inner": [{"label": "readback", "settle_format2": int(seconds)}],
            },
        ):
            if run == "mine":
                assert ct._append_entry(journal, entry) is None
            else:
                with journal.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
    for view in ("--by-step", "--by-outcome", "--runs=8"):
        assert ct.main(["--journal", str(journal), view]) == 0
        out = capsys.readouterr().out
        assert "1 runs recorded\n2 runs and checks whose lines do not name the blood programs" in out
        if view != "--by-outcome":
            assert "900.0s" in out and "100.0s" not in out
    readings = ct.readback_readings(journal)
    assert [reading["settle_format2"] for reading in readings] == [900]

    def unread(_device):
        raise OSError("no meter here")

    seen: list[str] = []
    monkeypatch.setattr(
        ct, "previous_pass_alphabet", lambda _host, runs: seen.extend(run["run"] for run in runs)
    )
    ct.CycleTimings(journal, meter=unread).finish({})
    assert seen == ["mine"]
