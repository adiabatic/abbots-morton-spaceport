"""Runs engine/test_review_kern_view.mjs, the tests of what the kerning view sends to the review server and undoes (engine/review/static/kern-writes.js), against the server's own code: `engine/test_review_kern_routes.py`'s real server on a port of its own, over a copy of the test alphabet under `tmp_path`."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from contextlib import suppress

import pytest

from engine.review import kern_changes, kern_routes
from engine.test_kern import load, roomy_alphabet
from engine.test_review_autosave import REPO, free_port
from engine.test_review_kern_changes import write_accepted
from engine.test_review_kern_routes import (
    FLIPPED_HALF_PAIR,
    LOOP_FULL,
    REAL_SERVER_CHILD,
    get,
)

# Holds the pass lock as a cycle pass does, until its input ends.
HOLD_LOCK = """
import os, sys
from pathlib import Path
from engine.review import store_lock
with store_lock.hold_flock(Path(sys.argv[1]), blocking=False) as fd:
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    print("held", flush=True)
    sys.stdin.read()
"""


def test_the_view_s_writes_and_undos_against_a_real_server(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed on this machine")
    corpus = tmp_path / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    (corpus / "manifest.json").write_text(
        json.dumps({"generated_at": "2026-11-20T00:00:00Z", "human_unit_ids": []})
    )
    (tmp_path / "engine" / "out" / "build").mkdir(parents=True)
    (tmp_path / "var" / "cycle").mkdir(parents=True)
    (tmp_path / "alphabet").mkdir()
    load(tmp_path / "alphabet", alphabet=roomy_alphabet())
    # The accepted build's one value, which the approvals of the changes from it name.
    write_accepted(tmp_path / kern_changes.SNAPSHOT_HOME, {LOOP_FULL: 1, FLIPPED_HALF_PAIR: 0})
    port = free_port()
    environment = {**os.environ, "PYTHONPATH": str(REPO)}
    server = subprocess.Popen(
        [sys.executable, "-c", REAL_SERVER_CHILD, str(tmp_path), str(port)],
        cwd=REPO,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                if get(port, "/kern")[0] == 200:
                    break
            except OSError:
                pass
            assert server.poll() is None and time.monotonic() < deadline, "the review server did not start"
            time.sleep(0.1)
        tests = subprocess.Popen(
            [node, "--test", str(REPO / "engine" / "test_review_kern_view.mjs")],
            cwd=REPO,
            env={
                **environment,
                "KERN_SERVER": f"http://127.0.0.1:{port}",
                "KERN_PAIRS": json.dumps(["|".join(pair) for pair in (LOOP_FULL, FLIPPED_HALF_PAIR)]),
                "KERN_RUNE": str(tmp_path / "alphabet" / "runes" / "qsNo.yaml"),
                "KERN_ROUTES": kern_routes.__file__,
                "KERN_HOLD": json.dumps(
                    [sys.executable, "-c", HOLD_LOCK, str(tmp_path / "var" / "cycle" / "pass.lock")]
                ),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            output, _ = tests.communicate(timeout=300)
        finally:
            # node runs the test file in a process of its own, which starts the lock's holders; all are in this group.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(tests.pid, signal.SIGKILL)
            tests.wait()
        assert tests.returncode == 0, output
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
