"""The parity harness of the kern stage's port to the crate: it runs the Python resolution (`kern.resolve`) and the crate's (`kern.resolve_by_crate`) over the same inputs and holds the two results equal field for field, error text included. It lives only while both resolutions do; when `kern.resolve` becomes the crate call, this module and the fixtures that use it go with the Python bodies.

`resolve_both` is the comparison. It runs `kern.resolve` and then `kern.resolve_by_crate`, and returns what Python returned or raises what Python raised, so a test that calls it reads exactly what `kern.resolve` gives it. When the two disagree it raises `KernParityError` instead, naming the first field that differs. The two agree when:

- both return a `KernResolution` whose every field (`compare`) holds the same items in the same order: each cell's leading and following side with its `mixed` flag (`Side` equality ignores it), the ss10 and cosmetic copies' sources, the realized records, the facing pairs with their sides and their sides' `mixed` flags, values, deciders, configurations and members, and the breaks with their by-reach maps. Deciders compare by their texts in order and as a set, because Python orders two deciders whose texts are equal by set iteration, which is not fixed.
- both raise `kern.KernError` with the same issues in the same order, or `kern.KernInternalError` with the same message.

Any other exception from `kern.resolve` propagates without the crate running.

`checking` replaces `kern.resolve` with `resolve_both` for as long as it is entered, so a test module that enters it for its whole run (`engine/test_kern.py`, `engine/test_kern_glyphs.py`, `engine/test_kern_inventory.py`, `engine/test_fault_kit.py`, `engine/test_readback.py`, `engine/test_sweep_font.py`, `engine/test_review_kern_routes.py`) checks every resolution it makes, the ones `kern.run_stage` and the review server's kern routes make included.

`main` runs both over a build's tables and the whole alphabet, times each, and checks that `kern.kern_tsv` and `kern.classes_document` over the crate's resolution give the bytes of the build's `kern.tsv` and `kern-classes.json`: `uv run python -m engine.pipeline.kern_parity [--tables engine/out/build]`.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import sys
import time
import warnings
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from unittest import mock

from engine.pipeline import kern, kernel_exec
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec

REPO_ROOT = Path(__file__).resolve().parents[2]

Resolve = Callable[..., kern.KernResolution]


class KernParityError(AssertionError):
    """The Python resolution and the crate's disagree."""


def _first_difference(name: str, expected: list, found: list) -> str:
    for position, (left, right) in enumerate(zip(expected, found)):
        if left != right:
            return f"{name}[{position}]: Python has {left!r:.600} where the crate has {right!r:.600}"
    return f"{name}: Python has {len(expected)} items where the crate has {len(found)}"


def _sides(sides: Mapping[CellId, kern.Side]) -> list:
    return [(cell, side, side.mixed) for cell, side in sides.items()]


def _pair(pair: kern.FacingPair) -> tuple:
    return (
        pair.leading,
        pair.leading.mixed,
        pair.following,
        pair.following.mixed,
        pair.by,
        tuple(str(decider) for decider in pair.deciders),
        frozenset(pair.deciders),
        pair.configs,
        pair.members,
    )


def _breaks(breaks: kern.Breaks | None) -> list:
    if breaks is None:
        return [None]
    return [
        ("merged", list(breaks.merged.items())),
        *((reach, list(found.items())) for reach, found in breaks.reached.items()),
        ("ss10_sources", list(breaks.ss10_sources.items())),
        ("realized", list(breaks.realized.items())),
    ]


COMPARED = {
    kern.KernResolution: (
        "leading",
        "following",
        "ss10_sources",
        "pairs",
        "realized",
        "cosmetic_sources",
        "breaks",
    ),
    kern.FacingPair: ("leading", "following", "by", "deciders", "configs", "members"),
    kern.Breaks: ("merged", "reached", "ss10_sources", "realized"),
}
"""The fields `compare` reads of each dataclass. A dataclass with a field this does not name fails the comparison, so a field added later cannot go unchecked."""


def compare(expected: kern.KernResolution, found: kern.KernResolution) -> None:
    """Raise `KernParityError` naming the first field in which the two resolutions differ, as the module docstring lists them."""
    for cls, names in COMPARED.items():
        declared = tuple(item.name for item in dataclasses.fields(cls))
        if declared != names:
            raise KernParityError(f"{cls.__name__} declares {declared}, and the comparison reads {names}")
    for name, left, right in (
        ("leading", _sides(expected.leading), _sides(found.leading)),
        ("following", _sides(expected.following), _sides(found.following)),
        ("ss10_sources", list(expected.ss10_sources.items()), list(found.ss10_sources.items())),
        ("cosmetic_sources", list(expected.cosmetic_sources.items()), list(found.cosmetic_sources.items())),
        ("realized", list(expected.realized.items()), list(found.realized.items())),
        ("pairs", [_pair(pair) for pair in expected.pairs], [_pair(pair) for pair in found.pairs]),
        ("breaks", _breaks(expected.breaks), _breaks(found.breaks)),
    ):
        if left != right:
            raise KernParityError(_first_difference(name, left, right))


def resolve_both(
    python: Resolve,
    spec: ResolvedSpec,
    tables: Mapping[str, object],
    glyphs: Mapping[CellId, GlyphRecord],
    ss10_copies: Mapping[str, str] | None = None,
    *,
    cargo: bool = True,
) -> kern.KernResolution:
    """Run `python` (`kern.resolve`) and `kern.resolve_by_crate` over the same arguments and return or raise what `python` does, as the module docstring says, or raise `KernParityError` when the two disagree."""
    try:
        expected = python(spec, tables, glyphs, ss10_copies, cargo=cargo)
    except (kern.KernError, kern.KernInternalError) as error:
        try:
            kern.resolve_by_crate(spec, tables, glyphs, ss10_copies, cargo=cargo)
        except kern.KernError as found:
            if not isinstance(error, kern.KernError) or found.issues != error.issues:
                raise KernParityError(
                    f"Python raised {error!r:.2000} where the crate raised {found!r:.2000}"
                ) from None
        except kern.KernInternalError as found:
            if not isinstance(error, kern.KernInternalError) or found.args != error.args:
                raise KernParityError(
                    f"Python raised {error!r:.2000} where the crate raised {found!r:.2000}"
                ) from None
        else:
            raise KernParityError(f"Python raised {error!r:.2000} where the crate resolved") from None
        raise error
    try:
        found = kern.resolve_by_crate(spec, tables, glyphs, ss10_copies, cargo=cargo)
    except (kern.KernError, kern.KernInternalError) as error:
        raise KernParityError(f"the crate raised {error!r:.2000} where Python resolved") from None
    compare(expected, found)
    return expected


@contextlib.contextmanager
def checking() -> Iterator[None]:
    """Replace `kern.resolve` with `resolve_both` over the Python resolution while entered, as the module docstring says."""
    python = kern.resolve

    def both(
        spec: ResolvedSpec,
        tables: Mapping[str, object],
        glyphs: Mapping[CellId, GlyphRecord],
        ss10_copies: Mapping[str, str] | None = None,
        *,
        cargo: bool = True,
    ) -> kern.KernResolution:
        return resolve_both(python, spec, tables, glyphs, ss10_copies, cargo=cargo)

    with mock.patch.object(kern, "resolve", both):
        yield


def main(argv: list[str] | None = None) -> None:
    """Resolve the kern records over the tables under a build directory and the whole alphabet, in Python and in the crate, hold the two equal, and check `kern.tsv` and `kern-classes.json` written from the crate's resolution against the build's, as the module docstring says. The cells and the ss10 copies are minted as the kern inventory's command line mints them (`kern_inventory.mint_cells`, `kern_inventory.letter_copies`), which give what the build's driver gives the kern stage without importing the driver (engine/test_build_code_closure.py). Exits 1 when anything differs."""
    from engine.pipeline import conform, kern_inventory, spec_load
    from engine.pipeline import table as table_module

    parser = argparse.ArgumentParser(prog="python -m engine.pipeline.kern_parity", description=main.__doc__)
    parser.add_argument(
        "--tables",
        type=Path,
        default=REPO_ROOT / "engine" / "out" / "build",
        help="the build directory to read the tables, kern.tsv and kern-classes.json from",
    )
    args = parser.parse_args(argv)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        spec = spec_load.load_default_spec()
    tables: dict[str, tuple] = {}
    for config in conform.SETTLEMENT_CONFIGS:
        _stamp, decision = table_module.read_windows_head(args.tables, config, cells_only=True)
        tables[config] = (decision, table_module.read_join_tsv(args.tables / f"joins-{config}.tsv"))
    glyphs = kern_inventory.mint_cells(spec, tables)
    ss10_copies = kern_inventory.letter_copies(spec)

    start = time.perf_counter()
    expected = kern.resolve(spec, tables, glyphs, ss10_copies)
    python_seconds = time.perf_counter() - start
    start = time.perf_counter()
    sources, realized, inputs = kern._crate_inputs(spec, tables, glyphs, ss10_copies)
    prepared = time.perf_counter()
    answer = kernel_exec.resolve_kern(spec, *inputs)
    answered = time.perf_counter()
    found = kern._resolution_of(spec, tables, glyphs, answer, sources, realized)
    decoded = time.perf_counter()
    compare(expected, found)

    differ = []
    tsv = kern.kern_tsv(found)
    if (args.tables / kern.KERN_TSV).read_text(encoding="utf-8") != tsv:
        differ.append(kern.KERN_TSV)
    classes = json.dumps(kern.classes_document(found, glyphs), indent=1) + "\n"
    if (args.tables / kern.KERN_CLASSES_JSON).read_text(encoding="utf-8") != classes:
        differ.append(kern.KERN_CLASSES_JSON)
    print(
        f"kern_parity pairs={len(found.pairs)} leading={len(found.leading)} following={len(found.following)} "
        f"breaks={len(answer.breaks.merged)} python_resolve={python_seconds:.3f}s "
        f"crate_inputs={prepared - start:.3f}s resolve_kern={answered - prepared:.3f}s "
        f"decode={decoded - answered:.3f}s fields=equal"
    )
    if differ:
        print(f"kern_parity: the crate's resolution writes a different {' and '.join(differ)}")
        sys.exit(1)
    print(
        f"kern_parity: {kern.KERN_TSV} and {kern.KERN_CLASSES_JSON} from the crate's resolution match {args.tables}"
    )


if __name__ == "__main__":
    main()
