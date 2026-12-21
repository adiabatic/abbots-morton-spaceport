"""Write the sweep facts' command-line fixtures and their goldens (`engine/build-rs/tests/sweep_facts.rs`), the goldens from the Python the subcommand stands beside, so the expected facts are what `sweep_exec.sweep_facts` writes over the same inputs (`sweep_facts_parity.python_facts`), not only what the crate writes.

The fixtures, under `sweep-facts/`, come from `engine/test_sweep_font.py`'s mini build, with the kern lookup, the ss10 copies and the ss06 cosmetic set: its spec's dump (`spec.json`) and the same spec with no `overlay: isolated` feature and no cosmetic set in its registry (`spec-plain.json`, `plain_spec`), the request's `cosmetic` field (`extras.json`, `sweep_facts_exec.cosmetic_field`), each table configuration's head line (`head-<config>.txt`, its reachable cells and beside lists and no rule, as `engine/test_kern_inventory.py`'s `head_line` writes it) and an empty join table (`joins-<config>.tsv`, which the facts never read), the font the build crate's compile wrote for it (`Senior.otf`), and its kern assignment (`kern-classes.json`). The goldens, under `golden/sweep-facts/`, are the Python's facts: `kerned.json` and `unkerned.json` over the mini build with its kern assignment and with none, `marked.json` with the kern assignment of the glyph chain's `marked` fixture build (`golden/glyph-chain/marked/kern-classes.json`, whose sides hold the kern glyphs that fixture's registry lists) in place of the mini's, `plain.json` over `spec-plain.json`, and `font-only.json` over the font alone, no table and no kern assignment.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_sweep_facts_fixtures.py` builds the mini anew and writes every fixture and golden, the font among them; with `--check` it writes them into a scratch directory over the checked-in `Senior.otf`, whose bytes a recompile need not repeat, and exits 1, naming each file, where they differ from the checked-in ones, which `engine/test_sweep_facts_parity.py` runs.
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

from engine.pipeline import conform, kern, kernel_exec, kernel_io  # noqa: E402
from engine.pipeline import table as table_module  # noqa: E402
from engine.pipeline.model import ResolvedSpec  # noqa: E402
from engine.test_kern_inventory import head_line, write_head  # noqa: E402
from engine.tools import sweep_facts_parity  # noqa: E402
from engine.tools import sweep_facts_exec as exec_  # noqa: E402

FIXTURES = HERE / "sweep-facts"
GOLDEN = HERE.parent / "golden" / "sweep-facts"
STAMP = "sweep-facts-cli"
FONT = "Senior.otf"
MARKED_KERN = HERE.parent / "golden" / "glyph-chain" / "marked" / "kern-classes.json"
# The mini build's table configurations, `engine/test_sweep_font.py`'s `TABLE_CONFIGS`.
CONFIGS = ("default", "ss03", "ss07")


def plain_spec(spec: ResolvedSpec) -> ResolvedSpec:
    """`spec` with neither an `overlay: isolated` feature nor a cosmetic set in its registry, as a pinned spec that predates them reads: the facts then carry no overlay, and each cosmetic configuration, whose features its settlement features (the ones the registry knows) leave out, its renames all the same."""
    features = {tag: info for tag, info in spec.registry.features.items() if info.overlay is None}
    return dataclasses.replace(spec, registry=dataclasses.replace(spec.registry, features=features))


def _mini(base: Path) -> SimpleNamespace:
    """The mini build `engine/test_sweep_font.py`'s `mini` fixture gives, its files under `base`."""
    from engine import test_sweep_font

    class Factory:
        """The one method of pytest's `tmp_path_factory` the `mini` fixture calls."""

        def __init__(self, base: Path) -> None:
            self.base = base
            self.made = 0

        def mktemp(self, name: str) -> Path:
            self.made += 1
            path = self.base / f"{name}{self.made}"
            path.mkdir()
            return path

    return test_sweep_font.mini._get_wrapped_function()(Factory(base))


def write_all(fixtures_root: Path, golden_root: Path, mini: SimpleNamespace, font: Path) -> None:
    """Write every fixture and golden under the two roots, over `mini`, the fixture `engine/test_sweep_font.py`'s `mini` gives, and `font`, the mini font the fixtures hold."""
    fixtures_root.mkdir(parents=True)
    golden_root.mkdir(parents=True)
    shutil.copyfile(font, fixtures_root / FONT)
    kernel_io.write_spec(mini.spec, fixtures_root / "spec.json")
    plain = plain_spec(mini.spec)
    kernel_io.write_spec(plain, fixtures_root / "spec-plain.json")
    (fixtures_root / "extras.json").write_text(
        json.dumps({"cosmetic": exec_.cosmetic_field(mini.spec)}) + "\n"
    )
    shutil.copyfile(Path(mini.font).parent / kern.KERN_CLASSES_JSON, fixtures_root / kern.KERN_CLASSES_JSON)
    tables = {
        config: kernel_exec.build_tables(mini.spec, conform.features_for_config(config)) for config in CONFIGS
    }
    with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-fixture-") as scratch:
        build = Path(scratch) / "build"
        for config, (decision, _joins) in tables.items():
            line = head_line(config, decision, STAMP)
            (fixtures_root / f"head-{config}.txt").write_text(line)
            (fixtures_root / f"joins-{config}.tsv").write_text(table_module.join_tsv(config, ()))
            write_head(build, config, line, STAMP)
        cases = (
            ("kerned", mini.spec, CONFIGS, fixtures_root / FONT, fixtures_root / kern.KERN_CLASSES_JSON),
            ("unkerned", mini.spec, CONFIGS, fixtures_root / FONT, None),
            ("marked", mini.spec, CONFIGS, fixtures_root / FONT, MARKED_KERN),
            ("plain", plain, CONFIGS, fixtures_root / FONT, fixtures_root / kern.KERN_CLASSES_JSON),
            ("font-only", mini.spec, (), fixtures_root / FONT, None),
        )
        for name, spec, configs, case_font, kern_classes in cases:
            side = sweep_facts_parity.python_facts(
                spec, build, configs, STAMP, case_font, kern_classes, Path(scratch) / f"{name}.json"
            )
            (golden_root / f"{name}.json").write_bytes(side.data)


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
    """The files `write_all` writes over `mini` and the checked-in font that differ from the checked-in ones, the goldens' prefixed `golden/`."""
    with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-check-") as scratch:
        fixtures_root, golden_root = Path(scratch) / "fixtures", Path(scratch) / "golden"
        write_all(fixtures_root, golden_root, mini, FIXTURES / FONT)
        return differences(fixtures_root, FIXTURES) + [
            f"golden/{name}" for name in differences(golden_root, GOLDEN)
        ]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write into a scratch directory and compare")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="ams-sweep-facts-mini-") as scratch:
        mini = _mini(Path(scratch))
        if args.check:
            found = check(mini)
            for name in found:
                print(f"differs: {name}")
            sys.exit(1 if found else 0)
        for root in (FIXTURES, GOLDEN):
            if root.exists():
                shutil.rmtree(root)
        write_all(FIXTURES, GOLDEN, mini, Path(mini.font))


if __name__ == "__main__":
    main()
