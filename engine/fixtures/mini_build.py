"""The small build of `engine/build-blood/fixtures/mini-build/` laid out as a run of `ams glyph-chain` reads it, with the chain's request in `chain.json`, for `engine/test_readback_cli.py`.

`lay(directory)` copies the folder's files into `directory` and writes beside them the table as a build leaves it: the head file holding the line of the table the kernel builds over the folder's spec (`engine/build-blood/fixtures/kern-inventory/mini-kernable/head-every-set.txt`), and the windows head stamped `STAMP` over it (`engine/test_kern_inventory.py`'s `write_head`). The package's own tests lay the same table (`write_mini_table` in `engine/build-blood/after_tables_tests.blood`).
"""

from __future__ import annotations

from pathlib import Path

from engine.fixtures import tree_copy

FIXTURES = Path(__file__).resolve().parent.parent / "build-blood" / "fixtures"
FOLDER = FIXTURES / "mini-build"
HEAD_LINE = FIXTURES / "kern-inventory" / "mini-kernable" / "head-every-set.txt"
# The stamp of the sources the request names, which the windows head carries.
STAMP = "kern-inventory-cli"


def lay(directory: Path) -> Path:
    """Copy the build's files into `directory`, which must not exist, with the table beside them, and return `directory`."""
    from engine.test_kern_inventory import write_head

    tree_copy.copytree(FOLDER, directory)
    write_head(directory, HEAD_LINE.read_text(encoding="utf-8"), STAMP)
    return directory
