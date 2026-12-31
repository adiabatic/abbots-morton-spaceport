"""Runs of the `ams sweep` commands over the case folders of `engine/sweep-blood/fixtures/runs/` (`engine/fixtures/sweep_commands.py`), each held to the `expect` written by hand for what it is for.

Each case is run in order, a run that goes on in the folder of the run before it after that run, with the release binary, and each run's `expect` is read so:

- `status`, the exit status;
- `refused`, a phrase of what it writes to standard error, which it then has to have written, and nothing to standard output; `told`, phrases standard error holds; without either, a run that passes writes nothing to standard error;
- `printed`, phrases of standard output, and `unprinted`, phrases it does not hold; `answer`, members of standard output read as JSON, each by a path of keys and list positions split at `/`, with the value it has, `lengths`, the number of members of a list or mapping there, by its path, and `keys`, the keys of a mapping there, in any order;
- `wrote`, the files it writes or changes, and `gone`, the files it deletes, each a list of `fnmatch` patterns of paths from the run's folder that has to match those files and no others (none, where it is left out);
- `files`, members of JSON files the run's folder holds after it, by path and then as `answer`'s; `units`, the units of a shard of the review corpus there (a JSON list of units), by an `fnmatch` pattern of their `row_key`, where every unit has to match a pattern and every pattern a unit, and each pattern holds members that every unit it matches has, as `answer`'s, `@count`, how many units it matches, and `@phrases`, by a path, phrases the text there holds in every unit it matches; `texts`, phrases of text files there; `contents`, the whole text of a text file there, where `@LENGTH:<path>@` stands for the length in bytes of the file at `<path>` in the run's folder after the run; `same`, files whose bytes after the run are those of another file before it.

The session builds are made once a run (`build_once`): `sweep-mini` (`engine/fixtures/sweep_cases.py`), `sweep-commands` and `sweep-corpora` (`engine/fixtures/sweep_corpora.py`). A case's runs depend on each other, so each case is one test. Tests below the case runs state what the cases' answers hold beyond `expect`, by computing it apart from the binary: that the candidate scan of `corpus-letters/` shapes more texts with two texts of context than with one, that a glyph of `corpus-rules/` moved only up or down does not draw alike, that the outline numbers `check-texts` gives in `checks/` are shared exactly by glyphs that draw alike, a snapshot's digest from its record, the texts `shape` gives against uharfbuzz over the same font, the plans `sweep-run --plan` gives of the mini build's sweeps (`sweep_commands.plan_runs`) against the texts each configuration has, and what the case `combinations/` finds and reviews against how uharfbuzz shapes its two builds' fonts, which then goes on to the review's state and the accept, whose verdicts name the units its corpus holds.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from engine.fixtures import program_runs, sweep_cases, sweep_commands, sweep_corpora
from engine.tools import ams_program, cycle_timings

# Every case folder, by name.
CASE_NAMES = sorted(path.parent.name for path in sweep_commands.CASES.glob("*/runs.json"))
# What a JSON path of `expect` is split at.
SEPARATOR = "/"
# What `contents` writes in place of the length of a file of the run's folder.
LENGTH = re.compile(r"@LENGTH:([^@]+)@")


@pytest.fixture(scope="session")
def builds(build_once) -> Path:
    """The folder that holds the session builds `sweep-mini`, `sweep-commands` and `sweep-corpora`, made once a run."""
    mini = build_once(sweep_cases.NAME, sweep_cases.build_into)
    commands = build_once(sweep_commands.NAME, sweep_commands.build_into)
    corpora = build_once(sweep_corpora.NAME, sweep_corpora.build_into)
    assert mini.parent == commands.parent == corpora.parent
    return mini.parent


@pytest.fixture(scope="session")
def binary() -> Path:
    """The release build of the program, built from this checkout's sources."""

    ams_program.ensure_built()
    return ams_program.BINARY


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


def _held_units(label: str, units: list, patterns: dict) -> None:
    """Hold the units of a corpus shard to `patterns`, as the module docstring says of `units`."""
    keys = [unit["row_key"] for unit in units]
    _matched(f"{label}: the units", keys, list(patterns))
    for pattern, members in patterns.items():
        matched = [unit for unit in units if fnmatch.fnmatchcase(unit["row_key"], pattern)]
        for path, value in members.items():
            if path == "@count":
                assert len(matched) == value, f"{label}: {pattern}: {len(matched)} units"
                continue
            if path == "@phrases":
                for unit in matched:
                    for text_path, phrases in value.items():
                        for phrase in phrases:
                            assert phrase in member(
                                unit, text_path
                            ), f"{label}: {unit['row_key']}: {text_path}: {phrase!r}"
                continue
            for unit in matched:
                assert (
                    member(unit, path) == value
                ), f"{label}: {unit['row_key']}: {path}: {member(unit, path)!r}"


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
        done.append(execute(run, at, binary))
    return done


def execute(run, at: Path, binary: Path) -> Ran:
    """Run `run` in its folder `at`, whose files are laid, and check it against its `expect`."""
    before = _tree(at)
    place_of = str(at)
    finished = subprocess.run(
        [
            str(binary),
            run.program,
            *(argument.replace(program_runs.AT, place_of) for argument in run.arguments),
        ],
        input=run.input.replace(program_runs.AT, place_of).encode(errors="surrogateescape"),
        capture_output=True,
        timeout=300,
        env={**os.environ, cycle_timings.OUTPUT_COUNTS_ENV: str(at / "counts.tsv")},
    )
    out = finished.stdout.decode(errors="replace").replace(place_of, program_runs.AT)
    err = finished.stderr.decode(errors="replace").replace(place_of, program_runs.AT)
    ran = Ran(run, at, finished.returncode, out, err, before, _tree(at))
    check(ran)
    return ran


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
    for name, patterns in expect.get("units", {}).items():
        assert name in ran.after, f"{label}: no {name}"
        _held_units(f"{label}: {name}", ran.file(name), patterns)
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
    """Each run of `shape` that passes gives, line for line, each text's glyph ids, clusters, advances and offsets as uharfbuzz shapes them over the same font with the same sets on and the kerning on or off (`engine/test_shaper.py`'s `Shaper`), which shares no code with the program's HarfBuzz binding. ·It kerns a pixel tighter before ·Pea, so the kerned answer and the one without the kerning differ."""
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


def test_the_candidate_scan_shapes_more_texts_with_more_context(builds, binary, tmp_path):
    """The case `corpus-letters/` builds the corpus of one font edit with one text of context and then with two: the candidate scan shapes some texts with one, and more with two, which puts more letters around each changed one. The counts are not stated, since they follow from how the scan enumerates its texts and not from what the run is for."""
    done = {
        ran.run.name.rpartition("/")[2]: ran for ran in run_case("corpus-letters", builds, binary, tmp_path)
    }
    one, two = (
        done[name].answer()["texts"]
        for name in (
            "·It's baseline exit after a live entry is extended by two, in small batches with one text of context",
            "the same with two texts of context, whose candidates hold a lesser text for a join of ·May entered at the baseline",
        )
    )
    assert 0 < one < two, (one, two)


def _alike_cluster(row_key: str) -> str:
    """The cluster that a unit whose ink is alike in both fonts under every configuration, and whose runs are as wide, has (`cluster_id` of engine/sweep-blood/review_fragment.blood): `c-` and the first eight hexadecimal digits of the SHA-1 of the Python `repr` of the tuple of its one delta digest, which is `d-` and the first twelve digits of the SHA-1 of the identity delta's `repr`, `((), (), 0)`, then a space and the unit's label. A test that requires a unit to have some other cluster also requires a unit with its ink alike to have this one, so that a change of the format fails it."""
    digest = f"d-{hashlib.sha1(b'((), (), 0)').hexdigest()[:12]} {row_key}"
    return f"c-{hashlib.sha1(repr((digest,)).encode()).hexdigest()[:8]}"


def _placed_shape(font, name: str):
    """The outline of glyph `name` of `font`, the pen calls fontTools records (`Shaper.outline_signature`), moved so that its least X and least Y are 0, with how far it is moved, as the module docstring of engine/sweep-blood/review_ink.blood defines a shape; None where it draws nothing."""
    calls = font.outline_signature(name)
    if not calls:
        return None
    points = [point for _, arguments in calls for point in arguments]
    left = min((x for x, _ in points), default=0)
    bottom = min((y for _, y in points), default=0)
    shape = tuple(
        (operator, tuple((x - left, y - bottom) for x, y in arguments)) for operator, arguments in calls
    )
    return shape, left, bottom


def _ink(font, text: str, features: frozenset[str], kern: bool) -> tuple[list, int]:
    """Where `font` puts ink for `text`, each glyph that draws by its shape and the place of that shape, sorted, and how wide the run is."""
    pen, out = 0, []
    for glyph in font.shape(text, features, kern):
        placed = _placed_shape(font, glyph["name"])
        if placed is not None:
            shape, left, bottom = placed
            out.append((shape, pen + glyph["x_offset"] + left, glyph["y_offset"] + bottom))
        pen += glyph["x_advance"]
    return sorted(out), pen


def test_a_glyph_moved_only_up_or_down_does_not_draw_alike(builds, binary, tmp_path):
    """The case `corpus-rules/`: apart from the binary, through uharfbuzz over the two fonts a run of the corpus writes (`engine/test_shaper.py`'s `Shaper`), each unit of the glyph shard with a text that puts some ink elsewhere, by shape or by place, under one of its configurations has a cluster other than the one it has with its ink alike (`_alike_cluster`), and each unit with a cluster whose ink is alike and whose runs are as wide under all of them has that one. Among the first are the space before the middle dot and the middle dot before ·It, where under every configuration the same shapes are in the same places across and the dot is a pixel higher or lower: an ink comparison that reads the places across and not up would draw them alike. Among the second is the new variation sequence of ·Tea, which draws ·Tea as the bare letter does."""
    from engine.test_shaper import Shaper

    checked, alike, upright = [], [], {}
    for place, ran in enumerate(run_case("corpus-rules", builds, binary, tmp_path)):
        if "out/units/glyphs.json" not in ran.after:
            continue
        fonts = []
        for side in ("before", "after"):
            path = tmp_path / f"{place}-{side}.otf"
            path.write_bytes(ran.after[f"out/fonts/{side}.otf"])
            fonts.append(Shaper(path))
        for unit in ran.file("out/units/glyphs.json"):
            if unit["codepoints"] is None:
                continue
            text = "".join(chr(int(point, 16)) for point in unit["codepoints"].split(":"))
            inks = [
                tuple(
                    _ink(font, text, frozenset(config.split("+")) - {"default"}, unit["kerning"])
                    for font in fonts
                )
                for config in unit["configs"]
            ]
            if all(before == after for before, after in inks):
                if unit.get("cluster") is not None:
                    assert unit["cluster"] == _alike_cluster(unit["row_key"]), (ran.run.name, unit["row_key"])
                    alike.append(unit["row_key"])
            elif any(before[0] != after[0] for before, after in inks):
                assert unit["cluster"] != _alike_cluster(unit["row_key"]), (ran.run.name, unit["row_key"])
                checked.append(unit["row_key"])
                upright[unit["row_key"]] = all(
                    [(shape, x) for shape, x, _ in before[0]] == [(shape, x) for shape, x, _ in after[0]]
                    for before, after in inks
                )
    for start in ("glyph pairs U+0020+00B7:", "glyph contexts U+0020+00B7+E670:"):
        moved = [row_key for row_key in checked if row_key.startswith(start)]
        assert moved and all(upright[row_key] for row_key in moved), (start, upright)
    assert any(row_key.startswith("glyph at U+E652 U+FE00: none -> ") for row_key in alike), alike


def test_check_texts_numbers_two_glyphs_alike_exactly_when_they_draw_alike(builds, binary, tmp_path):
    """The run `texts` of the case `checks/` gives each glyph its texts meet an outline number. Apart from the binary, two of them share a number exactly when fontTools records the same pen calls as it draws them (`engine/test_shaper.py`'s `Shaper`). The texts hold two glyphs that draw alike, and two that are drawn with the same pen commands at other points, which have to have numbers of their own."""
    from engine.test_shaper import Shaper

    (ran,) = (ran for ran in run_case("checks", builds, binary, tmp_path) if ran.run.name.endswith("/texts"))
    path = tmp_path / "checked.otf"
    path.write_bytes(ran.after["f.otf"])
    font = Shaper(path)
    numbers = {name: glyph["outline"] for name, glyph in ran.answer()["glyphs"].items()}
    pairs = [(a, b) for a in numbers for b in numbers if a < b]
    for a, b in pairs:
        assert (numbers[a] == numbers[b]) == (font.outline_signature(a) == font.outline_signature(b)), (a, b)

    def commands(name):
        return [operator for operator, _ in font.outline_signature(name)]

    assert any(numbers[a] == numbers[b] for a, b in pairs), numbers
    assert any(numbers[a] != numbers[b] and commands(a) == commands(b) for a, b in pairs), numbers


def test_the_snapshots_the_cases_name_are_the_ones_their_records_describe(builds):
    """The snapshots of the session build whose digests the case folders name, the two `ams sweep snapshot-take` takes and the one the review corpus inputs hold, each have the digest their record gives as the snapshot format defines it (`engine/test_review_snapshot.py`'s `record_digest`, apart from the binary), and each file a taken snapshot records has the content its build's file has (`content`)."""
    from engine.test_review_snapshot import content, record_digest

    commands = builds / sweep_commands.NAME
    for record_path in (
        *(commands / "taken" / f"{name}.json" for name in TAKEN),
        commands / "review-corpus" / "snapshot" / "snapshot.json",
    ):
        record = json.loads(record_path.read_text())
        assert record["digest"] == record_digest(record), record_path
    for name, (build, stamp) in TAKEN.items():
        record = json.loads((commands / "taken" / f"{name}.json").read_text())
        assert record["tables_stamp"] == stamp
        for file in ("Senior-Regular.otf", "kern.tsv", "settlement-every-set.tsv", "joins-every-set.tsv"):
            stored = file if file == "Senior-Regular.otf" else f"{file}.gz"
            assert record["files"][stored]["sha256"] == content(commands / build / file)[0], (name, file)


# The snapshots the session build takes, each by the name of its record under `taken/`, with its build's folder and the stamp of its tables.
TAKEN = {
    "before": ("snapshot/before", "fp-fixture"),
    "after": ("snapshot/after", "fp-fixture"),
    **{
        f"combinations-{name}": (f"combinations/{name}", sweep_commands.LETTERS_STAMP)
        for name in ("a", "b", "unread")
    },
}
# The configurations of the corpus of `combinations/` that its table settles on its own, and the two sets that its builds differ under only when both are on.
SETTLED = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
TOGETHER = frozenset({"ss03", "ss04"})


def _units(corpus: Path) -> dict[str, dict]:
    """The units of the corpus in `corpus`, by id."""
    manifest = json.loads((corpus / "manifest.json").read_text())
    return {
        unit["id"]: unit
        for review_class in manifest["classes"]
        for shard in review_class["shards"]
        for unit in json.loads((corpus / shard).read_text())
    }


def test_a_change_that_only_two_sets_together_show_is_swept_reviewed_and_accepted(builds, binary, tmp_path):
    """The case `combinations/`: its second build keeps ·Tea from joining at the x-height before ·It while ss04 is on, which only a ·Tea with ss03 on does, so the two builds differ only under combinations with ss03 and ss04 both on. Apart from the binary, through uharfbuzz over the two fonts (`engine/test_shaper.py`'s `Shaper`): the one text the accept's sweep finds shapes to other glyphs in the second font under the configuration it is found under, and to the same ones under every configuration it sweeps without both sets; and every unit of the corpus whose ink differs is under configurations with both sets on alone, under each of which its text shapes otherwise in the two fonts, and under none of the settled ones. The corpus built with the sweep's record holds the units of the one built without it and one more, the sweep's text under its configuration. With each unit that needs a verdict approved, `review-status` finds the store aligned and no blank, and `accept-apply` takes the second build as the snapshot the session build's own take of it names, and makes it current."""
    from types import SimpleNamespace

    from engine.test_shaper import Shaper

    done = {
        ran.run.name.rpartition("/")[2]: ran for ran in run_case("combinations", builds, binary, tmp_path)
    }
    letters = builds / sweep_commands.NAME / "combinations"
    fonts = [Shaper(letters / name / "Senior-Regular.otf") for name in ("a", "b")]

    def differs(codepoints: str, config: str) -> bool:
        text = "".join(chr(int(point, 16)) for point in codepoints.split(":"))
        features = frozenset(config.split("+")) - {"default"}
        before, after = ([glyph["name"] for glyph in font.shape(text, features, False)] for font in fonts)
        return before != after

    record = done["sweep the second build against the first"].answer()["record"]
    (change,) = record["changes"]
    assert TOGETHER <= set(change["config"].split("+")) and differs(change["text"], change["config"])
    for config in record["configs"]:
        if not TOGETHER <= set(config.split("+")):
            assert not differs(change["text"], config), config
    at = done["its corpus without it"].at
    swept, alone = _units(at / "engine" / "out" / "review"), _units(at / "alone")
    (added,) = set(swept) - set(alone)
    shown = ("codepoints", "configs", "row_key", "ink_identical")
    assert {name: [swept[name][key] for key in shown] for name in alone} == {
        name: [unit[key] for key in shown] for name, unit in alone.items()
    }
    assert (swept[added]["codepoints"], swept[added]["configs"]) == (change["text"], [change["config"]])
    drawn = {name: unit for name, unit in swept.items() if not unit["ink_identical"]}
    assert drawn
    for name, unit in drawn.items():
        for config in unit["configs"]:
            assert TOGETHER <= set(config.split("+")) and differs(unit["codepoints"], config), (name, config)
        for config in SETTLED:
            assert not differs(unit["codepoints"], config), (name, config)
    manifest = json.loads((at / "engine" / "out" / "review" / "manifest.json").read_text())
    assert sorted(manifest["human_unit_ids"]) == sorted(drawn)
    verdicts = [
        {"unit": name, "verdict": "approve", "note": "", "at": "1"} for name in manifest["human_unit_ids"]
    ]
    (at / "verdicts-autosave.json").write_text(
        json.dumps(
            {
                "format": "ams-review-verdicts/1",
                "manifest_generated_at": manifest["generated_at"],
                "exported_at": "S",
                "verdicts": verdicts,
            }
        )
    )
    status_request = {
        "format": "ams-review-status-request/1",
        "repo_root": "@AT@",
        "review_dir": "@AT@/engine/out/review",
        "build_out": "@AT@/b",
        "autosave": "@AT@/verdicts-autosave.json",
        "cycle_summary": "@AT@/engine/out/cycle_summary.json",
        "pointer": "@AT@/engine/review-snapshot.json",
        "snapshot_home": "@AT@/whole",
        "human_ids": None,
        "components": dict.fromkeys(
            ("snapshot", "tables", "font_inputs", "review_code", "static", "accept_sweep"), "x"
        ),
        "git": {"commit": None, "digest": None},
    }
    status = SimpleNamespace(
        program="sweep",
        name="combinations/the state of the review",
        arguments=("review-status", "-"),
        input=json.dumps(status_request),
        told=True,
        expect={
            "status": 0,
            "answer": {
                "status/ready": False,
                "status/checks/verdict_store/level": "ok",
                "status/checks/blanks/count": 0,
                "status/checks/diff/human": len(drawn),
                "status/checks/diff/machine": len(swept) - len(drawn),
            },
        },
    )
    execute(status, at, binary)
    taken = json.loads((builds / sweep_commands.NAME / "taken" / "combinations-b.json").read_text())["digest"]
    first = json.loads((builds / sweep_commands.NAME / "taken" / "combinations-a.json").read_text())["digest"]
    new, old = taken[:12], first[:12]
    accept_request = {
        "format": "ams-accept-apply-request/2",
        "mode": "apply",
        "store": "@AT@/verdicts-autosave.json",
        "corpus": "@AT@/engine/out/review",
        "tables": "@AT@/b",
        "home": "@AT@/whole",
        "pointer": "@AT@/engine/review-snapshot.json",
        "retake": False,
        "checked": None,
        "git": {"commit": None, "digest": None},
        "sweep": None,
        "take": {"spec": "@AT@/spec.json", "source": "b", "python": "3.15.2"},
    }
    accept = SimpleNamespace(
        program="sweep",
        name="combinations/accept",
        arguments=("accept-apply", "-", "--now=2026-12-17T12:00:00Z"),
        input=json.dumps(accept_request),
        told=True,
        expect={
            "status": 0,
            "told": [f"keep {old} as the previous one", f"dropping its {len(drawn)} verdicts"],
            "answer": {"format": "ams-accept-apply/1", "state": "accepted", "digest": taken, "message": None},
            "wrote": [
                "engine/review-snapshot.json",
                "var/keep/review-accept/store.json.gz",
                "verdicts-autosave.json",
                "verdicts-autosave.json.lock",
                "whole/current",
                f"whole/{new}/*",
                f"whole/{new}/windows/*",
            ],
            "texts": {"whole/current": [new]},
            "files": {
                "engine/review-snapshot.json": {"digest": taken, "snapshot_format": "ams-review-snapshot/8"},
                "verdicts-autosave.json": {"verdicts": []},
            },
            "same": {f"whole/{new}/Senior-Regular.otf": "b/Senior-Regular.otf"},
        },
    )
    execute(accept, at, binary)


@pytest.mark.parametrize("mode", list(sweep_cases.MODES))
def test_the_plan_of_a_sweep_over_the_mini_build_is_the_units_it_counts(builds, binary, tmp_path, mode):
    """`sweep-run --plan` over the request of a sweep of the mini build as built (`sweep_cases.runs`, its run `<mode>-built`) writes nothing and answers the plan: as wide as the request's jobs, each configuration's text count as `sweep_run_exec.expected_texts` counts it apart from the driver (in the targeted mode, the counts its answer's `targeted` gives, each with the `settle:bk1-la4` rules of the head as `deep_sweep.targeted_rule` counts them), and units that each run `sweep-font` over the request's spec, facts and font under the unit's configuration and whose texts add up to its configuration's count. A unit's `last` is the symbol its `--last=` argument names, where it has one: in the exhaustive modes the units of each settlement configuration end in each symbol of the facts' alphabet once, and every other unit has none. A unit's `triggers` are the groups the request's texts give its configuration (in the deep mode ·Tea alone for ss03), none in the targeted mode, each group one `--triggers=` argument."""
    from engine.pipeline import table
    from engine.test_sweep_boundary import build_mini_spec
    from engine.tools import deep_sweep, sweep_run_exec

    (run,) = [
        run for run in sweep_commands.plan_runs(builds) if run.name == f"{sweep_cases.NAME}/{mode}-built-plan"
    ]
    program_runs.lay(run, tmp_path, sweep_cases.made_by(builds))
    before = _tree(tmp_path)
    finished = subprocess.run(
        [
            str(binary),
            run.program,
            *(argument.replace(program_runs.AT, str(tmp_path)) for argument in run.arguments),
        ],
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
    triggers = request["texts"].get("triggers", {}) if request["texts"]["kind"] == "exhaustive" else {}
    if mode == "deep":
        assert triggers == {"ss03": [[ord(sweep_cases.TEA)]]}
    lasts: dict[str, list[int]] = {}
    for unit in plan["units"]:
        assert unit["arguments"][:4] == ["sweep-font", request["spec"], request["facts"], request["font"]]
        assert f"--config={unit['config']}" in unit["arguments"]
        summed[unit["config"]] = summed.get(unit["config"], 0) + unit["texts"]
        named = [argument for argument in unit["arguments"] if argument.startswith("--last=")]
        assert named == ([] if unit["last"] is None else [f"--last=U+{unit['last']:04X}"]), unit
        if unit["last"] is not None:
            lasts.setdefault(unit["config"], []).append(unit["last"])
        groups = triggers.get(unit["config"], [])
        assert unit["triggers"] == groups, unit
        assert [argument for argument in unit["arguments"] if argument.startswith("--triggers=")] == [
            "--triggers=" + ",".join(f"U+{point:04X}" for point in group) for group in groups
        ], unit
    assert {config: texts for config, texts in plan["config_texts"].items() if texts} == summed
    if mode == "targeted":
        assert lasts == {}
    else:
        alphabet = sorted(json.loads(Path(request["facts"]).read_text())["alphabet"])
        settling = [config["name"] for config in request["configs"] if config["roster"] == "settlement"]
        assert settling
        assert {config: sorted(points) for config, points in lasts.items()} == dict.fromkeys(
            settling, alphabet
        )
