"""The sweep facts in the build binary (`ams-build sweep-facts`, `engine/tools/sweep_facts_exec.py`) held to the Python they stand beside (`sweep_exec.sweep_facts`, `engine/tools/sweep_facts_parity.py`):

- the command-line fixtures and goldens of `engine/build-rs/tests/sweep_facts.rs` are what their writer writes from the Python as it stands (`make_sweep_facts_fixtures.py`'s check), so the crate's tests hold it to the Python as it stands;
- over `engine/test_sweep_font.py`'s mini build, the binary writes the Python's facts byte for byte with the build's kern assignment, with none, with the `marked` fixture build's (whose sides hold the kern glyphs its registry lists), over a spec whose registry holds neither the overlay nor the cosmetic set, and over no table; and a `sweep-font` unit swept over the binary's facts gives the result it gives over the Python's;
- the font half, the glyph order, the advances and the outline classes, is the Python's for every font the engine and crate suites check in that the build crate's compile wrote, and every other checked-in font, each named in `REFUSED_FONTS`, is refused in the one line stated there;
- the request's `inputs`, `tables` and `cosmetic` are the glyph chain's (`glyph_chain_exec.request_document`), and the constants the crate restates are the Python's;
- each refusal reaches the caller as `SweepFactsRunError` with the binary's one line, in `conform.load_kern_sides`' words for a kern assignment of another format.

Every test that runs a binary takes `one_facts`: an exclusive lock under the run's shared temporary directory, which every xdist worker sees, so one facts process runs at a time across the whole run, and the bound `engine/test_sweep_run_parity.py` holds its drivers to, which kills every process the test started past its time or its memory and fails the test when one is left.
"""

from __future__ import annotations

import dataclasses
import gzip
import importlib.util
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fontTools.ttLib import TTLibError

from engine.pipeline import (
    build_exec,
    conform,
    glyph_chain_exec,
    kern,
    kernel_exec,
    labels,
    run_build,
)
from engine.review import store_lock
from engine.test_sweep_font import TABLE_CONFIGS, mini  # noqa: F401 (`mini` is a fixture)
from engine.test_sweep_run_parity import _bounded
from engine.test_kern_inventory import write_tables
from engine.tools import sweep_binary, sweep_exec
from engine.tools import sweep_facts_exec as exec_
from engine.tools import sweep_facts_parity as parity

REPO_ROOT = Path(__file__).resolve().parent.parent
MAKER = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "make_sweep_facts_fixtures.py"
CRATE_MODULE = REPO_ROOT / "engine" / "build-rs" / "src" / "sweep_facts.rs"
MARKED_KERN = (
    REPO_ROOT / "engine" / "build-rs" / "tests" / "golden" / "glyph-chain" / "marked" / "kern-classes.json"
)
# The directories whose checked-in fonts the font half is compared over, and the read-back fixtures' packed store.
FONT_ROOTS = (
    REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures",
    REPO_ROOT / "engine" / "build-rs" / "tests" / "golden",
    REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures",
    REPO_ROOT / "engine" / "review" / "fixtures",
    REPO_ROOT / "reference",
)
PACKED_FONTS = REPO_ROOT / "engine" / "build-rs" / "tests" / "fixtures" / "readback" / "store"
# Every checked-in font the build crate's compile did not write, by its path under the repository, with the refusal the binary gives it after the font's path: Departure Mono, whose Top DICT holds operators the compile does not write (`version`, 0, first), and the review corpus's outline fixtures, each written with a local subroutine in its Private DICT.
NOT_EMPTY = "its CFF Private DICT is not empty, where the font compile writes it empty"
REFUSED_FONTS = {
    "reference/DepartureMono-Regular.otf": "its CFF top DICT holds the operator 0, which the font compile does not write",
    **{
        f"engine/sweep-rs/tests/fixtures/review-corpus/outlines/{name}.otf": NOT_EMPTY
        for name in ("fixed-fraction", "fixed-whole", "flex", "seac", "shapes")
    },
}
STAMP = "sweep-facts-parity"


@pytest.fixture
def one_facts(tmp_path_factory, request) -> Iterator[None]:
    """Hold the run-wide facts lock and the bound for the length of a test, as the module docstring says. The binaries are built before the bound starts, so a `cargo build` is not counted against it."""
    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "sweep-facts-one.lock"):
        kernel_exec.ensure_built()
        build_exec.ensure_built()
        sweep_binary.ensure_built()
        with _bounded():
            yield


def _maker():
    spec = importlib.util.spec_from_file_location("make_sweep_facts_fixtures", MAKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tables(mini, directory: Path) -> Path:
    """The mini build's tables, built by the crate and written as a build leaves them."""
    tables = {
        config: kernel_exec.build_tables(mini.spec, conform.features_for_config(config))
        for config in TABLE_CONFIGS
    }
    write_tables(directory, tables, STAMP)
    return directory


def _kern_classes(mini) -> Path:
    """The mini build's kern assignment, which its fixture writes beside its font."""
    return Path(mini.font).parent / kern.KERN_CLASSES_JSON


@pytest.mark.usefixtures("one_facts")
def test_the_crate_s_fixtures_and_goldens_are_what_the_python_writes(mini):
    """The writer, run over the Python as it stands and the checked-in mini font, writes every fixture and golden the crate's command-line tests read, byte for byte."""
    assert _maker().check(mini) == []


@pytest.mark.usefixtures("one_facts")
def test_the_mini_facts_are_the_pythons_byte_for_byte(mini, tmp_path):
    """Over the mini build's tables and font, the binary writes what `sweep_exec.sweep_facts` writes, with each kern assignment and with none, over a spec whose registry holds no overlay and no cosmetic set, and over no table; `sweep_facts_exec.sweep_facts` writes it where it is asked to."""
    build = _tables(mini, tmp_path / "build")
    plain = _maker().plain_spec(mini.spec)
    cases = (
        ("kerned", mini.spec, TABLE_CONFIGS, _kern_classes(mini)),
        ("unkerned", mini.spec, TABLE_CONFIGS, None),
        ("marked", mini.spec, TABLE_CONFIGS, MARKED_KERN),
        ("plain", plain, TABLE_CONFIGS, _kern_classes(mini)),
        ("no-table", mini.spec, (), None),
    )
    for name, spec, configs, kern_classes in cases:
        python = parity.python_facts(
            spec, build, configs, STAMP, mini.font, kern_classes, tmp_path / f"{name}-py.json"
        )
        rust = parity.rust_facts(
            spec, build, configs, STAMP, mini.font, kern_classes, tmp_path / f"{name}-rs.json"
        )
        assert rust.data == python.data, (name, parity.first_difference(python.data, rust.data))
    facts = json.loads((tmp_path / "plain-rs.json").read_text())
    assert facts["overlay"] is None and all(renames for _features, renames in facts["cosmetic"])
    assert json.loads((tmp_path / "kerned-rs.json").read_text())["overlay"]["features"] == ["ss10"]
    path = exec_.sweep_facts(
        tmp_path / "through-exec.json", mini.font, mini.spec, build, TABLE_CONFIGS, STAMP, _kern_classes(mini)
    )
    assert path.read_bytes() == (tmp_path / "kerned-py.json").read_bytes()


@pytest.mark.usefixtures("one_facts")
def test_a_unit_swept_over_the_binary_s_facts_finds_what_it_finds_over_the_python_s(mini, tmp_path):
    """ss06's unit, a cosmetic configuration's, which reads the anchors, the kern assignment and the renames, gives the same result over either side's facts."""
    build = _tables(mini, tmp_path / "build")
    sides = {
        side: function(
            mini.spec, build, TABLE_CONFIGS, STAMP, mini.font, _kern_classes(mini), tmp_path / f"{side}.json"
        )
        for side, function in (("python", parity.python_facts), ("rust", parity.rust_facts))
    }
    results = {
        side: sweep_exec.sweep_font(
            mini.spec, tmp_path / f"{side}.json", mini.font, "ss06", conform.COSMETIC_MAX_LENGTH
        )
        for side in sides
    }
    assert results["rust"] == results["python"]
    assert results["rust"].sequences > 0 and not results["rust"].divergences_by_kind


def _checked_in_fonts(scratch: Path) -> list[Path]:
    """Every font the engine and crate suites check in and the one under `reference/`, the read-back store's unpacked into `scratch`."""
    fonts = sorted(path for root in FONT_ROOTS for path in root.rglob("*.otf"))
    for packed in sorted(PACKED_FONTS.glob("*.otf.gz")):
        unpacked = scratch / packed.name.removesuffix(".gz")
        unpacked.write_bytes(gzip.decompress(packed.read_bytes()))
        fonts.append(unpacked)
    return fonts


@pytest.mark.usefixtures("one_facts")
def test_the_font_half_of_every_checked_in_font_is_the_pythons(mini, tmp_path):
    """Over each font alone, the binary gives the Python's glyph order, advances and outline classes for every checked-in font the build crate's compile wrote, and refuses each of the others, which fontTools reads, as `REFUSED_FONTS` states."""
    fonts = _checked_in_fonts(tmp_path)
    assert len(fonts) > 150
    refused: dict[str, str] = {}
    for index, font in enumerate(fonts):
        scratch = tmp_path / f"font-{index}"
        scratch.mkdir()
        python, rust = parity.font_half(mini.spec, font, scratch)
        assert isinstance(python, bytes), (font, python)
        if isinstance(rust, str):
            label = font.relative_to(REPO_ROOT).as_posix() if font.is_relative_to(REPO_ROOT) else font.name
            refused[label] = rust.removeprefix(f"refused: {font}: ")
            continue
        assert rust == python, (font, parity.first_difference(python, rust))
    assert refused == REFUSED_FONTS


@pytest.mark.usefixtures("one_facts")
def test_the_request_s_fields_are_the_glyph_chain_s(mini, tmp_path):
    """The request names the tables and the cosmetic records as the glyph chain's request does."""
    font, output = tmp_path / "Senior.otf", tmp_path / "facts.json"
    ours = exec_.request_document(mini.spec, tmp_path, TABLE_CONFIGS, STAMP, font, None, output)
    chain = glyph_chain_exec.request_document(
        mini.spec, tmp_path, TABLE_CONFIGS, STAMP, namer_dots=run_build.namer_dot_glyphs(), allow=()
    )
    assert {key: ours[key] for key in ("inputs", "tables", "cosmetic")} == {
        key: chain[key] for key in ("inputs", "tables", "cosmetic")
    }
    assert ours["cosmetic"]
    assert (ours["font"], ours["kern_classes"], ours["output"]) == (str(font), None, str(output))


def _rust_constant(name: str) -> str:
    found = re.search(rf"pub const {name}: [^=]+= (.+?);\n", CRATE_MODULE.read_text(), re.DOTALL)
    assert found is not None, name
    return found.group(1)


def test_the_crate_s_constants_are_the_python_s():
    """The facts' format, the cosmetic configurations, the boundary glyphs, and the request's and answer's formats, as the crate restates them."""
    assert json.loads(_rust_constant("FACTS_FORMAT")) == sweep_exec.FACTS_FORMAT
    assert json.loads(_rust_constant("REQUEST_FORMAT")) == exec_.REQUEST_FORMAT
    assert json.loads(_rust_constant("ANSWER_FORMAT")) == exec_.ANSWER_FORMAT
    assert tuple(re.findall(r'"([^"]*)"', _rust_constant("COSMETIC_CONFIGS"))) == conform.COSMETIC_CONFIGS
    assert re.findall(r'"([^"]*)"', _rust_constant("BOUNDARY_GLYPH_NAMES")) == sorted(
        labels.BOUNDARY_GLYPH_NAMES
    )


@pytest.mark.usefixtures("one_facts")
def test_each_refusal_reaches_the_caller_in_its_words(mini, tmp_path):
    """A kern assignment of another format is refused in `conform.load_kern_sides`' words; a font that does not read, which fontTools refuses too, and one that lacks a minted cell's glyph, whose facts the Python writes naming glyphs the font lacks, are refused naming the font; a request out of shape names what is wrong. Each is one line, and none writes the facts."""
    build = _tables(mini, tmp_path / "build")
    other = tmp_path / "kern-classes.json"
    other.write_text(
        json.dumps({"format": "ams-kern-classes/1", "leading": {}, "following": {}, "values": []})
    )
    with pytest.raises(ValueError) as python:
        conform.load_kern_sides(other)
    with pytest.raises(exec_.SweepFactsRunError) as rust:
        parity.rust_facts(mini.spec, build, TABLE_CONFIGS, STAMP, mini.font, other, tmp_path / "facts.json")
    assert str(rust.value) == str(python.value) == f"{other}: not a ams-kern-classes/2 document"

    broken = tmp_path / "Broken.otf"
    broken.write_bytes(b"not a font")
    with pytest.raises(TTLibError):
        sweep_exec.sweep_facts(tmp_path / "python.json", broken, mini.spec, mini.glyphs, mini.sides)
    with pytest.raises(exec_.SweepFactsRunError) as rust:
        parity.rust_facts(mini.spec, build, TABLE_CONFIGS, STAMP, broken, None, tmp_path / "facts.json")
    assert str(rust.value).startswith(f"{broken}: it is not an OpenType font: ")

    stranger = REPO_ROOT / "engine" / "build-rs" / "tests" / "golden" / "compile" / "junior-Regular.otf"
    written = parity.python_facts(
        mini.spec, build, TABLE_CONFIGS, STAMP, stranger, None, tmp_path / "python.json"
    )
    assert "qsDay.full" not in json.loads(written.data)["glyphs"]
    with pytest.raises(exec_.SweepFactsRunError) as rust:
        parity.rust_facts(mini.spec, build, TABLE_CONFIGS, STAMP, stranger, None, tmp_path / "facts.json")
    assert str(rust.value) == (
        f"{stranger}: it has no glyph qsDay.full, the glyph a settled cell of these tables is minted as: the font and these tables are not one build's"
    )

    request = exec_.request_document(
        mini.spec, build, TABLE_CONFIGS, STAMP, mini.font, None, tmp_path / "facts.json"
    )
    del request["output"]
    with pytest.raises(exec_.SweepFactsRunError, match="where it holds exactly"):
        exec_.run(mini.spec, request)
    assert not (tmp_path / "facts.json").exists()


@pytest.mark.parametrize(
    "stdout",
    [
        b"",
        b"[]\n",
        b'{"format":"ams-sweep-facts-answer/1","glyphs":1}\n',
        b'{"format":"ams-sweep-facts-answer/1","glyphs":true,"cells":0}\n',
        b'{"format":"ams-sweep-facts-answer/1","glyphs":1,"cells":0}',
        b'{"format":"other","glyphs":1,"cells":0}\n',
    ],
)
def test_an_answer_outside_the_specification_is_refused(stdout):
    with pytest.raises(exec_.SweepFactsRunError):
        exec_.decode(stdout)
    assert exec_.decode(b'{"format":"ams-sweep-facts-answer/1","glyphs":3,"cells":2}\n') == exec_.Answer(3, 2)


def test_the_plain_spec_keeps_every_feature_but_the_overlays(mini):
    """`plain_spec` drops exactly the registry's `overlay:` features, the isolated overlay's and the cosmetic set."""
    plain = _maker().plain_spec(mini.spec)
    dropped = set(mini.spec.registry.features) - set(plain.registry.features)
    assert dropped == {"ss06", "ss10"}
    assert dataclasses.replace(plain, registry=mini.spec.registry) == mini.spec
