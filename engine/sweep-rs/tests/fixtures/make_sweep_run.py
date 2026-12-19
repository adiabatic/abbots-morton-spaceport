"""Write into `sweep-run/` beside this file the inputs of the sweep driver's cargo tests that run real units (`engine/sweep-rs/tests/sweep_run.rs`): the mini font `engine/test_sweep_font.py` compiles (`Senior.otf`, with the kern lookup, two ligatures, the ZWNJ lock, the ss10 copies and a cosmetic set), the dump of the spec it was compiled from (`spec.json`, `kernel_io.write_spec`), and the facts file every unit reads for it (`facts.json`, `sweep_exec.sweep_facts` over the font, the minted glyph inventory and the kern assignment).

`engine/test_sweep_run_parity.py` holds `spec.json` and `facts.json` to what `files` writes for the checked-in `Senior.otf`, whose bytes a recompile need not repeat. Run it from the repository root, after a change to it, to the mini fixture or to the facts' format, with `uv run python engine/sweep-rs/tests/fixtures/make_sweep_run.py`; it compiles the font anew and rewrites all three files.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import kernel_io  # noqa: E402
from engine.tools import sweep_exec  # noqa: E402

OUT = HERE / "sweep-run"
FONT = OUT / "Senior.otf"


def files(mini: SimpleNamespace, font: Path) -> dict[str, bytes]:
    """The spec dump and the facts for `font` over `mini`, the fixture `engine/test_sweep_font.py`'s `mini` gives, by name."""
    with tempfile.TemporaryDirectory(prefix="ams-sweep-run-fixture-") as scratch:
        spec = Path(scratch) / "spec.json"
        kernel_io.write_spec(mini.spec, spec)
        facts = sweep_exec.sweep_facts(Path(scratch) / "facts.json", font, mini.spec, mini.glyphs, mini.sides)
        return {"spec.json": spec.read_bytes(), "facts.json": facts.read_bytes()}


class _Factory:
    """The one method of pytest's `tmp_path_factory` the `mini` fixture calls."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.made = 0

    def mktemp(self, name: str) -> Path:
        self.made += 1
        path = self.base / f"{name}{self.made}"
        path.mkdir()
        return path


def main() -> None:
    from engine import test_sweep_font

    with tempfile.TemporaryDirectory(prefix="ams-sweep-run-mini-") as scratch:
        mini = test_sweep_font.mini._get_wrapped_function()(_Factory(Path(scratch)))
        OUT.mkdir(exist_ok=True)
        shutil.copyfile(mini.font, FONT)
        for name, content in files(mini, FONT).items():
            (OUT / name).write_bytes(content)


if __name__ == "__main__":
    main()
