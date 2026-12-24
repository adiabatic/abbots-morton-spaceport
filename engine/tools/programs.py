"""Which language's programs the tools run: the one reader of `AMS_PROGRAMS`.

Four programs do the work the Python drives: `ams-spec`, `ams-kernel`, `ams-sweep` and `ams-build`. Each exists twice, with one command line and one set of files: as a Rust crate (`engine/spec-rs`, `engine/kernel-rs`, `engine/sweep-rs`, `engine/build-rs`) and as a Blood package (`engine/spec-blood`, `engine/kernel-blood`, `engine/sweep-blood`, `engine/build-blood`). `AMS_PROGRAMS=blood` makes every tool build and run the packages; `AMS_PROGRAMS=rust`, or no such variable, the crates. Any other value stops the process with one line. The variable is read once, as this module loads, and a child reads the one it inherits, so a run and everything it starts use one language.

What is made under one setting is never taken for current under the other: every key, stamp and green record that covers the crates' sources also names Blood, its version and its packages' sources while it is set (`blood_build.key_lines`), and carries no line about either language while it is not. The build under `engine/out/build` and the records beside it are therefore of one language at a time: after a switch the next build makes the tables and fonts again and replaces the other language's, and each gate runs again.

The commands whose results go out to other machines, or that patch the crates, refuse under Blood (`refusal`): the accept, a take of the current snapshot (`engine.review.snapshot take`), the draft release and the fault kit. The memory series measures either kernel, names Blood in its line and keeps a record for each language, as the deep sweep and the deep replay do (`engine.tools.cycle_paths`). The timings journal is one file, whose readers take the lines of the language they run under (`cycle_timings.of_these_programs`).

The module imports only the standard library, and no other module of the repository, because both conftests reach it (`engine.tools.cycle_paths` says why that matters).
"""

from __future__ import annotations

import os
from collections.abc import Mapping

ENV = "AMS_PROGRAMS"
RUST = "rust"
BLOOD = "blood"
# The name the language goes by in a table's stamp (`run_build.tables_inputs`) and in a line of the timings journal (`cycle_timings`), each of which names it only under Blood.
LABEL = "programs"


def stated(environ: Mapping[str, str]) -> str:
    """The language `environ` asks for, `RUST` when it says nothing. Any value but the two exits, naming both."""
    value = environ.get(ENV, RUST)
    if value not in (RUST, BLOOD):
        raise SystemExit(
            f"{ENV}={value!r} names no set of programs: it takes {RUST}, the default, or {BLOOD}"
        )
    return value


LANGUAGE = stated(os.environ)


def blood() -> bool:
    """Whether this process runs the Blood programs. It reads the module's attribute at the call, so a test can set it."""
    return LANGUAGE == BLOOD


def compiler(of_blood: bool) -> str:
    """The command that builds the Blood programs or the Rust ones, as an error names it."""
    return "blood" if of_blood else "cargo"


def refusal(what: str, why: str) -> str | None:
    """The line with which `what` refuses to run under Blood, for the reason `why`, or None where the Rust programs run."""
    if not blood():
        return None
    return f"{what} refuses: {ENV}={BLOOD} is set, and {why}; run it with {ENV} unset"
