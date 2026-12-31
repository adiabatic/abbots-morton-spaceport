"""The stop signals a pass, a deep sweep or the fault kit turns into `CycleStopped` while it runs (`stop_signals`), and the exception itself, which a sweep runner also raises when the sweep binary reports that a stop signal ended it (`sweep_run_exec`), in a module that imports nothing from the repo."""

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


@contextlib.contextmanager
def stop_signals() -> Iterator[None]:
    """Turn SIGINT, SIGTERM and SIGHUP into `CycleStopped` for the length of a pass. Every child but the land stays in the cycle's process group, so a signal sent to the group reaches them directly; the land runs in its own session and is waited for (`artifact_cycle._ChildRegistry`). The handler is for a signal that reaches only the driver, such as `kill` on `make`, which passes SIGTERM to its recipe, whose `uv run` passes it on. Without the handler the driver would exit and leave its children running.

    Only the first signal raises and later ones are ignored, because a group signal can arrive more than once (directly, and again as `uv run` forwards it, which it does for every signal but a first SIGINT) and a repeat must not interrupt the cleanup the first started. A signal that was ignored when the pass started stays ignored, so a pass under `nohup` outlives its shell. Only the main thread can install handlers, so on any other thread this installs none. The previous handlers are restored on exit.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    caught: list[int] = []

    def stop(signum: int, _frame) -> None:
        if caught:
            return
        caught.append(signum)
        raise CycleStopped(signum)

    previous = {}
    for signum in STOP_SIGNALS:
        handler = signal.getsignal(signum)
        if handler == signal.SIG_IGN:
            continue
        previous[signum] = signal.SIG_DFL if handler is None else handler
        signal.signal(signum, stop)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
