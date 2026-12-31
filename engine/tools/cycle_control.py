"""Start an artifact cycle pass detached from the calling shell, wait for a pass, and stop one whole, and the two refusals that keep an agent harness from starting a command it would cut short.

An agent harness caps a foreground shell command at about ten minutes, can kill a backgrounded one whatever its progress, and ends the shell's process group when the command returns. A pass that runs a heavy stage can outlast that, and one killed partway through a gate has verified nothing. So `make artifact-cycle` refuses to start in the foreground when all three hold (`foreground_harness`, `artifact_cycle.foreground_refusal`): the environment names a harness (`HARNESS_MARKERS`), the driver would die with the harness's shell (`shell_bound`: it leads no session of its own and does not ignore SIGHUP, as it would under `nohup`), and the resolved plan runs a stage that can take minutes. Its message gives the detached command. A human at a terminal is never refused, since no harness marker is set there, and `--foreground` runs the pass anyway. A pass started under `setsid` without `nohup` reads as bound too, a false positive that `--detach` makes moot. `make review-cycle` without `SERVE=` refuses a harness, or any caller with no terminal on standard input, before its pass starts (`serve_refusal`), because the recipe then serves in the foreground and never exits.

`detach` starts the pass in a session of its own (`start_new_session`, which is what `setsid` does), under `nohup` and on macOS under `caffeinate -i` (`detach_argv`), with standard input from /dev/null and its output in `detached_log()`, and returns once it has recorded the pass in `detached_record()`. The detached process is this module's `run`, which runs `artifact_cycle.main` in-process, so the pid it records is the pid the pass lock records, and writes the pass's exit status to `detached_status()` as it exits, so `wait` can exit with it. `caffeinate` and `nohup` each exec the command they are given, so the pid `Popen` returns is the pass's. All three files sit in `cycle_paths.CYCLE_VAR` beside the pass lock; `artifact_cycle.sweep_run_dirs` deletes only directories and counts files there, so they outlive the pass, and the next detach overwrites them.

`wait` and `stop` find the running pass by the pass lock's holder (`store_lock.holder`, the pid `artifact_cycle.pass_lock` writes) and by a detached pass that has not recorded its status, and act only on a pid whose command line is a cycle's (`is_cycle_process`), so a pid the system reused, or the table-diff accept, which also holds the pass lock (`store_guards.pass_lock`), is never signaled. A pass is over once both are gone and the lock is free. The land inherits the lock's descriptor and runs in a session of its own (`artifact_cycle._run_step`), so a free lock also means the land has exited, which a process-group listing would not show.

`wait` judges liveness by the newest step log under `var/build-logs/latest/` and how long ago it was written, not by CPU or by process names: the pytest controller sits at 0% CPU while its xdist workers run, the workers are execnet children whose argv does not contain `pytest`, and a watcher polling `pgrep -f <pattern>` matches its own command line. When the pass is over it prints the pass's closing block, the summary table, the `review diff:` line and the readiness checklist among it, from the detached pass's log or, for a pass started some other way, from the run directory the cycle summary names, and exits with the pass's status. Under an agent harness it gives up after `HARNESS_WAIT_S` unless `--timeout` says otherwise, so it returns before the harness's cap, saying the pass still runs.

`stop` sends SIGTERM to the pass's process group when the pass leads one, as a detached pass does, so one signal reaches the driver, every step's child and whatever those spawn without a group of their own, pool and pytest workers included. A pass that shares its group with a shell, as one started by `make` from a shell without job control does, gets the signal on its own pid and on each descendant in that group instead, so the shell is never signaled. The driver catches the signal, reaps its children and ends the pass as interrupted (`cycle_stop.stop_signals`). `stop` then waits until every signaled process has exited and the pass lock is free, since a build holding gigabytes takes seconds to exit and the land, which no signal reaches, finishes first. A process still running after `--timeout` is named with the `kill -KILL` that ends it without the driver's cleanup.

Run as: uv run python -m engine.tools.cycle_control {wait,stop,serve-guard} (`make cycle-wait`, `make cycle-stop`); `make artifact-cycle ARGS=--detach` starts a detached pass.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.review import store_lock  # noqa: E402
from engine.tools import console, cycle_paths  # noqa: E402

# The variables an agent harness sets in the environment of each command it runs, and the harness each names. Claude Code sets CLAUDECODE=1; Codex sets CODEX_THREAD_ID on every command and CODEX_SANDBOX on a sandboxed one. CODEX_HOME is the user's own setting, which a terminal can carry, so it names no harness.
HARNESS_MARKERS = (("CLAUDECODE", "Claude Code"), ("CODEX_THREAD_ID", "Codex"), ("CODEX_SANDBOX", "Codex"))
CAFFEINATE = "/usr/bin/caffeinate"
# A harness caps a foreground command at about ten minutes, so `wait` under one returns a minute before that.
HARNESS_WAIT_S = 540.0
STOP_WAIT_S = 300.0
WAIT_PROGRESS_S = 60.0
STOP_PROGRESS_S = 5.0
# A pass's driver runs as engine/tools/artifact_cycle.py, or as this module's `run` when detached.
CYCLE_COMMAND_MARKERS = ("artifact_cycle", "engine.tools.cycle_control")
CLOSING_TAIL_LINES = 20


def detached_record() -> Path:
    return cycle_paths.CYCLE_VAR / "detached.json"


def detached_status() -> Path:
    return cycle_paths.CYCLE_VAR / "detached-status.json"


def detached_log() -> Path:
    return cycle_paths.CYCLE_VAR / "detached.log"


def pass_lock_path() -> Path:
    """Return the pass lock `artifact_cycle.pass_lock` holds; this module reads it without importing the driver."""
    return cycle_paths.CYCLE_VAR / "pass.lock"


def agent_harness(env: Mapping[str, str] | None = None) -> str | None:
    """Return the agent harness the environment names (`HARNESS_MARKERS`), or None."""
    env = os.environ if env is None else env
    for name, harness in HARNESS_MARKERS:
        if env.get(name):
            return harness
    return None


def shell_bound(*, pid: int | None = None, sid: int | None = None, sighup: object = None) -> bool:
    """Return whether this process dies with the shell that started it: it leads no session of its own, so it is in the shell's, and SIGHUP is not ignored, as `nohup` would leave it. Each argument defaults to this process's own."""
    pid = os.getpid() if pid is None else pid
    sid = os.getsid(0) if sid is None else sid
    sighup = signal.getsignal(signal.SIGHUP) if sighup is None else sighup
    return sid != pid and sighup != signal.SIG_IGN


def foreground_harness() -> str | None:
    """Return the agent harness whose shell would end this process, or None when no harness is named or the process would outlive the shell."""
    harness = agent_harness()
    return harness if harness is not None and shell_bound() else None


def _and(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def detach_command(cycle_args: Sequence[str]) -> str:
    """Return the `make` command that starts a pass with these arguments detached, `--recipe-serves`, `--foreground` and `--detach` left out."""
    kept = [arg for arg in cycle_args if arg not in ("--recipe-serves", "--foreground", "--detach")]
    return "make artifact-cycle ARGS=" + shlex.quote(shlex.join(["--detach", *kept]))


def foreground_refusal_text(
    harness: str, heavy: Sequence[str], cycle_args: Sequence[str], *, recipe_serves: bool
) -> str:
    """Return the refusal of a foreground pass under `harness` whose plan runs the `heavy` stages, giving the commands that start it detached and wait for it, and under `make review-cycle` the one that serves its corpus afterward."""
    lines = [
        f"REFUSING TO RUN in the foreground: {harness} ends this shell's processes when the command returns or times out, and this pass runs {_and(heavy)}, which can take longer. Start it detached, then wait for it:",
        f"    {detach_command(cycle_args)}",
        "    make cycle-wait",
    ]
    if recipe_serves:
        lines.append(
            "then `make review-cycle SERVE=bg`, whose pass skips every stage the detached pass left green and serves the corpus."
        )
    return "\n".join(lines)


def serve_refusal(
    serve: str, *, env: Mapping[str, str] | None = None, stdin_tty: bool | None = None
) -> str | None:
    """Return the refusal of a `make review-cycle` with no `SERVE=` from a caller that waits for the command to end: an agent harness, or anything with no terminal on standard input. None when `SERVE` is set or a person at a terminal runs it."""
    if serve:
        return None
    harness = agent_harness(env)
    tty = (sys.stdin is not None and sys.stdin.isatty()) if stdin_tty is None else stdin_tty
    if harness is None and tty:
        return None
    caller = harness if harness is not None else "a caller with no terminal on standard input"
    return (
        f"REFUSING TO RUN: without SERVE=, make review-cycle serves the corpus in the foreground after its pass and never exits, so {caller} would never see it end. "
        "Run `make review-cycle SERVE=bg` to leave the server running in the background, or `make review-cycle SERVE=0` to leave it stopped."
    )


def detach_argv(command: Sequence[str], *, platform: str = sys.platform) -> list[str]:
    """Return `command` under `nohup`, and on macOS under `caffeinate -i` too, which holds off idle sleep for as long as the command runs. Linux has no `caffeinate`: `systemd-inhibit --what=idle:sleep` would hold the machine awake, but logind refuses it to an SSH session (`Interactive authentication required`), so a detached pass there needs a machine that does not suspend when idle. Both wrappers exec the command, so it keeps the pid the launch returns."""
    wrapped = ["nohup", *command]
    return [CAFFEINATE, "-i", *wrapped] if platform == "darwin" else wrapped


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, path)


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    pgid: int
    zombie: bool


def process_table() -> dict[int, Proc]:
    """Return every process `ps` lists, by pid."""
    out = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,pgid=,stat="], capture_output=True, text=True, check=False
    ).stdout
    table: dict[int, Proc] = {}
    for line in out.splitlines():
        fields = line.split()
        if len(fields) < 4 or not all(field.isdigit() for field in fields[:3]):
            continue
        pid, ppid, pgid = (int(field) for field in fields[:3])
        table[pid] = Proc(pid, ppid, pgid, fields[3].startswith("Z"))
    return table


def command_line(pid: int) -> str | None:
    """Return the command line of a live process, or None."""
    result = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    return (result.stdout.strip() or None) if result.returncode == 0 else None


def is_cycle_process(pid: int) -> bool:
    command = command_line(pid)
    return command is not None and any(marker in command for marker in CYCLE_COMMAND_MARKERS)


def _detached_status_for(pid: int) -> int | None:
    status = _read_json(detached_status())
    if status is None or status.get("pid") != pid or not isinstance(status.get("status"), int):
        return None
    return status["status"]


@dataclass(frozen=True)
class PassState:
    """`holder` is what the pass lock records while someone holds it, and `pids` the cycle processes running a pass: the lock's holder and a detached pass that has not recorded its exit status, which may still be waiting for the lock."""

    holder: str | None
    pids: tuple[int, ...]

    @property
    def busy(self) -> bool:
        return self.holder is not None or bool(self.pids)


def pass_state() -> PassState:
    holder = store_lock.holder(pass_lock_path())
    pids: list[int] = []
    if holder is not None and holder.isdigit() and is_cycle_process(int(holder)):
        pids.append(int(holder))
    record = _read_json(detached_record())
    pid = record.get("pid") if record is not None else None
    if (
        isinstance(pid, int)
        and pid not in pids
        and _detached_status_for(pid) is None
        and is_cycle_process(pid)
    ):
        pids.append(pid)
    return PassState(holder, tuple(pids))


def _describe(state: PassState, *, capital: bool = False) -> str:
    text = (
        "pass " + _and([str(pid) for pid in state.pids])
        if state.pids
        else f"the pass lock's holder ({state.holder})"
    )
    return text[:1].upper() + text[1:] if capital else text


def detach(
    cycle_args: Sequence[str],
    *,
    recipe_serves: bool = False,
    command: Sequence[str] | None = None,
    platform: str = sys.platform,
    out: Callable[[str], object] = print,
) -> int:
    """Start a pass with `cycle_args` detached (the module docstring says how), print its pid, its log and the commands that wait for it and stop it, and return 0 at once. Refuse with 1 when a pass is running, since a second would only wait for it and overwrite its log, and under `make review-cycle`, whose recipe would serve before the pass ends. `command` replaces the pass for a test."""
    if recipe_serves:
        out(
            "REFUSING: make review-cycle serves its corpus as soon as its pass returns, so it cannot detach the pass. Run "
            f"`{detach_command(cycle_args)}`, then `make cycle-wait`, then `make review-cycle SERVE=bg`."
        )
        return 1
    state = pass_state()
    if state.busy:
        out(
            f"{_describe(state, capital=True)} is running, so no second pass was started: `make cycle-wait` waits for it and `make cycle-stop` stops it."
        )
        return 1
    log = detached_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    detached_status().unlink(missing_ok=True)
    if command is None:
        command = [sys.executable, "-m", "engine.tools.cycle_control", "run", "--", *cycle_args]
    with open(log, "wb") as sink:
        proc = subprocess.Popen(
            detach_argv(command, platform=platform),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    _write_json(
        detached_record(), {"pid": proc.pid, "argv": list(cycle_args), "log": str(log), "started": _now()}
    )
    awake = " under caffeinate -i, which keeps the Mac awake," if platform == "darwin" else ""
    out(f"The artifact cycle runs detached as pid {proc.pid}{awake} in a session of its own.")
    out(
        f"  log : {log} (the step logs go under {cycle_paths.BUILD_LOGS_ROOT / console.LATEST_LINK} once it plans)"
    )
    out("  wait: make cycle-wait")
    out("  stop: make cycle-stop")
    return 0


def _exit_code(code: object) -> int:
    if code is None:
        return 0
    return code if isinstance(code, int) else 1


def _stopped(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def run(cycle_args: Sequence[str]) -> int:
    """Run a pass in this process, as `detach` starts it, and record its exit status for `wait`. SIGTERM ends the process with 143 before the pass installs its own stop handling (`cycle_stop.stop_signals`, which restores this handler after), so a pass stopped while it waits for the lock or remakes the snapshot records a status too."""
    signal.signal(signal.SIGTERM, _stopped)
    sys.argv = [str(ROOT / "engine" / "tools" / "artifact_cycle.py"), *cycle_args]
    status = 1
    try:
        from engine.tools import artifact_cycle

        status = artifact_cycle.main(list(cycle_args))
        return status
    except SystemExit as exc:
        status = _exit_code(exc.code)
        raise
    except KeyboardInterrupt as stop:
        # A run of the program that the pass waited for while it planned catches the stop (`ams_program.run`).
        status = 128 + getattr(stop, "signum", signal.SIGINT)
        raise
    finally:
        _write_json(detached_status(), {"pid": os.getpid(), "status": status, "ended": _now()})


def closing_block(log: Path) -> list[str]:
    """Return a pass's closing block from its terminal output: everything from the summary banner on, or the last `CLOSING_TAIL_LINES` lines of a pass that ended before it printed one."""
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return []
    starts = [index for index, line in enumerate(lines) if console.SUMMARY_BANNER in line]
    block = lines[starts[-1] :] if starts else lines[-CLOSING_TAIL_LINES:]
    while block and not block[-1].strip():
        block.pop()
    return block


def summary_status(summary: Mapping) -> int:
    """Return the exit status of the pass a cycle summary records: 0 for a green pass, 1 for a failed one, and 128 plus the signal's number for one a stop signal ended, as the driver exits."""
    kind = summary.get("exit")
    if kind == "ok":
        return 0
    if kind == "interrupted":
        for reason in reversed(summary.get("failures") or []):
            name = str(reason).split(":", 1)[0]
            if name in signal.Signals.__members__:
                return 128 + signal.Signals[name].value
        return 128 + signal.SIGINT.value
    return 1


@dataclass(frozen=True)
class Outcome:
    pid: int | None
    status: int | None
    log: Path | None
    ended: str | None


def last_outcome() -> Outcome | None:
    """Return how the newest finished pass ended: the detached pass's recorded status when it ended no earlier than the cycle summary was written, and otherwise the cycle summary's, None when neither exists."""
    record = _read_json(detached_record())
    status = _read_json(detached_status())
    summary = _read_json(cycle_paths.CYCLE_SUMMARY)
    finished = summary.get("finished_at") if summary is not None else None
    if (
        record is not None
        and status is not None
        and status.get("pid") == record.get("pid")
        and isinstance(status.get("status"), int)
    ):
        ended = str(status.get("ended") or "")
        if not isinstance(finished, str) or ended >= finished:
            return Outcome(record.get("pid"), status["status"], Path(str(record.get("log"))), ended)
    if summary is not None and isinstance(finished, str):
        log_dir = summary.get("log_dir")
        log = Path(str(log_dir)) / console.TERMINAL_LOG if log_dir else None
        return Outcome(None, summary_status(summary), log, finished)
    return None


def _unfinished_detached() -> tuple[str, Path] | None:
    """Return when the last detached pass started and its log, when it recorded no exit status: it was killed, or the machine went down under it. None when it recorded one, or none was started."""
    record = _read_json(detached_record())
    if record is None or not isinstance(record.get("pid"), int):
        return None
    if _detached_status_for(record["pid"]) is not None:
        return None
    return str(record.get("started") or ""), Path(str(record.get("log")))


def report(
    outcome: Outcome | None,
    out: Callable[[str], object],
    *,
    since: str | None = None,
    log: Path | None = None,
) -> int:
    """Print how a pass ended, its closing block first, and return its exit status. When the pass asked about, which ended after `since`, left no outcome or only an older one, it is reported as a failure with `log`, or the newest run's log when none is given."""
    if since is None and (outcome is None or outcome.status is None):
        out("No pass has finished here.")
        return 0
    if outcome is None or outcome.status is None or (since is not None and (outcome.ended or "") < since):
        latest = log or cycle_paths.BUILD_LOGS_ROOT / console.LATEST_LINK / console.TERMINAL_LOG
        out(f"The pass ended without recording how; its output is in {latest}.")
        return 1
    if outcome.log is not None:
        for line in closing_block(outcome.log):
            out(line)
        out("")
    who = f"pass {outcome.pid}" if outcome.pid is not None else "the last pass"
    where = f"; log: {outcome.log}" if outcome.log is not None else ""
    out(f"({who} ended at {outcome.ended} with exit status {outcome.status}{where})")
    return outcome.status


def liveness() -> str:
    """Name the newest step log of the newest run and how long ago it was written."""
    run_dir = cycle_paths.BUILD_LOGS_ROOT / console.LATEST_LINK
    try:
        logs = [path for path in run_dir.iterdir() if path.suffix == ".log"]
    except OSError:
        return "no run directory yet"
    steps = [path for path in logs if path.name != console.TERMINAL_LOG] or logs
    if not steps:
        return f"no step log in {run_dir} yet"
    newest = max(steps, key=lambda path: path.stat().st_mtime)
    age = max(0.0, time.time() - newest.stat().st_mtime)
    return f"newest step log {newest.name}, written {console.fmt_duration(age)} ago"


def wait(
    *,
    timeout: float | None = None,
    poll_s: float = 1.0,
    progress_s: float = WAIT_PROGRESS_S,
    out: Callable[[str], object] = print,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], object] = time.sleep,
) -> int:
    """Wait until no pass runs and the pass lock is free, then report the pass (`report`) and return its exit status, or 124 when `timeout` seconds pass first. With no pass running it reports the last one, which is a detached pass that ended without recording how (`_unfinished_detached`) when nothing has finished since it started."""
    state = pass_state()
    if not state.busy:
        out("No pass is running.")
        started_at, log = _unfinished_detached() or (None, None)
        return report(last_outcome(), out, since=started_at, log=log)
    since = _now()
    started = clock()
    shown = started
    out(f"Waiting for {_describe(state)} to finish; {liveness()}.")
    while state.busy:
        now = clock()
        if timeout is not None and now - started >= timeout:
            out(
                f"{_describe(state, capital=True)} is still running after {console.fmt_duration(now - started)}; {liveness()}. Run `make cycle-wait` again to keep waiting."
            )
            return 124
        if now - shown >= progress_s:
            out(f"  {console.fmt_duration(now - started)}: {liveness()}")
            shown = now
        sleep(poll_s)
        state = pass_state()
    return report(last_outcome(), out, since=since)


def _signal_targets(pid: int, table: Mapping[int, Proc]) -> tuple[int | None, list[int]]:
    """Return the process group to signal when `pid` leads one, else None and `pid` with every descendant in its group."""
    proc = table.get(pid)
    if proc is None:
        return None, []
    if proc.pgid == pid:
        return pid, []
    children: dict[int, list[int]] = {}
    for other in table.values():
        children.setdefault(other.ppid, []).append(other.pid)
    found = [pid]
    queue = [pid]
    while queue:
        for child in children.get(queue.pop(), []):
            if table[child].pgid == proc.pgid and not table[child].zombie:
                found.append(child)
                queue.append(child)
    return None, found


def _alive(groups: Iterable[int], pids: Iterable[int], table: Mapping[int, Proc]) -> list[int]:
    groups = set(groups)
    pids = set(pids)
    return sorted(
        proc.pid for proc in table.values() if not proc.zombie and (proc.pgid in groups or proc.pid in pids)
    )


def stop(
    *,
    timeout: float = STOP_WAIT_S,
    poll_s: float = 0.2,
    progress_s: float = STOP_PROGRESS_S,
    out: Callable[[str], object] = print,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], object] = time.sleep,
) -> int:
    """Stop every running pass whole (the module docstring says how), wait until each process it signaled has exited and the pass lock is free, print the stopped pass's closing block, and return 0; return 1 when a process outlives `timeout`, or when the lock's holder is no cycle pass."""
    state = pass_state()
    if not state.busy:
        out("No pass is running.")
        return 0
    holder = int(state.holder) if state.holder is not None and state.holder.isdigit() else None
    foreign = command_line(holder) if holder is not None and holder not in state.pids else None
    if foreign is not None and not state.pids:
        out(
            f"The pass lock is held by pid {holder} ({foreign}), which is no cycle pass, so nothing was stopped."
        )
        return 1
    since = _now()
    table = process_table()
    groups: list[int] = []
    pids: list[int] = []
    for pid in state.pids:
        group, members = _signal_targets(pid, table)
        try:
            if group is not None:
                os.killpg(group, signal.SIGTERM)
                groups.append(group)
                out(f"Sent SIGTERM to pass {pid}'s process group.")
            else:
                for member in members:
                    os.kill(member, signal.SIGTERM)
                pids.extend(members)
                out(
                    f"Sent SIGTERM to pass {pid} and its {len(members) - 1} descendant(s) in its shell's process group."
                )
        except ProcessLookupError:
            pass
    started = clock()
    shown = started
    while True:
        alive = _alive(groups, pids, process_table())
        held = foreign is None and store_lock.holder(pass_lock_path()) is not None
        if not alive and not held:
            break
        now = clock()
        waiting = (
            f"{len(alive)} process(es) ({' '.join(map(str, alive[:12]))})"
            if alive
            else "the land, which holds the pass lock"
        )
        if now - started >= timeout:
            survivors = " ".join(map(str, alive))
            out(
                f"After {console.fmt_duration(now - started)} {waiting} still run. "
                + (
                    f"`kill -KILL {survivors}` ends them without the pass's cleanup."
                    if alive
                    else "Wait for the land; it holds the store's lock only seconds."
                )
            )
            return 1
        if now - shown >= progress_s:
            out(f"  waiting for {waiting}")
            shown = now
        sleep(poll_s)
    out("The pass has stopped.")
    report(last_outcome(), out, since=since)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # Each line reaches the detached pass's log, or a caller reading `wait` from a file, as it is printed.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(
        description="Wait for or stop the artifact cycle's running pass (make cycle-wait, make cycle-stop); make artifact-cycle ARGS=--detach starts a detached one."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    waiter = commands.add_parser(
        "wait",
        help="block until the running pass has finished and landed, print its closing block and exit with its status; with none running, report the last pass",
    )
    waiter.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=f"give up after this many seconds and exit 124 (default: no limit at a terminal, {HARNESS_WAIT_S:.0f} under an agent harness, which caps a command at about ten minutes)",
    )
    stopper = commands.add_parser(
        "stop",
        help="stop the running pass whole, wait until every process it started has exited, and report it",
    )
    stopper.add_argument(
        "--timeout",
        type=float,
        default=STOP_WAIT_S,
        help=f"how long to wait for the stopped processes to exit before naming them (default {STOP_WAIT_S:.0f})",
    )
    guard = commands.add_parser(
        "serve-guard",
        help="exit 2 with a message when make review-cycle would serve in the foreground for a caller that waits for it",
    )
    guard.add_argument("serve", nargs="?", default="", help="the recipe's SERVE value")
    runner = commands.add_parser(
        "run", help="run a pass in this process and record its exit status; --detach starts this"
    )
    runner.add_argument("cycle_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command == "wait":
        timeout = args.timeout
        if timeout is None and agent_harness() is not None:
            timeout = HARNESS_WAIT_S
        return wait(timeout=timeout if timeout else None)
    if args.command == "stop":
        return stop(timeout=args.timeout)
    if args.command == "serve-guard":
        refusal = serve_refusal(args.serve)
        if refusal is None:
            return 0
        print(refusal)
        return 2
    cycle_args = list(args.cycle_args)
    if cycle_args[:1] == ["--"]:
        cycle_args = cycle_args[1:]
    return run(cycle_args)


if __name__ == "__main__":
    sys.exit(main())
