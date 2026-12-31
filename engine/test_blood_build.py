"""Tests for the build of `ams`, the one Blood program (`engine/tools/blood_build.py`, `engine/tools/build_record.py`): what it is compiled from, what the keys and records say of it, when it is compiled again, and what a build says that cannot be made. And for the readers that tell a line measured over the Blood program from another. The compiler is a stand-in, so none of it needs `blood`."""

import ast
import fcntl
import hashlib
import json
import os
import re
import shutil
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
    ams_program,
    blood_build,
    blood_harfbuzz,
    build_record,
    contracts_closure,
    cycle_timings,
    make_test_key,
    skip_keys,
    sweep_binary,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MODULES = {module.GROUP: module for module in (spec_exec, kernel_exec, build_exec, sweep_binary)}
PIN = "0.0.7"
# The digest of the C compiler that the stand-in builds link with.
LINKER = "1c" * 32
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


def test_each_module_starts_the_program_with_the_word_of_its_group():
    program = str(REPO_ROOT / "engine" / "blood-target" / "ams")
    assert str(ams_program.BINARY) == program
    assert ams_program.LOCK_PATH == REPO_ROOT / "engine" / "blood-target" / ".ams-relink.lock"
    assert {name: module.COMMAND for name, module in MODULES.items()} == {
        "spec": (program, "spec"),
        "kernel": (program, "kernel"),
        "build": (program,),
        "sweep": (program, "sweep"),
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


def test_the_groups_are_the_packages_the_manifests_name():
    """`GROUPS` holds the packages whose code each group's commands run: the package that dispatches them, and the group's own with what its manifest depends on. So a source of any of them counts for that group, and the builder's, which depends on every other, counts for the whole program. A dependency on a package of the workspace that the manifest states without a source is followed as well."""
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

    main = named[blood_build.ENTRY.removesuffix(".main")]
    assert main == blood_build.MAIN_PACKAGE and f'entry: "{blood_build.ENTRY}"' in manifests[main]
    assert [home for home, text in manifests.items() if "entry:" in text] == [main]
    assert linked(main) == set(blood_build.PACKAGES)
    assert {group: set(packages) for group, packages in blood_build.GROUPS.items()} == {
        group: {main} | linked(f"{group}-blood") for group in blood_build.GROUPS
    }
    assert set(blood_build.GROUPS) == set(MODULES)


@pytest.mark.parametrize(
    ("group", "package", "files", "counted"),
    [
        (
            "kernel",
            "kernel-blood",
            ("main_tests.blood", ".blood/kept.blood", "notes.txt"),
            ("below/part.blood", "harfbuzz/part.blood", "main.blood", "package.blood"),
        ),
        (
            "sweep",
            "sweep-blood",
            ("harfbuzz/src/part.blood",),
            ("harfbuzz/part.blood", "main.blood", "package.blood"),
        ),
    ],
    ids=["the kernel", "the sweep"],
)
def test_the_sources_are_the_packages_files_without_their_tests(group, package, files, counted, tmp_path):
    """The HarfBuzz source, which its pin names, is left out where the sweep package holds it, and nowhere else."""
    home = tmp_path / "engine" / package
    for name in (*files, *counted):
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    read = blood_build.source_paths(tmp_path, group)
    assert [path for path in read if home not in path.parents][:2] == [
        tmp_path / "engine" / "workspace.blood",
        tmp_path / "engine" / "package.lock",
    ]
    assert [path.relative_to(home).as_posix() for path in read if home in path.parents] == list(counted)


# The questions the keys ask the compiler about what definitions reach (`blood_build.reached_sources`): the table driver's (`blood_build.driver_digest`) and the sweeps' (`skip_keys.deep_sweep_skip_lines`).
REACH_QUESTIONS = (
    (blood_build.TABLE_DRIVER_ENTRIES, blood_build.TABLE_DRIVER_HOMES),
    (skip_keys.SWEEP_BLOOD_ENTRIES, skip_keys.SWEEP_BLOOD_HOMES),
)


def checkout_answers() -> Callable[[Path, tuple[str, ...], tuple[str, ...]], tuple[str, ...]]:
    """A stand-in for `blood_build._ask_reach` that answers each of `REACH_QUESTIONS`, over any tree, with what the compiler says of this checkout, from the answers `blood_build.REACH_FILE` keeps where it keeps them."""
    answers = {}
    for entries, homes in REACH_QUESTIONS:
        reached = blood_build.reached_sources(REPO_ROOT, entries, homes)
        assert reached is not None
        answers[entries, homes] = tuple(
            path.relative_to(REPO_ROOT / blood_build.WORKSPACE).as_posix() for path in reached
        )
    return lambda _root, entries, homes: answers[tuple(entries), tuple(homes)]


def keys(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Every key, stamp and record's lines that cover the program's sources. What the program's record says of them is among them (`blood_build.record_facts`), since the program stamps a build by it: its code, in the tables' stamp and the string replay's, the kernel's and the table driver's, in the table-reuse key."""
    facts = blood_build.record_facts(root)
    return {
        "deep sweep": skip_keys.deep_sweep_skip_lines(root),
        "conform": skip_keys.conform_skip_lines(root),
        "deep replay": skip_keys.deep_replay_structure_stamp(root, fixtures.mini_spec()),
        "program": facts["code"],
        "kernel": facts["kernel"],
        "table driver": facts["driver"],
        "tables' stamp": run_build.tables_inputs(),
        "tables_value": fingerprint.tables_value(root),
        "stage_a": fingerprint.stage_a(root)["code"],
        "review_code": fingerprint.review_code_value(root),
        "run_build": skip_keys.run_build_skip_lines(root),
        "font suite": make_test_key.make_test_font_lines(root),
        "contracts": contracts_closure.contracts_closure(root),
        "land": landing.code_digest(root / "engine" / "review"),
    }


def classes(directory: Path) -> Path:
    """A sidecar of behavior classes, without which the sweeps have no key."""
    sidecar = directory / "behavior_classes.json"
    sidecar.write_text(json.dumps({"format": skip_keys.BEHAVIOR_CLASSES_FORMAT, "classes": ["a"]}))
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
    kernel = blood_build.key_lines(tmp_path, "kernel")
    (engine / "sweep-blood" / "main.blood").write_text("fn main() { sweep() }\n", encoding="utf-8")
    assert blood_build.key_lines(tmp_path) != first
    assert blood_build.key_lines(tmp_path, "kernel") == kernel
    (engine / "package.lock").write_text(LOCK_TEXT.replace(PIN, "0.0.8"), encoding="utf-8")
    assert blood_build.key_lines(tmp_path, "kernel")[0] == "blood\t0.0.8"


def test_every_key_covers_the_programs(monkeypatch, tmp_path):
    """Each carries the compiler-version line that `key_lines` and `reach_lines` both give, so none passes for current after a change of compiler."""
    monkeypatch.setattr(make_test_key, "_sha256_path", lambda path: f"digest of {path.name}")
    monkeypatch.setattr(contracts_closure, "_sha256_path", lambda path: f"digest of {path.name}")
    monkeypatch.setattr("engine.tools.build_fonts.senior_staleness", lambda _root: None)
    monkeypatch.setattr("engine.tools.build_fonts.BUILD_OUT", Path("engine/no-build"))
    monkeypatch.setattr(
        skip_keys, "BEHAVIOR_CLASSES", REPO_ROOT / os.path.relpath(classes(tmp_path), REPO_ROOT)
    )
    before = keys()
    version = blood_build.pinned_version(REPO_ROOT)
    assert f"blood\t{version}" in before["run_build"]
    # No compiler of that version answers, so the answers of this one stand in for it, and none is kept under its key.
    monkeypatch.setattr(blood_build, "_ask_reach", checkout_answers())
    monkeypatch.setattr(blood_build, "_keep_reach", lambda _root, _key, _files: None)
    monkeypatch.setattr(blood_build, "_REACHES", dict(blood_build._REACHES))
    monkeypatch.setattr(blood_build, "compiler_version", lambda _root: "another")
    after = keys()
    assert [name for name in before if before[name] == after[name]] == []


def test_a_change_of_compiler_reruns_the_whole_build(monkeypatch):
    """The last green build is then neither a plain skip nor a font-only rebuild, and does not count as gate-side."""

    def lines() -> list[str]:
        return skip_keys.run_build_skip_lines(REPO_ROOT)

    record = {"fingerprint": "green", "files": dict(line.split("\t", 1) for line in lines())}
    monkeypatch.setattr(blood_build, "compiler_version", lambda _root: "another")
    current = dict(line.split("\t", 1) for line in lines())
    assert skip_keys.moved_input_labels(record, current) == [blood_build.VERSION_LABEL]
    assert skip_keys.kern_only_rebuild(record, current) is None
    assert not skip_keys.only_gate_side_moved(record, current)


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
    """Write a source of the kernel's package, whose code every group of commands runs."""
    (root / "engine" / "kernel-blood" / "main.blood").write_text(text, encoding="utf-8")


def moved_digests(root: Path, edit: Callable[[], object]) -> set[str]:
    """Which of `key_lines`, `code_digest` and `sources_digest` `edit` moves. The lines are taken for every group, and must move for all of them or for none."""

    def read() -> dict[str, list[object]]:
        return {
            "key_lines": [blood_build.key_lines(root, group) for group in blood_build.GROUPS],
            "code_digest": [blood_build.code_digest(root)],
            "sources_digest": [blood_build.sources_digest(root)],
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
        ("workspace.blood", "// All of them.\nWorkspace {}\n", "// Every one.\nWorkspace {}\n"),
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
    """The reader's two assumptions about the packages: it falls back to the bytes of none of them, and leaving `///` lines out hides nothing the program holds."""
    sources = {
        path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in blood_build._sources_of(REPO_ROOT, blood_build.PACKAGES)
        if path.suffix == ".blood" and path.name not in blood_build.MANIFEST_NAMES
    }
    assert sources
    assert [name for name, text in sources.items() if blood_build._without_comments(text) is None] == []
    found = {name: derives_that_may_read_comments(text) for name, text in sources.items()}
    assert {name: derives for name, derives in found.items() if derives} == {}


def test_the_harfbuzz_pin_moves_the_programs_code(checkout):
    def pin(digest: str) -> str:
        (checkout / "uv.lock").write_text(
            f'[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = {{ url = "https://example.invalid/x.tar.gz", hash = "sha256:{digest}" }}\n',
            encoding="utf-8",
        )
        return blood_build.code_digest(checkout)

    assert pin("ab" * 32) != pin("cd" * 32)


def test_the_engine_suites_closure_holds_a_package_source_whole(checkout):
    """A test can read a comment."""
    write_kernel_source(checkout, SOURCE)
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    key, labels = contracts_closure.contracts_closure(checkout)
    write_kernel_source(checkout, SOURCE.replace("A pair", "Two numbers"))
    moved_key, moved = contracts_closure.contracts_closure(checkout)
    assert labels is not None and moved is not None
    assert moved_key != key
    assert {name for name in labels if labels[name] != moved[name]} == {"engine/kernel-blood/main.blood"}


def test_an_edit_to_comments_leaves_the_program_usable_where_nothing_builds(checkout):
    """A caller that builds nothing goes on running the program after an edit to comments alone, and a build compiles the edit. An edit to code, or a binary no build recorded, is refused."""
    write_kernel_source(checkout, SOURCE)
    assert ams_program.runs_other_code()
    ams_program.build_binary()
    assert not ams_program.runs_other_code()
    record = build_record.record_path(ams_program.BINARY)
    for old, new, same in (("A pair", "Two numbers", True), ("a: u64", "a: u32", False)):
        write_kernel_source(checkout, SOURCE.replace(old, new))
        assert ams_program.runs_other_code() is not same
        assert not build_record.current(ams_program.BINARY, record, ams_program.sources_digest())
    ams_program.build_binary()
    assert len(compiles(checkout)) == 2
    assert not ams_program.runs_other_code()
    ams_program.BINARY.write_text("another program", encoding="utf-8")
    assert ams_program.runs_other_code()


@pytest.mark.parametrize("built", [False, True], ids=["first build", "current program"])
def test_an_edit_during_a_build_never_passes_for_what_was_compiled(built, checkout, monkeypatch):
    """The edit lands between the two digests a build takes. A build that compiles does it again, and one that finds the program current leaves a record that names the code before the edit."""
    write_kernel_source(checkout, SOURCE)
    if built:
        ams_program.build_binary()
    digest_sources = ams_program.sources_digest
    edits = [SOURCE.replace("a: u64", "a: u32")]

    def digest_then_edit() -> str:
        digest = digest_sources()
        if edits:
            time.sleep(CLOCK_TICK)
            write_kernel_source(checkout, edits.pop())
        return digest

    with monkeypatch.context() as edited:
        edited.setattr(ams_program, "sources_digest", digest_then_edit)
        ams_program.build_binary()
    assert len(compiles(checkout)) == (1 if built else 2)
    assert ams_program.runs_other_code() is built


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
    """A checkout with the packages and a compiler of the pinned version on the PATH."""
    engine = tmp_path / "engine"
    for package in blood_build.PACKAGES:
        (engine / package).mkdir(parents=True)
        (engine / package / "main.blood").write_text(f"{package}\n", encoding="utf-8")
    (engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
    (engine / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    monkeypatch.setattr(blood_build, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", lambda _root: None)
    monkeypatch.setattr(blood_harfbuzz, "compiler_digest", lambda _root: LINKER)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    install(tmp_path, monkeypatch, PIN)
    (tmp_path / "fetched").touch()
    monkeypatch.setattr(ams_program, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ams_program, "sources_digest", lambda: blood_build.sources_digest(tmp_path))
    monkeypatch.setattr(ams_program, "BINARY", blood_build.binary())
    # The stand-in compiler answers no question about what definitions reach.
    monkeypatch.setattr(blood_build, "driver_digest", lambda _root: "driver")
    monkeypatch.setattr(ams_program, "LOCK_PATH", blood_build.relink_lock())
    return tmp_path


def install(root: Path, monkeypatch, version: str) -> None:
    """Put a `blood` that says it is `version` on the PATH: it logs each compile and its workers, and writes a program that exits 2 as the real one does without arguments. The entry whose package holds `broken` fails. It holds the pinned packages while a file `fetched` is there, which a fetch makes unless a file `offline` is, and logs every `blood pkg`, and with each command the version that `BLOOD_TOOLCHAIN` asks for."""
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


def test_a_program_is_compiled_once_until_a_source_changes(checkout, monkeypatch):
    for variable in blood_build.WORKER_VARIABLES:
        monkeypatch.delenv(variable, raising=False)
    compile_line = f"{blood_build.ENTRY} {blood_build.BUILD_WORKERS} {blood_build.BUILD_WORKERS}"
    ams_program.build_binary()
    assert compiles(checkout) == [compile_line]
    assert build_record.compiler(ams_program.BINARY, build_record.record_path(ams_program.BINARY)) == LINKER
    assert build_record.current(
        ams_program.BINARY, build_record.record_path(ams_program.BINARY), ams_program.sources_digest()
    )
    with monkeypatch.context() as bare:
        bare.setenv("PATH", "/usr/bin:/bin")
        ams_program.build_binary()
    assert compiles(checkout) == [compile_line]
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    ams_program.build_binary()
    assert compiles(checkout) == [compile_line] * 2


def record_lines() -> dict[str, str]:
    """The lines of the program's record, by their names."""
    text = build_record.record_path(ams_program.BINARY).read_text(encoding="utf-8")
    return dict(line.split(" ", 1) for line in text.splitlines())


def test_a_build_records_what_the_program_stamps_its_files_by(checkout):
    """The program refuses to build where its record lacks a line it reads (`ProgramRecord.read` in `engine/build-blood/build_stamps.blood`)."""
    ams_program.build_binary()
    held = record_lines()
    assert held == {
        "sources": ams_program.sources_digest(),
        "binary": build_record.file_digest(ams_program.BINARY),
        **blood_build.record_facts(checkout),
        "compiler": LINKER,
    }
    source = (REPO_ROOT / "engine/build-blood/build_stamps.blood").read_text(encoding="utf-8")
    read = re.search(r"^pub struct ProgramRecord \{\n(.*?)^\}", source, re.M | re.S)
    assert read is not None and set(re.findall(r"^    pub (\w+):", read[1], re.M)) <= held.keys()


def test_another_reading_of_the_sources_writes_the_record_again_and_compiles_nothing(checkout, monkeypatch):
    """Which code makes the tables, and what of a source counts, are rules of `blood_build` and not of the sources. An edit to them leaves the program the one its sources build, and its record saying what no reader of them works out any longer."""
    ams_program.build_binary()
    before = record_lines()
    monkeypatch.setattr(blood_build, "driver_digest", lambda _root: "another driver")
    ams_program.build_binary()
    assert record_lines() == before
    monkeypatch.setattr(blood_build, "_reader_digest", lambda: "another reader")
    ams_program.build_binary()
    assert record_lines() == {**before, "reader": "another reader", "driver": "another driver"}
    assert len(compiles(checkout)) == 1


def test_a_compile_the_sources_moved_under_is_made_again(checkout):
    """The stand-in's first compile is given a program of the old sources and an edit made meanwhile; a source that moves under every compile is refused, with no record left."""
    source = checkout / "engine" / "kernel-blood" / "main.blood"
    during = checkout / "during"
    during.write_text(
        f'#!/bin/sh\nsleep {CLOCK_TICK}\n[ -e "{checkout}/once" ] || echo edited >> "{source}"\ntouch "{checkout}/once"\n'
    )
    during.chmod(0o755)
    ams_program.build_binary()
    assert len(compiles(checkout)) == 2
    assert build_record.current(
        ams_program.BINARY, build_record.record_path(ams_program.BINARY), ams_program.sources_digest()
    )
    during.write_text(f'#!/bin/sh\nsleep {CLOCK_TICK}\necho again >> "{source}"\n')
    source.write_text("edited again\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=f"changed during each of {build_record.ATTEMPTS} builds"):
        ams_program.build_binary()
    assert not build_record.record_path(ams_program.BINARY).exists()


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
            ams_program.build_binary()
        assert not build_record.record_path(ams_program.BINARY).exists()
    else:
        ams_program.build_binary()
        assert len(compiles(checkout)) == 2
    after = source.stat()
    assert (after.st_ino, after.st_mtime_ns, after.st_size) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_size,
    )


def test_a_program_that_something_else_replaced_is_compiled_again(checkout):
    ams_program.build_binary()
    built = ams_program.BINARY.read_text(encoding="utf-8")
    ams_program.BINARY.write_text("another program", encoding="utf-8")
    ams_program.build_binary()
    assert len(compiles(checkout)) == 2
    assert ams_program.BINARY.read_text(encoding="utf-8") == built


def test_a_source_under_another_name_or_gone_is_compiled(checkout):
    """The digest of the program's sources holds each one's path with its content, so it moves when one is renamed or missing."""
    source = checkout / "engine" / "kernel-blood" / "main.blood"
    digests = [blood_build.sources_digest(checkout)]
    source.rename(source.with_name("other.blood"))
    digests.append(blood_build.sources_digest(checkout))
    (checkout / blood_build.LOCK_FILE).unlink()
    digests.append(blood_build.sources_digest(checkout))
    assert len(set(digests)) == len(digests)


def test_other_compiler_arguments_compile_a_program_again(checkout, monkeypatch):
    """The record beside the program holds them, and no key does, so a caller that builds nothing goes on running the program."""
    ams_program.build_binary()
    monkeypatch.setattr(blood_build, "_arguments", lambda output: ["build", "other", "-o", output])
    assert not ams_program.runs_other_code()
    ams_program.build_binary()
    assert [line.split()[0] for line in compiles(checkout)] == [blood_build.ENTRY, "other"]
    ams_program.build_binary()
    assert len(compiles(checkout)) == 2


def test_the_sweep_build_watches_the_lock_that_pins_harfbuzz(checkout):
    assert checkout / "uv.lock" in ams_program._watched_paths()


def test_a_program_that_fails_its_first_run_leaves_no_record(checkout, monkeypatch):
    def fails() -> None:
        raise ams_program.RunError("exited 9 on its first run")

    monkeypatch.setattr(ams_program, "_finish_first_exec_scan", fails)
    with pytest.raises(ams_program.RunError):
        ams_program.build_binary()
    assert not build_record.record_path(ams_program.BINARY).exists()


def test_a_compile_writes_under_its_own_process_and_clears_what_a_dead_one_left(checkout):
    """A compiler that outlives a killed build writes the name of that build's process, which no later build takes."""
    target = checkout / blood_build.TARGET
    target.mkdir(parents=True)
    left = [target / name for name in (".ams.new", ".ams.1.new")]
    for path in left:
        path.write_text("the program of a killed build", encoding="utf-8")
    other = target / ".other.1.new"
    other.write_text("another program's", encoding="utf-8")
    during = checkout / "during"
    during.write_text(f'#!/bin/sh\nps -o args= -p $PPID > "{checkout}/argv"\n')
    during.chmod(0o755)
    ams_program.build_binary()
    assert f".ams.{os.getpid()}.new" in (checkout / "argv").read_text()
    assert not any(path.exists() for path in left)
    assert other.exists()
    assert sorted(path.name for path in target.glob(".ams*")) == [
        ".ams-relink.lock",
        ".ams.sources",
    ]


def test_the_harfbuzz_source_is_put_in_place_under_the_store_lock(checkout, monkeypatch):
    """The tests' compiles and the questions to the compiler take no relink lock, so the store's lock is what keeps one from replacing the tree the other copies or compiles."""
    tried: list[bool] = []

    def ensure(_root):
        with (checkout / blood_build.TARGET / blood_build.STORE_LOCK_NAME).open("w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                tried.append(True)

    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", ensure)
    ams_program.build_binary()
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

    tree = blood_harfbuzz.ensure_tree(tmp_path)
    assert names(tree) == names(kept)
    held = tree.stat().st_ino
    assert blood_harfbuzz.ensure_tree(tmp_path).stat().st_ino == held
    (tree / "hb.hh").unlink()
    assert names(blood_harfbuzz.ensure_tree(tmp_path)) == names(kept)
    (tree / "below" / "part.hh").unlink()
    (tree.parent / source.STAMP_NAME).write_text(pin.sha256 + "\n")
    assert names(blood_harfbuzz.ensure_tree(tmp_path)) == names(kept)
    assert [path.name for path in (tmp_path / source.STORE).iterdir()] == [kept.parent.name]


def _stand_in_clang(path: Path, tools: Path, version: str) -> None:
    """A compiler that says `version`, logs its folder and arguments to `compiles`, writes an object, and writes to the `-MF` file a rule from the object to the files that `reads` lists."""
    path.write_text(
        f'#!/bin/sh\nif [ "$1" = --version ]; then echo "{version}"; exit 0; fi\n'
        f'echo "$PWD $*" >> "{tools}/compiles"\n'
        'while [ "$1" != -MF ]; do shift; done\nlist="$2"\n'
        'while [ "$1" != -o ]; do shift; done\necho object > "$2"\n'
        f'printf "%s: " "$2" > "$list"\ncat "{tools}/reads" >> "$list"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)


@pytest.fixture
def archive_kit(tmp_path, monkeypatch) -> dict[str, Path]:
    """A package's HarfBuzz home with a stamped tree, a folder of system headers, and a PATH of a stand-in `clang` and `ar` and the few tools they run: the compiler says the version its `version` file holds, logs its arguments to `compiles`, writes the object and lists as read the files its `reads` file names, the source, a header of the tree and two system headers, one by a path with a space and a line break escaped as Clang escapes them; `ar` copies the object to the archive."""
    home = tmp_path / blood_harfbuzz.PACKAGE_HOME
    (home / "src").mkdir(parents=True)
    (home / "src" / "harfbuzz.cc").write_text("// the amalgamation\n", encoding="utf-8")
    (home / "src" / "hb.hh").write_text("// a header of the tree\n", encoding="utf-8")
    (home / blood_harfbuzz.harfbuzz_source.STAMP_NAME).write_text("tree\n", encoding="utf-8")
    include = tmp_path / "include"
    (include / "c++").mkdir(parents=True)
    (include / "c++" / "vector").write_text("// the C++ library\n", encoding="utf-8")
    (include / "std io.h").write_text("// the C library\n", encoding="utf-8")
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "reads").write_text(
        f"src/harfbuzz.cc src/hb.hh \\\n  {include}/c++/../c++/vector {include}/std\\ io.h\n",
        encoding="utf-8",
    )
    (tools / "version").write_text("clang version 1\n", encoding="utf-8")
    _stand_in_clang(tools / "clang", tools, "$(cat " + str(tools / "version") + ")")
    (tools / "ar").write_text('#!/bin/sh\ncp "$3" "$2"\n', encoding="utf-8")
    (tools / "ar").chmod(0o755)
    system = tmp_path / "system"
    system.mkdir()
    for name in ("cat", "cp", "printf"):
        found = shutil.which(name)
        assert found is not None
        (system / name).symlink_to(found)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{system}")
    for name in (blood_harfbuzz.COMPILER_ENV, blood_harfbuzz.CPU_ENV, blood_harfbuzz.DEPLOYMENT_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("linux", "x86_64"))
    return {"root": tmp_path, "home": home, "tools": tools, "include": include}


def test_the_harfbuzz_library_is_compiled_once_for_its_inputs(archive_kit, monkeypatch):
    """In the HarfBuzz home, with the host's command lines (`commands`), into the library the manifest names. Another Blood release for the command, tree stamp, tree content, compile or `ar` line, compiler version or binary, `BLOOD_CC` naming another compiler, a library that is not the one compiled, or another file beside it compiles it again; nothing else does, and a compile deletes a folder a killed compile left."""
    root, home, tools = archive_kit["root"], archive_kit["home"], archive_kit["tools"]

    def compiles() -> int:
        log = tools / "compiles"
        return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0

    left = home / ".lib.killed"
    left.mkdir()
    archive = blood_harfbuzz.ensure_archive(root)
    assert archive == home / "lib" / "libharfbuzz_ams.a"
    assert archive.read_text(encoding="utf-8") == "object\n"
    [first] = (tools / "compiles").read_text(encoding="utf-8").splitlines()
    [line, joined] = blood_harfbuzz.commands(("linux", "x86_64"))
    assert line[:5] == [blood_harfbuzz.COMPILER, "-c", "-MD", "-MF", blood_harfbuzz.DEPFILE]
    assert line[-4:] == ["-o", blood_harfbuzz.OBJECT, "--", "src/harfbuzz.cc"]
    [folder, *logged] = first.split(" ")
    assert folder == str(home) and len(logged) == len(line) - 1
    staged = {blood_harfbuzz.OBJECT: "harfbuzz.o", blood_harfbuzz.DEPFILE: "harfbuzz.d"}
    for word, expected in zip(logged, line[1:]):
        if expected in staged:
            assert Path(word).name == staged[expected] and Path(word).parent.parent == home
        else:
            assert word == expected
    assert "--target=x86_64-unknown-linux-gnu" in line and "-march=x86-64-v3" in line
    assert joined == [blood_harfbuzz.AR, "rcs", blood_harfbuzz.ARCHIVE, blood_harfbuzz.OBJECT]
    assert sorted(path.name for path in home.iterdir()) == ["lib", "sdist.sha256", "src"]
    blood_harfbuzz.ensure_archive(root)
    assert compiles() == 1

    def moved(change: Callable[[], object]) -> None:
        held = compiles()
        change()
        blood_harfbuzz.ensure_archive(root)
        assert compiles() == held + 1
        blood_harfbuzz.ensure_archive(root)
        assert compiles() == held + 1

    moved(
        lambda: (home / blood_harfbuzz.harfbuzz_source.STAMP_NAME).write_text(
            "another tree\n", encoding="utf-8"
        )
    )
    moved(lambda: (home / "src" / "harfbuzz.cc").write_text("// the amalgamatioN\n", encoding="utf-8"))
    moved(lambda: monkeypatch.setattr(blood_harfbuzz, "COMMAND_BLOOD", "0.0.99"))
    moved(
        lambda: monkeypatch.setattr(
            blood_harfbuzz, "SOURCE_FLAGS", (*blood_harfbuzz.SOURCE_FLAGS, "-DHB_NO_DRAW")
        )
    )
    moved(lambda: (tools / "version").write_text("clang version 2\n", encoding="utf-8"))
    rebuilt = (tools / "clang").read_text(encoding="utf-8") + "# another build of the same version\n"
    moved(lambda: (tools / "clang").write_text(rebuilt, encoding="utf-8"))
    moved(lambda: archive.write_bytes(b""))
    assert archive.read_text(encoding="utf-8") == "object\n"
    moved(lambda: archive.write_text("someone else's library\n", encoding="utf-8"))
    assert archive.read_text(encoding="utf-8") == "object\n"
    moved(lambda: (archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME).write_bytes(b"\xff\xfe"))
    moved(lambda: (archive.parent / "libm.a").write_text("someone else's library\n", encoding="utf-8"))
    assert sorted(path.name for path in archive.parent.iterdir()) == [
        blood_harfbuzz.ARCHIVE_STAMP_NAME,
        archive.name,
    ]
    made = blood_harfbuzz.commands

    def another_ar(host: tuple[str, str]) -> list[list[str]]:
        compile_line, ar_line = made(host)
        return [compile_line, [ar_line[0], "rcsD", *ar_line[2:]]]

    moved(lambda: monkeypatch.setattr(blood_harfbuzz, "commands", another_ar))
    other = tools / "other-clang"
    _stand_in_clang(other, tools, "other version 1")
    moved(lambda: monkeypatch.setenv(blood_harfbuzz.COMPILER_ENV, str(other)))
    assert "other version" in (archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME).read_text(encoding="utf-8")


def test_the_files_outside_the_tree_that_the_compile_read_are_in_the_library_stamp(archive_kit):
    """The stamp ends with every file outside the tree that the compile lists as read, sorted, as the list names it, with its digest; an edit to one, or one gone, compiles the library again. A compile that lists a file that cannot be read, or writes no list, stops the build with the library left as it was."""
    root, home, tools, include = (archive_kit[name] for name in ("root", "home", "tools", "include"))

    def compiles() -> int:
        return len((tools / "compiles").read_text(encoding="utf-8").splitlines())

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    archive = blood_harfbuzz.ensure_archive(root)
    stamp = archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME
    vector, spaced = f"{include}/c++/../c++/vector", include / "std io.h"
    held = stamp.read_text(encoding="utf-8")
    assert held.endswith(f"{digest(archive)}\n{digest(Path(vector))}\t{vector}\n{digest(spaced)}\t{spaced}\n")
    assert held.count("\t") == 2
    blood_harfbuzz.ensure_archive(root)
    assert compiles() == 1
    (include / "c++" / "vector").write_text("// the C++ library, patched\n", encoding="utf-8")
    blood_harfbuzz.ensure_archive(root)
    blood_harfbuzz.ensure_archive(root)
    assert compiles() == 2
    spaced.unlink()
    (tools / "reads").write_text(f"src/harfbuzz.cc {vector}\n", encoding="utf-8")
    blood_harfbuzz.ensure_archive(root)
    blood_harfbuzz.ensure_archive(root)
    assert compiles() == 3
    assert str(spaced) not in stamp.read_text(encoding="utf-8")
    held = stamp.read_text(encoding="utf-8")
    (tools / "reads").write_text(f"src/harfbuzz.cc {vector} {include}/gone.h\n", encoding="utf-8")
    (include / "c++" / "vector").write_text("// the C++ library, patched again\n", encoding="utf-8")
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="cannot be read"):
        blood_harfbuzz.ensure_archive(root)
    assert stamp.read_text(encoding="utf-8") == held and archive.read_text(encoding="utf-8") == "object\n"
    silent = "\n".join(
        line for line in (tools / "clang").read_text(encoding="utf-8").splitlines() if "list" not in line
    )
    (tools / "clang").write_text(f"{silent}\n", encoding="utf-8")
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="wrote no list"):
        blood_harfbuzz.ensure_archive(root)
    assert stamp.read_text(encoding="utf-8") == held
    assert sorted(path.name for path in home.iterdir()) == ["lib", "sdist.sha256", "src"]


def test_the_list_of_the_files_a_compile_read_is_unescaped_as_clang_escapes_it():
    """A backslash before a space or `#` is the character, `$$` is `$`, a backslash before a line break joins the lines, and any other backslash stays."""
    text = "out/hb.o: src/hb.cc \\\n /a\\ b/c\\#d.h /e$$f.h\t/g\\h.h \\\r\n /i.h\n"
    assert blood_harfbuzz._depfile_words(text) == [
        "out/hb.o:",
        "src/hb.cc",
        "/a b/c#d.h",
        "/e$f.h",
        "/g\\h.h",
        "/i.h",
    ]


def test_the_harfbuzz_library_is_compiled_by_the_compiler_blood_runs(tmp_path, monkeypatch):
    """`BLOOD_CC` where it is set, a relative path taken from the workspace folder Blood runs in and a symbolic link kept as named; else on Linux the highest-numbered `clang-<N>` on the PATH, the first of that number, and `clang` where there is none, and on macOS `clang`."""
    folders = [tmp_path / name for name in ("a", "b", "c")]
    for folder, names in zip(
        folders, (("clang", "clang-9"), ("clang-12", "clang-format", "clang-cpp"), ("clang-12",))
    ):
        folder.mkdir()
        for name in names:
            (folder / name).write_text("#!/bin/sh\n", encoding="utf-8")
            (folder / name).chmod(0o755)
    (folders[0] / "clang-40").write_text("not a program\n", encoding="utf-8")
    monkeypatch.delenv(blood_harfbuzz.COMPILER_ENV, raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders)))
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("linux", "x86_64"))
    assert blood_harfbuzz.blood_compiler() == str(folders[1] / "clang-12")
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("darwin", "arm64"))
    assert blood_harfbuzz.blood_compiler() == str(folders[0] / "clang")
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("linux", "x86_64"))
    monkeypatch.setenv("PATH", str(folders[0]))
    assert blood_harfbuzz.blood_compiler() == str(folders[0] / "clang-9")
    (folders[0] / "clang-9").unlink()
    assert blood_harfbuzz.blood_compiler() == str(folders[0] / "clang")
    monkeypatch.setenv(blood_harfbuzz.COMPILER_ENV, "clang-12")
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, folders[1:])))
    assert blood_harfbuzz.blood_compiler() == str(folders[1] / "clang-12")
    workspace = tmp_path / "root" / blood_build.WORKSPACE
    workspace.mkdir(parents=True)
    (workspace / "clang").symlink_to(folders[2] / "clang-12")
    monkeypatch.chdir(folders[2])
    monkeypatch.setenv(blood_harfbuzz.COMPILER_ENV, "./clang")
    assert blood_harfbuzz.blood_compiler(tmp_path / "root") == str(workspace / "clang")
    monkeypatch.setenv(blood_harfbuzz.COMPILER_ENV, str(workspace / "clang"))
    assert blood_harfbuzz.blood_compiler(tmp_path / "root") == str(workspace / "clang")
    assert blood_harfbuzz.WORKSPACE == blood_build.WORKSPACE
    monkeypatch.setenv(blood_harfbuzz.COMPILER_ENV, "clang-77")
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="no clang-77 on PATH"):
        blood_harfbuzz.blood_compiler()


def test_the_harfbuzz_command_is_the_one_of_the_blood_the_lock_pins():
    """`HOSTS` and `commands` follow one Blood release's command for a `c_sources` entry, so a Blood bump has to derive them again and move `COMMAND_BLOOD`."""
    assert blood_harfbuzz.COMMAND_BLOOD == blood_build.pinned_version(REPO_ROOT)


def test_a_harfbuzz_library_that_does_not_compile_leaves_the_one_there(archive_kit):
    """The error is one line with the end of what the compiler said, and the library and its stamp from before stay, with no folder of the failed compile left beside them. A compiler whose `--version` fails compiles nothing."""
    root, home, tools = archive_kit["root"], archive_kit["home"], archive_kit["tools"]
    archive = blood_harfbuzz.ensure_archive(root)
    stamp = (archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME).read_text(encoding="utf-8")
    (tools / "version").write_text("clang version 2\n", encoding="utf-8")
    (tools / "clang").write_text(
        f'#!/bin/sh\nif [ "$1" = --version ]; then cat "{tools}/version"; exit 0; fi\n'
        'echo "harfbuzz.cc:1: error: no room"\necho "1 error generated."\nexit 1\n',
        encoding="utf-8",
    )
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError) as failed:
        blood_harfbuzz.ensure_archive(root)
    assert str(failed.value) == "clang exits 1 on HarfBuzz (harfbuzz.cc:1: error: no room 1 error generated.)"
    assert archive.read_text(encoding="utf-8") == "object\n"
    assert (archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME).read_text(encoding="utf-8") == stamp
    assert sorted(path.name for path in home.iterdir()) == ["lib", "sdist.sha256", "src"]
    (tools / "clang").write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="`--version` exits 3"):
        blood_harfbuzz.ensure_archive(root)
    assert (archive.parent / blood_harfbuzz.ARCHIVE_STAMP_NAME).read_text(encoding="utf-8") == stamp


def test_a_cpu_blood_is_told_to_compile_for_is_refused(archive_kit, monkeypatch):
    """The library is compiled for Blood's default CPU, so a BLOOD_CPU that Blood would compile the rest of the program for stops the build, with the library left as it was."""
    root = archive_kit["root"]
    archive = blood_harfbuzz.ensure_archive(root)
    monkeypatch.setenv(blood_harfbuzz.CPU_ENV, "x86-64-v2")
    with pytest.raises(blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="BLOOD_CPU is set"):
        blood_harfbuzz.ensure_archive(root)
    assert archive.read_text(encoding="utf-8") == "object\n"
    assert (archive_kit["tools"] / "compiles").read_text(encoding="utf-8").count("\n") == 1


def test_a_macos_version_blood_is_told_to_compile_for_is_refused_on_macos(archive_kit, monkeypatch):
    """The macOS library is compiled for the version in `HOSTS`, so on macOS a MACOSX_DEPLOYMENT_TARGET, which Blood would compile the rest of the program for, stops the build, with the library left as it was; elsewhere Blood does not read it."""
    root = archive_kit["root"]
    archive = blood_harfbuzz.ensure_archive(root)
    monkeypatch.setenv(blood_harfbuzz.DEPLOYMENT_ENV, "26.0")
    assert blood_harfbuzz.ensure_archive(root) == archive
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("darwin", "arm64"))
    with pytest.raises(
        blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError, match="MACOSX_DEPLOYMENT_TARGET is set"
    ):
        blood_harfbuzz.ensure_archive(root)
    assert archive.read_text(encoding="utf-8") == "object\n"
    assert (archive_kit["tools"] / "compiles").read_text(encoding="utf-8").count("\n") == 1


def test_the_harfbuzz_line_names_the_pin_and_the_command_that_compiles_the_library(tmp_path, monkeypatch):
    """The manifest names the library and not its source, so the keys name what the library is made from: the pin, and the command lines on every host under its name, which are the same on each machine."""
    (tmp_path / "uv.lock").write_text(
        '[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = { url = "https://example.invalid/x.tar.gz", hash = "sha256:'
        + "ab" * 32
        + '" }\n'
    )
    line = blood_build._harfbuzz_line(tmp_path)
    assert line == f"engine/sweep-blood/harfbuzz\t1.0 {'ab' * 32} {blood_harfbuzz.recipe_digest()}"
    monkeypatch.setattr(blood_harfbuzz, "_host", lambda: ("darwin", "arm64"))
    assert blood_build._harfbuzz_line(tmp_path) == line
    monkeypatch.setattr(blood_harfbuzz, "SOURCE_FLAGS", (*blood_harfbuzz.SOURCE_FLAGS, "-DHB_NO_DRAW"))
    assert blood_build._harfbuzz_line(tmp_path) != line
    monkeypatch.undo()
    for host, ends in (
        (("darwin", "arm64"), ("--target=arm64-apple-macosx15.0", "-mcpu=apple-m4")),
        (("linux", "x86_64"), ("--target=x86_64-unknown-linux-gnu", "-march=x86-64-v4")),
        (("linux", "aarch64"), ("--target=aarch64-unknown-linux-gnu", "-march=armv9-a")),
    ):
        monkeypatch.setitem(blood_harfbuzz.HOSTS, host, ends)
        assert blood_build._harfbuzz_line(tmp_path) != line
        monkeypatch.undo()
    commands = blood_harfbuzz.commands
    monkeypatch.setattr(
        blood_harfbuzz,
        "commands",
        lambda host: [*commands(host)[:1], ["<ar>", "rcsD", "<archive>", "<object>"]],
    )
    assert blood_build._harfbuzz_line(tmp_path) != line
    monkeypatch.undo()
    monkeypatch.setattr(
        blood_harfbuzz,
        "HOSTS",
        {
            (system, "other" if machine == "arm64" else machine): ends
            for (system, machine), ends in blood_harfbuzz.HOSTS.items()
        },
    )
    assert blood_build._harfbuzz_line(tmp_path) != line


def test_an_edit_to_the_glyph_name_map_compiles_no_program(checkout):
    """The program reads the glyph-name map its command line or request names when it runs, so an edit to it leaves the program built."""
    ams_program.build_binary()
    (checkout / "postscript_glyph_names.yaml").write_text("space: 0x0020\na: 0x0061\n", encoding="utf-8")
    ams_program.build_binary()
    assert len(compiles(checkout)) == 1


def test_the_environments_worker_counts_stand():
    environment = blood_build.build_environment({"BLOOD_JOBS": "6", "BLOOD_DB": "/elsewhere"})
    assert environment["BLOOD_JOBS"] == "6"
    assert environment["BLOOD_THREADS"] == str(blood_build.BUILD_WORKERS)
    assert "BLOOD_DB" not in environment
    assert environment["BLOOD_TOOLCHAIN_AUTO"] == "0"


def test_a_failed_compile_leaves_no_record_that_passes_for_current(checkout):
    ams_program.build_binary()
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("broken\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"did not build \(blood exited 3\):\nerror: broken"):
        ams_program.build_binary()
    assert not build_record.current(
        ams_program.BINARY, build_record.record_path(ams_program.BINARY), ams_program.sources_digest()
    )


def test_a_missing_or_other_compiler_is_one_line(checkout, monkeypatch):
    install(checkout, monkeypatch, "0.0.9")
    with pytest.raises(RuntimeError) as other:
        ams_program.build_binary()
    assert "is Blood 0.0.9, and engine/package.lock pins 0.0.7" in str(other.value)
    (checkout / "bin" / "blood").write_text("#!/bin/sh\necho 'toolchain not installed' >&2\nexit 2\n")
    with pytest.raises(RuntimeError) as not_installed:
        ams_program.build_binary()
    assert "does not run as Blood 0.0.7, which engine/package.lock pins" in str(not_installed.value)
    assert "(it says: toolchain not installed)" in str(not_installed.value)
    for wrong in (other, not_installed):
        assert f"run `{checkout / 'bin' / 'blood'} toolchain install 0.0.7`" in str(wrong.value)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    with pytest.raises(RuntimeError) as missing:
        ams_program.build_binary()
    assert "no blood on PATH or at ~/.blood/bin/blood: install Blood 0.0.7" in str(missing.value)
    for error in (other, not_installed, missing):
        assert "\n" not in str(error.value)
    assert compiles(checkout) == []


def test_packages_this_machine_lacks_are_downloaded_once(checkout, capsys):
    """The compiler says whether it holds what the lock pins; only when it does not is it asked to download, with one line that says so, and a build that compiles nothing asks nothing."""
    (checkout / "fetched").unlink()
    ams_program.build_binary()
    said = capsys.readouterr().err
    assert said.count("downloading the Blood packages that engine/package.lock pins\n") == 1
    log = checkout / "fetches"
    assert log.read_text().splitlines() == ["pkg fetch --offline", "pkg fetch"]
    ams_program.build_binary()
    assert len(log.read_text().splitlines()) == 2
    (checkout / "engine" / "kernel-blood" / "main.blood").write_text("edited\n", encoding="utf-8")
    ams_program.build_binary()
    assert log.read_text().splitlines()[2:] == ["pkg fetch --offline"]
    assert "downloading" not in capsys.readouterr().err


def test_packages_that_cannot_be_downloaded_are_one_line(checkout):
    (checkout / "fetched").unlink()
    (checkout / "offline").touch()
    with pytest.raises(RuntimeError) as refused:
        ams_program.build_binary()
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
    ams_program.build_binary()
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


def test_a_download_and_a_compile_hold_the_store_lock(checkout, monkeypatch):
    """Two compiles in one checkout at once share its store and the machine's package cache, so neither command runs while another process holds the lock."""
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
    ams_program.build_binary()
    assert held == [("pkg", True), ("pkg", True), ("build", True)]


def test_the_installers_own_directory_is_searched_after_the_path(checkout, monkeypatch):
    installed = checkout / "home" / ".blood" / "bin"
    installed.mkdir(parents=True)
    (checkout / "bin" / "blood").rename(installed / "blood")
    assert blood_build.find_compiler(checkout) == str(installed / "blood")


def test_a_harfbuzz_source_that_cannot_be_had_is_one_line(checkout, monkeypatch):
    def unavailable(_root):
        raise blood_harfbuzz.harfbuzz_source.HarfBuzzSourceError("the download failed")

    monkeypatch.setattr(blood_harfbuzz, "ensure_package_source", unavailable)
    with pytest.raises(
        RuntimeError, match="HarfBuzz library is not available: the download failed"
    ) as refused:
        ams_program.build_binary()
    assert "\n" not in str(refused.value)


def test_a_target_that_cannot_be_written_fails_the_build_in_one_line(monkeypatch, tmp_path):
    """The folder's own message, as the build's error, which the callers print; no traceback of an `OSError` none of them expects."""
    target = tmp_path / "target"
    target.mkdir()
    monkeypatch.setattr(ams_program, "LOCK_PATH", target / "relink.lock")
    target.chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match="did not build: .*Permission denied.*relink.lock"):
            ams_program.build_binary()
    finally:
        target.chmod(0o700)


def test_each_reader_of_the_journal_leaves_out_lines_over_other_programs(monkeypatch, tmp_path, capsys):
    """The reporter and the write meter's ceiling: a run whose lines do not name the Blood program moves no figure any of them gives, and the reporter says what it leaves out."""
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

    def unread(_device):
        raise OSError("no meter here")

    seen: list[str] = []
    monkeypatch.setattr(
        cycle_timings, "previous_pass_alphabet", lambda _host, runs: seen.extend(run["run"] for run in runs)
    )
    cycle_timings.CycleTimings(journal, meter=unread).finish({})
    assert seen == ["mine"]


def test_the_leaves_import_only_the_standard_library_and_leaves():
    """The root conftest imports both in every session, through `ams_program`."""
    allowed = {"blood_harfbuzz", "build_record", "harfbuzz_source"}
    for module, leaves in ((build_record, set()), (blood_build, allowed)):
        for node in ast.walk(ast.parse(Path(str(module.__file__)).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert {alias.name.split(".")[0] for alias in node.names} <= sys.stdlib_module_names
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".")[0]
                assert top in sys.stdlib_module_names or {alias.name for alias in node.names} <= leaves
