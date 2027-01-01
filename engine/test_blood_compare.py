"""Tests for `make blood-compare` (`engine/tools/blood_compare.py`): what it reports of two builds, what each build is compiled from and where, what a run deletes, and what it says when there is nothing to compare; and, with `--runs`, what the two sides' runs leave over the same laid inputs, a font named by the tables that differ, and the commits whose runs cannot differ. The compiler and the script that runs it are stand-ins, so none of it needs `blood`; engine/test_bootstrap.py holds the script itself."""

import json
import os
import shutil
import stat
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from engine.fixtures import program_runs
from engine.pipeline import spec_load
from engine.tools import ams_program, blood_compare, closure_record

REPO_ROOT = Path(__file__).resolve().parents[1]
# The Blood version that today's lock pins, and the one that the tests compare it with.
PIN = "0.0.7"
OLD = "0.0.6"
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
# A stand-in for `engine/bootstrap.sh`: it compiles with the version the lock names, unless the program there was made from the sources and it is given nothing else to run, and leaves the version in the store beside it. A version of `OLD` compiles no source that holds `new syntax`. `ROOT` is the checkout it stands in for, whose `program` file is what a program does.
SCRIPT = """#!/bin/sh
cd "$(dirname "$0")"
v=$(sed -n 's|.*tags/v\\([0-9.]*\\)".*|\\1|p' package.lock)
sum() { cat *-blood/main.blood package.lock | cksum; }
if [ $# = 0 ] && [ "$(cat blood-target/built 2>/dev/null)" = "$(sum)" ]; then exit 0; fi
echo "$v build $*" >>"ROOT/commands"
if [ "$v" = OLD ] && grep -q "new syntax" kernel-blood/main.blood; then echo "error: syntax"; exit 1; fi
mkdir -p .blood blood-target && touch blood-target/.bootstrap.lock
echo "$v" >>.blood/store
{ echo "#!/bin/sh"; echo "# $v"; cat "ROOT/program"; } >blood-target/ams
chmod +x blood-target/ams
sum >blood-target/built
"""
PROGRAM = """home=$(dirname "$0")/..
if [ "$1" = record ]; then
    [ "$(cat "$home/blood-target/built")" = "$(cd "$home" && cat *-blood/main.blood package.lock | cksum)" ]
    exit
fi
"""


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
    monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
    monkeypatch.setattr(blood_compare, "_sources", lambda: "still")
    for name in ("_check_installed", "_make_checkout", "_have_packages", "_compile"):
        monkeypatch.setattr(blood_compare, name, lambda *_arguments: None)
    left: dict[str, dict[str, bytes]] = {
        version: {"a.otf": b"one", "report.json": str(home / version).encode()} for version in (OLD, PIN)
    }
    ran: list[str] = []

    def child(command, *, cwd, env):
        directory, answer = map(Path, command[-2:])
        version = directory.name
        ran.append(version)
        answer.write_text(json.dumps({"seconds": 1.0, "peaks": {"resident": 10**9, "footprint": None}}))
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
    assert f"{PIN}: 1 s, the table build's largest process 1.00 GB resident\n" in out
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


@pytest.mark.parametrize("red", [None, {"stage": "defects", "message": "1 defect-gate error(s)"}])
def test_a_side_s_build_is_of_the_runes_on_disk_as_candidates_and_stops_the_comparison_when_red(
    monkeypatch, tmp_path, red
):
    """A build of candidates is stamped the same whatever program made it, so the two sides' files can agree byte for byte."""
    peaks = {"resident": 10**9, "footprint": None}
    asked: list[str] = []

    def answer(arguments):
        asked.extend(arguments)
        return {"red": red, "peaks": peaks}

    def run(arguments):
        asked.extend(arguments)
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.delenv("AMS_RUNES", raising=False)
    monkeypatch.setattr(ams_program, "answer", answer)
    monkeypatch.setattr(ams_program, "run", run)
    if red is not None:
        with pytest.raises(SystemExit, match="1 defect-gate error"):
            blood_compare.build(tmp_path)
        assert "fonts" not in asked
        return
    assert blood_compare.build(tmp_path)["peaks"] == peaks
    assert asked[0] == "build" and f"--rune-files={spec_load.DEFAULT_RUNES_DIR}" in asked
    assert f"--directory={tmp_path}" in asked and "--only=mono,junior" in asked[asked.index("fonts") :]


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
    """A checkout with the packages, a lock that pins `PIN` and the stand-in for the script, in which this process's `ams_program` works."""
    engine = tmp_path / "engine"
    for package in closure_record.PACKAGES:
        (engine / package).mkdir(parents=True)
        (engine / package / "main.blood").write_text(f"{package}\n", encoding="utf-8")
    (engine / "workspace.blood").write_text("Workspace {}\n", encoding="utf-8")
    (engine / "package.lock").write_text(LOCK_TEXT, encoding="utf-8")
    script = engine / "bootstrap.sh"
    script.write_text(SCRIPT.replace("ROOT", str(tmp_path)).replace("OLD", OLD), encoding="utf-8")
    script.chmod(0o755)
    (tmp_path / "program").write_text(f"{PROGRAM}exit 2\n", encoding="utf-8")
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    monkeypatch.setattr(ams_program, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ams_program, "BINARY", tmp_path / ams_program.TARGET / "ams")
    monkeypatch.setattr(ams_program, "_BUILT", False)
    return tmp_path


@pytest.fixture
def two_versions(checkout, monkeypatch) -> Path:
    """`checkout` as a git repository whose one commit pins `OLD`, with the pin moved to `PIN` in the work tree, and with a `blood` that holds both versions. The packages of a version are at hand unless a file `lacks` names it. The child of `blood_compare` runs here, in the checkout it is started in, with a stand-in for what follows the compiles: a font that holds the kernel's source and the glyph data."""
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
        (*IDENTITY, "commit", "-q", "-m", "a program that makes no build of a checkout"),
        ("tag", "requests"),
    ):
        subprocess.run(["git", *arguments], cwd=checkout, check=True)
    (checkout / "engine" / "build-blood" / "build_command.blood").write_text('ams build "--answer"\n')
    commit_all(checkout)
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
""",
        encoding="utf-8",
    )
    (checkout / "bin" / "blood").chmod(0o755)
    monkeypatch.delenv("BLOOD_TOOLCHAIN", raising=False)
    monkeypatch.delenv("AMS_RUNES", raising=False)
    monkeypatch.setattr(blood_compare, "ROOT", checkout)
    monkeypatch.setattr(blood_compare, "HOME", checkout / "tmp" / "blood-compare")

    def built(directory: Path) -> dict:
        kernel = blood_compare.ROOT / "engine" / "kernel-blood" / "main.blood"
        runes = blood_compare.ROOT / "glyph_data" / "runes.yaml"
        (directory / "a.otf").write_bytes(kernel.read_bytes() + runes.read_bytes())
        return {"seconds": 1.0, "peaks": None}

    monkeypatch.setattr(blood_compare, "build", built)
    run = subprocess.run

    def child(command, **options):
        flag = next((flag for flag in ("--build", "--run-inputs") if flag in command), None)
        if flag is None:
            return run(command, **options)
        with monkeypatch.context() as inner:
            for name, value in options["env"].items():
                inner.setenv(name, value)
            inner.chdir(options["cwd"])
            inner.setattr(blood_compare, "ROOT", options["cwd"])
            inner.setattr(ams_program, "REPO_ROOT", options["cwd"])
            inner.setattr(ams_program, "BINARY", options["cwd"] / ams_program.TARGET / "ams")
            inner.setattr(ams_program, "_BUILT", False)
            inner.setattr(ams_program, "build_binary", lambda: pytest.fail("a side's child compiled"))
            status = blood_compare.main(command[command.index(flag) :])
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
    """The commands `two_versions`' compiler and script were given that begin with `verb`, each after the version it ran as."""
    log = root / "commands"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return [line for line in lines if line.split()[1] == verb]


def test_two_blood_versions_share_no_program_and_no_store(two_versions, capsys):
    """The other version compiles the same sources in a checkout of its own, and leaves this one's program, record, store and lock as an ordinary build left them."""
    ams_program.build_binary()
    engine = two_versions / "engine"
    before = {path: path.read_bytes() for path in engine.rglob("*") if path.is_file()}
    assert blood_compare.main([OLD]) == 0
    out = capsys.readouterr().out
    named = f"(today's packages under Blood {OLD}, and today's packages under Blood {PIN})"
    assert f"the two builds agree {named}: 1 files in both" in out
    assert "Both builds were compiled" not in out
    assert {path: path.read_bytes() for path in engine.rglob("*") if path.is_file()} == before
    other = blood_compare.HOME / f"checkout-{OLD}-today"
    assert ams_program.pinned_blood((other / ams_program.PACKAGE_LOCK).read_text()) == OLD
    for root, version in ((two_versions, PIN), (other, OLD)):
        assert set((root / "engine" / ".blood" / "store").read_text().split()) == {version}
        assert f"# {version}\n" in (root / ams_program.TARGET / "ams").read_text()


def test_a_run_deletes_what_the_run_before_made_and_nothing_else(two_versions):
    """What stays is the last run's two builds, with its checkout and the one used before it, and whatever the tool did not make. A file or link left in a kept checkout that no source gives is gone after the next run, unless it is what the compiles there keep, and so is a folder it leaves empty. A symbolic link, a hard link or a folder that stands where a source goes, even a folder that holds a `.blood` folder, is replaced by a copy of the source."""
    home = blood_compare.HOME
    for name in ("notes", "0.0.3"):
        (home / name).mkdir(parents=True)
    (home / "notes.json").write_text("{}")
    mine = {"notes", "notes.json", "0.0.3", "made.txt"}
    assert blood_compare.main(["0.0.5"]) == 0
    assert {path.name for path in home.iterdir()} == mine | {
        *("0.0.5", "0.0.5.json", PIN, f"{PIN}.json", "checkout-0.0.5-today")
    }
    other = home / f"checkout-{OLD}-today"
    engine = other / "engine"
    planted = [
        engine / "left",
        engine / "empty",
        engine / "kernel-blood" / "__pycache__",
        engine / "kernel-blood" / "linked.blood",
    ]
    kept = [other / folder / "left" for folder in ams_program.MADE]
    kernel = engine / "kernel-blood" / "main.blood"
    spec = engine / "spec-blood" / "main.blood"
    build = engine / "build-blood" / "main.blood"
    outside = two_versions / "outside.blood"
    for run in range(2):
        assert blood_compare.main([OLD]) == 0
        assert {path.name for path in home.iterdir()} == mine | {
            *(OLD, f"{OLD}.json", PIN, f"{PIN}.json", f"checkout-{OLD}-today", "checkout-0.0.5-today")
        }
        assert [path for path in planted if path.exists() or path.is_symlink()] == []
        assert [path.exists() for path in kept] == [run == 1] * len(kept)
        assert not kernel.is_symlink()
        assert [kernel.stat().st_nlink, build.stat().st_nlink, spec.is_file()] == [1, 1, True]
        assert [
            kernel.read_text(),
            build.read_text(),
            spec.read_text(),
        ] == [
            "kernel-blood\n",
            "build-blood\n",
            "spec-blood\n",
        ]
        spec.unlink()
        (spec / "below").mkdir(parents=True)
        (spec / "below" / "file").write_text("")
        (spec / ".blood").mkdir()
        (spec / ".blood" / "store").write_text("")
        outside.write_text("build-blood\n")
        build.unlink()
        build.hardlink_to(outside)
        (engine / "left").write_text("")
        (engine / "empty" / "below").mkdir(parents=True)
        (engine / "kernel-blood" / "__pycache__").mkdir()
        (engine / "kernel-blood" / "__pycache__" / "main.pyc").write_text("")
        (engine / "kernel-blood" / "linked.blood").symlink_to("main.blood")
        kernel.unlink()
        kernel.symlink_to("../build-blood/main.blood")
        for path in kept:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("")


@pytest.mark.parametrize(
    "link, text",
    [
        ("symbolic, in the checkout", None),
        ("symbolic, outside it", "mine\n"),
        ("hard", "mine\n"),
        ("hard, to the same bytes", "kernel-blood\n"),
    ],
)
def test_a_link_in_a_kept_checkout_takes_no_package_file_of_the_commit(link, text, two_versions):
    """A symbolic or hard link that stands where the commit's archive puts a file is deleted before the archive is extracted, even one to a file with the same bytes, so the file is written in a place of its own, and nothing is written where the link pointed."""
    commit = head(two_versions)
    checkout = blood_compare.HOME / blood_compare._checkout_name(OLD, commit)
    assert blood_compare.main([commit]) == 0
    outside = two_versions / "outside.blood"
    kernel = checkout / "engine" / "kernel-blood" / "main.blood"
    mode = stat.S_IMODE(kernel.stat().st_mode)
    kernel.unlink()
    if text is None:
        kernel.symlink_to("../build-blood/main.blood")
    else:
        outside.write_text(text)
        # The extracted file's permission bits, so that a hard link to the same bytes differs from it by its link count alone.
        outside.chmod(mode)
        kernel.symlink_to(outside) if link.startswith("symbolic") else kernel.hardlink_to(outside)
    assert blood_compare.main([commit]) == 0
    assert not kernel.is_symlink()
    assert kernel.stat().st_nlink == 1
    assert [kernel.read_text(), (checkout / "engine" / "build-blood" / "main.blood").read_text()] == [
        "kernel-blood\n",
        "build-blood\n",
    ]
    if text is not None:
        assert outside.read_text() == text


def test_a_repeat_compiles_nothing_on_the_other_side_until_a_source_changes(two_versions):
    """The kept checkout's program is current for its sources, so a second run with no edit between starts no compile there and leaves each file whose source is unchanged unwritten, apart from the lock, which a version's checkout takes from this one and makes again for its version, and an edit of a package in the work tree reaches it on the next, even one that keeps the file's size and modification time, and so does a change of a file's permission bits alone."""
    checkout = blood_compare.HOME / f"checkout-{OLD}-today"
    store = checkout / "engine" / ".blood" / "store"
    copied = checkout / "engine" / "kernel-blood" / "main.blood"
    assert blood_compare.main([OLD]) == 0
    compiled = store.read_text().splitlines()
    assert compiled
    before = [((checkout / "engine").stat().st_ino,), (copied.stat().st_ino, copied.stat().st_ctime_ns)]
    assert blood_compare.main([OLD]) == 0
    assert store.read_text().splitlines() == compiled
    assert [
        ((checkout / "engine").stat().st_ino,),
        (copied.stat().st_ino, copied.stat().st_ctime_ns),
    ] == before
    kernel = two_versions / "engine" / "kernel-blood" / "main.blood"
    times = kernel.stat()
    kernel.write_text("KERNEL-BLOOD\n")
    os.utime(kernel, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert blood_compare.main([OLD]) == 0
    assert len(store.read_text().splitlines()) > len(compiled)
    assert (blood_compare.HOME / OLD / "a.otf").read_text().startswith("KERNEL-BLOOD\n")
    builder = two_versions / "engine" / "build-blood" / "main.blood"
    builder.chmod(0o755)
    assert blood_compare.main([OLD]) == 0
    assert stat.S_IMODE((checkout / "engine" / "build-blood" / "main.blood").stat().st_mode) == 0o755


def test_each_commit_s_packages_have_a_checkout_of_their_own(two_versions):
    """Two commits whose packages differ under one version are compared in two checkouts, each with its commit's packages and its own store, and a commit compared again reuses its checkout, writes none of its package files again and compiles nothing there."""
    lock = two_versions / "engine" / "package.lock"
    spec = two_versions / "engine" / "spec-blood" / "main.blood"
    first = head(two_versions)
    lock.write_text(LOCK_TEXT.replace(PIN, OLD))
    spec.write_text("spec-blood, with a comment\n")
    second = commit_all(two_versions)
    lock.write_text(LOCK_TEXT)
    checkouts = [blood_compare.HOME / blood_compare._checkout_name(OLD, commit) for commit in (first, second)]
    assert checkouts[0] != checkouts[1]
    for commit in (first, second):
        assert blood_compare.main([commit]) == 0
    packaged = [checkout / "engine" / "spec-blood" / "main.blood" for checkout in checkouts]
    assert [path.read_text() for path in packaged] == ["spec-blood\n", "spec-blood, with a comment\n"]
    store = checkouts[0] / "engine" / ".blood" / "store"
    compiled = store.read_text()
    assert compiled
    written = packaged[0].stat().st_ctime_ns
    assert blood_compare.main([first]) == 0
    assert store.read_text() == compiled
    assert packaged[0].stat().st_ctime_ns == written


def test_a_run_keeps_its_checkout_and_the_one_used_last_if_used_lately(two_versions):
    """With `KEPT_CHECKOUTS` at two, a run keeps its own checkout and the one a run used last before it, if a run used that within `KEPT_DAYS` days, and a run that uses a checkout marks it used. A checkout the run before did not list is made anew, and a line of `MADE` that is empty, names a path outside `HOME` or names a link there deletes nothing but the link."""
    home = blood_compare.HOME
    unlisted = home / "checkout-0.0.5-today" / ams_program.TARGET / "mine"
    unlisted.parent.mkdir(parents=True)
    unlisted.write_text("")
    assert blood_compare.main(["0.0.5"]) == 0
    assert not unlisted.exists()
    assert blood_compare.main([OLD]) == 0
    stale = time.time() - (blood_compare.KEPT_DAYS + 1) * 86400
    os.utime(home / "checkout-0.0.5-today", (stale, stale))
    assert blood_compare.main(["0.0.5"]) == 0
    assert blood_compare.main([OLD]) == 0
    assert blood_compare.main([OLD]) == 0
    held = sorted(path.name for path in home.iterdir() if path.name.startswith("checkout-"))
    assert held == ["checkout-0.0.5-today", f"checkout-{OLD}-today"]
    assert blood_compare.main(["HEAD"]) == 0
    held = sorted(path.name for path in home.iterdir() if path.name.startswith("checkout-"))
    assert len(held) == 2
    assert f"checkout-{OLD}-today" in held
    commit = next(name for name in held if not name.endswith("-today"))
    assert (home / "made.txt").read_text().splitlines()[-2:] == [commit, f"checkout-{OLD}-today"]
    os.utime(home / commit, (stale, stale))
    precious = two_versions / "precious"
    precious.mkdir()
    (precious / "file").write_text("")
    (home / "checkout-linked").symlink_to(precious)
    (home / "notes").write_text("")
    with (home / "made.txt").open("a") as listed:
        listed.write("\n../../precious\ncheckout-linked\n")
    assert blood_compare.main([OLD]) == 0
    assert sorted(path.name for path in home.iterdir() if path.name.startswith("checkout-")) == [
        f"checkout-{OLD}-today"
    ]
    assert (precious / "file").exists()
    assert (home / "notes").exists()


def test_a_run_cut_off_while_it_deletes_a_checkout_leaves_none_a_later_run_keeps(two_versions, monkeypatch):
    """A run that stops while it deletes a checkout it does not keep leaves what is left of it in `GONE`, which the next run deletes, and the next run that names that checkout makes it anew."""
    home = blood_compare.HOME
    assert blood_compare.main(["0.0.5"]) == 0
    assert blood_compare.main([OLD]) == 0
    evicted = home / "checkout-0.0.5-today"
    left = evicted / ams_program.TARGET / "left"
    left.write_text("")
    stale = time.time() - (blood_compare.KEPT_DAYS + 1) * 86400
    os.utime(evicted, (stale, stale))
    rmtree = shutil.rmtree

    def cut(_path, *_arguments, **_options):
        monkeypatch.setattr(shutil, "rmtree", rmtree)
        raise KeyboardInterrupt

    monkeypatch.setattr(shutil, "rmtree", cut)
    with pytest.raises(KeyboardInterrupt):
        blood_compare.main([OLD])
    assert not evicted.exists()
    assert (home / blood_compare.GONE / evicted.name / ams_program.TARGET / "left").exists()
    assert blood_compare.main(["0.0.5"]) == 0
    assert not left.exists()
    assert not (home / blood_compare.GONE).exists()


def test_a_commit_whose_program_builds_no_checkout_is_refused_before_anything_is_compiled(
    two_versions, capsys
):
    assert blood_compare.main(["requests"]) == 2
    said = capsys.readouterr().err
    assert (
        "has no `ams build --answer` to make a build with" in said
        and "--runs" in said
        and said.count("\n") == 1
    )
    assert commands(two_versions, "build") == []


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


def test_a_version_whose_lock_is_not_made_again_is_refused(two_versions, capsys):
    """The script would compile both sides with the version the lock names, and the two would agree."""
    blood = two_versions / "bin" / "blood"
    blood.write_text(blood.read_text().replace('[ "$2" = update ]', "false"))
    assert blood_compare.main([OLD]) == 2
    said = capsys.readouterr().err
    assert f"pins Blood {PIN} after `blood pkg update`, not {OLD}" in said


def test_a_commit_without_the_script_is_compiled_by_todays(two_versions):
    """Its program keeps no record of its sources, so today's script only runs `blood build` over it; a commit with a script of its own is compiled by that one."""
    script = two_versions / "engine" / "bootstrap.sh"
    today = script.read_text()
    script.unlink()
    without = commit_all(two_versions)
    script.write_text(today.replace("#!/bin/sh\n", "#!/bin/sh\n# Another.\n"))
    script.chmod(0o755)
    other = commit_all(two_versions)
    script.write_text(today)
    (two_versions / "engine" / "kernel-blood" / "main.blood").write_text("today's\n")
    for commit, held, given in (
        (without, today, "blood build ams.main -o blood-target/ams"),
        (other, None, ""),
    ):
        assert blood_compare.main([commit]) == 1
        checkout = blood_compare.HOME / blood_compare._checkout_name(PIN, commit)
        assert "# Another." in (text := (checkout / "engine" / "bootstrap.sh").read_text()) or text == held
        assert commands(two_versions, "build")[-1] == f"{PIN} build {given}"


@pytest.mark.parametrize("failure", ["full", "slow"])
def test_a_checkout_that_cannot_be_made_is_one_line(failure, two_versions, monkeypatch, capsys):
    if failure == "full":

        def copy(_path, _target, **_options):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(Path, "copy", copy)
        said = (
            f"the checkout tmp/blood-compare/checkout-{OLD}-today could not be made: [Errno 28] No space left"
        )
    else:
        (two_versions / "slow").touch()
        monkeypatch.setattr(blood_compare, "BLOOD_TIMEOUT", 0.5)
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
    assert f"today's packages under Blood {OLD} do not compile" in said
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
    """A `PYTHONPATH` that names this checkout, under a setting that keeps the current directory out of the search, would otherwise have both builds run one checkout's program, and agree."""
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


def font(tables: dict[str, bytes]) -> bytes:
    """A font of `tables`, in that order, with a table directory and nothing else."""
    start = 12 + 16 * len(tables)
    directory, data = b"", b""
    for tag, table in tables.items():
        directory += (
            tag.encode() + bytes(4) + (start + len(data)).to_bytes(4, "big") + len(table).to_bytes(4, "big")
        )
        data += table
    return b"OTTO" + len(tables).to_bytes(2, "big") + bytes(6) + directory + data


def test_a_font_that_differs_is_named_by_its_tables_that_differ():
    one = font({"head": b"h", "name": b"Senior", "CFF ": b"c"})
    assert blood_compare.font_tables(one) == {"head": b"h", "name": b"Senior", "CFF ": b"c"}
    assert (
        blood_compare.font_detail(one, font({"head": b"h", "name": b"Senioq", "CFF ": b"c"}))
        == ", in its table 'name'"
    )
    assert (
        blood_compare.font_detail(one, font({"head": b"i", "name": b"Senior"}))
        == ", in its tables 'head', 'CFF '"
    )
    assert (
        blood_compare.font_detail(one, font({"CFF ": b"c", "head": b"h", "name": b"Senior"}))
        == ", in its table directory alone"
    )
    assert blood_compare.font_detail(one, b"not a font") == ""
    assert blood_compare.font_tables(one[:40]) is None


def stand_in_runs(scratch: Path) -> list[program_runs.ProgramRun]:
    """Runs of the stand-in program of `runs`: a case of two runs, the second going on in the first one's folder, and one whose second run reads an edit of what its first wrote, beside a file of a session build."""
    (scratch / "mini").mkdir()
    (scratch / "mini" / "built.otf").write_bytes(b"built")

    def run(name, *, goes_on=False, files=None, made=None, program="build"):
        return program_runs.ProgramRun(
            name=name,
            program=program,
            arguments=("@AT@/in.txt",),
            input="",
            goes_on=goes_on,
            files=files or {},
            made=made or {},
            expect={},
        )

    return [
        run("c/first", files={"in.txt": b"in @AT@\n"}),
        run("c/second", goes_on=True, files={"in.txt": b"more\n"}, program="sweep"),
        run("d/gold", files={"in.txt": b""}),
        run(
            "d/edited",
            files={"in.txt": b""},
            made={"base.txt": "edit:test-upper:compile:gold/wrote.txt", "f.otf": "mini:built.otf"},
        ),
    ]


@pytest.fixture
def runs(two_versions, monkeypatch) -> Path:
    """`two_versions`, whose `--runs` lays `stand_in_runs`, and names a source that does not exist. Each side's program, once compiled, prints its checkout's kernel source, the file its last argument names, its folder, and a `base.txt` and an `f.otf` beside it, and writes the kernel source to `wrote.txt`."""
    source = types.ModuleType("stand_in_runs")
    setattr(source, "program_runs", stand_in_runs)
    monkeypatch.setitem(sys.modules, "stand_in_runs", source)
    monkeypatch.setattr(blood_compare, "RUN_SOURCES", ("stand_in_runs", "engine.fixtures.no_such_runs"))
    monkeypatch.setitem(program_runs.EDITS, "test-upper", bytes.upper)
    (two_versions / "program").write_text(
        f'{PROGRAM}kernel=$home/kernel-blood/main.blood\nfor last; do :; done\ncat "$kernel"\ncat "$last"\necho "$PWD"\ncat base.txt f.otf 2>/dev/null\ncat "$kernel" > wrote.txt\necho told >&2\n',
        encoding="utf-8",
    )
    return two_versions


def test_a_side_s_child_knows_every_edit_that_a_case_folder_names():
    """A side's child resolves `edit:` inputs in a process of its own, which imports only what `blood_compare` does, so this asks a new process. This one has the edits from other test modules."""
    program = """
import json
from pathlib import Path
from engine.fixtures import program_runs
from engine.tools import blood_compare
blood_compare._sources_of_runs()
blood_compare._made_by(Path("unread"))
made = [made for home in program_runs.LAID_HERE for case in sorted(home.glob("*/runs.json"))
        for run in program_runs.read_case(case.parent) for made in run.made.values()]
named = {made.split(":")[1] for made in made if made.startswith("edit:")}
print(json.dumps([sorted(named), sorted(named - program_runs.EDITS.keys())]))
"""
    ran = subprocess.run(
        [sys.executable, "-c", program], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    named, unknown = json.loads(ran.stdout)
    assert "departure-flags" in named
    assert unknown == []


def test_the_runs_of_a_change_that_changes_no_output_agree(runs, capsys):
    """An edit of a source that the program's output does not show is compared, and both sides record the same answers, with each run's folder as `@AT@`."""
    commit_all(runs)
    (runs / "engine" / "spec-blood" / "main.blood").write_text("spec-blood, with a comment\n")
    assert blood_compare.main(["--runs"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "blood-compare: engine.fixtures.no_such_runs does not exist, so it gives no runs" in out
    assert "blood-compare: 4 runs laid in tmp/blood-compare/inputs" in out
    verdict = out[-3]
    assert verdict.startswith(
        f"blood-compare: the two sides agree (commit {head(runs)}'s packages under Blood {PIN}, and today's packages under Blood {PIN}): 15 files in both"
    )
    assert verdict.endswith(
        f"Both sides' programs were compiled with Blood {PIN}, so this says nothing about a move to another version"
    )
    recorded = blood_compare.HOME / PIN
    assert (recorded / "c" / "first" / "stdout").read_text() == "kernel-blood\nin @AT@\n@AT@\n"
    assert (recorded / "c" / "first" / "status").read_text() == "0\n"
    assert (recorded / "c" / "first" / "stderr").read_text() == "told\n"
    assert not (recorded / "c" / "second" / "wrote").exists()
    assert (recorded / "d" / "edited" / "stdout").read_text() == "kernel-blood\n@AT@\nKERNEL-BLOOD\nbuilt"
    assert (recorded / "d" / "edited" / "wrote" / "wrote.txt").read_text() == "kernel-blood\n"
    assert {path.name for path in blood_compare.HOME.iterdir()} >= {"inputs", PIN, f"{PIN}.json"}
    assert not (blood_compare.HOME / "work").exists()


def test_the_runs_of_a_change_to_the_output_differ(runs, capsys):
    """The runs that show the kernel's source differ, and those that read what an earlier run of the side's own wrote."""
    commit = commit_all(runs)
    (runs / "engine" / "kernel-blood" / "main.blood").write_text("kernel-blood, changed\n")
    assert blood_compare.main(["--runs", "HEAD"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert "differs: d/edited/stdout" in out
    assert "differs: c/first/stdout" in out
    assert "differs: d/gold/wrote/wrote.txt" in out
    assert f"blood-compare: {commit}: 4 runs in" in out[-2]


def test_a_commit_that_differs_in_its_tests_alone_has_no_runs_to_compare(runs, capsys):
    commit = commit_all(runs)
    (runs / "engine" / "kernel-blood" / "main_tests.blood").write_text("a test\n")
    (runs / "engine" / "kernel-blood" / "fixtures").mkdir()
    (runs / "engine" / "kernel-blood" / "fixtures" / "case.json").write_text("{}\n")
    assert blood_compare.main(["--runs"]) == 2
    said = capsys.readouterr().err
    assert (
        said
        == f"blood-compare: commit {commit} has today's program sources and lock, so the programs' runs cannot differ: name a commit whose packages differ from today's outside their tests and fixtures\n"
    )
    assert not (blood_compare.HOME / "inputs").exists()


def test_a_run_that_reads_what_no_earlier_run_wrote_is_refused(runs, monkeypatch, capsys):
    def later(scratch):
        laid = stand_in_runs(scratch)
        return [laid[3], laid[2]]

    monkeypatch.setattr(sys.modules["stand_in_runs"], "program_runs", later)
    commit_all(runs)
    (runs / "engine" / "kernel-blood" / "main.blood").write_text("kernel-blood, changed\n")
    assert blood_compare.main(["--runs"]) == 2
    assert (
        "d/edited reads edit:test-upper:compile:gold/wrote.txt, which no earlier run of its case writes"
        in capsys.readouterr().err
    )


def test_runs_name_what_to_compare_with_once(comparison, capsys):
    with pytest.raises(SystemExit):
        blood_compare.main([OLD, "--runs", "HEAD"])
    assert "name what to compare with once, after --runs" in capsys.readouterr().err


def test_a_recorded_answer_masks_the_values_its_run_names_and_drops_the_lines_that_tell_times(tmp_path):
    at = tmp_path / "run"
    text = f'{{"seconds": 1.25, "runes": 3, "peaks": {{"a": 7}}, "when": "today", "where": "{at}/x"}}\n[t] took 4 ms\nkept [t] here\n[t] last'
    assert (
        blood_compare.as_recorded(text.encode(), at, ("seconds", "peaks", "when"))
        == b'{"seconds": 0, "runes": 3, "peaks": 0, "when": 0, "where": "@AT@/x"}\nkept [t] here\n'
    )
    assert blood_compare.as_recorded(text.encode(), at, ()).startswith(b'{"seconds": 1.25, "runes": 3,')
    assert blood_compare.as_recorded(b"\xff[t] \n" + str(at).encode(), at, ("seconds",)) == b"\xff[t] \n@AT@"


def test_a_side_records_its_runs_without_what_differs_from_run_to_run(runs, monkeypatch, capsys):
    """Each side's program prints its process id as `seconds`, on a `[t] ` line and on its standard error, so that the two sides agree where a run masks it and differ where it does not; it tells the counts file it is given, and deletes `doomed.txt`."""

    def varying(scratch):
        def run(name, *, program, files, masks=(), told=True):
            return program_runs.ProgramRun(
                name=name,
                program=program,
                arguments=("@AT@/in.txt",),
                input="",
                goes_on=False,
                files=files,
                made={},
                expect={},
                masks=masks,
                told=told,
            )

        return [
            run("m/masked", program="sweep", files={"in.txt": b"masked\n"}, masks=("seconds",)),
            run(
                "m/quiet",
                program="build",
                files={"in.txt": b"", "doomed.txt": b"x"},
                masks=("seconds",),
                told=False,
            ),
            run("m/bare", program="build", files={"in.txt": b""}),
        ]

    monkeypatch.setattr(sys.modules["stand_in_runs"], "program_runs", varying)
    monkeypatch.setenv("AMS_OUTPUT_COUNTS", "/a/cycle/counts.tsv")
    (runs / "program").write_text(
        f'{PROGRAM}for last; do :; done\ncat "$last"\necho "{{\\"seconds\\": $$, \\"runes\\": 3}}"\necho "[t] took $$ ms"\necho "counts ${{AMS_OUTPUT_COUNTS:-none}}"\necho "pid $$" >&2\nrm -f doomed.txt\n',
        encoding="utf-8",
    )
    commit_all(runs)
    (runs / "engine" / "spec-blood" / "main.blood").write_text("spec-blood, with a comment\n")
    assert blood_compare.main(["--runs"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert {line for line in out if line.startswith("differs")} == {
        "differs: m/bare/stdout",
        "differs: m/bare/stderr",
        "differs: m/masked/stderr",
    }
    recorded = blood_compare.HOME / PIN
    assert (recorded / "m" / "masked" / "stdout").read_text() == (
        'masked\n{"seconds": 0, "runes": 3}\ncounts @AT@/counts.tsv\n'
    )
    assert (recorded / "m" / "quiet" / "stdout").read_text() == '{"seconds": 0, "runes": 3}\ncounts none\n'
    assert not (recorded / "m" / "quiet" / "stderr").exists()
    assert (recorded / "m" / "quiet" / "gone").read_text() == "doomed.txt\n"
    assert not (recorded / "m" / "masked" / "gone").exists()
    assert (recorded / "m" / "bare" / "stdout").read_text().endswith(', "runes": 3}\ncounts none\n')
