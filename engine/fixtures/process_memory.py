"""What a live process holds in memory, for the tests that end a run of the program that grows past its bound."""

from __future__ import annotations

import os
import sys

from engine.tools import peak_rss


def resident_bytes(pid: int | None = None, platform: str = sys.platform) -> int | None:
    """Return the resident set of `pid` (this process when None) now, in bytes, or None when it cannot be read: `proc_pid_rusage`'s `ri_resident_size` on Darwin and `/proc/<pid>/status`'s `VmRSS` on Linux. It leaves out the process's compressed and swapped pages."""
    target = os.getpid() if pid is None else pid
    if platform == "darwin":
        info = peak_rss._darwin_rusage(target)
        return None if info is None else int(info.ri_resident_size)
    return peak_rss._linux_status_bytes(target).get("VmRSS")
