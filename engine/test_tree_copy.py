"""Tests for the tests' tree copy (`engine/fixtures/tree_copy.py`): an edit to a copy never reaches its source, and on Darwin each file is cloned with its mode and times and the audit event of a copy, or copied where it does not clone. The clone runs against a stand-in for `clonefile`, so none of it needs a Mac."""

from __future__ import annotations

import os
import shutil
import sys

import pytest

from engine.fixtures import tree_copy


def _tree(root):
    (root / "tables").mkdir(parents=True)
    (root / "tables" / "windows.tsv").write_text("a\tb\n")
    (root / "Senior-Regular.otf").write_bytes(b"OTTO" * 8)
    os.chmod(root / "Senior-Regular.otf", 0o640)
    os.utime(root / "Senior-Regular.otf", (1_000_000_000, 1_000_000_000))
    (root / "head").symlink_to("tables/windows.tsv")
    return root


def _contents(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize("symlinks", [False, True])
def test_an_edit_to_the_copy_leaves_the_source_as_it_was(tmp_path, symlinks):
    source = _tree(tmp_path / "built")
    before = _contents(source)
    copy = tree_copy.copytree(source, tmp_path / "copy", symlinks=symlinks)
    assert copy == tmp_path / "copy" and _contents(copy) == before
    assert (copy / "head").is_symlink() == symlinks
    (copy / "tables" / "windows.tsv").write_text("edited\n")
    with (copy / "Senior-Regular.otf").open("r+b") as font:
        font.write(b"true")
    shutil.rmtree(copy / "tables")
    assert _contents(source) == before


class _Clones:
    """A stand-in for `clonefile` that copies the bytes alone, as a clone shares them, or fails for the files whose names `refused` holds."""

    def __init__(self, refused=()):
        self.refused = set(refused)
        self.calls = []

    def __call__(self, source: bytes, target: bytes, flags: int) -> int:
        self.calls.append((os.fsdecode(source), os.fsdecode(target), flags))
        if os.path.basename(os.fsdecode(source)) in self.refused or os.path.exists(target):
            return -1
        shutil.copyfile(source, target)
        return 0


@pytest.mark.parametrize("refused", [(), ("Senior-Regular.otf",)])
def test_on_darwin_each_file_is_cloned_with_its_mode_times_and_audit_event_or_else_copied(
    tmp_path, monkeypatch, refused
):
    clones = _Clones(refused)
    monkeypatch.setattr(tree_copy, "_clonefile", lambda: clones)
    audited = []
    audit = sys.audit
    monkeypatch.setattr(
        sys, "audit", lambda event, *args: (audited.append((event, *args)), audit(event, *args))
    )
    source = _tree(tmp_path / "built")
    copy = tree_copy.copytree(source, tmp_path / "copy")
    assert _contents(copy) == _contents(source)
    font, rows = str(source / "Senior-Regular.otf"), str(source / "tables" / "windows.tsv")
    assert sorted(call[0] for call in clones.calls) == sorted([font, rows, str(source / "head")])
    assert {call[2] for call in clones.calls} == {tree_copy.CLONE_NOOWNERCOPY}
    assert (os.stat(copy / "Senior-Regular.otf").st_mode & 0o777) == 0o640
    assert os.stat(copy / "Senior-Regular.otf").st_mtime == 1_000_000_000
    assert ("shutil.copytree", source, tmp_path / "copy") in audited
    assert ("shutil.copyfile", font, str(copy / "Senior-Regular.otf")) in audited
    assert ("shutil.copyfile", rows, str(copy / "tables" / "windows.tsv")) in audited


def test_a_copy_over_an_existing_tree_replaces_its_files(tmp_path, monkeypatch):
    """A clone refuses a target that exists, so `dirs_exist_ok` copies over it, as `shutil.copytree` does."""
    monkeypatch.setattr(tree_copy, "_clonefile", lambda: _Clones())
    source = _tree(tmp_path / "built")
    target = tmp_path / "copy"
    (target / "tables").mkdir(parents=True)
    (target / "tables" / "windows.tsv").write_text("old\n")
    tree_copy.copytree(source, target, dirs_exist_ok=True)
    assert _contents(target) == _contents(source)


@pytest.mark.skipif(sys.platform == "darwin", reason="off Darwin only")
def test_off_darwin_there_is_no_clone():
    assert tree_copy._clonefile() is None
