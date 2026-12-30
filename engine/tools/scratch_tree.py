"""Make a throwaway tree of the main checkout in memory, with a temporary folder beside it, so that an agent's or a workflow's side tree, its tests' scratch and its pytest directories are held in memory and not written to the SSD.

Usage:
    uv run python -m engine.tools.scratch_tree make NAME [--at COMMIT] [--discard] [--min-free-gb GB] [--min-memory-gb GB]
    uv run python -m engine.tools.scratch_tree env NAME
    uv run python -m engine.tools.scratch_tree drop NAME [--discard]

Run from the main checkout or from any of its trees, the helper makes and removes trees of the main checkout (`main_checkout`), and resolves COMMIT in the checkout or tree it is run from (`ROOT`, `resolve_commit`), so `--at HEAD~1` in a lane names the lane's HEAD~1. The names are one set for every caller on the machine: `make` on a name resets the tree there even while another caller runs in it, and two `make` runs on one NAME at once are not locked against each other, so a caller begins its names with its lane's or task's name.

`make` makes the tree NAME at COMMIT (`HEAD` by default) as a detached `git worktree` of the main checkout, gives it its own virtual environment (`uv sync --frozen`), the HarfBuzz source (`harfbuzz_source.seed_source`), each of the main checkout's programs (`blood_build.PROGRAMS`) whose record says it is built from the tree's sources (`copy_programs`), and the main checkout's build and its green record, copied under the build's lock (`copy_build`), which the tree's `make test` checks against and which it reports stale when the tree's inputs are not the build's. It empties the folder beside the tree. On a NAME that holds a tree made less than `REMAKE_DAYS` ago it resets that tree instead (`reset_tree`), which discards the tree's edits and every file in it git does not track, `tmp/` and `var/` included, but for the folders `KEPT` names: the same path keeps Blood's store for the tree warm, since Blood keys a store by the tree's path, so a workflow keeps a fixed pair of names per lane, such as `<lane>-old` and `<lane>-new`, for its whole run, and drops them at its end. An older tree, or one with no record of its age (`MADE_FILE`), is removed and made again, since a cleaner of /tmp may have deleted files from it. `make` ends by naming on stderr the commit it put the tree at and printing what `env` prints, and everything else it has to say goes to stderr.

`make` on a NAME that holds a tree, and `drop`, refuse when the tree has changes `git status` shows, which leaves out the files git ignores, or commits no branch, tag or remote-tracking branch holds that are not in the history of the commit `make` put it at (`unsaved`), and go ahead and discard them with `--discard`, which a workflow that patches a tree and then resets it gives on purpose. A tree that is gone, as a reboot leaves it, is held to the same rule for its commits, which git still records, but a reboot also removes the record of the commit `make` put it at (`MADE_FILE`), so a tree put at a commit no branch, tag or remote-tracking branch holds is then refused for that commit until a branch holds it or `--discard` is given. `env NAME` enters a tree without resetting it.

`env` prints shell lines for `eval "$(...)"`. When the helper fails, a refusal, a wrong argument or a traceback included, it prints `false` on stdout and its reason on stderr, so `eval "$(... make NAME)" && ...` stops there instead of running what follows in the caller's folder. A helper that never starts, as in a tree at a commit that has no `engine/tools/scratch_tree.py`, or that a signal kills, prints nothing, so that form runs what follows in the caller's folder; `eval "$(... make NAME || echo false)" && ...` stops in those cases too. The lines point `TMPDIR` at the folder beside the tree, which takes `blood test`'s scratch and pytest's `pytest-of-<user>` directories with it, point `UV_CACHE_DIR` at the uv cache `uv_cache` names, so that `uv` in the tree reads the packages from it and downloads nothing, and `cd` into the tree. `BLOOD_CACHE_DIR` is left as the caller has it, at the machine's warm cache by default. No `--basetemp` is set: pytest deletes the folder `--basetemp` names when a session starts, so a test that starts a pytest session of its own with the inherited option would delete the folder of the session that runs it.

`drop` removes the tree, its worktree entry and the folder beside it.

On Linux the trees live under the first of `/tmp`, `/dev/shm` and `$XDG_RUNTIME_DIR` that is a tmpfs, in a folder of this user's (`linux_base`). On macOS each NAME has a RAM disk of its own, `DISK_GB` in size, attached with `hdiutil attach -nomount ram://...` and formatted with `diskutil erasevolume APFS` at `/Volumes/ams-scratch-NAME`, and detached by `drop` (`attach_disk`, `detach_disk`). A home that holds no tree, which a killed `make` can leave, is removed, and on macOS its disk detached, before a new tree is made there; a home whose `tree` is a worktree of another repository, as a second clone's tree of the same NAME is, is refused instead, by `make` and by `drop`, with or without `--discard`. The macOS path has been checked only by tests that replace `hdiutil`, `diskutil` and `vm_stat` with stand-ins: it has not been run on a Mac.

Before making a tree, `make` checks that the memory available (`MemAvailable` in /proc/meminfo, or the free, inactive and speculative pages of `vm_stat`) and the free space where the tree goes are at least the floors (`MIN_MEMORY_GB`, `MIN_FREE_GB`), and refuses, naming each quantity that is short with its floor, rather than putting the tree on the SSD. The floors are checked only when `make` runs, and a tmpfs's pages can go to swap when memory runs short later. Git keeps a tree's index and its worktree entry in the main checkout's `.git`, which is on disk: about a megabyte each time a command in the tree rewrites the index.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from engine.pipeline import build_lock
from engine.tools import blood_build, blood_harfbuzz, build_record, cycle_paths, harfbuzz_source

ROOT = Path(__file__).resolve().parents[2]
GB = 1 << 30
# The floors `make` checks before making a tree: room for a tree (about 0.2 GB with its environment, programs and HarfBuzz copy), the build it copies (about 0.2 GB), one `blood test` at four jobs (about 0.3 GB) and one pytest run's directories (up to about 1.7 GB), with memory to spare for the processes themselves.
MIN_FREE_GB = 4
MIN_MEMORY_GB = 8
# The size of a tree's RAM disk on macOS.
DISK_GB = 6
# The age in days from which `make` makes a tree again from nothing instead of resetting it. systemd-tmpfiles deletes files in /tmp that nothing has used for 10 days, so a younger tree has lost none that way.
REMAKE_DAYS = 7
# The file in a tree's home that holds what `record_made` records.
MADE_FILE = "made"
RAM_FILESYSTEMS = frozenset({"tmpfs", "ramfs"})
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
VOLUME_PREFIX = "ams-scratch-"
# The file on a macOS RAM disk that names the device `hdiutil` attached, which `detach_disk` detaches.
DEVICE_FILE = ".ams-scratch-device"
# Kept by `reset_tree` through `git clean`: what `make` puts in a tree beside its tracked files and does not change with the commit, or checks for itself.
KEPT = (
    ".venv",
    blood_build.TARGET.as_posix(),
    harfbuzz_source.STORE.as_posix(),
    blood_harfbuzz.PACKAGE_HOME.as_posix(),
)

# The build and its green record, by their paths in any checkout. They are the layout `cycle_paths` gives at import, before the engine suite's fixture points its live paths elsewhere; a relative path is the same in every checkout, so no caller moves them.
BUILD = cycle_paths.BUILD_OUT.relative_to(cycle_paths.ROOT)
BUILD_GREEN = cycle_paths.BUILD_GREEN.relative_to(cycle_paths.ROOT)

Run = Callable[..., subprocess.CompletedProcess]

# The variables that point git at a repository, an index or a work tree, as git sets some of them for the hooks it runs, which `_git` leaves out so that each git command finds the repository from the folder it runs in.
GIT_LOCATIONS = frozenset(
    {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX"}
)


class ScratchError(RuntimeError):
    """A tree could not be made, found or removed."""


def _git(*arguments: str, cwd: Path, run: Run = subprocess.run) -> str:
    environ = {key: value for key, value in os.environ.items() if key not in GIT_LOCATIONS}
    done = run(["git", *arguments], cwd=cwd, env=environ, capture_output=True, text=True)
    if done.returncode != 0:
        raise ScratchError(f"`git {' '.join(arguments)}` in {cwd} failed: {done.stderr.strip()}")
    return done.stdout


def fs_type(path: Path, mounts: str) -> str | None:
    """The filesystem type of the mount that holds `path`, from the text of /proc/self/mounts."""
    best, kind = -1, None
    target = str(path.resolve())
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        point = fields[1].replace("\\040", " ")
        inside = target == point or target.startswith(point.rstrip("/") + "/")
        if inside and len(point) > best:
            best, kind = len(point), fields[2]
    return kind


def linux_base(environ: Mapping[str, str] = os.environ, mounts: str | None = None) -> Path:
    """The folder of this user's trees on Linux, in the first candidate that is a tmpfs. Raises `ScratchError` when none is."""
    if mounts is None:
        mounts = Path("/proc/self/mounts").read_text()
    candidates = [Path("/tmp"), Path("/dev/shm")] + (
        [Path(environ["XDG_RUNTIME_DIR"])] if environ.get("XDG_RUNTIME_DIR") else []
    )
    for candidate in candidates:
        if candidate.is_dir() and fs_type(candidate, mounts) in RAM_FILESYSTEMS:
            return candidate / f"{VOLUME_PREFIX}{os.getuid()}"
    raise ScratchError(f"none of {', '.join(map(str, candidates))} is held in memory, so no tree is made")


def _own_folder(path: Path) -> None:
    """Make `path` a folder only this user can enter, and refuse one that is a link or another user's, since it may be in a shared /tmp."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = path.lstat()
    if path.is_symlink() or not path.is_dir() or status.st_uid != os.getuid():
        raise ScratchError(f"{path} is not a folder of this user's")
    if status.st_mode & 0o077:
        path.chmod(0o700)


def meminfo_available(text: str) -> int:
    """The bytes `MemAvailable` names in the text of /proc/meminfo."""
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise ScratchError("/proc/meminfo names no MemAvailable")


def vm_stat_available(text: str) -> int:
    """The bytes of the free, inactive and speculative pages in the output of macOS's `vm_stat`."""
    size = re.search(r"page size of (\d+) bytes", text)
    if size is None:
        raise ScratchError("vm_stat names no page size")
    pages = 0
    for label in ("Pages free", "Pages inactive", "Pages speculative"):
        found = re.search(rf"^{label}:\s+(\d+)", text, re.MULTILINE)
        if found:
            pages += int(found.group(1))
    return pages * int(size.group(1))


def memory_available(run: Run = subprocess.run) -> int:
    if sys.platform == "darwin":
        done = run(["vm_stat"], capture_output=True, text=True)
        if done.returncode != 0:
            raise ScratchError(f"`vm_stat` exited {done.returncode}: {done.stderr.strip()}")
        return vm_stat_available(done.stdout)
    return meminfo_available(Path("/proc/meminfo").read_text())


def check_room(where: Path, available: int, min_free_gb: float, min_memory_gb: float) -> None:
    """Raise `ScratchError` with the numbers when the free space at `where` or the memory `available` is below its floor."""
    free = shutil.disk_usage(where).free
    short = []
    if free < min_free_gb * GB:
        short.append(f"{free / GB:.1f} GB free in {where}, under the floor of {min_free_gb} GB")
    if available < min_memory_gb * GB:
        short.append(f"{available / GB:.1f} GB of memory available, under the floor of {min_memory_gb} GB")
    if short:
        raise ScratchError(f"the tree is not made or reset: {'; '.join(short)}")


def volume(name: str) -> Path:
    return Path("/Volumes") / f"{VOLUME_PREFIX}{name}"


def attach_disk(name: str, gb: int = DISK_GB, run: Run = subprocess.run) -> Path:
    """Attach a RAM disk of `gb` GB, format it as APFS at `volume(name)`, record its device on it and return the volume."""
    attached = run(
        ["hdiutil", "attach", "-nomount", f"ram://{gb * GB // 512}"], capture_output=True, text=True
    )
    device = attached.stdout.split()[0] if attached.returncode == 0 and attached.stdout.split() else ""
    if not device.startswith("/dev/"):
        raise ScratchError(
            f"`hdiutil attach` gave no device: {attached.stderr.strip() or attached.stdout.strip()}"
        )
    label = volume(name).name
    erased = run(["diskutil", "erasevolume", "APFS", label, device], capture_output=True, text=True)
    if erased.returncode != 0:
        run(["hdiutil", "detach", "-force", device], capture_output=True, text=True)
        raise ScratchError(f"`diskutil erasevolume APFS {label} {device}` failed: {erased.stderr.strip()}")
    try:
        (volume(name) / DEVICE_FILE).write_text(device + "\n")
    except OSError as error:
        run(["hdiutil", "detach", "-force", device], capture_output=True, text=True)
        raise ScratchError(f"the RAM disk {device} is not at {volume(name)}: {error}") from None
    return volume(name)


def detach_disk(name: str, run: Run = subprocess.run) -> None:
    """Detach the RAM disk of `name`: the device its volume records, or the volume itself when it records none."""
    mounted = volume(name)
    try:
        target = (mounted / DEVICE_FILE).read_text().strip()
    except OSError:
        target = str(mounted)
    done = run(["hdiutil", "detach", "-force", target], capture_output=True, text=True)
    if done.returncode != 0:
        raise ScratchError(f"`hdiutil detach -force {target}` failed: {done.stderr.strip()}")


def home(name: str, base: Path | None) -> Path:
    """The folder that holds the tree `name` and the folder beside it: under `base` when it is given, as tests give it, and otherwise the RAM disk on macOS or the folder `linux_base` names."""
    if not NAME.fullmatch(name):
        raise ScratchError(f"{name!r} is not a name for a tree: use letters, digits, '.', '_' and '-'")
    if base is not None:
        return base / name
    if sys.platform == "darwin":
        return volume(name)
    return linux_base() / name


def entry_head(tree: Path, source: Path, run: Run = subprocess.run) -> str | None:
    """The commit git records for `tree` as a worktree of `source`'s repository, or None when it is not one. Git keeps the entry, and with it the commit, when the tree itself is gone, as a reboot leaves it."""
    listed = _git("worktree", "list", "--porcelain", cwd=source, run=run)
    for entry in listed.split("\n\n"):
        lines = entry.splitlines()
        if lines[:1] == [f"worktree {tree.resolve()}"]:
            return next(line.removeprefix("HEAD ") for line in lines if line.startswith("HEAD "))
    return None


def main_checkout(path: Path = ROOT, run: Run = subprocess.run) -> Path:
    """The main checkout of the repository that holds `path`, which may be one of its trees."""
    common = _git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=path, run=run)
    return Path(common.strip()).parent


def resolve_commit(commit: str, where: Path, run: Run = subprocess.run) -> str:
    """The full hash of the commit `commit` names in the checkout or tree `where`. The trees share the main checkout's objects, so the hash names that commit in each of them."""
    return _git("rev-parse", "--verify", f"{commit}^{{commit}}", cwd=where, run=run).strip()


def record_made(where: Path, made: float, commit: str) -> None:
    """Record in a tree's home when `make` made the tree and the commit it last put the tree at."""
    (where / MADE_FILE).write_text(f"{int(made)} {commit}\n")


def read_made(where: Path) -> tuple[float, str] | None:
    """What `record_made` recorded in `where`, or None when there is no whole record."""
    try:
        made, commit = (where / MADE_FILE).read_text().split()
        return float(made), commit
    except OSError, ValueError:
        return None


def unsaved(tree: Path, source: Path, head: str, put_at: str | None, run: Run = subprocess.run) -> str | None:
    """What resetting or removing `tree`, whose entry records the commit `head`, would lose, or None: changes `git status` shows, and commits that no branch, tag or remote-tracking branch holds and that are not in the history of `put_at`, the commit `make` put the tree at. A tree that is gone can lose only commits. It reads the index without rewriting it (`--no-optional-locks`)."""
    lost = []
    if tree.is_dir() and _git("--no-optional-locks", "status", "--porcelain", cwd=tree, run=run).strip():
        lost.append("uncommitted changes")
    known = ["--branches", "--tags", "--remotes", *([put_at] if put_at else [])]
    if _git("rev-list", "-n1", head, "--not", *known, cwd=source, run=run).strip():
        lost.append(
            f"commits no branch, tag or remote-tracking branch holds, up to {head} (`git branch NAME {head}` keeps them)"
        )
    return " and ".join(lost) or None


def _checked_entry(tree: Path, source: Path, discard: bool, doing: str, run: Run) -> str | None:
    """The commit git records for `tree`, or None when `source` has no such tree, once it is clear that `doing` loses nothing the caller has not said to discard. Raises `ScratchError` for a tree of another repository, whatever `discard` says, and for one that holds work when `discard` is false."""
    head = entry_head(tree, source, run)
    if head is None:
        if (tree / ".git").exists():
            raise ScratchError(
                f"{tree} is a tree of another repository: drop it from there, or remove {tree.parent}"
            )
        return None
    if not discard:
        record = read_made(tree.parent)
        lost = unsaved(tree, source, head, record[1] if record else None, run)
        days = int((time.time() - record[0]) // (24 * 60 * 60)) if record else 0
        if lost and tree.is_dir() and days >= REMAKE_DAYS:
            lost += f" (it is {days} days old, so a cleaner of /tmp may have deleted files from it)"
        if lost:
            raise ScratchError(
                f"{tree} has {lost}, which {doing} would discard: save them, or give --discard"
            )
    return head


def remove_tree(name: str, where: Path, source: Path, entered: bool, on_mac: bool, run: Run) -> None:
    """Remove the home `where` of the tree `name` with everything in it, and the tree's own worktree entry when it is `entered` as one, even when git marks the entry locked, as a `make` killed inside `git worktree add` leaves it. No other tree's entry is touched."""
    if entered:
        _git("worktree", "remove", "--force", "--force", str(where / "tree"), cwd=source, run=run)
    if where.exists():
        if on_mac:
            detach_disk(name, run)
        else:
            _own_folder(where.parent)
            shutil.rmtree(where)


def reset_tree(tree: Path, commit: str, run: Run = subprocess.run) -> None:
    """Put the tree at `commit`, detached, discarding its edits, and delete every file git does not track but those `KEPT` names, so the tree is as `make` leaves a new one at its path."""
    _git("checkout", "--force", "--detach", commit, cwd=tree, run=run)
    _git("clean", "-fdx", "--quiet", *(f"--exclude=/{kept}" for kept in KEPT), cwd=tree, run=run)


def copy_programs(tree: Path, source: Path) -> list[str]:
    """Copy each of `source`'s programs into `tree` whose record says it is built from `tree`'s sources while `tree`'s own is not, binary first and record last, and return their names. A program built from other sources is left for the tree's first compile."""
    copied = []
    for name in blood_build.PROGRAMS:
        built_from = blood_build.sources_digest(tree, name)
        mine, theirs = tree / blood_build.TARGET / name, source / blood_build.TARGET / name
        if build_record.current(mine, build_record.record_path(mine), built_from):
            continue
        if not build_record.current(theirs, build_record.record_path(theirs), built_from):
            continue
        mine.parent.mkdir(parents=True, exist_ok=True)
        build_record.record_path(mine).unlink(missing_ok=True)
        shutil.copy2(theirs, mine)
        shutil.copy2(build_record.record_path(theirs), build_record.record_path(mine))
        copied.append(name)
    return copied


def copy_build(tree: Path, source: Path) -> bool:
    """Copy `source`'s build and its green record into `tree`, replacing the tree's, and return whether there was one. It holds the build's lock as a reader while it copies (`build_lock.reading`), so it copies one build's files and the green of that build, waiting for a build that is writing them. Its records say which inputs it is the build of, so a tree whose inputs differ sees it as stale."""
    build, green = BUILD, BUILD_GREEN
    if not (source / build).is_dir():
        return False
    shutil.rmtree(tree / build, ignore_errors=True)
    (tree / green).unlink(missing_ok=True)
    with build_lock.reading(source / build):
        shutil.copytree(source / build, tree / build, symlinks=True)
        if (source / green).is_file():
            shutil.copy2(source / green, tree / green)
    return True


def uv_cache(source: Path, environ: Mapping[str, str] = os.environ) -> Path:
    """The uv cache the tree's `uv` uses: the caller's `UV_CACHE_DIR`, a relative one taken from the current folder as uv takes it, or `.uv-cache` at `source`'s root, which is the cache `[tool.uv] cache-dir` in `pyproject.toml` names."""
    if environ.get("UV_CACHE_DIR"):
        return Path(environ["UV_CACHE_DIR"]).resolve()
    return (source / ".uv-cache").resolve()


def environment_lines(name: str, base: Path | None = None, source: Path = ROOT) -> list[str]:
    """The shell lines `env` prints for the tree `name`. Raises `ScratchError` when there is no such tree."""
    where = home(name, base)
    if not (where / "tree").is_dir():
        raise ScratchError(f"there is no tree {name} at {where / 'tree'}: make it with `make {name}`")
    return [
        f"export TMPDIR={shlex.quote(str(where / 'temp'))}",
        f"export UV_CACHE_DIR={shlex.quote(str(uv_cache(source)))}",
        f"cd {shlex.quote(str(where / 'tree'))}",
    ]


def _setup(tree: Path, source: Path, run: Run = subprocess.run) -> None:
    """Give a tree what `make` gives it beside its tracked files: its environment, the HarfBuzz source, the programs and the build."""
    environ = {
        key: value
        for key, value in os.environ.items()
        if key not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")
    }
    environ["UV_CACHE_DIR"] = str(uv_cache(source))
    synced = run(["uv", "sync", "--frozen", "--quiet"], cwd=tree, env=environ, stdout=sys.stderr)
    if synced.returncode != 0:
        raise ScratchError(f"`uv sync --frozen` in {tree} exited {synced.returncode}")
    try:
        harfbuzz_source.seed_source(tree, source)
    except harfbuzz_source.HarfBuzzSourceError as error:
        raise ScratchError(str(error)) from None
    copy_programs(tree, source)
    copy_build(tree, source)


def make(
    name: str,
    commit: str = "HEAD",
    *,
    source: Path = ROOT,
    base: Path | None = None,
    min_free_gb: float = MIN_FREE_GB,
    min_memory_gb: float = MIN_MEMORY_GB,
    run: Run = subprocess.run,
    available: Callable[[], int] | None = None,
    setup: Callable[[Path, Path], None] = _setup,
    discard: bool = False,
) -> Path:
    """Make the tree `name` at `commit`, as `source` names it, or reset the one there, and return it (the module docstring). `main` passes the hash `resolve_commit` gives where the helper is run. Raises `ScratchError` when memory or room is short, when `name` holds work and `discard` is false, when the home holds a tree of another repository, or when git fails."""
    where = home(name, base)
    tree = where / "tree"
    resolved = resolve_commit(commit, source, run)
    on_mac = base is None and sys.platform == "darwin"
    memory = (available or (lambda: memory_available(run)))()
    head = _checked_entry(tree, source, discard, "`make`", run)
    record = read_made(where)
    made = record[0] if record else 0.0
    if head and tree.is_dir() and time.time() - made < REMAKE_DAYS * 24 * 60 * 60:
        check_room(where, memory, min_free_gb, min_memory_gb)
        reset_tree(tree, resolved, run)
    else:
        made = time.time()
        if not on_mac:
            _own_folder(where.parent)
        if where.exists():
            check_room(where, memory, 0, min_memory_gb)
        remove_tree(name, where, source, head is not None, on_mac, run)
        if on_mac:
            check_room(Path("/"), memory, 0, min_memory_gb)
            attach_disk(name, run=run)
            check_room(where, memory, min_free_gb, 0)
        else:
            check_room(where.parent, memory, min_free_gb, min_memory_gb)
        _own_folder(where)
        _git("worktree", "add", "--detach", "--quiet", str(tree), resolved, cwd=source, run=run)
    record_made(where, made, resolved)
    try:
        if (where / "temp").exists():
            shutil.rmtree(where / "temp")
    except OSError as error:
        raise ScratchError(f"the folder beside the tree could not be emptied: {error}") from None
    _own_folder(where / "temp")
    setup(tree, source)
    return tree


def drop(
    name: str,
    *,
    source: Path = ROOT,
    base: Path | None = None,
    run: Run = subprocess.run,
    discard: bool = False,
) -> None:
    """Remove the tree `name`, its worktree entry and the folder beside it, and on macOS detach its RAM disk. Raises `ScratchError` when `name` holds work and `discard` is false, or when the home holds a tree of another repository."""
    where = home(name, base)
    head = _checked_entry(where / "tree", source, discard, "`drop`", run)
    on_mac = base is None and sys.platform == "darwin"
    remove_tree(name, where, source, head is not None, on_mac, run)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    made = commands.add_parser("make", help="make or reset the tree NAME and print its environment")
    made.add_argument("name")
    made.add_argument(
        "--at",
        default="HEAD",
        help="the commit to put the tree at, as the checkout or tree the helper is run from names it (default HEAD)",
    )
    made.add_argument(
        "--min-free-gb",
        type=float,
        default=MIN_FREE_GB,
        help=f"the least free space, in GB, where the tree goes (default {MIN_FREE_GB})",
    )
    made.add_argument(
        "--min-memory-gb",
        type=float,
        default=MIN_MEMORY_GB,
        help=f"the least memory available, in GB (default {MIN_MEMORY_GB})",
    )
    commands.add_parser("env", help="print the shell lines that enter the tree NAME").add_argument("name")
    dropped = commands.add_parser("drop", help="remove the tree NAME")
    dropped.add_argument("name")
    for command in (made, dropped):
        command.add_argument(
            "--discard",
            action="store_true",
            help="discard the tree's uncommitted changes and commits no branch, tag or remote-tracking branch holds",
        )
    # The shell runs what this command prints on stdout, so any end this function reaches but success and `--help`, a wrong argument or a traceback included, prints `false` there, which stops `eval "$(...)" && ...`; a process that a signal kills prints nothing.
    succeeded = False
    try:
        args = parser.parse_args(argv)
        source = main_checkout()
        if args.command == "drop":
            drop(args.name, source=source, discard=args.discard)
        else:
            if args.command == "make":
                commit = resolve_commit(args.at, ROOT)
                # A wait for the build's lock is reported on stdout too.
                with contextlib.redirect_stdout(sys.stderr):
                    make(
                        args.name,
                        commit,
                        source=source,
                        min_free_gb=args.min_free_gb,
                        min_memory_gb=args.min_memory_gb,
                        discard=args.discard,
                    )
                described = _git("log", "-1", "--format=%h %s", commit, cwd=source).strip()
                print(f"scratch_tree: the tree {args.name} is at {described}", file=sys.stderr)
            print("\n".join(environment_lines(args.name, source=source)))
        succeeded = True
    except SystemExit as stopped:
        succeeded = stopped.code in (0, None)
        raise
    except (ScratchError, OSError) as error:
        raise SystemExit(f"scratch_tree: {error}") from None
    finally:
        if not succeeded:
            print("false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
