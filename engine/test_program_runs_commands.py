"""Runs of the sweep program's commands over the case folders of `engine/sweep-blood/fixtures/runs/` (`engine/fixtures/sweep_commands.py`), each held to the `expect` written by hand for what it is for.

Each case is run in order, a run that goes on in the folder of the run before it after that run, with the release binary, and each run's `expect` is read so:

- `status`, the exit status;
- `refused`, a phrase of what it writes to standard error, which it then has to have written, and nothing to standard output; `told`, phrases standard error holds; without either, a run that passes writes nothing to standard error;
- `printed`, phrases of standard output, and `unprinted`, phrases it does not hold; `answer`, members of standard output read as JSON, each by a path of keys and list positions split at `/`, with the value it has, `lengths`, the number of members of a list or mapping there, by its path, and `keys`, the keys of a mapping there, in any order;
- `wrote`, the files it writes or changes, and `gone`, the files it deletes, each a list of `fnmatch` patterns of paths from the run's folder that has to match those files and no others (none, where it is left out);
- `files`, members of JSON files the run's folder holds after it, by path and then as `answer`'s; `texts`, phrases of text files there; `contents`, the whole text of a text file there, where `@LENGTH:<path>@` stands for the length in bytes of the file at `<path>` in the run's folder after the run; `same`, files whose bytes after the run are those of another file before it.

The session builds are made once a run (`build_once`): `sweep-mini` (`engine/fixtures/sweep_cases.py`) and `sweep-commands`. A case's runs depend on each other, so each case is one test. Tests below the case runs state what the cases' answers hold beyond `expect`, by computing it apart from the binary: a snapshot's digest from its record, the texts `shape` gives against uharfbuzz over the same font, and the plans `sweep-run --plan` gives of the mini build's sweeps (`sweep_commands.plan_runs`) against the texts each configuration has.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from engine.fixtures import program_runs, sweep_cases, sweep_commands
from engine.tools import cycle_timings

# Every case folder, by name.
CASE_NAMES = sorted(path.parent.name for path in sweep_commands.CASES.glob("*/runs.json"))
# What a JSON path of `expect` is split at.
SEPARATOR = "/"
# What `contents` writes in place of the length of a file of the run's folder.
LENGTH = re.compile(r"@LENGTH:([^@]+)@")


@pytest.fixture(scope="session")
def builds(build_once) -> Path:
    """The folder that holds the session builds `sweep-mini` and `sweep-commands`, made once a run."""
    mini = build_once(sweep_cases.NAME, sweep_cases.build_into)
    commands = build_once(sweep_commands.NAME, sweep_commands.build_into)
    assert mini.parent == commands.parent
    return mini.parent


@pytest.fixture(scope="session")
def binary() -> Path:
    """The release sweep binary, built from this checkout's sources."""
    from engine.tools import sweep_binary

    sweep_binary.ensure_built()
    return sweep_binary.BINARY


def _tree(at: Path) -> dict[str, bytes]:
    return {
        path.relative_to(at).as_posix(): path.read_bytes() for path in sorted(at.rglob("*")) if path.is_file()
    }


def member(document, path: str):
    """The member of `document` at `path`, keys and list positions split at `/`, or `KeyError` naming the path."""
    held = document
    for key in path.split(SEPARATOR) if path else ():
        try:
            held = held[int(key)] if isinstance(held, list) else held[key]
        except KeyError, IndexError, ValueError, TypeError:
            raise KeyError(f"{path} names nothing") from None
    return held


def _matched(label: str, names: list[str], patterns: list[str]) -> None:
    unmatched = [
        name for name in names if not any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)
    ]
    unused = [
        pattern for pattern in patterns if not any(fnmatch.fnmatchcase(name, pattern) for name in names)
    ]
    assert (unmatched, unused) == ([], []), f"{label}: {names}"


class Ran:
    """What one run did: its status, standard output and standard error, and its folder's files before and after it."""

    def __init__(self, run, at: Path, status: int, out: str, err: str, before: dict, after: dict):
        self.run, self.at, self.status, self.out, self.err = run, at, status, out, err
        self.before, self.after = before, after

    def answer(self):
        return json.loads(self.out)

    def file(self, name: str):
        """The JSON file `name` after the run, with the run's folder as `@AT@`."""
        return json.loads(self.after[name].decode().replace(str(self.at), program_runs.AT))


def run_case(case: str, builds: Path, binary: Path, tmp_path: Path) -> list[Ran]:
    """Run every run of `case` and check each against its `expect`; return what each did."""
    resolve = sweep_commands.made_by(builds)
    found = [run for run in sweep_commands.runs(builds) if run.case == f"sweep-blood/fixtures/runs/{case}"]
    assert found, case
    done: list[Ran] = []
    at = tmp_path
    for place, run in enumerate(found):
        if not run.goes_on:
            at = tmp_path / f"{place:02}"
            at.mkdir()
        program_runs.lay(run, at, resolve)
        before = _tree(at)
        place_of = str(at)
        finished = subprocess.run(
            [str(binary), *(argument.replace(program_runs.AT, place_of) for argument in run.arguments)],
            input=run.input.replace(program_runs.AT, place_of).encode(errors="surrogateescape"),
            capture_output=True,
            timeout=300,
            env={**os.environ, cycle_timings.OUTPUT_COUNTS_ENV: str(at / "counts.tsv")},
        )
        out = finished.stdout.decode(errors="replace").replace(place_of, program_runs.AT)
        err = finished.stderr.decode(errors="replace").replace(place_of, program_runs.AT)
        ran = Ran(run, at, finished.returncode, out, err, before, _tree(at))
        check(ran)
        done.append(ran)
    return done


def check(ran: Ran) -> None:
    """Hold `ran` to its run's `expect`, as the module docstring says."""
    expect, label = ran.run.expect, ran.run.name
    assert "status" in expect, f"{label} states no status"
    assert ran.status == expect["status"], f"{label}: status {ran.status}\n{ran.err[-3000:]}"
    if "refused" in expect:
        assert expect["refused"] in ran.err and ran.out == "", f"{label}: {ran.err!r} {ran.out[:300]!r}"
    for phrase in expect.get("told", ()):
        assert phrase in ran.err, f"{label}: {ran.err!r}"
    if "refused" not in expect and "told" not in expect and ran.run.told and ran.status == 0:
        assert ran.err == "", f"{label}: {ran.err!r}"
    for phrase in expect.get("printed", ()):
        assert phrase in ran.out, f"{label}: {phrase!r} not in {ran.out[:3000]!r}"
    for phrase in expect.get("unprinted", ()):
        assert phrase not in ran.out, f"{label}: {phrase!r} in {ran.out[:3000]!r}"
    if "answer" in expect or "lengths" in expect or "keys" in expect:
        answer = ran.answer()
        for path, value in expect.get("answer", {}).items():
            assert member(answer, path) == value, f"{label}: {path}"
        for path, length in expect.get("lengths", {}).items():
            assert len(member(answer, path)) == length, f"{label}: {path}"
        for path, keys in expect.get("keys", {}).items():
            assert sorted(member(answer, path)) == sorted(keys), f"{label}: {path}"
    written = [name for name, data in ran.after.items() if ran.before.get(name) != data]
    _matched(f"{label}: the files written", written, expect.get("wrote", []))
    gone = [name for name in ran.before if name not in ran.after]
    _matched(f"{label}: the files deleted", gone, expect.get("gone", []))
    for name, members in expect.get("files", {}).items():
        assert name in ran.after, f"{label}: no {name}"
        document = ran.file(name)
        for path, value in members.items():
            assert member(document, path) == value, f"{label}: {name}: {path}"
    for name, phrases in expect.get("texts", {}).items():
        text = ran.after[name].decode().replace(str(ran.at), program_runs.AT)
        for phrase in phrases:
            assert phrase in text, f"{label}: {name}: {phrase!r}"
    for name, whole in expect.get("contents", {}).items():
        text = ran.after[name].decode().replace(str(ran.at), program_runs.AT)
        assert text == LENGTH.sub(
            lambda match: str(len(ran.after[match.group(1)])), whole
        ), f"{label}: {name}: {text!r}"
    for name, source in expect.get("same", {}).items():
        assert ran.after.get(name) == ran.before.get(source) is not None, f"{label}: {name} is not {source}"


@pytest.mark.parametrize("case", CASE_NAMES)
def test_each_run_of_a_case_does_what_it_is_for(case, builds, binary, tmp_path):
    """Every run of the case gives the status, output and files its `expect` states."""
    run_case(case, builds, binary, tmp_path)


def _features_and_kern(arguments) -> tuple[frozenset[str], bool]:
    features = frozenset()
    for argument in arguments:
        if argument.startswith("--features="):
            features = frozenset(argument.removeprefix("--features=").split(","))
    return features, "--no-kern" not in arguments


def test_shape_gives_what_harfbuzz_gives_through_uharfbuzz(builds, binary, tmp_path):
    """Each run of `shape` that passes gives, line for line, each text's glyph ids, clusters, advances and offsets as uharfbuzz shapes them over the same font with the same sets on and the kerning on or off (`engine/test_shaper.py`'s `Shaper`), which shares no code with the sweep binary's HarfBuzz binding. ·It kerns a pixel tighter before ·Pea, so the kerned answer and the one without the kerning differ."""
    from engine.test_shaper import Shaper

    shaper = Shaper(builds / "sweep-mini" / "mini" / "built.otf")
    done = run_case("shape", builds, binary, tmp_path)
    answers = {}
    for ran in done:
        if ran.status != 0:
            continue
        lines = (ran.run.input if "-" in ran.run.arguments else ran.run.files["t.txt"].decode()).split("\n")
        lines = [line.removesuffix("\r") for line in lines]
        if lines and lines[-1] == "":
            lines.pop()
        features, kern = _features_and_kern(ran.run.arguments)
        expected = []
        for line in lines:
            text = "".join(chr(int(point, 16)) for point in line.split())
            expected.append(
                "\t".join(
                    f"{glyph['gid']}:{glyph['cluster']}:{glyph['x_advance']}:{glyph['x_offset']}:{glyph['y_offset']}"
                    for glyph in (shaper.shape(text, features, kern) if text else [])
                )
            )
        assert ran.out.split("\n")[:-1] == expected, ran.run.name
        answers[ran.run.name.rpartition("/")[2]] = ran.out
    assert answers["kerned"] != answers["without the kerning"]


def test_the_snapshots_the_cases_name_are_the_ones_their_records_describe(builds):
    """The snapshots of the session build whose digests the case folders name, the two the sweep binary takes and the one the review corpus inputs hold, each have the digest their record gives as the snapshot format defines it (`engine/test_review_snapshot.py`'s `record_digest`, apart from the binary), and each file a taken snapshot records has the content its build's file has (`content`)."""
    from engine.test_review_snapshot import content, record_digest

    commands = builds / sweep_commands.NAME
    for record_path in (
        commands / "taken" / "before.json",
        commands / "taken" / "after.json",
        commands / "review-corpus" / "snapshot" / "snapshot.json",
    ):
        record = json.loads(record_path.read_text())
        assert record["digest"] == record_digest(record), record_path
    for name in ("before", "after"):
        record = json.loads((commands / "taken" / f"{name}.json").read_text())
        build = commands / "snapshot" / name
        assert record["tables_stamp"] == "fp-fixture"
        for file in ("Senior-Regular.otf", "kern.tsv", "settlement-every-set.tsv", "joins-every-set.tsv"):
            stored = file if file == "Senior-Regular.otf" else f"{file}.gz"
            assert record["files"][stored]["sha256"] == content(build / file)[0], (name, file)


@pytest.mark.parametrize("mode", list(sweep_cases.MODES))
def test_the_plan_of_a_sweep_over_the_mini_build_is_the_units_it_counts(builds, binary, tmp_path, mode):
    """`sweep-run --plan` over the request of a sweep of the mini build as built (`sweep_cases.runs`, its run `<mode>-built`) writes nothing and answers the plan: as wide as the request's jobs, each configuration's text count as `sweep_run_exec.expected_texts` counts it apart from the driver (in the targeted mode, the counts its answer's `targeted` gives, each with the `settle:bk1-la4` rules of the head as `deep_sweep.targeted_rule` counts them), and units that each run `sweep-font` over the request's spec, facts and font under the unit's configuration and whose texts add up to its configuration's count."""
    from engine.pipeline import table
    from engine.test_sweep_boundary import build_mini_spec
    from engine.tools import deep_sweep, sweep_run_exec

    (run,) = [
        run for run in sweep_commands.plan_runs(builds) if run.name == f"{sweep_cases.NAME}/{mode}-built-plan"
    ]
    program_runs.lay(run, tmp_path, sweep_cases.made_by(builds))
    before = _tree(tmp_path)
    finished = subprocess.run(
        [str(binary), *(argument.replace(program_runs.AT, str(tmp_path)) for argument in run.arguments)],
        capture_output=True,
        timeout=300,
    )
    assert finished.returncode == 0, finished.stderr
    assert _tree(tmp_path) == before
    plan = json.loads(finished.stdout)
    request = json.loads((tmp_path / "request.json").read_text())
    assert plan["format"] == sweep_run_exec.PLAN_FORMAT and plan["width"] == request["jobs"]
    if mode == "targeted":
        _stamp, decision = table.read_windows_head(tmp_path / "heads")
        rules = sum(deep_sweep.targeted_rule(rule) for rule in decision.rules)
        assert plan["targeted"] == {
            config: {"rules": rules, "texts": texts} for config, texts in plan["config_texts"].items()
        }
        assert plan["config_texts"]["default"] > 0
    else:
        triggers = {"ss03": (frozenset(sweep_cases.TEA),)} if mode == "deep" else None
        with sweep_cases.swept(mode):
            assert plan["config_texts"] == sweep_run_exec.expected_texts(build_mini_spec(), 3, triggers)
        assert plan["targeted"] is None
    summed: dict[str, int] = {}
    for unit in plan["units"]:
        assert unit["arguments"][:4] == ["sweep-font", request["spec"], request["facts"], request["font"]]
        assert f"--config={unit['config']}" in unit["arguments"]
        summed[unit["config"]] = summed.get(unit["config"], 0) + unit["texts"]
    assert {config: texts for config, texts in plan["config_texts"].items() if texts} == summed
