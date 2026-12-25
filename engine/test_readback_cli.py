"""Tests of `ams-build readback` and `ams-build glyph-chain` through their command lines: what a usage mistake or a refused request exits with and says, and what `--timings` adds.

They run the binary of the language `AMS_PROGRAMS` names, so the Rust program and the Blood one are held to the same tests. What the two commands answer over whole builds is in the package's own tests, `whole_read_backs_tests.blood` and `glyph_chain_build_tests.blood` among them.
"""

import gzip
import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import build_exec

FIXTURES = Path(__file__).resolve().parent / "build-blood" / "fixtures"
READ_BACKS = FIXTURES / "whole-read-backs"
MINI = FIXTURES / "mini-build"
TIMEOUT = 120

Edit = Callable[[dict[str, Any]], object]


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    build_exec.ensure_built()


def _run(*arguments: object) -> subprocess.CompletedProcess:
    words = [str(build_exec.BINARY), *map(str, arguments)]
    return subprocess.run(words, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=False)


@pytest.mark.parametrize(
    ("arguments", "line"),
    [
        (["readback"], None),
        (["readback", "a.json", "b.json"], None),
        (["readback", "--bogus"], "unknown flag --bogus"),
        (["readback", "a.json", "-h"], "unknown flag -h"),
        (["glyph-chain", "spec.json"], None),
        (["glyph-chain", "spec.json", "request.json", "more"], None),
        (
            ["glyph-chain", "spec.json", "request.json", "--candidacy-prospect"],
            "unknown flag --candidacy-prospect",
        ),
    ],
)
def test_a_malformed_command_line_is_a_usage_mistake(arguments, line):
    done = _run(*arguments)
    said = done.stderr.decode()
    assert (done.returncode, done.stdout) == (2, b"")
    usage = {
        "readback": "ams-build readback <request>",
        "glyph-chain": "ams-build glyph-chain <spec> <request> [--timings]",
    }
    assert usage[arguments[0]] in said
    assert said.startswith("ams-build: ") == (line is not None)
    assert line is None or said.startswith(f"ams-build: {line}\n")


@pytest.fixture
def read_back(tmp_path) -> dict[str, Any]:
    """A request over a font and its plan, which the read-back passes."""
    cases = json.loads((READ_BACKS / "cases.json").read_text())
    (case,) = (case for case in cases if case["name"] == "undispatched")
    for file, kind in (("font", "otf"), ("plan", "json")):
        held = READ_BACKS / "store" / f"{case[file]}.{kind}.gz"
        (tmp_path / f"{file}.{kind}").write_bytes(gzip.decompress(held.read_bytes()))
    return {
        "format": "ams-readback/2",
        "font": str(tmp_path / "font.otf"),
        "bold": None,
        "plan": str(tmp_path / "plan.json"),
        "variation_sequences": case["variation_sequences"],
        "coverage": None,
        "intent": None,
    }


def _asked(directory: Path, request: dict[str, Any]) -> subprocess.CompletedProcess:
    path = directory / "request.json"
    path.write_text(json.dumps(request))
    return _run("readback", path)


def _refused(done: subprocess.CompletedProcess) -> str:
    """The one line of a run that exits 1 and answers nothing."""
    said = done.stderr.decode()
    assert (done.returncode, done.stdout) == (1, b""), said
    assert said.startswith("ams-build: ") and said.endswith("\n") and said.count("\n") == 1
    return said


def test_a_read_back_answers_one_line(tmp_path, read_back):
    done = _asked(tmp_path, read_back)
    assert (done.returncode, done.stderr) == (0, b"")
    assert done.stdout.endswith(b"\n") and done.stdout.count(b"\n") == 1
    answer = json.loads(done.stdout)
    golden = (READ_BACKS / "golden" / "undispatched.json").read_text()
    laid = "target/test-scratch/readback/undispatched"
    assert answer["summary"].replace(str(tmp_path), laid) == golden


@pytest.mark.parametrize(
    ("edit", "phrase"),
    [
        (lambda request: request.update(format="ams-readback/0"), 'its format is "ams-readback/0"'),
        (lambda request: request.update(extra=1), "where it holds exactly"),
        (lambda request: request.update(font="none.otf"), "none.otf: "),
        (lambda request: request.update(plan=str(READ_BACKS / "cases.json")), "not an object"),
        (
            lambda request: Path(request["font"]).write_bytes(b"\0\1\0\0 a TrueType header"),
            "not a CFF-flavored",
        ),
    ],
    ids=["format", "field", "missing", "plan", "not-a-font"],
)
def test_a_request_or_a_file_that_does_not_read_is_refused(tmp_path, read_back, edit: Edit, phrase):
    edit(read_back)
    assert phrase in _refused(_asked(tmp_path, read_back))


SOURCES = {
    "glyphs": [{"name": "qsPea", "bitmap": ["#"], "y_offset": 0, "advance_width": None}],
    "rune_codepoints": {"qsPea": 58960},
    "glyph_files": [str(MINI / "letters.yaml"), str(MINI / "metadata.yaml")],
    "glyph_names": str(MINI / "names.yaml"),
    "root": str(MINI),
}


@pytest.mark.parametrize(
    ("edit", "phrase"),
    [
        (
            lambda request: request.update(intent=None),
            "the request holds both `intent` and `intent_sources`, where it holds one of them",
        ),
        (
            lambda request: request.pop("intent_sources"),
            "the request holds neither `intent` nor `intent_sources`, where it holds one of them",
        ),
        (lambda request: request.update(intent_sources=None), "intent_sources is null, not an object"),
        (
            lambda request: request["intent_sources"].update(pixel_size=50),
            "intent_sources holds the fields",
        ),
        (lambda request: request.update(extra=1), "the request holds the fields"),
        (
            lambda request: request["intent_sources"].update(
                glyph_files=[str(MINI / "letters.yaml"), "gone/none.yaml"]
            ),
            "gone/none.yaml: ",
        ),
    ],
    ids=["both", "neither", "null", "field", "extra", "missing"],
)
def test_a_request_holds_the_intent_or_its_sources(tmp_path, read_back, edit: Edit, phrase):
    request = {name: value for name, value in read_back.items() if name != "intent"}
    request["intent_sources"] = json.loads(json.dumps(SOURCES))
    edit(request)
    assert phrase in _refused(_asked(tmp_path, request))


def _chain(directory: Path) -> tuple[Path, dict[str, Any]]:
    """The spec and the chain's request of the small build, its files under `in/` and its outputs in `out/`."""
    shutil.copytree(MINI, directory / "in")
    (directory / "out").mkdir()
    text = (MINI / "request.json").read_text()
    text = text.replace("@IN@", str(directory / "in")).replace("@OUT@", str(directory / "out"))
    return directory / "in" / "spec.json", json.loads(text)["chain"]


def test_timings_name_each_stage_of_the_chain_and_change_nothing_else(tmp_path):
    spec, request = _chain(tmp_path)
    request["emit"]["midword"] = []
    path = tmp_path / "request.json"
    stages = ["glyph_chain_read", "glyph_minting", "kern", "defect_gates", "glyph_facts"]
    for asked in (
        {name: value for name, value in request.items() if name not in ("emit", "compile")},
        {name: value for name, value in request.items() if name != "compile"},
    ):
        path.write_text(json.dumps(asked))
        plain = _run("glyph-chain", spec, path)
        assert (plain.returncode, plain.stderr) == (0, b"")
        for flags in (["--timings"], ["--timings", "--timings"]):
            timed = _run("glyph-chain", spec, path, *flags)
            assert (timed.returncode, timed.stdout) == (0, plain.stdout)
            lines = [line.split(" ") for line in timed.stderr.decode().splitlines()]
            assert all(line[0] == "[t]" and float(line[2].removesuffix("s")) >= 0 for line in lines)
            emission = ["emission"] if "emit" in asked else []
            assert [line[1] for line in lines] == [*stages, *emission, "glyph_chain_total"]
