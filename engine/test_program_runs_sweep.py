"""Whole runs of the sweep driver, `ams-sweep sweep-run` with real `sweep-font` units, over the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`), and what HarfBuzz shapes with that build's fonts.

The build is made once a run (`build_once`), and `sweep_mini_fonts` is the folder of its fonts, which `engine/test_shaper.py` reads too. Each run of `sweep_cases.runs` is held to what its perturbation is for (`EXPECTED`): the build as built passes in every mode, and each fault in the facts or the font shows the kinds of divergence it makes, in the configurations that can show it, with an exemplar that shows it. The texts each configuration shaped are counted apart from the driver (`sweep_run_exec.expected_texts`), and the targeted mode's rules apart from it too (`deep_sweep.targeted_rule` over the table's head). Since the build binary and the sweep binary share the kernel and the sweep package, a clean sweep of the build is self-consistency; the tests that shape hand-written texts through uharfbuzz (`Shaper`) hold the fonts to hand-written glyph names and advances. What the driver does with its units' answers is held apart from it: a unit program that records each unit (`RECORDER`) shows that the driver runs the units of its plan and answers the merge of what they answered as `_merged` merges it, and that a unit that ends early fails the run.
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
    # The font kerns where the facts say a kern of zero, the overlay's copies too, and the kern it puts between a letter and a space, or across a ZWNJ, is not taken off, so a text shaped whole and split there differ.
    "conform-zeroed": {
        **dict.fromkeys(UNDER_SETTLEMENT, {"kern", "split"}),
        "ss10": {"overlay-position", "split"},
    },
    # With no leading side no letter has a facing pair of sides with the letter or the space after it. Two spaces need no such pair, so the font's kern between them shows as a kern the facts do not give, and the kern between a letter and a space, or across a ZWNJ, is not taken off.
    "conform-unled": {
        **dict.fromkeys(UNDER_SETTLEMENT, {"kern", "kern-side", "split"}),
        "ss10": {"overlay-position", "kern-side", "split"},
    },
    # With no kern assignment no kerned advance is checked, so no kern divergence shows, but the font's kerning still moves the overlay's copies, and the kern between a letter and a space, or across a ZWNJ, is not taken off.
    "conform-unkerned": {
        **dict.fromkeys(UNDER_SETTLEMENT, {"split"}),
        "ss10": {"overlay-position", "split"},
    },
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


def _shown(answer: dict, config: str) -> list[tuple[str, str]]:
    """The text and the kind of each exemplar of `config`, in order."""
    (result,) = [result for result in answer["results"] if result["config"] == config]
    return [(exemplar["text"], exemplar["kind"]) for exemplar in result["exemplars"]]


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
        # The word space kerns before another, and ·It before ·Pea.
        first = _first(answer, "default")
        assert (first["text"], first["kind"]) == ("  ", "kern")
        assert (IT + PEA, "kern") in _shown(answer, "default")
    elif name == "conform-unled":
        first = _first(answer, "default")
        assert (first["text"], first["kind"]) == ("  ", "kern")
        shown = _shown(answer, "default")
        assert (PEA + " ", "kern-side") in shown and (PEA + TEA, "kern-side") in shown
        # Between two spaces is the one place a kern shows: no letter's pair is told as one.
        assert {text for text, kind in shown if kind == "kern"} == {"  "}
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


# The runs whose units `test_the_driver_answers_the_merge_of_what_its_units_answer` records, one with faults of more than one kind in each mode.
RECORDED = ("conform-zeroed", "conform-doubled", "deep-shifted", "targeted-shifted")
# The most divergences a merged result or the summary keeps whole (`EXEMPLAR_LIMIT` in engine/sweep-blood/sweep.blood).
EXEMPLARS = 20
# A unit program that runs the sweep binary with the arguments it is given and keeps, in a folder of its own under the folder it names, those arguments, what the unit read on its standard input and what it answered, and then answers that. With a configuration named in its second argument, a unit of that configuration says a line and ends with status 3 before it runs anything.
RECORDER = """#!/bin/sh
kept=$(mktemp -d "{folder}/unit.XXXXXX") || exit 9
printf '%s\\n' "$@" > "$kept/arguments"
case " $* " in *" --config={dies} "*) echo "ends early" >&2; exit 3 ;; esac
case " $* " in
*" --texts=- "*) cat > "$kept/texts"; "{binary}" "$@" < "$kept/texts" > "$kept/answer" ;;
*) : > "$kept/texts"; "{binary}" "$@" < /dev/null > "$kept/answer" ;;
esac
status=$?
cat "$kept/answer"
exit $status
"""


def _recorder(folder: Path, dies: str = "") -> Path:
    from engine.tools import sweep_binary

    folder.mkdir()
    program = folder / "unit"
    program.write_text(RECORDER.format(folder=folder, binary=sweep_binary.BINARY, dies=dies or "-"))
    program.chmod(0o755)
    return program


def _merged(config: str, answers: list[dict]) -> dict:
    """What a configuration's units answer, merged by hand as `sweep-run` says it merges them: every count summed, each kind's first divergence the earliest of its units' in the sweep's order (length, rank, then place among the text's divergences), the kinds in the order of their first divergences, the exemplars of every unit in the sweep's order (length, then rank), a unit's own order kept between equals, and the first `EXEMPLARS` of them kept, and the modes of all of them, sorted."""
    first: dict[str, list[int]] = {}
    counts: dict[str, int] = {}
    exemplars: list[dict] = []
    modes: set[str] = set()
    for answer in answers:
        assert answer["config"] == config
        for kind, count in answer["divergences_by_kind"].items():
            counts[kind] = counts.get(kind, 0) + count
        for kind, seen in answer["first_seen"].items():
            first[kind] = min(first[kind], seen) if kind in first else seen
        exemplars += answer["exemplars"]
        modes.update(answer["modes"])
    order = sorted(first, key=lambda kind: first[kind])
    assert sorted(order) == sorted(counts)
    return {
        "config": config,
        "sequences": sum(answer["sequences"] for answer in answers),
        "shaping_runs": sum(answer["shaping_runs"] for answer in answers),
        "divergences_by_kind": {kind: counts[kind] for kind in order},
        "first_seen": {kind: first[kind] for kind in order},
        "exemplars": sorted(exemplars, key=lambda exemplar: (exemplar["length"], exemplar["rank"]))[
            :EXEMPLARS
        ],
        "notes": [],
        "modes": sorted(modes),
    }


def _line(config: str, exemplar: dict) -> str:
    """A divergence as the summary tells it: its configuration, its text's code points in hexadecimal, at least four digits each, its position, kind, expectation and what was got."""
    points = ":".join(f"{ord(point):04X}" for point in exemplar["text"])
    return f"{config} {points} position {exemplar['position']} [{exemplar['kind']}] expected {exemplar['expected']} got {exemplar['got']}"


@pytest.mark.usefixtures("one_driver")
@pytest.mark.parametrize("name", RECORDED)
def test_the_driver_answers_the_merge_of_what_its_units_answer(sweep_mini, tmp_path, name):
    """A run whose unit program records each unit's arguments, standard input and answer (`RECORDER`) runs the units its plan lists and no other: one for each planned unit, with the planned arguments and the lifeline's beside them, and in the targeted mode the texts whose SHA-256 the plan gives, each unit answering as many texts as the plan gives it. Its answer is those answers merged by hand (`_merged`), configuration by configuration in the order the answer counts their texts, whichever order the units ended in; its summary counts the texts of one configuration (in the targeted mode those of all), the shaping runs and divergences of all, names the modes of every unit, sorted, as its notes, and tells the first `EXEMPLARS` divergences of the configurations in turn, none where none diverge. It counts the units and is as wide as the request's jobs, or as the units where there are fewer."""
    import hashlib
    from collections import Counter

    from engine.tools import sweep_binary, sweep_run_exec

    (run,) = [run for run in sweep_cases.runs(sweep_mini) if run.name == f"{sweep_cases.NAME}/{name}"]
    at = tmp_path / "run"
    program_runs.lay(run, at, sweep_cases.made_by(sweep_mini.parent))
    request = json.loads((at / "request.json").read_text())
    request["relink_lock"] = str(sweep_binary.LOCK_PATH)
    request["unit_program"] = str(_recorder(tmp_path / "units"))
    plan = sweep_run_exec.run(request, say=None, plan=True)
    assert not list((tmp_path / "units").glob("unit.*"))
    answer = sweep_run_exec.run(request, say=None)
    recorded = []
    for folder in sorted((tmp_path / "units").glob("unit.*")):
        arguments = (folder / "arguments").read_text().splitlines()
        lifelines = [argument for argument in arguments if argument.startswith("--lifeline=")]
        assert len(lifelines) == 1, arguments
        texts = (folder / "texts").read_bytes()
        digest = hashlib.sha256(texts).hexdigest() if "--texts=-" in arguments else None
        unit = [argument for argument in arguments if argument not in lifelines]
        recorded.append((json.dumps(unit), digest, json.loads((folder / "answer").read_text())))
    planned = [(json.dumps(unit["arguments"]), unit["digest"]) for unit in plan["units"]]
    assert Counter((unit, digest) for unit, digest, _answer in recorded) == Counter(planned)
    answered = {(unit, digest): unit_answer for unit, digest, unit_answer in recorded}
    by_config: dict[str, list[dict]] = {}
    for unit in plan["units"]:
        unit_answer = answered[(json.dumps(unit["arguments"]), unit["digest"])]
        assert unit_answer["sequences"] == unit["texts"], unit
        by_config.setdefault(unit["config"], []).append(unit_answer)
    configs = list(answer["sequences_by_config"])
    assert set(by_config) <= set(configs)
    results = [_merged(config, by_config.get(config, [])) for config in configs]
    assert answer["results"] == results
    for key in ("divergences_by_kind", "first_seen"):
        assert [list(result[key]) for result in answer["results"]] == [
            list(result[key]) for result in results
        ], key
    assert {result["config"]: result["sequences"] for result in results} == answer["sequences_by_config"]
    lines = [_line(result["config"], exemplar) for result in results for exemplar in result["exemplars"]]
    summary = {
        "sequences": (
            sum(result["sequences"] for result in results)
            if name.startswith("targeted-")
            else results[0]["sequences"]
        ),
        "shaping_runs": sum(result["shaping_runs"] for result in results),
        "divergences": sum(sum(result["divergences_by_kind"].values()) for result in results),
        "notes": sorted({mode for result in results for mode in result["modes"]}),
    }
    summary["pass"] = summary["divergences"] == 0
    if lines:
        summary["divergence_exemplars"] = lines[:EXEMPLARS]
    assert answer["summary"] == summary
    assert answer["units"] == len(plan["units"]) == len(recorded)
    assert answer["width"] == plan["width"] == max(min(request["jobs"], len(plan["units"])), 1)
    assert answer["summary"]["divergences"] > 0


@pytest.mark.usefixtures("one_driver")
def test_a_unit_that_ends_early_fails_the_run_with_its_configuration_and_its_words(sweep_mini, tmp_path):
    """A unit of ss10 that says a line and ends with status 3 before it answers fails the run: the driver's error names the unit with its configuration, then the status and the line, and no summary is written."""
    from engine.tools import sweep_binary, sweep_run_exec

    (run,) = [run for run in sweep_cases.runs(sweep_mini) if run.name == f"{sweep_cases.NAME}/conform-built"]
    at = tmp_path / "run"
    program_runs.lay(run, at, sweep_cases.made_by(sweep_mini.parent))
    request = json.loads((at / "request.json").read_text())
    request["relink_lock"] = str(sweep_binary.LOCK_PATH)
    request["unit_program"] = str(_recorder(tmp_path / "units", dies="ss10"))
    with pytest.raises(sweep_binary.SweepRunError) as failed:
        sweep_run_exec.run(request, say=None)
    message = str(failed.value)
    assert message.startswith("unit ") and "(ss10, " in message, message
    assert message.endswith("exited 3 on sweep-font: ends early"), message
    assert not Path(request["summary"]).exists()
