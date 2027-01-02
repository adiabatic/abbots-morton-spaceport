"""Holds `engine/bootstrap.sh`, which compiles the program, to what it says it does, in a checkout of its own whose path has a space in it, with stand-ins for `blood`, `clang`, `ar` and `curl` on a PATH that holds nothing else but the system's tools the script calls. The stand-in for `blood` writes a program that answers `record` as `ams` does, by the sources on disk."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from engine.tools import ams_program, closure_record

SCRIPT = ams_program.REPO_ROOT / ams_program.BOOTSTRAP
PIN = "9.8.7"
URL = "https://example.invalid/uharfbuzz-1.0.tar.gz"
TOOLS = "sh cat chmod cksum cut dirname env find gzip head mkdir mv rm sed sleep sort tar touch tr uname xargs".split()
# What the machine has one of: a digest of files, and a lock around a command.
EITHER = (("sha256sum", "shasum"), ("flock", "lockf"))

PROGRAM = """#!/bin/sh
root=$2; root=${root#--root=}
sum() { cat "$root"/engine/*-blood/main.blood "$root"/engine/workspace.blood "$root"/engine/package.lock "$root"/uv.lock | cksum; }
case "$3" in
    --check) [ "$(cat "$0.0.json")" = "$(sum)" ] ;;
    *)
        echo "$3 $4" >>"$KIT/recorded"
        [ ! -f "$KIT/edit-late" ] || { sh "$KIT/edit-late"; rm "$KIT/edit-late"; exit 1; }
        target=${5#--install=}
        sum >"$target.0.json"
        mv "$0" "$target"
        ;;
esac
"""
BLOOD = """#!/bin/sh
echo "$*" >>"$KIT/blood"
case "$1" in
    --version) echo "blood ${BLOOD_TOOLCHAIN} (#0)" ;;
    pkg) [ -f "$KIT/packages" ] || { [ "$3" != --offline ] && [ ! -f "$KIT/no-network" ] && touch "$KIT/packages"; } ;;
    build)
        env >"$KIT/build-env"
        [ ! -f "$KIT/slow" ] || sleep 1
        [ ! -f "$KIT/edit" ] || { sh "$KIT/edit"; rm "$KIT/edit"; }
        [ ! -f "$KIT/broken" ] || { echo "the source does not compile"; exit 1; }
        cat "$KIT/program" >"$4"
        chmod +x "$4"
        ;;
    *) pwd >"$KIT/asked"; for one in "$@"; do echo "<$one>" >>"$KIT/asked"; done; env >"$KIT/asked-env"; exit 7 ;;
esac
"""
CLANG = """#!/bin/sh
case "$1" in
    -dumpversion) echo VERSION.1.2 ;;
    --version) echo "stand-in clang VERSION"; echo more ;;
    *)
        echo "$0 $*" >>"$KIT/clang"
        while [ "$1" != -o ]; do shift; done
        cat src/harfbuzz.cc >"$2"
        ;;
esac
"""
AR = '#!/bin/sh\ncat "$3" >"$2"\n'
# The host as `uname` names it, this machine's unless SYSTEM and MACHINE name another.
UNAME = """#!/bin/sh
system=${SYSTEM:-HOST_SYSTEM}
machine=${MACHINE:-HOST_MACHINE}
case "$1" in
    -s) echo "$system" ;;
    -m) echo "$machine" ;;
    *) echo "$system $machine" ;;
esac
"""
CURL = """#!/bin/sh
echo "$*" >>"$KIT/curl"
[ ! -f "$KIT/no-network" ] || exit 22
while [ "$1" != -o ]; do shift; done
cat "$KIT/served" >"$2"
"""


def _executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


class Checkout:
    """A checkout the script runs in, with the folder `kit` where the stand-ins log what they are asked and are told what to do."""

    def __init__(self, home: Path) -> None:
        self.root, self.kit, self.bin = home / "a checkout", home / "kit", home / "bin"
        self.engine = self.root / "engine"
        for folder in (self.kit, self.bin, *(self.engine / name for name in closure_record.PACKAGES)):
            folder.mkdir(parents=True)
        for name in closure_record.PACKAGES:
            (self.engine / name / "main.blood").write_text("namespace ams\n", encoding="utf-8")
        shutil.copy2(SCRIPT, self.engine)
        (self.engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
        (self.engine / "package.lock").write_text(
            f'      url: "https://example.invalid/blood.git"\n      ref: "refs/tags/v{PIN}"\n'
            '      url: "https://example.invalid/other.git"\n      ref: "refs/tags/v1.1.1"\n',
            encoding="utf-8",
        )
        self.source = self.engine / "kernel-blood" / "main.blood"
        self.program = self.root / ams_program.TARGET / "ams"
        self.library = self.engine / "sweep-blood" / "harfbuzz" / "lib" / "libharfbuzz_ams.a"
        for tool in TOOLS:
            self._link(tool)
        for names in EITHER:
            self._link(next(name for name in names if shutil.which(name)))
        (self.bin / "uname").unlink()
        _executable(
            self.bin / "uname",
            UNAME.replace("HOST_SYSTEM", os.uname().sysname).replace("HOST_MACHINE", os.uname().machine),
        )
        _executable(self.bin / "blood", BLOOD)
        self.clang("clang", 19)
        _executable(self.bin / "ar", AR)
        _executable(self.bin / "curl", CURL)
        (self.kit / "program").write_text(PROGRAM, encoding="utf-8")
        (self.kit / "packages").touch()
        self.serve("the library")

    def _link(self, tool: str) -> None:
        found = shutil.which(tool)
        assert found is not None, tool
        (self.bin / tool).symlink_to(found)

    def clang(self, name: str, version: int, folder: Path | None = None) -> None:
        _executable((folder or self.bin) / name, CLANG.replace("VERSION", str(version)))

    def serve(self, content: str, *, pinned: bool = True) -> str:
        """Put a source of HarfBuzz that holds `content` where the stand-in downloads it from, and with `pinned` its hash in uv.lock. Returns the hash."""
        with tarfile.open(self.kit / "served", "w:gz") as archive:
            member = tarfile.TarInfo("uharfbuzz-1.0/harfbuzz/src/harfbuzz.cc")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content.encode()))
        digest = hashlib.sha256((self.kit / "served").read_bytes()).hexdigest()
        if pinned:
            (self.root / "uv.lock").write_text(
                f'[[package]]\nname = "other"\nsdist = {{ url = "x", hash = "sha256:00" }}\n\n[[package]]\nname = "uharfbuzz"\nversion = "1.0"\nsdist = {{ url = "{URL}", hash = "sha256:{digest}", size = 1 }}\nwheels = []\n\n',
                encoding="utf-8",
            )
        return digest

    def start(self, *arguments: str, cwd: Path | None = None, **variables: str) -> subprocess.Popen[str]:
        environment = {
            "PATH": str(self.bin),
            "HOME": str(self.kit / "home"),
            "KIT": str(self.kit),
            **variables,
        }
        return subprocess.Popen(
            [self.engine / "bootstrap.sh", *arguments],
            cwd=cwd or self.root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def run(self, *arguments: str, cwd: Path | None = None, **variables: str) -> tuple[int, str]:
        with self.start(*arguments, cwd=cwd, **variables) as process:
            said = process.communicate(timeout=60)[0]
        return process.returncode, said

    def log(self, name: str) -> list[str]:
        path = self.kit / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def compiles(self) -> int:
        """How many times the program has been compiled."""
        return sum(line.startswith("build ") for line in self.log("blood"))


@pytest.fixture
def checkout(tmp_path) -> Checkout:
    return Checkout(tmp_path)


def test_a_fresh_checkout_downloads_and_compiles_and_the_next_call_does_nothing(checkout):
    """The library is made with HarfBuzz's own flags, and the program told the digest of its sources from before the compile, by what `sha256sum` prints of them, and which Clang there is."""
    status, said = checkout.run()
    assert status == 0, said
    assert [line for line in said.splitlines() if "ing " in line] == [
        f"downloading HarfBuzz from {URL}",
        "compiling HarfBuzz",
        "compiling ams",
    ]
    assert checkout.library.read_text(encoding="utf-8") == "the library"
    [command] = checkout.log("clang")
    assert " -c -std=c++11 " in command and " -Isrc -o ../../harfbuzz.o src/harfbuzz.cc" in command
    sources = [f"{name}/main.blood" for name in sorted(closure_record.PACKAGES)]
    printed = "".join(
        f"{hashlib.sha256((checkout.engine / name).read_bytes()).hexdigest()}  {name}\n"
        for name in (
            *sources,
            "workspace.blood",
            "package.lock",
            "sweep-blood/harfbuzz/made",
            "bootstrap.sh",
        )
    )
    assert checkout.log("recorded") == [
        f"--sources={hashlib.sha256(printed.encode()).hexdigest()} --compiler=stand-in clang 19"
    ]
    asked = checkout.log("blood")
    assert checkout.run() == (0, "")
    assert checkout.log("blood") == asked and len(checkout.log("clang")) == len(checkout.log("curl")) == 1
    assert sorted(path.name for path in checkout.program.parent.iterdir()) == [
        ".bootstrap.lock",
        "ams",
        "ams.0.json",
    ]


def test_an_edit_to_a_source_is_compiled_and_one_to_a_test_is_not(checkout):
    assert checkout.run()[0] == 0
    (checkout.source.parent / "main_tests.blood").write_text("namespace ams\n", encoding="utf-8")
    assert checkout.run() == (0, "")
    checkout.source.write_text("namespace ams\nedited\n", encoding="utf-8")
    assert checkout.run() == (0, "compiling ams\n")
    assert checkout.compiles() == 2 and len(checkout.log("clang")) == 1


def test_another_harfbuzz_is_downloaded_and_compiled_with_the_program(checkout):
    assert checkout.run()[0] == 0
    checkout.serve("another library")
    assert checkout.run()[0] == 0
    assert checkout.library.read_text(encoding="utf-8") == "another library" and checkout.compiles() == 2


def test_a_download_of_another_hash_is_refused_and_not_kept(checkout):
    checkout.serve("the library")
    pinned = hashlib.sha256((checkout.kit / "served").read_bytes()).hexdigest()
    other = checkout.serve("something else", pinned=False)
    status, said = checkout.run()
    assert status == 2 and f"{URL} has the SHA-256 {other}, and uv.lock pins {pinned}" in said
    assert not list(checkout.engine.glob("harfbuzz/*")) and not checkout.library.exists()
    assert checkout.compiles() == 0 and checkout.log("clang") == []


def test_a_damaged_source_on_disk_is_downloaded_again(checkout):
    digest = checkout.serve("the library")
    held = checkout.engine / "harfbuzz" / f"{digest}.tar.gz"
    held.parent.mkdir()
    held.write_text("half of it", encoding="utf-8")
    assert checkout.run()[0] == 0
    assert hashlib.sha256(held.read_bytes()).hexdigest() == digest


def test_a_source_that_does_not_download_is_named(checkout):
    (checkout.kit / "no-network").touch()
    status, said = checkout.run()
    assert status == 2 and f"bootstrap.sh: {URL} did not download" in said
    (checkout.bin / "curl").unlink()
    status, said = checkout.run()
    assert status == 2 and "no curl on the PATH" in said and "save the file as engine/harfbuzz/" in said


def test_packages_that_this_machine_lacks_are_downloaded_once(checkout):
    (checkout.kit / "packages").unlink()
    assert checkout.run()[0] == 0
    checkout.source.write_text("edited\n", encoding="utf-8")
    assert checkout.run()[0] == 0
    assert checkout.log("blood").count("pkg fetch") == 1
    (checkout.kit / "packages").unlink()
    (checkout.kit / "no-network").touch()
    checkout.source.write_text("edited again\n", encoding="utf-8")
    status, said = checkout.run()
    assert status == 2 and "the packages that package.lock pins did not download" in said


def test_a_missing_or_another_compiler_is_named(checkout):
    """The Blood the lock pins runs whatever version the caller's environment names, and one that does not say that version stops the compile."""
    x86 = {"SYSTEM": "Linux", "MACHINE": "x86_64"}
    (checkout.bin / "clang").unlink()
    status, said = checkout.run(**x86)
    assert status == 2 and "no clang on the PATH: install Clang 16 or later" in said
    checkout.clang("clang", 15)
    status, said = checkout.run(**x86)
    assert status == 2 and "is no Clang 16 or later" in said
    checkout.clang("clang", 16)
    assert checkout.run(BLOOD_TOOLCHAIN="0.0.1", BLOOD_DB="x", BLOOD_CPU="y", **x86)[0] == 0
    compiled = checkout.log("build-env")
    assert {f"BLOOD_TOOLCHAIN={PIN}", "BLOOD_TOOLCHAIN_AUTO=0", "BLOOD_JOBS=2"} <= set(compiled)
    assert not [line for line in compiled if line.startswith(("BLOOD_DB=", "BLOOD_CPU=", "BLOOD_CC="))]
    checkout.source.write_text("edited\n", encoding="utf-8")
    _executable(checkout.bin / "blood", "#!/bin/sh\necho 'no such toolchain'\n")
    status, said = checkout.run(**x86)
    assert status == 2 and f"takes Blood {PIN}, and `blood --version` says: no such toolchain" in said
    (checkout.bin / "blood").unlink()
    status, said = checkout.run(**x86)
    assert status == 2 and f"no blood on the PATH or in ~/.blood/bin: install Blood {PIN}" in said


def test_the_installers_own_folder_is_searched_after_the_path(checkout):
    installed = checkout.kit / "home" / ".blood" / "bin"
    installed.mkdir(parents=True)
    (checkout.bin / "blood").rename(installed / "blood")
    assert checkout.run()[0] == 0


def test_harfbuzz_is_compiled_by_the_clang_that_blood_takes(checkout):
    """The one `BLOOD_CC` names, a relative path from the caller's folder; else on Linux the newest versioned one, or a `clang` in an earlier folder of the PATH that is no older, and `clang` where there is none and on macOS."""
    for name, version in (("clang-17", 17), ("clang-20", 20)):
        checkout.clang(name, version)
    assert checkout.run()[0] == 0
    [command] = checkout.log("clang")
    assert Path(command.split()[0]).name == ("clang-20" if sys.platform == "linux" else "clang")
    for version, taken in ((19, "clang-20"), (20, "clang")):
        earlier = checkout.kit / f"earlier {version}"
        earlier.mkdir()
        checkout.clang("clang", version, earlier)
        (checkout.kit / "clang").unlink()
        shutil.rmtree(checkout.library.parent)
        assert checkout.run(PATH=f"{earlier}:{checkout.bin}")[0] == 0
        [command] = checkout.log("clang")
        assert f"/{taken if sys.platform == 'linux' else 'clang'} -c " in command
    (checkout.root / "tools").mkdir()
    checkout.clang("mine", 18, checkout.root / "tools")
    shutil.rmtree(checkout.library.parent)
    assert checkout.run(cwd=checkout.root / "tools", BLOOD_CC="../tools/mine")[0] == 0
    assert "/tools/../tools/mine -c " in checkout.log("clang")[1]
    named = [line for line in checkout.log("build-env") if line.startswith("BLOOD_CC=")]
    assert named == [f"BLOOD_CC={checkout.root}/tools/../tools/mine"]


def test_on_64_bit_arm_blood_takes_clang_18_or_apples_17(checkout):
    """Blood takes Clang 18 or later there, or Apple Clang 17 or later, which Apple's banner names, and a versioned Clang older than 18 is passed over; elsewhere it takes Clang 16 or later."""
    arm = {"SYSTEM": "Linux", "MACHINE": "aarch64"}
    checkout.clang("clang-17", 17)
    assert checkout.run(**arm)[0] == 0
    [command] = checkout.log("clang")
    assert Path(command.split()[0]).name == "clang"
    for system, machine in (("Linux", "aarch64"), ("Darwin", "arm64")):
        checkout.clang("clang", 17)
        shutil.rmtree(checkout.library.parent, ignore_errors=True)
        status, said = checkout.run(SYSTEM=system, MACHINE=machine)
        assert status == 2 and "is no Clang 18 or later, or Apple Clang 17 or later: install one" in said
    _executable(
        checkout.bin / "clang",
        CLANG.replace("stand-in clang VERSION", "Apple clang version 17.0.0 (clang-1700.0.13.5)").replace(
            "VERSION", "17"
        ),
    )
    assert checkout.run(SYSTEM="Darwin", MACHINE="arm64")[0] == 0
    (checkout.bin / "clang").unlink()
    (checkout.bin / "clang-17").unlink()
    shutil.rmtree(checkout.library.parent, ignore_errors=True)
    status, said = checkout.run(**arm)
    assert (
        status == 2 and "no clang on the PATH: install Clang 18 or later, or Apple Clang 17 or later" in said
    )
    checkout.clang("clang", 16)
    assert checkout.run(SYSTEM="Linux", MACHINE="x86_64")[0] == 0


@pytest.mark.parametrize("undone", [False, True])
def test_a_source_edited_during_the_compile_is_compiled_again(checkout, undone):
    """The compiler may have read either content, so an edit that is undone before the compile ends counts too."""
    source = f"'{checkout.source}'"
    edit = f"cat {source} >{source}.held; echo edited >{source}"
    checkout.kit.joinpath("edit").write_text(
        f"{edit}; cat {source}.held >{source}\n" if undone else f"{edit}\n", encoding="utf-8"
    )
    assert checkout.run()[0] == 0
    assert checkout.compiles() == 2
    assert checkout.source.read_text(encoding="utf-8") == ("namespace ams\n" if undone else "edited\n")
    assert checkout.run() == (0, "")


@pytest.mark.parametrize("undone", [False, True])
def test_a_source_edited_while_the_program_takes_its_record_is_compiled_again(checkout, undone):
    """The record's digests may be of either content too."""
    source = f"'{checkout.source}'"
    edit = f"cat {source} >{source}.held; echo edited >{source}"
    (checkout.kit / "edit-late").write_text(
        f"{edit}; cat {source}.held >{source}\n" if undone else f"{edit}\n", encoding="utf-8"
    )
    assert checkout.run()[0] == 0
    assert checkout.compiles() == 2 and checkout.run() == (0, "")


def test_a_clock_behind_the_sources_ends_the_tries(checkout):
    """Every source then looks edited since the compile began."""
    (checkout.bin / "touch").unlink()
    _executable(checkout.bin / "touch", f'#!/bin/sh\nexec {shutil.which("touch")} -t 200001010000 "$@"\n')
    status, said = checkout.run()
    assert status == 2 and "or has a time in the future" in said and 2 <= checkout.compiles() <= 9
    # The last try may have put the program in its place, and nothing takes it for the sources'.
    compiles = checkout.compiles()
    (checkout.bin / "touch").unlink()
    checkout._link("touch")
    assert checkout.run()[0] == 0 and checkout.compiles() == compiles + 1


def test_a_program_that_does_not_compile_leaves_the_one_there(checkout):
    assert checkout.run()[0] == 0
    before = checkout.program.read_bytes()
    checkout.source.write_text("edited\n", encoding="utf-8")
    (checkout.kit / "broken").touch()
    status, said = checkout.run()
    assert status == 1 and "the source does not compile" in said
    assert checkout.program.read_bytes() == before and checkout.compiles() == 2
    (checkout.kit / "broken").unlink()
    assert checkout.run()[0] == 0 and checkout.compiles() == 3


def test_two_calls_at_once_compile_once(checkout):
    (checkout.kit / "slow").touch()
    calls = [checkout.start() for _ in range(2)]
    said = [call.communicate(timeout=60)[0] for call in calls]
    assert [call.returncode for call in calls] == [0, 0], said
    assert checkout.compiles() == len(checkout.log("curl")) == 1


@pytest.mark.skipif(shutil.which("flock") is None, reason="takes its lock with `flock`")
def test_a_call_whose_lock_holder_is_killed_keeps_the_next_one_waiting(checkout):
    (checkout.kit / "slow").touch()
    first = checkout.start()
    deadline = time.monotonic() + 30
    while not checkout.compiles():
        assert time.monotonic() < deadline and first.poll() is None
        time.sleep(0.02)
    first.kill()
    assert checkout.run()[0] == 0 and checkout.compiles() == 1
    first.communicate(timeout=60)


def test_what_a_killed_call_left_is_deleted(checkout):
    left = checkout.program.parent / ".new.2147483000" / "harfbuzz"
    left.mkdir(parents=True)
    (left.parent / "ams").write_text("half a program", encoding="utf-8")
    assert checkout.run()[0] == 0 and not left.parent.exists()


def test_blood_runs_in_the_callers_folder_with_the_library_in_place(checkout):
    """The arguments and the exit status pass through, and no program is compiled."""
    folder = checkout.engine / "sweep-blood"
    assert checkout.run("blood", "test", "-k", "two words", cwd=folder, BLOOD_JOBS="5")[0] == 7
    assert checkout.log("asked") == [str(folder.resolve()), "<test>", "<-k>", "<two words>"]
    asked = checkout.log("asked-env")
    assert {f"BLOOD_TOOLCHAIN={PIN}", "BLOOD_JOBS=5", "BLOOD_THREADS=2"} <= set(asked)
    assert not [line for line in asked if line.startswith("AMS_BOOTSTRAP=")]
    assert checkout.library.is_file() and checkout.compiles() == 0


def test_a_lock_of_no_one_blood_release_and_other_arguments_are_refused(checkout):
    assert checkout.run("build") == (
        2,
        "bootstrap.sh: it takes no arguments, or `blood` and what to run it with\n",
    )
    lock = checkout.engine / "package.lock"
    lock.write_text(lock.read_text(encoding="utf-8").replace("other.git", "blood.git"), encoding="utf-8")
    status, said = checkout.run()
    assert status == 2 and "package.lock takes its packages from no one release of Blood" in said


def test_the_script_finds_this_checkouts_program_current():
    """The real script over the real program: the suite's own session has it compiled."""
    ams_program.ensure_built()
    ran = subprocess.run([SCRIPT], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=os.environ)
    assert (ran.returncode, ran.stdout, ran.stderr) == (0, "", "")
