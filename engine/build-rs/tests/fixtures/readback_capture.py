"""A pytest plugin that records every `readback.verify_font` call a test makes, for the read-back fixtures (`make_readback_fixtures.py --capture`): under the directory `READBACK_CAPTURE` names, one directory per call holding the font, the Bold beside it if any, the plan as `ams-emit-plan/1` (`engine/tools/readback_parity.py`'s `plan_text`), the request `ams-build readback` takes over them, `meta.json` (the test, the module constants in force, and the exception Python raised, if any), and `summary.json`, the text `run_build` would write to `readback_summary.json`.

Run it through the fixture writer, which names the tests it runs; a call's directory is named for the process and the call's order in it.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
from pathlib import Path

_calls = itertools.count()


def pytest_configure(config) -> None:
    from engine.pipeline import readback
    from engine.tools import readback_parity

    out = Path(os.environ["READBACK_CAPTURE"])
    original = readback.verify_font

    def capturing(font_path, plan, cursive, kern=None, variation_sequences=None, bold_path=None):
        case = out / f"{os.getpid()}-{next(_calls):04d}"
        case.mkdir(parents=True)
        shutil.copy(font_path, case / "font.otf")
        if bold_path is not None:
            shutil.copy(bold_path, case / "bold.otf")
        (case / "plan.json").write_text(readback_parity.plan_text(plan, cursive, kern))
        variation = [
            [selector, [[base, glyph] for base, glyph in mapping.items()]]
            for selector, mapping in (variation_sequences or {}).items()
        ]
        (case / "request.json").write_text(
            json.dumps(
                {
                    "format": "ams-readback/1",
                    "font": str(case / "font.otf"),
                    "bold": None if bold_path is None else str(case / "bold.otf"),
                    "plan": str(case / "plan.json"),
                    "variation_sequences": variation,
                    "coverage": None,
                }
            )
        )
        meta = {
            "test": os.environ.get("PYTEST_CURRENT_TEST", "")
            .removesuffix(" (call)")
            .removesuffix(" (setup)"),
            "floor": readback.SUBTABLE_OFFSET_HEADROOM_FLOOR,
            "max": readback.MAX_DIVERGENCES,
            "font": str(font_path),
            "error": None,
        }
        try:
            report = original(
                font_path,
                plan,
                cursive,
                kern=kern,
                variation_sequences=variation_sequences,
                bold_path=bold_path,
            )
        except Exception as error:
            meta["error"] = f"{type(error).__name__}: {error}"
            (case / "meta.json").write_text(json.dumps(meta))
            raise
        (case / "meta.json").write_text(json.dumps(meta))
        written = {**report, "font": str(case / "font.otf")}
        (case / "summary.json").write_text(json.dumps(written, indent=2) + "\n")
        return report

    readback.verify_font = capturing
