"""The stop signals a pass, the fault kit or a run of the program (`ams_program.run`) turns into `CycleStopped` while it goes (`stop_signals`), and the exception itself, in a module that imports nothing from the repo."""

from __future__ import annotations

import contextlib
import signal
import threading
from collections.abc import Iterator

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class CycleStopped(KeyboardInterrupt):
    """A stop signal the pass caught, raised in the main thread wherever it was waiting, so `artifact_cycle._run_cycle` handles it as it handles a Ctrl-C: terminate and reap every child, then write the interrupted summary naming the signal. It subclasses KeyboardInterrupt so that no `except Exception` catches it."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


class _Stop:
    """The handler `stop_signals` installs, a class of its own so that a block inside another knows it."""

    def __init__(self) -> None:
        self._caught = False

    def __call__(self, signum: int, _frame: object) -> None:
        if self._caught:
            return
        self._caught = True
        raise CycleStopped(signum)


@contextlib.contextmanager
def stop_signals() -> Iterator[None]:
    """Turn SIGINT, SIGTERM and SIGHUP into `CycleStopped` for the length of the block, a pass's say. Every child but the land stays in the cycle's process group, so a signal sent to the group reaches them directly; the land runs in its own session and is waited for (`artifact_cycle._ChildRegistry`). The handler is for a signal that reaches only the driver, such as `kill` on `make`, which passes SIGTERM to its recipe, whose `uv run` passes it on. Without the handler the driver would exit and leave its children running.

    Only the first signal raises and later ones are ignored, because a group signal can arrive more than once (directly, and again as `uv run` forwards it, which it does for every signal but a first SIGINT) and a repeat must not interrupt the cleanup the first started. A signal that was ignored when the block started stays ignored, so a pass under `nohup` outlives its shell. A block inside another, such as a run of the program that a pass waits for, leaves the outer one's handler in place, so that what the pass caught in it is the pass's first. Any other handler is taken over for the length of the block, such as the one a detached pass starts under (`cycle_control.run`). Only the main thread can install handlers, so on any other thread this installs none. The previous handlers are restored on exit.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    stop = _Stop()
    previous = {}
    for signum in STOP_SIGNALS:
        handler = signal.getsignal(signum)
        if handler == signal.SIG_IGN or isinstance(handler, _Stop):
            continue
        previous[signum] = signal.SIG_DFL if handler is None else handler
        signal.signal(signum, stop)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
