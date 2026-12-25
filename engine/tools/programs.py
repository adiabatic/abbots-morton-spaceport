"""Which language's programs the tools run: the one reader of `AMS_PROGRAMS`.

Four programs do the work the Python drives: `ams-spec`, `ams-kernel`, `ams-sweep` and `ams-build`. Each exists twice, with one command line and one set of files: as a Blood package (`engine/spec-blood`, `engine/kernel-blood`, `engine/sweep-blood`, `engine/build-blood`) and as a Rust crate (`engine/spec-rs`, `engine/kernel-rs`, `engine/sweep-rs`, `engine/build-rs`). `DEFAULT` names the language that runs while the variable is unset, Blood; `AMS_PROGRAMS=rust` makes every tool build and run the crates, which the packages are compared with (`engine/tools/blood_compare.py`). Any value but the two stops the process with one line. The variable is read once, as this module loads, and a child reads the one it inherits, so a run and everything it starts use one language.

What is made with one language is never taken for current with the other: every key, stamp and green record that covers the crates' sources also names Blood, its version and its packages' sources while the Blood programs run (`blood_build.key_lines`), and carries no line about either language while the Rust ones do. The build under `engine/out/build` and the records beside it are therefore of one language at a time: after a switch the next build makes the tables and fonts again and replaces the other language's, and each gate runs again.

What goes out to other machines is made with the default language, and refuses with the other (`refusal`): the accept, a take of the current snapshot (`engine.review.snapshot take`), and the draft release with its rehearsal. The remake of an accepted snapshot runs the tools of the commit that accepted it without the variable, so that commit's own default, the language its accept ran with, decides (`accept.remake_environment`). The fault kit patches and builds the language it is run with, and keeps each language's controls apart (`engine/tools/fault_kit.py`). The memory series measures either kernel, names Blood in its line and keeps a record for each language, as the deep sweep and the deep replay do (`engine.tools.cycle_paths`). The timings journal is one file, whose readers take the lines of the language they run under (`cycle_timings.of_these_programs`).

The module imports only the standard library, and no other module of the repository, because both conftests reach it (`engine.tools.cycle_paths` says why that matters).
"""

from __future__ import annotations

import os
from collections.abc import Mapping

ENV = "AMS_PROGRAMS"
RUST = "rust"
BLOOD = "blood"
# The language that runs while the environment names none.
DEFAULT = BLOOD
# The name the language goes by in a table's stamp (`run_build.tables_inputs`) and in a line of the timings journal (`cycle_timings`), each of which names it only under Blood.
LABEL = "programs"


def other(language: str) -> str:
    """The language that is not `language`."""
    return RUST if language == BLOOD else BLOOD


def stated(environ: Mapping[str, str]) -> str:
    """The language `environ` asks for, `DEFAULT` when it says nothing. Any value but the two exits, naming both."""
    value = environ.get(ENV, DEFAULT)
    if value not in (RUST, BLOOD):
        raise SystemExit(
            f"{ENV}={value!r} names no set of programs: it takes {DEFAULT}, the default, or {other(DEFAULT)}"
        )
    return value


LANGUAGE = stated(os.environ)


def blood() -> bool:
    """Whether this process runs the Blood programs. It reads the module's attribute at the call, so a test can set it."""
    return LANGUAGE == BLOOD


def compiler(of_blood: bool) -> str:
    """The command that builds the Blood programs or the Rust ones, as an error names it."""
    return "blood" if of_blood else "cargo"


def asking_for(language: str) -> str:
    """What to do to the environment to run `language`'s programs, as a remedy names it."""
    return f"unset {ENV}" if language == DEFAULT else f"set {ENV}={language}"


def refusal(what: str, why: str) -> str | None:
    """The line with which `what`, whose result goes out to other machines, refuses to run while another language's programs than the default's do, for the reason `why`, or None where the default's run."""
    if LANGUAGE == DEFAULT:
        return None
    return f"{what} refuses: {ENV}={LANGUAGE} is set, and {why}; run it with {ENV} unset"
