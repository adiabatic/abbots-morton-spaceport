"""Tests of `ams-build sweep-facts` through its command line, over a small font and its tables: the exit statuses, the answer, the timings, and what a refused or a failed run leaves on disk.

The facts themselves are tested in `engine/build-blood/sweep_facts_cases_tests.blood`, whose fixtures these are. The join table is the `letters` fixture of `engine/fixtures/make_emit_fixtures.py`, which `make_emit_fixtures.stage` writes beside the request as a build leaves it.
"""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import make_emit_fixtures
from engine.pipeline import build_exec
from engine.tools import console

FIXTURES = Path(__file__).resolve().parent / "build-blood" / "fixtures"
FACTS = FIXTURES / "sweep-facts"
USAGE = "usage: ams-build sweep-facts <spec> <request> [--timings]\n"
EARLIER = b"earlier facts\n"


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    build_exec.ensure_built()


@pytest.fixture
def build(tmp_path: Path) -> Path:
    """A directory with the font, its tables, the spec, the kern assignment and a request over them, whose paths are absolute."""
    for path in FACTS.iterdir():
        if path.name not in ("answer.json", "cases.json", "facts.json"):
            shutil.copyfile(path, tmp_path / path.name)
    make_emit_fixtures.stage(
        next(fixture for fixture in make_emit_fixtures.FIXTURES if fixture.name == "letters"), tmp_path
    )
    shutil.copyfile(FIXTURES / "readback" / "letters" / "font.otf", tmp_path / "font.otf")
    request = json.loads((FACTS / "request.json").read_text())
    table = request["table"]
    table.update({field: str(tmp_path / table[field]) for field in ("head", "head_file", "joins")})
    _ask(
        tmp_path,
        request,
        **{field: tmp_path / request[field] for field in ("font", "kern_classes", "output")},
    )
    return tmp_path


def _ask(build: Path, request: dict[str, Any], **paths: Path) -> None:
    text = json.dumps(request | {field: str(path) for field, path in paths.items()})
    (build / "request.json").write_text(text)


def _change(build: Path, **paths: Path | str) -> None:
    request = json.loads((build / "request.json").read_text())
    _ask(build, request | {field: str(path) for field, path in paths.items()})


def _invoke(*arguments: str) -> tuple[int, str, str]:
    done = build_exec.invoke(["sweep-facts", *arguments])
    return done.returncode, done.stdout.decode(), done.stderr.decode()


def _run(build: Path, *flags: str) -> tuple[int, str, str]:
    return _invoke(str(build / "spec.json"), str(build / "request.json"), *flags)


def _refused(build: Path) -> str:
    """What a run that fails says: one line on stderr after the binary's name, and nothing on stdout."""
    status, stdout, stderr = _run(build)
    assert (status, stdout) == (1, "")
    assert stderr.startswith("ams-build: ") and stderr.endswith("\n") and stderr.count("\n") == 1
    return stderr.removeprefix("ams-build: ").removesuffix("\n")


def test_a_run_writes_the_facts_and_answers_the_counts(build):
    assert _run(build) == (0, (FACTS / "answer.json").read_text(), "")
    assert (build / "facts.json").read_bytes() == (FACTS / "facts.json").read_bytes()
    assert not (build / "facts.json.partial").exists()


@pytest.mark.parametrize("kerned", [True, False])
def test_the_timings_name_each_stage(build, kerned):
    """The kern assignment has a stage only where the request names one."""
    if not kerned:
        _ask(
            build,
            json.loads((build / "request.json").read_text()) | {"kern_classes": None},
        )
    status, stdout, stderr = _run(build, "--timings")
    assert (status, stdout) == (0, (FACTS / "answer.json").read_text())
    lines = [console.INNER_LINE.fullmatch(line) for line in stderr.splitlines()]
    kern = ["sweep_facts_kern"] if kerned else []
    assert [line and line.group(1) for line in lines] == [
        "sweep_facts_read",
        *kern,
        "glyph_minting",
        "sweep_facts_font",
        "sweep_facts_write",
        "sweep_facts_total",
    ]


def test_a_usage_mistake_exits_2_with_the_usage():
    assert _invoke("spec.json") == (2, "", USAGE)
    unknown = f"ams-build: unknown flag --bogus\n{USAGE}"
    assert _invoke("spec.json", "request.json", "--bogus") == (2, "", unknown)


def test_a_refused_request_writes_nothing(build):
    _change(build, inputs="another-stamp")
    head = build / "windows-every-set.tsv.gz.head"
    assert (
        _refused(build)
        == f'{head}: the head is stamped "emit-cli" where the build is stamped "another-stamp"'
    )
    assert not (build / "facts.json").exists()


def test_an_output_that_is_an_input_under_another_spelling_is_refused(build):
    before = (build / "font.otf").read_bytes()
    _change(build, output=f"{build}/./font.otf")
    assert f"names the file of font, {build / 'font.otf'}, which the facts are read from" in _refused(build)
    assert (build / "font.otf").read_bytes() == before


def test_an_output_whose_staging_file_is_an_input_is_refused(build):
    font = build / "facts.json.partial"
    (build / "font.otf").rename(font)
    before = font.read_bytes()
    _change(build, font=font)
    assert f"names the file of font, {font}, which the facts are read from" in _refused(build)
    assert font.read_bytes() == before


def test_a_failed_write_leaves_the_earlier_facts_whole(build):
    """The directory takes no new file, so the staging file cannot be made."""
    output = build / "out" / "facts.json"
    output.parent.mkdir()
    output.write_bytes(EARLIER)
    _change(build, output=output)
    output.parent.chmod(0o555)
    try:
        assert _refused(build).startswith(f"{output}: ")
    finally:
        output.parent.chmod(0o755)
    assert [path.name for path in output.parent.iterdir()] == ["facts.json"]
    assert output.read_bytes() == EARLIER
