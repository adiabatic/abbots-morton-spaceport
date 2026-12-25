"""Tests for `AMS_PROGRAMS`, which chooses the Rust or the Blood programs (`engine/tools/programs.py`), and for the build of the Blood ones (`engine/tools/blood_build.py`): the values and the refusals, what the keys say with either language, that no record crosses from one language to the other, and what `make blood-compare` reports. The compiler is a stand-in, so none of it needs `blood`."""

import ast
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import build_exec, fingerprint, fixtures, kernel_exec, run_build, spec_exec
from engine.review import accept, landing, snapshot
from engine.tools import (
    artifact_cycle,
    blood_build,
    blood_compare,
    blood_harfbuzz,
    calibrate_budgets,
    contracts_closure,
    crate_build,
    cycle_timings,
    fault_kit,
    memory_series,
    programs,
    release_fonts,
    sweep_binary,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULES = {
    "ams-spec": spec_exec,
    "ams-kernel": kernel_exec,
    "ams-build": build_exec,
    "ams-sweep": sweep_binary,
}
PIN = "0.0.7"
LOCK_TEXT = f"""Lock {{
  deps: [
    LockedDep {{
      name: "regex"
      url: "https://example.invalid/blood.git"
      ref: "refs/tags/v{PIN}"
    }}
  ]
}}
"""


@pytest.fixture
def rust(monkeypatch):
    monkeypatch.setattr(programs, "LANGUAGE", programs.RUST)


@pytest.fixture
def blood(monkeypatch):
    monkeypatch.setattr(programs, "LANGUAGE", programs.BLOOD)


def in_child(code: str, value: str | None) -> subprocess.CompletedProcess:
    environment = {key: text for key, text in os.environ.items() if key != programs.ENV}
    if value is not None:
        environment[programs.ENV] = value
    return subprocess.run(
        [sys.executable, "-c", code], cwd=REPO_ROOT, env=environment, capture_output=True, text=True
    )


def test_no_variable_means_blood():
    """The default as a process finds it that nothing told of a language, and every tool's answer to it: the program each module runs, and no refusal."""
    assert programs.DEFAULT == programs.BLOOD
    ran = in_child(
        "from engine.tools import programs, sweep_binary; print(programs.LANGUAGE, sweep_binary.BINARY.parent.name, programs.refusal('x', 'y'))",
        None,
    )
    assert ran.stdout.split() == ["blood", "blood-target", "None"], ran.stderr


def test_the_setting_takes_two_values_and_refuses_any_other_in_one_line():
    assert programs.stated({}) == programs.DEFAULT
    assert programs.stated({programs.ENV: "rust"}) == programs.RUST
    assert programs.stated({programs.ENV: "blood"}) == programs.BLOOD
    for value in ("", "Blood", "zig"):
        with pytest.raises(SystemExit) as refused:
            programs.stated({programs.ENV: value})
        message = str(refused.value)
        assert "\n" not in message
        assert all(word in message for word in (programs.ENV, repr(value), "rust", "blood"))


def test_a_process_with_a_wrong_value_stops_before_it_does_anything():
    ran = in_child("import engine.tools.sweep_binary; print('ran')", "zig")
    assert ran.returncode == 1
    assert ran.stdout == ""
    assert ran.stderr.splitlines() == [
        "AMS_PROGRAMS='zig' names no set of programs: it takes blood, the default, or rust"
    ]


def test_the_variable_is_read_in_one_module():
    """Every other module asks `programs`, so no two parts of a run can answer differently. A module that builds a child's environment names the variable by `programs.ENV`."""
    spelled = [
        path.relative_to(REPO_ROOT).as_posix()
        for name in ("pipeline", "review", "tools")
        for path in sorted((REPO_ROOT / "engine" / name).glob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and node.value == programs.ENV
    ]
    assert spelled == ["engine/tools/programs.py"]


def test_each_module_runs_the_program_of_the_language_its_process_was_given():
    """`BINARY` and `LOCK_PATH` are settled as a module loads, from the variable the process inherits, so a child runs its parent's language."""
    code = f"""
import json
from engine.pipeline import build_exec, kernel_exec, spec_exec
from engine.tools import sweep_binary
print(json.dumps([[str(m.BINARY.relative_to(m.REPO_ROOT)), str(m.LOCK_PATH.relative_to(m.REPO_ROOT))] for m in (spec_exec, kernel_exec, build_exec, sweep_binary)]))
"""
    names = ("spec", "kernel", "build", "sweep")
    crates = [
        [f"engine/{name}-rs/target/release/ams-{name}", f"engine/{name}-rs/target/.ams-{name}-relink.lock"]
        for name in names
    ]
    packages = [
        [f"engine/blood-target/ams-{name}", f"engine/blood-target/.ams-{name}-relink.lock"] for name in names
    ]
    for value, places in ((None, packages), ("rust", crates), ("blood", packages)):
        ran = in_child(code, value)
        assert ran.returncode == 0, ran.stderr
        assert json.loads(ran.stdout) == places


def test_a_program_is_built_from_the_packages_its_manifest_names():
    """`PROGRAMS` holds each package's dependencies on the others, as the packages' own manifests give them, so a source of a package a program links counts for that program."""

    def linked(package: str) -> set[str]:
        text = (REPO_ROOT / "engine" / package / "package.blood").read_text(encoding="utf-8")
        found = set(re.findall(r'path: "\.\./([^"]+)"', text))
        return found.union({package}, *(linked(name) for name in found))

    for name, program in blood_build.PROGRAMS.items():
        package = f"{name.removeprefix('ams-')}-blood"
        manifest = (REPO_ROOT / "engine" / package / "package.blood").read_text(encoding="utf-8")
        assert f'entry: "{program.entry}"' in manifest
        assert set(program.packages) == linked(package)
        assert program.harfbuzz is ("sweep-blood" in program.packages)
    assert set(blood_build.PROGRAMS) == set(MODULES) == {module.PACKAGE for module in MODULES.values()}


def test_the_sources_are_the_packages_files_without_their_tests(tmp_path):
    package = tmp_path / "engine" / "kernel-blood"
    for name in (
        "main.blood",
        "package.blood",
        "main_tests.blood",
        "below/part.blood",
        ".blood/kept.blood",
        "notes.txt",
    ):
        path = package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    read = [
        path.relative_to(tmp_path).as_posix() for path in blood_build.source_paths(tmp_path, "ams-kernel")
    ]
    assert read == [
        "engine/workspace.blood",
        "engine/package.lock",
        "engine/kernel-blood/below/part.blood",
        "engine/kernel-blood/main.blood",
        "engine/kernel-blood/package.blood",
    ]


def keys(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Every key, stamp and record's lines that cover the programs' sources."""
    spec = fixtures.mini_spec()
    return {
        "deep sweep": artifact_cycle.deep_sweep_skip_lines(root),
        "deep replay": artifact_cycle.deep_replay_structure_stamp(root, spec),
        "locality": run_build.locality_lines(spec, root),
        "memo": run_build.memo_structure_stamp(spec, root),
        "tables' stamp": run_build.tables_inputs(),
        "tables_value": fingerprint.tables_value(root),
        "stage_a": fingerprint.stage_a(root)["pipeline_code"],
        "review_code": fingerprint.review_code_value(root),
        "table driver": run_build.table_driver_digest(root),
        "run_build": artifact_cycle.run_build_skip_lines(root),
        "font suite": artifact_cycle.make_test_font_lines(root),
        "contracts": artifact_cycle.contracts_closure(root),
        "land": landing.code_digest(root / "engine" / "review"),
    }


def test_with_the_rust_programs_no_key_says_anything_of_blood(rust, monkeypatch):
    """The keys are the ones the tools give with nothing of Blood in them: the values stand when the Blood packages cannot be read at all."""
    spec_exec.ensure_built()
    assert blood_build.key_lines(REPO_ROOT) == []
    assert blood_build.key_lines(REPO_ROOT, "ams-kernel") == []
    monkeypatch.setattr(
        blood_build, "_sources_of", lambda *_: pytest.fail("a Rust key read the Blood packages")
    )
    assert programs.ENV not in json.dumps(artifact_cycle.run_build_skip_lines(REPO_ROOT))
    assert programs.LABEL not in run_build.tables_inputs()


def classes(directory: Path) -> Path:
    """A sidecar of behavior classes, without which the sweeps have no key."""
    sidecar = directory / "behavior_classes.json"
    sidecar.write_text(json.dumps({"format": artifact_cycle.BEHAVIOR_CLASSES_FORMAT, "classes": ["a"]}))
    return sidecar


def test_no_key_of_one_language_is_the_others(monkeypatch, tmp_path):
    monkeypatch.setattr(artifact_cycle, "_sha256_path", lambda path: f"digest of {path.name}")
    monkeypatch.setattr("engine.tools.build_fonts.senior_staleness", lambda _root: None)
    monkeypatch.setattr("engine.tools.build_fonts.BUILD_OUT", Path("engine/no-build"))
    monkeypatch.setattr(
        artifact_cycle, "BEHAVIOR_CLASSES", REPO_ROOT / os.path.relpath(classes(tmp_path), REPO_ROOT)
    )
    monkeypatch.setattr(programs, "LANGUAGE", programs.RUST)
    off = keys()
    monkeypatch.setattr(programs, "LANGUAGE", programs.BLOOD)
    on = keys()
    assert [name for name in off if off[name] == on[name]] == []
    version = blood_build.pinned_version(REPO_ROOT)
    assert f"{programs.ENV}\tblood {version}" in on["run_build"]
    assert set(off["run_build"]) < set(on["run_build"])
    assert set(off["deep sweep"]) < set(on["deep sweep"])
    assert on["tables' stamp"].endswith("+programs=blood")


def test_a_blood_key_moves_with_the_sources_the_compiler_and_the_harfbuzz_pin(blood, tmp_path):
    engine = tmp_path / "engine"
    for package in blood_build.PACKAGES:
        (engine / package).mkdir(parents=True)
        (engine / package / "main.blood").write_text("fn main() {}\n", encoding="utf-8")
    (engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
    (engine / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    first = blood_build.key_lines(tmp_path)
    assert first[0] == f"{programs.ENV}\tblood {PIN}"
    assert first[-1] == "engine/sweep-blood/harfbuzz\tunpinned"
    kernel = blood_build.key_lines(tmp_path, "ams-kernel")
    (engine / "sweep-blood" / "main.blood").write_text("fn main() { sweep() }\n", encoding="utf-8")
    assert blood_build.key_lines(tmp_path) != first
    assert blood_build.key_lines(tmp_path, "ams-kernel") == kernel
    (engine / "package.lock").write_text(LOCK_TEXT.replace(PIN, "0.0.8"), encoding="utf-8")
    assert blood_build.key_lines(tmp_path, "ams-kernel")[0] == f"{programs.ENV}\tblood 0.0.8"


SOURCE = """// What the file is for.
namespace ams_kernel

/// A pair.
@derive(Copy, Eq)
pub struct Pair {
    // Its first half.
    a: u64 // trailing note
}
"""


# The seconds a test waits before it edits a source that a build is reading. Linux stamps a file with the time of its last clock tick, so an edit within the same few milliseconds as the write before it leaves the times a build compares as they were.
CLOCK_TICK = 0.02


def write_kernel_source(root: Path, text: str) -> None:
    """Write a source of the kernel's package, from which every program is compiled."""
    (root / "engine" / "kernel-blood" / "main.blood").write_text(text, encoding="utf-8")


def moved_digests(root: Path, edit: Callable[[], object]) -> set[str]:
    """Which of `key_lines`, `code_digest` and `sources_digest` `edit` moves. Each is taken for every program, and must move for all of them or for none."""

    def read() -> dict[str, list[object]]:
        return {
            digest.__name__: [digest(root, name) for name in blood_build.PROGRAMS]
            for digest in (blood_build.key_lines, blood_build.code_digest, blood_build.sources_digest)
        }

    before = read()
    edit()
    after = read()
    moved = {name: [a != b for a, b in zip(before[name], after[name], strict=True)] for name in before}
    assert all(len(set(answers)) == 1 for answers in moved.values()), moved
    return {name for name, answers in moved.items() if answers[0]}


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("What the file is for", "The file's purpose"),
        ("/// A pair", "/// Two numbers"),
        ("    // Its first half.\n", "// Its first half.\n    /// And more of it.\n"),
        ("// What the file is for.\n", ""),
        ("}\n", "}\n// The last line, without an end"),
    ],
)
def test_an_edit_to_whole_line_comments_moves_only_what_a_build_compiles_by(old, new, checkout):
    write_kernel_source(checkout, SOURCE)
    assert old in SOURCE
    edited = SOURCE.replace(old, new)
    assert moved_digests(checkout, lambda: write_kernel_source(checkout, edited)) == {"sources_digest"}


@pytest.mark.parametrize(
    ("path", "text", "edited"),
    [
        ("kernel-blood/main.blood", SOURCE, SOURCE.replace("a: u64", "a: u32")),
        ("kernel-blood/main.blood", SOURCE, SOURCE.replace("trailing note", "reworded note")),
        ("kernel-blood/package.blood", "// A package.\nPackage {}\n", "// The package.\nPackage {}\n"),
        ("workspace.blood", "// All of them.\nWorkspace {}\n", "// The four.\nWorkspace {}\n"),
    ],
    ids=["code", "trailing comment", "package manifest", "workspace manifest"],
)
def test_an_edit_to_code_or_to_a_manifest_moves_every_digest(path, text, edited, checkout):
    """A trailing comment counts with its line, and a manifest counts whole, as a crate's does."""
    file = checkout / "engine" / path
    file.write_text(text, encoding="utf-8")
    assert moved_digests(checkout, lambda: file.write_text(edited, encoding="utf-8")) == {
        "key_lines",
        "code_digest",
        "sources_digest",
    }


@pytest.mark.parametrize(
    ("literal", "read"),
    [
        ('"a\n// ONE\n"', True),
        ('r"\\"; let t = r"\n// ONE\n"', True),
        ('r#"a "quoted" word\n// ONE\n"#', True),
        ('r##"a"#\n// ONE\n"##', True),
        ('"""\n    // ONE\n    """', True),
        ('"""\n    a "quoted" \\""" word\n    // ONE\n    """', True),
        ('b"a ${\n// ONE\n"', True),
        ('c"a\n// ONE\n"', True),
        ('"a ${f("}")} $$${x}\n// ONE\n"', True),
        ('"a ${f("\n// ONE\n")}"', True),
        ('\'"\'; let t = "\n// ONE\n"', True),
        ("'\\''; let t = \"\n// ONE\n\"", True),
        ('r#r"a \\" b\n// ONE\n \\" c"', False),
        ('r#b"x ${ "\n// ONE\n" } y"', False),
        ('r#c"x ${ "\n// ONE\n" } y"', False),
    ],
)
def test_a_line_inside_a_string_counts_whatever_it_begins_with(literal, read, checkout):
    """Every form of a Blood string runs over line ends. After a form the reader reads, a comment is still left out, so it finds the string's end; a name written `r#r` before a string makes the source count whole."""
    source = f"let s = {literal}\n// comment\nlet n = 1\n"
    write_kernel_source(checkout, source)
    edited = source.replace("ONE", "TWO")
    assert "key_lines" in moved_digests(checkout, lambda: write_kernel_source(checkout, edited))
    commented = edited.replace("// comment", "// reworded")
    moved = moved_digests(checkout, lambda: write_kernel_source(checkout, commented))
    assert ("key_lines" not in moved) is read


@pytest.mark.parametrize(
    "source",
    [
        "let n = 1 // note\rlet m = 2\n// comment\n",
        '#!/usr/bin/env "blood\nlet s = "\n// text\n" // "\n',
        'let s = "a\n// comment\n',
        'let s = r#"a"\n// comment\n',
        'let s = """\n// comment\n',
        'let s = "a ${x\n// comment\n',
        "let c = 'a\n// comment\n",
        'let s = sh"a"\n// comment\n',
    ],
)
def test_a_source_the_reader_is_not_sure_of_counts_whole(source, tmp_path):
    path = tmp_path / "main.blood"
    path.write_bytes(source.encode())
    assert blood_build._code_digest(path) == crate_build._file_digest(path)


BLIND_DERIVE = r"(?:std\.)?(?:Copy|Eq|Hash|Ord|Show)"


def derives_that_may_read_comments(source: str) -> list[str]:
    """The derives in `source` that may compile a `///` comment into the program, as `cli.Command` compiles one into its help: each that names more than the derives known not to, and each spelled in any way but the plain one."""
    return [
        found
        for found in re.findall(r"@(?:\s|//[^\n]*\n)*(?:r#)?deriv\w*(?:\([^()]*\))?", source)
        if not re.fullmatch(rf"@derive\({BLIND_DERIVE}(?:, {BLIND_DERIVE})*\)", found)
    ]


@pytest.mark.parametrize(
    ("source", "caught"),
    [
        ("@derive(Copy, std.Eq, Hash, Ord, Show)", False),
        ("@derive(cli.Command)", True),
        ("@derive(Eq, cli.Command)", True),
        ('@derive(Eq, cli.Command(about: f("x")))', True),
        ("@deriver(help_of)", True),
        ("@r#derive(Eq)", True),
        ("@ derive(Eq)", True),
        ("@ // why\nderive(Eq)", True),
    ],
)
def test_the_check_of_the_derives_catches_every_spelling(source, caught):
    assert bool(derives_that_may_read_comments(f"{source}\npub struct Pair {{}}\n")) is caught


def test_every_source_of_the_packages_is_read_and_compiles_no_comment_in():
    """The reader's two assumptions about the packages: it falls back to the bytes of none of them, and leaving `///` lines out hides nothing a program holds."""
    sources = {
        path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in blood_build._sources_of(REPO_ROOT, blood_build.PACKAGES)
        if path.suffix == ".blood" and path.name not in blood_build.MANIFEST_NAMES
    }
    assert sources
    assert [name for name, text in sources.items() if blood_build._without_comments(text) is None] == []
    found = {name: derives_that_may_read_comments(text) for name, text in sources.items()}
    assert {name: derives for name, derives in found.items() if derives} == {}


def test_the_harfbuzz_pin_moves_the_code_of_the_programs_that_compile_it(checkout):
    def pin(digest: str) -> dict[str, str]:
        (checkout / "uv.lock").write_text(
            f'[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = {{ url = "https://example.invalid/x.tar.gz", hash = "sha256:{digest}" }}\n',
            encoding="utf-8",
        )
        return {name: blood_build.code_digest(checkout, name) for name in blood_build.PROGRAMS}

    before, after = pin("ab" * 32), pin("cd" * 32)
    assert {name for name in before if before[name] != after[name]} == {"ams-sweep", "ams-build"}


def test_the_engine_suites_closure_holds_a_package_source_whole(checkout):
    """As it holds a crate's, because a test can read a comment."""
    write_kernel_source(checkout, SOURCE)
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    key, labels = artifact_cycle.contracts_closure(checkout)
    write_kernel_source(checkout, SOURCE.replace("A pair", "Two numbers"))
    moved_key, moved = artifact_cycle.contracts_closure(checkout)
    assert labels is not None and moved is not None
    assert moved_key != key
    assert {name for name in labels if labels[name] != moved[name]} == {"engine/kernel-blood/main.blood"}


@pytest.mark.parametrize("module", [kernel_exec, build_exec], ids=lambda module: module.PACKAGE)
def test_an_edit_to_comments_leaves_the_program_usable_where_nothing_builds(module, checkout):
    """As with a crate (engine/test_crate_build.py): a caller that builds nothing goes on running the program after an edit to comments alone, and a build compiles the edit. An edit to code, or a program no build recorded, is refused."""
    write_kernel_source(checkout, SOURCE)
    assert module.runs_other_code()
    module.cargo_build()
    assert not module.runs_other_code()
    record = crate_build.record_path(module.BINARY)
    for old, new, same in (("A pair", "Two numbers", True), ("a: u64", "a: u32", False)):
        write_kernel_source(checkout, SOURCE.replace(old, new))
        assert module.runs_other_code() is not same
        assert not crate_build.current(module.BINARY, record, module.sources_digest())
    module.cargo_build()
    assert len(compiles(checkout)) == 2
    assert not module.runs_other_code()
    module.BINARY.write_text("another program", encoding="utf-8")
    assert module.runs_other_code()


@pytest.mark.parametrize("built", [False, True], ids=["first build", "current program"])
def test_an_edit_during_a_build_never_passes_for_what_was_compiled(built, checkout, monkeypatch):
    """The edit lands between the two digests a build takes. A build that compiles does it again, and one that finds its program current leaves a record that names the code before the edit."""
    write_kernel_source(checkout, SOURCE)
    if built:
        kernel_exec.cargo_build()
    digest_sources = kernel_exec.sources_digest
    edits = [SOURCE.replace("a: u64", "a: u32")]

    def digest_then_edit() -> str:
        digest = digest_sources()
        if edits:
            time.sleep(CLOCK_TICK)
            write_kernel_source(checkout, edits.pop())
        return digest

    with monkeypatch.context() as edited:
        edited.setattr(kernel_exec, "sources_digest", digest_then_edit)
        kernel_exec.cargo_build()
    assert len(compiles(checkout)) == (1 if built else 2)
    assert kernel_exec.runs_other_code() is built


def test_neither_language_reruns_only_a_part_of_the_others_build(monkeypatch):
    """After a switch the last green build is neither a plain skip, nor a font-only rebuild, nor a gates-only rerun, in either direction."""

    def lines(language: str) -> dict[str, str]:
        monkeypatch.setattr(programs, "LANGUAGE", language)
        return dict(line.split("\t", 1) for line in artifact_cycle.run_build_skip_lines(REPO_ROOT))

    held = {language: lines(language) for language in (programs.RUST, programs.BLOOD)}
    for mine, other in ((programs.RUST, programs.BLOOD), (programs.BLOOD, programs.RUST)):
        record = {"fingerprint": "green", "files": held[mine]}
        assert programs.ENV in (artifact_cycle.moved_input_labels(record, held[other]) or [])
        assert artifact_cycle.kern_only_rebuild(record, held[other]) is None
        assert artifact_cycle.gates_only_rerun(record, held[other]) is None


def test_a_tests_closure_holds_the_language_that_ran_it(monkeypatch):
    """A green of the engine suite skips nothing after a switch, and under Blood an edit to a package reruns every test that ran a program."""
    main = "engine/kernel-blood/main.blood"
    base = {"engine/test_a.py": "1", main: "1"}
    under_blood = {**base, programs.ENV: "blood 0.0.7"}
    test = {"reads": [], "modules": ["engine/test_a.py"], "crates": ["engine/kernel-rs/"]}
    closures = {
        "tests": {"engine/test_a.py::t": {**test, "untraced_inputs": False}},
        "static": {"engine/test_a.py": ["engine/test_a.py"]},
        "import_reads": {},
    }
    monkeypatch.setattr(
        contracts_closure, "closure_of", lambda _closures, _test, crates: crates["engine/kernel-rs/"]
    )
    for stored, current in ((base, under_blood), (under_blood, base)):
        selection = contracts_closure.select({"files": stored, "closures": closures}, current)
        assert not selection.skip
        assert programs.ENV in (selection.reason or "")
    edited = {**under_blood, main: "2"}
    assert not contracts_closure.select({"files": under_blood, "closures": closures}, edited).skip
    assert contracts_closure.select({"files": base, "closures": closures}, {**base, main: "2"}).skip


def write_glyph_names(root: Path, text: str, held: str | None = None) -> None:
    """Write the glyph-name map as `text`, and the package's copy as `held`, the same text by default."""
    (root / blood_build.GLYPH_NAMES).write_text(text, encoding="utf-8")
    source = f'pub const GLYPH_NAMES_YAML: str = r#"{text if held is None else held}"#\n'
    (root / blood_build.GLYPH_NAMES_SOURCE).write_text(source, encoding="utf-8")


@pytest.fixture
def checkout(tmp_path, monkeypatch, blood) -> Path:
    """A checkout with the four packages and a compiler of the pinned version on the PATH."""
    engine = tmp_path / "engine"
    for package in blood_build.PACKAGES:
        (engine / package).mkdir(parents=True)
        (engine / package / "main.blood").write_text(f"{package}\n", encoding="utf-8")
    (engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
    (engine / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    write_glyph_names(tmp_path, "space: 0x0020\n")
    monkeypatch.setattr(blood_build, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", lambda _root: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    install(tmp_path, monkeypatch, PIN)
    (tmp_path / "fetched").touch()
    for name, module in MODULES.items():
        monkeypatch.setattr(module, "BLOOD", True)
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(module, "BINARY", tmp_path / blood_build.TARGET / name)
        monkeypatch.setattr(module, "LOCK_PATH", tmp_path / blood_build.TARGET / f".{name}-relink.lock")
    return tmp_path


def install(root: Path, monkeypatch, version: str) -> None:
    """Put a `blood` that says it is `version` on the PATH: it logs each compile and its workers, and writes a program that exits 2 as the real ones do without arguments. The entry whose package holds `broken` fails. It holds the pinned packages while a file `fetched` is there, which a fetch makes unless a file `offline` is, and logs every `blood pkg`, and with each command the version that `BLOOD_TOOLCHAIN` asks for."""
    home = root / "bin"
    home.mkdir(exist_ok=True)
    command = home / "blood"
    command.write_text(
        f"""#!/bin/sh
echo "$1 ${{BLOOD_TOOLCHAIN:-default}}" >> "{root}/toolchains"
if [ "$1" = --version ]; then echo "blood {version} (#0)"; exit 0; fi
if [ "$1" = pkg ]; then
  echo "$*" >> "{root}/fetches"
  [ -e "{root}/fetched" ] && exit 0
  [ "$3" = --offline ] && exit 1
  [ -e "{root}/offline" ] && {{ printf 'pkg: git: fatal: unable to access it:\n  Could not resolve host\n'; exit 1; }}
  touch "{root}/fetched"; exit 0
fi
echo "$2 $BLOOD_JOBS $BLOOD_THREADS" >> "{root}/compiles"
[ -x "{root}/during" ] && "{root}/during"
if grep -q broken kernel-blood/main.blood; then echo "error: broken"; exit 3; fi
printf '#!/bin/sh\\nexit 2\\n' > "$4"
chmod +x "$4"
""",
        encoding="utf-8",
    )
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}:/usr/bin:/bin")


def compiles(root: Path) -> list[str]:
    log = root / "compiles"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.parametrize("name", MODULES)
def test_a_program_is_compiled_once_until_a_source_changes(name, checkout, monkeypatch):
    for variable in blood_build.WORKER_VARIABLES:
        monkeypatch.delenv(variable, raising=False)
    module = MODULES[name]
    compile_line = (
        f"{blood_build.PROGRAMS[name].entry} {blood_build.BUILD_WORKERS} {blood_build.BUILD_WORKERS}"
    )
    module.cargo_build()
    assert compiles(checkout) == [compile_line]
    assert crate_build.current(module.BINARY, crate_build.record_path(module.BINARY), module.sources_digest())
    with monkeypatch.context() as bare:
        bare.setenv("PATH", "/usr/bin:/bin")
        module.cargo_build()
    assert compiles(checkout) == [compile_line]
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    module.cargo_build()
    assert compiles(checkout) == [compile_line] * 2


@pytest.mark.parametrize("name", MODULES)
def test_a_compile_the_sources_moved_under_is_made_again(name, checkout):
    """The stand-in's first compile is given a program of the old sources and an edit made meanwhile; a source that moves under every compile is refused, with no record left."""
    module = MODULES[name]
    source = checkout / "engine" / "kernel-blood" / "main.blood"
    during = checkout / "during"
    during.write_text(
        f'#!/bin/sh\nsleep {CLOCK_TICK}\n[ -e "{checkout}/once" ] || echo edited >> "{source}"\ntouch "{checkout}/once"\n'
    )
    during.chmod(0o755)
    module.cargo_build()
    assert len(compiles(checkout)) == 2
    assert crate_build.current(module.BINARY, crate_build.record_path(module.BINARY), module.sources_digest())
    during.write_text(f'#!/bin/sh\nsleep {CLOCK_TICK}\necho again >> "{source}"\n')
    source.write_text("edited again\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=f"changed during each of {crate_build.ATTEMPTS} builds"):
        module.cargo_build()
    assert not crate_build.record_path(module.BINARY).exists()


def test_the_sweep_build_watches_the_lock_that_pins_harfbuzz(checkout):
    assert checkout / "uv.lock" in sweep_binary._watched_paths()


def test_a_program_that_fails_its_first_run_leaves_no_record(checkout, monkeypatch):
    def fails() -> None:
        raise spec_exec.SpecRunError("exited 9 on its first run")

    monkeypatch.setattr(spec_exec, "_finish_first_exec_scan", fails)
    with pytest.raises(spec_exec.SpecRunError):
        spec_exec.cargo_build()
    assert not crate_build.record_path(spec_exec.BINARY).exists()


def test_a_compile_writes_under_its_own_process_and_clears_what_a_dead_one_left(checkout):
    """A compiler that outlives a killed build writes the name of that build's process, which no later build takes."""
    target = checkout / blood_build.TARGET
    target.mkdir(parents=True)
    left = [target / name for name in (".ams-spec.new", ".ams-spec.1.new")]
    for path in left:
        path.write_text("the program of a killed build", encoding="utf-8")
    other = target / ".ams-build.1.new"
    other.write_text("another program's", encoding="utf-8")
    during = checkout / "during"
    during.write_text(f'#!/bin/sh\nps -o args= -p $PPID > "{checkout}/argv"\n')
    during.chmod(0o755)
    spec_exec.cargo_build()
    assert f".ams-spec.{os.getpid()}.new" in (checkout / "argv").read_text()
    assert not any(path.exists() for path in left)
    assert other.exists()
    assert sorted(path.name for path in target.glob(".ams-spec*")) == [
        ".ams-spec-relink.lock",
        ".ams-spec.sources",
    ]


@pytest.mark.parametrize("name", [name for name, program in blood_build.PROGRAMS.items() if program.harfbuzz])
def test_the_harfbuzz_source_is_put_in_place_under_the_store_lock(name, checkout, monkeypatch):
    """Two programs compile it under relink locks of their own, so the store's lock is what keeps one from replacing the tree the other copies or compiles."""
    tried: list[bool] = []

    def ensure(_root):
        with (checkout / blood_build.TARGET / blood_build.STORE_LOCK_NAME).open("w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                tried.append(True)

    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", ensure)
    MODULES[name].cargo_build()
    assert tried == [True]


def test_an_incomplete_harfbuzz_tree_is_copied_again(tmp_path):
    """The stamp describes the files, so a tree that lost one, or was stamped by its pin alone, does not pass for whole; a whole one is left alone."""
    source = blood_harfbuzz.harfbuzz_source
    pin = source.SdistPin("1.0", "https://example.invalid/x.tar.gz", "ab" * 32)
    (tmp_path / "uv.lock").write_text(
        f'[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = {{ url = "{pin.url}", hash = "sha256:{pin.sha256}" }}\n'
    )
    crate = source.source_dir(tmp_path, pin)
    (crate / "below").mkdir(parents=True)
    for name in (source.AMALGAMATION, "hb.hh", "below/part.hh"):
        (crate / name).write_text(name, encoding="utf-8")
    (crate.parent / source.STAMP_NAME).write_text(pin.sha256 + "\n")
    (tmp_path / "engine" / "sweep-blood").mkdir(parents=True)

    def names(tree: Path) -> list[str]:
        return sorted(path.relative_to(tree).as_posix() for path in tree.rglob("*") if path.is_file())

    tree = blood_harfbuzz.ensure_package_source(tmp_path)
    assert names(tree) == names(crate)
    held = tree.stat().st_ino
    assert blood_harfbuzz.ensure_package_source(tmp_path).stat().st_ino == held
    (tree / "hb.hh").unlink()
    assert names(blood_harfbuzz.ensure_package_source(tmp_path)) == names(crate)
    (tree / "below" / "part.hh").unlink()
    (tree.parent / source.STAMP_NAME).write_text(pin.sha256 + "\n")
    assert names(blood_harfbuzz.ensure_package_source(tmp_path)) == names(crate)
    assert [path.name for path in (tmp_path / source.STORE).iterdir()] == [crate.parent.name]


@pytest.mark.parametrize("name", MODULES)
def test_a_glyph_name_map_the_package_does_not_hold_stops_the_build_in_one_line(name, checkout):
    """The sweep package holds the map's text by hand, so an edit to the file alone stops every program built from it, one already built too, and copying the text lets it build."""
    module = MODULES[name]
    module.cargo_build()
    write_glyph_names(checkout, "space: 0x0020\na: 0x0061\n", held="space: 0x0020\n")
    if "sweep-blood" not in blood_build.PROGRAMS[name].packages:
        module.cargo_build()
        assert len(compiles(checkout)) == 1
        return
    with pytest.raises(RuntimeError) as refused:
        module.cargo_build()
    message = str(refused.value)
    assert "\n" not in message
    assert (
        "engine/sweep-blood/glyph_names.blood does not hold the text of postscript_glyph_names.yaml"
        in message
    )
    assert "copy the file's text" in message
    assert len(compiles(checkout)) == 1
    write_glyph_names(checkout, "space: 0x0020\na: 0x0061\n")
    module.cargo_build()
    assert len(compiles(checkout)) == 2


def test_the_environments_worker_counts_stand():
    environment = blood_build.build_environment({"BLOOD_JOBS": "6", "BLOOD_DB": "/elsewhere"})
    assert environment["BLOOD_JOBS"] == "6"
    assert environment["BLOOD_THREADS"] == str(blood_build.BUILD_WORKERS)
    assert "BLOOD_DB" not in environment
    assert environment["BLOOD_TOOLCHAIN_AUTO"] == "0"


@pytest.mark.parametrize("name", MODULES)
def test_a_failed_compile_leaves_no_record_that_passes_for_current(name, checkout):
    module = MODULES[name]
    module.cargo_build()
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("broken\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"did not build \(blood exited 3\):\nerror: broken"):
        module.cargo_build()
    assert not crate_build.current(
        module.BINARY, crate_build.record_path(module.BINARY), module.sources_digest()
    )


@pytest.mark.parametrize("name", MODULES)
def test_a_missing_or_other_compiler_is_one_line(name, checkout, monkeypatch):
    module = MODULES[name]
    install(checkout, monkeypatch, "0.0.9")
    with pytest.raises(RuntimeError) as other:
        module.cargo_build()
    assert "is Blood 0.0.9, and engine/package.lock pins 0.0.7" in str(other.value)
    (checkout / "bin" / "blood").write_text("#!/bin/sh\necho 'toolchain not installed' >&2\nexit 2\n")
    with pytest.raises(RuntimeError) as not_installed:
        module.cargo_build()
    assert "does not run as Blood 0.0.7, which engine/package.lock pins" in str(not_installed.value)
    assert "(it says: toolchain not installed)" in str(not_installed.value)
    for wrong in (other, not_installed):
        assert f"run `{checkout / 'bin' / 'blood'} toolchain install 0.0.7`" in str(wrong.value)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with pytest.raises(RuntimeError) as missing:
        module.cargo_build()
    assert "no blood on PATH or at ~/.blood/bin/blood: install Blood 0.0.7" in str(missing.value)
    for error in (other, not_installed, missing):
        assert "\n" not in str(error.value)
        assert "or set AMS_PROGRAMS=rust to run the Rust programs" in str(error.value)
    assert compiles(checkout) == []


@pytest.mark.parametrize("name", MODULES)
def test_packages_this_machine_lacks_are_downloaded_once(name, checkout, capsys):
    """The compiler says whether it holds what the lock pins; only when it does not is it asked to download, with one line that says so, and a build that compiles nothing asks nothing."""
    module = MODULES[name]
    (checkout / "fetched").unlink()
    module.cargo_build()
    said = capsys.readouterr().err
    assert said.count("downloading the Blood packages that engine/package.lock pins\n") == 1
    log = checkout / "fetches"
    assert log.read_text().splitlines() == ["pkg fetch --offline", "pkg fetch"]
    module.cargo_build()
    assert len(log.read_text().splitlines()) == 2
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    module.cargo_build()
    assert log.read_text().splitlines()[2:] == ["pkg fetch --offline"]
    assert "downloading" not in capsys.readouterr().err


@pytest.mark.parametrize("name", MODULES)
def test_packages_that_cannot_be_downloaded_are_one_line(name, checkout):
    (checkout / "fetched").unlink()
    (checkout / "offline").touch()
    with pytest.raises(RuntimeError) as refused:
        MODULES[name].cargo_build()
    message = str(refused.value)
    assert "\n" not in message
    assert "lacks the packages that engine/package.lock pins" in message
    assert "unable to access it: Could not resolve host" in message
    assert "with a network connection, or set AMS_PROGRAMS=rust to run the Rust programs" in message
    assert compiles(checkout) == []


def test_the_pinned_version_runs_beside_another_default_toolchain(checkout, monkeypatch):
    """`blood` runs the installed version that `BLOOD_TOOLCHAIN` names, so a project that made another one the default stops no build here, and the version check, the download and the compile all run the pinned one, which the keys name; a version the caller states stands."""
    monkeypatch.delenv("BLOOD_TOOLCHAIN", raising=False)
    (checkout / "fetched").unlink()
    command = checkout / "bin" / "blood"
    text = command.read_text().replace(f"blood {PIN} (#0)", "blood ${BLOOD_TOOLCHAIN:-0.0.9} (#0)")
    command.write_text(text)
    assert blood_build.find_compiler(checkout) == str(command)
    spec_exec.cargo_build()
    assert (checkout / "toolchains").read_text().splitlines() == [
        f"--version {PIN}",
        f"--version {PIN}",
        f"pkg {PIN}",
        f"pkg {PIN}",
        f"build {PIN}",
    ]
    environment = {**os.environ, "BLOOD_TOOLCHAIN": "0.0.8"}
    with pytest.raises(blood_build.BloodError, match="is Blood 0.0.8") as stated:
        blood_build.find_compiler(checkout, environment)
    assert "unset BLOOD_TOOLCHAIN, which names 0.0.8" in str(stated.value)


@pytest.mark.parametrize("name", MODULES)
def test_a_download_and_a_compile_hold_the_store_lock(name, checkout, monkeypatch):
    """Two programs of one checkout that build at once share its store and the machine's package cache, so neither command runs while another process holds the lock."""
    (checkout / "fetched").unlink()
    held: list[tuple[str, bool]] = []
    run = subprocess.run

    def watched(argv, **options):
        if len(argv) > 1 and argv[1] in ("pkg", "build"):
            with (checkout / blood_build.TARGET / blood_build.STORE_LOCK_NAME).open("w") as handle:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held.append((argv[1], True))
                else:
                    held.append((argv[1], False))
        return run(argv, **options)

    monkeypatch.setattr(subprocess, "run", watched)
    MODULES[name].cargo_build()
    assert held == [("pkg", True), ("pkg", True), ("build", True)]


def test_the_installers_own_directory_is_searched_after_the_path(checkout, monkeypatch):
    installed = checkout / "home" / ".blood" / "bin"
    installed.mkdir(parents=True)
    (checkout / "bin" / "blood").rename(installed / "blood")
    assert blood_build.find_compiler(checkout) == str(installed / "blood")


@pytest.mark.parametrize("name", [name for name, program in blood_build.PROGRAMS.items() if program.harfbuzz])
def test_a_harfbuzz_source_that_cannot_be_had_is_one_line(name, checkout, monkeypatch):
    def unavailable(_root):
        raise blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError("the download failed")

    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", unavailable)
    with pytest.raises(
        RuntimeError, match="HarfBuzz source is not available: the download failed"
    ) as refused:
        MODULES[name].cargo_build()
    assert "\n" not in str(refused.value)


def test_the_commands_whose_result_leaves_this_machine_refuse_the_other_language(
    rust, monkeypatch, capsys, tmp_path
):
    """The default is what every other machine runs, so a snapshot or a release made with the other language is refused before anything is written, with the way back. The release's dry run and its rehearsal's name it among the refusals."""
    monkeypatch.setattr(accept, "run", lambda **_: pytest.fail("a refused accept ran"))
    assert accept.main(["--apply", "--autosave", str(tmp_path / "store.json")]) == 1
    said = capsys.readouterr().out
    assert said.startswith("ERROR: the accept refuses: AMS_PROGRAMS=rust is set")
    assert "Nothing was written." in said
    assert "remakes with the Blood programs; run it with AMS_PROGRAMS unset" in said
    monkeypatch.setattr(accept, "run", lambda **_: 0)
    assert accept.main(["--autosave", str(tmp_path / "store.json")]) == 1
    assert "--apply would refuse: the accept refuses: AMS_PROGRAMS=rust is set" in capsys.readouterr().out
    for name in ("_check_tree", "_check_fonts", "_check_suites", "_check_copyright_year", "_check_fontlog"):
        monkeypatch.setattr(release_fonts, name, lambda *_: None)
    monkeypatch.setattr(release_fonts, "_check_release_and_tag", lambda *_: None)

    def never(argv):
        pytest.fail(f"a refused release ran {argv}")

    for arguments in ([], ["--apply"], ["--rehearse"], ["--rehearse", "--apply"]):
        assert release_fonts.main(arguments, runner=never) == 1
        said = capsys.readouterr().out
        assert "REFUSE  the upload refuses: AMS_PROGRAMS=rust is set, and a release carries the Blood" in said
    with pytest.raises(SystemExit, match="the take refuses: AMS_PROGRAMS=rust is set"):
        snapshot.main(["take", "--tables", str(tmp_path / "tables"), "--home", str(tmp_path / "home")])
    assert not (tmp_path / "home").exists()


@pytest.mark.parametrize("value", [None, programs.RUST, programs.BLOOD])
def test_the_fault_kits_builds_run_the_language_whose_sources_its_rows_patch(value, monkeypatch):
    """The kit's steps are handed the language of its manifest, which is the one the process runs, whatever the environment says by then."""
    monkeypatch.setattr(programs, "LANGUAGE", value or programs.DEFAULT)
    monkeypatch.delenv(programs.ENV, raising=False)
    language = fault_kit.load_manifest().language
    assert language == (value or programs.DEFAULT)
    assert fault_kit.step_env(REPO_ROOT, ["qsPea"], language)[programs.ENV] == language


def test_each_language_keeps_its_own_record_of_the_long_runs():
    """A green deep sweep or deep replay over one language's programs leaves the other's record on disk."""
    code = """
import json
from engine.tools import artifact_cycle, cycle_paths
print(json.dumps([path.name for path in (cycle_paths.DEEP_SWEEP_GREEN, cycle_paths.TARGETED_SWEEP_GREEN, cycle_paths.DEEP_REPLAY_GREEN, cycle_paths.DEEP_REPLAY_EVERY_SET_GREEN, artifact_cycle.deep_replay_green_path("/elsewhere"), artifact_cycle.deep_replay_green_path("/elsewhere", shipped=True))]))
"""
    stems = ("deep-sweep", "targeted-sweep", *("deep-replay", "deep-replay-every-set") * 2)
    for value, ending in ((None, "green-blood.json"), ("rust", "green.json"), ("blood", "green-blood.json")):
        ran = in_child(code, value)
        assert ran.returncode == 0, ran.stderr
        assert json.loads(ran.stdout) == [f"{stem}-{ending}" for stem in stems]


@pytest.mark.parametrize("language", [programs.RUST, programs.BLOOD])
def test_the_memory_series_says_which_kernel_it_measured(language, monkeypatch, tmp_path):
    """The Blood kernel's line names it and its compiler and goes to a record of its own, so neither language's line passes for the other's; the Rust kernel's line has no such field."""
    monkeypatch.setattr(programs, "LANGUAGE", language)
    monkeypatch.setattr(memory_series, "ROOT", tmp_path)
    monkeypatch.setattr(memory_series.spec_load, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(kernel_exec, "cargo_build", lambda: None)
    monkeypatch.setattr(memory_series, "prepare_tree", lambda tree, _binary: tree.mkdir(parents=True))
    monkeypatch.setattr(memory_series.kernel_io, "write_spec", lambda _spec, _path: None)
    monkeypatch.setattr(memory_series, "_head", lambda: "head")
    monkeypatch.setattr(memory_series.os, "sync", lambda: None)
    monkeypatch.setattr(memory_series.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        memory_series, "measure_step", lambda *_, **__: {"written": {"end": None, "after": None}}
    )
    monkeypatch.delenv("AMS_RUNES", raising=False)
    assert memory_series.main(["--configs", "default"]) == 0
    kept = {path.name: json.loads(path.read_text()) for path in (tmp_path / "var" / "keep").iterdir()}
    if language == programs.BLOOD:
        (line,) = [kept["memory-series-blood.txt"]]
        assert line[programs.LABEL] == f"blood {blood_build.pinned_version(REPO_ROOT)}"
    else:
        (line,) = [kept["memory-series.txt"]]
        assert programs.LABEL not in line
    assert len(kept) == 1


@pytest.mark.parametrize("value", [programs.RUST, programs.BLOOD])
def test_a_snapshot_is_remade_with_the_default_of_the_commit_that_took_it(value, monkeypatch):
    """The tree the remake exports reads its own default, so nothing this checkout runs with reaches it."""
    monkeypatch.setenv(programs.ENV, value)
    assert programs.ENV not in accept.remake_environment()


def test_the_timings_journal_keeps_the_languages_apart(monkeypatch, tmp_path):
    """A line written over the Blood programs names them, and each language's budgets are read against its own lines alone; a line of the Rust programs is the line it is without the setting."""
    journal = tmp_path / "timings.ndjson"
    for language in (programs.RUST, programs.BLOOD):
        monkeypatch.setattr(programs, "LANGUAGE", language)
        assert cycle_timings._append_entry(journal, {"kind": "pool", "unit": language}) is None
    lines = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert lines == [
        {"kind": "pool", "unit": "rust"},
        {"kind": "pool", "unit": "blood", programs.LABEL: "blood"},
    ]
    for language in (programs.RUST, programs.BLOOD):
        monkeypatch.setattr(programs, "LANGUAGE", language)
        assert [line["unit"] for line in lines if calibrate_budgets.of_these_programs(line)] == [language]


@pytest.mark.parametrize("language", [programs.RUST, programs.BLOOD])
def test_each_reader_of_the_journal_takes_its_own_languages_lines(language, monkeypatch, tmp_path, capsys):
    """The reporter, the calibration and the write meter's ceiling: a run over the other language's programs moves no figure any of them gives, and the reporter says what it leaves out."""
    journal = tmp_path / "timings.ndjson"
    host = "h"
    for written, seconds in ((programs.RUST, 100.0), (programs.BLOOD, 900.0)):
        monkeypatch.setattr(programs, "LANGUAGE", written)
        for entry in (
            {"kind": "run", "run": written, "host": host, "elapsed_s": seconds},
            {
                "kind": "step",
                "run": written,
                "host": host,
                "name": "make-test",
                "elapsed_s": seconds,
                "peak_rss_bytes": int(seconds),
            },
            {
                "kind": "check",
                "run": None,
                "host": host,
                "check": "make-test",
                "outcome": "green",
                "elapsed_s": seconds,
            },
            {
                "kind": "step",
                "run": written,
                "host": host,
                "name": "build",
                "elapsed_s": 0.0,
                "inner": [{"label": "readback", "settle_format2": int(seconds)}],
            },
            {"kind": "pool", "host": host, "unit": "font-suite", "worker_peak_rss_bytes": [int(seconds)]},
        ):
            assert cycle_timings._append_entry(journal, entry) is None
    monkeypatch.setattr(programs, "LANGUAGE", language)
    mine, other = ("100", "900") if language == programs.RUST else ("900", "100")
    left_out = programs.BLOOD if language == programs.RUST else programs.RUST
    for view in ("--by-step", "--by-outcome", "--runs=8"):
        assert cycle_timings.main(["--journal", str(journal), view]) == 0
        out = capsys.readouterr().out
        assert "1 runs recorded\n2 runs and checks over the" in out
        assert f"the {left_out} programs are left out" in out
        if view != "--by-outcome":
            assert f"{mine}.0s" in out and f"{other}.0s" not in out
    readings = cycle_timings.readback_readings(journal)
    assert [reading["settle_format2"] for reading in readings] == [int(mine)]
    read: dict[str, list] = {}

    def rows(pool_records, steps_by_run, **_):
        read["pools"] = [peak for record in pool_records for peak in record["worker_peak_rss_bytes"]]
        read["steps"] = [
            step["peak_rss_bytes"]
            for steps in steps_by_run.values()
            for step in steps
            if "peak_rss_bytes" in step
        ]
        return []

    monkeypatch.setattr(calibrate_budgets, "build_rows", rows)
    calibrate_budgets.main(["--journal", str(journal)])
    capsys.readouterr()
    assert read == {"pools": [int(mine)], "steps": [int(mine)]}

    def unread(_device):
        raise OSError("no meter here")

    seen: list[str] = []
    monkeypatch.setattr(
        cycle_timings, "previous_pass_alphabet", lambda _host, runs: seen.extend(run["run"] for run in runs)
    )
    cycle_timings.CycleTimings(journal, meter=unread).finish({})
    assert seen == [language]


def test_the_comparison_names_real_differences_apart_from_the_folders_own_name(tmp_path):
    first, second = tmp_path / "rust", tmp_path / "blood"
    for home in (first, second):
        (home / "below").mkdir(parents=True)
        (home / "same").write_bytes(b"\x00same")
        (home / "below" / "report.json").write_text(
            json.dumps({"font": str(home / "a.otf")}), encoding="utf-8"
        )
    same = blood_compare.compare(first, second)
    assert not same.real
    assert same.folder == ("below/report.json",)
    assert blood_compare.report_lines(same) == [
        "differs only in the folder it names: below/report.json",
        "blood-compare: the two builds agree: 2 files in both, 0 of them different, 1 different only in the folder they name, 0 in one build only",
    ]
    (first / "a.otf").write_bytes(b"one")
    (second / "a.otf").write_bytes(b"two")
    (second / "more").write_bytes(b"")
    found = blood_compare.compare(first, second)
    assert found.real
    assert blood_compare.report_lines(found)[:3] == [
        "only in blood: more",
        "differs: a.otf",
        "differs only in the folder it names: below/report.json",
    ]


@pytest.fixture
def comparison(monkeypatch, tmp_path):
    """`make blood-compare` over builds a stand-in child leaves: `left` gives each language's files, and one it does not name fails after it wrote its answer. Yields `left` and the environments the children had."""
    home = tmp_path / "tmp" / "blood-compare"
    monkeypatch.setattr(blood_compare, "ROOT", tmp_path)
    monkeypatch.setattr(blood_compare, "HOME", home)
    monkeypatch.setattr(blood_compare.blood_build, "find_compiler", lambda _root: "blood")
    monkeypatch.setattr(blood_compare, "_sources", lambda: "still")
    left: dict[str, dict[str, bytes]] = {
        language: {"a.otf": b"one", "report.json": str(home / language).encode()}
        for language in blood_compare.LANGUAGES
    }
    ran: list[str] = []

    def child(command, *, cwd, env):
        directory, answer = map(Path, command[-2:])
        language = env[programs.ENV]
        ran.append(language)
        answer.write_text(json.dumps({"seconds": 1.0, "peaks": {"tables": {"resident": 10**9}}}))
        for name, data in left.get(language, {}).items():
            (directory / name).write_bytes(data)
        return subprocess.CompletedProcess(command, 0 if language in left else 1)

    monkeypatch.setattr(blood_compare.subprocess, "run", child)
    return left, ran


def test_the_comparison_exits_0_when_the_builds_agree(comparison, capsys):
    """Each language builds once into a folder that holds nothing of the run before."""
    _left, ran = comparison
    stale = blood_compare.HOME / "blood" / "stale"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"")
    assert blood_compare.main([]) == 0
    assert ran == ["rust", "blood"]
    out = capsys.readouterr().out
    assert "differs only in the folder it names: report.json" in out
    assert "the two builds agree: 2 files in both" in out


@pytest.mark.parametrize("change", ["content", "missing", "more"])
def test_the_comparison_exits_1_on_a_real_difference(change, comparison, capsys):
    left, _ran = comparison
    if change == "content":
        left["blood"]["a.otf"] = b"two"
    elif change == "missing":
        del left["blood"]["a.otf"]
    else:
        left["blood"]["b.otf"] = b"one"
    assert blood_compare.main([]) == 1
    named = {"content": "differs: a.otf", "missing": "only in rust: a.otf", "more": "only in blood: b.otf"}
    assert named[change] in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("language", blood_compare.LANGUAGES)
def test_the_comparison_exits_2_when_a_build_fails(language, comparison, capsys):
    left, _ran = comparison
    del left[language]
    assert blood_compare.main([]) == 2
    assert f"the {language} build failed, so nothing was compared" in capsys.readouterr().err


def test_the_comparison_exits_2_when_the_sources_move(comparison, monkeypatch, capsys):
    digests = iter(("before", "after"))
    monkeypatch.setattr(blood_compare, "_sources", lambda: next(digests))
    assert blood_compare.main([]) == 2
    assert "the sources changed while the builds ran" in capsys.readouterr().err


def test_the_leaves_import_only_the_standard_library_and_leaves():
    """The root conftest imports both in every session, through the sweep binary's module."""
    allowed = {"blood_harfbuzz", "crate_build", "harfbuzz_source", "programs"}
    for module, leaves in ((programs, set()), (blood_build, allowed)):
        for node in ast.walk(ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert {alias.name.split(".")[0] for alias in node.names} <= sys.stdlib_module_names
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                assert top in sys.stdlib_module_names or {alias.name for alias in node.names} <= leaves


def test_the_job_costs_book_the_blood_kernels_extra_only_under_blood(monkeypatch):
    """The kernel-build row's width clause names `BLOOD_EXTRA_BYTES` while the Blood kernel is the one the build runs, and leaves it out for the Rust one."""

    def clause(language: str) -> str:
        monkeypatch.setattr(programs, "LANGUAGE", language)
        rows = calibrate_budgets.build_rows(
            [],
            {},
            constants=calibrate_budgets.read_constants(REPO_ROOT),
            host="h",
            recent=20,
            tolerance=0.0,
            constant_commit_times={},
        )
        return "\n".join(
            calibrate_budgets.render_rows(rows, host="h", total_bytes=48 * 1024**3, cores=12, root=REPO_ROOT)
        )

    assert calibrate_budgets.KERNEL_BLOOD_NAME in clause(programs.BLOOD)
    assert calibrate_budgets.KERNEL_BLOOD_NAME not in clause(programs.RUST)
