"""Tests for `engine/tools/ams_program.py`, which starts the program and has it compiled first where it is not current: how a call is waited for and killed, what a process that may compile does and one that must not, what another checkout is lent, how the lock names the compiler, and that the keys over the program's code hold its record. The program and the script are stand-ins; engine/test_bootstrap.py holds the script."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from engine.pipeline import fingerprint
from engine.review import landing
from engine.tools import ams_program, make_test_key

REPO_ROOT = Path(__file__).resolve().parent.parent
RECORD = {"format": ams_program.RECORD_FORMAT, "code": "the code"}
# Answers `record --root=<checkout> --check` by whether the file `sources` of that checkout is what the program was made from, and `record` with the file `record` beside it.
PROGRAM = """#!/bin/sh
root=${2#--root=}
[ "$3" != --check ] || exec cmp -s "$root/sources" "$0.made"
echo asked >>"$(dirname "$0")/asked"
cat "$(dirname "$0")/record"
"""
SCRIPT = """#!/bin/sh
cd "$(dirname "$0")"
echo compiled >>compiles
if grep -q broken ../sources; then echo "error: broken"; exit 1; fi
echo compiling ams >&2
mkdir -p blood-target
cp ../program blood-target/ams
cp ../sources blood-target/ams.made
cp ../record blood-target/record
"""
# Stands `sleep` in for the program in `invoke`, prints the child's id, and waits for a stop signal under the dispositions a run started from a terminal inherits.
INTERRUPTED_RUN = """
import signal

from engine.tools import ams_program, cycle_stop

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
spawn = ams_program.spawn


def spawned(group, arguments, **rest):
    process = spawn(group, arguments, **rest)
    print(process.pid, flush=True)
    return process


ams_program.command = lambda _group: ("/bin/sleep",)
ams_program.spawn = spawned
try:
    with cycle_stop.stop_signals():
        ams_program.invoke("kernel", ["120"], timeout=600)
except KeyboardInterrupt:
    print("interrupted", flush=True)
"""


def _checkout(root: Path) -> Path:
    """A checkout under `root` with the stand-ins, and nothing compiled."""
    (root / "engine").mkdir(parents=True)
    for name, text in (
        ("sources", "one\n"),
        ("record", json.dumps(RECORD)),
        ("program", PROGRAM),
        (ams_program.BOOTSTRAP, SCRIPT),
    ):
        (root / name).write_text(text, encoding="utf-8")
        (root / name).chmod(0o755)
    return root


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> Path:
    """The stand-ins' checkout, in which this process's `ams_program` works, as one that has compiled nothing yet."""
    root = _checkout(tmp_path / "checkout")
    monkeypatch.setattr(ams_program, "REPO_ROOT", root)
    monkeypatch.setattr(ams_program, "BINARY", root / ams_program.TARGET / "ams")
    monkeypatch.setattr(ams_program, "_BUILT", False)
    monkeypatch.setattr(ams_program, "_COMPILES", True)
    return root


def compiles(root: Path) -> int:
    log = root / "engine" / "compiles"
    return len(log.read_text().splitlines()) if log.exists() else 0


def test_each_group_starts_the_program_with_its_word():
    program = str(REPO_ROOT / "engine" / "blood-target" / "ams")
    assert str(ams_program.BINARY) == program
    assert {group: ams_program.command(group) for group in ("spec", "kernel", "build", "sweep")} == {
        "spec": (program, "spec"),
        "kernel": (program, "kernel"),
        "build": (program,),
        "sweep": (program, "sweep"),
    }


def test_a_call_past_its_limit_is_killed_after_waiting_that_long(monkeypatch):
    """`invoke` waits for the limit the caller passes and no other, then kills the child. A `sleep` stands in for the program."""
    monkeypatch.setattr(ams_program, "command", lambda _group: ("/bin/sleep",))
    started = time.monotonic()
    with pytest.raises(ams_program.RunError, match="gave no answer within .* on 120"):
        ams_program.invoke("kernel", ["120"], timeout=0.2)
    assert 0.2 <= time.monotonic() - started < 60


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_an_interrupt_kills_and_reaps_the_child_before_it_propagates(stop):
    """A stop signal sent to the waiting process alone, as `kill -INT`, `kill -TERM` or `kill -HUP` sends one, reaches its caller as `KeyboardInterrupt` only once `invoke` has killed and reaped the child. A SIGTERM or SIGHUP would otherwise end the process with no cleanup at all (`cycle_stop.stop_signals`)."""
    waiter = subprocess.Popen(
        [sys.executable, "-c", INTERRUPTED_RUN],
        cwd=REPO_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert waiter.stdout is not None
        child = int(waiter.stdout.readline())
        time.sleep(0.5)
        waiter.send_signal(stop)
        out, err = waiter.communicate(timeout=60)
    finally:
        if waiter.poll() is None:
            waiter.kill()
            waiter.wait()
    assert out.split() == ["interrupted"], err
    try:
        os.kill(child, 0)
    except ProcessLookupError:
        return
    os.kill(child, signal.SIGKILL)
    pytest.fail("the child outlived the interrupt")


def test_the_make_targets_compile_the_program_with_the_script_before_they_run_it():
    """`make ams` is the script, and so is what the targets that run the program or its suites do first."""
    for target in ("ams", "build", "test", "test-engine", "explain", "review-build", "review-serve"):
        ran = subprocess.run(
            ["make", "-n", target], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        )
        assert ams_program.BOOTSTRAP.as_posix() in ran.stdout.splitlines(), target


def test_a_process_has_the_program_compiled_once_and_again_only_when_it_asks(checkout, capfd):
    """What the script says goes to standard error as it comes."""
    threads = [threading.Thread(target=ams_program.ensure_built) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert compiles(checkout) == 1 and capfd.readouterr() == ("", "compiling ams\n")
    (checkout / "sources").write_text("two\n", encoding="utf-8")
    ams_program.ensure_built()
    assert compiles(checkout) == 1 and not ams_program.is_current()
    ams_program.ensure_current()
    assert compiles(checkout) == 2 and ams_program.is_current()


def test_a_program_that_does_not_compile_raises_with_the_end_of_what_was_said(checkout):
    (checkout / "sources").write_text("broken\n", encoding="utf-8")
    with pytest.raises(ams_program.BuildError, match="the program did not compile:\nerror: broken$"):
        ams_program.ensure_built()


def test_a_process_that_must_not_compile_refuses_a_program_that_is_not_current(checkout, monkeypatch):
    """Whichever call would have compiled it, naming the command that does, and it goes on once that has run, since nothing of the refusal is kept."""
    with pytest.raises(ams_program.StaleError, match="no program at .*run `make ams`"):
        ams_program.require_current()
    ams_program.build_binary()
    ams_program.require_current()
    (checkout / "sources").write_text("two\n", encoding="utf-8")
    ams_program.compile_nothing()
    for call in (
        ams_program.require_current,
        ams_program.ensure_built,
        ams_program.ensure_current,
        ams_program.record,
        lambda: ams_program.run(["fonts"]),
    ):
        with pytest.raises(ams_program.StaleError, match="not the one its sources make; run `make ams`"):
            call()
    assert compiles(checkout) == 1
    ams_program.build_binary()
    assert ams_program.record() == RECORD


def test_the_record_is_asked_for_again_once_another_program_is_in_place(checkout):
    ams_program.ensure_built()
    asked = ams_program.BINARY.with_name("asked")
    assert ams_program.record() == RECORD
    time.sleep(2 * ams_program.SETTLED_AGE / 1e9)
    assert ams_program.record() == ams_program.record() == RECORD
    held = len(asked.read_text().splitlines())
    assert ams_program.record() == RECORD and len(asked.read_text().splitlines()) == held
    (checkout / "record").write_text(json.dumps({**RECORD, "code": "other code"}), encoding="utf-8")
    (checkout / "sources").write_text("two\n", encoding="utf-8")
    ams_program.build_binary()
    assert ams_program.record()["code"] == "other code"


def test_a_record_of_another_form_is_refused(checkout):
    (checkout / "record").write_text('{"format": "ams-record/0"}', encoding="utf-8")
    with pytest.raises(ams_program.RunError, match="something other than an ams-record/1 document"):
        ams_program.record()


@pytest.fixture
def code(monkeypatch):
    """Sets the program's code, as its record gives it."""
    record = dict(RECORD)
    monkeypatch.setattr(ams_program, "record", lambda: record)
    return lambda digest: record.update(code=digest)


def test_every_key_over_the_programs_code_moves_with_its_record(code, monkeypatch, tmp_path):
    """The review corpus's, gate:make-test's and the one the cycle keeps a listening review server by. The review server that finds no program has a digest of its own."""
    monkeypatch.setattr(ams_program, "status", lambda _root: {"font": {"told": None}})

    def keys() -> list[object]:
        return [
            fingerprint.review_code_value(REPO_ROOT),
            make_test_key.make_test_font_lines(tmp_path),
            landing.code_digest(REPO_ROOT / "engine" / "review"),
        ]

    first = keys()
    assert keys() == first
    code("other code")
    keys_of_other = keys()
    assert all(one != other for one, other in zip(first, keys_of_other))

    def missing():
        raise ams_program.StaleError("no program")

    monkeypatch.setattr(ams_program, "record", missing)
    assert landing.code_digest(REPO_ROOT / "engine" / "review") not in (first[2], keys_of_other[2])


def test_a_checkout_is_lent_what_the_script_made_unless_its_own_program_is_current(tmp_path):
    source, root = _checkout(tmp_path / "source"), _checkout(tmp_path / "root")
    ams_program.lend(root, source)
    assert not (root / ams_program.TARGET).exists()
    subprocess.run([source / ams_program.BOOTSTRAP], check=True)
    for folder in ams_program.MADE:
        (source / folder).mkdir(parents=True, exist_ok=True)
        (source / folder / "held").write_text("source's", encoding="utf-8")
        (source / folder / ".new").mkdir()
    ams_program.lend(root, source)
    assert ams_program.is_current(root / ams_program.TARGET / "ams", root)
    for folder in ams_program.MADE:
        assert (root / folder / "held").read_text() == "source's" and not (root / folder / ".new").exists()
        (source / folder / "held").write_text("another", encoding="utf-8")
    ams_program.lend(root, source)
    assert (root / ams_program.TARGET / "held").read_text() == "source's"
    (root / "sources").write_text("two\n", encoding="utf-8")
    ams_program.lend(root, source)
    assert (root / ams_program.TARGET / "held").read_text() == "another"


@pytest.mark.parametrize("cut", [OSError(28, "No space left on device"), KeyboardInterrupt()])
def test_a_loan_that_is_cut_off_leaves_no_library_that_the_script_takes_for_whole(tmp_path, monkeypatch, cut):
    source, root = _checkout(tmp_path / "source"), _checkout(tmp_path / "root")
    subprocess.run([source / ams_program.BOOTSTRAP], check=True)
    for home in (source, root):
        (home / ams_program.LIBRARY_MADE.parent / "lib").mkdir(parents=True)
        (home / ams_program.LIBRARY_MADE.parent / "lib" / "library").write_text(home.name)
        (home / ams_program.LIBRARY_MADE).write_text("the flags\n")
    copy = shutil.copytree

    def some(one, *arguments, **options):
        copy(one, *arguments, **options)
        if Path(one).name == ams_program.LIBRARY_MADE.parent.name and Path(one).parent.name == "sweep-blood":
            raise cut

    monkeypatch.setattr(shutil, "copytree", some)
    with pytest.raises(type(cut)):
        ams_program.lend(root, source)
    assert not (root / ams_program.LIBRARY_MADE).exists()


def test_a_loan_waits_for_a_compile_that_holds_the_scripts_lock(tmp_path):
    source, root = _checkout(tmp_path / "source"), _checkout(tmp_path / "root")
    subprocess.run([source / ams_program.BOOTSTRAP], check=True)
    borrower = threading.Thread(target=ams_program.lend, args=(root, source))
    with (source / ams_program.TARGET / ".bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        borrower.start()
        borrower.join(0.3)
        assert borrower.is_alive() and not (root / ams_program.TARGET).exists()
    borrower.join(10)
    assert (root / ams_program.TARGET / "ams").is_file()


def test_the_lock_names_the_compiler_by_bloods_own_packages():
    def entry(url: str, release: str) -> str:
        return f'LockedDep {{ url: "{url}" version: "0.1.0" ref: "refs/tags/v{release}" }}'

    blood, other = "https://github.com/anomalyco/blood.git", "https://example.invalid/other.git"
    assert ams_program.pinned_blood(f"{entry(blood, '1.2.3')} {entry(other, '9.9.9')}") == "1.2.3"
    for lock in ("", entry(other, "1.2.3"), f"{entry(blood, '1.2.3')} {entry(blood, '1.2.4')}"):
        with pytest.raises(ValueError, match="no one release of Blood"):
            ams_program.pinned_blood(lock)
    assert ams_program.pinned_blood((REPO_ROOT / ams_program.PACKAGE_LOCK).read_text(encoding="utf-8"))
