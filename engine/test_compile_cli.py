"""Tests of `ams-build compile` through its command line: a request in; exit status, stdout, stderr and files out.

The inputs are runs of `engine/build-blood/fixtures/kept/`, whose fonts `kept_answers_tests.blood` holds to the bytes. What those answers leave out is here: what a run says on stderr, what it leaves at an output it cannot write, and the kern request over fonts that a compile has just written. `engine/test_compile_exec.py` tests the caller's side.
"""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline import build_exec, spec_load

ROOT = Path(__file__).resolve().parent.parent
KEPT = ROOT / "engine" / "build-blood" / "fixtures" / "kept"
DEPARTURE = ROOT / "reference" / "DepartureMono-Regular.otf"
TIMEOUT = 120


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    build_exec.ensure_built()


def _run(*arguments: object) -> subprocess.CompletedProcess:
    words = [str(build_exec.BINARY), "compile", *map(str, arguments)]
    return subprocess.run(words, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=False)


@cache
def _parsed(packed: bytes) -> dict[str, Any]:
    return json.loads(gzip.decompress(packed))


def _kept(case: str) -> dict[str, Any]:
    return _parsed((KEPT / f"{case}.json.gz").read_bytes())


class Inputs:
    """The files of a kept run in a folder, its request over them, and what it is kept to write."""

    def __init__(self, directory: Path, case: str, name: str) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        held = _kept(case)
        (run,) = (run for run in held["runs"] if run["name"] == name)
        for file, text in (held["files"] | run["files"]).items():
            (directory / file).write_bytes(text.replace("@AT@", str(directory)).encode("latin-1"))
        self.request = json.loads((directory / "request.json").read_text())
        self.wrote = run["wrote"]
        self.laid = self.files()

    def files(self) -> set[str]:
        return {path.name for path in self.directory.iterdir()}

    def at(self, name: str) -> Path:
        return self.directory / name

    def run(self, *flags: str, request: dict[str, Any] | None = None) -> subprocess.CompletedProcess:
        path = self.at("request.json")
        path.write_text(json.dumps(self.request if request is None else request))
        return _run(path, *flags)

    def compiled(self, request: dict[str, Any] | None = None) -> dict[str, Any]:
        """The answer of a run that says nothing on stderr."""
        done = self.run(request=request)
        assert (done.returncode, done.stderr) == (0, b"")
        text = done.stdout.decode()
        assert text.endswith("\n") and text.count("\n") == 1
        return json.loads(text)

    def refused(self, request: dict[str, Any] | None = None) -> str:
        """The one line of a run that exits 1, answers nothing and writes no file."""
        before = {path: path.read_bytes() for path in self.directory.rglob("*") if path.is_file()}
        done = self.run(request=request)
        assert (done.returncode, done.stdout) == (1, b""), done.stderr
        after = {path: path.read_bytes() for path in self.directory.rglob("*") if path.is_file()}
        before[self.at("request.json")] = self.at("request.json").read_bytes()
        assert after == before
        said = done.stderr.decode()
        assert said.startswith("ams-build: ") and said.endswith("\n") and said.count("\n") == 1, said
        return said.removeprefix("ams-build: ").removesuffix("\n")


@pytest.fixture
def senior(tmp_path) -> Inputs:
    return Inputs(tmp_path / "senior", "fonts", "gold senior")


@pytest.fixture
def full(tmp_path) -> Inputs:
    """A Senior with no layout."""
    return Inputs(tmp_path / "full", "fonts", "gold full")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _timed(inputs: Inputs) -> list[tuple[str, str]]:
    """Each line a timed run says, as its label and what follows its seconds."""
    done = inputs.run("--timings")
    assert done.returncode == 0
    lines = []
    for line in done.stderr.decode().splitlines():
        mark, label, seconds, *rest = line.split(" ", 3)
        whole, fraction = seconds.removesuffix("s").split(".")
        assert mark == "[t]" and seconds.endswith("s") and whole.isdigit()
        assert len(fraction) == 3 and fraction.isdigit(), line
        lines.append((label, " ".join(rest)))
    return lines


# A whole compile.


def test_a_second_run_answers_the_same_and_leaves_the_files_in_place(senior):
    first = senior.compiled()
    written = [senior.at(name) for name in senior.wrote]
    assert len(written) == 2
    before = [(path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes()) for path in written]
    assert senior.compiled() == first
    assert [(path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes()) for path in written] == before


def test_timings_name_each_stage_and_what_the_dispatch_wrote(tmp_path):
    dispatch = Inputs(tmp_path / "dispatch", "dispatch", "gold dispatch")
    pack = "(1 dispatched, 11 nested lookups, 623 bucketed rules, 1901 pieces, 87 format-2 subtables, 32 kept whole)"
    assert _timed(dispatch) == [
        ("compile_read", ""),
        ("compile_assembly", ""),
        ("compile_feature_code", ""),
        ("compile_features", ""),
        ("compile_pack", pack),
        ("compile_layout_write", ""),
        ("compile_write", ""),
        ("compile_total", ""),
    ]
    whole = Inputs(tmp_path / "full", "fonts", "gold full")
    bare = ["compile_read", "compile_assembly", "compile_write", "compile_total"]
    assert [label for label, _ in _timed(whole)] == bare
    mono = Inputs(tmp_path / "mono", "mono", "gold mono")
    assert [label for label, _ in _timed(mono)] == [
        *bare[:2],
        "compile_departure",
        *bare[2:],
    ]


def test_a_kern_rule_for_one_weight_gives_bold_a_gpos_of_its_own(senior):
    """Bold is the font a compile makes where that rule is Bold's and Regular's rules are gone, and Regular the other way about. The stages of a timed run are the same, and a copied layout, which has one GPOS, is refused."""
    kerning = senior.at("more-kerning.yaml")
    senior.request["glyph_files"].append(str(kerning))
    light = "  light: {left: [A], right: [A], value: -1WEIGHTS}\n"
    heavy = "  heavy: {left: [A], right: [acute], value: -2WEIGHTS}\n"
    outputs = senior.request["outputs"]

    def fonts(rules: str) -> list[bytes]:
        kerning.write_text("kerning:\n" + rules)
        senior.compiled()
        return [Path(outputs[style]).read_bytes() for style in ("regular", "bold")]

    plain = [fonts(rule.replace("WEIGHTS", "")) for rule in (light, heavy)]
    stages = [label for label, _ in _timed(senior)]
    apart = fonts(
        light.replace("WEIGHTS", ", weights: [regular]") + heavy.replace("WEIGHTS", ", weights: [bold]")
    )
    assert apart == [plain[0][0], plain[1][1]] and plain[0] != plain[1]
    assert [label for label, _ in _timed(senior)] == stages
    copied = senior.request | {"layout": {"copy": outputs["regular"]}}
    assert senior.refused(copied) == (
        "a Latin kern rule does not do the same in both weights, and a copied layout gives Regular and Bold one GPOS"
    )
    senior.compiled(copied | {"outputs": outputs | {"bold": None}})


def test_a_refusal_numbers_its_statement_in_the_whole_feature_code(tmp_path):
    """The Latin features' statements come before the Quikscript code's."""
    junior = Inputs(tmp_path / "junior", "junior", "gold junior-features")
    code = [
        {"class": "@pair", "glyphs": ["qsPea", "qsTea"]},
        {"class": "@pair", "glyphs": ["qsTea", "qsOy"]},
        {"feature": "ss01", "statements": [{"sub": ["@pair"], "by": "A"}]},
    ]
    junior.at("junior.json").write_text(json.dumps(code))
    assert junior.refused() == (
        "the feature code does not compile: statement 4: the class `@pair` is defined a second time"
    )


def test_the_stylistic_sets_show_their_labels(tmp_path):
    """Each label a feature refers to has a name for Windows, and no font has one for the Macintosh. Mono's labels are Departure Mono's, and Junior's are its request's."""
    mono = Inputs(tmp_path / "mono", "mono", "gold mono, over the whole of Departure Mono")
    assert mono.at("departure.otf").read_bytes() == DEPARTURE.read_bytes()
    mono.compiled()
    expected = [(mono, [("ss01", "Classic ampersand"), ("ss02", "Centered asterisk")])]
    for case, name, labels in (
        ("fonts", "gold senior", []),
        ("fonts", "gold senior-kern", []),
        ("junior", "gold junior-features", []),
        ("junior", "gold junior-parts", [("ss06", "Another tea"), ("ss10", "No joins")]),
    ):
        inputs = Inputs(tmp_path / name.replace(" ", "-"), case, name)
        inputs.compiled()
        expected.append((inputs, labels))
    for inputs, held in expected:
        for style in ("R.otf", "B.otf"):
            font: Any = TTFont(inputs.at(style))
            records = [
                record for tag in ("GSUB", "GPOS") for record in font[tag].table.FeatureList.FeatureRecord
            ]
            labels = {
                (record.FeatureTag, record.Feature.FeatureParams.UINameID)
                for record in records
                if record.Feature.FeatureParams is not None
            }
            assert {record.platformID for record in font["name"].names} == {3}
            shown = [(tag, font["name"].getName(label, 3, 1).toUnicode()) for tag, label in sorted(labels)]
            assert shown == held, (inputs.directory.name, style)


def test_a_font_and_the_build_s_keys_tell_an_aliased_bitmap_from_one_written_out(
    tmp_path,
):
    """An accented letter takes its accent's place from the combining mark that shares the accent's bitmap through an alias. So the fonts differ where the shared bitmaps that the keys read differ, though the records say the same. Of two documents with the same records the later one's stand."""
    junior = Inputs(tmp_path / "junior", "junior", "gold junior")
    letters = junior.at("letters.yaml")
    aliased = letters.read_text()
    written_out = aliased.replace("bitmap: *ACUTE\n", 'bitmap:\n      - " #"\n      - "# "\n')
    renamed = aliased.replace("&ACUTE\n", "&ACCENT\n").replace("*ACUTE\n", "*ACCENT\n")
    texts = [
        aliased,
        written_out,
        renamed,
        f"{aliased}---\n{written_out}",
        f"{written_out}---\n{aliased}",
    ]
    assert len(set(texts)) == len(texts)
    fonts, says, shares = [], [], []
    for text in texts:
        letters.write_text(text)
        junior.compiled()
        fonts.append(junior.at("R.otf").read_bytes())
        (read,) = spec_load.read_glyph_files([text])
        assert isinstance(read, spec_load.GlyphFileRead)
        says.append(read.documents)
        shares.append(read.shared_bitmaps)
    assert shares[0] == [[["acute.prop", "uni0301.prop"]]]
    assert says[1] == says[0] and shares[1] != shares[0] and fonts[1] != fonts[0]
    assert says[2] == says[0] and shares[2] == shares[0] and fonts[2] == fonts[0]
    assert says[4] == says[3] and shares[4] != shares[3] and fonts[4] != fonts[3]


# What no font is made from.


def _edited(edit: Callable[[dict[str, Any]], object], request: dict[str, Any]) -> dict[str, Any]:
    held = json.loads(json.dumps(request))
    edit(held)
    return held


def test_a_request_of_other_fields_is_refused(full):
    assert "holds the fields" in full.refused({"format": "ams-compile-request/1"})


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (
            lambda request: request["glyph_files"].__setitem__(
                0, request["glyph_files"][0].replace("kerning", "gone")
            ),
            "{at}/gone.yaml: No such file or directory (os error 2)",
        ),
        (
            lambda request: request["glyphs"][0].update(bitmap=["#  ", "#  ", "#  ", "###", "  #"]),
            "Glyph 'qsPea' has 5 rows, expected 6 or 9",
        ),
        (
            lambda request: request["glyphs"][0].update(bitmap=["#  ", "#  ", "#  ", "###", "  #", "  $"]),
            "Glyph 'qsPea' row 5, \"  $\", holds '$', where a pixel is `#` for ink or a space for blank",
        ),
    ],
    ids=["file", "rows", "pixel"],
)
def test_what_no_font_is_made_from_is_refused(full, edit, expected):
    said = full.refused(_edited(edit, full.request))
    assert expected.format(at=full.directory) in said


def test_a_sequence_of_no_glyph_and_a_layout_of_no_font_are_refused_by_name(full):
    request = full.request | {"variation_sequences": [[65025, [[58962, "qsGone"]]]]}
    assert "qsGone" in full.refused(request)
    request = full.request | {"layout": {"copy": str(full.at("names.yaml"))}}
    assert str(full.at("names.yaml")) in full.refused(request)


def test_a_glyph_at_a_code_point_departure_mono_draws_is_refused_in_mono(tmp_path):
    mono = Inputs(tmp_path / "mono", "mono", "gold mono, over the whole of Departure Mono")
    more = mono.at("more.yaml")
    mono.request["glyph_files"].append(str(more))
    more.write_text("glyphs:\n  uni0042: {bitmap: ['#']}\n")
    assert mono.refused() == (
        "the glyphs 'uni0042' and 'B' both stand for U+0042, and the cmap maps a code point to one glyph: 'B' is Departure Mono's, which Mono takes whole and no glyph file holds, so key the record of 'uni0042' as 'uni0042.prop', which Junior and Senior draw and Mono does not, or leave it out"
    )
    more.write_text("glyphs:\n  uni0042.prop: {bitmap: ['#']}\n")
    mono.compiled()


def test_feature_code_no_layout_is_made_from_is_refused(tmp_path, senior):
    """The refusal names the cause, by the statement it stands at where it has one, or by the place in the file of a statement that does not read."""
    dispatch = Inputs(tmp_path / "dispatch", "dispatch", "gold dispatch")
    features = dispatch.at("dispatch.json")
    features.write_text(json.dumps([{"feature": "ss01", "statements": [{"sub": ["qsPea"], "by": "qsGone"}]}]))
    assert dispatch.refused() == (
        "the feature code does not compile: statement 1 of the feature `ss01`: the font has no glyph `qsGone`"
    )
    features.write_text(json.dumps([{"feature": "calt", "statements": [{"bogus": 1}]}]))
    assert dispatch.refused() == (
        f"{features}[0].statements[0] is no statement: it has none of the fields that tell one"
    )
    features.unlink()
    assert dispatch.refused().startswith(f"{features}: ")

    classes = senior.at("empty-class.json")
    rule = {"chain": "sub", "before": [], "at": [["qsPea"]], "after": [[]], "by": "qsTea"}
    classes.write_text(json.dumps([{"feature": "calt", "statements": [rule]}]))
    senior.request["layout"]["compile"]["features"] = str(classes)
    assert senior.refused() == (
        "the feature code does not compile: statement 1 of the feature `calt`: a glyph class holds no glyph"
    )

    classes.write_text("[]")
    kerning = senior.at("more-kerning.yaml")
    kerning.write_text(
        "kerning:\n  a-before-acute:\n    left: [A]\n    right: [acute, breve]\n    value: -1\n"
    )
    senior.request["glyph_files"].append(str(kerning))
    assert senior.refused() == (
        "the Latin kern rule a-before-acute names the glyph breve in its `right`, and the font has no glyph of that name"
    )


@pytest.mark.parametrize("arguments", [[], ["a.json", "b.json"], ["a.json", "--bogus"]])
def test_a_malformed_command_line_is_a_usage_mistake(arguments):
    done = _run(*arguments)
    said = done.stderr.decode()
    assert (done.returncode, done.stdout) == (2, b"")
    assert "ams-build compile <request> [--timings]" in said
    assert said.startswith("ams-build: unknown flag --bogus\n") == ("--bogus" in arguments)


# Outputs that cannot be written.


@pytest.mark.parametrize("end", ["/", "/.", "/./"])
def test_an_output_path_that_names_no_file_replaces_nothing(full, end):
    full.at("R.otf").write_text("before")
    full.request["outputs"]["bold"] += end
    assert full.refused() == f"{full.at('B.otf')}{end} names no file"


# The kern request.


class Recompile:
    """Two finished fonts, and kern requests over them."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory / "out"
        self.directory.mkdir()
        self.cases = {
            name: Inputs(directory / name.replace(" ", "-"), "fonts", name)
            for name in ("gold senior", "gold senior-kern", "gold full")
        }
        for case in self.cases.values():
            case.compiled()
            for style in ("R.otf", "B.otf"):
                assert _digest(case.at(style)) == case.wrote[style]["sha256"]

    def font(self, case: str, style: str) -> Path:
        return self.cases[case].at(f"{style}.otf")

    def kern(self, case: str) -> str:
        """The path of a file beside the case's inputs that holds the rune kern statements of its feature code: those from its first kern lookup on."""
        inputs = self.cases[case]
        code = json.loads(Path(inputs.request["layout"]["compile"]["features"]).read_text())
        first = next(
            at for at, statement in enumerate(code) if statement.get("lookup", "").startswith("qs_kern")
        )
        path = inputs.at("kern.json")
        path.write_text(json.dumps(code[first:]))
        return str(path)

    def at(self, name: str) -> Path:
        return self.directory / name

    def files(self) -> set[str]:
        return {path.name for path in self.directory.iterdir()} - {"request.json"}

    def run(
        self,
        regular: tuple[Path, Path],
        bold: tuple[Path, Path] | None,
        kern: Any,
        *flags: str,
    ) -> subprocess.CompletedProcess:
        """A run over the fonts, each a source and an output."""
        request = {
            "format": "ams-compile-kern-request/1",
            "fonts": {
                style: None if pair is None else {"source": str(pair[0]), "output": str(pair[1])}
                for style, pair in (("regular", regular), ("bold", bold))
            },
            "kern": kern,
        }
        path = self.at("request.json")
        path.write_text(json.dumps(request))
        return _run(path, *flags)

    def refused(self, regular: tuple[Path, Path], bold: tuple[Path, Path] | None, kern: Any) -> str:
        done = self.run(regular, bold, kern)
        assert (done.returncode, done.stdout) == (1, b""), done.stderr
        said = done.stderr.decode()
        assert said.startswith("ams-build: ") and said.count("\n") == 1
        return said.removeprefix("ams-build: ").removesuffix("\n")


@pytest.fixture
def recompile(tmp_path) -> Recompile:
    return Recompile(tmp_path)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("gold senior", "gold senior-kern"),
        ("gold senior-kern", "gold senior"),
        ("gold senior", "gold senior"),
    ],
)
def test_a_kern_request_writes_the_fonts_a_whole_compile_writes(recompile, before, after):
    outputs = {style: recompile.at(f"{style}.otf") for style in ("R", "B")}
    pairs = [(recompile.font(before, style), output) for style, output in outputs.items()]
    done = recompile.run(pairs[0], pairs[1], recompile.kern(after))
    assert (done.returncode, done.stderr) == (0, b"")
    answer = json.loads(done.stdout)
    assert answer["format"] == "ams-compile/1"
    assert [(font["style"], font["path"], font["bytes"]) for font in answer["fonts"]] == [
        (name, str(output), output.stat().st_size)
        for name, output in zip(("Regular", "Bold"), outputs.values(), strict=True)
    ]
    for style, output in outputs.items():
        assert output.read_bytes() == recompile.font(after, style).read_bytes()


def test_resolved_kern_records_write_the_font_their_statements_do(recompile):
    text = recompile.at("kern.json")
    leads, follows = ("@qs_kern_lead_0", "@qs_kern_lead_1"), ("@qs_kern_follow_0_0", "@qs_kern_follow_1_0")
    rules = [
        {"chain": "pos", "before": [], "at": [[lead, "qs_kern_value_m50"]], "after": after}
        for lead, follow in zip(leads, follows)
        for after in ([follow], ["uni200C", follow])
    ]
    code = [
        {
            "lookup": "qs_kern_value_m50",
            "statements": [{"pos": [["qsPea", "space"]], "value": [0, 0, -50, 0]}],
        },
        # The binary kerns the word space beside the records (`set_word_space` in engine/build-blood/kern_stage.blood).
        {"class": leads[0], "glyphs": ["qsPea"]},
        {"class": follows[0], "glyphs": ["qsTea", "space"]},
        {"class": leads[1], "glyphs": ["space"]},
        {"class": follows[1], "glyphs": ["space"]},
        {"feature": "kern", "statements": [{"lookup": "qs_kern", "skips_marks": True, "statements": rules}]},
    ]
    text.write_text(json.dumps(code))
    records = {
        "classes": {
            "format": "ams-kern-classes/2",
            "leading": {"qsPea": "qsPea"},
            "following": {"qsTea": "qsTea"},
            "values": [["qsPea", "qsTea", -1]],
        },
        "anchors": {},
    }
    source = recompile.font("gold senior", "R")
    fonts = []
    for name, kern in (("resolved", records), ("statements", str(text))):
        output = recompile.at(f"{name}.otf")
        assert recompile.run((source, output), None, kern).returncode == 0
        fonts.append(output.read_bytes())
    assert fonts[0] == fonts[1] != source.read_bytes()


def test_a_kern_request_says_its_refusals_and_its_stages(recompile):
    text = recompile.at("kern.json")
    code = [
        {"class": "@R", "glyphs": ["qsTea"]},
        {"class": "@R", "glyphs": ["qsPea"]},
        {"feature": "kern", "statements": [{"pos": ["qsPea", "@R"], "value": [0, 0, -50, 0]}]},
    ]
    text.write_text(json.dumps(code))
    regular = (recompile.font("gold senior", "R"), recompile.at("R.otf"))
    assert recompile.refused(regular, None, str(text)) == (
        "the feature code does not compile: statement 2: the class `@R` is defined a second time"
    )
    assert recompile.files() == {"kern.json"}
    del code[1]
    text.write_text(json.dumps(code))
    done = recompile.run(regular, None, str(text))
    assert (done.returncode, done.stderr) == (0, b"")
    done = recompile.run(regular, None, None, "--timings")
    assert done.returncode == 0
    assert [line.split(" ")[1] for line in done.stderr.decode().splitlines()] == [
        "compile_kern_read",
        "compile_kern_features",
        "compile_kern_splice",
        "compile_kern_write",
        "compile_total",
    ]


def test_a_font_with_no_kern_to_replace_is_refused(recompile):
    regular = (recompile.font("gold full", "R"), recompile.at("never.otf"))
    assert recompile.refused(regular, None, recompile.kern("gold senior")) == (
        "the source font has no GPOS, whose rune kern lookups a kern recompile replaces"
    )
    assert recompile.files() == set()


def _in_place(recompile: Recompile) -> tuple[Path, bytes]:
    """Regular, in the folder where a request rewrites it, and its bytes."""
    regular = recompile.at("Regular.otf")
    shutil.copyfile(recompile.font("gold senior", "R"), regular)
    return regular, regular.read_bytes()


def test_a_kern_request_whose_last_write_fails_replaces_nothing(recompile):
    """Bold's directory is missing, and then cannot be written to, which shows only once Regular's temporary file is made."""
    regular, before = _in_place(recompile)
    source, kern = recompile.font("gold senior", "B"), recompile.kern("gold senior-kern")
    directory = recompile.at("closed")
    bold = directory / "B.otf"
    recompile.refused((regular, regular), (source, bold), kern)
    assert regular.read_bytes() == before and recompile.files() == {"Regular.otf"}
    directory.mkdir(mode=0o555)
    said = recompile.refused((regular, regular), (source, bold), kern)
    assert said == f"{bold}: Permission denied (os error 13)"
    assert regular.read_bytes() == before and recompile.files() == {"Regular.otf", "closed"}
    assert list(directory.iterdir()) == []


def test_a_kern_request_whose_outputs_are_no_two_files_replaces_nothing(recompile):
    """Bold's output is a directory, then Regular's file by another name, and then a name that differs in case alone, which a case-insensitive volume holds as one file."""
    regular, before = _in_place(recompile)
    source, kern = (
        recompile.font("gold senior", "B"),
        recompile.kern("gold senior-kern"),
    )

    def refused(output: Path, bold: Path) -> str:
        said = recompile.refused((regular, output), (source, bold), kern)
        assert regular.read_bytes() == before
        return said

    directory = recompile.at("B.otf")
    directory.mkdir()
    assert refused(regular, directory) == f"{directory} is not a regular file"
    assert recompile.files() == {"B.otf", "Regular.otf"}
    directory.rmdir()

    linked = recompile.at("H.otf")
    os.link(regular, linked)
    assert refused(regular, linked) == f"{regular} and {linked} name one file"
    assert recompile.files() == {"H.otf", "Regular.otf"}
    linked.unlink()

    upper, lower = recompile.at("N.otf"), recompile.at("n.otf")
    assert refused(upper, lower) == f"{upper} and {lower} name one file"
    assert recompile.files() == {"Regular.otf"}

    folded = recompile.at("regular.otf")
    if folded.exists():
        assert refused(regular, folded) == f"{regular} and {folded} name one file"
        assert recompile.files() == {"Regular.otf"}
