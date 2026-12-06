"""The parity harness of the kern inventory's port to the crate: it builds the inventory in Python (`kern_inventory.find_witnesses` and `kern_inventory.inventory_document`) and in the crate (`kern_inventory.inventory_by_crate`) over the same inputs and holds the two equal: the document's bytes, the counts the build's timing line reports, and any `KernInventoryError` message. It lives only while both builds do; when `kern_inventory.write_inventory` takes the crate's document, this module and the fixtures and tests that use it go with the Python ladder.

`compare` is the comparison. It runs the Python ladder over `glyph_settle` of the settle it is handed, as `write_inventory` does, through a recorder that keeps every answer by configuration and text, and lays out the Python document over the write-out's configurations (the tables', then the overlay's) and a stamp. It then runs the crate over the same inputs, settling from the recorded answers with any text they lack an error (`kernel_io.settle_answers_json`), or through the kernel itself with `kernel`. The two agree when:

- both build a document, the bytes `json.dumps(document, ensure_ascii=False, separators=(",", ":"))` and a newline give are the crate's, and so are the texts, the facing pairs, the texts settled (each batch the ladder asks, as `write_inventory` counts them) and the facing pairs each step witnessed (`Witnesses.sources`);
- both raise `KernInventoryError` with the same message, in the ladder or in the document;
- or the Python document raises another exception and the crate fails its run.

It returns what `find_witnesses` returned or raises what it raised, so a test that calls it reads exactly what `find_witnesses` gives it, and when the two disagree it raises `InventoryParityError` instead, naming the first byte or count that differs. The crate's process runs through the kernel runner as the module first found it (`_REAPED`), so a test that counts the kernel's spawns counts only its own.

`checking` replaces `kern_inventory.find_witnesses` with `compare` for as long as it is entered, so a test module that enters it for its whole run (`engine/test_kern_inventory.py`) checks every ladder it runs, the ones `write_inventory` runs included. A spec with kern glyphs is refused there, because `write_inventory` hands `find_witnesses` a settle `glyph_settle` already wraps; `compare` itself takes the settle under the wrapper (`engine/test_inventory_parity.py`).

`main` runs both over a build's tables and the whole alphabet, settling through the kernel, times each, and checks the crate's bytes against a file the standalone command wrote, when given: `uv run python -m engine.pipeline.inventory_parity [--tables engine/out/build] [--against PATH]`.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
import warnings
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from unittest import mock

from engine.pipeline import kern, kern_inventory, kernel_exec, kernel_io
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec

REPO_ROOT = Path(__file__).resolve().parents[2]
HARNESS_STAMP = {"tables": "parity-tables", "manual": "parity-manual"}
"""The stamp both documents carry when the caller names none."""
_REAPED = kernel_exec._run_kernel_reaped


class InventoryParityError(AssertionError):
    """The Python inventory and the crate's disagree."""


class _Recorder:
    """A settle that hands every batch to `settle` and keeps each answer by configuration and text."""

    def __init__(self, settle: kern_inventory.Settle) -> None:
        self.settle = settle
        self.answers: dict[tuple[str, tuple[int, ...]], list[kern_inventory.Slot] | None] = {}

    def __call__(
        self, texts: Sequence[tuple[int, ...]], config: str
    ) -> list[list[kern_inventory.Slot] | None]:
        found = self.settle(texts, config)
        for text, slots in zip(texts, found):
            self.answers[(config, tuple(text))] = None if slots is None else list(slots)
        return found

    def entries(self) -> list[kernel_io.SettleAnswer]:
        return [(config, text, slots) for (config, text), slots in self.answers.items()]


def _first_difference(expected: bytes, found: bytes) -> str:
    for offset, (left, right) in enumerate(zip(expected, found)):
        if left != right:
            start = max(0, offset - 160)
            return (
                f"the documents differ at byte {offset}: Python has {expected[start : offset + 160]!r} "
                f"where the crate has {found[start : offset + 160]!r}"
            )
    return f"Python's document has {len(expected)} bytes where the crate's has {len(found)}"


def _crate(
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    cell_glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
    stamp: Mapping[str, str],
    words: Sequence[tuple[int, ...]],
    marks: Mapping[str, int],
    answers: list[kernel_io.SettleAnswer] | None,
) -> tuple[bytes, kern_inventory.InventoryOutcome] | BaseException:
    """The crate's document and outcome, or the exception its build raised."""
    try:
        with mock.patch.object(kernel_exec, "_run_kernel_reaped", _REAPED):
            return kern_inventory.inventory_by_crate(
                spec,
                tables,
                cell_glyphs,
                ss10_copies,
                stamp,
                words,
                marks,
                answers=answers,
                unlisted="error",
            )
    except (
        kern_inventory.KernInventoryError,
        kern.KernError,
        kern.KernInternalError,
        kernel_exec.KernelRunError,
    ) as error:
        return error


def compare(
    spec: ResolvedSpec,
    resolution: kern.KernResolution,
    tables: Mapping[str, object],
    cell_glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None,
    words: Sequence[tuple[int, ...]],
    settle: kern_inventory.Settle,
    marks: Mapping[str, int] | None = None,
    *,
    kernel: bool = False,
    stamp: Mapping[str, str] = HARNESS_STAMP,
    find=None,
) -> kern_inventory.Witnesses:
    """Build the inventory in Python with `find` (`kern_inventory.find_witnesses`) over `glyph_settle` of `settle`, and in the crate, and return or raise what `find` does, as the module docstring says, or raise `InventoryParityError` when the two disagree. `settle` knows letters and boundaries alone, as the kernel does; with `kernel` the crate settles through its own walks instead of the recorded answers."""
    find = find or kern_inventory.find_witnesses
    given = dict(marks or {})
    recorder = _Recorder(settle)
    run = kern_inventory.glyph_settle(spec, recorder, given)
    counted = [0]

    def counting(texts: Sequence[tuple[int, ...]], config: str) -> list[list[kern_inventory.Slot] | None]:
        counted[0] += len(texts)
        return run(texts, config)

    configs = list(dict.fromkeys([*tables, *kern.overlay_configs(spec)]))
    witnesses: kern_inventory.Witnesses | None = None
    raised: kern_inventory.KernInventoryError | None = None
    expected: bytes | None = None
    document_error: Exception | None = None
    try:
        witnesses = find(spec, resolution, tables, cell_glyphs, ss10_copies, words, counting, marks)
    except kern_inventory.KernInventoryError as error:
        raised = error
    if witnesses is not None:
        try:
            document = kern_inventory.inventory_document(
                spec, resolution, cell_glyphs, witnesses, stamp, configs, given
            )
            expected = (json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
        except kern_inventory.KernInventoryError as error:
            raised = error
        except Exception as error:
            document_error = error
    found = _crate(
        spec,
        tables,
        cell_glyphs,
        ss10_copies,
        stamp,
        words,
        given,
        None if kernel else recorder.entries(),
    )
    if raised is not None:
        if not isinstance(found, kern_inventory.KernInventoryError) or str(found) != str(raised):
            raise InventoryParityError(f"Python raised {raised!r:.2000} where the crate gave {found!r:.2000}")
        if witnesses is None:
            raise raised
        return witnesses
    if document_error is not None:
        if not isinstance(found, kernel_exec.KernelRunError):
            raise InventoryParityError(
                f"Python's document raised {document_error!r:.2000} where the crate gave {found!r:.2000}"
            )
        assert witnesses is not None
        return witnesses
    if isinstance(found, BaseException):
        raise InventoryParityError(f"the crate raised {found!r:.2000} where Python built the inventory")
    assert witnesses is not None and expected is not None
    document, outcome = found
    if document != expected:
        raise InventoryParityError(_first_difference(expected, document))
    python = (len(witnesses.texts), len(resolution.pairs), counted[0], witnesses.sources())
    crate = (outcome.texts, outcome.pairs, outcome.settled, dict(outcome.sources))
    if python != crate:
        raise InventoryParityError(
            f"Python counts (texts, pairs, settled, sources) {python} where the crate counts {crate}"
        )
    return witnesses


@contextlib.contextmanager
def checking() -> Iterator[None]:
    """Replace `kern_inventory.find_witnesses` with `compare` over the Python ladder while entered, as the module docstring says."""
    python = kern_inventory.find_witnesses

    def both(
        spec: ResolvedSpec,
        resolution: kern.KernResolution,
        tables: Mapping[str, object],
        cell_glyphs: Mapping[CellId, GlyphRecord],
        ss10_copies: Mapping[str, str] | None,
        words: Sequence[tuple[int, ...]],
        settle: kern_inventory.Settle,
        marks: Mapping[str, int] | None = None,
    ) -> kern_inventory.Witnesses:
        if spec.kern_glyphs:
            raise InventoryParityError(
                "the parity fixture checks a ladder over a spec with kern glyphs only through `compare`, handed the settle under `glyph_settle`"
            )
        return compare(spec, resolution, tables, cell_glyphs, ss10_copies, words, settle, marks, find=python)

    with mock.patch.object(kern_inventory, "find_witnesses", both):
        yield


def main(argv: list[str] | None = None) -> None:
    """Build the inventory over the tables under a build directory and the whole alphabet, in Python and in the crate, both settling through the kernel, hold the two equal, and check the crate's bytes against `--against`, a file `uv run python -m engine.pipeline.kern_inventory --out` wrote over the same tables, as the module docstring says. The cells and the copies are minted as that command mints them (`kern_inventory.mint_cells`, `kern_inventory.letter_copies`), and the stamp is the tables' own. Exits 1 when anything differs."""
    from engine.pipeline import conform, spec_load
    from engine.pipeline import table as table_module

    parser = argparse.ArgumentParser(
        prog="python -m engine.pipeline.inventory_parity", description=main.__doc__
    )
    parser.add_argument(
        "--tables",
        type=Path,
        default=REPO_ROOT / "engine" / "out" / "build",
        help="the build directory to read the tables from",
    )
    parser.add_argument("--against", type=Path, help="a kern-inventory.json the standalone command wrote")
    args = parser.parse_args(argv)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = spec_load.load_default_spec()
    tables: dict[str, tuple] = {}
    inputs: str | None = None
    for config in conform.SETTLEMENT_CONFIGS:
        stamp, decision = table_module.read_windows_head(args.tables, config, cells_only=True)
        inputs = inputs or stamp
        tables[config] = (decision, table_module.read_join_tsv(args.tables / f"joins-{config}.tsv"))
    assert inputs is not None
    cell_glyphs = kern_inventory.mint_cells(spec, tables)
    copies = kern_inventory.letter_copies(spec)
    resolution = kern.resolve(spec, tables, cell_glyphs, copies)
    pages = kern_inventory.read_manual_pages()
    stamp = kern_inventory.inventory_stamp(inputs, pages)
    marks = kern_inventory.glyph_codepoints(spec)
    letters = [rune.codepoint for rune in spec.runes.values() if rune.codepoint is not None]
    words = kern_inventory.manual_words(pages, letters, marks.values())
    configs = list(dict.fromkeys([*tables, *kern.overlay_configs(spec)]))

    run = kern_inventory.glyph_settle(spec, kern_inventory.kernel_settle(spec), marks)
    counted = [0]

    def counting(texts: Sequence[tuple[int, ...]], config: str) -> list[list[kern_inventory.Slot] | None]:
        counted[0] += len(texts)
        return run(texts, config)

    start = time.perf_counter()
    witnesses = kern_inventory.find_witnesses(
        spec, resolution, tables, cell_glyphs, copies, words, counting, marks
    )
    found = time.perf_counter()
    document = kern_inventory.inventory_document(
        spec, resolution, cell_glyphs, witnesses, stamp, configs, marks
    )
    expected = (json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    python_find, python_document = found - start, time.perf_counter() - found

    _sources, _realized, request_inputs = kern._crate_inputs(spec, tables, cell_glyphs, copies)
    request_bytes = len(
        kernel_io.kern_request_bytes(
            spec,
            request_inputs[0],
            request_inputs[1],
            [
                (config, f"/dev/fd/{number + 10}", kernel_exec._beside(decision))
                for number, (config, _rows, decision) in enumerate(request_inputs[2])
            ],
            request_inputs[3],
            kernel_io.inventory_section(words, marks, stamp),
        )
    )
    start = time.perf_counter()
    crate, outcome = kern_inventory.inventory_by_crate(spec, tables, cell_glyphs, copies, stamp, words, marks)
    crate_seconds = time.perf_counter() - start

    differ = []
    if crate != expected:
        differ.append(_first_difference(expected, crate))
    python = (len(witnesses.texts), len(resolution.pairs), counted[0], witnesses.sources())
    counts = (outcome.texts, outcome.pairs, outcome.settled, dict(outcome.sources))
    if python != counts:
        differ.append(
            f"Python counts (texts, pairs, settled, sources) {python} where the crate counts {counts}"
        )
    if args.against is not None and args.against.read_bytes() != crate:
        differ.append(f"the crate's document differs from {args.against}")
    print(
        f"inventory_parity pairs={outcome.pairs} texts={outcome.texts} settled={outcome.settled} "
        f"document_bytes={len(crate)} request_bytes={request_bytes} "
        f"python_find_witnesses={python_find:.3f}s python_inventory_document={python_document:.3f}s "
        f"crate_inventory={crate_seconds:.3f}s {outcome.tokens()}"
    )
    if differ:
        for line in differ:
            print(f"inventory_parity: {line}")
        sys.exit(1)
    print(
        "inventory_parity: the crate's document is Python's byte for byte"
        + (f" and {args.against}'s" if args.against is not None else "")
    )


if __name__ == "__main__":
    main()
