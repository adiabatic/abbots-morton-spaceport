"""How the project's command lines end."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import NoReturn


def end_with(main: Callable[[], int | None]) -> NoReturn:
    """Run a command line's `main` and exit with the status it returns. A program that does not compile or gives no answer ends it on its own message in place of a traceback, since the message is what the reader has to act on: most commands read the checkout's data through the program, so any of them may be the first to meet a source with a mistake in it."""
    from engine.tools.ams_program import BuildError, RunError

    try:
        sys.exit(main())
    except (BuildError, RunError) as error:
        sys.exit(str(error))
