"""Tests for the gate of the Blood packages (`engine/tools/blood_check.py`): what it makes of a lint's answer, that a failed step stops it, the order of its steps, the pytest step over the modules that run the programs, and that the workflow that runs it installs the compiler the lock pins. The commands are stand-ins, so none of it needs `blood`."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from engine.tools import blood_build, blood_check, goldens, write_meter
from engine.tools import cycle_timings as ct

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "blood.yml"


def answer(*findings: tuple[str, str]) -> str:
    return json.dumps(
        {
            "findings": [
                {"severity": severity, "rule": rule, "def_name": "kernel.walk", "message": "a finding"}
                for severity, rule in findings
            ]
        }
    )


def test_a_lint_counts_the_warnings_by_rule_and_fails_on_what_is_worse():
    summary, failing = blood_check.lint_summary(
        answer(("warning", "a_rule"), ("warning", "b_rule"), ("warning", "b_rule"), ("advice", "c_rule"))
    )
    assert summary == "lint: 0 errors, 3 warnings (2 b_rule, 1 a_rule), 1 advices"
    assert failing == []
    summary, failing = blood_check.lint_summary(answer(("error", "d_rule"), ("warning", "a_rule")))
    assert summary == "lint: 1 errors, 1 warnings (1 a_rule), 0 advices"
    assert failing == ["error: d_rule in kernel.walk: a finding"]
    assert blood_check.lint_summary(answer()) == ("lint: 0 errors, 0 warnings, 0 advices", [])


@pytest.mark.parametrize("said", ["", "error: no package", "[]", '{"findings": [{"rule": "a_rule"}]}'])
def test_an_answer_that_is_no_lints_fails(said):
    with pytest.raises(blood_check.CheckError, match="did not answer with its findings"):
        blood_check.lint_summary(said)


def test_a_lint_error_or_a_failed_step_stops_the_gate(monkeypatch, capsys):
    said = [answer(("warning", "a_rule")), answer(("error", "d_rule"))]
    monkeypatch.setattr(
        blood_check,
        "_run",
        lambda command, *arguments, capture=False: subprocess.CompletedProcess(
            arguments, int(command == "fails"), said.pop(0) if capture else None
        ),
    )
    blood_check._lint("blood")
    with pytest.raises(blood_check.CheckError, match="found errors"):
        blood_check._lint("blood")
    assert "error: d_rule in kernel.walk: a finding" in capsys.readouterr().out
    blood_check._step("blood", "check")
    with pytest.raises(blood_check.CheckError, match="blood check ended with status 1"):
        blood_check._step("fails", "check")


def test_no_step_runs_with_the_goldens_variable(monkeypatch):
    environments = []
    monkeypatch.setenv(goldens.VARIABLE, "/a/folder")
    monkeypatch.setattr(
        blood_check.subprocess,
        "run",
        lambda command, *, env, **_: environments.append(env) or subprocess.CompletedProcess(command, 0),
    )
    blood_check._step("blood", "test")
    assert [goldens.VARIABLE in environment for environment in environments] == [False]


@pytest.mark.parametrize(
    ("platform", "preset", "given"),
    [("darwin", None, "1"), ("darwin", "0", "1"), ("linux", None, None), ("linux", "1", "1")],
)
def test_on_darwin_blood_runs_every_test_whatever_the_environment_says(monkeypatch, platform, preset, given):
    environments = []
    monkeypatch.setattr(blood_check.sys, "platform", platform)
    monkeypatch.delenv(blood_check.NO_VERDICT_CACHE, raising=False)
    if preset is not None:
        monkeypatch.setenv(blood_check.NO_VERDICT_CACHE, preset)
    monkeypatch.setattr(
        blood_check.subprocess,
        "run",
        lambda command, *, env, **_: environments.append(env) or subprocess.CompletedProcess(command, 0),
    )
    blood_check._step("blood", "test", "--all-reaching")
    assert [environment.get("BLOOD_NO_VERDICT_CACHE") for environment in environments] == [given]


def test_the_workflow_installs_the_compiler_the_lock_pins():
    """A move to another Blood release changes the lock, the workflow's version and the two archive hashes beside it together; the hashes are checked only where the workflow downloads the archives."""
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["gate"]
    assert gate["env"]["BLOOD_VERSION"] == blood_build.pinned_version(REPO_ROOT)


def _stand_in_steps(monkeypatch, steps: list[str]) -> None:
    monkeypatch.setattr(blood_check.blood_build, "find_compiler", lambda root: "blood")
    monkeypatch.setattr(blood_check.blood_build, "store_lock", lambda root: contextlib.nullcontext())
    monkeypatch.setattr(
        blood_check.blood_harfbuzz, "ensure_package_source", lambda root: steps.append("harfbuzz")
    )
    monkeypatch.setattr(blood_check, "_step", lambda command, *arguments: steps.append(" ".join(arguments)))
    monkeypatch.setattr(blood_check, "_lint", lambda command: steps.append("lint"))
    for module, name in (
        (blood_check.spec_exec, "ams-spec"),
        (blood_check.table_build_exec, "ams-kernel and ams-build"),
        (blood_check.sweep_binary, "ams-sweep"),
    ):
        monkeypatch.setattr(module, "ensure_built", lambda name=name: steps.append(f"build {name}"))
    monkeypatch.setattr(blood_check, "_pytest", lambda: steps.append("pytest"))

    @contextlib.contextmanager
    def ram_disk(kind, say):
        assert kind == blood_check.blood_scratch.BLOOD_CHECK
        steps.append("ram disk")
        try:
            yield None
        finally:
            steps.append("ejected")

    monkeypatch.setattr(blood_check.blood_scratch, "ram_disk", ram_disk)
    monkeypatch.setattr(
        blood_check.blood_scratch, "clear_stale", lambda directory: steps.append(f"clear {directory}") and 0
    )


def test_the_gate_builds_the_programs_in_place_and_then_runs_the_pytest_modules(monkeypatch, tmp_path):
    """The clearing of what killed Blood runs left in `$TMPDIR` comes first, and then, inside the RAM disk's context, the steps run in this order, each after the one before it passes; the programs are built in `engine/blood-target` by the modules that start them, where the pytest step finds them."""
    steps: list[str] = []
    _stand_in_steps(monkeypatch, steps)
    monkeypatch.setattr(blood_check.tempfile, "gettempdir", lambda: str(tmp_path))
    blood_check.check()
    assert steps == [
        f"clear {tmp_path}",
        "ram disk",
        "harfbuzz",
        "pkg fetch",
        "check",
        "lint",
        "test --all-reaching",
        "build ams-spec",
        "build ams-kernel and ams-build",
        "build ams-sweep",
        "pytest",
        "ejected",
    ]


@pytest.mark.parametrize("on_a_disk", [False, True])
def test_a_failed_pytest_step_keeps_its_folders_off_the_ram_disk(monkeypatch, capsys, tmp_path, on_a_disk):
    """The RAM disk's folders are copied out before the disk goes, so a failed pytest step's can be looked at; without a disk they are where pytest left them."""
    steps: list[str] = []
    _stand_in_steps(monkeypatch, steps)
    disk = blood_check.blood_scratch.RamDisk("/dev/disk20", tmp_path / "volume")

    @contextlib.contextmanager
    def ram_disk(kind, say):
        yield disk if on_a_disk else None
        steps.append("ejected")

    def fails():
        raise blood_check.CheckError("pytest ended with status 1")

    monkeypatch.setattr(blood_check.blood_scratch, "ram_disk", ram_disk)
    monkeypatch.setattr(blood_check, "_pytest", fails)
    monkeypatch.setattr(
        blood_check.blood_scratch,
        "keep_pytest",
        lambda kept, into, say: steps.append(f"keep {kept.device} in {into.name}") or into,
    )
    with pytest.raises(blood_check.CheckError, match="pytest ended with status 1"):
        blood_check.check()
    assert steps[-1:] == (["keep /dev/disk20 in blood-check-pytest"] if on_a_disk else ["build ams-sweep"])
    assert ("pytest's directories are kept in" in capsys.readouterr().out) == on_a_disk


def test_a_sigterm_on_the_ram_disk_ends_the_gate_by_the_signal_and_records_nothing(monkeypatch):
    def check():
        raise blood_check.blood_scratch.Terminated

    signaled: list[tuple[str, int, object]] = []
    monkeypatch.setattr(blood_check, "check", check)
    monkeypatch.setattr(
        blood_check.signal, "signal", lambda number, handler: signaled.append(("handler", number, handler))
    )
    monkeypatch.setattr(blood_check.os, "kill", lambda pid, number: signaled.append(("kill", number, pid)))
    monkeypatch.setattr(blood_check, "_record", lambda *_: pytest.fail("the run was recorded"))
    with pytest.raises(SystemExit) as ended:
        blood_check.main()
    assert ended.value.code == 128 + blood_check.signal.SIGTERM
    assert signaled == [
        ("handler", blood_check.signal.SIGTERM, blood_check.signal.SIG_DFL),
        ("kill", blood_check.signal.SIGTERM, blood_check.os.getpid()),
    ]


class _Tally:
    def figure(self) -> write_meter.WriteFigure:
        return write_meter.WriteFigure("reaped", 7 << 20)


@pytest.mark.parametrize("failure", [None, "blood check ended with status 1"])
def test_a_run_records_a_check_line_of_its_own(monkeypatch, failure):
    """A green run and a failed one each record one `blood-check` line with its seconds, its peak RSS and what it wrote; a failed one names its failure. `ct.JOURNAL` is read at call time because engine/conftest.py's autouse fixture redirects it under tmp_path."""

    def check():
        if failure is not None:
            raise blood_check.CheckError(failure)

    monkeypatch.setattr(blood_check, "check", check)
    monkeypatch.setattr(blood_check.write_meter, "Tally", _Tally)
    if failure is None:
        assert blood_check.main() == 0
    else:
        with pytest.raises(SystemExit, match=failure):
            blood_check.main()
    (line,) = ct.load_checks(ct.JOURNAL)
    assert (line["check"], line["outcome"], line["status"], line["failed_ids"]) == (
        "blood-check",
        "green" if failure is None else "red",
        "green" if failure is None else "FAILED",
        [],
    )
    assert line["failures"] == ([] if failure is None else [f"blood-check: {failure}"])
    assert isinstance(line["elapsed_s"], int | float) and line["peak_rss_bytes"] > 0
    assert (line["written_bytes"], line["written_basis"]) == (7 << 20, "reaped")


def test_a_program_that_does_not_build_stops_the_gate_before_pytest(monkeypatch):
    def fails():
        raise blood_check.kernel_exec.KernelBuildError("the kernel binary did not build")

    steps: list[str] = []
    _stand_in_steps(monkeypatch, steps)
    monkeypatch.setattr(blood_check.table_build_exec, "ensure_built", fails)
    with pytest.raises(
        blood_check.CheckError, match="a program did not build: the kernel binary did not build"
    ):
        blood_check.check()
    assert steps[-2:] == ["build ams-spec", "ejected"]


def test_the_pytest_step_runs_the_modules_the_globs_match_in_the_compile_s_workers(monkeypatch, tmp_path):
    (tmp_path / "engine").mkdir()
    monkeypatch.setattr(blood_check, "ROOT", tmp_path)
    assert blood_check.pytest_files() == ([], list(blood_check.PYTEST_MODULES))
    (tmp_path / "engine" / "test_compile_readings.py").write_text("")
    assert blood_check.pytest_files() == (
        ["engine/test_compile_readings.py"],
        ["engine/test_program_runs_*.py"],
    )
    for name in ("test_program_runs_b.py", "test_program_runs_a.py", "test_other.py"):
        (tmp_path / "engine" / name).write_text("")
    files, unmatched = blood_check.pytest_files()
    assert (files, unmatched) == (
        ["engine/test_compile_readings.py", "engine/test_program_runs_a.py", "engine/test_program_runs_b.py"],
        [],
    )
    assert blood_check.pytest_command(files, {}) == [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-n",
        str(blood_build.BUILD_WORKERS),
        *files,
    ]
    assert blood_check.pytest_command(files, {"BLOOD_JOBS": "5"})[5] == "5"
    assert blood_check.pytest_command(files, {"BLOOD_JOBS": "many"})[5] == str(blood_build.BUILD_WORKERS)


def test_the_live_globs_match_the_compile_readings():
    """`engine/test_compile_readings.py` runs in the step whether or not a module of `engine/test_program_runs_*.py` exists yet."""
    files, _ = blood_check.pytest_files()
    assert "engine/test_compile_readings.py" in files
    assert all(
        file == "engine/test_compile_readings.py" or file.startswith("engine/test_program_runs_")
        for file in files
    )


def test_the_pytest_step_fails_with_pytest_passes_with_no_module_and_drops_the_goldens_variable(
    monkeypatch, capsys
):
    ran: list[tuple[list[str], Path, dict[str, str]]] = []
    monkeypatch.setenv(goldens.VARIABLE, "/a/folder")
    monkeypatch.setattr(blood_check, "pytest_files", lambda: ([], list(blood_check.PYTEST_MODULES)))
    monkeypatch.setattr(
        blood_check.subprocess,
        "run",
        lambda command, *, cwd, env: ran.append((command, cwd, env))
        or subprocess.CompletedProcess(command, 1),
    )
    blood_check._pytest()
    assert ran == []
    assert capsys.readouterr().out.splitlines() == [
        *(f"pytest: no file matches {glob}" for glob in blood_check.PYTEST_MODULES),
        "pytest: nothing to run",
    ]
    monkeypatch.setattr(blood_check, "pytest_files", lambda: (["engine/test_compile_readings.py"], []))
    with pytest.raises(blood_check.CheckError, match="pytest ended with status 1"):
        blood_check._pytest()
    ((command, cwd, env),) = ran
    assert command[-1] == "engine/test_compile_readings.py" and cwd == blood_check.ROOT
    assert goldens.VARIABLE not in env
