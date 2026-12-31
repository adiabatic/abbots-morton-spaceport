"""Tests for the engine suite's self-skipping wrapper (`engine/tools/engine_gate.py`): it skips on a matching green record, only a green run whose closure did not change writes a record, a red run deletes the record it contradicts, every run, a skip included, writes one check line to the timings journal under the lane's pool name, and on Darwin the suite runs on a RAM disk, here a stand-in's (`engine/test_blood_scratch.py`), which a stop ejects only once the suite has ended."""

import json
import os
import signal
import sys
import time

import pytest

from engine.test_blood_scratch import _Mac
from engine.tools import artifact_cycle as ac
from engine.tools import blood_scratch, contracts_closure, cycle_paths, green_record
from engine.tools import cycle_timings as ct
from engine.tools import engine_gate as rg
from engine.tools import write_meter

HARD_STDOUT = "FAILED engine/test_settle.py::test_x"


def _checks():
    """The check lines this test wrote. `ct.JOURNAL` is read at call time because engine/conftest.py's autouse fixture redirects it under tmp_path."""
    return ct.load_checks(ct.JOURNAL)


@pytest.fixture
def green_store(tmp_path, monkeypatch):
    """The lane's green record under tmp_path. `contracts_green` reads the `cycle_paths` constant at call time, so this redirect reaches both the wrapper and the artifact cycle."""
    store = tmp_path / "engine-contracts-green.json"
    monkeypatch.setattr(cycle_paths, "ENGINE_CONTRACTS_GREEN", store)
    return store


def _fingerprints(monkeypatch, values):
    """Stub the lane closure with one key per call. A green run reads it twice, before and after the suite. The stub returns the key with a one-label digest map, so the selection finds no recorded per-test closures and runs the whole suite."""
    calls = iter(values)

    def closure(root):
        key = next(calls)
        return key, (None if key is None else {"key": key})

    monkeypatch.setattr(contracts_closure, "contracts_closure", closure)


def _suite_stub(monkeypatch, outcome):
    """Stub `_run_suite`, recording (argv, env) per spawn. `outcome` is the (returncode, stdout) the spawn returns, or None for a run that must not spawn."""
    spawned = []

    def fake_run(argv, env):
        spawned.append((list(argv), dict(env)))
        assert outcome is not None, "the suite was spawned by a run that should have skipped"
        return outcome

    monkeypatch.setattr(rg, "_run_suite", fake_run)
    return spawned


def test_the_suite_uses_the_contracts_check_name():
    assert rg.CHECK == "engine-contracts"


def test_the_lane_skips_without_spawning_when_its_record_matches(green_store, monkeypatch, capsys):
    green_record.record_green(green_store, "fp-contracts")
    _fingerprints(monkeypatch, ["fp-contracts"])
    spawned = _suite_stub(monkeypatch, None)
    assert rg.main([]) == 0
    assert spawned == []
    assert "contracts lane SKIPPED" in capsys.readouterr().out


def test_force_runs_the_lane_despite_a_matching_record(green_store, monkeypatch):
    green_record.record_green(green_store, "fp-contracts")
    _fingerprints(monkeypatch, ["fp-contracts"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main(["--force"]) == 0
    assert [argv for argv, _ in spawned] == [ac.contracts_argv()]


def test_a_clean_run_records_a_green(green_store, monkeypatch):
    _fingerprints(monkeypatch, ["c-1"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert len(spawned) == 1
    record = green_record.read_green_record(green_store)
    assert record is not None
    assert record["fingerprint"] == "c-1"


def test_a_hard_failure_records_nothing_and_names_the_test(green_store, monkeypatch, capsys):
    _fingerprints(monkeypatch, ["c-1"])
    _suite_stub(monkeypatch, (3, HARD_STDOUT))
    assert rg.main([]) == 3
    assert green_record.read_green_record(green_store) is None
    assert "hard engine-suite failure (contracts): engine/test_settle.py::test_x" in capsys.readouterr().out


def test_a_forced_hard_failure_deletes_the_contradicted_record(green_store, monkeypatch):
    green_record.record_green(green_store, "c-1")
    _fingerprints(monkeypatch, ["c-1"])
    _suite_stub(monkeypatch, (1, HARD_STDOUT))
    assert rg.main(["--force"]) == 1
    assert green_record.read_green_record(green_store) is None


def test_a_hard_failure_keeps_a_record_for_a_different_closure(green_store, monkeypatch):
    green_record.record_green(green_store, "c-1")
    _fingerprints(monkeypatch, ["c-2"])
    _suite_stub(monkeypatch, (1, HARD_STDOUT))
    assert rg.main([]) == 1
    record = green_record.read_green_record(green_store)
    assert record is not None
    assert record["fingerprint"] == "c-1"


def test_nonzero_exit_with_no_parsed_lines_is_red(green_store, monkeypatch):
    _fingerprints(monkeypatch, ["c-1"])
    _suite_stub(monkeypatch, (2, ""))
    assert rg.main([]) == 2
    assert green_record.read_green_record(green_store) is None


def test_a_green_run_whose_closure_drifted_records_nothing(green_store, monkeypatch, capsys):
    _fingerprints(monkeypatch, ["c-1", "c-2"])
    _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert green_record.read_green_record(green_store) is None
    assert "changed while the suite ran" in capsys.readouterr().out


def test_the_lane_runs_unconditionally_without_git(green_store, monkeypatch):
    _fingerprints(monkeypatch, [None])
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert len(spawned) == 1
    assert green_record.read_green_record(green_store) is None


def test_a_stale_record_format_never_matches(green_store, monkeypatch):
    green_store.write_text(json.dumps({"fingerprint": 42}))
    _fingerprints(monkeypatch, ["c-1"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert len(spawned) == 1
    record = green_record.read_green_record(green_store)
    assert record is not None
    assert record["fingerprint"] == "c-1"


def test_the_lane_ignores_options_left_in_the_environment(green_store, monkeypatch):
    """A `PYTEST_ADDOPTS="-k …"` exported for a hand run would have the wrapper run a few tests and record a green for the whole lane."""
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k one_test")
    _fingerprints(monkeypatch, ["c-1"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert not spawned[0][1]["PYTEST_ADDOPTS"]


def test_pyright_is_passed_to_the_spawned_lane(green_store, monkeypatch):
    monkeypatch.setenv(rg.PYRIGHT_ENV, "1")
    _fingerprints(monkeypatch, ["c-1"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert spawned[0][1].get(rg.PYRIGHT_ENV) == "1"


def test_a_green_run_files_its_result_under_the_lanes_check_name(green_store, monkeypatch):
    """One check line under the lane's pool name, with the spawned argv and the elapsed seconds. It has no `run` key, because only `make test-engine` runs this wrapper and no artifact cycle is its parent."""
    _fingerprints(monkeypatch, ["c-1"] * 2)
    _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    (check,) = _checks()
    assert check["check"] == "engine-contracts"
    assert check["outcome"] == "green"
    assert check["status"] == "green"
    assert check["failed_ids"] == []
    assert check["argv"] == ac.contracts_argv()
    assert isinstance(check["elapsed_s"], int | float)
    assert "run" not in check


def test_a_run_files_what_the_suite_wrote_by_a_tally_around_the_spawn(green_store, monkeypatch):
    """The tally begins before the spawn and is read after the reap; a skip spawns nothing and carries no figure."""
    events = []

    class Tally:
        def __init__(self):
            events.append("tally")

        def figure(self):
            events.append("figure")
            return write_meter.WriteFigure("shared", 9_000, 400, 1)

    monkeypatch.setattr(rg.write_meter, "Tally", Tally)
    _fingerprints(monkeypatch, ["c-1"] * 2)
    monkeypatch.setattr(rg, "_run_suite", lambda argv, env: events.append("suite") or (0, ""))
    assert rg.main([]) == 0
    assert events == ["tally", "suite", "figure"]
    (check,) = _checks()
    assert {key: value for key, value in check.items() if key.startswith("written")} == {
        "written_bytes": 9_000,
        "written_basis": "shared",
        "written_outsiders_bytes": 400,
        "written_outsiders_unread": 1,
    }


def test_a_skipped_lane_files_a_skipped_check_with_no_timing(green_store, monkeypatch):
    """A skip is written to the journal so it is counted, but with no argv and no seconds. Nothing ran, and a zero would appear in the timing rows as a suite that finished instantly."""
    green_record.record_green(green_store, "fp-contracts")
    _fingerprints(monkeypatch, ["fp-contracts"])
    _suite_stub(monkeypatch, None)
    assert rg.main([]) == 0
    (check,) = _checks()
    assert check["check"] == "engine-contracts"
    assert check["outcome"] == "skipped"
    assert "argv" not in check
    assert "elapsed_s" not in check
    assert "written_bytes" not in check


def test_a_hard_failure_files_the_ids_it_failed_on(green_store, monkeypatch):
    """A red run records the ids of the tests that failed."""
    _fingerprints(monkeypatch, ["c-1"])
    _suite_stub(monkeypatch, (3, HARD_STDOUT))
    assert rg.main([]) == 3
    (check,) = _checks()
    assert check["check"] == "engine-contracts"
    assert check["outcome"] == "red"
    assert check["failed_ids"] == ["engine/test_settle.py::test_x"]
    assert check["argv"] == ac.contracts_argv()


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """The stand-ins for `hdiutil` and `diskutil` of `engine/test_blood_scratch.py`, as on Darwin, with the engine suite's RAM disk switched on and a red run's folders kept under `tmp_path`."""
    volumes = tmp_path / "Volumes"
    volumes.mkdir()
    stand_in = _Mac(volumes)
    monkeypatch.setattr(blood_scratch, "DARWIN", True)
    monkeypatch.setattr(blood_scratch, "VOLUMES", volumes)
    monkeypatch.setattr(blood_scratch, "ATTACH_LOCK", tmp_path / "Caches" / "attach.lock")
    monkeypatch.setattr(blood_scratch, "_command", stand_in)
    monkeypatch.setattr(cycle_paths, "ENGINE_RAM_DISK_ENABLED", True)
    monkeypatch.setattr(rg, "KEPT_PYTEST", tmp_path / "tmp" / "test-engine-pytest")
    return stand_in


def _on_the_disk(monkeypatch, outcome):
    """Stub `_run_suite` with a suite that leaves a pytest directory in the `TMPDIR` it is given, recording that `TMPDIR` and whether it was to settle."""
    seen = []

    def fake_run(argv, env, settle=False):
        seen.append((env["TMPDIR"], settle))
        os.makedirs(os.path.join(env["TMPDIR"], "pytest-of-me", "pytest-0", "test_a0"))
        return outcome

    monkeypatch.setattr(rg, "_run_suite", fake_run)
    return seen


def test_on_darwin_the_suite_runs_on_its_ram_disk_which_ejects_after(green_store, monkeypatch, mac, capsys):
    monkeypatch.setenv("TMPDIR", "/var/folders/xy/T/")
    _fingerprints(monkeypatch, ["c-1"] * 2)
    seen = _on_the_disk(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    mount = mac.volumes / f"{blood_scratch.ENGINE_SUITE.prefix}{os.getpid()}"
    assert seen == [(f"{mount}/", True)] and mac.sizes == [4 << 30]
    assert mac.attached == {} and os.environ["TMPDIR"] == "/var/folders/xy/T/"
    assert not rg.KEPT_PYTEST.exists()
    assert f"make test-engine: the scratch goes to the RAM disk {mount}" in capsys.readouterr().out


def test_a_red_run_on_the_ram_disk_keeps_its_folders(green_store, monkeypatch, mac, capsys):
    _fingerprints(monkeypatch, ["c-1"])
    _on_the_disk(monkeypatch, (1, HARD_STDOUT))
    assert rg.main([]) == 1
    assert (rg.KEPT_PYTEST / "pytest-of-me" / "pytest-0" / "test_a0").is_dir() and mac.attached == {}
    assert f"make test-engine: pytest's directories are kept in {rg.KEPT_PYTEST}" in capsys.readouterr().out


def test_the_switch_leaves_the_suite_off_the_disk(green_store, monkeypatch, mac):
    """The engine suite switches the disk off, so a test that drives the wrapper on a Mac attaches no real one."""
    monkeypatch.setattr(cycle_paths, "ENGINE_RAM_DISK_ENABLED", False)
    monkeypatch.setenv("TMPDIR", "/var/folders/xy/T/")
    _fingerprints(monkeypatch, ["c-1"] * 2)
    spawned = _suite_stub(monkeypatch, (0, ""))
    assert rg.main([]) == 0
    assert spawned[0][1]["TMPDIR"] == "/var/folders/xy/T/" and mac.calls == []


def _suite_that(monkeypatch, body: str, stop: BaseException):
    """Run `body` as the suite with `settle`, raising `stop` in the wrapper as the suite's first line arrives, and return the suite's process, its output and how long the run took."""
    procs = []
    popen = rg.subprocess.Popen

    def recorded(*args, **kwargs):
        procs.append(popen(*args, **kwargs))
        return procs[-1]

    echo = rg._echo

    def stopping(lines, line):
        echo(lines, line)
        if len(lines) == 1:
            raise stop

    monkeypatch.setattr(rg.subprocess, "Popen", recorded)
    monkeypatch.setattr(rg, "_echo", stopping)
    monkeypatch.setattr(rg, "SETTLE_SECONDS", 0.5)
    started = time.monotonic()
    with pytest.raises(type(stop)):
        rg._run_suite([sys.executable, "-c", body], dict(os.environ), True)
    return procs[0], time.monotonic() - started


def test_a_sigterm_on_the_disk_is_passed_on_and_waited_for(monkeypatch):
    proc, took = _suite_that(
        monkeypatch, "import time\nprint('ready', flush=True)\ntime.sleep(30)", blood_scratch.Terminated()
    )
    assert proc.returncode == -signal.SIGTERM and took < 0.5


def test_a_ctrl_c_on_the_disk_waits_for_the_suite_then_stops_it_and_echoes_what_it_says(monkeypatch, capsys):
    """A Ctrl-C reaches the suite from the terminal, so the wrapper sends it nothing at first; a suite that does not end is sent SIGTERM, and one that ignores that SIGKILL. What the suite prints meanwhile is echoed."""
    body = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ready', flush=True)\ntime.sleep(0.1)\nprint('interrupted', flush=True)\ntime.sleep(30)"
    proc, took = _suite_that(monkeypatch, body, KeyboardInterrupt())
    assert proc.returncode == -signal.SIGKILL and 1.0 <= took < 5
    assert capsys.readouterr().out.splitlines() == ["ready", "interrupted"]


def test_a_sigterm_on_the_ram_disk_ends_the_wrapper_by_the_signal(monkeypatch):
    def stopped(force):
        raise blood_scratch.Terminated

    signaled = []
    monkeypatch.setattr(rg, "_run_contracts", stopped)
    monkeypatch.setattr(
        rg.signal, "signal", lambda number, handler: signaled.append(("handler", number, handler))
    )
    monkeypatch.setattr(rg.os, "kill", lambda pid, number: signaled.append(("kill", number, pid)))
    with pytest.raises(SystemExit) as ended:
        rg.main([])
    assert ended.value.code == 128 + signal.SIGTERM
    assert signaled == [("handler", signal.SIGTERM, signal.SIG_DFL), ("kill", signal.SIGTERM, os.getpid())]
