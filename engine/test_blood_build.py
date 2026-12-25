"""Tests for the build of the four Blood programs (`engine/tools/blood_build.py`, `engine/tools/build_record.py`): what a program is compiled from, what the keys and records say of it, when it is compiled again, and what a build says that cannot be made. And for the readers that tell a line measured over these programs from another. The compiler is a stand-in, so none of it needs `blood`."""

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
from engine.review import landing
from engine.tools import (
    artifact_cycle,
    blood_build,
    blood_harfbuzz,
    calibrate_budgets,
    build_record,
    cycle_timings,
    memory_series,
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


def test_each_module_runs_the_program_its_build_leaves():
    assert {
        name: (
            module.BINARY.relative_to(REPO_ROOT).as_posix(),
            module.LOCK_PATH.relative_to(REPO_ROOT).as_posix(),
        )
        for name, module in MODULES.items()
    } == {
        name: (f"engine/blood-target/{name}", f"engine/blood-target/.{name}-relink.lock") for name in MODULES
    }


def dependencies(manifest: str) -> list[tuple[str, str | None]]:
    """Each `Dep` of a package's manifest, by its name, with the source it states, or None where it states none: Blood then takes the workspace's package of that name."""
    code = re.sub(r"//[^\n]*", "", manifest)
    bodies = re.findall(r'\bDep\s*\{((?:[^{}"]|"[^"]*"|\{[^}]*\})*)\}', code)
    assert len(bodies) == len(re.findall(r"\bDep\b", code))
    found: list[tuple[str, str | None]] = []
    for body in bodies:
        name = re.search(r'\bname:\s*"([^"]*)"', body)
        source = re.search(r"\bsource:\s*([^\s,{]*(?:\s*\{[^}]*\})?)", body)
        assert name is not None, body
        found.append((name[1], None if source is None else source[1]))
    return found


def test_a_program_is_built_from_the_packages_its_manifest_names():
    """`PROGRAMS` holds the packages each program is compiled from, as the workspace's manifest and the packages' own give them, so a source of any of them counts for that program. A dependency on a package of the workspace is found by its name, as Blood finds one that states no source."""
    engine = REPO_ROOT / "engine"
    members = re.search(r"members:\s*\[([^\]]*)\]", (engine / "workspace.blood").read_text(encoding="utf-8"))
    assert members is not None
    homes = re.findall(r'"([^"]*)"', members[1])
    assert sorted(homes) == sorted(blood_build.PACKAGES)
    manifests = {home: (engine / home / "package.blood").read_text(encoding="utf-8") for home in homes}
    named = {}
    for home, text in manifests.items():
        name = re.search(r'^\s+name:\s*"([^"]*)"', text, re.MULTILINE)
        assert name is not None, home
        named[name[1]] = home

    def linked(home: str) -> set[str]:
        found = {home}
        for name, source in dependencies(manifests[home]):
            if name in named:
                found |= linked(named[name])
            else:
                assert source == ".Blood", (home, name)
        return found

    for name, program in blood_build.PROGRAMS.items():
        home = f"{name.removeprefix('ams-')}-blood"
        assert f'entry: "{program.entry}"' in manifests[home]
        assert set(program.packages) == linked(home)
        assert program.harfbuzz is ("sweep-blood" in program.packages)
    assert set(blood_build.PROGRAMS) == set(MODULES) == {module.PACKAGE for module in MODULES.values()}


@pytest.mark.parametrize(
    ("program", "files", "counted"),
    [
        (
            "ams-kernel",
            ("main_tests.blood", ".blood/kept.blood", "notes.txt"),
            ("below/part.blood", "harfbuzz/part.blood", "main.blood", "package.blood"),
        ),
        ("ams-sweep", ("harfbuzz/src/part.blood",), ("harfbuzz/part.blood", "main.blood", "package.blood")),
    ],
    ids=["the kernel", "the sweep"],
)
def test_the_sources_are_the_packages_files_without_their_tests(program, files, counted, tmp_path):
    """The HarfBuzz source, which its pin names, is left out where the sweep package holds it, and nowhere else."""
    home = tmp_path / "engine" / blood_build.PROGRAMS[program].packages[0]
    for name in (*files, *counted):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    read = blood_build.source_paths(tmp_path, program)
    assert [path for path in read if home not in path.parents][:2] == [
        tmp_path / "engine" / "workspace.blood",
        tmp_path / "engine" / "package.lock",
    ]
    assert [path.relative_to(home).as_posix() for path in read if home in path.parents] == list(counted)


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
        "table build": run_build.table_build_code_digest(root),
        "run_build": artifact_cycle.run_build_skip_lines(root),
        "font suite": artifact_cycle.make_test_font_lines(root),
        "contracts": artifact_cycle.contracts_closure(root),
        "land": landing.code_digest(root / "engine" / "review"),
    }


def classes(directory: Path) -> Path:
    """A sidecar of behavior classes, without which the sweeps have no key."""
    sidecar = directory / "behavior_classes.json"
    sidecar.write_text(json.dumps({"format": artifact_cycle.BEHAVIOR_CLASSES_FORMAT, "classes": ["a"]}))
    return sidecar


def test_a_key_moves_with_the_sources_the_compiler_and_the_harfbuzz_pin(tmp_path):
    engine = tmp_path / "engine"
    for package in blood_build.PACKAGES:
        (engine / package).mkdir(parents=True)
        (engine / package / "main.blood").write_text("fn main() {}\n", encoding="utf-8")
    (engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
    (engine / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    first = blood_build.key_lines(tmp_path)
    assert first[0] == f"blood\t{PIN}"
    assert first[-1] == "engine/sweep-blood/harfbuzz\tunpinned"
    kernel = blood_build.key_lines(tmp_path, "ams-kernel")
    (engine / "sweep-blood" / "main.blood").write_text("fn main() { sweep() }\n", encoding="utf-8")
    assert blood_build.key_lines(tmp_path) != first
    assert blood_build.key_lines(tmp_path, "ams-kernel") == kernel
    (engine / "package.lock").write_text(LOCK_TEXT.replace(PIN, "0.0.8"), encoding="utf-8")
    assert blood_build.key_lines(tmp_path, "ams-kernel")[0] == "blood\t0.0.8"


def test_every_key_covers_the_programs(monkeypatch, tmp_path):
    """Each carries the lines of `key_lines`, so none passes for current after a change of compiler, and `fingerprint.hash_code` reads them for every digest over code."""
    monkeypatch.setattr(artifact_cycle, "_sha256_path", lambda path: f"digest of {path.name}")
    monkeypatch.setattr("engine.tools.build_fonts.senior_staleness", lambda _root: None)
    monkeypatch.setattr("engine.tools.build_fonts.BUILD_OUT", Path("engine/no-build"))
    monkeypatch.setattr(
        artifact_cycle, "BEHAVIOR_CLASSES", REPO_ROOT / os.path.relpath(classes(tmp_path), REPO_ROOT)
    )
    before = keys()
    version = blood_build.pinned_version(REPO_ROOT)
    assert f"blood\t{version}" in before["run_build"]
    monkeypatch.setattr(blood_build, "compiler_version", lambda _root: "another")
    after = keys()
    assert [name for name in before if before[name] == after[name]] == []


def test_a_change_of_compiler_reruns_the_whole_build(monkeypatch):
    """The last green build is then neither a plain skip, nor a font-only rebuild, nor a gates-only rerun."""

    def lines() -> list[str]:
        return artifact_cycle.run_build_skip_lines(REPO_ROOT)

    record = {"fingerprint": "green", "files": dict(line.split("\t", 1) for line in lines())}
    monkeypatch.setattr(blood_build, "compiler_version", lambda _root: "another")
    current = dict(line.split("\t", 1) for line in lines())
    assert artifact_cycle.moved_input_labels(record, current) == [blood_build.VERSION_LABEL]
    assert artifact_cycle.kern_only_rebuild(record, current) is None
    assert artifact_cycle.gates_only_rerun(record, current) is None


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
# A modification time before any build here, as a file put back with its own time has.
LONG_AGO = 1_600_000_000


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
    """A trailing comment counts with its line, and a manifest counts whole."""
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
    assert blood_build._code_digest(path) == build_record.file_digest(path)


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
    """A test can read a comment."""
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
    """A caller that builds nothing goes on running the program after an edit to comments alone, and a build compiles the edit. An edit to code, or a program no build recorded, is refused."""
    write_kernel_source(checkout, SOURCE)
    assert module.runs_other_code()
    module.build_binary()
    assert not module.runs_other_code()
    record = build_record.record_path(module.BINARY)
    for old, new, same in (("A pair", "Two numbers", True), ("a: u64", "a: u32", False)):
        write_kernel_source(checkout, SOURCE.replace(old, new))
        assert module.runs_other_code() is not same
        assert not build_record.current(module.BINARY, record, module.sources_digest())
    module.build_binary()
    assert len(compiles(checkout)) == 2
    assert not module.runs_other_code()
    module.BINARY.write_text("another program", encoding="utf-8")
    assert module.runs_other_code()


@pytest.mark.parametrize("built", [False, True], ids=["first build", "current program"])
def test_an_edit_during_a_build_never_passes_for_what_was_compiled(built, checkout, monkeypatch):
    """The edit lands between the two digests a build takes. A build that compiles does it again, and one that finds its program current leaves a record that names the code before the edit."""
    write_kernel_source(checkout, SOURCE)
    if built:
        kernel_exec.build_binary()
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
        kernel_exec.build_binary()
    assert len(compiles(checkout)) == (1 if built else 2)
    assert kernel_exec.runs_other_code() is built


def write_glyph_names(root: Path, text: str, held: str | None = None) -> None:
    """Write the glyph-name map as `text`, and the package's copy as `held`, the same text by default."""
    (root / blood_build.GLYPH_NAMES).write_text(text, encoding="utf-8")
    source = f'pub const GLYPH_NAMES_YAML: str = r#"{text if held is None else held}"#\n'
    (root / blood_build.GLYPH_NAMES_SOURCE).write_text(source, encoding="utf-8")


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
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
    module.build_binary()
    assert compiles(checkout) == [compile_line]
    assert build_record.current(
        module.BINARY, build_record.record_path(module.BINARY), module.sources_digest()
    )
    with monkeypatch.context() as bare:
        bare.setenv("PATH", "/usr/bin:/bin")
        module.build_binary()
    assert compiles(checkout) == [compile_line]
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    module.build_binary()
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
    module.build_binary()
    assert len(compiles(checkout)) == 2
    assert build_record.current(
        module.BINARY, build_record.record_path(module.BINARY), module.sources_digest()
    )
    during.write_text(f'#!/bin/sh\nsleep {CLOCK_TICK}\necho again >> "{source}"\n')
    source.write_text("edited again\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=f"changed during each of {build_record.ATTEMPTS} builds"):
        module.build_binary()
    assert not build_record.record_path(module.BINARY).exists()


@pytest.mark.parametrize("always", [False, True], ids=["once", "during every compile"])
def test_an_edit_made_and_undone_while_the_compiler_ran_is_built_again(always, checkout):
    """The compiler may have read the edit, though the source has the content and the modification time it had before. The build sees that the file was written and compiles again, and fails when that goes on."""
    source = checkout / "engine" / "kernel-blood" / "main.blood"
    os.utime(source, (LONG_AGO, LONG_AGO))
    before = source.stat()
    during = checkout / "during"
    during.write_text(
        f"""#!/bin/sh
[ -e "{checkout}/once" ] && exit
{"" if always else f'touch "{checkout}/once"'}
sleep {CLOCK_TICK}
cp -p "{source}" "{checkout}/kept"
echo edited > "{source}"
cat "{checkout}/kept" > "{source}"
touch -r "{checkout}/kept" "{source}"
""",
        encoding="utf-8",
    )
    during.chmod(0o755)
    if always:
        with pytest.raises(RuntimeError, match=f"changed during each of {build_record.ATTEMPTS} builds"):
            kernel_exec.build_binary()
        assert not build_record.record_path(kernel_exec.BINARY).exists()
    else:
        kernel_exec.build_binary()
        assert len(compiles(checkout)) == 2
    after = source.stat()
    assert (after.st_ino, after.st_mtime_ns, after.st_size) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_size,
    )


def test_a_program_that_something_else_replaced_is_compiled_again(checkout):
    kernel_exec.build_binary()
    built = kernel_exec.BINARY.read_text(encoding="utf-8")
    kernel_exec.BINARY.write_text("another program", encoding="utf-8")
    kernel_exec.build_binary()
    assert len(compiles(checkout)) == 2
    assert kernel_exec.BINARY.read_text(encoding="utf-8") == built


def test_a_source_under_another_name_or_gone_is_compiled(checkout):
    """The digest of a program's sources holds each one's path with its content, so it moves when one is renamed or missing."""
    source = checkout / "engine" / "kernel-blood" / "main.blood"
    digests = [blood_build.sources_digest(checkout, "ams-kernel")]
    source.rename(source.with_name("other.blood"))
    digests.append(blood_build.sources_digest(checkout, "ams-kernel"))
    (checkout / blood_build.LOCK_FILE).unlink()
    digests.append(blood_build.sources_digest(checkout, "ams-kernel"))
    assert len(set(digests)) == len(digests)


def test_other_compiler_arguments_compile_a_program_again(checkout, monkeypatch):
    """The record beside the program holds them, and no key does, so a caller that builds nothing goes on running the program."""
    kernel_exec.build_binary()
    monkeypatch.setattr(blood_build, "_arguments", lambda _name, output: ["build", "other", "-o", output])
    assert not kernel_exec.runs_other_code()
    kernel_exec.build_binary()
    assert [line.split()[0] for line in compiles(checkout)] == ["ams_kernel.main", "other"]
    kernel_exec.build_binary()
    assert len(compiles(checkout)) == 2


def test_the_sweep_build_watches_the_lock_that_pins_harfbuzz(checkout):
    assert checkout / "uv.lock" in sweep_binary._watched_paths()


def test_a_program_that_fails_its_first_run_leaves_no_record(checkout, monkeypatch):
    def fails() -> None:
        raise spec_exec.SpecRunError("exited 9 on its first run")

    monkeypatch.setattr(spec_exec, "_finish_first_exec_scan", fails)
    with pytest.raises(spec_exec.SpecRunError):
        spec_exec.build_binary()
    assert not build_record.record_path(spec_exec.BINARY).exists()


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
    spec_exec.build_binary()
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
    MODULES[name].build_binary()
    assert tried == [True]


def test_an_incomplete_harfbuzz_tree_is_copied_again(tmp_path):
    """The stamp describes the files, so a tree that lost one, or was stamped by its pin alone, does not pass for whole; a whole one is left alone."""
    source = blood_harfbuzz.harfbuzz_source
    pin = source.SdistPin("1.0", "https://example.invalid/x.tar.gz", "ab" * 32)
    (tmp_path / "uv.lock").write_text(
        f'[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = {{ url = "{pin.url}", hash = "sha256:{pin.sha256}" }}\n'
    )
    kept = source.source_dir(tmp_path, pin)
    (kept / "below").mkdir(parents=True)
    for name in (source.AMALGAMATION, "hb.hh", "below/part.hh"):
        (kept / name).write_text(name, encoding="utf-8")
    (kept.parent / source.STAMP_NAME).write_text(pin.sha256 + "\n")
    (tmp_path / "engine" / "sweep-blood").mkdir(parents=True)

    def names(tree: Path) -> list[str]:
        return sorted(path.relative_to(tree).as_posix() for path in tree.rglob("*") if path.is_file())

    tree = blood_harfbuzz.ensure_package_source(tmp_path)
    assert names(tree) == names(kept)
    held = tree.stat().st_ino
    assert blood_harfbuzz.ensure_package_source(tmp_path).stat().st_ino == held
    (tree / "hb.hh").unlink()
    assert names(blood_harfbuzz.ensure_package_source(tmp_path)) == names(kept)
    (tree / "below" / "part.hh").unlink()
    (tree.parent / source.STAMP_NAME).write_text(pin.sha256 + "\n")
    assert names(blood_harfbuzz.ensure_package_source(tmp_path)) == names(kept)
    assert [path.name for path in (tmp_path / source.STORE).iterdir()] == [kept.parent.name]


@pytest.mark.parametrize("name", MODULES)
def test_a_glyph_name_map_the_package_does_not_hold_stops_the_build_in_one_line(name, checkout):
    """The sweep package holds the map's text by hand, so an edit to the file alone stops every program built from it, one already built too, and copying the text lets it build."""
    module = MODULES[name]
    module.build_binary()
    write_glyph_names(checkout, "space: 0x0020\na: 0x0061\n", held="space: 0x0020\n")
    if "sweep-blood" not in blood_build.PROGRAMS[name].packages:
        module.build_binary()
        assert len(compiles(checkout)) == 1
        return
    with pytest.raises(RuntimeError) as refused:
        module.build_binary()
    message = str(refused.value)
    assert "\n" not in message
    assert (
        "engine/sweep-blood/glyph_names.blood does not hold the text of postscript_glyph_names.yaml"
        in message
    )
    assert "copy the file's text" in message
    assert len(compiles(checkout)) == 1
    write_glyph_names(checkout, "space: 0x0020\na: 0x0061\n")
    module.build_binary()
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
    module.build_binary()
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("broken\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"did not build \(blood exited 3\):\nerror: broken"):
        module.build_binary()
    assert not build_record.current(
        module.BINARY, build_record.record_path(module.BINARY), module.sources_digest()
    )


@pytest.mark.parametrize("name", MODULES)
def test_a_missing_or_other_compiler_is_one_line(name, checkout, monkeypatch):
    module = MODULES[name]
    install(checkout, monkeypatch, "0.0.9")
    with pytest.raises(RuntimeError) as other:
        module.build_binary()
    assert "is Blood 0.0.9, and engine/package.lock pins 0.0.7" in str(other.value)
    (checkout / "bin" / "blood").write_text("#!/bin/sh\necho 'toolchain not installed' >&2\nexit 2\n")
    with pytest.raises(RuntimeError) as not_installed:
        module.build_binary()
    assert "does not run as Blood 0.0.7, which engine/package.lock pins" in str(not_installed.value)
    assert "(it says: toolchain not installed)" in str(not_installed.value)
    for wrong in (other, not_installed):
        assert f"run `{checkout / 'bin' / 'blood'} toolchain install 0.0.7`" in str(wrong.value)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with pytest.raises(RuntimeError) as missing:
        module.build_binary()
    assert "no blood on PATH or at ~/.blood/bin/blood: install Blood 0.0.7" in str(missing.value)
    for error in (other, not_installed, missing):
        assert "\n" not in str(error.value)
    assert compiles(checkout) == []


@pytest.mark.parametrize("name", MODULES)
def test_packages_this_machine_lacks_are_downloaded_once(name, checkout, capsys):
    """The compiler says whether it holds what the lock pins; only when it does not is it asked to download, with one line that says so, and a build that compiles nothing asks nothing."""
    module = MODULES[name]
    (checkout / "fetched").unlink()
    module.build_binary()
    said = capsys.readouterr().err
    assert said.count("downloading the Blood packages that engine/package.lock pins\n") == 1
    log = checkout / "fetches"
    assert log.read_text().splitlines() == ["pkg fetch --offline", "pkg fetch"]
    module.build_binary()
    assert len(log.read_text().splitlines()) == 2
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    module.build_binary()
    assert log.read_text().splitlines()[2:] == ["pkg fetch --offline"]
    assert "downloading" not in capsys.readouterr().err


@pytest.mark.parametrize("name", MODULES)
def test_packages_that_cannot_be_downloaded_are_one_line(name, checkout):
    (checkout / "fetched").unlink()
    (checkout / "offline").touch()
    with pytest.raises(RuntimeError) as refused:
        MODULES[name].build_binary()
    message = str(refused.value)
    assert "\n" not in message
    assert "lacks the packages that engine/package.lock pins" in message
    assert "unable to access it: Could not resolve host" in message
    assert "with a network connection" in message
    assert compiles(checkout) == []


def test_the_pinned_version_runs_beside_another_default_toolchain(checkout, monkeypatch):
    """`blood` runs the installed version that `BLOOD_TOOLCHAIN` names, so a project that made another one the default stops no build here, and the version check, the download and the compile all run the pinned one, which the keys name; a version the caller states stands."""
    monkeypatch.delenv("BLOOD_TOOLCHAIN", raising=False)
    (checkout / "fetched").unlink()
    command = checkout / "bin" / "blood"
    text = command.read_text().replace(f"blood {PIN} (#0)", "blood ${BLOOD_TOOLCHAIN:-0.0.9} (#0)")
    command.write_text(text)
    assert blood_build.find_compiler(checkout) == str(command)
    spec_exec.build_binary()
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
    MODULES[name].build_binary()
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
        MODULES[name].build_binary()
    assert "\n" not in str(refused.value)


@pytest.mark.parametrize("name", MODULES)
def test_a_target_that_cannot_be_written_fails_the_build_in_one_line(name, monkeypatch, tmp_path):
    """The folder's own message, as the build's error, which the callers print; no traceback of an `OSError` none of them expects."""
    module = MODULES[name]
    target = tmp_path / "target"
    target.mkdir()
    monkeypatch.setattr(module, "LOCK_PATH", target / "relink.lock")
    target.chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match="did not build: .*Permission denied.*relink.lock"):
            module.build_binary()
    finally:
        target.chmod(0o700)


def test_the_memory_series_says_which_kernel_it_measured(monkeypatch, tmp_path):
    """The line names the programs and the compiler that built them."""
    monkeypatch.setattr(memory_series, "ROOT", tmp_path)
    monkeypatch.setattr(memory_series.spec_load, "load_default_spec", fixtures.mini_spec)
    monkeypatch.setattr(kernel_exec, "build_binary", lambda: None)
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
    line = json.loads((tmp_path / memory_series.OUT_PATH).read_text())
    assert line[cycle_timings.PROGRAMS_LABEL] == f"blood {blood_build.pinned_version(REPO_ROOT)}"


def test_each_reader_of_the_journal_leaves_out_lines_over_other_programs(monkeypatch, tmp_path, capsys):
    """The reporter, the calibration and the write meter's ceiling: a run whose lines do not name these programs moves no figure any of them gives, and the reporter says what it leaves out."""
    journal = tmp_path / "timings.ndjson"
    host = "h"
    for run, seconds in (("other", 100.0), ("mine", 900.0)):
        for entry in (
            {"kind": "run", "run": run, "host": host, "elapsed_s": seconds},
            {
                "kind": "step",
                "run": run,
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
                "run": run,
                "host": host,
                "name": "build",
                "elapsed_s": 0.0,
                "inner": [{"label": "readback", "settle_format2": int(seconds)}],
            },
            {"kind": "pool", "host": host, "unit": "font-suite", "worker_peak_rss_bytes": [int(seconds)]},
        ):
            if run == "mine":
                assert cycle_timings._append_entry(journal, entry) is None
            else:
                with journal.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
    for view in ("--by-step", "--by-outcome", "--runs=8"):
        assert cycle_timings.main(["--journal", str(journal), view]) == 0
        out = capsys.readouterr().out
        assert "1 runs recorded\n2 runs and checks whose lines do not name the blood programs" in out
        if view != "--by-outcome":
            assert "900.0s" in out and "100.0s" not in out
    readings = cycle_timings.readback_readings(journal)
    assert [reading["settle_format2"] for reading in readings] == [900]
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
    assert read == {"pools": [900], "steps": [900]}

    def unread(_device):
        raise OSError("no meter here")

    seen: list[str] = []
    monkeypatch.setattr(
        cycle_timings, "previous_pass_alphabet", lambda _host, runs: seen.extend(run["run"] for run in runs)
    )
    cycle_timings.CycleTimings(journal, meter=unread).finish({})
    assert seen == ["mine"]


def test_the_leaves_import_only_the_standard_library_and_leaves():
    """The root conftest imports both in every session, through the sweep binary's module."""
    allowed = {"blood_harfbuzz", "build_record", "harfbuzz_source"}
    for module, leaves in ((build_record, set()), (blood_build, allowed)):
        for node in ast.walk(ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert {alias.name.split(".")[0] for alias in node.names} <= sys.stdlib_module_names
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                assert top in sys.stdlib_module_names or {alias.name for alias in node.names} <= leaves


def test_the_job_costs_name_the_kernels_extra():
    """The kernel-build row's width clause names `BLOOD_EXTRA_BYTES`, which every booking of a table build holds."""
    rows = calibrate_budgets.build_rows(
        [],
        {},
        constants=calibrate_budgets.read_constants(REPO_ROOT),
        host="h",
        recent=20,
        tolerance=0.0,
        constant_commit_times={},
    )
    lines = calibrate_budgets.render_rows(rows, host="h", total_bytes=48 * 1024**3, cores=12, root=REPO_ROOT)
    assert calibrate_budgets.KERNEL_BLOOD_NAME in "\n".join(lines)
