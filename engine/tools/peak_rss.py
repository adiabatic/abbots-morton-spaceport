"""Peak and current memory readings, shared by the pipeline, the cycle driver and the test suite so every figure is measured the same way. Every function returns bytes. The only display unit is the decimal gigabyte (1 GB = 1e9 bytes), which is what every `*_gb` field and `rss_gb=` token means.

`getrusage`'s `ru_maxrss`, and the rusage `os.wait4` returns, is in bytes on Darwin and KiB on Linux, so every raw reading passes through `maxrss_to_bytes`.

`peak_rss_self_bytes` is this process's own peak. `peak_rss_children_bytes` is the largest peak among the children this process has reaped. `process_peak_rss_bytes` is the larger of the two, which is the figure a `[t]` line for a stage that fans out should carry. A peak only rises, so the difference between two peak readings says nothing about what happened between them; `reap_peak_rss_bytes` gives a per-child figure.

Resident set under-reads a process under memory pressure: on Darwin the pages the compressor holds and the pages swapped out count in neither the resident set nor `ru_maxrss`. `peak_footprint_bytes` reads the most a process has cost the machine instead, for any live pid this user owns. On Darwin that is `proc_pid_rusage`'s `rusage_info_v4` through `ctypes`: `ri_lifetime_max_phys_footprint`, the peak of the figure Activity Monitor and `top` report as memory. On Linux it is `/proc/<pid>/status`'s `VmHWM`, a resident peak that leaves out what was swapped out. Elsewhere it is `ru_maxrss` for this process and None for another. Another process's peak footprint is readable until it is reaped, so `reap_peaks_bytes` reads a child's between its exit and its reap and returns it beside the resident peak `reap_peak_rss_bytes` reads.

The module imports only the standard library, so the pipeline and the cycle's tools can import it without adding any other module to their import closures.
"""

from __future__ import annotations

import ctypes
import os
import re
import resource
import subprocess
import sys
from typing import NamedTuple

_RUSAGE_INFO_V4 = 4
_STATUS_KIB = re.compile(r"^(VmRSS|VmHWM):\s*(\d+)\s*kB\s*$", re.MULTILINE)


class _RusageInfoV4(ctypes.Structure):
    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "ri_user_time",
            "ri_system_time",
            "ri_pkg_idle_wkups",
            "ri_interrupt_wkups",
            "ri_pageins",
            "ri_wired_size",
            "ri_resident_size",
            "ri_phys_footprint",
            "ri_proc_start_abstime",
            "ri_proc_exit_abstime",
            "ri_child_user_time",
            "ri_child_system_time",
            "ri_child_pkg_idle_wkups",
            "ri_child_interrupt_wkups",
            "ri_child_pageins",
            "ri_child_elapsed_abstime",
            "ri_diskio_bytesread",
            "ri_diskio_byteswritten",
            "ri_cpu_time_qos_default",
            "ri_cpu_time_qos_maintenance",
            "ri_cpu_time_qos_background",
            "ri_cpu_time_qos_utility",
            "ri_cpu_time_qos_legacy",
            "ri_cpu_time_qos_user_initiated",
            "ri_cpu_time_qos_user_interactive",
            "ri_billed_system_time",
            "ri_serviced_system_time",
            "ri_logical_writes",
            "ri_lifetime_max_phys_footprint",
            "ri_instructions",
            "ri_cycles",
            "ri_billed_energy",
            "ri_serviced_energy",
            "ri_interval_max_phys_footprint",
            "ri_runnable_time",
        )
    ]


def _darwin_rusage(pid: int) -> _RusageInfoV4 | None:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        info = _RusageInfoV4()
        if libc.proc_pid_rusage(ctypes.c_int(pid), ctypes.c_int(_RUSAGE_INFO_V4), ctypes.byref(info)) != 0:
            return None
    except OSError, AttributeError:
        return None
    return info


def _linux_status_bytes(pid: int) -> dict[str, int]:
    try:
        with open(f"/proc/{pid}/status", encoding="ascii") as handle:
            text = handle.read()
    except OSError, ValueError:
        return {}
    return {name: int(kib) * 1024 for name, kib in _STATUS_KIB.findall(text)}


def resident_bytes(pid: int | None = None, platform: str = sys.platform) -> int | None:
    """Return the resident set of `pid` (this process when None) now, in bytes, or None when it cannot be read: `proc_pid_rusage`'s `ri_resident_size` on Darwin and `/proc/<pid>/status`'s `VmRSS` on Linux. It leaves out the process's compressed and swapped pages."""
    target = os.getpid() if pid is None else pid
    if platform == "darwin":
        info = _darwin_rusage(target)
        return None if info is None else int(info.ri_resident_size)
    return _linux_status_bytes(target).get("VmRSS")


def peak_footprint_bytes(pid: int | None = None, platform: str = sys.platform) -> int | None:
    """Return the most memory `pid` (this process when None) has cost the machine at any point in its life, in bytes, or None when it cannot be read. A process can read its own peak just before it returns, which is how a pool worker reports its peak to the parent; another process's peak is readable only while it is alive and unreaped. The module docstring names the source on each platform, and where the only source is a resident peak it under-reads a process that was swapping."""
    target = os.getpid() if pid is None else pid
    if platform == "darwin":
        info = _darwin_rusage(target)
        return None if info is None else int(info.ri_lifetime_max_phys_footprint)
    peak = _linux_status_bytes(target).get("VmHWM")
    if peak is not None:
        return peak
    return peak_rss_self_bytes() if pid is None or pid == os.getpid() else None


def maxrss_to_bytes(ru_maxrss: int, platform: str = sys.platform) -> int:
    return ru_maxrss if platform == "darwin" else ru_maxrss * 1024


def peak_rss_self_bytes() -> int:
    return maxrss_to_bytes(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def peak_rss_children_bytes() -> int:
    return maxrss_to_bytes(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)


def process_peak_rss_bytes() -> int:
    return max(peak_rss_self_bytes(), peak_rss_children_bytes())


def bytes_to_gb(byte_count: float) -> float:
    return byte_count / 1e9


def format_gb(byte_count: float) -> str:
    return f"{bytes_to_gb(byte_count):.2f}"


def rss_token(byte_count: float) -> str:
    """Return the trailing peak-RSS token of a `[t]` phase line, as in `[t] build_tables_total 243.1s rss_gb=8.94`. `cycle_timings.parse_inner_timings` reads it, and engine/test_peak_rss.py checks the round trip."""
    return f"rss_gb={format_gb(byte_count)}"


def reap_peak_rss_bytes(proc: subprocess.Popen) -> int | None:
    """Reap `proc` with `os.wait4`, set `proc.returncode` as Popen would (a negative signal number on a kill), and return the child's peak RSS in bytes. The figure is the largest peak among the child and every descendant the child reaped, so for a step that runs a pool it is the largest single process in that tree. `RUSAGE_CHILDREN` cannot give this per-step figure, because it covers every child reaped so far, across steps. Returns None when the child is already reaped or another waiter reaps it first (the interrupt path's `terminate_all` also waits); the caller's own `proc.wait()` then works as usual."""
    usage = _reap_usage(proc)
    return None if usage is None else maxrss_to_bytes(usage.ru_maxrss)


def _reap_usage(proc: subprocess.Popen) -> resource.struct_rusage | None:
    """Reap `proc` with `os.wait4`, set `proc.returncode` as Popen would, and return the rusage the reap gives, or None when it cannot reap it (`reap_peak_rss_bytes`)."""
    if proc.returncode is not None or not hasattr(os, "wait4"):
        return None
    try:
        _, status, rusage = os.wait4(proc.pid, 0)
    except ChildProcessError:
        return None
    proc.returncode = os.waitstatus_to_exitcode(status)
    return rusage


class ReapedPeaks(NamedTuple):
    """A reaped child's two peak lines in bytes and its CPU time, each None where it cannot be read: `resident`, as `reap_peak_rss_bytes` reads it, `footprint`, its own lifetime peak footprint (`peak_footprint_bytes`), and `cpu`, the user and system seconds of the rusage the reap gives."""

    resident: int | None
    footprint: int | None
    cpu: float | None = None


def reap_peaks_bytes(proc: subprocess.Popen) -> ReapedPeaks:
    """Reap `proc` as `reap_peak_rss_bytes` does, reading its peak footprint first. A child's peak footprint is readable only until it is reaped, so this waits for it to exit without reaping it (`os.waitid` with `WNOWAIT`), reads `peak_footprint_bytes(proc.pid)` while it is a zombie, and only then reaps it with `os.wait4`, whose rusage gives its resident peak and its CPU seconds. The footprint is the child's own, not its descendants'. It is None where `os.waitid` is missing, when the child is already reaped or another waiter reaps it first, and on Linux, where a zombie's `/proc/<pid>/status` carries no `VmHWM`."""
    footprint = None
    if proc.returncode is None and hasattr(os, "waitid"):
        try:
            os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
        except ChildProcessError:
            pass
        else:
            footprint = peak_footprint_bytes(proc.pid)
    usage = _reap_usage(proc)
    if usage is None:
        return ReapedPeaks(None, footprint)
    return ReapedPeaks(maxrss_to_bytes(usage.ru_maxrss), footprint, usage.ru_utime + usage.ru_stime)
