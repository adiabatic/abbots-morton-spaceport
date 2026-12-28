"""Whole runs of the sweep driver, `ams-sweep sweep-run` with real `sweep-font` units, over the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`), and what HarfBuzz shapes with that build's fonts.

The build is made once a run (`build_once`), and `sweep_mini_fonts` is the folder of its fonts, which `engine/test_shaper.py` reads too. Each run of `sweep_cases.runs` is held to what its perturbation is for (`EXPECTED`): the build as built passes in every mode, and each fault in the facts or the font shows the kinds of divergence it makes, in the configurations that can show it, with an exemplar that shows it. The texts each configuration shaped are counted apart from the driver (`sweep_run_exec.expected_texts`), and the targeted mode's rules apart from it too (`deep_sweep.targeted_rule` over the table's head). Since the build binary and the sweep binary share the kernel and the sweep package, a clean sweep of the build is self-consistency; the tests that shape hand-written texts through uharfbuzz (`Shaper`) hold the fonts to hand-written glyph names and advances.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.fixtures import program_runs, sweep_cases
from engine.pipeline import conform
from engine.test_sweep_boundary import build_mini_spec, leaky_spec
from engine.test_sweep_boundary import one_driver  # noqa: F401 (`one_driver` is a fixture)

PEA, TEA, DAY, MAY, IT, OY, UTTER = "\ue650", "\ue652", "\ue653", "\ue665", "\ue670", "\ue679", "\ue67a"
ZWNJ = "\u200c"
# The configurations of the conform and deep modes, and those of them that are not the overlay's.
CONFIGS = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07", "ss10", "ss06", "ss06+ss07")
UNDER_SETTLEMENT = tuple(config for config in CONFIGS if config != "ss10")
# What each run of the conform and deep modes is for: the kinds of divergence each configuration shows, by hand from the fault. A configuration it leaves out shows none.
EXPECTED: dict[str, dict[str, set[str]]] = {
    "conform-built": {},
    "deep-built": {},
    # The misnamed ·Tea cell is no glyph the font shapes, in every configuration that settles ·Tea; the overlay shapes ·Tea's ss10 copy.
    "conform-misnamed": dict.fromkeys(UNDER_SETTLEMENT, {"name"}),
    # Every join is a pixel apart wherever letters join; the overlay joins nothing.
    "conform-shifted": dict.fromkeys(UNDER_SETTLEMENT, {"gap"}),
    "deep-shifted": dict.fromkeys(UNDER_SETTLEMENT, {"gap"}),
    # The font kerns where the facts say a kern of zero, the overlay's copies too, and the kern it puts across a ZWNJ is not taken off, so a text shaped whole and split at the ZWNJ differ.
    "conform-zeroed": {**dict.fromkeys(UNDER_SETTLEMENT, {"kern", "split"}), "ss10": {"overlay-position"}},
    # With no leading side no pair of glyphs has a facing pair of sides, and the kern across a ZWNJ is not taken off.
    "conform-unled": {**dict.fromkeys(UNDER_SETTLEMENT, {"kern-side", "split"}), "ss10": {"kern-side"}},
    # With no kern assignment no kerned advance is checked, so no kern divergence shows, but the font's kerning still moves the overlay's copies, and the kern across a ZWNJ is not taken off.
    "conform-unkerned": {**dict.fromkeys(UNDER_SETTLEMENT, {"split"}), "ss10": {"overlay-position"}},
    # Only the cosmetic configurations rename a copy.
    "conform-renamed": {"ss06": {"name"}, "ss06+ss07": {"name"}},
    # A letter before a space doubles, so a text holds one glyph more whole than split at the space.
    "conform-doubled": {
        **dict.fromkeys(UNDER_SETTLEMENT, {"split-length", "length", "kern-side"}),
        "ss10": {"split-length", "length"},
    },
    # Under the overlay alone, ·Pea's copy turns into ·Tea's before a space.
    "conform-swapped": {"ss10": {"split", "name"}},
}


@pytest.fixture(scope="session")
def sweep_mini(build_once) -> Path:
    """The session build `sweep-mini` (`sweep_cases.build_into`), made once a run."""
    return build_once(sweep_cases.NAME, sweep_cases.build_into)


@pytest.fixture(scope="session")
def sweep_mini_fonts(sweep_mini) -> Path:
    """The folder that holds the session build's fonts, `mini/*.otf` and `leaky/*.otf`, beside its other files."""
    return sweep_mini


# The targeted mode's runs, whose expectations `test_the_targeted_sweep_over_the_mini_build_shapes_the_texts_of_its_rules` states.
TARGETED = ("targeted-built", "targeted-shifted")


def _swept(sweep_mini: Path, name: str, at: Path) -> tuple[dict, dict, dict]:
    """Lay the run `name` of `sweep_cases.runs` in `at` and run the driver over it: its request, its answer, and the summary file it wrote."""
    from engine.tools import sweep_binary, sweep_run_exec

    (run,) = [run for run in sweep_cases.runs(sweep_mini) if run.name == f"{sweep_cases.NAME}/{name}"]
    program_runs.lay(run, at, sweep_cases.made_by(sweep_mini.parent))
    request = json.loads((at / "request.json").read_text())
    request["relink_lock"] = str(sweep_binary.LOCK_PATH)
    answer = sweep_run_exec.run(request, say=None)
    sweep_run_exec.Answer.of(answer)
    return request, answer, json.loads(Path(request["summary"]).read_text())


def _kinds(answer: dict) -> dict[str, set[str]]:
    return {
        result["config"]: set(result["divergences_by_kind"])
        for result in answer["results"]
        if result["divergences_by_kind"]
    }


def _first(answer: dict, config: str) -> dict:
    (result,) = [result for result in answer["results"] if result["config"] == config]
    return result["exemplars"][0]


def _summed(answer: dict) -> dict[str, int]:
    total: dict[str, int] = {}
    for result in answer["results"]:
        for kind, count in result["divergences_by_kind"].items():
            total[kind] = total.get(kind, 0) + count
    return total


@pytest.mark.usefixtures("one_driver")
@pytest.mark.parametrize("name", EXPECTED)
def test_a_sweep_over_the_mini_build_finds_what_its_fault_makes(sweep_mini, tmp_path, name):
    """A conform or deep run over the mini build shapes every text of up to three symbols in each acceptance configuration, ss03 in the deep mode only those that hold ·Tea, as `sweep_run_exec.expected_texts` counts them apart from the driver; the build as built passes, and each fault shows the kinds of divergence `EXPECTED` gives it, in its configurations and no others, with an exemplar that shows the fault. The summary file names the font and restates the answer's summary, with the divergences of each kind summed over the configurations."""
    from engine.tools import sweep_run_exec

    request, answer, summary = _swept(sweep_mini, name, tmp_path)
    mode = name.partition("-")[0]
    triggers = {"ss03": (frozenset(TEA),)} if mode == "deep" else None
    with sweep_cases.swept(mode):
        assert answer["sequences_by_config"] == sweep_run_exec.expected_texts(build_mini_spec(), 3, triggers)
    assert list(answer["sequences_by_config"]) == list(CONFIGS)
    expected = EXPECTED[name]
    assert _kinds(answer) == expected
    assert answer["summary"]["pass"] is (expected == {})
    assert summary == {
        "font": request["font"],
        **{key: answer["summary"][key] for key in ("sequences", "shaping_runs", "divergences")},
        "divergences_by_kind": _summed(answer),
        "pass": answer["summary"]["pass"],
        "notes": [],
    }
    if name == "conform-misnamed":
        assert {key: _first(answer, "default")[key] for key in ("text", "position", "expected", "kind")} == {
            "text": TEA,
            "position": 0,
            "expected": "qsTea.misnamed",
            "kind": "name",
        }
    elif name.endswith("-shifted"):
        assert _first(answer, "default")["text"] == PEA + PEA
        assert _first(answer, "default")["expected"].startswith("gap 0 at junction")
        if mode == "deep":
            assert TEA in _first(answer, "ss03")["text"]
    elif name == "conform-zeroed":
        first = _first(answer, "default")
        assert (first["text"], first["kind"]) == (IT + PEA, "kern")
    elif name == "conform-unled":
        assert _first(answer, "default")["kind"] == "kern-side"
    elif name == "conform-renamed":
        for config in ("ss06", "ss06+ss07"):
            first = _first(answer, config)
            assert first["kind"] == "name" and first["expected"] == f"{first['got']}.wrong"
    elif name == "conform-doubled":
        for result in answer["results"]:
            kinds = result["divergences_by_kind"]
            assert kinds["split-length"] == kinds["length"], result["config"]
        first = _first(answer, "default")
        assert (first["text"][1:], first["kind"]) == (" ", "split-length")
    elif name == "conform-swapped":
        (result,) = [result for result in answer["results"] if result["divergences_by_kind"]]
        assert result["divergences_by_kind"] == {"split": 1, "name": 1}
        assert {exemplar["text"] for exemplar in result["exemplars"]} == {PEA + " "}


@pytest.mark.usefixtures("one_driver")
@pytest.mark.parametrize("perturbation", [name.partition("-")[2] for name in TARGETED])
def test_the_targeted_sweep_over_the_mini_build_shapes_the_texts_of_its_rules(
    sweep_mini, tmp_path, perturbation
):
    """The targeted run over the mini build's heads sweeps every combination of the table's sets in the order `deep_sweep.targeted_configs` gives them, and counts, in each, the `settle:bk1-la4` rules the table's head holds as `deep_sweep.targeted_rule` counts them, and the texts it shaped as its answer counts them by configuration, some in the default one. As built it passes; with every exit anchor a pixel off, each text it shapes diverges as a gap."""
    from engine.pipeline import table
    from engine.tools import deep_sweep

    _request, answer, summary = _swept(sweep_mini, f"targeted-{perturbation}", tmp_path)
    _stamp, decision = table.read_windows_head(sweep_mini / "mini" / "heads")
    rules = sum(deep_sweep.targeted_rule(rule) for rule in decision.rules)
    assert rules > 0
    assert answer["targeted"] == {
        config: {"rules": rules, "texts": texts} for config, texts in answer["sequences_by_config"].items()
    }
    with sweep_cases.swept("targeted"):
        assert list(answer["sequences_by_config"]) == list(deep_sweep.targeted_configs(build_mini_spec()))
    assert answer["sequences_by_config"]["default"] > 0
    if perturbation == "built":
        assert answer["summary"]["pass"] is True and _kinds(answer) == {}
    else:
        assert {
            result["config"]: result["divergences_by_kind"]
            for result in answer["results"]
            if result["sequences"]
        } == {config: {"gap": texts} for config, texts in answer["sequences_by_config"].items() if texts}
        assert summary["divergences_by_kind"] == {"gap": answer["summary"]["sequences"]}


def _names(font: Path, text: str, features: frozenset[str] = frozenset()) -> list[str]:
    from engine.test_shaper import Shaper

    return [glyph["name"] for glyph in Shaper(font).shape(text, features)]


def test_the_mini_fonts_shape_hand_written_texts_to_their_glyphs(sweep_mini):
    """HarfBuzz over the mini build's fonts: ·Pea·Pea joins at ·Pea's half exit, ·Tea alone is its full form, ·Tea·Oy is their ligature, ss06 redraws one cell of ·Day and the font without the cosmetic lookup keeps the plain one, ·It kerns a pixel tighter before ·Pea, the doubled font doubles a letter before a space, and the swapped font, under ss10 alone, gives ·Tea's copy for ·Pea's before a space."""
    from engine.test_shaper import Shaper

    mini = sweep_mini / "mini"
    built = mini / "built.otf"
    assert _names(built, PEA + PEA) == ["qsPea.half.ex-y6", "qsPea.full.en-y6"]
    assert _names(built, TEA) == ["qsTea.full"]
    assert _names(built, TEA + OY) == ["qsTea_qsOy.sole"]
    assert _names(built, DAY, frozenset({"ss06"})) == ["qsDay.full.ss06"]
    assert _names(mini / "uncosmetic.otf", DAY, frozenset({"ss06"})) == ["qsDay.full"]
    shaper = Shaper(built)
    it, _pea = shaper.shape(IT + PEA, frozenset())
    assert it["x_advance"] == shaper.advance(it["name"]) - 50
    assert _names(mini / "doubled.otf", PEA + " ") == ["qsPea.full", "qsPea.full", "space"]
    assert _names(mini / "swapped.otf", PEA + " ", frozenset({"ss10"})) == ["qsTea.ss10", "space"]
    assert _names(built, PEA + " ", frozenset({"ss10"})) == ["qsPea.ss10", "space"]


def test_a_letter_settles_across_a_zwnj_only_in_the_misordered_font_whose_lock_is_off_and_whose_rules_are_whole(
    sweep_mini,
):
    """In the leaky build, ·May before the ligature ·Tea·Oy, which has no entry, settles to another glyph than before a boundary (`leak.json`), and the misordered fonts copy that join row ahead of its boundary row. HarfBuzz gives ·May before a ZWNJ and the ligature the join row's glyph in place of the one it settles to before a boundary in the misordered font whose ZWNJ lock leaves the ligature raw and whose settlement lookup holds its own rules whole, in some of the texts that reach the row and in none where the built font settles ·May otherwise. Every other font of the build shapes ·May there as the built font does."""
    from engine.test_shaper import Shaper

    leaky = sweep_mini / "leaky"
    leak = json.loads((leaky / "leak.json").read_text())
    assert {key: leak[key] for key in ("config", "settled", "leaked", "ligature")} == {
        "config": "default",
        "settled": "qsMay.loop.en-y0",
        "leaked": "qsMay.loop.en-y0.ex-bind-pulled-back",
        "ligature": TEA + OY,
    }
    # Each text is ·May before a ZWNJ and the ligature, after a letter the row's backtrack names (·Day, ·May, ·It, ·Oy and ·Utter, by hand from the row), alone and after each symbol.
    suffix = MAY + ZWNJ + TEA + OY
    lefts = {DAY, MAY, IT, OY, UTTER}
    with_symbols = ["", *conform.spec_alphabet(leaky_spec())]
    assert sorted(leak["texts"]) == sorted(
        before + left + suffix for left in lefts for before in with_symbols
    )
    shapers = {font: Shaper(leaky / f"{font}.otf") for font in sweep_cases.LEAKY_FONTS}

    def before_the_zwnj(font: str, text: str) -> str:
        (glyph,) = [
            glyph for glyph in shapers[font].shape(text, frozenset()) if glyph["cluster"] == len(text) - 4
        ]
        return glyph["name"]

    leaked = 0
    for text in leak["texts"]:
        built = before_the_zwnj("built", text)
        assert built != leak["leaked"], text
        for font in sweep_cases.LEAKY_FONTS:
            if font == "misordered_unlocked_whole" and built == leak["settled"]:
                leaked += before_the_zwnj(font, text) == leak["leaked"]
                assert before_the_zwnj(font, text) in (built, leak["leaked"]), text
            else:
                assert before_the_zwnj(font, text) == built, (font, text)
    assert leaked > 0


def test_the_runs_for_blood_compare_lay_a_whole_request_over_the_session_build(sweep_mini, tmp_path):
    """`sweep_cases.runs` gives one run of `ams-sweep sweep-run` for each perturbation of each mode, named by both, the runs that `EXPECTED` and `TARGETED` name and no other, each laying its request and, from the session build, the spec, the font and the facts it names, and in the targeted mode the heads, every path in the request inside the run's folder; a perturbation of the facts is the edit registered under its name."""
    found = sweep_cases.runs(sweep_mini)
    assert sorted(run.name for run in found) == sorted(
        f"{sweep_cases.NAME}/{name}" for name in (*EXPECTED, *TARGETED)
    )
    for run in found:
        at = tmp_path / run.name.rpartition("/")[2]
        program_runs.lay(run, at, sweep_cases.made_by(sweep_mini.parent))
        request = json.loads((at / "request.json").read_text())
        assert (
            run.arguments == ("sweep-run", f"{program_runs.AT}/request.json") and run.program == "ams-sweep"
        )
        for key in ("spec", "facts", "font"):
            assert Path(request[key]).parent == at and Path(request[key]).is_file(), (run.name, key)
        assert Path(request["summary"]).parent == at and not Path(request["summary"]).exists()
        perturbation = run.name.rpartition("-")[2]
        font = perturbation if perturbation in sweep_cases.OTHER_FONTS else "built"
        assert Path(request["font"]).read_bytes() == (sweep_mini / "mini" / f"{font}.otf").read_bytes()
        facts = json.loads(Path(request["facts"]).read_text())
        stored = json.loads((sweep_mini / "mini" / f"{font}.json").read_text())
        if perturbation in sweep_cases.PERTURBED:
            assert facts != stored
            sweep_cases.PERTURBED[perturbation](stored)
        assert facts == stored
        if run.name.startswith(f"{sweep_cases.NAME}/targeted-"):
            assert request["texts"]["build"] == str(at / "heads") and (at / "heads").is_dir()


def test_the_heads_of_the_session_build_hold_the_rules_and_certificates_of_the_table_the_kernel_builds(
    sweep_mini,
):
    """The targeted mode's build directory in the session build reads back (`table.read_windows_head`) as the rules and certificates of the table the build binary builds for the mini spec, so the targeted runs sweep the texts of that table's rules."""
    from engine.pipeline import kernel_io, table, table_build_exec

    spec = kernel_io.read_spec(sweep_mini / "mini" / "spec.json")
    (decision, _joins), _digest = table_build_exec.build_tables(spec)
    _stamp, read = table.read_windows_head(sweep_mini / "mini" / "heads")
    assert read.rules == decision.rules and read.certificates == decision.certificates
