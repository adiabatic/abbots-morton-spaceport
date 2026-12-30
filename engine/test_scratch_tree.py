"""Tests for `engine/tools/scratch_tree.py` over a small git repository of their own: making a tree, resetting it in place, dropping it, the refusal to discard a tree's work without `--discard`, the refusal when memory or room is short, the programs and the build it copies, which filesystem holds the trees on Linux, and the macOS RAM disk through stand-ins for `hdiutil`, `diskutil` and `vm_stat`."""

import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from engine.pipeline import build_lock
from engine.tools import blood_build, build_record, harfbuzz_source, scratch_tree

PLENTY = 1 << 50
REPO_ROOT = Path(__file__).resolve().parent.parent


def _git(cwd: Path, *arguments: str) -> str:
    environ = {key: value for key, value in os.environ.items() if key not in scratch_tree.GIT_LOCATIONS}
    return subprocess.run(
        ["git", *arguments], cwd=cwd, env=environ, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def source(tmp_path):
    """A repository with two commits, the second of which changes `a.txt`."""
    repo = tmp_path / "source"
    repo.mkdir()
    _git(repo, "init", "--quiet")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "a.txt").write_text("first\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "--quiet", "-m", "first")
    (repo / "a.txt").write_text("second\n")
    _git(repo, "commit", "--quiet", "-am", "second")
    return repo


def _make(name, source, base, commit="HEAD", **options):
    options.setdefault("available", lambda: PLENTY)
    options.setdefault("min_free_gb", 0)
    return scratch_tree.make(
        name, commit, source=source, base=base, setup=lambda _tree, _source: None, **options
    )


def _worktrees(source: Path) -> list[str]:
    return [
        line.split(" ", 1)[1]
        for line in _git(source, "worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]


def test_make_gives_a_detached_tree_at_the_commit_with_a_folder_beside_it(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("lane-old", source, base, "HEAD~1")
    assert tree == base / "lane-old" / "tree"
    assert (tree / "a.txt").read_text() == "first\n"
    assert _git(tree, "rev-parse", "HEAD") == _git(source, "rev-parse", "HEAD~1")
    assert subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=tree).returncode == 1
    assert (base / "lane-old" / "temp").is_dir()
    assert str(tree.resolve()) in _worktrees(source)
    lines = scratch_tree.environment_lines("lane-old", base, source)
    assert lines[0] == f"export TMPDIR={base / 'lane-old' / 'temp'}"
    assert lines[1].startswith("export UV_CACHE_DIR=")
    assert lines[2] == f"cd {tree}"


def test_make_on_a_name_that_holds_a_tree_resets_it_in_place_and_keeps_what_it_set_up(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("lane-new", source, base, "HEAD~1")
    inode = tree.stat().st_ino
    (tree / "a.txt").write_text("a fault\n")
    (tree / "stray.txt").write_text("left by a test\n")
    (base / "lane-new" / "temp" / "pytest-of-someone").mkdir()
    (tree / "engine" / "out").mkdir(parents=True)
    (tree / "engine" / "out" / "stale").write_text("x")
    for kept in scratch_tree.KEPT:
        (tree / kept).mkdir(parents=True, exist_ok=True)
        (tree / kept / "warm").write_text("kept\n")
    again = _make("lane-new", source, base, "HEAD", discard=True)
    assert again == tree and tree.stat().st_ino == inode
    assert (tree / "a.txt").read_text() == "second\n"
    assert not (tree / "stray.txt").exists()
    assert list((base / "lane-new" / "temp").iterdir()) == []
    assert not (tree / "engine" / "out").exists()
    assert all((tree / kept / "warm").read_text() == "kept\n" for kept in scratch_tree.KEPT)
    assert _worktrees(source).count(str(tree.resolve())) == 1


def test_drop_removes_the_tree_its_worktree_entry_and_the_folder_beside_it(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("gone", source, base)
    (tree / "dirty.txt").write_text("untracked\n")
    scratch_tree.drop("gone", source=source, base=base, discard=True)
    assert not (base / "gone").exists()
    assert str(tree.resolve()) not in _worktrees(source)
    with pytest.raises(scratch_tree.ScratchError, match="there is no tree gone"):
        scratch_tree.environment_lines("gone", base, source)


def test_drop_removes_a_tree_whose_entry_git_marks_locked(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("locked", source, base)
    _git(source, "worktree", "lock", "--reason", "initializing", str(tree))
    scratch_tree.drop("locked", source=source, base=base, discard=True)
    assert not (base / "locked").exists()
    assert str(tree.resolve()) not in _worktrees(source)


def test_a_clean_tree_is_reset_and_dropped_without_discard(source, tmp_path):
    base = tmp_path / "root"
    _make("clean", source, base, "HEAD~1")
    tree = _make("clean", source, base, "HEAD")
    assert (tree / "a.txt").read_text() == "second\n"
    scratch_tree.drop("clean", source=source, base=base)
    assert not (base / "clean").exists()


@pytest.mark.parametrize(
    ("work", "lost"),
    [
        (lambda tree: (tree / "a.txt").write_text("an edit\n"), "uncommitted changes"),
        (lambda tree: (tree / "new_module.py").write_text("x = 1\n"), "uncommitted changes"),
        (
            lambda tree: _git(tree, "commit", "--quiet", "--allow-empty", "-m", "on the tree"),
            "commits no branch, tag or remote-tracking branch holds",
        ),
    ],
)
def test_make_and_drop_refuse_to_discard_a_trees_work_unless_told_to(source, tmp_path, work, lost):
    base = tmp_path / "root"
    tree = _make("lane", source, base)
    work(tree)
    head = _git(tree, "rev-parse", "HEAD")
    before = {
        path.name: path.read_text() for path in tree.iterdir() if path.is_file() and path.name != ".git"
    }
    for attempt in (
        lambda: _make("lane", source, base, "HEAD~1"),
        lambda: scratch_tree.drop("lane", source=source, base=base),
    ):
        with pytest.raises(scratch_tree.ScratchError, match=lost):
            attempt()
        assert _git(tree, "rev-parse", "HEAD") == head
        assert {
            path.name: path.read_text() for path in tree.iterdir() if path.is_file() and path.name != ".git"
        } == before
    scratch_tree.drop("lane", source=source, base=base, discard=True)
    assert not (base / "lane").exists()


def test_the_main_checkout_is_found_from_inside_a_tree(source, tmp_path):
    tree = _make("inside", source, tmp_path / "root")
    assert scratch_tree.main_checkout(tree) == source.resolve()
    assert scratch_tree.main_checkout(source) == source.resolve()


def test_a_home_that_holds_another_repositorys_tree_is_left_alone(source, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["cp", "-r", str(source), str(other)], check=True)
    base = tmp_path / "root"
    _git(other, "worktree", "add", "--detach", "--quiet", str(base / "shared" / "tree"))
    for attempt in (
        lambda: _make("shared", source, base, discard=True),
        lambda: scratch_tree.drop("shared", source=source, base=base, discard=True),
    ):
        with pytest.raises(scratch_tree.ScratchError, match="another repository"):
            attempt()
        assert (base / "shared" / "tree" / "a.txt").is_file()


def _lose_to_a_reboot(base: Path) -> None:
    """Empty the folder of the trees, as a reboot empties a tmpfs."""
    subprocess.run(["rm", "-rf", str(base)], check=True)


def test_commits_of_a_tree_that_is_gone_are_named_and_kept_unless_told_to_discard(source, tmp_path):
    base = tmp_path / "root"
    lost, other = _make("lost", source, base), _make("other", source, base)
    for tree in (lost, other):
        _git(tree, "commit", "--quiet", "--allow-empty", "-m", "on the tree")
    commit = _git(lost, "rev-parse", "HEAD").strip()
    _lose_to_a_reboot(base)
    for attempt in (
        lambda: _make("lost", source, base),
        lambda: scratch_tree.drop("lost", source=source, base=base),
    ):
        with pytest.raises(scratch_tree.ScratchError, match=f"git branch NAME {commit}"):
            attempt()
    _make("third", source, base)
    assert {str(lost), str(other)} <= set(_worktrees(source))
    _git(source, "branch", "saved", commit)
    assert (_make("lost", source, base) / "a.txt").read_text() == "second\n"
    scratch_tree.drop("other", source=source, base=base, discard=True)
    assert str(other) not in _worktrees(source)


def test_a_tree_at_a_commit_no_branch_holds_is_reset_until_it_has_commits_of_its_own(source, tmp_path):
    base = tmp_path / "root"
    _git(source, "checkout", "--quiet", "--detach")
    _git(source, "commit", "--quiet", "--allow-empty", "-m", "on no branch")
    _make("bare", source, base)
    tree = _make("bare", source, base)
    _git(tree, "commit", "--quiet", "--allow-empty", "-m", "on the tree")
    with pytest.raises(
        scratch_tree.ScratchError, match="commits no branch, tag or remote-tracking branch holds"
    ):
        _make("bare", source, base)


@pytest.mark.parametrize("record", ["aged", "missing", "torn"])
def test_a_tree_that_a_cleaner_may_have_thinned_is_made_again_and_not_reset(source, tmp_path, record):
    base = tmp_path / "root"
    tree = _make("aged", source, base)
    made = base / "aged" / scratch_tree.MADE_FILE
    young = made.read_text()
    kept = tree / scratch_tree.KEPT[0]
    kept.mkdir()
    _git(source, "config", "core.excludesFile", str(tmp_path / "ignored"))
    (tmp_path / "ignored").write_text(f"{scratch_tree.KEPT[0]}\n")
    _make("aged", source, base)
    assert kept.is_dir() and made.read_text() == young
    if record == "missing":
        made.unlink()
    else:
        seconds, commit = young.split()
        old = int(seconds) - scratch_tree.REMAKE_DAYS * 24 * 60 * 60
        made.write_text(f"{old} {commit}\n" if record == "aged" else f"{seconds}")
    _make("aged", source, base)
    assert not kept.exists() and (tree / "a.txt").read_text() == "second\n"
    assert _worktrees(source).count(str(tree.resolve())) == 1


def test_an_aged_tree_with_changes_is_refused_with_its_age(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("aged", source, base)
    made = base / "aged" / scratch_tree.MADE_FILE
    seconds, commit = made.read_text().split()
    made.write_text(f"{int(seconds) - 12 * 24 * 60 * 60} {commit}\n")
    (tree / "a.txt").unlink()
    with pytest.raises(scratch_tree.ScratchError, match="uncommitted changes.*12 days old"):
        _make("aged", source, base)
    assert (_make("aged", source, base, discard=True) / "a.txt").is_file()


def _run_main_on(monkeypatch, source, base, where=None):
    """Point `main` at the repository `source`, with its trees under `base`, as run from the tree `where` (`source` by default), and run it as on Linux, so that on a Mac it attaches no RAM disk."""
    monkeypatch.setattr(scratch_tree.sys, "platform", "linux")
    monkeypatch.setattr(scratch_tree, "home", lambda name, _base: base / name)
    monkeypatch.setattr(scratch_tree, "main_checkout", lambda: source)
    monkeypatch.setattr(scratch_tree, "ROOT", where or source)
    monkeypatch.setattr(scratch_tree, "memory_available", lambda run: PLENTY)


def test_make_prints_only_shell_lines_on_stdout(monkeypatch, source, tmp_path, capsys):
    base = tmp_path / "root"
    _run_main_on(monkeypatch, source, base)
    make = scratch_tree.make
    monkeypatch.setattr(
        scratch_tree,
        "make",
        lambda *names, **options: make(
            *names, **options, setup=lambda _tree, _source: print("waiting (for a build)")
        ),
    )
    assert scratch_tree.main(["make", "lane", "--min-free-gb", "0"]) == 0
    printed = capsys.readouterr()
    assert printed.out.splitlines() == scratch_tree.environment_lines("lane", base, source)
    assert "waiting (for a build)" in printed.err
    assert "the tree lane is at " in printed.err and " second" in printed.err


def test_make_resolves_the_commit_in_the_tree_it_is_run_from(monkeypatch, source, tmp_path, capsys):
    base = tmp_path / "root"
    lane = _make("lane", source, base)
    _git(lane, "commit", "--quiet", "--allow-empty", "-m", "on the lane")
    _run_main_on(monkeypatch, source, base, where=lane)
    make = scratch_tree.make
    monkeypatch.setattr(
        scratch_tree,
        "make",
        lambda *names, **options: make(*names, **options, setup=lambda _tree, _source: None),
    )
    for at, expected in (("HEAD", "HEAD"), ("HEAD~1", "HEAD~1")):
        assert scratch_tree.main(["make", "other", "--at", at, "--min-free-gb", "0"]) == 0
        assert _git(base / "other" / "tree", "rev-parse", "HEAD") == _git(lane, "rev-parse", expected)
    assert _git(lane, "rev-parse", "HEAD~1") != _git(source, "rev-parse", "HEAD~1")
    assert "the tree other is at " in capsys.readouterr().err


@pytest.mark.parametrize(
    "arguments",
    [
        ["env", "missing"],
        ["make", "short", "--min-memory-gb", "1e9"],
        ["make", "bad", "--at", "no-such-commit"],
        ["make"],
    ],
)
def test_a_failure_prints_false_on_stdout_and_its_reason_on_stderr(
    monkeypatch, source, tmp_path, capsys, arguments
):
    _run_main_on(monkeypatch, source, tmp_path / "root")
    with pytest.raises(SystemExit) as stopped:
        scratch_tree.main(arguments)
    assert stopped.value.code not in (0, None)
    assert capsys.readouterr().out == "false\n"


def test_the_documented_eval_form_stops_at_a_refusal(tmp_path):
    """`eval "$(... env NAME)" && next` runs the helper as a shell runs it and does not run `next` when the helper refuses."""
    script = f'cd {shlex.quote(str(tmp_path))}; eval "$({shlex.quote(sys.executable)} -m engine.tools.scratch_tree env no-such-tree-{os.getpid()})" && echo ran; echo "in $PWD"'
    done = subprocess.run(
        ["bash", "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
    )
    assert "scratch_tree: " in done.stderr
    assert done.stdout.splitlines() == [f"in {tmp_path}"]


def test_the_documented_eval_form_with_echo_false_stops_when_the_helper_does_not_start(tmp_path):
    """`eval "$(... || echo false)" && next` does not run `next` when the helper's module is missing, as in a tree at a commit before the helper, and prints nothing."""
    script = f'cd {shlex.quote(str(tmp_path))}; eval "$({shlex.quote(sys.executable)} -m engine.tools.no_such_module_{os.getpid()} env x || echo false)" && echo ran; echo "in $PWD"'
    done = subprocess.run(["bash", "-c", script], cwd=REPO_ROOT, capture_output=True, text=True)
    assert done.stdout.splitlines() == [f"in {tmp_path}"]


@pytest.mark.parametrize("command", ["make", "env", "drop"])
def test_help_does_not_print_false(monkeypatch, source, tmp_path, capsys, command):
    _run_main_on(monkeypatch, source, tmp_path / "root")
    with pytest.raises(SystemExit) as stopped:
        scratch_tree.main([command, "--help"])
    assert stopped.value.code in (0, None)
    assert "false" not in capsys.readouterr().out.splitlines()


def test_a_git_location_in_the_callers_environment_does_not_move_the_main_checkout(
    monkeypatch, source, tmp_path
):
    base = tmp_path / "root"
    branch = _git(source, "symbolic-ref", "HEAD")
    tree = _make("hooked", source, base, "HEAD~1")
    monkeypatch.setenv("GIT_DIR", str(source / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(source / ".git" / "index"))
    _make("hooked", source, base, "HEAD")
    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_INDEX_FILE")
    assert (tree / "a.txt").read_text() == "second\n"
    assert _git(source, "symbolic-ref", "HEAD") == branch
    assert _git(source, "status", "--porcelain") == ""


def test_a_folder_that_is_a_link_or_open_to_others_is_refused_or_closed(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(scratch_tree.ScratchError, match="not a folder of this user's"):
        scratch_tree._own_folder(tmp_path / "link")
    (tmp_path / "open").mkdir(mode=0o777)
    (tmp_path / "open").chmod(0o777)
    scratch_tree._own_folder(tmp_path / "open")
    assert (tmp_path / "open").stat().st_mode & 0o777 == 0o700


def test_a_home_that_holds_no_tree_is_cleared_and_made_again(source, tmp_path):
    base = tmp_path / "root"
    (base / "half" / "tree").mkdir(parents=True)
    (base / "half" / "tree" / "left.txt").write_text("from a killed run\n")
    tree = _make("half", source, base)
    assert not (tree / "left.txt").exists()
    assert (tree / "a.txt").read_text() == "second\n"


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"available": lambda: 3 * scratch_tree.GB}, r"3\.0 GB of memory available, under the floor of 8 GB"),
        ({"min_free_gb": 1e9}, r"GB free in .*, under the floor of 1000000000\.0 GB"),
    ],
)
def test_make_refuses_with_the_numbers_when_memory_or_room_is_short(source, tmp_path, options, message):
    base = tmp_path / "root"
    with pytest.raises(scratch_tree.ScratchError, match=message):
        _make("short", source, base, **options)
    assert not (base / "short" / "tree").exists()
    assert len(_worktrees(source)) == 1


def test_a_reset_refuses_when_memory_is_short_and_leaves_the_tree_as_it_is(source, tmp_path):
    base = tmp_path / "root"
    tree = _make("kept", source, base, "HEAD~1")
    with pytest.raises(scratch_tree.ScratchError, match="of memory available"):
        _make("kept", source, base, "HEAD", available=lambda: 1)
    assert (tree / "a.txt").read_text() == "first\n"


@pytest.mark.parametrize("name", ["", "../up", "-flag", "a/b", "a b"])
def test_a_name_that_is_not_one_folder_is_refused(name, tmp_path):
    with pytest.raises(scratch_tree.ScratchError, match="is not a name"):
        scratch_tree.home(name, tmp_path)


MOUNTS = """\
/dev/nvme0n1p2 / ext4 rw,relatime 0 0
tmpfs /tmp tmpfs rw,nosuid,nodev 0 0
tmpfs /dev/shm tmpfs rw,nosuid,nodev 0 0
/dev/nvme0n1p3 /tmp/disk ext4 rw 0 0
"""


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the candidates and the mount table are Linux's"
)
def test_the_filesystem_is_the_one_of_the_longest_mount_that_holds_the_path():
    assert scratch_tree.fs_type(Path("/tmp/x/y"), MOUNTS) == "tmpfs"
    assert scratch_tree.fs_type(Path("/tmp/disk/x"), MOUNTS) == "ext4"
    assert scratch_tree.fs_type(Path("/tmpx"), MOUNTS) == "ext4"


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the candidates and the mount table are Linux's"
)
def test_linux_trees_go_to_the_first_candidate_held_in_memory_and_never_to_a_disk():
    on_disk_tmp = MOUNTS.replace("tmpfs /tmp tmpfs", "/dev/sda1 /tmp ext4")
    assert scratch_tree.linux_base({}, MOUNTS).parent == Path("/tmp")
    assert scratch_tree.linux_base({}, on_disk_tmp).parent == Path("/dev/shm")
    nothing = "\n".join(line for line in on_disk_tmp.splitlines() if "shm" not in line)
    with pytest.raises(scratch_tree.ScratchError, match="is held in memory"):
        scratch_tree.linux_base({}, nothing)


def test_the_memory_available_is_read_from_meminfo_and_from_vm_stat():
    assert scratch_tree.meminfo_available("MemTotal: 100 kB\nMemAvailable:   2048 kB\n") == 2048 * 1024
    vm_stat = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10.
Pages active:                            500.
Pages inactive:                           20.
Pages speculative:                         3.
Pages wired down:                        900.
"""
    assert scratch_tree.vm_stat_available(vm_stat) == 33 * 16384


def _program_files(root: Path) -> None:
    for path in blood_build.WORKSPACE_FILES:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("workspace\n")


def test_copy_programs_copies_only_a_program_built_from_the_trees_sources(tmp_path):
    source, tree = tmp_path / "source", tmp_path / "tree"
    _program_files(source)
    _program_files(tree)
    names = list(blood_build.PROGRAMS)
    for name in names:
        binary = source / blood_build.TARGET / name
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(name.encode())
        built_from = blood_build.sources_digest(tree, name) if name != names[0] else "other sources"
        build_record.record_path(binary).write_text(build_record.record_text(binary, built_from))
    assert scratch_tree.copy_programs(tree, source) == names[1:]
    assert not (tree / blood_build.TARGET / names[0]).exists()
    for name in names[1:]:
        copied = tree / blood_build.TARGET / name
        assert build_record.current(
            copied, build_record.record_path(copied), blood_build.sources_digest(tree, name)
        )
    assert scratch_tree.copy_programs(tree, source) == []


def test_copy_build_replaces_the_trees_build_and_green_record_with_the_sources(tmp_path):
    source, tree = tmp_path / "source", tmp_path / "tree"
    build, green = scratch_tree.BUILD, scratch_tree.BUILD_GREEN
    assert scratch_tree.copy_build(tree, source) is False
    (source / build).mkdir(parents=True)
    (source / build / "Senior-Regular.otf").write_bytes(b"font")
    (source / green).write_text("{}")
    (tree / build).mkdir(parents=True)
    (tree / build / "old").write_text("x")
    assert scratch_tree.copy_build(tree, source) is True
    assert sorted(path.name for path in (tree / build).iterdir()) == ["Senior-Regular.otf"]
    assert (tree / green).read_text() == "{}"


def test_copy_build_waits_for_a_build_that_is_writing(tmp_path):
    source, tree = tmp_path / "source", tmp_path / "tree"
    (source / scratch_tree.BUILD).mkdir(parents=True)
    font = source / scratch_tree.BUILD / "Senior-Regular.otf"
    font.write_bytes(b"half-written")
    copier = threading.Thread(target=scratch_tree.copy_build, args=(tree, source))
    with build_lock.writing(source / scratch_tree.BUILD, "a full build"):
        copier.start()
        copier.join(0.3)
        assert copier.is_alive()
        font.write_bytes(b"whole")
        (source / scratch_tree.BUILD_GREEN).write_text("{}")
    copier.join(10)
    assert (tree / scratch_tree.BUILD / "Senior-Regular.otf").read_bytes() == b"whole"
    assert (tree / scratch_tree.BUILD_GREEN).read_text() == "{}"


def test_setup_syncs_the_environment_and_copies_the_harfbuzz_source_programs_and_build(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(harfbuzz_source, "seed_source", lambda tree, source: calls.append("harfbuzz"))
    monkeypatch.setattr(scratch_tree, "copy_programs", lambda tree, source: calls.append("programs"))
    monkeypatch.setattr(scratch_tree, "copy_build", lambda tree, source: calls.append("build"))

    def run(command, **options):
        calls.append((command[:3], options["env"]["UV_CACHE_DIR"], "VIRTUAL_ENV" in options["env"]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv("VIRTUAL_ENV", "/elsewhere")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv"))
    scratch_tree._setup(tmp_path / "tree", tmp_path / "source", run)
    assert calls == [
        (["uv", "sync", "--frozen"], str(tmp_path / "uv"), False),
        "harfbuzz",
        "programs",
        "build",
    ]


class FakeMac:
    """Stand-ins for `hdiutil`, `diskutil` and `vm_stat` that keep the RAM disks as folders under `volumes`, with git passed through to the real one."""

    def __init__(self, volumes: Path):
        self.volumes = volumes
        self.calls: list[list[str]] = []
        self.attached: dict[str, Path] = {}
        self.next_disk = 4

    def __call__(self, command, **options):
        if command[0] == "git":
            return subprocess.run(command, **options)
        self.calls.append(command)
        if command[:3] == ["hdiutil", "attach", "-nomount"]:
            device = f"/dev/disk{self.next_disk}"
            self.next_disk += 1
            return subprocess.CompletedProcess(command, 0, f"{device}\n", "")
        if command[:2] == ["diskutil", "erasevolume"]:
            mounted = self.volumes / command[3]
            mounted.mkdir(parents=True)
            self.attached[command[4]] = mounted
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[:3] == ["hdiutil", "detach", "-force"]:
            mounted = self.attached.pop(command[3])
            subprocess.run(["rm", "-rf", str(mounted)], check=True)
            return subprocess.CompletedProcess(command, 0, "", "")
        if command == ["vm_stat"]:
            return subprocess.CompletedProcess(
                command, 0, "(page size of 4096 bytes)\nPages free: 4194304.\n", ""
            )
        raise AssertionError(f"unexpected command {command}")


@pytest.fixture
def mac(monkeypatch, tmp_path):
    fake = FakeMac(tmp_path / "Volumes")
    monkeypatch.setattr(scratch_tree.sys, "platform", "darwin")
    monkeypatch.setattr(
        scratch_tree, "volume", lambda name: fake.volumes / f"{scratch_tree.VOLUME_PREFIX}{name}"
    )
    return fake


def test_on_macos_make_attaches_a_ram_disk_and_drop_detaches_it(source, mac):
    tree = scratch_tree.make("lane", source=source, run=mac, min_free_gb=0, setup=lambda _tree, _source: None)
    disk = mac.volumes / "ams-scratch-lane"
    assert tree == disk / "tree" and (tree / "a.txt").is_file()
    assert mac.calls[1] == [
        "hdiutil",
        "attach",
        "-nomount",
        f"ram://{scratch_tree.DISK_GB * scratch_tree.GB // 512}",
    ]
    assert mac.calls[2] == ["diskutil", "erasevolume", "APFS", "ams-scratch-lane", "/dev/disk4"]
    assert (disk / scratch_tree.DEVICE_FILE).read_text() == "/dev/disk4\n"
    scratch_tree.make("lane", source=source, run=mac, min_free_gb=0, setup=lambda _tree, _source: None)
    assert not any(call[:2] == ["hdiutil", "attach"] for call in mac.calls[3:])
    scratch_tree.drop("lane", source=source, run=mac)
    assert mac.calls[-1] == ["hdiutil", "detach", "-force", "/dev/disk4"]
    assert not disk.exists() and mac.attached == {}
    assert str(tree.resolve()) not in _worktrees(source)


def test_on_macos_a_disk_a_killed_run_left_without_a_tree_is_detached_at_the_next_make(source, mac):
    scratch_tree.attach_disk("lane", run=mac)
    tree = scratch_tree.make("lane", source=source, run=mac, min_free_gb=0, setup=lambda _tree, _source: None)
    detaches = [call for call in mac.calls if call[:2] == ["hdiutil", "detach"]]
    assert detaches == [["hdiutil", "detach", "-force", "/dev/disk4"]]
    assert list(mac.attached) == ["/dev/disk5"]
    assert (tree / "a.txt").is_file()


def test_on_macos_make_refuses_before_attaching_a_disk_when_memory_is_short(source, mac):
    with pytest.raises(scratch_tree.ScratchError, match="of memory available"):
        scratch_tree.make(
            "lane", source=source, run=mac, available=lambda: 1, setup=lambda _tree, _source: None
        )
    assert not any(call[0] == "hdiutil" for call in mac.calls)
