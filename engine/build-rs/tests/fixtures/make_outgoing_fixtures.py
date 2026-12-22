"""Write the fixtures of the ligature outgoing check's driver (`engine/build-rs/src/outgoing.rs`, whose `tests` module runs them) by running the Python it stands beside: every call `engine/test_ligature_outgoing_check.py` makes of `ligature_outgoing_check.validate_ligature_outgoing` over a synthetic spec (`engine/tools/table_gates_parity.py`'s `outgoing_cases`). The calls over the real alphabet are that tool's own to compare.

`outgoing/cases.json` holds, for each call, `label`, the test that makes it; `spec`, the spec dump; `runes`, each ligature's rune file as JSON, which is YAML; `answers`, the canned-answer document, or null for a check the engine settles; and what the Python answered, `refused` as `[exception, bucket, message]` or null, and `counts`, `configurations` and `overlays`.

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_outgoing_fixtures.py` writes the file; with `--check` it writes nothing and exits 1 where the file on disk is not what the Python writes, which `engine/test_table_gates_parity.py` runs.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))

from engine.pipeline import kernel_io  # noqa: E402
from engine.tools import table_gates_parity as parity  # noqa: E402

CASES = HERE / "outgoing" / "cases.json"
FORMAT = "ams-outgoing-fixture/1"


def text() -> str:
    cases = []
    for case in parity.outgoing_cases(alphabet=False):
        came = parity.outgoing_python(case, 1)
        cases.append(
            {
                "label": case.label,
                "spec": kernel_io.spec_bytes(case.spec).decode(),
                "runes": {name: json.dumps(raw) for name, raw in case.raws.items()},
                "answers": None if case.answers is None else kernel_io.outgoing_answers_json(case.answers),
                "refused": came.refused,
                "counts": came.counts,
                "configurations": came.configurations,
                "overlays": came.overlays,
            }
        )
    lines = ",\n".join(json.dumps(case, separators=(",", ":")) for case in cases)
    return f'{{"format":"{FORMAT}","cases":[\n{lines}\n]}}\n'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write nothing; exit 1 where the file is stale")
    options = parser.parse_args()
    written = text()
    if options.check:
        if not CASES.exists() or CASES.read_text() != written:
            print(f"{CASES} is not what the Python writes")
            return 1
        return 0
    CASES.parent.mkdir(exist_ok=True)
    CASES.write_text(written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
