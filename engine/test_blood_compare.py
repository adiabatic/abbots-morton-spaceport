"""Tests for `make blood-compare` (`engine/tools/blood_compare.py`): what it reports of two builds, what each build is compiled from and where, what a run deletes, and what it says when there is nothing to compare. The compiler is a stand-in, so none of it needs `blood`."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.test_blood_build import LOCK_TEXT, MODULES, PIN, REPO_ROOT
from engine.test_blood_build import checkout as checkout
from engine.tools import blood_build, blood_compare, build_record

# The Blood version that the tests compare `PIN` with.
OLD = "0.0.6"


def test_the_comparison_names_real_differences_apart_from_the_folders_own_name(tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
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
        "only in two: more",
        "differs: a.otf",
        "differs only in the folder it names: below/report.json",
    ]


@pytest.fixture
def comparison(monkeypatch, tmp_path):
    """`make blood-compare` over builds a stand-in child leaves: `left` gives each version's files, and one it does not name fails after it wrote its answer. Yields `left` and the versions the children were started for."""
    home = tmp_path / "tmp" / "blood-compare"
    monkeypatch.setattr(blood_compare, "ROOT", tmp_path)
    monkeypatch.setattr(blood_compare, "HOME", home)
    monkeypatch.delenv("AMS_RUNES", raising=False)
    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    monkeypatch.setattr(blood_compare.blood_build, "find_compiler", lambda _root: "blood")
    monkeypatch.setattr(blood_compare, "_sources", lambda: "still")
    for name in ("_check_installed", "_make_checkout", "_have_packages"):
        monkeypatch.setattr(blood_compare, name, lambda *_arguments: None)
    left: dict[str, dict[str, bytes]] = {
        version: {"a.otf": b"one", "report.json": str(home / version).encode()} for version in (OLD, PIN)
    }
    ran: list[str] = []

    def child(command, *, cwd, env):
        directory, answer = map(Path, command[-2:])
        version = directory.name
        ran.append(version)
        answer.write_text(
            json.dumps({"seconds": 1.0, "peaks": {"tables": {"resident": 10**9}}, "blood": version})
        )
        for name, data in left.get(version, {}).items():
            (directory / name).write_bytes(data)
        return subprocess.CompletedProcess(command, 0 if version in left else 1)

    monkeypatch.setattr(blood_compare.subprocess, "run", child)
    return left, ran


def test_the_comparison_exits_0_when_the_builds_agree(comparison, capsys):
    """Each version builds once, the other one first, and the verdict names the two builds."""
    _left, ran = comparison
    assert blood_compare.main([OLD]) == 0
    assert ran == [OLD, PIN]
    out = capsys.readouterr().out
    assert "differs only in the folder it names: report.json" in out
    named = f"(today's packages under Blood {OLD}, and today's packages under Blood {PIN})"
    assert f"the two builds agree {named}: 2 files in both" in out
    assert "Both builds were compiled" not in out


def test_the_comparison_asks_for_what_to_compare_with(comparison, capsys):
    _left, ran = comparison
    with pytest.raises(SystemExit) as stopped:
        blood_compare.main([])
    assert stopped.value.code == 2
    assert "name a Blood version or a commit to compare with" in capsys.readouterr().err
    assert ran == []


def test_the_verdict_names_a_small_alphabet(comparison, monkeypatch, capsys):
    monkeypatch.setenv("AMS_RUNES", "qsTea, qsPea")
    assert blood_compare.main([OLD]) == 0
    assert f"under Blood {PIN}, over the runes qsPea,qsTea alone): 2 files" in capsys.readouterr().out


@pytest.mark.parametrize("change", ["content", "missing", "more"])
def test_the_comparison_exits_1_on_a_real_difference(change, comparison, capsys):
    left, _ran = comparison
    if change == "content":
        left[PIN]["a.otf"] = b"two"
    elif change == "missing":
        del left[PIN]["a.otf"]
    else:
        left[PIN]["b.otf"] = b"one"
    assert blood_compare.main([OLD]) == 1
    named = {
        "content": "differs: a.otf",
        "missing": f"only in {OLD}: a.otf",
        "more": f"only in {PIN}: b.otf",
    }
    assert named[change] in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("version", [OLD, PIN])
def test_the_comparison_exits_2_when_a_build_fails(version, comparison, capsys):
    left, _ran = comparison
    del left[version]
    assert blood_compare.main([OLD]) == 2
    assert f"the {version} build failed, so nothing was compared" in capsys.readouterr().err


def test_the_comparison_exits_2_when_the_sources_move(comparison, monkeypatch, capsys):
    digests = iter(("before", "after"))
    monkeypatch.setattr(blood_compare, "_sources", lambda: next(digests))
    assert blood_compare.main([OLD]) == 2
    assert "the sources changed while the builds ran" in capsys.readouterr().err


@pytest.fixture
def two_versions(checkout, monkeypatch) -> Path:
    """`checkout` as a git repository whose one commit pins `OLD`, with the pin moved to `PIN` in the work tree, and with a `blood` that holds both versions. A compile leaves a line with its version in the store beside it, writes a program that names it, and fails under `OLD` on a source that holds `new syntax`. The packages of a version are at hand unless a file `lacks` names it. The child of `blood_compare` runs here, in the checkout it is started in, with a stand-in for what follows the compiles: a font that holds the kernel's source and the glyph data."""
    lock = checkout / "engine" / "package.lock"
    (checkout / "glyph_data").mkdir()
    (checkout / "glyph_data" / "runes.yaml").write_text("runes\n")
    (checkout / ".gitignore").write_text(
        "*\n!*/\n!/engine/**\n!/glyph_data/**\n!/*.yaml\n.blood/\n/engine/blood-target/\n"
    )
    lock.write_text(LOCK_TEXT.replace(PIN, OLD))
    (checkout / "engine" / "stray").write_text("")
    for arguments in (
        ("init", "-q"),
        ("add", "engine/stray"),
        (*IDENTITY, "commit", "-q", "-m", "no packages"),
        ("tag", "without"),
        ("add", "-A"),
        (*IDENTITY, "commit", "-q", "-m", "the old version"),
    ):
        subprocess.run(["git", *arguments], cwd=checkout, check=True)
    lock.write_text(LOCK_TEXT)
    (checkout / "bin" / "blood").write_text(
        f"""#!/bin/sh
v=${{BLOOD_TOOLCHAIN:-0.0.9}}
echo "$v $*" >> "{checkout}/commands"
case "$v" in {OLD}|{PIN}|0.0.5) ;; *) echo "blood: toolchain $v is not installed" >&2; exit 2;; esac
if [ "$1" = --version ]; then echo "blood $v (#0)"; exit 0; fi
if [ "$1" = pkg ]; then
  [ -e "{checkout}/slow" ] && exec sleep 5
  if grep -q "$v" "{checkout}/lacks" 2>/dev/null; then echo "pkg: unavailable offline"; exit 1; fi
  [ "$2" = update ] && sed "s,tags/v[0-9.]*,tags/v$v," package.lock > .lock.new && mv .lock.new package.lock
  exit 0
fi
if [ "$v" = {OLD} ] && grep -q "new syntax" kernel-blood/main.blood; then echo "error: syntax"; exit 3; fi
mkdir -p .blood && echo "$v" >> .blood/store
printf '#!/bin/sh\\n# %s\\nexit 2\\n' "$v" > "$4"
chmod +x "$4"
""",
        encoding="utf-8",
    )
    monkeypatch.delenv(blood_build.TOOLCHAIN_ENV, raising=False)
    monkeypatch.delenv("AMS_RUNES", raising=False)
    monkeypatch.setattr(blood_compare, "ROOT", checkout)
    monkeypatch.setattr(blood_compare, "HOME", checkout / "tmp" / "blood-compare")
    monkeypatch.setattr(blood_compare.harfbuzz_source, "seed_source", lambda _root, _from_root: None)

    def built(directory: Path) -> dict:
        kernel = blood_compare.ROOT / "engine" / "kernel-blood" / "main.blood"
        runes = blood_compare.ROOT / "glyph_data" / "runes.yaml"
        (directory / "a.otf").write_bytes(kernel.read_bytes() + runes.read_bytes())
        return {"seconds": 1.0, "peaks": {}}

    monkeypatch.setattr(blood_compare, "build", built)
    run = subprocess.run

    def child(command, **options):
        if "--build" not in command:
            return run(command, **options)
        with monkeypatch.context() as inner:
            for name, value in options["env"].items():
                inner.setenv(name, value)
            inner.chdir(options["cwd"])
            inner.setattr(blood_compare, "ROOT", options["cwd"])
            inner.setattr(blood_build, "REPO_ROOT", options["cwd"])
            for name, module in MODULES.items():
                target = options["cwd"] / blood_build.TARGET
                inner.setattr(module, "REPO_ROOT", options["cwd"])
                inner.setattr(module, "BINARY", target / name)
                inner.setattr(module, "LOCK_PATH", target / f".{name}-relink.lock")
                inner.setattr(module, "_BUILT", False)
            status = blood_compare.main(command[command.index("--build") :])
        return subprocess.CompletedProcess(command, status)

    monkeypatch.setattr(subprocess, "run", child)
    return checkout


IDENTITY = ("-c", "user.name=test", "-c", "user.email=test@localhost", "-c", "commit.gpgsign=false")


def head(root: Path) -> str:
    """The short id of the commit `root` is at."""
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def commit_all(root: Path) -> str:
    """Commit `root`'s work tree and return the commit's short id."""
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", *IDENTITY, "commit", "-q", "-m", "more"], cwd=root, check=True)
    return head(root)


def commands(root: Path, verb: str) -> list[str]:
    """The commands `two_versions`' compiler was given that begin with `verb`, each after the version it ran as."""
    log = root / "commands"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return [line for line in lines if line.split()[1] == verb]


def test_two_blood_versions_share_no_program_and_no_store(two_versions, capsys):
    """The other version compiles the same sources in a checkout of its own, and leaves this one's programs, records, store and lock as an ordinary build left them."""
    for module in MODULES.values():
        module.build_binary()
    engine = two_versions / "engine"
    before = {path: path.read_bytes() for path in engine.rglob("*") if path.is_file()}
    assert blood_compare.main([OLD]) == 0
    out = capsys.readouterr().out
    named = f"(today's packages under Blood {OLD}, and today's packages under Blood {PIN})"
    assert f"the two builds agree {named}: 1 files in both" in out
    assert "Both builds were compiled" not in out
    assert {path: path.read_bytes() for path in engine.rglob("*") if path.is_file()} == before
    other = blood_compare.HOME / f"checkout-{OLD}"
    assert blood_build.pinned_version(other) == OLD
    for root, version in ((two_versions, PIN), (other, OLD)):
        assert set((root / "engine" / ".blood" / "store").read_text().split()) == {version}
        for name in MODULES:
            assert f"# {version}\n" in (root / blood_build.TARGET / name).read_text()


@pytest.mark.parametrize("name", MODULES)
def test_a_program_of_the_other_version_is_current_for_no_build_here(name, two_versions):
    """Even in the place of this checkout's own program, record and all, the other version's is compiled again, since the digest of a program's sources covers the lock."""
    assert blood_compare.main([OLD]) == 0
    module = MODULES[name]
    other = blood_compare.HOME / f"checkout-{OLD}" / blood_build.TARGET / name
    for path in (other, build_record.record_path(other)):
        path.copy(module.BINARY.with_name(path.name))
    record = build_record.record_path(module.BINARY)
    assert not build_record.current(module.BINARY, record, module.sources_digest())
    module.build_binary()
    assert f"# {PIN}\n" in module.BINARY.read_text()


def test_a_run_deletes_what_the_run_before_made_and_nothing_else(two_versions):
    """What stays is the last run's two builds, with its checkout, made anew, and whatever the tool did not make."""
    home = blood_compare.HOME
    for name in ("notes", "0.0.3"):
        (home / name).mkdir(parents=True)
    (home / "notes.json").write_text("{}")
    mine = {"notes", "notes.json", "0.0.3", "made.txt"}
    assert blood_compare.main(["0.0.5"]) == 0
    assert {path.name for path in home.iterdir()} == mine | {
        *("0.0.5", "0.0.5.json", PIN, f"{PIN}.json", "checkout-0.0.5")
    }
    for _run in range(2):
        assert blood_compare.main([OLD]) == 0
        assert {path.name for path in home.iterdir()} == mine | {
            *(OLD, f"{OLD}.json", PIN, f"{PIN}.json", f"checkout-{OLD}")
        }
        assert not (home / f"checkout-{OLD}" / "engine" / "left").exists()
        (home / f"checkout-{OLD}" / "engine" / "left").write_text("")


def test_a_commit_with_todays_packages_is_refused(two_versions, capsys):
    """After the commit that moves the lock, `HEAD` has today's packages and lock, so both builds would run one compiler over the same sources. The refusal leaves the last run's builds."""
    assert blood_compare.main(["HEAD"]) == 0
    before = sorted(path.name for path in blood_compare.HOME.iterdir())
    compiled = commands(two_versions, "build")
    commit = commit_all(two_versions)
    (two_versions / "glyph_data" / "runes.yaml").write_text("edited runes\n")
    capsys.readouterr()
    assert blood_compare.main(["HEAD"]) == 2
    said = capsys.readouterr().err
    assert said.startswith(f"blood-compare: commit {commit} has today's Blood packages and lock, so there is")
    assert "name the commit before the one that moved engine/package.lock" in said
    assert said.count("\n") == 1
    assert commands(two_versions, "build") == compiled
    assert sorted(path.name for path in blood_compare.HOME.iterdir()) == before


@pytest.mark.parametrize("change", ["edited", "added"])
def test_a_change_to_the_packages_alone_is_compared_as_one_compilers(change, two_versions, capsys):
    """The packages of a commit that pins today's version are compared with today's, and the verdict says that this tests no other compiler."""
    commit = commit_all(two_versions)
    kernel = two_versions / "engine" / "kernel-blood"
    (kernel / ("main.blood" if change == "edited" else "more.blood")).write_text("new syntax\n")
    assert blood_compare.main(["HEAD"]) == (1 if change == "edited" else 0)
    verdict = capsys.readouterr().out.splitlines()[-3]
    assert (
        f"(commit {commit}'s packages under Blood {PIN}, and today's packages under Blood {PIN})" in verdict
    )
    assert verdict.endswith(
        f"Both builds were compiled with Blood {PIN}, so this says nothing about a move to another version"
    )


def test_a_build_by_another_compiler_than_the_one_meant_fails(two_versions, monkeypatch, capsys):
    """Each child says which version compiled its programs."""
    monkeypatch.setattr(blood_compare, "_compiler", lambda: PIN)
    assert blood_compare.main([OLD]) == 2
    said = capsys.readouterr().err
    assert f"nothing was compared: its programs were compiled with Blood {PIN}, not {OLD}" in said


@pytest.mark.parametrize("failure", ["full", "slow"])
def test_a_checkout_that_cannot_be_made_is_one_line(failure, two_versions, monkeypatch, capsys):
    if failure == "full":

        def copy(_path, _target):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(Path, "copy", copy)
        said = f"the checkout tmp/blood-compare/checkout-{OLD} could not be made: [Errno 28] No space left"
    else:
        (two_versions / "slow").touch()
        monkeypatch.setattr(blood_build, "FETCH_TIMEOUT", 0.5)
        said = "`blood pkg update --offline` gave no answer within 0.5 seconds"
    assert blood_compare.main([OLD]) == 2
    error = capsys.readouterr().err
    assert said in error
    assert error.count("\n") == 1


def test_packages_the_other_version_does_not_compile_are_taken_from_a_commit(two_versions, capsys):
    """The commit gives the packages and the version its lock pins, and today's glyph data stay. Its packages' own changes show as a difference."""
    kernel = two_versions / "engine" / "kernel-blood" / "main.blood"
    before = kernel.read_text()
    kernel.write_text("new syntax\n")
    (two_versions / "glyph_data" / "runes.yaml").write_text("edited runes\n")
    assert blood_compare.main([OLD]) == 2
    said = capsys.readouterr().err
    assert f"the {OLD} build failed, so nothing was compared: today's packages do not compile" in said
    assert "Name a commit whose packages do" in said
    assert blood_compare.main(["HEAD"]) == 1
    out = capsys.readouterr().out
    assert "differs: a.otf" in out.splitlines()
    commit = head(two_versions)
    assert f"(commit {commit}'s packages under Blood {OLD}, and today's packages under Blood {PIN})" in out
    assert (blood_compare.HOME / commit / "a.otf").read_text() == f"{before}edited runes\n"
    assert (blood_compare.HOME / PIN / "a.otf").read_text() == "new syntax\nedited runes\n"
    kernel.write_text(before)
    assert blood_compare.main(["HEAD"]) == 0


@pytest.mark.parametrize(
    ("against", "said"),
    [
        ("0.0.4", "bin/blood toolchain install 0.0.4`"),
        (PIN, f"engine/package.lock pins Blood {PIN} itself"),
        (
            "without",
            "does not hold the Blood packages: it has no engine/workspace.blood, engine/package.lock",
        ),
        ("nothing", "nothing names no Blood version and no commit"),
        ("0.0.5", "env BLOOD_TOOLCHAIN=0.0.5"),
    ],
)
def test_what_the_other_version_lacks_is_one_line_and_downloads_nothing(against, said, two_versions, capsys):
    (two_versions / "lacks").write_text("0.0.5\n")
    assert blood_compare.main([against]) == 2
    error = capsys.readouterr().err
    assert said in error
    assert error.count("\n") == 1
    assert commands(two_versions, "build") == []
    assert all(line.endswith(" --offline") for line in commands(two_versions, "pkg"))


def test_a_build_that_would_run_another_checkouts_code_stops(tmp_path):
    """A `PYTHONPATH` that names this checkout, under a setting that keeps the current directory out of the search, would otherwise have both builds run one checkout's programs, and agree."""
    ran = subprocess.run(
        [sys.executable, "-P", "-m", "engine.tools.blood_compare", "--build", "out", "answer.json"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 1
    assert (
        ran.stderr.strip() == f"blood-compare: a build in {tmp_path.resolve()} runs the code of {REPO_ROOT}"
    )
    assert not any(tmp_path.iterdir())
