"""`ams explain` and `ams probe` (`engine/build-blood/explain.blood`, `engine/build-blood/probe.blood`) over the live rune files: every text of one and two symbols explains under every acceptance configuration and probes, one report or block a text. No text's output is checked, which every rune edit would move. The packages' own tests hold the reports and the messages over specs of their own (`engine/build-blood/command_line_tests.blood`)."""

from __future__ import annotations

import warnings

import pytest

from engine.fixtures import spec_dumps
from engine.pipeline import labels, spec_load
from engine.tools import ams_program


@pytest.fixture(scope="module")
def texts() -> list[str]:
    """Every text of one and two symbols of the live alphabet (`spec_dumps.spec_alphabet`)."""
    ams_program.ensure_built()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        spec = spec_load.load_spec(
            spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
        )
    alphabet = [f"{ord(symbol):04X}" for symbol in spec_dumps.spec_alphabet(spec)]
    return alphabet + [f"{first}:{second}" for first in alphabet for second in alphabet]


def test_every_short_text_of_the_live_alphabet_explains_and_probes(texts, monkeypatch):
    """Each command loads the checkout its program stands in, so neither is told where one is."""
    monkeypatch.delenv(ams_program.RUNES_ENV, raising=False)
    for config in labels.ACCEPTANCE_CONFIGS:
        features = sorted(labels.features_for_config(config))
        flags = ["--features", ",".join(features)] if features else []
        output = ams_program.output("build", ["explain", *texts, *flags]).decode()
        headers = [line for line in output.split("\n") if line.startswith("sequence ")]
        assert headers == [f"sequence {text}   config {config}" for text in texts], config
    blocks = ams_program.output("build", ["probe", *texts]).decode()
    assert [line for line in blocks.split("\n") if line.startswith("=== window ")] == [
        f"=== window {text} ===" for text in texts
    ]
