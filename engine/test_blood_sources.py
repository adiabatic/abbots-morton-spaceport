"""What the tools take for granted of the Blood packages' sources, read from their text without a compiler: that every key, stamp and green record moves with an edit to any source it hashes, which is every source a program is compiled from (`blood_build.key_lines`) except for the keys the next paragraph names, so no result of the old code passes for the new code's, and stays with an edit to a file no program is compiled from; that no manifest compiles in a file the keys leave out, and no program names a package its digest leaves out; and that the C library is called, and a kernel started, from the files meant for it.

Every key has the lines of every package, but for the stamps over the kernel alone (`KERNEL_ALONE`), and for the table-reuse key's `driver` line (`TABLE_DRIVER`) and the sweeps' keys, which hash the sources the compiler says some definitions reach (`blood_build.reach_lines`) and every source of the kernel's packages. `engine/test_blood_build.py` holds how one source is read and which packages a program is built from, and `engine/test_blood_code_closure.py` holds the keys' files to the compiler's own list.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest

from engine.pipeline import kernel_exec
from engine.test_blood_build import checkout_answers, classes, dependencies
from engine.test_blood_build import keys as every_key
from engine.tools import artifact_cycle, blood_build, blood_harfbuzz

REPO_ROOT = Path(__file__).resolve().parent.parent
# The keys over the kernel's code alone: the structure stamp a build reuses tables by, whose key has the code of the table driver in its driver line, and the deep replay's.
KERNEL_ALONE = {"memo", "deep replay"}
# The workspace's own files: its manifest, and its lock, which pins the compiler and the packages from elsewhere.
WORKSPACE_FILES = ("engine/workspace.blood", "engine/package.lock")
# The engine suite's key, which covers every file a test can read.
ENGINE_SUITE = "contracts"
# What a copy of the tree needs for every key to have its value there.
COPIED = (
    "engine/pipeline",
    "engine/tools",
    "engine/review",
    "engine/schema",
    "engine/contact-allow.yaml",
    "engine/ligature-omissions.yaml",
    "glyph_data",
    "postscript_glyph_names.yaml",
    "uv.lock",
    *WORKSPACE_FILES,
)


def _package_files(package: str) -> list[Path]:
    """Every file of a package but the compiler's stores and the HarfBuzz source and library, by a walk that shares no rule with the keys'."""
    home = REPO_ROOT / blood_build.WORKSPACE / package
    vendored = [REPO_ROOT / blood_harfbuzz.PACKAGE_HOME / name for name in ("src", blood_harfbuzz.LIB_DIR)]
    return [
        path
        for path in sorted(home.rglob("*"))
        if path.is_file()
        and not any(folder in path.parents for folder in vendored)
        and not any(part.startswith(".") for part in path.relative_to(home).parts)
    ]


def _compiled(paths: Iterable[Path]) -> list[Path]:
    return [path for path in paths if path.suffix == ".blood" and not path.stem.endswith("_tests")]


def _copy(paths: Iterable[Path], root: Path) -> None:
    for path in paths:
        target = root / path.relative_to(REPO_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def _lines(root: Path, *names: str) -> dict[str, str]:
    lines = [line.split("\t", 1) for line in blood_build.key_lines(root, *names)]
    assert len({label for label, _ in lines}) == len(lines)
    return {label: digest for label, digest in lines}


@pytest.mark.parametrize("name", [None, kernel_exec.PACKAGE])
def test_an_edit_to_any_source_moves_its_line_of_the_keys(name, tmp_path):
    """Over a copy of the packages, for the keys that cover every program and for those that cover the kernel alone: the keys have a line for each source and manifest of the packages a program is compiled from, the workspace's own files, the compiler version and the HarfBuzz line, and for nothing else, and a line of code added to each source at once moves every source's line."""
    names = () if name is None else (name,)
    packages = blood_build.PACKAGES if name is None else blood_build.PROGRAMS[name].packages
    files = [path for package in packages for path in _package_files(package)]
    sources = _compiled(files)
    shared = [REPO_ROOT / path for path in WORKSPACE_FILES]
    assert {path.parent.name for path in sources} >= set(packages)
    _copy([*sources, *shared, REPO_ROOT / "uv.lock"], tmp_path)
    before = _lines(tmp_path, *names)
    labels = {path.relative_to(REPO_ROOT).as_posix() for path in (*sources, *shared)}
    assert set(before) == labels | {blood_build.VERSION_LABEL, blood_harfbuzz.PACKAGE_HOME.as_posix()}
    for label in labels:
        with (tmp_path / label).open("a", encoding="utf-8") as source:
            source.write("\npriv const ADDED: u64 = 1\n")
    after = _lines(tmp_path, *names)
    assert {label for label in before if before[label] != after[label]} == labels


# The key over the code that makes the tables (`run_build.table_build_code_digest`), which covers what the table driver reaches and the kernel's packages.
TABLE_DRIVER = "table build"
# The packages whose `main.blood` that key covers: the build package's, which defines the program's entry, one of the driver's homes, and the kernel's.
DRIVEN_MAINS = {"build-blood", *blood_build.PROGRAMS["ams-kernel"].packages}


@pytest.fixture(scope="module", autouse=True)
def answered() -> Iterator[None]:
    """The compiler is asked about this checkout alone, so a copy is answered with what it says the table driver and the sweeps reach here, which a definition nothing calls leaves as it is."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(blood_build, "_ask_reach", checkout_answers())
        yield


@pytest.fixture(scope="module")
def tree(tmp_path_factory) -> Path:
    """A copy of the checkout that holds what the keys read, with a sidecar of behavior classes, without which the sweeps have no key."""
    root = tmp_path_factory.mktemp("blood-sources")
    paths = [REPO_ROOT / name for name in COPIED]
    files = [
        found
        for path in paths
        for found in ([path] if path.is_file() else sorted(path.rglob("*")))
        if found.is_file() and "__pycache__" not in found.parts
    ]
    _copy([*files, *(path for package in blood_build.PACKAGES for path in _package_files(package))], root)
    built = root / "engine" / "out" / "build"
    built.mkdir(parents=True)
    classes(built)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _keys(root: Path) -> dict[str, Any]:
    """Every key over the programs' code under `root`, each of which has a value there. The stamp the table build is handed is left out, since it reads the checkout it runs in; `tables_value` is that stamp's own digest."""
    found = every_key(root)
    del found["tables' stamp"]
    assert found["deep sweep"] is not None and found[ENGINE_SUITE][0] is not None
    return found


@pytest.fixture(scope="module")
def standing(tree) -> dict[str, Any]:
    """The keys of `tree` as it stands."""
    return _keys(tree)


def _add_code(text: bytes) -> bytes:
    return text + b"\npriv const ADDED: u64 = 1\n"


@pytest.fixture
def moved(tree, standing) -> Iterator[Callable[..., set[str]]]:
    """Which keys an edit moves: a call takes the edit and the labels of the files to make it in, which are put back after the test."""
    held: dict[Path, bytes] = {}

    def make(edit: Callable[[bytes], bytes], *labels: str) -> set[str]:
        assert labels
        for label in labels:
            path = tree / label
            held[path] = path.read_bytes()
            assert edit(held[path]) != held[path], label
            path.write_bytes(edit(held[path]))
        after = _keys(tree)
        return {name for name in standing if standing[name] != after[name]}

    yield make
    for path, content in held.items():
        path.write_bytes(content)


@pytest.mark.parametrize("package", blood_build.PACKAGES)
def test_an_edit_to_a_package_moves_every_key_over_the_programs_code(package, standing, moved):
    """The font, the review data, the other gates' greens and the review server that the old code made or ran under are all taken for old after an edit to a package, the tables after an edit to code the table driver reaches, and the sweeps' greens after an edit to a source their keys hash, which every package's `main.blood` is (`artifact_cycle.deep_sweep_skip_lines`). An edit outside the packages of `ams-kernel` leaves the stamps over the kernel alone."""
    kernel = package in blood_build.PROGRAMS["ams-kernel"].packages
    assert KERNEL_ALONE | {TABLE_DRIVER} < set(standing)
    expected = set(standing) if kernel else set(standing) - KERNEL_ALONE
    if package not in DRIVEN_MAINS:
        expected -= {TABLE_DRIVER}
    assert moved(_add_code, f"engine/{package}/main.blood") == expected


@pytest.mark.parametrize("label", WORKSPACE_FILES)
def test_an_edit_to_the_workspaces_files_moves_every_key(label, standing, moved):
    assert moved(_add_code, label) == set(standing)


def test_another_harfbuzz_moves_every_key(tree, standing, moved):
    """By the pin in uv.lock, which names the HarfBuzz source the sweep package's library is compiled from."""
    pin = blood_build.harfbuzz_source.locked_pin(tree / "uv.lock").sha256.encode()
    assert moved(lambda text: text.replace(pin, b"0" * len(pin)), "uv.lock") == set(standing)


def _labels(holds: Callable[[Path], bool]) -> list[str]:
    """The files of the packages that `holds` is true of, by their labels."""
    files = [path for package in blood_build.PACKAGES for path in _package_files(package)]
    return [path.relative_to(REPO_ROOT).as_posix() for path in files if holds(path)]


@pytest.mark.parametrize(
    ("holds", "edit"),
    [
        (lambda path: path.name.endswith("_tests.blood"), _add_code),
        (lambda path: "fixtures" in path.parts, _add_code),
        (
            lambda path: _compiled([path]) and path.name not in blood_build.MANIFEST_NAMES,
            lambda text: b"// A comment.\n" + text,
        ),
    ],
    ids=["the tests", "the fixtures", "a comment in every source"],
)
def test_an_edit_no_program_is_compiled_from_moves_the_engine_suites_key_alone(holds, edit, moved):
    """An edit to the packages' tests, to their fixtures or to whole-line comments builds nothing and makes no gate due but the suite, whose tests read sources."""
    assert moved(edit, *_labels(holds)) == {ENGINE_SUITE}


def test_after_an_edit_to_a_package_the_tables_are_built_again():
    """No label of the packages belongs to the gates or to the font alone, so a build that is due because one of them moved builds the tables too. A gates-only rerun and a font-only rebuild would keep the ones on disk."""
    files = artifact_cycle.run_build_skip_files(REPO_ROOT)
    labels = list(_lines(REPO_ROOT))
    assert labels and set(labels) <= set(files)
    for label in labels:
        record = {"fingerprint": "green", "files": {**files, label: "another digest"}}
        assert artifact_cycle.moved_input_labels(record, files) == [label]
        assert artifact_cycle.gates_only_rerun(record, files) is None, label
        assert artifact_cycle.kern_only_rebuild(record, files) is None, label
        assert not artifact_cycle.gate_side_label(label), label


# The fields a manifest may write. The rest of what Blood takes there needs a rule in the keys first: `src` and `batches` choose which files a build compiles, a batch being able to compile a `*_tests.blood` file into a program, and `frameworks` and `ld_flags` link what no key names. `lib_dirs` may name the HarfBuzz library's folder alone, which the keys name by the HarfBuzz line (`blood_build._harfbuzz_line`).
MANIFEST_FIELDS = {
    "Workspace": {"members"},
    "Package": {"name", "version", "entry", "deps", "ffi"},
    "Dep": {"name", "source", "allow_ffi"},
    "Path": {"path"},
    "Ffi": {"symbols", "common", "macos", "linux"},
    "Link": {"c_sources", "include_dirs", "c_flags", "libs", "lib_dirs"},
}


def _is_read(source: str | None) -> bool:
    """Whether the keys read the package that a dependency's `source` names: a folder beside this one, or the compiler's release of a package, which the lock pins."""
    folder = re.fullmatch(r'\.Path\s*\{\s*path:\s*"\.\./([\w-]+)"\s*\}', source or "")
    return source == ".Blood" or (folder is not None and folder[1] in blood_build.PACKAGES)


def _unread_of_a_manifest(text: str, *, vendored: bool) -> list[str]:
    """What a manifest writes that could compile or link in a file the keys leave out: a field `MANIFEST_FIELDS` lacks, a dependency whose source the keys do not read (`_is_read`) or that states none, which Blood finds in the workspace by its name, a C source or include directory outside the HarfBuzz source and a library folder other than the HarfBuzz library's, which only the package that holds them may name (`vendored`), and a C flag that names a file."""
    code = re.sub(r"//[^\n]*", "", text)
    found: list[str] = []
    opened: list[str] = []
    for token in re.finditer(r'"[^"]*"|\.?(\w+)\s*\{|\}|(\w+)\s*:', code):
        if token[1]:
            opened.append(token[1])
            if token[1] not in MANIFEST_FIELDS:
                found.append(token[1])
        elif token[0] == "}":
            opened.pop()
        elif token[2] and token[2] not in MANIFEST_FIELDS.get(opened[-1], ()):
            found.append(token[2])
    assert opened == []
    found += [f"{name}: {source}" for name, source in dependencies(text) if not _is_read(source)]
    for listed in re.findall(r"(?:c_sources|include_dirs):\s*\[([^\]]*)\]", code):
        found += [
            path
            for path in re.findall(r'"([^"]*)"', listed)
            if not vendored or not f"{path}/".startswith("harfbuzz/src/") or ".." in path
        ]
    library = f"{blood_harfbuzz.PACKAGE_HOME.name}/{blood_harfbuzz.LIB_DIR}"
    for listed in re.findall(r"lib_dirs:\s*\[([^\]]*)\]", code):
        found += [path for path in re.findall(r'"([^"]*)"', listed) if not vendored or path != library]
    for listed in re.findall(r"c_flags:\s*\[([^\]]*)\]", code):
        found += [
            flag for flag in re.findall(r'"([^"]*)"', listed) if not re.match(r"-(?:std=|D|O|w$)", flag)
        ]
    return found


def test_no_manifest_compiles_in_a_file_the_keys_leave_out():
    """The keys read the `.blood` files of each package's folder but `*_tests.blood`, as the compiler does for a manifest that says nothing else, and name HarfBuzz by its pin and the command that compiles its library. So the manifests say nothing that changes which files are compiled, and the only C they compile or link from the packages is HarfBuzz."""
    manifests = {
        path.parent.name: path.read_text(encoding="utf-8")
        for path in blood_build._sources_of(REPO_ROOT, blood_build.PACKAGES)
        if path.name in blood_build.MANIFEST_NAMES
    }
    assert set(manifests) == {*blood_build.PACKAGES, blood_build.WORKSPACE.name}
    vendored = blood_harfbuzz.PACKAGE_HOME.parent.name
    unread = {
        home: _unread_of_a_manifest(text, vendored=home == vendored) for home, text in manifests.items()
    }
    assert {home: found for home, found in unread.items() if found} == {}


@pytest.mark.parametrize(
    ("line", "unread"),
    [
        ('version: "0.2.0" // batches: [], src: "x"', []),
        ('batches: [Batch { name: "all", include: ["x/*.blood"] }]', ["batches", "Batch", "name", "include"]),
        ('src: "sources"', ["src"]),
        (
            'deps: [Dep { source: .Path { path: "../spec-blood" }, name: "x" }, Dep { name: "y", source: .Blood }]',
            [],
        ),
        ('deps: [Dep { name: "x", source: .Path { path: "../other" } }]', ['x: .Path { path: "../other" }']),
        ('deps: [Dep { name: "x", source: .Git { url: "u" } }]', ["Git", "url", 'x: .Git { url: "u" }']),
        ('deps: [Dep { name: "ams_spec" }, Dep { name: "x", source: .Blood }]', ["ams_spec: None"]),
        ('ffi: Ffi { common: Link { c_sources: ["shim.c"] } }', ["shim.c"]),
        ('ffi: Ffi { common: Link { c_sources: ["harfbuzz/shim.c"] } }', ["harfbuzz/shim.c"]),
        ('ffi: Ffi { common: Link { include_dirs: ["harfbuzz/src/../c"] } }', ["harfbuzz/src/../c"]),
        ('ffi: Ffi { common: Link { c_flags: ["-O3", "-include", "x.h"] } }', ["-include", "x.h"]),
        ('ffi: Ffi { common: Link { lib_dirs: ["harfbuzz/lib"] } }', ["harfbuzz/lib"]),
        (
            'ffi: Ffi { linux: Link { lib_dirs: ["harfbuzz/lib", "vendor/lib"] } }',
            ["harfbuzz/lib", "vendor/lib"],
        ),
        ('ffi: Ffi { macos: Link { ld_flags: ["x.o"] } }', ["ld_flags"]),
    ],
)
def test_the_reading_of_a_manifest_finds_what_the_keys_leave_out(line, unread):
    """The library folder the package that holds HarfBuzz may name is found in any other package and not in that one."""
    text = f'Package {{\n    name: "ams_x"\n    {line}\n}}\n'
    assert _unread_of_a_manifest(text, vendored=False) == unread
    assert _unread_of_a_manifest(text, vendored=True) == [path for path in unread if path != "harfbuzz/lib"]


def test_the_sweep_package_links_the_library_that_blood_harfbuzz_compiles():
    """The manifest names the folder and the library `blood_harfbuzz.ensure_archive` writes, first among each host's libraries, and compiles no C itself."""
    text = (REPO_ROOT / blood_harfbuzz.PACKAGE_HOME.parent / "package.blood").read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", "", text)
    folder = blood_harfbuzz.archive_path(REPO_ROOT).parent.relative_to(
        REPO_ROOT / blood_harfbuzz.PACKAGE_HOME.parent
    )
    assert re.findall(r"lib_dirs:\s*\[([^\]]*)\]", code) == [f'"{folder.as_posix()}"']
    hosts = dict(re.findall(r"(\w+): Link \{ libs: \[\"(\w+)\"", code))
    assert hosts == {"macos": blood_harfbuzz.LIBRARY, "linux": blood_harfbuzz.LIBRARY}
    assert "c_sources" not in code


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    """Each source the programs are compiled from without its comment lines, by its path under engine/."""
    return {
        path.relative_to(REPO_ROOT / "engine").as_posix(): re.sub(
            r"^\s*//.*$", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE
        )
        for package in blood_build.PACKAGES
        for path in _compiled(_package_files(package))
    }


def _naming(code: dict[str, str], pattern: str) -> dict[str, int]:
    """How often each source of `code` that matches `pattern` does."""
    counts = {name: len(re.findall(pattern, text)) for name, text in code.items()}
    return {name: count for name, count in counts.items() if count}


@pytest.mark.parametrize("name", blood_build.PROGRAMS)
def test_a_program_names_no_package_it_is_not_built_from(name, code):
    """Blood lets a source name any package of the workspace, whether or not a manifest states the dependency, so the sources are held to the packages whose digests answer for the program (`blood_build.PROGRAMS`)."""
    spaces: dict[str, str] = {}
    for path, text in code.items():
        if Path(path).name not in blood_build.MANIFEST_NAMES:
            [space] = re.findall(r"^namespace (\w+)$", text, re.MULTILINE)
            assert spaces.setdefault(space, path.split("/")[0]) == path.split("/")[0], path
    assert sorted(spaces.values()) == sorted(blood_build.PACKAGES)
    packages = blood_build.PROGRAMS[name].packages
    others = "|".join(space for space, package in spaces.items() if package not in packages)
    named = _naming(code, rf"\b(?:{others})\.") if others else {}
    assert [path for path in named if path.split("/")[0] in packages] == []


def test_the_programs_call_c_from_the_files_that_declare_it(code):
    """The calls that the compiler cannot check stand in the files that declare the C library's, HarfBuzz's and the kernel's allocator setting, and nothing else asks for the compiler's unsafe service."""
    assert _naming(code, r"\bextern service\b") == {
        "build-blood/kernel_proc.blood": 1,
        "kernel-main-blood/main.blood": 1,
        "sweep-blood/hb.blood": 1,
        "sweep-blood/posix.blood": 1,
    }
    assert _naming(code, r"\bUnsafe\b") == {}


# How a source names the C library's calls that start a process or put another program in this one's place.
C_STARTS = r'= "(?:posix_spawnp?|v?fork|f?exec\w*|system|popen)"'
# How a source names what Blood's `std` offers for that: the runners, the commands they take, and the parts of `std.perf` and of its helpers for tests that run a program. `Process` has other methods, so the ones that start nothing are named.
STD_STARTS = (
    r"\bstd\.sys\.(?!SPAWN_)\w*(?:[Rr]un|[Ss]pawn|[Ee]xec|[Cc]ommand|[Ss]hell|ShBuilder|argv|[Bb]atch|ProcSys)\w*"
    r"|\bProcess\.(?!(?:pid|self_path|kill|ignore_sigpipe|exit)\b)\w+"
    r"|\bstd\.perf\.PerfSampler\b|\bstd\.r#test\b"
)


def test_the_build_package_starts_a_process_in_one_place_alone(code):
    """The package's code starts a process through `start_child` in `engine/build-blood/kernel_run.blood` alone, which starts a kernel, so none runs without the relink lock, the limits and the stops that function holds a child to. Each function on the way to the C call is named where it is defined and where the next one calls it, and nowhere else. The other packages hold other starts, the sweep's units and the kernel's questions to the system's tools, and `engine/test_blood_code_closure.py` holds that the build program reaches none of them."""
    assert _naming(code, C_STARTS) == {"build-blood/kernel_proc.blood": 1, "sweep-blood/posix.blood": 1}
    assert _naming(code, r"\bKernelPosix\.spawn\b") == {"build-blood/kernel_proc.blood": 1}
    assert _naming(code, r"\bstart_program\b") == {"build-blood/kernel_proc.blood": 2}
    assert _naming(code, r"\bstart_kernel\b") == {
        "build-blood/kernel_proc.blood": 1,
        "build-blood/kernel_run.blood": 1,
    }
    assert _naming(code, r"\bstart_child\b") == {"build-blood/kernel_run.blood": 2}
    assert _naming(code, r"\bPosix\.spawn\b") == {"sweep-blood/sweep_proc.blood": 1}
    assert set(_naming(code, STD_STARTS)) == {"kernel-blood/stats.blood"}


# The fields of the emission's plan that `behavior_classes` gives no token: the feature code, whose shapes the other fields hold, and lists of glyphs.
SHAPELESS = {
    "GsubPlan": {"code", "lock_inputs", "named_glyphs"},
    "Formation": set(),
}


@pytest.mark.parametrize(("struct", "held"), [("GsubPlan", "plan"), ("Formation", "plan.formation")])
def test_the_behavior_classes_are_asked_about_every_field_of_the_plan(struct, held):
    """The conformance sweeps are due when `behavior_classes` names a new shape. A field added to the plan gets its token there, or a line in `SHAPELESS` when it asks nothing new of a shaper; without either, a rune edit that first fills it would leave the sweeps' greens standing."""
    text = (REPO_ROOT / "engine/build-blood/emit_gsub.blood").read_text()
    body = re.search(rf"^pub struct {struct} \{{\n(.*?)^\}}", text, re.M | re.S)
    classes_of = re.search(r"^pub fn behavior_classes\(.*?^\}", text, re.M | re.S)
    assert body and classes_of
    fields = set(re.findall(r"^    (?:pub |priv )?(\w+):", body[1], re.M))
    asked = set(re.findall(rf"\b{re.escape(held)}\.(\w+)", classes_of[0]))
    assert asked and fields - asked == SHAPELESS[struct]
