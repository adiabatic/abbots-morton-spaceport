"""The small build of `engine/build-blood/fixtures/mini-build/` laid out as a run of `ams-build after-tables` or `glyph-chain` reads it, for `engine/test_after_tables_cli.py` and `engine/test_readback_cli.py`.

`lay(directory)` copies the folder's files into `directory` and writes beside them the table as a build leaves it: the head file holding the line of the table the kernel builds over the folder's spec (`engine/build-blood/fixtures/kern-inventory/mini-kernable/head-every-set.txt`), and the windows head stamped `STAMP` over it (`engine/test_kern_inventory.py`'s `write_head`). The package's own tests lay the same table (`write_mini_table` in `engine/build-blood/after_tables_tests.blood`).

`program_runs(scratch)` gives the one run of `after-tables` over the laid build, its inputs and outputs in one folder, in the form of `engine/fixtures/program_runs.py`, for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from engine.fixtures import tree_copy
from engine.fixtures.program_runs import AT, ProgramRun

FIXTURES = Path(__file__).resolve().parent.parent / "build-blood" / "fixtures"
FOLDER = FIXTURES / "mini-build"
HEAD_LINE = FIXTURES / "kern-inventory" / "mini-kernable" / "head-every-set.txt"
# The stamp of the sources the request names, which the windows head carries.
STAMP = "kern-inventory-cli"
# What an answer's phases measure, kept as 0 where `make blood-compare` compares two answers.
MASKS = ("seconds", "resident", "footprint")


def lay(directory: Path) -> Path:
    """Copy the build's files into `directory`, which must not exist, with the table beside them, and return `directory`."""
    from engine.test_kern_inventory import write_head

    tree_copy.copytree(FOLDER, directory)
    write_head(directory, HEAD_LINE.read_text(encoding="utf-8"), STAMP)
    return directory


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The run of `after-tables` over the laid build, which reads and writes in its own folder. `scratch` holds the build while it is laid."""
    with tempfile.TemporaryDirectory(dir=scratch) as folder:
        laid = lay(Path(folder) / "mini-build")
        files = {
            path.relative_to(laid).as_posix(): path.read_bytes()
            for path in sorted(laid.rglob("*"))
            if path.is_file()
        }
    request = files["request.json"].replace(b"@IN@", AT.encode()).replace(b"@OUT@", AT.encode())
    return [
        ProgramRun(
            name="build-blood/fixtures/mini-build/after-tables",
            program="ams-build",
            arguments=("after-tables", f"{AT}/spec.json", f"{AT}/request.json"),
            input="",
            goes_on=False,
            files={**files, "request.json": request},
            made={},
            expect={},
            masks=MASKS,
        )
    ]
