"""The tests' copy of a built tree, which clones each file on macOS (`copytree`).

`shutil.copytree` copies through `fcopyfile(..., COPYFILE_DATA)` on macOS, which writes every byte to the SSD; a clone (`clonefile(2)`) shares the source's blocks until one side writes, so a test that edits its copy still cannot change the source. Each file is cloned in this process through `ctypes`, not with `cp -c` as `landing.clone_tree` does, because engine/conftest.py's audit hook records a test's reads from `shutil.copytree` and `shutil.copyfile` events and marks a test that starts a child untraced. A file that does not clone, as off APFS or across volumes, and every file off Darwin, is copied by `shutil.copy2`. On macOS the test that edits a copy runs the real `clonefile`; the tests of a clone's mode, times and audit events, and of a file that does not clone, run against a stand-in on every platform.
"""

from __future__ import annotations

import ctypes
import functools
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# clonefile(2)'s flag that leaves the clone owned by the caller, as `shutil.copy2` leaves a copy.
CLONE_NOOWNERCOPY = 0x0002


@functools.cache
def _clonefile() -> Callable[[bytes, bytes, int], int] | None:
    """libc's `clonefile(src, dst, flags)` on Darwin, None elsewhere."""
    if sys.platform != "darwin":
        return None
    function = ctypes.CDLL(None, use_errno=True).clonefile
    function.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
    function.restype = ctypes.c_int
    return function


def clone_file(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> object:
    """Clone the file `source` to `target` with its mode and times, as `copytree`'s `copy_function`, or copy it with `shutil.copy2` where it does not clone. The `shutil.copyfile` audit event comes before the clone, as `shutil.copy2` raises it before it copies."""
    clonefile = _clonefile()
    if clonefile is not None:
        sys.audit("shutil.copyfile", source, target)
        if clonefile(os.fsencode(source), os.fsencode(target), CLONE_NOOWNERCOPY) == 0:
            shutil.copystat(source, target)
            return target
    return shutil.copy2(source, target)


def copytree(source: str | os.PathLike[str], target: str | os.PathLike[str], **arguments: Any) -> Path:
    """`shutil.copytree(source, target, **arguments)` with each file cloned where it can be (`clone_file`), and the target as a `Path`."""
    return Path(shutil.copytree(source, target, copy_function=clone_file, **arguments))
