"""Tests of `ams kernel` through its command line: arguments in; exit status, stdout, stderr and files out.

What a function call can show is tested in the kernel's own tests; what is here needs a process, or a promise that the kernel makes to the callers in `engine/pipeline/kernel_exec.py`. The messages are checked only for the file, feature or rule they name.

The specs are small dumps written here field by field. The kernel's own tests have the same ones (`spec_fixtures_tests.blood` and `kern_fixtures_tests.blood` in `engine/kernel-blood`).
"""

import hashlib
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from engine.pipeline import kernel_exec
from engine.pipeline.table import TABLE
from engine.tools import ams_program, console

# The combinations the replays name, and the configurations built alone.
CONFIGS = ("default", "ss03")
FAMILIES = ("settlement", "joins", "windows")
BOTH = "--configs=default,ss03"
INPUTS = "--inputs=cli-stamp"

# The smallest ceilings the table build takes on its memos, which the mini spec passes many times.
SMALL_CEILINGS = ("--prospect-memo-buckets=8", "--candidates-memo-buckets=8")
SMALL_TRACE_CEILING = "--trace-memo-buckets=128"

USAGE_ERROR = 2
FINDING = 3


def _run(verb: str, *arguments: object, stdin: bytes | None = None) -> CompletedProcess:
    words = [*kernel_exec.COMMAND, verb, *map(str, arguments)]
    return kernel_exec._run_kernel(words, verb, stdin, timeout=kernel_exec.TIMEOUT)


def _clean(verb: str, *arguments: object, stdin: bytes | None = None) -> bytes:
    """The answer of a run that succeeds and says nothing on stderr."""
    done = _run(verb, *arguments, stdin=stdin)
    assert (done.returncode, done.stderr) == (0, b"")
    return done.stdout


def _failed(done: CompletedProcess, *named: str) -> None:
    """Checks that a run failed with no answer, and named each of these on stderr."""
    assert (done.returncode, done.stdout) == (1, b""), done.stderr
    for text in named:
        assert text in done.stderr.decode()


def _phases(stderr: bytes) -> list[str]:
    """The phases a timed run names, each line of its stderr one `cycle_timings.py` reads."""
    lines = stderr.decode().splitlines()
    found = [console.INNER_LINE.fullmatch(line) for line in lines]
    assert all(found), lines
    return [match.group(1) for match in found if match]


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    ams_program.ensure_built()


# The fields of each kind of object in a dump, in the order the dataclasses of `model.py` declare them, with the values the tests leave alone.
_WHEN: dict[str, Any] = dict.fromkeys(("left", "right", "self_entry", "self_exit", "word", "feature"))
_CONDITION = {
    "family": [],
    "klass": [],
    "stance": [],
    "joined_at": None,
    "stroke": None,
    "is_token": None,
    "except_": [],
    "then": None,
}
_RECORD = {"kind": "extend", "when": _WHEN} | dict.fromkeys(
    ("id", "stance", "entry", "exit", "cell", "over", "mode", "by", "ok", "bind", "trim", "split")
    + ("against", "pick", "why", "provenance")
)
_POLICY: dict[str, Any] = {
    kind: [] for kind in ("order", "refuse", "prefer", "extend", "contract", "resolve")
} | {"groups": {}}
_ROW = {
    "height": "baseline",
    "x": 0,
    "stroke": None,
    "joined": None,
    "joined_x": None,
    "unjoined": None,
    "stub": None,
    "scope": [],
    "selectable": True,
    "ink_y": None,
    "x_off_convention": False,
    "provenance": None,
}
_BITMAP = {"rows": [], "y_offset": 0}
_HEIGHTS = {"baseline": 0, "x-height": 5}


def _with(fields: Mapping[str, Any], given: Mapping[str, Any]) -> dict[str, Any]:
    assert given.keys() <= fields.keys()
    return {**fields, **given}


def _record(kind: str, when: Mapping[str, Any] | None = None, **given: Any) -> dict[str, Any]:
    return _with(_RECORD, {"kind": kind, "when": _with(_WHEN, when or {}), **given})


def _before(family: str, feature: str | None = None) -> dict[str, Any]:
    return {"right": _with(_CONDITION, {"family": [family]}), "feature": feature}


def _rows(*heights: str, **given: Any) -> dict[str, Any]:
    return {height: _with(_ROW, {"height": height, **given}) for height in heights}


def _stance(
    name: str,
    entries: Mapping[str, Any] | None = None,
    exits: Mapping[str, Any] | None = None,
    *,
    unlocks: Sequence[Mapping[str, Any]] = (),
    bitmaps: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    surface = {
        "entries": entries or {},
        "exits": exits or {},
        "pairings": {"never": [], "only": None},
        "cells": [],
        "unlocks": list(unlocks),
        "require": [],
    }
    fields = {"name": name, "motion": "flat", "traits": [], "bitmap": _BITMAP, "bitmaps": bitmaps or {}}
    return name, {**fields, "surface": surface}


def _rune(
    name: str, *stances: tuple[str, dict[str, Any]], policy: Mapping[str, Any] | None = None, **given: Any
) -> dict[str, Any]:
    fields = {"name": name, "codepoint": None, "sequence": None, "ductus": {}, "notes": None, "mono": None}
    return {**_with(fields, given), "stances": dict(stances), "policy": _with(_POLICY, policy or {})}


LETTERS = {"qsPea": 0xE650, "qsTea": 0xE652, "qsMay": 0xE665, "qsNo": 0xE666, "qsIt": 0xE670}


def _dump(
    runes: Iterable[dict[str, Any]],
    letters: Iterable[str],
    *,
    ligatures: Mapping[str, list[str]] | None = None,
    features: Mapping[str, Any] | None = None,
    classes: Mapping[str, list[str]] | None = None,
    namer_dot: bool = False,
) -> str:
    tokens = {
        "space": {"codepoint": 0x20, "splits_runs": True},
        "zwnj": {"codepoint": 0x200C, "splits_runs": False},
    }
    if namer_dot:
        tokens["namer-dot"] = {"codepoint": 0xB7, "splits_runs": False}
    families = {name: {"codepoint": LETTERS[name], "sequence": None} for name in letters}
    for name, sequence in (ligatures or {}).items():
        families[name] = {"codepoint": None, "sequence": sequence}
    registry = {
        "heights": _HEIGHTS,
        "boundary_tokens": tokens,
        "features": features or {},
        "interactions": [],
        "predicate_classes": classes or {},
        "families": families,
    }
    document = {
        "format": "ams-spec/1",
        "runes": {rune["name"]: rune for rune in runes},
        "registry": registry,
    }
    return json.dumps(document, separators=(",", ":"))


FOUR = ("qsPea", "qsTea", "qsMay", "qsIt")
HALVES = {"halves-that-exit-at-x-height": ["qsPea", "qsTea"]}


def _mini_dump(refuse_under: str | None = None) -> str:
    """Four letters, of which ·May has an entry that `ss03` unlocks. ·Tea has a refusal without a condition, or under the set `refuse_under` alone."""
    unlock: dict[str, Any] = dict.fromkeys(
        ("feature", "entry", "exit", "pairing", "when", "why", "provenance")
    )
    unlock |= {"feature": "ss03", "entry": "x-height", "provenance": ["qsMay.yaml", "stances.alt.unlocks[0]"]}
    refusal = _record("refuse", {"feature": refuse_under}, provenance=["qsTea.yaml", "policy.refuse[0]"])
    tea = _stance(
        "half",
        _rows("baseline", stroke="horizontal") | _rows("x-height", stroke="rising", selectable=False),
        _rows("x-height") | _rows("baseline", unjoined="pulled-back"),
        bitmaps={"pulled-back": _BITMAP},
    )
    groups = {
        "utter-both-sides-baseline-vetoes": ["qsMay", "qsPea"],
        "halves-that-exit-at-x-height": ["qsMay"],
    }
    runes = [
        _rune("qsPea", _stance("half", _rows("baseline"), _rows("x-height"))),
        _rune("qsTea", tea, _stance("full"), policy={"order": ["ghost", "full"], "refuse": [refusal]}),
        _rune(
            "qsMay",
            _stance("bare", exits=_rows("baseline")),
            _stance("alt", _rows("x-height", selectable=False), unlocks=[unlock]),
        ),
        _rune("qsIt", _stance("solo"), policy={"groups": groups}),
    ]
    return _dump(runes, FOUR, classes=HALVES)


def _three_letter_ligature_dump() -> str:
    """·Pea, ·Tea and ·May, each joining at the baseline on both sides, with a ligature of the three and one of the first two."""
    plain = _stance("plain", _rows("baseline"), _rows("baseline"))
    runes = [_rune(name, plain, codepoint=LETTERS[name]) for name in ("qsPea", "qsTea", "qsMay")]
    runes += [
        _rune("_".join(sequence), plain, sequence=sequence)
        for sequence in (["qsPea", "qsTea"], ["qsPea", "qsTea", "qsMay"])
    ]
    return _dump(runes, FOUR, classes=HALVES)


@pytest.fixture(scope="module")
def spec(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("cli-spec") / "spec.json"
    path.write_text(_mini_dump())
    return path


def _build(spec: Path, out: Path, *more: object) -> bytes:
    return _clean("build-tables", spec, out, INPUTS, *more)


@pytest.fixture(scope="module")
def tables(spec, tmp_path_factory) -> Path:
    """The mini spec's table, which no test changes."""
    out = tmp_path_factory.mktemp("cli-tables") / "tables"
    _build(spec, out)
    return out


@pytest.fixture(scope="module")
def answers(spec, tables, tmp_path_factory) -> bytes:
    """The answer line of the build that made `tables`."""
    return _build(spec, tmp_path_factory.mktemp("cli-again") / "tables")


def _files(out: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(out.iterdir())}


def _table_answer(stdout: bytes) -> dict[str, Any]:
    (line,) = (json.loads(line) for line in stdout.splitlines())
    assert list(line) == ["digest", "windows_bytes"]
    return line


def _head(tables: Path) -> dict[str, Any]:
    """The windows head of the table under `tables`."""
    return json.loads((tables / f"windows-{TABLE}.tsv").read_text().partition("\n")[0].partition("\t")[2])


def _sets(tables: Path) -> list[str]:
    """The settlement sets of the table under `tables`, in bit order, from its join table's first line."""
    first = (tables / f"joins-{TABLE}.tsv").read_text().partition("\n")[0]
    listed = first.partition(", sets ")[2]
    return listed.split(",") if listed else []


def _default_rule_line(tables: Path) -> int:
    """The line of the settlement table under `tables` that holds the first rule `default`'s texts reach, which the head's `combinations.rules` masks say."""
    masks = _head(tables)["combinations"]["rules"]
    return 2 + next(at for at, mask in enumerate(masks) if mask & 1)


def _edited(tables: Path, out: Path, edit) -> Path:
    """A copy of `tables` whose settlement table is what `edit` makes of its text."""
    out.mkdir()
    for name, data in _files(tables).items():
        (out / name).write_bytes(data)
    path = out / f"settlement-{TABLE}.tsv"
    path.write_text(edit(path.read_text()))
    return out


class TestTheTableBuild:
    @pytest.mark.parametrize(
        "flags",
        [
            ("--threads=1",),
            ("--threads=2",),
            ("--threads=8",),
            SMALL_CEILINGS,
            (SMALL_TRACE_CEILING,),
            (SMALL_TRACE_CEILING, "--no-trace-memo-skip"),
            (*SMALL_CEILINGS, SMALL_TRACE_CEILING, "--threads=2"),
            (*SMALL_CEILINGS, "--threads=2"),
        ],
        ids=" ".join,
    )
    def test_no_width_and_no_ceiling_moves_a_byte(self, spec, tables, answers, tmp_path, flags):
        """Every flag that says how a build runs, and not what it builds, leaves the files and the answer line alone."""
        assert _build(spec, tmp_path / "out", *flags) == answers
        assert _files(tmp_path / "out") == _files(tables)

    def test_the_files_and_the_answer_line_of_a_build(self, tables, answers):
        line = _table_answer(answers)
        assert sorted(_files(tables)) == sorted(f"{kind}-{TABLE}.tsv" for kind in FAMILIES)
        windows = (tables / f"windows-{TABLE}.tsv").read_bytes()
        assert line["windows_bytes"] == len(windows)
        head, columns = windows.decode().splitlines()[:2]
        assert head.startswith("# ams-windows/4\t") and '"inputs":"cli-stamp"' in head
        assert columns == "input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome"
        assert "ss03" in _sets(tables)
        joins = (tables / f"joins-{TABLE}.tsv").read_text().splitlines()
        assert joins[0] == f"# join table, config {TABLE}, sets {','.join(_sets(tables))}"
        assert joins[1] == "left\tright\tjunction\textension\tunder"
        assert (
            (tables / f"settlement-{TABLE}.tsv")
            .read_text()
            .startswith(f"# settlement table, config {TABLE}\n")
        )

    def test_a_configuration_built_alone_is_the_view_of_the_table_under_its_combination(
        self, spec, tables, tmp_path
    ):
        """`--alone=` builds each configuration's own table, the same at any width and under small ceilings, and answers a line for each in the order named. Each one's join rows are the rows of the table whose `under` holds its combination's bit, in the same order."""
        found = []
        for name, flags in (
            ("one", ("--threads=1",)),
            ("many", ("--threads=8",)),
            ("small", (*SMALL_CEILINGS, SMALL_TRACE_CEILING, "--threads=2")),
        ):
            lines = _build(spec, tmp_path / name, f"--alone={','.join(CONFIGS)}", *flags)
            found.append((lines, _files(tmp_path / name)))
        assert found[1] == found[0] and found[2] == found[0]
        lines, files = found[0]
        answered = [json.loads(line) for line in lines.splitlines()]
        assert [list(line) for line in answered] == [["config", "digest", "windows_bytes"]] * len(CONFIGS)
        assert [line["config"] for line in answered] == list(CONFIGS)
        assert sorted(files) == sorted(f"{kind}-{token}.tsv" for kind in FAMILIES for token in CONFIGS)
        sets = _sets(tables)
        rows = [row.split("\t") for row in (tables / f"joins-{TABLE}.tsv").read_text().splitlines()[2:]]
        for token in CONFIGS:
            bit = 1 << sum(1 << sets.index(name) for name in token.split("+") if token != "default")
            alone = files[f"joins-{token}.tsv"].decode().splitlines()
            assert alone[0] == f"# join table, config {token}, sets "
            assert [row.split("\t") for row in alone[2:]] == [
                [*row[:4], "1"] for row in rows if int(row[4], 16) & bit
            ]

    def test_small_ceilings_clear_the_memos_and_the_default_ones_never_fill(self, spec, tmp_path):
        """The memos pass their ceilings in the builds the test above compares, so that comparison is not of builds that never cleared one."""

        def stats(name: str, *flags: str) -> dict[str, int]:
            done = _run("build-tables", spec, tmp_path / name, INPUTS, "--cache-stats", *flags)
            assert done.returncode == 0, done.stderr
            lines = done.stderr.decode().splitlines()
            (line,) = (line for line in lines if line.startswith(f"[c] {TABLE} memo_clears "))
            return {key: int(count) for key, count in (pair.split("=") for pair in line.split()[3:])}

        assert stats("plain") == {"prospect": 0, "candidates": 0, "trace": 0}
        counts = stats("small", *SMALL_CEILINGS)
        assert counts["prospect"] > 0 and counts["candidates"] > 0
        assert stats("trace", SMALL_TRACE_CEILING)["trace"] > 0

    def test_a_timed_build_names_its_phases_in_order(self, spec, answers, tmp_path):
        done = _run("build-tables", spec, tmp_path / "out", INPUTS, "--threads=2", "--timings")
        assert (done.returncode, done.stdout) == (0, answers)
        phases = _phases(done.stderr)
        assert phases[0] == "spec_parse" and phases[-1] == "tables_total"
        assert phases[1] == f"enumerate[{TABLE}]"
        assert all(phase.endswith(f"[{TABLE}]") for phase in phases[1:-1])

    def test_a_build_over_previous_rows_writes_the_rows_that_differ(self, spec, tables, answers, tmp_path):
        head, _columns, *rows = (tables / f"windows-{TABLE}.tsv").read_text().splitlines()
        digest = _table_answer(answers)["digest"]

        def built(kept: Sequence[str], count: int) -> CompletedProcess:
            previous = tmp_path / "previous.tsv"
            previous.write_text("".join(f"{row}\n" for row in kept))
            return _run("build-tables", spec, tmp_path / "merged", INPUTS, f"--previous={previous}:{count}")

        for kept, wanted in (
            (rows[:1] + rows[2:], f"{head}\n+\t{rows[1]}\n"),
            (rows, f"{head}\n"),
        ):
            done = built(kept, len(kept))
            assert (done.returncode, done.stderr) == (0, b"")
            line = _table_answer(done.stdout)
            assert line["digest"] == digest
            assert (tmp_path / f"merged/windows-{TABLE}.tsv").read_text() == wanted
            assert line["windows_bytes"] == len(wanted.encode())
        _failed(built(rows, len(rows) + 1), "previous.tsv", str(len(rows)), str(len(rows) + 1))

    def test_a_window_file_goes_where_windows_names_it(self, spec, tables, answers, tmp_path):
        payload = (tables / f"windows-{TABLE}.tsv").read_bytes()
        named = tmp_path / "elsewhere.tsv"
        assert _build(spec, tmp_path / "moved", f"--windows={named}") == answers
        assert named.read_bytes() == payload
        assert sorted(_files(tmp_path / "moved")) == [
            name for name in sorted(_files(tables)) if name != f"windows-{TABLE}.tsv"
        ]
        # The path may be a pipe the child holds, as `kernel_exec` hands one.
        piped = _run("build-tables", spec, tmp_path / "piped", INPUTS, "--windows=/dev/fd/2")
        assert (piped.returncode, piped.stdout, piped.stderr) == (0, answers, payload)
        assert not (tmp_path / f"piped/windows-{TABLE}.tsv").exists()
        head, _columns, *rows = payload.decode().splitlines()
        previous = tmp_path / "previous.tsv"
        previous.write_text("".join(f"{row}\n" for row in rows[:1] + rows[2:]))
        flags = (f"--previous={previous}:{len(rows) - 1}", "--windows=/dev/fd/2")
        done = _run("build-tables", spec, tmp_path / "piped", INPUTS, *flags)
        assert done.returncode == 0 and done.stderr.decode() == f"{head}\n+\t{rows[1]}\n"
        assert _table_answer(done.stdout)["windows_bytes"] == len(done.stderr)

    def test_a_second_build_leaves_its_unchanged_tables_in_place(self, spec, tmp_path):
        out = tmp_path / "tables"
        _build(spec, out)
        kept = [out / f"{kind}-{TABLE}.tsv" for kind in ("settlement", "joins")]
        for path in kept:
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))

        def identities() -> list[tuple[int, int]]:
            return [(path.stat().st_ino, path.stat().st_mtime_ns) for path in kept]

        first = identities()
        _build(spec, out)
        assert identities() == first
        # A table path linked to another file is written through, as the cycle's `/dev/null` links are.
        linked = out / f"joins-{TABLE}.tsv"
        linked.unlink()
        linked.symlink_to("/dev/null")
        _build(spec, out)
        assert linked.is_symlink()

    def test_a_table_that_cannot_be_written_fails_the_run_naming_it(self, spec, tmp_path):
        (tmp_path / f"out/settlement-{TABLE}.tsv").mkdir(parents=True)
        done = _run("build-tables", spec, tmp_path / "out", INPUTS, "--threads=2")
        _failed(done, f"settlement-{TABLE}.tsv")

    def test_a_three_letter_ligatures_table_holds_every_text(self, tmp_path):
        """·Tea after ·Pea is in a ligature except before a ·May that forms the longer one, so its own rows are where it stands after another letter. The replay finds a rule for every window of every text."""
        spec = tmp_path / "spec.json"
        spec.write_text(_three_letter_ligature_dump())
        _clean("build-tables", spec, tmp_path / "out", INPUTS, "--threads=1")
        (line,) = _clean(
            "replay-strings", spec, tmp_path / "out", "--configs=default", "--max-length=6"
        ).splitlines()
        assert json.loads(line)["texts"] > 0
        settlement = (tmp_path / f"out/settlement-{TABLE}.tsv").read_text()
        assert any(row.startswith("qsTea\t") for row in settlement.splitlines())


class TestTheStatuses:
    """A caller tells a wrong command line (2), a run that cannot go on (1) and a check that found a fault (3) apart by the status alone."""

    @pytest.mark.parametrize(
        "line",
        [
            "",
            "no-such-verb SPEC",
            "spec-echo",
            "derive-spec",
            "settle-cases SPEC",
            "settle-cases SPEC CASES --timings",
            "guard-sweep SPEC --config=",
            "guard-sweep SPEC --config=ss03+",
            "guard-sweep SPEC --config=default --config=ss03",
            "guard-sweep SPEC --features=ss03",
            "guard-sweep SPEC --no-such-flag",
            "build-tables SPEC OUT",
            "build-tables SPEC OUT --inputs=",
            "build-tables SPEC OUT --inputs=a --inputs=b",
            "build-tables SPEC OUT --inputs=a --features=ss03",
            *(
                f"build-tables SPEC OUT --inputs=s {flags}"
                for flags in (
                    "--configs=default",
                    "--every-set",
                    "--alone=",
                    "--alone=+ss03",
                    "--alone=ss03++ss05",
                    "--alone=ss03+",
                    "--alone=default,default",
                    "--alone=default --alone=ss03",
                    "--threads=+3",
                    "--windows=x --windows=x",
                    "--windows=x --windows=y",
                    "--windows=",
                    "--previous=x",
                    "--previous=x:1 --previous=x:1",
                    "--threads=0",
                    "--no-default-memo-sharing",
                    "--no-verdict-sharing",
                    "--scratch-beside-default=1",
                    "--snapshot-cache-blocks=2",
                    "--no-snapshot-filter",
                    "--no-grouped-sweeps",
                    "--check-grouped-sweeps",
                    *(
                        f"--{memo}-memo-buckets={value}"
                        for memo in ("prospect", "candidates")
                        for value in ("", "0", "4", "12", "+8", "8.0")
                    ),
                    *(
                        f"--{memo}-memo-buckets=8 --{memo}-memo-buckets=8"
                        for memo in ("prospect", "candidates")
                    ),
                    *(f"--trace-memo-buckets={value}" for value in ("", "0", "64", "100", "+128", "128.0")),
                    f"{SMALL_TRACE_CEILING} {SMALL_TRACE_CEILING}",
                )
            ),
            *(
                f"replay-strings SPEC OUT --configs=default --max-length=1 {flag}"
                for flag in (
                    *SMALL_CEILINGS,
                    SMALL_TRACE_CEILING,
                    "--no-trace-memo-skip",
                    "--windows=x",
                    f"--rules={TABLE}",
                )
            ),
            *(f"{verb} SPEC" for verb in ("resolve-kern", "kern-inventory", "ligature-outgoing")),
            *(
                f"{verb} {words}"
                for verb in ("resolve-kern", "kern-inventory", "ligature-outgoing")
                for words in (
                    "SPEC REQUEST REQUEST",
                    "- REQUEST",
                    "SPEC REQUEST --no-such-flag",
                    "SPEC REQUEST --config=default",
                    "SPEC REQUEST --configs=default",
                )
            ),
            *(
                f"{verb} SPEC REQUEST --settle-answers={value}"
                for verb in ("kern-inventory", "ligature-outgoing")
                for value in ("", "-")
            ),
            *(f"resolve-kern SPEC REQUEST {flag}" for flag in ("--cache-stats", "--threads=2")),
            "kern-inventory SPEC REQUEST --threads=2",
            *(
                f"ligature-outgoing SPEC REQUEST {flag}"
                for flag in (
                    "--max-length=4",
                    "--cache-stats",
                    "--threads=0",
                    "--features=ss03",
                    "--inputs=s",
                )
            ),
            "kern-echo",
            "kern-echo REQUEST REQUEST",
        ],
    )
    def test_a_line_that_is_no_use_of_its_verb_reads_and_writes_nothing(self, line, tmp_path):
        """None of the files the lines name exists, so a line that was read would exit 1 for that."""
        verb, *words = line.split(" ") if line else [""]
        words = [str(tmp_path / word.lower()) if word.isupper() else word for word in words]
        done = _run(verb, *words)
        assert (done.returncode, done.stdout) == (USAGE_ERROR, b""), done.stderr
        assert list(tmp_path.iterdir()) == []

    def test_no_arguments_is_a_usage_error(self):
        arguments = [str(ams_program.BINARY)]
        done = kernel_exec._run_kernel(arguments, "no verb", timeout=kernel_exec.TIMEOUT)
        assert (done.returncode, done.stdout) == (USAGE_ERROR, b"")

    def test_a_feature_the_spec_never_mentions_is_a_failed_run_that_names_it(self, spec, tmp_path):
        _failed(_run("build-tables", spec, tmp_path / "out", "--alone=ss05", INPUTS), "ss05")
        _failed(_run("guard-sweep", spec, "--config=ss05"), "ss05")

    def test_a_table_at_fault_is_a_finding_and_a_walk_that_cannot_run_is_not(self, spec, tables, tmp_path):
        """The rule edited is one `default`'s texts reach, so the replay of `default` alone meets it."""
        at = _default_rule_line(tables)

        def wrong(text: str) -> str:
            lines = text.splitlines()
            fields = lines[at].split("\t")
            fields[6] = "qsPea.wrong"
            return "\n".join([*lines[:at], "\t".join(fields), *lines[at + 1 :]]) + "\n"

        def replay(out: Path) -> CompletedProcess:
            return _run("replay-strings", spec, out, "--configs=default", "--max-length=4")

        table = (tables / f"settlement-{TABLE}.tsv").read_text()
        assert replay(tables).returncode == 0
        assert _walk_in_order(tables, tmp_path, table).returncode == 0
        walked = _walk_in_order(tables, tmp_path, wrong(table))
        assert (walked.returncode, walked.stdout) == (FINDING, b"")
        assert b"shipped-order disagreement" in walked.stderr
        faulty = _edited(tables, tmp_path / "wrong", wrong)
        replayed = replay(faulty)
        assert (replayed.returncode, replayed.stdout) == (FINDING, b"")
        assert b"replay disagreement" in replayed.stderr
        assert _walk_in_order(tables, tmp_path, "no table\n\n").returncode == 1
        (faulty / f"settlement-{TABLE}.tsv").unlink()
        _failed(replay(faulty), f"settlement-{TABLE}.tsv")


def _walk_in_order(tables: Path, scratch: Path, order: str, *more: str) -> CompletedProcess:
    """The walk of the table's rows in the order of `order`, a table's text."""
    (scratch / "order.tsv").write_text(order)
    (scratch / "context.tsv").write_text("")
    flags = (
        f"--table={tables / f'settlement-{TABLE}.tsv'}",
        f"--order={scratch / 'order.tsv'}",
        f"--order-rules={len(order.splitlines()) - 2}",
        f"--context={scratch / 'context.tsv'}",
    )
    return _run("replay-emitted", tables / f"windows-{TABLE}.tsv", *flags, *more)


class TestTheSpecVerbs:
    def test_a_derived_spec_is_a_dump_that_reads_back(self, spec, tmp_path):
        derived = _clean("derive-spec", spec)
        assert b'"qsMay@ss03":{"name":"qsMay@ss03"' in derived
        (tmp_path / "derived.json").write_bytes(derived)
        assert _clean("spec-echo", tmp_path / "derived.json") == derived

    def test_a_spec_the_derivation_refuses_says_what_is_gated(self, tmp_path):
        (tmp_path / "gated.json").write_text(_mini_dump(refuse_under="ss03"))
        _failed(_run("derive-spec", tmp_path / "gated.json"), "gated.json", "qsTea", "ss03", "qsMay")

    def test_the_case_replay_reads_its_cases_from_a_file_or_from_stdin(self, spec, tmp_path):
        case = b"edge\t\t\t\t\t\t\t\tqsPea\tqsTea\tedge\tunknown\tunknown"
        (tmp_path / "cases.tsv").write_bytes(case + b"\n")
        traced = _clean("settle-cases", spec, tmp_path / "cases.tsv")
        assert traced.startswith(case + b'\t{"settled":')
        assert _clean("settle-cases", spec, "-", stdin=case + b"\n") == traced

    def test_a_guard_sweep_of_one_configuration_has_the_rows_of_the_whole_sweep(self, tmp_path):
        spec = tmp_path / "spec.json"
        spec.write_text(_outgoing_dump())
        whole = _clean("guard-sweep", spec)
        assert whole
        for token in CONFIGS:
            assert _clean("guard-sweep", spec, f"--config={token}").count(b"\n") == whole.count(b"\n")


# ·May's labels, each with the label of a copy.
MAY_RENAMES: dict[str, str] = {"qsMay": "qsMay.ss03", "qsMay.noentry": "qsMay.ss03.noentry"}


class TestTheShippedOrderWalk:
    @pytest.fixture
    def walk(self, tables, tmp_path):
        """The table's own rules in its own order, written in the labels of a copy of ·May, and the walk of a payload against them with some flags changed."""
        table = tables / f"settlement-{TABLE}.tsv"
        order = table.read_text().splitlines()
        for at in range(2, len(order)):
            fields = order[at].split("\t")
            fields[:7] = [
                " ".join(MAY_RENAMES.get(label) or label for label in field.split(" "))
                for field in fields[:7]
            ]
            order[at] = "\t".join(fields)
        (tmp_path / "order.tsv").write_text("\n".join(order) + "\n")
        (tmp_path / "context.tsv").write_text(
            "".join(f"rename\t{raw}\t{copy}\n" for raw, copy in MAY_RENAMES.items())
        )
        given = {
            "table": table,
            "order": tmp_path / "order.tsv",
            "order-rules": len(order) - 2,
            "context": tmp_path / "context.tsv",
        }

        def run(payload: object, *more: str, stdin: bytes | None = None, **changed: Any) -> CompletedProcess:
            flags = given | {name.replace("_", "-"): value for name, value in changed.items()}
            named = [f"--{name}={value}" for name, value in flags.items() if value is not None]
            return _run("replay-emitted", payload, *named, *more, stdin=stdin)

        return run

    def test_a_tables_own_order_answers_its_rows_from_a_file_from_stdin_and_in_parts(
        self, tables, tmp_path, walk
    ):
        windows = tables / f"windows-{TABLE}.tsv"
        lines = windows.read_text().splitlines()
        done = walk(windows)
        assert (done.returncode, done.stderr) == (0, b"")
        answer = json.loads(done.stdout)
        assert list(answer) == ["rows", "checked_per_member", "open_rows", "continued"]
        assert answer["rows"] == len(lines) - 2
        assert (answer["checked_per_member"], answer["continued"]) == (0, 0) and answer["open_rows"] > 0
        piped = walk("-", "--timings", stdin=windows.read_bytes())
        assert (piped.returncode, piped.stdout) == (0, done.stdout)
        phases = _phases(piped.stderr)
        assert (
            len(phases) == 2
            and phases[0].startswith("replay_emitted")
            and phases[1] == "replay_emitted_total"
        )
        # A base with every other row, and a segment with the rest.
        base, segment = lines[:2] + lines[3::2], [f"+\t{line}" for line in lines[2::2]]
        (tmp_path / "base.tsv").write_text("\n".join(base) + "\n")
        (tmp_path / "segment.tsv").write_text("\n".join(segment) + "\n")
        segments = f"--segments={tmp_path / 'segment.tsv'}:{len(segment)}"
        parted = walk(tmp_path / "base.tsv", f"--base-rows={len(base) - 2}", segments)
        assert (parted.returncode, parted.stdout) == (0, done.stdout), parted.stderr
        _failed(walk(tmp_path / "base.tsv", f"--base-rows={len(base) - 1}", segments), "the base")
        assert walk(tmp_path / "base.tsv", segments).returncode == USAGE_ERROR

    def test_an_order_or_a_context_that_is_not_what_the_line_says_is_refused(self, tables, tmp_path, walk):
        windows = tables / f"windows-{TABLE}.tsv"
        (tmp_path / "stray.tsv").write_text("label\tx\n")
        _failed(walk(windows, context=tmp_path / "stray.tsv"), "stray.tsv", "line 1")
        rules = len((tables / f"settlement-{TABLE}.tsv").read_text().splitlines()) - 2
        _failed(walk(windows, order_rules=rules + 1), "order.tsv", str(rules), str(rules + 1))
        for name in ("context", "order_rules"):
            assert walk(windows, **{name: None}).returncode == USAGE_ERROR
        assert walk(windows, "--no-such-flag").returncode == USAGE_ERROR


def _added(symbols: int, groups: list) -> bytes:
    """What `--answer-groups` puts in place of a replay line's closing brace: `symbols` and `groups`, compact, and the brace."""
    return (
        "," + json.dumps({"symbols": symbols, "groups": groups}, separators=(",", ":"))[1:-1] + "}"
    ).encode()


class TestTheReplay:
    @staticmethod
    def _replay(spec: Path, tables: Path, longest: int, *more: str) -> CompletedProcess:
        return _run("replay-strings", spec, tables, BOTH, f"--max-length={longest}", *more)

    @staticmethod
    def _counts(done: CompletedProcess) -> dict[str, dict[str, Any]]:
        assert (done.returncode, done.stderr) == (0, b"")
        return {line["config"]: line for line in map(json.loads, done.stdout.splitlines())}

    def test_answer_groups_adds_the_families_and_their_places(self, spec, tables):
        """`--answer-groups` adds the alphabet's size and each line's groups: those of the combination's sets first (`ss03` renames ·May), then the one of `--families=`."""
        sets = {"default": [], "ss03": [{"families": ["qsMay"], "positions": [4]}]}
        for families, named_group in (
            ((), []),
            (("--families=qsIt,qsPea",), [{"families": ["qsIt", "qsPea"], "positions": [2, 5]}]),
        ):
            plain = self._replay(spec, tables, 2, *families)
            named = self._replay(spec, tables, 2, *families, "--answer-groups")
            expected = b"".join(
                line[:-2] + _added(6, [*sets[json.loads(line)["config"]], *named_group]) + b"\n"
                for line in plain.stdout.splitlines(keepends=True)
            )
            assert named.stdout == expected

    def test_the_walks_of_each_last_symbol_make_up_the_whole_walk(self, spec, tables):
        """`default` walks every text, and `ss03` those that hold a letter `ss03` changes, skipping the others, so each walks or skips every text ending in the last symbol, and the walks of every last symbol add up to the whole walk."""
        whole = self._counts(self._replay(spec, tables, 3))
        summed = {token: [0, 0] for token in CONFIGS}
        for symbol in (0x20, 0x200C, *(LETTERS[name] for name in FOUR)):
            for token, line in self._counts(self._replay(spec, tables, 3, f"--last=U+{symbol:04X}")).items():
                assert line["texts"] + line["skipped"] == 1 + 6 + 36
                summed[token][0] += line["texts"]
                summed[token][1] += line["skipped"]
        assert summed == {token: [line["texts"], line["skipped"]] for token, line in whole.items()}
        assert whole["default"]["skipped"] == 0 and 0 < whole["ss03"]["texts"] < whole["default"]["texts"]
        _failed(self._replay(spec, tables, 3, "--last=U+0041"), "U+0041")

    def test_a_memo_ceiling_and_a_width_leave_the_texts_alone(self, spec, tables):
        whole = self._counts(self._replay(spec, tables, 4))
        assert self._counts(self._replay(spec, tables, 4, "--threads=8")) == whole
        for token, line in self._counts(self._replay(spec, tables, 4, "--memo-windows=1")).items():
            assert (line["texts"], line["skipped"]) == (whole[token]["texts"], whole[token]["skipped"])
            assert line["windows"] > whole[token]["windows"]

    def test_cache_stats_go_to_stderr_ahead_of_each_phase_and_leave_the_answer_alone(self, spec, tables):
        bare = self._replay(spec, tables, 3)
        counted = self._replay(spec, tables, 3, "--cache-stats")
        assert (counted.returncode, counted.stdout) == (0, bare.stdout)
        lines = counted.stderr.decode().splitlines()
        assert all(line.startswith("[c] ") for line in lines)
        for token in CONFIGS:
            for wanted in (
                "walk_memo len=",
                "side_memo len=",
                "trace_cache len=",
                # The replay's engine keeps no ranking.
                "trace_rankings len=0 ",
                "elimination_text bytes=0",
                "unit=6 walk_memo len=",
                "unit=6 resident_after_release kb=",
                "units count=6",
                "resident_after_walk kb=",
            ):
                assert any(line.startswith(f"[c] {token} {wanted}") for line in lines), wanted
        timed = self._replay(spec, tables, 3, "--cache-stats", "--timings")
        assert timed.stdout == bare.stdout
        lines = timed.stderr.decode().splitlines()
        for token in CONFIGS:
            (clocked,) = (at for at, line in enumerate(lines) if line.startswith(f"[t] replay[{token}] "))
            assert max(at for at, line in enumerate(lines) if line.startswith(f"[c] {token} ")) < clocked
        ceiling = max(self._counts(bare)["default"]["windows"] // 6 // 3, 1)
        released = self._replay(spec, tables, 3, "--cache-stats", f"--memo-windows={ceiling}")
        lines = [
            line.split(" ", 2)[2] for line in released.stderr.decode().splitlines() if "[c] default " in line
        ]
        (releases,) = (int(line.partition("=")[2]) for line in lines if line.startswith("releases count="))
        assert releases >= 1
        for wanted in (
            "walk_memo len=",
            "trace_cache len=",
            "resident_before_release kb=",
            "resident_after_release kb=",
        ):
            assert any(line.startswith(f"release=1 {wanted}") for line in lines), wanted
        held = [
            int(line.partition("walk_memo len=")[2].split(" ")[0])
            for line in lines
            if "walk_memo len=" in line
        ]
        assert held and max(held) <= ceiling


def _certificates(tables: Path) -> list[str]:
    """The table's certificates as `witness-rules` reads them, a line a rule, from its window file's head."""
    return ["\t".join(tokens) for tokens in _head(tables)["certificates"]]


class TestTheWitnessCheck:
    @pytest.fixture
    def flag(self, tables, tmp_path) -> str:
        path = tmp_path / "certificates.tsv"
        path.write_text("".join(f"{line}\n" for line in _certificates(tables)))
        return f"--certificates={path}"

    def test_every_rule_fires_in_its_certificate(self, spec, tables, flag):
        count = len(_certificates(tables))
        assert count > 0
        line = {"rules": count, "witnessed": count, "failures": []}
        wanted = json.dumps(line, separators=(",", ":")).encode() + b"\n"
        assert _clean("witness-rules", spec, tables, flag) == wanted
        timed = _run("witness-rules", spec, tables, flag, "--timings")
        assert timed.stdout == wanted
        phases = _phases(timed.stderr)
        assert len(phases) == 3 and phases[0] == "spec_parse" and phases[2] == "rule_witnesses_total"
        assert phases[1].startswith("rule_witnesses")

    def test_a_certificate_its_rule_does_not_fire_in_is_a_failure_of_the_answer(self, spec, tables, tmp_path):
        lines = _certificates(tables)
        last = len(lines) - 1
        lines[last] = next(line for line in lines if line != lines[last])
        (tmp_path / "poisoned.tsv").write_text("\n".join(lines) + "\n")
        answered = json.loads(
            _clean("witness-rules", spec, tables, f"--certificates={tmp_path / 'poisoned.tsv'}")
        )
        (failure,) = answered["failures"]
        assert f"rule {last} (" in failure and failure.endswith("and never this one")
        assert answered["witnessed"] == last

    def test_a_line_names_one_certificate_file(self, spec, tables, tmp_path, flag):
        _failed(
            _run("witness-rules", spec, tables, f"--certificates={tmp_path / 'absent.tsv'}"), "absent.tsv"
        )
        for words in (
            (),
            (flag, flag),
            (BOTH, flag),
            (flag, "--every-set"),
            (flag, "--threads=2"),
            (flag, "--cache-stats"),
            (flag, "--max-length=2"),
        ):
            assert _run("witness-rules", spec, tables, *words).returncode == USAGE_ERROR


def test_a_table_that_is_not_the_one_the_caller_hashed_is_refused(spec, tables, tmp_path):
    """The change is to a rule's provenance, in which no walk has anything to disagree with, so only the hash tells it."""
    table = (tables / f"settlement-{TABLE}.tsv").read_text()
    (tmp_path / "certificates.tsv").write_text("".join(f"{line}\n" for line in _certificates(tables)))
    certificates = f"--certificates={tmp_path / 'certificates.tsv'}"

    def walks(out: Path, *more: str) -> list[CompletedProcess]:
        return [
            _run("replay-strings", spec, out, "--configs=default", "--max-length=3", *more),
            _run("witness-rules", spec, out, certificates, *more),
            _walk_in_order(out, tmp_path, table, *more),
        ]

    digest = hashlib.sha256(table.encode()).hexdigest()
    hashed = f"--settlement-sha256={digest}"
    assert [done.returncode for done in walks(tables, hashed)] == [0, 0, 0]
    edited = _edited(tables, tmp_path / "edited", lambda text: text.removesuffix("\n") + "edited\n")
    assert [done.returncode for done in walks(edited)] == [0, 0, 0]
    for done in walks(edited, hashed):
        _failed(done, f"settlement-{TABLE}.tsv", "SHA-256")
    for refused in (
        (hashed, hashed),
        (f"--settlement-sha256=default={digest}",),
        ("--settlement-sha256=0123",),
        ("--settlement-sha256=",),
        (f"--settlement-sha256={digest.upper()}",),
    ):
        assert [done.returncode for done in walks(tables, *refused)] == [USAGE_ERROR] * 3, refused


# The kern verbs' spec and requests.

KERN_LETTERS = {"qsIt": "sole", "qsNo": "loop", "qsTea": "full"}


def _kern_dump() -> str:
    """·It, ·No and ·Tea, each with one stance that joins nothing, and two overlays, `ss12` and `ss10`."""
    runes = [_rune(name, _stance(stance), codepoint=LETTERS[name]) for name, stance in KERN_LETTERS.items()]
    features = {
        name: {"kind": kind, "description": "", "overlay": overlay}
        for name, kind, overlay in (
            ("ss03", "capability", None),
            ("ss12", "taste", "isolated"),
            ("ss10", "taste", "isolated"),
        )
    }
    return _dump(runes, KERN_LETTERS, features=features, classes={"shorts": ["qsIt"]}, namer_dot=True)


def _glyph(name: str) -> dict[str, Any]:
    fields = dict.fromkeys(("entry", "exit", "entry_curs_only", "advance_width", "exit_ink_y"))
    rest = {"convention_exempt": [], "safety_checks": [], "provenance": ""}
    return {"name": name, "bitmap": ["#"], "y_offset": 0, **fields, **rest}


def _kern_cell(rune: str, entry: str | None, exit_: str | None, label: str) -> dict[str, Any]:
    return {"cell": [rune, KERN_LETTERS[rune], entry, exit_, []], "record": _glyph(label)}


def _kerned(rune: str, before: str) -> dict[str, Any]:
    """A record that brings a letter a pixel nearer to the one before which it stands."""
    right = {"family": [before], "klass": None, "stance": None, "exit": None, "bitmap": None}
    own = dict.fromkeys(("stance", "entry", "bitmap", "why"))
    path = [f"glyph_data/runes/{rune}.yaml", "kern[0]"]
    return {"rune": rune, "right": right | {"except_": [], "glyph": []}, "by": -1, **own, "provenance": path}


BESIDE = {
    f"{boundary}_{side}": [label]
    for boundary in ("zwnj", "edge", "namer_dot")
    for side, label in (("before", "qsIt"), ("after", "qsTea"))
}

# A join row's `under` mask with every combination of the sets `ss03` bit set.
EVERY = 3

A_ROW_IS_A_BREAK = (
    "a row is a break exactly when its left cell has no live exit and its right cell has no live entry"
)


class Kern:
    """A spec on disk, and the requests over it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.spec = root / "spec.json"
        self.spec.write_text(_kern_dump())

    def joins(
        self,
        *rows: tuple[str, str, str],
        sets: Sequence[str] = ("ss03",),
        under: int = EVERY,
        config: str = TABLE,
        name: str | None = None,
    ) -> Path:
        """Writes a join table of the sets `sets` with `rows`, each reached under the combinations of `under`."""
        path = self.root / (name or f"joins-{config}.tsv")
        lines = [
            f"# join table, config {config}, sets {','.join(sets)}",
            "left\tright\tjunction\textension\tunder",
        ]
        path.write_text("\n".join(lines + ["\t".join((*row, "0", f"{under:x}")) for row in rows]) + "\n")
        return path

    def request(
        self,
        name: str,
        joins: Path,
        *,
        configs: Sequence[str] = CONFIGS,
        sets: Sequence[str] = ("ss03",),
        records: Sequence[dict[str, Any]] = (),
        cells: Sequence[dict[str, Any]] = (),
        words: Sequence[Sequence[int]] | None = None,
    ) -> Path:
        """Writes a request with ·It alone, entered and exiting, ·No and ·Tea as its cells, the period as its one kern glyph, the reported combinations `configs`, the join table `joins` of the sets `sets` with `BESIDE` beside it under every combination, and, where `words` is given, an inventory section over them."""
        every = (1 << (1 << len(sets))) - 1
        blocks = {
            rune: {"records": list(records) if rune == "qsIt" else [], "inherits": {}}
            for rune in KERN_LETTERS
        }
        period = {"name": "period", "record": _glyph("period"), "kern": {"records": [], "inherits": {}}}
        inventory = (
            None
            if words is None
            else {
                "words": [list(word) for word in words],
                "marks": {"period": 0x2E},
                "stamp": {"tables": "tables-1", "manual": "manual-1"},
            }
        )
        document = {
            "format": "ams-kern-request/2",
            "kern": {
                "narrowed": False,
                "runes": blocks,
                "kern_glyphs": {"period": period},
                "kern_groups": {},
            },
            "cells": [
                _kern_cell("qsIt", None, None, "qsIt"),
                _kern_cell("qsIt", "baseline", None, "qsIt.en"),
                _kern_cell("qsIt", None, "baseline", "qsIt.ex"),
                _kern_cell("qsNo", None, None, "qsNo"),
                _kern_cell("qsTea", None, None, "qsTea"),
                *cells,
            ],
            "realized": [],
            "configs": list(configs),
            "table": {
                "joins": str(joins),
                "beside": BESIDE,
                "combinations": {
                    "sets": list(sets),
                    "beside": {key: [every] * len(labels) for key, labels in BESIDE.items()},
                },
            },
            "ss10": [["qsTea.ss10", 4]],
            "inventory": inventory,
        }
        path = self.root / name
        path.write_text(json.dumps(document, separators=(",", ":")))
        return path

    def canned(
        self, name: str, answers: Mapping[tuple[int, ...], Sequence[str]], unlisted: str = "refused"
    ) -> str:
        """Writes the answers for some texts, each a list of letters that settle alone, and returns the flag that names them."""
        entries = [
            [None, list(text), [[rune, KERN_LETTERS[rune], None, None, []] for rune in runes]]
            for text, runes in answers.items()
        ]
        path = self.root / name
        path.write_text(
            json.dumps({"format": "ams-settle-answers/1", "unlisted": unlisted, "answers": entries})
        )
        return f"--settle-answers={path}"


@pytest.fixture
def kern(tmp_path) -> Kern:
    return Kern(tmp_path)


class TestTheKernVerbs:
    def test_an_echo_writes_the_request_back_byte_for_byte(self, kern):
        request = kern.request("request.json", kern.joins())
        assert _clean("kern-echo", request) == request.read_bytes() + b"\n"
        (kern.root / "malformed.json").write_text('{"format":"ams-kern-request/2"}')
        _failed(_run("kern-echo", kern.root / "malformed.json"), "malformed.json")

    def test_a_resolution_answers_its_breaks_sides_and_pairs(self, kern):
        joins = kern.joins(("qsIt", "qsTea", "break"))
        request = kern.request("request.json", joins, records=[_kerned("qsIt", "qsTea")])
        resolved = _clean("resolve-kern", kern.spec, request)
        assert resolved.count(b"\n") == 1 and resolved.endswith(b"\n")
        answer = json.loads(resolved)
        assert list(answer) == ["configs", "sets", "breaks", "sides", "leading", "following", "pairs"]
        (pair,) = (pair for pair in answer["pairs"] if pair[2] == -1)
        assert pair[3] == [[0, False]]
        assert answer["sides"][pair[0]] == ["qsIt", "leading", None, None, None, False]
        assert answer["sides"][pair[1]] == ["qsTea", "following", None, None, None, False]
        assert answer["leading"][0] == [0, pair[0]]
        assert _clean("resolve-kern", kern.spec, "-", stdin=request.read_bytes()) == resolved
        timed = _run("resolve-kern", kern.spec, request, "--timings")
        assert timed.stdout == resolved
        assert _phases(timed.stderr) == [
            "spec_parse",
            "kern_request",
            "kern_breaks",
            "kern_resolve",
            "resolve_kern_total",
        ]

    def test_records_that_match_nothing_and_rows_that_cannot_be_are_answers(self, kern):
        joins = kern.joins(("qsIt", "qsTea", "break"))
        request = kern.request("request.json", joins, records=[_kerned("qsIt", "qsNo")])
        assert json.loads(_clean("resolve-kern", kern.spec, request)) == {
            "configs": [*CONFIGS, TABLE, "ss10", "ss12"],
            "issues": [
                [
                    "E-KERN-UNMATCHED",
                    "glyph_data/runes/qsIt.yaml:kern[0] {right: {family: qsNo}, by: -1} matches no break in any configuration: every pair it names joins, or the two never meet; remove it or correct what it names",
                ]
            ],
        }
        broken = kern.joins(("qsIt.ex", "qsNo", "break"))
        request = kern.request("request.json", broken, records=[_kerned("qsIt", "qsTea")])
        (internal,) = json.loads(_clean("resolve-kern", kern.spec, request)).values()
        assert f"join row qsIt.ex\tqsNo\tbreak: {A_ROW_IS_A_BREAK}" in internal

    def test_a_resolution_answers_the_breaks_of_each_reported_combination_and_of_the_table(self, kern):
        """A row the table reaches under both combinations is a break of `default`, of `ss03` and of the table, and a row reached under `ss03` alone of `ss03` and the table. The same pair also meets across a ZWNJ under every combination (`BESIDE`), and the merged break lists its configurations in the order they are first met: the join row's, then `default` from the ZWNJ."""
        whole = kern.joins(("qsIt", "qsTea", "break"))
        answer = json.loads(_clean("resolve-kern", kern.spec, kern.request("request.json", whole)))
        assert answer["configs"] == [*CONFIGS, TABLE, "ss10", "ss12"]
        sets, breaks = answer["sets"], answer["breaks"]
        assert sets[:2] == [[], [0, 1, 2]] and breaks[0] == [0, 4, 1]
        assert all(len(row) == 3 for row in breaks)
        # ·Tea's ss10 copy meets itself under the overlay, and ·It meets the period, cell 5, before the run edge.
        assert any(row[:2] == [4, 4] and 3 in sets[row[2]] for row in breaks)
        assert any(row[:2] == [0, 5] for row in breaks)
        narrow = kern.joins(("qsIt", "qsTea", "break"), under=2, name="narrow.tsv")
        answer = json.loads(_clean("resolve-kern", kern.spec, kern.request("narrow.json", narrow)))
        (row,) = (row for row in answer["breaks"] if row[:2] == [0, 4])
        assert answer["sets"][row[2]] == [1, 2, 0]

    def test_a_resolution_that_cannot_read_an_input_names_it(self, kern):
        joins = kern.joins()
        fine = kern.request("request.json", joins)
        _clean("resolve-kern", kern.spec, fine)
        _failed(_run("resolve-kern", kern.root / "absent-spec.json", fine), "absent-spec.json")
        (kern.root / "malformed.json").write_text("{}")
        (kern.root / "broken.tsv").write_text(f"# join table, config {TABLE}, sets ss03\nleft\tright\n")
        alone = kern.joins(sets=(), under=1, config="default")
        unset = kern.joins(sets=(), under=1, name="unset.tsv")
        top = _kern_cell("qsNo", "top", None, "qsNo.top")
        for request, *named in (
            (kern.root / "absent-request.json", "absent-request.json"),
            (kern.root / "malformed.json", "malformed.json", "format"),
            (kern.request("a.json", kern.root / "absent.tsv"), "absent.tsv"),
            (kern.request("b.json", kern.root / "broken.tsv"), "broken.tsv"),
            (kern.request("c.json", alone, sets=(), configs=["default"]), "joins-default.tsv", "default"),
            (kern.request("u.json", unset), "unset.tsv", "ss03"),
            (kern.request("d.json", joins, cells=[top]), "d.json", "top"),
            (kern.request("e.json", joins, words=[]), "e.json", "inventory"),
        ):
            _failed(_run("resolve-kern", kern.spec, request), *named)

    def test_an_inventory_answers_a_summary_and_the_document(self, kern):
        joins = kern.joins(("qsIt", "qsTea", "break"))
        text = (LETTERS["qsIt"], LETTERS["qsTea"])
        request = kern.request("request.json", joins, configs=["default"], words=[text])
        canned = kern.canned("answers.json", {text: ["qsIt", "qsTea"]})

        def read(stdout: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
            summary, document, rest = stdout.decode().split("\n")
            assert rest == ""
            return json.loads(summary), json.loads(document)

        built = _clean("kern-inventory", kern.spec, request, canned)
        summary, document = read(built)
        assert (summary["pairs"], summary["texts"]) == (len(document["pairs"]), len(document["texts"]))
        assert summary["sources"]["manual"] == 1 and {"bare", "ss10"} <= summary["sources"].keys()
        assert document["format"] == "ams-kern-inventory/1"
        assert document["stamp"] == {"tables": "tables-1", "manual": "manual-1"}
        assert document["configs"] == ["default", "ss10", "ss12"]
        assert [rune["label"] for rune in document["runes"]] == ["·Tea", "·No", "·It", "."]
        assert '"label":"·Tea"' in built.decode()
        assert document["texts"][0]["notation"] == "·It | ·Tea"
        assert _clean("kern-inventory", kern.spec, "-", canned, stdin=request.read_bytes()) == built
        walked = _clean("kern-inventory", kern.spec, request)
        walked_summary, walked_document = read(walked)
        assert walked_document["texts"][0] == document["texts"][0] and walked_summary["settled"] > 1
        timed = _run("kern-inventory", kern.spec, request, canned, "--timings")
        assert timed.stdout == built
        assert _phases(timed.stderr) == [
            "spec_parse",
            "kern_request",
            "kern_breaks",
            "kern_resolve",
            "inventory_settle",
            "inventory_ladder",
            "inventory_document",
            "kern_inventory_total",
        ]
        counted = _run("kern-inventory", kern.spec, request, "--cache-stats")
        assert counted.stdout == walked and b"[c] default walk_memo " in counted.stderr

    def test_an_inventory_answers_a_break_no_pair_holds_and_a_resolutions_faults(self, kern):
        joins = kern.joins(("qsIt", "qsTea", "break"))
        text = (LETTERS["qsNo"], LETTERS["qsTea"])
        canned = kern.canned("answers.json", {text: ["qsNo", "qsTea"]})

        def answered(request: Path) -> dict[str, Any]:
            return json.loads(_clean("kern-inventory", kern.spec, request, canned))

        assert answered(kern.request("request.json", joins, configs=["default"], words=[text])) == {
            "inventory_error": "E666:E652 breaks between qsNo.loop and qsTea.full under default, which no facing pair holds"
        }
        unmatched = kern.request("request.json", joins, records=[_kerned("qsIt", "qsNo")], words=[])
        assert answered(unmatched)["issues"][0][0] == "E-KERN-UNMATCHED"
        broken = kern.joins(("qsIt.ex", "qsNo", "break"))
        assert A_ROW_IS_A_BREAK in answered(kern.request("request.json", broken, words=[]))["internal"]

    def test_an_inventory_types_a_kern_glyph_with_its_mark_and_nothing_without_a_code_point(self, kern):
        request = kern.request("request.json", kern.joins(("qsIt", "qsTea", "break")), words=[])
        _summary, line = _clean("kern-inventory", kern.spec, request).splitlines()
        period = json.loads(line)["runes"][-1]
        assert period == {"name": "period", "label": ".", "letters": [0x2E], "glyph": True}
        unmarked = json.loads(request.read_text())
        unmarked["inventory"]["marks"] = {}
        (kern.root / "unmarked.json").write_text(json.dumps(unmarked))
        _failed(
            _run("kern-inventory", kern.spec, kern.root / "unmarked.json"), "unmarked.json", "marks", "period"
        )
        untyped = json.loads(kern.spec.read_text())
        for rune in untyped["runes"].values():
            rune["codepoint"] = None
        (kern.root / "untyped.json").write_text(json.dumps(untyped))
        assert json.loads(_clean("kern-inventory", kern.root / "untyped.json", request)) == {
            "inventory_error": "qsTea has no code point, so no text can be typed with it"
        }

    def test_an_inventory_that_cannot_read_an_input_names_it(self, kern):
        joins = kern.joins()
        request = kern.request("request.json", joins, words=[])
        canned = kern.canned("answers.json", {})
        _clean("kern-inventory", kern.spec, request, canned)
        (kern.root / "malformed.json").write_text('{"format":"ams-settle-answers/1"}')
        for path, flag, named in (
            (kern.request("plain.json", joins), canned, "plain.json"),
            (request, f"--settle-answers={kern.root / 'absent.json'}", "absent.json"),
            (request, f"--settle-answers={kern.root / 'malformed.json'}", "malformed.json"),
            (request, kern.canned("strict.json", {}, unlisted="error"), "strict.json"),
        ):
            _failed(_run("kern-inventory", kern.spec, path, flag), named)


def _outgoing_dump(policy: Mapping[str, Any] | None = None) -> str:
    """·Pea and ·Tea with a ligature of the two, whose stances `joined` and `wide` exit at the baseline as ·Tea's `hook` does. ·May enters at the baseline, and ·It at both heights."""
    low = _rows("baseline")
    runes = [
        _rune("qsPea", _stance("stroke", exits=_rows("x-height"))),
        _rune("qsTea", _stance("hook", _rows("x-height"), low)),
        _rune("qsMay", _stance("bare", low)),
        _rune("qsIt", _stance("both", _rows("baseline", "x-height"))),
        _rune(
            "qsPea_qsTea",
            _stance("joined", exits=low),
            _stance("wide", exits=low),
            sequence=["qsPea", "qsTea"],
            policy=policy,
        ),
    ]
    features = {"ss03": {"kind": "capability", "description": "", "overlay": None}}
    ligatures = {"qsPea_qsTea": ["qsPea", "qsTea"]}
    return _dump(runes, FOUR, ligatures=ligatures, features=features, classes=HALVES)


def _outgoing_request(configs: Sequence[str], stances: Sequence[str]) -> bytes:
    mappings = [
        {"ligature": "qsPea_qsTea", "stance": stance, "source": None, "exceptions": [], "replacements": {}}
        for stance in stances
    ]
    document = {"format": "ams-outgoing-request/1", "configs": list(configs), "mappings": mappings}
    return json.dumps(document).encode()


# Where the outgoing checks below fall, save for the stance, the configuration and the letters after.
OUTGOING_PLACE = {"ligature": "qsPea_qsTea", "source": "qsTea", "source_stance": "hook", "left": "edge"}


class TestTheLigatureOutgoingCheck:
    @staticmethod
    def _check(root: Path, policy: Mapping[str, Any] | None, request: bytes, *more: str) -> CompletedProcess:
        (root / "spec.json").write_text(_outgoing_dump(policy))
        (root / "request.json").write_bytes(request)
        return _run("ligature-outgoing", root / "spec.json", root / "request.json", *more)

    def _first(self, root: Path, policy: Mapping[str, Any]) -> bytes:
        """The one answer, at one thread and at four, of the check of two stances under two configurations."""
        request = _outgoing_request(CONFIGS, ("joined", "wide"))
        lines = set()
        for width in ("--threads=1", "--threads=4"):
            done = self._check(root, policy, request, width)
            assert (done.returncode, done.stderr) == (0, b"")
            lines.add(done.stdout)
        (line,) = lines
        return line

    def test_a_clean_check_answers_its_counts_at_any_width_from_a_file_or_stdin(self, tmp_path):
        """Two mappings under two configurations, each over 81 windows after four lefts."""
        request, wanted = _outgoing_request(CONFIGS, ("joined", "wide")), b'{"mappings":2,"windows":1296}\n'
        for width in ("--threads=1", "--threads=8"):
            done = self._check(tmp_path, None, request, width)
            assert (done.returncode, done.stdout, done.stderr) == (0, wanted, b"")
        assert _clean("ligature-outgoing", tmp_path / "spec.json", "-", stdin=request) == wanted

    def test_the_first_mismatch_and_the_first_refusal_are_answered_at_any_width(self, tmp_path):
        """The order is mapping by mapping and then configuration by configuration: `joined` loses its join before ·May under `ss03` alone, and `wide` under both, which comes after it."""
        refusals = [
            _record("refuse", _before("qsMay", feature), stance=stance, exit="baseline")
            for stance, feature in (("joined", "ss03"), ("wide", None))
        ]
        right = ["qsMay", "qsPea", "edge", "edge"]
        assert json.loads(self._first(tmp_path, {"refuse": refusals})) == {
            "mismatch": OUTGOING_PLACE
            | {"stance": "joined", "config": "ss03", "right": right, "expected": "baseline", "actual": None}
        }
        torn = [
            _record(
                "prefer",
                _before("qsMay", "ss03"),
                stance="wide",
                cell={"exit": cell},
                over={"exit": over},
                mode="absolute",
                provenance=["qsPea_qsTea.yaml", f"policy.prefer[{at}]"],
            )
            for at, (cell, over) in enumerate((("none", "baseline"), ("baseline", "none")))
        ]
        refused = json.loads(self._first(tmp_path, {"prefer": torn}))["refusal"]
        assert refused.pop("message")
        assert refused == OUTGOING_PLACE | {
            "stance": "wide",
            "config": "ss03",
            "right": right,
            "projection": "actual",
            "bucket": "E-AMBIGUOUS",
        }

    def test_canned_answers_stand_in_for_the_engine(self, tmp_path):
        canned = json.dumps({"raise": "E-INCOMPARABLE", "message": "canned"})
        document = {"format": "ams-outgoing-answers/1", "answers": [[[[canned] * (81 * 4), None]]]}
        (tmp_path / "answers.json").write_text(json.dumps(document))
        flag = f"--settle-answers={tmp_path / 'answers.json'}"
        done = self._check(tmp_path, None, _outgoing_request(("default",), ("joined",)), flag)
        assert (done.returncode, done.stderr) == (0, b"")
        assert json.loads(done.stdout)["refusal"] == OUTGOING_PLACE | {
            "stance": "joined",
            "config": "default",
            "right": ["qsPea", "qsPea", "edge", "edge"],
            "projection": "actual",
            "bucket": "E-INCOMPARABLE",
            "message": "canned",
        }

    def test_a_timed_check_names_its_phases(self, tmp_path):
        done = self._check(tmp_path, None, _outgoing_request(("default",), ("joined",)), "--timings")
        assert (done.returncode, done.stdout) == (0, b'{"mappings":1,"windows":324}\n')
        assert _phases(done.stderr) == [
            "spec_parse",
            "outgoing_request",
            "outgoing_check",
            "ligature_outgoing_total",
        ]

    def test_a_check_that_cannot_read_an_input_names_it(self, tmp_path):
        (tmp_path / "answers.json").write_text('{"format":"ams-outgoing-answers/1","answers":[]}')
        fine = _outgoing_request(("default",), ("joined",))
        for request, flags, *named in (
            (b"{}", (), "request.json"),
            (_outgoing_request(("default",), ("half",)), (), "request.json", "half"),
            (_outgoing_request(("ss03+default",), ("joined",)), (), "request.json", "ss03+default"),
            (fine, (f"--settle-answers={tmp_path / 'answers.json'}",), "answers.json", "joined"),
            (fine, (f"--settle-answers={tmp_path / 'absent.json'}",), "absent.json"),
        ):
            _failed(self._check(tmp_path, None, request, *flags), *named)
