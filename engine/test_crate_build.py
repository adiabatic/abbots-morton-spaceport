"""Tests for `engine/tools/crate_build.py`: a build never leaves, or takes for current, a binary its sources do not build. Cargo itself builds a crate of a few lines and the library it links; the cases that turn on when an edit lands run over a stand-in for cargo."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine.pipeline import build_exec, fingerprint, kernel_exec, spec_exec
from engine.tools import crate_build, harfbuzz_source, sweep_binary

# For a test that runs cargo itself, which nothing needs while the Blood programs run.
real_cargo = pytest.mark.skipif(
    kernel_exec.BLOOD and shutil.which("cargo") is None,
    reason="the Blood programs run, and this machine has no cargo",
)
# For a test that compiles the repository's four crates whole, which only a run over the Rust programs does.
crates_compiled = pytest.mark.skipif(kernel_exec.BLOOD, reason="the crates are not compiled for this run")

REPO_ROOT = Path(__file__).resolve().parents[1]
# A modification time before any build here, as a file put back with its own time has.
LONG_AGO = 1_600_000_000
# The modules that build a crate through `crate_build`.
CRATE_MODULES = (kernel_exec, spec_exec, build_exec, sweep_binary)


class Checkout:
    """A root with a crate `outer` that links a crate `inner`, whose binary prints a word from each, and the arguments `crate_build.build` takes for it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest = root / "outer" / "Cargo.toml"
        self.binary = root / "outer" / "target" / "release" / "outer"
        self.main = root / "outer" / "src" / "main.rs"
        self.lib = root / "inner" / "src" / "lib.rs"
        self.runs: list[str] = []
        for path, text in (
            (
                self.manifest,
                '[package]\nname = "outer"\nversion = "0.1.0"\nedition = "2021"\n\n'
                '[dependencies]\ninner = { path = "../inner" }\n',
            ),
            (
                root / "inner" / "Cargo.toml",
                '[package]\nname = "inner"\nversion = "0.1.0"\nedition = "2021"\n',
            ),
            (self.main, self.main_text("main")),
            (self.lib, self.lib_text("lib")),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            os.utime(path, (LONG_AGO, LONG_AGO))

    @staticmethod
    def main_text(word: str) -> str:
        return f'fn main() {{\n    println!("{word} {{}}", inner::WORD);\n}}\n'

    @staticmethod
    def lib_text(word: str) -> str:
        return f'pub const WORD: &str = "{word}";\n'

    def paths(self) -> list[Path]:
        return crate_build.source_paths(self.root, ["outer/Cargo.toml"], ["outer/src", "inner/src"])

    def sources(self) -> str:
        return crate_build.digest(self.root, self.paths())

    def build(self) -> subprocess.CompletedProcess:
        return crate_build.build(
            manifest=self.manifest,
            binary=self.binary,
            record=crate_build.record_path(self.binary),
            package="outer",
            linked={"inner": self.root / "inner"},
            sources=self.sources,
            paths=self.paths,
            first_run=lambda: self.runs.append("first run"),
            capture=True,
            timeout=120,
        )

    def current(self) -> bool:
        return crate_build.current(self.binary, crate_build.record_path(self.binary), self.sources())

    def built(self) -> str:
        """Build, and return what the binary prints."""
        finished = self.build()
        assert finished.returncode == 0, finished.stderr.decode()
        assert self.current()
        return subprocess.run([self.binary], capture_output=True, text=True, check=True).stdout.strip()

    @staticmethod
    def put_back(path: Path, text: str) -> None:
        """Write a file as a restore that keeps times does: with the content and the modification time it had before the edit."""
        path.write_text(text, encoding="utf-8")
        os.utime(path, (LONG_AGO, LONG_AGO))


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Checkout:
    for name in ("CARGO_TARGET_DIR", "CARGO_BUILD_TARGET", "CARGO_BUILD_TARGET_DIR"):
        monkeypatch.delenv(name, raising=False)
    return Checkout(tmp_path / "checkout")


@real_cargo
def test_sources_put_back_with_their_old_times_are_built_again(checkout, monkeypatch, tmp_path):
    """Cargo passes over a source whose content changed and whose time did not move past the last build. A build here makes the binary of the sources on disk whether the edit was to the crate or to one it links, with `CARGO_TARGET_DIR` naming another directory, and when the binary of the other content came from a `cargo build` by hand, which leaves no record. The crate's `target` is there before cargo first runs, as the sweep crate's is with the HarfBuzz source in it."""
    (checkout.manifest.parent / "target" / "harfbuzz").mkdir(parents=True)
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path / "elsewhere"))
    assert checkout.built() == "main lib"
    for path, text, original, edited in (
        (checkout.main, checkout.main_text, "main", "edited lib"),
        (checkout.lib, checkout.lib_text, "lib", "main edited"),
    ):
        path.write_text(text("edited"), encoding="utf-8")
        assert not checkout.current()
        assert checkout.built() == edited
        checkout.put_back(path, text(original))
        assert not checkout.current()
        assert checkout.built() == "main lib"

    monkeypatch.delenv("CARGO_TARGET_DIR")
    checkout.lib.write_text(checkout.lib_text("edited"), encoding="utf-8")
    by_hand = ["cargo", "build", "--release", "--manifest-path", str(checkout.manifest)]
    subprocess.run(by_hand, check=True, capture_output=True, timeout=120)
    checkout.put_back(checkout.lib, checkout.lib_text("lib"))
    assert not checkout.current()
    assert checkout.built() == "main lib"


@real_cargo
def test_a_binary_cargo_leaves_somewhere_else_is_an_error(checkout, monkeypatch):
    """`CARGO_BUILD_TARGET` puts the binary under the target's own directory, where no caller looks, so the build says so, and no older binary is left to run in its place."""
    assert checkout.built() == "main lib"
    checkout.main.write_text(checkout.main_text("edited"), encoding="utf-8")
    version = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    host = re.search(r"^host: (.+)$", version, re.MULTILINE)
    assert host is not None
    monkeypatch.setenv("CARGO_BUILD_TARGET", host[1])
    with pytest.raises(crate_build.NoBinaryError, match="CARGO_BUILD_TARGET"):
        checkout.build()
    assert not checkout.binary.exists() and not checkout.current()


class Cargo:
    """A stand-in for cargo, run in this process: `clean` removes each package's binary beside the crate's, and the library of `inner` with that crate, and `build` writes `compiled()` as the binary, after `during()`, and the library when it is missing."""

    def __init__(self, checkout: Checkout, monkeypatch) -> None:
        self.checkout = checkout
        self.verbs: list[str] = []
        self.forgotten: list[list[str]] = []
        self.library = checkout.binary.parent / "deps" / "libinner-1234.rlib"
        self.returncode = 0
        self.during = lambda: None
        self.compiled = lambda: checkout.main.read_text() + checkout.lib.read_text()
        monkeypatch.setattr(crate_build.subprocess, "run", self)

    def __call__(self, arguments, **_options) -> subprocess.CompletedProcess:
        verb = arguments[1]
        self.verbs.append(verb)
        if verb == "clean":
            packages = [package for flag, package in zip(arguments, arguments[1:]) if flag == "-p"]
            self.forgotten.append(packages)
            for package in packages:
                self.checkout.binary.with_name(package).unlink(missing_ok=True)
            if "inner" in packages:
                self.library.unlink(missing_ok=True)
            return subprocess.CompletedProcess(arguments, 0, b"", b"")
        compiled = self.compiled()
        self.during()
        if self.returncode == 0:
            self.checkout.binary.parent.mkdir(parents=True, exist_ok=True)
            self.checkout.binary.write_text(compiled)
            if not self.library.exists():
                self.library.parent.mkdir(exist_ok=True)
                self.library.write_text(self.checkout.lib.read_text())
        return subprocess.CompletedProcess(arguments, self.returncode, b"", b"error")


@pytest.fixture
def cargo(checkout, monkeypatch) -> Cargo:
    return Cargo(checkout, monkeypatch)


def test_a_current_binary_costs_no_compile_from_nothing(checkout, cargo):
    """With the binary and its sources as the record says, cargo is asked for the build alone, so it compiles nothing it holds compiled."""
    checkout.build()
    assert cargo.verbs == ["clean", "build"] and checkout.current()
    cargo.verbs.clear()
    checkout.build()
    assert cargo.verbs == ["build"] and checkout.current() and checkout.runs == ["first run"] * 2


def test_an_edit_to_the_crate_compiles_no_linked_crate_again(checkout, cargo):
    """A fault-kit row patches one source of the build crate, whose linked kernel's library alone is tens of megabytes. The linked crate is compiled again for an edit to its own sources, and for a library no build here made of them: one a hand build replaced, or one it added beside the recorded one under other flags."""
    checkout.build()
    assert cargo.forgotten == [["outer", "inner"]]

    def forgotten_for(word: str) -> list[str]:
        cargo.forgotten.clear()
        checkout.main.write_text(checkout.main_text(word), encoding="utf-8")
        checkout.build()
        assert checkout.current() and checkout.binary.read_text() == cargo.compiled()
        [packages] = cargo.forgotten
        return packages

    assert forgotten_for("once") == ["outer"]
    checkout.build()
    assert forgotten_for("twice") == ["outer"]
    checkout.lib.write_text(checkout.lib_text("edited"), encoding="utf-8")
    assert forgotten_for("with the library") == ["outer", "inner"]
    assert forgotten_for("after it") == ["outer"]

    cargo.library.write_text("compiled by hand")
    assert forgotten_for("over a replaced library") == ["outer", "inner"]
    beside = cargo.library.with_name("libinner-5678.rmeta")
    beside.write_text("compiled by hand")
    checkout.build()
    assert forgotten_for("beside another library") == ["outer", "inner"]


@real_cargo
def test_a_linked_library_compiled_by_hand_from_an_edit_since_put_back_is_built_again(checkout):
    """Cargo takes the library for current by its time. The build of an edit to the crate, which would link it, compiles it from the sources on disk."""
    assert checkout.built() == "main lib"
    checkout.main.write_text(checkout.main_text("edited"), encoding="utf-8")
    checkout.lib.write_text(checkout.lib_text("edited"), encoding="utf-8")
    by_hand = ["cargo", "build", "--release", "-p", "inner", "--manifest-path", str(checkout.manifest)]
    subprocess.run(by_hand, check=True, capture_output=True, timeout=120)
    checkout.put_back(checkout.lib, checkout.lib_text("lib"))
    assert checkout.built() == "edited lib"


@real_cargo
def test_a_linked_library_of_a_build_that_compiled_only_the_crate_stays(checkout):
    """Cargo itself links the kept library: its file is the one the first build left, and the binary is the one the sources build."""
    assert checkout.built() == "main lib"
    [library] = checkout.binary.parent.rglob("libinner-*.rlib")
    kept = library.stat()
    checkout.main.write_text(checkout.main_text("edited"), encoding="utf-8")
    assert checkout.built() == "edited lib"
    assert (library.stat().st_ino, library.stat().st_mtime_ns) == (kept.st_ino, kept.st_mtime_ns)


def test_cargo_replacing_a_current_binary_is_built_again_from_the_sources(checkout, cargo):
    """A library compiled from an edit since put back, by a `cargo test --release` by hand, leaves the binary alone until the next build links it. The binary was the one the sources build, so one that differs is not taken: the crates are compiled again."""
    checkout.build()
    cargo.verbs.clear()
    truth = cargo.compiled
    cargo.compiled = lambda: truth() if "clean" in cargo.verbs else "linked with the edited library"
    checkout.build()
    assert cargo.verbs == ["build", "clean", "build"]
    assert checkout.binary.read_text() == truth() and checkout.current()


def test_an_edit_made_and_undone_while_cargo_ran_is_built_again(checkout, cargo):
    """The digest of the sources is the same before the compile and after it, and the file's time as well, but cargo may have read the edit; the build sees that the file was written and compiles again. Sources that never hold still fail the build, and leave no binary that passes for current."""
    original = checkout.main.read_text()

    def flicker() -> None:
        checkout.main.write_text(checkout.main_text("edited"), encoding="utf-8")
        checkout.put_back(checkout.main, original)

    def once() -> None:
        cargo.during = lambda: None
        flicker()

    cargo.during = once
    checkout.build()
    assert cargo.verbs == ["clean", "build", "clean", "build"] and checkout.current()

    cargo.during = flicker
    with pytest.raises(crate_build.SourcesMovedError, match="changed during each"):
        checkout.build()
    assert not checkout.current()


def test_a_failed_build_leaves_no_binary_to_run(checkout, cargo):
    """After an edit that does not compile, the binary of the sources before it is gone, so nothing runs it for the edited ones."""
    checkout.build()
    checkout.main.write_text("fn main( {", encoding="utf-8")
    cargo.returncode = 101
    assert checkout.build().returncode == 101
    assert not checkout.binary.exists() and not checkout.current()


def test_a_binary_another_program_replaced_is_not_current(checkout, cargo):
    checkout.build()
    checkout.binary.write_text("another binary")
    assert not checkout.current()
    checkout.build()
    assert checkout.current() and checkout.binary.read_text() == cargo.compiled()


def test_a_linked_crates_own_binary_beside_this_one_survives_the_build(checkout, cargo):
    """The remake links every crate's `target` to one directory, where cargo's clean of a linked crate removes that crate's binary, which its own module has built and is about to run."""
    beside = checkout.binary.with_name("inner")
    beside.parent.mkdir(parents=True)
    beside.write_text("the linked crate's binary")
    checkout.build()
    assert cargo.verbs == ["clean", "build"]
    assert beside.read_text() == "the linked crate's binary"
    assert sorted(path.name for path in beside.parent.iterdir()) == [
        ".outer.sources",
        "deps",
        "inner",
        "outer",
    ]


@pytest.mark.parametrize("module", CRATE_MODULES, ids=lambda module: module.BINARY.name)
def test_each_crates_module_forgets_what_cargo_holds_unless_the_binary_is_current(
    module, monkeypatch, tmp_path, run_crates
):
    """Each module that builds a crate has cargo compile it again when the binary is not the one its sources build, for a source put back with its old time as for any other edit, and names the crate's own `target`, whatever `CARGO_TARGET_DIR` says."""
    run_crates(module)
    source = tmp_path / module.MANIFEST.parent.relative_to(module.REPO_ROOT) / "src" / "main.rs"
    source.parent.mkdir(parents=True)
    source.write_text("fn main() {}\n", encoding="utf-8")
    for name in ("MANIFEST", "BINARY", "LOCK_PATH"):
        monkeypatch.setattr(module, name, tmp_path / getattr(module, name).relative_to(module.REPO_ROOT))
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(harfbuzz_source, "ensure_crate_source", lambda _root: None)
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path / "elsewhere"))
    verbs: list[str] = []

    def run(arguments, **_options):
        if arguments[0] != "cargo":
            return subprocess.CompletedProcess(arguments, 2, b"", b"")
        verbs.append(arguments[1])
        assert arguments[arguments.index("--target-dir") + 1] == str(module.MANIFEST.parent / "target")
        module.BINARY.parent.mkdir(parents=True, exist_ok=True)
        module.BINARY.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        return subprocess.CompletedProcess(arguments, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    module.cargo_build()
    assert verbs == ["clean", "build"]
    module.cargo_build()
    assert verbs == ["clean", "build", "build"]
    source.write_text("fn main() { edited() }\n", encoding="utf-8")
    os.utime(source, (LONG_AGO, LONG_AGO))
    module.cargo_build()
    assert verbs == ["clean", "build", "build", "clean", "build"]


@pytest.mark.parametrize("module", [kernel_exec, build_exec], ids=lambda module: module.BINARY.name)
def test_an_edit_the_build_keys_leave_out_leaves_the_binary_usable_where_nothing_builds(
    module, monkeypatch, tmp_path, run_crates
):
    """The build key and the tables' stamp leave a Rust source's whole-line comments out, so a pass over an edit to comments alone skips the build and compiles nothing. A caller that builds nothing, the kerning view, goes on running the binary, whose code is the sources'; a build compiles the edit. An edit to code, or a binary no build recorded, is refused."""
    run_crates(module)
    crate = module.MANIFEST.parent.relative_to(module.REPO_ROOT)
    source = tmp_path / crate / "src" / "walk.rs"
    source.parent.mkdir(parents=True)
    source.write_text("// A comment.\nfn walk() {}\n", encoding="utf-8")
    for name in ("MANIFEST", "BINARY", "LOCK_PATH"):
        monkeypatch.setattr(module, name, tmp_path / getattr(module, name).relative_to(module.REPO_ROOT))
    monkeypatch.setattr(module, "REPO_ROOT", tmp_path)

    def run(arguments, **_options):
        if arguments[:2] == ["cargo", "build"]:
            module.BINARY.parent.mkdir(parents=True, exist_ok=True)
            module.BINARY.write_text("the binary", encoding="utf-8")
        return subprocess.CompletedProcess(arguments, 0 if arguments[0] == "cargo" else 2, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    assert module.runs_other_code()
    module.cargo_build()
    assert not module.runs_other_code()
    record = crate_build.record_path(module.BINARY)
    for text, same in (
        ("// Another comment.\n    /// And one more.\nfn walk() {}\n", True),
        ("// A comment.\nfn walk() { step() }\n", False),
    ):
        key = fingerprint.code_file_digest(source)
        source.write_text(text, encoding="utf-8")
        assert (fingerprint.code_file_digest(source) == key) is same
        assert module.runs_other_code() is not same
        assert not crate_build.current(module.BINARY, record, module.sources_digest())
    source.write_text("// A comment.\nfn walk() {}\n", encoding="utf-8")
    assert not module.runs_other_code()
    if module is build_exec:
        with monkeypatch.context() as unread:
            unread.setattr(module, "code_digest", lambda: pytest.fail("the sources have not moved"))
            assert not module.runs_other_code()
    module.BINARY.write_text("another binary", encoding="utf-8")
    assert module.runs_other_code()


def test_the_code_of_a_source_is_what_the_build_keys_read_of_it():
    """`crate_build` imports nothing of the pipeline's, so it reads a source's code by itself; over every source of the crates it reads what `fingerprint.code_file_digest` does."""
    sources = [
        path
        for module in CRATE_MODULES
        for path in crate_build.source_paths(REPO_ROOT, module.SOURCE_FILES, module.SOURCE_TREES)
    ]
    assert any(path.suffix == ".rs" for path in sources)
    assert [
        path for path in sources if crate_build._code_digest(path) != fingerprint.code_file_digest(path)
    ] == []


@pytest.mark.parametrize("module", CRATE_MODULES, ids=lambda module: module.BINARY.name)
def test_a_target_that_cannot_be_written_fails_the_build_in_one_line(module, monkeypatch, tmp_path):
    """The folder's own message, as the build's error, which the callers print; no traceback of an `OSError` none of them expects."""
    target = tmp_path / "target"
    target.mkdir()
    monkeypatch.setattr(module, "LOCK_PATH", target / "relink.lock")
    target.chmod(0o500)
    try:
        with pytest.raises(RuntimeError, match="did not build: .*Permission denied.*relink.lock"):
            module.cargo_build()
    finally:
        target.chmod(0o700)


@crates_compiled
@pytest.mark.parametrize("module", CRATE_MODULES, ids=lambda module: module.BINARY.name)
def test_a_crates_digest_reads_every_file_its_binary_is_compiled_from(module):
    """Cargo lists beside each binary the files the compile read (`<binary>.d`), a build script's inputs among them. Every one in the checkout is a file the crate's digest reads; `uv.lock` is in the sweep binary's by the HarfBuzz pin it names."""
    module.ensure_built()
    listed = module.BINARY.with_suffix(".d").read_text(encoding="utf-8").split(": ", 1)[1]
    read = {Path(name.replace("\\ ", " ")).resolve() for name in re.split(r"(?<!\\)\s+", listed) if name}
    inputs = {path for path in read if path.is_relative_to(REPO_ROOT) and "target" not in path.parts}
    assert module.MANIFEST.parent / "src" / "main.rs" in inputs
    digested = set(crate_build.source_paths(REPO_ROOT, module.SOURCE_FILES, module.SOURCE_TREES))
    assert sorted(inputs - digested - {REPO_ROOT / "uv.lock"}) == []


def test_the_module_imports_only_the_standard_library():
    """The root conftest imports the sweep binary's module, and with it this one, in every session."""
    imported = re.findall(
        r"^(?:import|from) (\w+)", Path(crate_build.__file__).read_text(encoding="utf-8"), re.MULTILINE
    )
    assert imported and set(imported) <= sys.stdlib_module_names
