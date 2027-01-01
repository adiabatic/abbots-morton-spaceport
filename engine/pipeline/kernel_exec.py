"""What the tests' runs of the kernel's commands (`engine/fixtures/kernel_runs.py`) and of the program's commands over a spec of their own share: the error a kernel run raises (`KernelRunError`), one dump of each live spec for every run that reads one from a file (`_spec_dump`), and the table as a kern request names it (`_kern_table`). A build and the deep replay start their kernels themselves (`ams build`, `ams replay`)."""

from __future__ import annotations

import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

from engine.pipeline import kernel_io, table
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.table import DecisionTable, JoinTable
from engine.tools import ams_program

# One scratch dump per live spec, keyed on identity. Each entry holds the spec itself so its id cannot be reused while the entry exists. A dump costs about ten milliseconds and a couple of hundred kilobytes, which every run over the spec would otherwise pay. The cap is small because the callers that matter hold one spec, and eviction deletes the dump's directory.
_SPEC_DUMPS: OrderedDict[int, tuple[ResolvedSpec, tempfile.TemporaryDirectory | None, Path]] = OrderedDict()
_SPEC_DUMPS_CAP = 4
_SPEC_DUMPS_LOCK = threading.Lock()


class KernelRunError(ams_program.RunError):
    """A kernel run that exited other than 0 or wrote to standard error."""


def _spec_dump(spec: ResolvedSpec) -> Path:
    """The path of this spec's `spec.json`, dumped once per spec identity per process. Every run over a spec reads the same file, so a caller that runs a hundred of them writes it once. The entry holds the spec so its `id` cannot be reused while the dump stands for it, and holds the `TemporaryDirectory` so eviction removes the file instead of garbage collection."""
    key = id(spec)
    with _SPEC_DUMPS_LOCK:
        held = _SPEC_DUMPS.get(key)
        if held is not None and held[0] is spec:
            _SPEC_DUMPS.move_to_end(key)
            return held[2]
        scratch = tempfile.TemporaryDirectory()
        path = Path(scratch.name) / "spec.json"
        kernel_io.write_spec(spec, path)
        _SPEC_DUMPS[key] = (spec, scratch, path)
        _SPEC_DUMPS.move_to_end(key)
        _evict_spec_dumps()
        return path


def _evict_spec_dumps() -> None:
    while len(_SPEC_DUMPS) > _SPEC_DUMPS_CAP:
        _evicted_key, (_evicted_spec, evicted_scratch, _evicted_path) = _SPEC_DUMPS.popitem(last=False)
        if evicted_scratch is not None:
            evicted_scratch.cleanup()


KernTableInput = tuple[DecisionTable, JoinTable]
"""The table as `_kern_table` takes it: its decision table, of which only the beside lists, the sets and their masks are read, and its join table."""


def _kern_table(joins_path: str, pair: KernTableInput) -> kernel_io.KernTable:
    """The table `pair` as the kern request names it (`kernel_io.KernTable`): the join TSV of its join table at `joins_path`, the labels its windows head lists beside each boundary by key (`table.BESIDE_KEYS`), none for a key the head lacks, the head's sets (`Combinations.sets`), and the head's masks for each key, which run parallel to the labels sorted. The kernel refuses a request whose sets differ from the join TSV's, so a head and a join table of two builds do not meet."""
    decision, _joins = pair
    return kernel_io.KernTable(
        joins=joins_path,
        beside={key: getattr(decision, key) or frozenset() for key in table.BESIDE_KEYS},
        sets=decision.combinations.sets,
        masks={key: decision.combinations.beside.get(key, ()) for key in table.BESIDE_KEYS},
    )
