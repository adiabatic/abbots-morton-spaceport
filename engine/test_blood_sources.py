"""What the tools take for granted of the Blood packages' sources, read from their text without a compiler: that no manifest compiles in a file that the program's record leaves out (`program_sources` in `engine/build-blood/program_record.blood`); that no source names a package outside the group of commands that a test's closure takes for its inputs (`closure_record.PROGRAMS`); that no derive takes the text of a comment, which the digests of the code leave out; and that the C library is called, and a kernel started, from the files meant for it. What the record covers of a source is the compiler's answer and `engine/build-blood/program_record_tests.blood`'s to hold, and `engine/test_blood_code_closure.py` holds which code its digests of a part leave out."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from engine.tools import ams_program, closure_record

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE = REPO_ROOT / "engine"
# The package that picks the group of commands a command line names, and holds the program's entry.
MAIN_PACKAGE = "ams-blood"
# The packages whose code each group's commands run, by the word that names the group.
GROUPS = {program.group: program.packages for program in closure_record.PROGRAMS}
# The folder that the script puts HarfBuzz's library in, and the package that links it.
LIBRARY_FOLDER = "harfbuzz/lib"
LIBRARY = "harfbuzz_ams"
SWEEP_PACKAGE = "sweep-blood"


def _manifests() -> dict[str, str]:
    """The text of each package's manifest, by the package's folder, and of the workspace's, under `engine`."""
    found = {path.parent.name: path for path in ENGINE.glob("*-blood/package.blood")}
    found[ENGINE.name] = ENGINE / "workspace.blood"
    return {home: path.read_text(encoding="utf-8") for home, path in found.items()}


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
    """`closure_record.PROGRAMS` holds the packages whose code each group's commands run: the package that dispatches them, and the group's own with what its manifest depends on. So an edit to any of them runs the tests of that group again. A dependency on a package of the workspace that the manifest states without a source is followed as well."""
    manifests = _manifests()
    members = re.search(r"members:\s*\[([^\]]*)\]", manifests.pop(ENGINE.name))
    assert members is not None
    assert (
        sorted(re.findall(r'"([^"]*)"', members[1])) == sorted(closure_record.PACKAGES) == sorted(manifests)
    )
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

    assert [home for home, text in manifests.items() if 'entry: "ams.main"' in text] == [MAIN_PACKAGE]
    assert set(GROUPS["checkout"]) == linked(MAIN_PACKAGE) == set(closure_record.PACKAGES)
    assert GROUPS["store"] == GROUPS["sweep"]
    assert {
        group: set(packages) for group, packages in GROUPS.items() if group not in {"checkout", "store"}
    } == {
        group: {MAIN_PACKAGE} | linked(f"{group}-blood")
        for group in GROUPS
        if group not in {"checkout", "store"}
    }


# The fields a manifest may write. The rest of what Blood takes there needs a rule in the record first: `src` and `batches` choose which files a build compiles, a batch being able to compile a `*_tests.blood` file into the program, and `frameworks` and `ld_flags` link what no record names. `lib_dirs` may name the HarfBuzz library's folder alone, which the record names by what `engine/bootstrap.sh` writes beside the library.
MANIFEST_FIELDS = {
    "Workspace": {"members"},
    "Package": {"name", "version", "entry", "deps", "ffi"},
    "Dep": {"name", "source", "allow_ffi"},
    "Path": {"path"},
    "Ffi": {"symbols", "common", "macos", "linux"},
    "Link": {"c_sources", "include_dirs", "c_flags", "libs", "lib_dirs"},
}


def _is_read(source: str | None) -> bool:
    """Whether the record covers the package that a dependency's `source` names: a folder beside this one, or the compiler's release of a package, which the lock pins."""
    folder = re.fullmatch(r'\.Path\s*\{\s*path:\s*"\.\./([\w-]+)"\s*\}', source or "")
    return source == ".Blood" or (folder is not None and folder[1] in closure_record.PACKAGES)


def _unread_of_a_manifest(text: str, *, vendored: bool) -> list[str]:
    """What a manifest writes that could compile or link in a file the record leaves out: a field `MANIFEST_FIELDS` lacks, a dependency whose source the record does not cover (`_is_read`) or that states none, which Blood finds in the workspace by its name, a C source or an include directory, a library folder other than the HarfBuzz library's, which only the package that holds it may name (`vendored`), and a C flag that names a file."""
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
        found += re.findall(r'"([^"]*)"', listed)
    for listed in re.findall(r"lib_dirs:\s*\[([^\]]*)\]", code):
        found += [path for path in re.findall(r'"([^"]*)"', listed) if not vendored or path != LIBRARY_FOLDER]
    for listed in re.findall(r"c_flags:\s*\[([^\]]*)\]", code):
        found += [
            flag for flag in re.findall(r'"([^"]*)"', listed) if not re.match(r"-(?:std=|D|O|w$)", flag)
        ]
    return found


def test_no_manifest_compiles_in_a_file_the_record_leaves_out():
    """The record is over the `.blood` files of each package's folder but `*_tests.blood`, as the compiler compiles for a manifest that says nothing else, and names HarfBuzz by its release and the flags that compile it. So the manifests say nothing that changes which files are compiled, and the only C they link is HarfBuzz."""
    unread = {
        home: _unread_of_a_manifest(text, vendored=home == SWEEP_PACKAGE)
        for home, text in _manifests().items()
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
def test_the_reading_of_a_manifest_finds_what_the_record_leaves_out(line, unread):
    """The library folder the package that holds HarfBuzz may name is found in any other package and not in that one."""
    text = f'Package {{\n    name: "ams_x"\n    {line}\n}}\n'
    assert _unread_of_a_manifest(text, vendored=False) == unread
    assert _unread_of_a_manifest(text, vendored=True) == [path for path in unread if path != "harfbuzz/lib"]


def test_the_sweep_package_links_the_library_that_the_script_compiles():
    """The manifest names the folder and the library that `engine/bootstrap.sh` writes, first among each host's libraries, and compiles no C itself."""
    code = re.sub(r"//[^\n]*", "", _manifests()[SWEEP_PACKAGE])
    assert re.findall(r"lib_dirs:\s*\[([^\]]*)\]", code) == [f'"{LIBRARY_FOLDER}"']
    assert dict(re.findall(r"(\w+): Link \{ libs: \[\"(\w+)\"", code)) == {"macos": LIBRARY, "linux": LIBRARY}
    assert "c_sources" not in code
    script = (REPO_ROOT / ams_program.BOOTSTRAP).read_text(encoding="utf-8")
    assert f"vendored={SWEEP_PACKAGE}/harfbuzz\n" in script and f"/lib/lib{LIBRARY}.a" in script


@pytest.fixture(scope="module")
def code() -> dict[str, str]:
    """Each source the program is compiled from without its comment lines, by its path under engine/."""
    return {
        path.relative_to(ENGINE).as_posix(): re.sub(
            r"^\s*//.*$", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE
        )
        for path in sorted(ENGINE.glob("*-blood/*.blood"))
        if path.name != "package.blood" and not path.name.endswith(closure_record.TEST_SUFFIX)
    }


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


def test_every_source_stands_at_the_top_of_its_package():
    """The record asks the compiler about each package by its namespace and reads every folder below it, and the tests here read the top of each package alone."""
    nested = [
        path
        for path in ENGINE.glob("*-blood/*/**/*.blood")
        if not any(part.startswith(".") for part in path.parts)
    ]
    assert [path.relative_to(ENGINE).as_posix() for path in nested] == []


def test_no_source_compiles_a_comment_into_the_program(code):
    """The digests of the program's code are over the compiler's hash of each definition, which leaves its comments out, so a derive that made something of a `///` comment would let a change to the program move none of them."""
    found = {name: derives_that_may_read_comments(text) for name, text in code.items()}
    assert {name: derives for name, derives in found.items() if derives} == {}


def _naming(code: dict[str, str], pattern: str) -> dict[str, int]:
    """How often each source of `code` that matches `pattern` does."""
    counts = {name: len(re.findall(pattern, text)) for name, text in code.items()}
    return {name: count for name, count in counts.items() if count}


@pytest.mark.parametrize("name", GROUPS)
def test_a_groups_code_names_no_package_outside_the_group(name, code):
    """Blood lets a source name any package of the workspace, whether or not a manifest states the dependency, so the sources are held to the packages that a test of the group is run again for (`closure_record.PROGRAMS`)."""
    spaces: dict[str, str] = {}
    for path, text in code.items():
        [space] = re.findall(r"^namespace (\w+)$", text, re.MULTILINE)
        assert spaces.setdefault(space, path.split("/")[0]) == path.split("/")[0], path
    assert sorted(spaces.values()) == sorted(closure_record.PACKAGES)
    packages = GROUPS[name]
    others = "|".join(space for space, package in spaces.items() if package not in packages)
    named = _naming(code, rf"\b(?:{others})\.") if others else {}
    # The package that picks a group names every one of them.
    own = set(packages) - {MAIN_PACKAGE}
    assert [path for path in named if path.split("/")[0] in own] == []


def test_the_programs_call_c_from_the_files_that_declare_it(code):
    """The calls that the compiler cannot check stand in the files that declare the C library's, HarfBuzz's and the kernel's allocator setting, and nothing else asks for the compiler's unsafe service."""
    assert _naming(code, r"\bextern service\b") == {
        "ams-blood/main.blood": 1,
        "build-blood/kernel_proc.blood": 1,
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


def test_the_build_package_starts_a_kernel_in_one_place_alone(code):
    """The package's code starts a kernel through `start_child` in `engine/build-blood/kernel_run.blood` alone, so none runs without the relink lock, the limits and the stops that function holds a child to. `std` runs what else it asks: git, for the commit a build names, the system's tool that tells the power mode, for the journal, and the compiler, for the program's record. Each function on the way to the C call is named where it is defined and where the next one calls it, and nowhere else. The other packages hold other starts, the sweep's units and the kernel's questions to the system's tools, and `engine/test_blood_code_closure.py` holds the font builder to the ones it may reach."""
    assert _naming(code, C_STARTS) == {"build-blood/kernel_proc.blood": 1, "sweep-blood/posix.blood": 1}
    assert _naming(code, r"\bKernelPosix\.spawn\b") == {"build-blood/kernel_proc.blood": 1}
    assert _naming(code, r"\bstart_program\b") == {"build-blood/kernel_proc.blood": 2}
    assert _naming(code, r"\bstart_kernel\b") == {
        "build-blood/kernel_proc.blood": 1,
        "build-blood/kernel_run.blood": 1,
    }
    assert _naming(code, r"\bstart_child\b") == {"build-blood/kernel_run.blood": 2}
    assert _naming(code, r"\bPosix\.spawn\b") == {"sweep-blood/sweep_proc.blood": 1}
    assert set(_naming(code, STD_STARTS)) == {
        "build-blood/build_command.blood",
        "build-blood/journal.blood",
        "build-blood/program_record.blood",
        "kernel-blood/stats.blood",
    }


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
