"""Write the sweep facts' command-line fixtures (`engine/build-rs/tests/sweep_facts.rs`) under `sweep-facts/` beside this file, from `engine/test_sweep_boundary.py`'s mini build (`build_mini`), with the kern lookup, the ss10 copies and the ss06 cosmetic set: its spec's dump (`spec.json`) and the same spec with no `overlay: isolated` feature and no cosmetic set in its registry (`spec-plain.json`, `plain_spec`), the request's `cosmetic` field (`extras.json`, `sweep_facts_exec.cosmetic_field`), each table configuration's head line (`head-<config>.txt`, its reachable cells and beside lists and no rule, as the kern inventory's tests write one: `head_line` in `engine/test_kern_inventory.py`) and an empty join table (`joins-<config>.tsv`, which the facts never read), the font the build crate's compile wrote for it (`Senior.otf`), and its kern assignment (`kern-classes.json`).

The goldens under `golden/sweep-facts/` are the crate test's own, which it writes again under its bless mode (its module doc says how).

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_sweep_facts_fixtures.py` builds the mini anew and writes every fixture, the font among them; with `--check` it writes them into a scratch directory over the checked-in `Senior.otf`, whose bytes a recompile need not repeat, and exits 1, naming each file, where they differ from the checked-in ones, which `engine/test_sweep_boundary.py` runs.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import kern, kernel_io  # noqa: E402
from engine.pipeline import table as table_module  # noqa: E402
from engine.pipeline.model import ResolvedSpec  # noqa: E402
from engine.test_kern_inventory import head_line  # noqa: E402
from engine.tools import sweep_facts_exec as exec_  # noqa: E402

FIXTURES = HERE / "sweep-facts"
STAMP = "sweep-facts-cli"
FONT = "Senior.otf"
# The mini build's table configurations, `engine/test_sweep_boundary.py`'s `TABLE_CONFIGS`.
CONFIGS = ("default", "ss03", "ss07")


def plain_spec(spec: ResolvedSpec) -> ResolvedSpec:
    """`spec` with neither an `overlay: isolated` feature nor a cosmetic set in its registry, as a pinned spec that predates them reads: the facts then carry no overlay, and each cosmetic configuration, whose features its settlement features (the ones the registry knows) leave out, its renames all the same."""
    features = {tag: info for tag, info in spec.registry.features.items() if info.overlay is None}
    return dataclasses.replace(spec, registry=dataclasses.replace(spec.registry, features=features))


def write_all(fixtures_root: Path, mini: SimpleNamespace, font: Path) -> None:
    """Write every fixture under `fixtures_root` over `mini`, `engine/test_sweep_boundary.py`'s `build_mini`, and `font`, the mini font the fixtures hold."""
    fixtures_root.mkdir(parents=True)
    shutil.copyfile(font, fixtures_root / FONT)
    kernel_io.write_spec(mini.spec, fixtures_root / "spec.json")
    kernel_io.write_spec(plain_spec(mini.spec), fixtures_root / "spec-plain.json")
    (fixtures_root / "extras.json").write_text(
        json.dumps({"cosmetic": exec_.cosmetic_field(mini.spec)}) + "\n"
    )
    shutil.copyfile(mini.kern_classes, fixtures_root / kern.KERN_CLASSES_JSON)
    for config in CONFIGS:
        decision, _joins = mini.tables[config]
        (fixtures_root / f"head-{config}.txt").write_text(head_line(config, decision, STAMP))
        (fixtures_root / f"joins-{config}.tsv").write_text(table_module.join_tsv(config, ()))


def differences(left: Path, right: Path) -> list[str]:
    """The files under either root that the other lacks or holds otherwise."""
    names = {path.relative_to(left) for path in left.rglob("*") if path.is_file()} | {
        path.relative_to(right) for path in right.rglob("*") if path.is_file()
    }
    return sorted(
        str(name)
        for name in names
        if not (left / name).is_file()
        or not (right / name).is_file()
        or (left / name).read_bytes() != (right / name).read_bytes()
    )


def check(mini: SimpleNamespace) -> list[str]:
    """The files `write_all` writes over `mini` and the checked-in font that differ from the checked-in ones."""
    with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-check-") as scratch:
        fixtures_root = Path(scratch) / "fixtures"
        write_all(fixtures_root, mini, FIXTURES / FONT)
        return differences(fixtures_root, FIXTURES)


def main(argv: list[str] | None = None) -> None:
    from engine.test_sweep_boundary import build_mini

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write into a scratch directory and compare")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-mini-") as scratch:
        mini = build_mini(Path(scratch) / "mini")
        if args.check:
            found = check(mini)
            for name in found:
                print(f"differs: {name}")
            sys.exit(1 if found else 0)
        if FIXTURES.exists():
            shutil.rmtree(FIXTURES)
        write_all(FIXTURES, mini, Path(mini.font))


if __name__ == "__main__":
    main()
