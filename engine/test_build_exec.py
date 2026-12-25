"""The explain and probe command lines (`engine/pipeline/explain.py`, `engine/tools/probe.py`) over `ams-build` (`engine/build-blood`), through `build_exec.run_command_line`: what crosses the boundary between them. The arguments reach the binary as given, after the spec's dump and the mode flags this process's settings ask for; the binary's exit status, stdout and stderr come back unchanged, but for a usage mistake, which names the command line's own usage, and a binary killed by a signal; a help flag prints the command line's usage without loading or running anything; and the dump is gone once the run ends. The reports and messages are the binary's, which its own tests pin (`engine/build-blood/explain_tests.blood` and `engine/build-blood/probe_tests.blood`).

`test_every_short_text_of_the_live_alphabet_explains_and_probes` runs the binary over the live rune files: every text of one and two symbols explains under every acceptance configuration and probes, one report or block a text. It checks no text's output, which every rune edit would move.
"""

from __future__ import annotations

import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from engine.pipeline import build_exec, conform, fixtures, kernel_exec, kernel_io, labels, spec_load
from engine.pipeline import explain as explain_module
from engine.tools import probe

REPO_ROOT = Path(__file__).resolve().parents[1]
MODE_VARIABLES = ("AMS_SIMULATED_PROSPECT", "AMS_FOLLOWER_PREFER_SLOTS")


@pytest.fixture(scope="module", autouse=True)
def _built():
    build_exec.ensure_built()


@pytest.fixture
def mini_runs(monkeypatch):
    """Both command lines over the mini fixture (`fixtures.mini_spec`) in the default modes, with every binary run's arguments recorded in the returned list."""
    dump = kernel_io.spec_bytes(fixtures.mini_spec())
    monkeypatch.setattr(explain_module, "_spec_dump", lambda: dump)
    monkeypatch.setattr(probe, "_spec_dump", lambda: dump)
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", True)
    monkeypatch.setattr(kernel_exec, "FOLLOWER_PREFER_SLOTS_DEFAULT", True)
    calls: list[list[str]] = []
    invoke = build_exec.invoke

    def recording(arguments, **rest):
        calls.append(list(arguments))
        return invoke(arguments, **rest)

    monkeypatch.setattr(build_exec, "invoke", recording)
    return calls


def _ends(main, argv, capsys) -> tuple[int, str, str]:
    """Run a command line's `main` and return its exit status, stdout and stderr."""
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    captured = capsys.readouterr()
    code = stopped.value.code
    assert isinstance(code, int), code
    return code, captured.out, captured.err


def _direct(arguments: list[str], tmp_path: Path) -> subprocess.CompletedProcess[bytes]:
    """The binary run over a dump of the mini fixture this test writes itself."""
    dump = tmp_path / "direct.json"
    kernel_io.write_spec(fixtures.mini_spec(), dump)
    return build_exec.invoke([arguments[0], str(dump), *arguments[1:]])


def test_a_command_line_passes_its_arguments_and_the_binarys_streams_through(mini_runs, capsys, tmp_path):
    """Each command line hands the binary its arguments after the dump, and writes what the binary writes and exits as it exits: a report, a probe block and a refused code point. The dump is gone once the run ends."""
    for main, argv in (
        (explain_module.main, ["qsMay:qsTea", "--features", "ss03"]),
        (explain_module.main, ["E600"]),
        (probe.main, ["e665:e670"]),
        (probe.main, ["e665:e670", "--features", "ss03"]),
    ):
        status, out, err = _ends(main, argv, capsys)
        command = "explain" if main is explain_module.main else "probe"
        subcommand, dump, *passed = mini_runs[-1]
        assert (subcommand, passed) == (command, argv)
        assert not Path(dump).exists()
        direct = _direct([command, *argv], tmp_path)
        assert (status, out, err) == (direct.returncode, direct.stdout.decode(), direct.stderr.decode())
    assert _ends(explain_module.main, ["E600"], capsys) == (
        1,
        "",
        "ams-build: U+E600 is not in the registry\n",
    )


def test_a_usage_mistake_names_the_command_lines_own_usage(mini_runs, capsys):
    """A usage mistake exits 2 with the binary's line naming it, where the binary gave one, and then the command line's own usage line, not the binary's usage."""
    assert _ends(explain_module.main, ["E650", "--bogus"], capsys) == (
        2,
        "",
        f"ams-build: unknown flag --bogus\n{explain_module.USAGE}\n",
    )
    assert _ends(explain_module.main, [], capsys) == (2, "", f"{explain_module.USAGE}\n")
    assert _ends(probe.main, ["qsMay"], capsys) == (
        2,
        "",
        f"ams-build: not a codepoint window: QSMAY\n{probe.USAGE}\n",
    )


@pytest.mark.parametrize("help_flag", ["-h", "--help"])
def test_a_help_flag_prints_the_usage_without_loading_or_running_anything(monkeypatch, capsys, help_flag):
    """`-h` or `--help` anywhere among the arguments prints the command line's usage and what its arguments are on stdout and exits 0, before the spec loads or the binary runs."""

    def refuse(*_args, **_rest):
        raise AssertionError("a help flag loads and runs nothing")

    monkeypatch.setattr(explain_module, "_spec_dump", refuse)
    monkeypatch.setattr(probe, "_spec_dump", refuse)
    monkeypatch.setattr(build_exec, "invoke", refuse)
    monkeypatch.setattr(build_exec, "ensure_built", refuse)
    assert _ends(explain_module.main, ["E650", help_flag, "--bogus"], capsys) == (
        0,
        f"{explain_module.USAGE}\n{explain_module.HELP}",
        "",
    )
    assert _ends(probe.main, [help_flag], capsys) == (0, f"{probe.USAGE}\n{probe.HELP}", "")


def test_a_binary_killed_by_a_signal_ends_the_command_line_with_the_shells_status(
    mini_runs, monkeypatch, capsys
):
    """A binary that a signal ended writes no stdout through the command line, which names the signal and exits 128 plus its number."""

    def killed(arguments, **_rest):
        return subprocess.CompletedProcess(arguments, -9, b"sequence E6", b"")

    monkeypatch.setattr(build_exec, "invoke", killed)
    assert _ends(explain_module.main, ["E650"], capsys) == (137, "", "ams-build: killed by signal 9\n")


def test_the_mode_settings_reach_the_binary_as_its_flags(mini_runs, monkeypatch, capsys):
    """With the simulated prospect and the shifted follower prefer slots off in this process, as `AMS_SIMULATED_PROSPECT=0` and `AMS_FOLLOWER_PREFER_SLOTS=0` turn them off, the binary runs with `--candidacy-prospect` and `--follower-prefer-slots-off`, and a chain of four ·May settles as the candidacy prospect pairs it; the same flag given again on the command line changes nothing."""
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", False)
    monkeypatch.setattr(kernel_exec, "FOLLOWER_PREFER_SLOTS_DEFAULT", False)
    status, out, _err = _ends(explain_module.main, ["E665:E665:E665:E665"], capsys)
    assert mini_runs[-1][2:] == ["--candidacy-prospect", "--follower-prefer-slots-off", "E665:E665:E665:E665"]
    assert status == 0
    assert out.split("\n")[1] == (
        "settled: qsMay.loop.ex-bind-pulled-back qsMay.loop.ex-bind-pulled-back qsMay.grounded-loop.ex-y0 qsMay.loop.en-y0"
    )
    assert _ends(explain_module.main, ["E665:E665:E665:E665", "--candidacy-prospect"], capsys) == (0, out, "")


def _live_spec():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return spec_load.load_spec(
            spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
        )


def _process(argv: list[str], **variables: str) -> subprocess.CompletedProcess[bytes]:
    """A command line run as a process from the repository root, its mode switches cleared from the environment but for `variables`."""
    env = {name: value for name, value in os.environ.items() if name not in MODE_VARIABLES}
    return subprocess.run(
        [sys.executable, *argv], cwd=REPO_ROOT, env={**env, **variables}, capture_output=True, timeout=600
    )


@pytest.fixture(scope="module")
def live_dump(tmp_path_factory) -> Path:
    dump = tmp_path_factory.mktemp("live") / "spec.json"
    kernel_io.write_spec(_live_spec(), dump)
    return dump


def test_the_environment_switches_reach_the_binary_through_a_process(live_dump):
    """`AMS_SIMULATED_PROSPECT=0` in the environment of `python -m engine.pipeline.explain` gives what the binary gives with `--candidacy-prospect` over the live rune files."""
    text = "qsMay:qsMay:qsMay:qsMay"
    shim = _process(["-m", "engine.pipeline.explain", text], AMS_SIMULATED_PROSPECT="0")
    direct = build_exec.invoke(["explain", str(live_dump), "--candidacy-prospect", text])
    assert (shim.returncode, shim.stdout, shim.stderr) == (direct.returncode, direct.stdout, direct.stderr)


def test_the_probe_script_runs_as_a_process(live_dump):
    """`engine/tools/probe.py` run as a script gives the binary's blocks over the live rune files, and prints its usage for `--help`."""
    windows = ["E653:E666:E652", "e652:e67a"]
    shim = _process(["engine/tools/probe.py", *windows])
    direct = build_exec.invoke(["probe", str(live_dump), *windows])
    assert (shim.returncode, shim.stdout, shim.stderr) == (direct.returncode, direct.stdout, direct.stderr)
    help_run = _process(["engine/tools/probe.py", "--help"])
    assert (help_run.returncode, help_run.stdout.decode(), help_run.stderr) == (
        0,
        f"{probe.USAGE}\n{probe.HELP}",
        b"",
    )


def test_the_probe_walks_the_settlement_configurations_and_the_overlay(tmp_path):
    """The configurations the binary probes are, as a set, `conform.SETTLEMENT_CONFIGS` and `conform.OVERLAY_CONFIGS` together, so a configuration conform adds is probed or this fails."""
    dump = tmp_path / "spec.json"
    kernel_io.write_spec(fixtures.mini_spec(), dump)
    block = build_exec.run(["probe", str(dump), "E650"]).decode()
    probed = [line[1:-1] for line in block.split("\n") if line.startswith("[") and line.endswith("]")]
    assert len(probed) == len(set(probed))
    assert set(probed) == set(conform.SETTLEMENT_CONFIGS) | set(conform.OVERLAY_CONFIGS)


def test_every_short_text_of_the_live_alphabet_explains_and_probes(live_dump):
    """Over the live rune files, every text of one and two symbols of the alphabet (`labels.spec_alphabet`) explains under each acceptance configuration (`conform.ACCEPTANCE_CONFIGS`) with exit 0 and one report a text, in the texts' order, and probes with one block a text."""
    alphabet = [f"{ord(symbol):04X}" for symbol in labels.spec_alphabet(_live_spec())]
    texts = alphabet + [f"{first}:{second}" for first in alphabet for second in alphabet]
    for config in conform.ACCEPTANCE_CONFIGS:
        features = sorted(labels.features_for_config(config))
        flags = ["--features", ",".join(features)] if features else []
        output = build_exec.run(["explain", str(live_dump), *texts, *flags]).decode()
        headers = [line for line in output.split("\n") if line.startswith("sequence ")]
        assert headers == [f"sequence {text}   config {config}" for text in texts], config
    blocks = build_exec.run(["probe", str(live_dump), *texts]).decode()
    assert [line for line in blocks.split("\n") if line.startswith("=== window ")] == [
        f"=== window {text} ===" for text in texts
    ]
