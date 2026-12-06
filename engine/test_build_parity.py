"""Parity of `ams-build explain` and `ams-build probe` (`engine/build-rs`) with the Python command lines they port, `engine/pipeline/explain.py` and `engine/tools/probe.py`. It holds only while both exist: delete this file when the Python command lines become shims of the binary or go.

Each case runs both on one spec: the Python command line's `main` in this process, its spec loader patched to return the spec, and the binary over that spec's dump (`kernel_io.write_spec`). They must agree on the exit status, on stdout byte for byte, and on the error, compared with each side's wrapper removed (`Run.error`):

- exit 1: the binary writes `ams-build: <message>` and a newline; the Python command line raises, and the message is `SystemExit`'s text or an uncaught exception's, the text after the exception's name in the traceback a real run prints. A Python message that quotes the kernel's plumbing, `the kernel exited 1 on settle-cases: ams-kernel: <scratch dump>: <message>` or the same from `guard-sweep`, compares as the binary's `<spec>: <message>`.
- exit 2: a probe argument that is not a window is named on stderr's first line, `probe: <line>` against `ams-build: <line>`. Any other usage mistake compares by status alone, since `argparse`'s usage text and the binary's name different programs.
- exit 0: both leave stderr empty.

The specs are the mini fixture (`fixtures.mini_spec`), the live alphabet (`glyph_data/`), a synthetic spec whose ·A·B window the engine refuses as E-AMBIGUOUS (`_refusing_spec`), one whose ·A·B·C window it refuses as E-INCOMPARABLE (`_incomparable_spec`), and one whose late-formation guard cannot answer (`_guarded_spec`). Over each of the first two, every text of one and two symbols of the alphabet (`labels.spec_alphabet`) and a seeded sample of longer texts, with boundaries and ligature components among them (`_texts`), are explained under every acceptance configuration (`probe.CONFIGS`) and probed. The bulk cases run the Python side through `explain_many` over the whole batch, as `explain.main` runs it over one sequence, and the binary over every sequence of a configuration in one run, whose output must be the single reports joined by blank lines; `test_a_run_of_several_texts_is_the_single_runs_joined` holds the binary's batch to its single runs, and `test_the_command_lines_agree_as_processes` runs a few cases as real processes on both sides, so the in-process wrapper above is checked against a real one. `ERROR_CASES` covers the arguments' corners, `--features` with a space among them.

One difference is by design (`test_a_guard_that_cannot_answer_fails_where_formation_asks_it`): the Python side sweeps the whole guard before it reads any text it settles, so on a spec whose guard cannot answer some question every such run fails with the guard's error, while the binary asks the guard only the questions formation asks (`engine/build-rs/src/settle.rs`).
"""

from __future__ import annotations

import dataclasses
import io
import random
import re
import subprocess
import sys
import warnings
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path

import pytest

from engine.pipeline import explain as explain_module
from engine.pipeline import fixtures, kernel_exec, kernel_io, labels, spec_load
from engine.pipeline.explain import explain_many, parse_sequence
from engine.pipeline.model import (
    Condition,
    FamilyInfo,
    Policy,
    PolicyRecord,
    Provenance,
    ResolvedSpec,
    Rune,
    Stance,
    When,
)
from engine.tools import build_exec, probe

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIGS = tuple(probe.CONFIGS)
PREFIX = "ams-build: "
SAMPLE_TEXTS = 300
# The seed of each spec's sample of longer texts (`_texts`).
SEEDS = {"mini": 1, "real": 2}
_KERNEL_PLUMBING = re.compile(
    r"the kernel exited 1 on (?:settle-cases|guard-sweep): ams-kernel: (.+?/spec\.json): (.*)", re.DOTALL
)


@dataclass(frozen=True)
class Run:
    """One run's exit status, stdout, and error with its wrapper removed: the message of an exit 1, the line a probe's exit 2 names, or None."""

    status: int
    stdout: str
    error: str | None


def _python(main: Callable[[Sequence[str]], None], argv: Sequence[str]) -> Run:
    """Run a Python command line's `main` in this process, as `python` runs it from a shell."""
    out, err = io.StringIO(), io.StringIO()
    status, error = 0, None
    with redirect_stdout(out), redirect_stderr(err):
        try:
            main(list(argv))
        except SystemExit as stop:
            if isinstance(stop.code, str):
                status, error = 1, stop.code
            else:
                status = stop.code or 0
        except Exception as raised:
            status, error = 1, str(raised)
    if status == 2:
        first = err.getvalue().splitlines()[:1]
        error = first[0].removeprefix("probe: ") if first and first[0].startswith("probe: ") else None
    elif status == 0:
        assert err.getvalue() == "", err.getvalue()
    return Run(status, out.getvalue(), error)


def _rust(arguments: Sequence[str]) -> Run:
    """Run the binary and read its run as `Run` reads one."""
    finished = build_exec.invoke(arguments)
    stderr = finished.stderr.decode()
    error = None
    if finished.returncode == 1:
        assert stderr.startswith(PREFIX) and stderr.endswith("\n"), stderr
        error = stderr[len(PREFIX) : -1]
    elif finished.returncode == 2:
        first = stderr.splitlines()[0]
        assert "usage: ams-build" in stderr, stderr
        error = first.removeprefix(PREFIX) if first.startswith(PREFIX) else None
    else:
        assert stderr == "", stderr
    return Run(finished.returncode, finished.stdout.decode(), error)


def _comparable(run: Run, dump: Path) -> Run:
    """A Python run with a message quoting the kernel's plumbing rewritten as the binary writes it over `dump`."""
    if run.error is None or not (plumbing := _KERNEL_PLUMBING.fullmatch(run.error)):
        return run
    return Run(run.status, run.stdout, f"{dump}: {plumbing[2]}")


@pytest.fixture(scope="module", autouse=True)
def _built():
    build_exec.ensure_built()


@pytest.fixture(scope="module")
def real_spec() -> ResolvedSpec:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return spec_load.load_default_spec()


def _refusing_spec() -> ResolvedSpec:
    """The synthetic spec with two absolute prefers of ·A before ·B that demand different stances, so the engine refuses ·A·B as E-AMBIGUOUS. It registers no stylistic set, so a probe of it fails on the first configuration that names one."""
    before_b = When(right=Condition(family=("B",)))
    return fixtures.synthetic_spec(
        prefer_a=(
            PolicyRecord(kind="prefer", stance="flourish", mode="absolute", when=before_b),
            PolicyRecord(kind="prefer", stance="stroke", mode="absolute", when=before_b),
        )
    )


def _incomparable_spec() -> ResolvedSpec:
    """The synthetic spec with ·A preferring its x-height exit and ·B its baseline exit: in ·A·B·C the two prefers, gathered at ·A's position and at its follower's, demand different outcomes, so the engine refuses the window as E-INCOMPARABLE with a message that ends in a `resolve:` stub. `engine/build-rs/tests/cli.rs` builds the same spec as `incomparable_dump`."""
    return fixtures.synthetic_spec(
        prefer_a=(
            PolicyRecord(
                kind="prefer", cell={"exit": "x-height"}, provenance=Provenance("A.yaml", "policy.prefer[0]")
            ),
        ),
        prefer_b=(
            PolicyRecord(
                kind="prefer", cell={"exit": "baseline"}, provenance=Provenance("B.yaml", "policy.prefer[0]")
            ),
        ),
    )


def _guarded_spec() -> ResolvedSpec:
    """`_refusing_spec` with the ligature C_A of ·C and ·A: whether C_A forms before a ·B is a question the late-formation guard answers by settling ·A before ·B, which the engine refuses, so the guard cannot answer it."""
    spec = _refusing_spec()
    joined = Rune(
        name="C_A",
        sequence=("C", "A"),
        ductus={"joined": "synthetic"},
        stances={"joined": Stance("joined", motion="joined")},
        policy=Policy(order=("joined",)),
    )
    families = {**spec.registry.families, "C_A": FamilyInfo(sequence=("C", "A"))}
    return ResolvedSpec(
        runes={**spec.runes, "C_A": joined}, registry=dataclasses.replace(spec.registry, families=families)
    )


@pytest.fixture(scope="module")
def specs(real_spec, tmp_path_factory) -> dict[str, tuple[ResolvedSpec, Path]]:
    """Each spec by name, beside its dump."""
    out = tmp_path_factory.mktemp("dumps")
    named = {
        "mini": fixtures.mini_spec(),
        "real": real_spec,
        "refusing": _refusing_spec(),
        "incomparable": _incomparable_spec(),
        "guarded": _guarded_spec(),
    }
    held = {}
    for name, spec in named.items():
        path = out / f"{name}.json"
        kernel_io.write_spec(spec, path)
        held[name] = (spec, path)
    return held


@pytest.fixture
def python_on(monkeypatch):
    """Point both Python command lines' spec loaders at one spec, which the returned function sets."""
    holder: dict[str, ResolvedSpec] = {}
    monkeypatch.setattr(explain_module, "_load_spec", lambda: holder["spec"])
    monkeypatch.setattr(probe, "load_default_spec", lambda: holder["spec"])

    def point(spec: ResolvedSpec) -> None:
        holder["spec"] = spec

    return point


def _window(codepoints: Sequence[int]) -> str:
    return ":".join(f"{codepoint:04X}" for codepoint in codepoints)


def _texts(spec: ResolvedSpec, seed: int) -> list[str]:
    """Every text of one and two symbols of the spec's alphabet, then `SAMPLE_TEXTS` seeded texts of three to eight symbols: each a run of pieces, a piece being a boundary token with one chance in six, a modeled ligature's components with one in four, and any alphabet symbol otherwise."""
    alphabet = [ord(symbol) for symbol in labels.spec_alphabet(spec)]
    boundaries = [token.codepoint for token in spec.registry.boundary_tokens.values()]
    ligatures: list[list[int]] = []
    for rune in spec.runes.values():
        components = [
            spec.runes[part].codepoint if part in spec.runes else None for part in rune.sequence or ()
        ]
        if components and all(codepoint is not None for codepoint in components):
            ligatures.append([codepoint for codepoint in components if codepoint is not None])
    texts = [_window([symbol]) for symbol in alphabet]
    texts += [_window([first, second]) for first in alphabet for second in alphabet]
    rng = random.Random(seed)
    for _ in range(SAMPLE_TEXTS):
        length = rng.randint(3, 8)
        text: list[int] = []
        while len(text) < length:
            roll = rng.random()
            if roll < 1 / 6:
                text.append(rng.choice(boundaries))
            elif roll < 1 / 6 + 1 / 4 and ligatures:
                text.extend(rng.choice(ligatures))
            else:
                text.append(rng.choice(alphabet))
        texts.append(_window(text))
    return texts


def _first_difference(
    dump: Path, texts: Sequence[str], features: Sequence[str], python_reports: Sequence[str]
):
    """The first text whose single binary run differs from its Python report, for a failure message."""
    flags = [f"--features={','.join(features)}"] if features else []
    for text, expected in zip(texts, python_reports):
        got = _rust(["explain", str(dump), text, *flags])
        if got.stdout != expected:
            return text, expected, got.stdout
    return None


@pytest.mark.parametrize("spec_name", ["mini", "real"])
@pytest.mark.parametrize("config", CONFIGS)
def test_every_short_text_and_a_sample_of_long_ones_explain_alike(specs, spec_name, config):
    """Every text `_texts` gives, explained under one configuration: the Python reports, each with its newline, joined by the blank line the binary writes between two reports, against one run of the binary over them all."""
    spec, dump = specs[spec_name]
    texts = _texts(spec, seed=SEEDS[spec_name])
    features = sorted(labels.features_for_config(config))
    reports = explain_many(spec, [(parse_sequence(spec, text), frozenset(features)) for text in texts])
    python_reports = [report.render() + "\n" for report in reports]
    flags = [f"--features={','.join(features)}"] if features else []
    got = _rust(["explain", str(dump), *texts, *flags])
    assert (got.status, got.error) == (0, None)
    if got.stdout != "\n".join(python_reports):
        pytest.fail(
            f"explain under {config} differs: {_first_difference(dump, texts, features, python_reports)}"
        )


@pytest.mark.parametrize(
    ("simulated_prospect", "follower_prefer_slots"), [(False, True), (True, False), (False, False)]
)
def test_the_settlement_modes_explain_alike(specs, monkeypatch, simulated_prospect, follower_prefer_slots):
    """The mode set `AMS_SIMULATED_PROSPECT=0` and `AMS_FOLLOWER_PREFER_SLOTS=0` give the Python side, against the binary's `--candidacy-prospect` and `--follower-prefer-slots-off`, over the mini fixture's texts under `default` and `ss03`."""
    spec, dump = specs["mini"]
    monkeypatch.setattr(kernel_exec, "SIMULATED_PROSPECT_DEFAULT", simulated_prospect)
    monkeypatch.setattr(kernel_exec, "FOLLOWER_PREFER_SLOTS_DEFAULT", follower_prefer_slots)
    flags = ["--candidacy-prospect"] * (not simulated_prospect) + ["--follower-prefer-slots-off"] * (
        not follower_prefer_slots
    )
    texts = _texts(spec, seed=7)
    for features in ([], ["ss03"]):
        reports = explain_many(spec, [(parse_sequence(spec, text), frozenset(features)) for text in texts])
        feature_flags = [f"--features={','.join(features)}"] if features else []
        got = _rust(["explain", str(dump), *texts, *feature_flags, *flags])
        assert got.stdout == "\n".join(report.render() + "\n" for report in reports)


@pytest.mark.parametrize("spec_name", ["mini", "real"])
def test_every_short_text_and_a_sample_of_long_ones_probe_alike(specs, python_on, spec_name):
    """Every text `_texts` gives, probed in one run on each side."""
    spec, dump = specs[spec_name]
    texts = _texts(spec, seed=SEEDS[spec_name])
    python_on(spec)
    expected = _python(probe.main, texts)
    got = _rust(["probe", str(dump), *texts])
    assert expected.status == 0
    assert got == expected


def test_a_run_of_several_texts_is_the_single_runs_joined(specs, python_on):
    """The binary explains and probes several texts in one run as it does each alone, and each alone as the Python command line does."""
    spec, dump = specs["mini"]
    python_on(spec)
    texts = ["qsMay:qsIt:qsMay", "E652:E679:200C:E670", "qsDay:qsUtter:00B7:qsLow:0020:E650"]
    singles = []
    for text in texts:
        for features in ([], ["ss03", "ss05"]):
            flags = [f"--features={','.join(features)}"] if features else []
            expected = _python(explain_module.main, [text, *flags])
            got = _rust(["explain", str(dump), text, *flags])
            assert got == expected, text
            if not features:
                singles.append(got.stdout)
    assert _rust(["explain", str(dump), *texts]).stdout == "\n".join(singles)
    windows = ["E665:E670", "e652:e67a:e650"]
    probes = [_rust(["probe", str(dump), window]).stdout for window in windows]
    assert _rust(["probe", str(dump), *windows]).stdout == "".join(probes)
    assert "".join(probes) == _python(probe.main, windows).stdout


# Each error case: the spec, the command line ("explain" or "probe"), and its arguments after the spec.
ERROR_CASES = [
    ("mini", "explain", ["qsMay:zz"]),
    ("mini", "explain", ["it's"]),
    ("mini", "explain", ["a\"b'c\\"]),
    ("mini", "explain", [chr(0xE650) + chr(0xE652)]),
    ("mini", "explain", ["E600"]),
    ("mini", "explain", ["qsBay"]),
    ("mini", "explain", ["E650:E651"]),
    ("mini", "explain", ["-1"]),
    ("mini", "explain", ["FFFFFFFFFFFFFFFFFFFF"]),
    ("mini", "explain", ["E650", "--features=ss99"]),
    ("mini", "explain", ["E650:E652", "--features=ss03,zz", "--features=ss99"]),
    ("mini", "explain", ["space:zwnj:namer-dot", "--features=ss99"]),
    ("mini", "explain", ["E650:E652", "--features=ss10,ss99"]),
    ("mini", "explain", [""]),
    ("mini", "explain", [" : "]),
    ("mini", "explain", ["U+e650 : 0x0xE652 : u+E665"]),
    ("mini", "explain", ["E650", "--features=,ss03,"]),
    ("mini", "explain", ["qsMay:qsTea", "--features", "ss03"]),
    ("mini", "explain", ["E650:E652", "--features", "ss03,ss05", "--features=ss04"]),
    ("mini", "explain", ["E650", "--features", ""]),
    ("mini", "explain", ["E650", "--features", "-1x"]),
    ("mini", "explain", ["E650", "--features"]),
    ("mini", "explain", ["E650", "--features", "--bogus"]),
    ("mini", "explain", ["-1x"]),
    ("mini", "explain", ["-0xE650"]),
    ("mini", "explain", ["-1:E650"]),
    ("mini", "explain", ["-1_0"]),
    ("mini", "explain", ["-" + chr(0x663)]),
    ("mini", "explain", ["-.5"]),
    ("mini", "explain", [chr(0x661) + chr(0x662) + ":" + chr(0xFF11) + chr(0x1D7CE)]),
    ("mini", "explain", []),
    ("mini", "explain", ["E650", "--bogus"]),
    ("mini", "explain", ["E650", "-x"]),
    ("mini", "explain", ["E650", "-.x"]),
    ("mini", "probe", []),
    ("mini", "probe", ["E665:zz"]),
    ("mini", "probe", ["E665:"]),
    ("mini", "probe", ["qsMay"]),
    ("mini", "probe", ["--bogus"]),
    ("mini", "probe", [""]),
    ("mini", "probe", ["E665:E670", "E650:E6_5_2"]),
    ("mini", "probe", ["E600:E650"]),
    ("mini", "probe", ["E651"]),
    ("mini", "probe", ["e665:e670", "0xE650:+E652", " E650"]),
    ("mini", "probe", ["E665:-1"]),
    ("mini", "probe", ["E665:" + chr(0x663) + chr(0x666) + "0"]),
    ("real", "explain", ["E600"]),
    ("real", "explain", ["qsDay:qsUtter:qsLow", "--features=ss99"]),
    ("real", "explain", ["qsNope"]),
    ("real", "probe", ["E653:E666:E652", "E600"]),
    ("refusing", "explain", ["E001:E002"]),
    ("refusing", "explain", ["E001:E003"]),
    ("refusing", "probe", ["E001:E003"]),
    ("incomparable", "explain", ["E001:E002:E003"]),
    ("incomparable", "explain", ["E003:E001:E002:E003"]),
    ("incomparable", "explain", ["E001:E002:E003", "--features=ss10"]),
    ("incomparable", "probe", ["E001:E002:E003"]),
    ("guarded", "explain", ["E003:E001:E002"]),
    ("guarded", "explain", ["E003:E001:E002", "--features", "ss10"]),
]


@pytest.mark.parametrize(
    ("spec_name", "command", "arguments"),
    ERROR_CASES,
    ids=[f"{spec}-{command}-{index}" for index, (spec, command, _arguments) in enumerate(ERROR_CASES)],
)
def test_each_error_and_edge_case_ends_alike(specs, python_on, spec_name, command, arguments):
    """Each case of `ERROR_CASES`, one run on each side: a position or a window that does not read, a code point the registry does not hold or whose family the spec does not model, a feature the spec never mentions where a letter settles under it and where none does, an overlay beside one, empty texts, `--features` with a space and with nothing or a flag after it, a missing or stray argument, arguments that start with `-` and read as sequences, decimal digits of other scripts, refused windows, a guard that cannot answer where formation asks it, and texts that read by the Python grammar's corners."""
    spec, dump = specs[spec_name]
    python_on(spec)
    main = explain_module.main if command == "explain" else probe.main
    expected = _comparable(_python(main, arguments), dump)
    assert _rust([command, str(dump), *arguments]) == expected


# Each guard case: the command line, its arguments after the spec, and what the binary gives where it differs from the Python side's guard error: an exit status and message, or None where it gives the same error.
GUARD_CASES = [
    ("explain", ["0020"], (0, None)),
    ("explain", [""], (0, None)),
    ("explain", ["E003:E001"], (0, None)),
    ("explain", ["E600"], (1, "U+E600 is not in the registry")),
    ("probe", ["E003:E001"], (1, "{dump}: ss03 is a feature this spec never mentions")),
    ("explain", ["E003:E001:E002"], None),
    ("probe", ["E003:E001:E002"], None),
]


@pytest.mark.parametrize(("command", "arguments", "differs"), GUARD_CASES)
def test_a_guard_that_cannot_answer_fails_where_formation_asks_it(
    specs, python_on, command, arguments, differs
):
    """Over `_guarded_spec`, the Python side fails every run with a text to settle on the guard's error, which it meets in its whole sweep before it reads any text: a letterless text and an empty one, a text whose formation asks nothing (C_A ends the text, so no letter follows it), a code point the registry does not hold, and a probe that would fail on its first configuration with a feature. The binary asks the guard only what formation asks, so it answers the first three, names the code point and the feature, and fails with the guard's error, the same as the Python side's, only where formation asks whether C_A forms before ·B."""
    spec, dump = specs["guarded"]
    python_on(spec)
    main = explain_module.main if command == "explain" else probe.main
    expected = _comparable(_python(main, arguments), dump)
    assert (expected.status, expected.stdout) == (1, "")
    assert (
        expected.error
        == f"{dump}: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: None vs None"
    )
    got = _rust([command, str(dump), *arguments])
    if differs is None:
        assert got == expected
    else:
        status, message = differs
        assert (got.status, got.error) == (status, message and message.format(dump=dump))


def _process(argv: Sequence[str]) -> Run:
    """Run a Python command line as a process from the repository root, reading an exit 1's message from its stderr: the whole of it for a `SystemExit` message, and the text after the exception's name on a traceback's last line."""
    finished = subprocess.run(
        [sys.executable, *argv], cwd=REPO_ROOT, capture_output=True, text=True, timeout=600
    )
    error = None
    if finished.returncode == 1:
        last = finished.stderr.rstrip("\n").splitlines()[-1]
        error = last.split(": ", 1)[1] if "Traceback (most recent call last):" in finished.stderr else last
    elif finished.returncode == 2:
        first = finished.stderr.splitlines()[0]
        error = first.removeprefix("probe: ") if first.startswith("probe: ") else None
    else:
        assert finished.stderr == "", finished.stderr
    return Run(finished.returncode, finished.stdout, error)


@pytest.mark.parametrize(
    "argv",
    [
        ["-m", "engine.pipeline.explain", "qsDay:qsUtter:qsLow", "--features", "ss03"],
        ["-m", "engine.pipeline.explain", "qsDay:E600"],
        ["-m", "engine.pipeline.explain", "qsDay:zz"],
        ["engine/tools/probe.py", "E653:E666:E652", "e652:e67a"],
        ["engine/tools/probe.py", "E653:E666", "--bogus"],
    ],
    ids=["explain", "explain-unregistered", "explain-unread", "probe", "probe-usage"],
)
def test_the_command_lines_agree_as_processes(specs, argv):
    """A few cases through the Python command lines as processes, over the live rune files, against the binary over the live dump."""
    _spec, dump = specs["real"]
    expected = _process(argv)
    command = "explain" if "engine.pipeline.explain" in argv else "probe"
    arguments = list(argv[2 if command == "explain" else 1 :])
    assert _rust([command, str(dump), *arguments]) == expected
