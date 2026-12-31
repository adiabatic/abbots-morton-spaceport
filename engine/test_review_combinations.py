"""Tests for the review of what changes only with several stylistic sets on together, which no settled configuration names (`engine/sweep-blood/combined.blood`): the corpus build's units and the accept's sweep.

The fonts are real builds of the pipeline's mini fixture spec. In the accepted spec ·Tea takes a baseline entry from ·It, so `·Day ~b~ ·It ~b~ ·Tea` joins with ss04 on, the one set that lets ·It join at the baseline on both sides. The edit refuses ·It that exit after ·Day, which breaks the ·It·Tea junction. With `feature="ss03"` the refusal holds only with ss03 on, so the text changes under ss03+ss04 and under every combination that has both (`CHANGED`), and under no settled configuration. Without a feature it shows under ss04 alone too.
"""

import dataclasses
import json
from pathlib import Path

import pytest

from engine.fixtures import rune_store, spec_facts, tree_copy
from engine.pipeline import labels
from engine.pipeline import table as table_module
from engine.pipeline.model import Condition, Pairing, PolicyRecord, Provenance, Unlock, When
from engine.review import accept_sweep, build, snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_accept_sweep import _without_certificates
from engine.test_review_diff_units import _mini_build
from engine.test_review_rest import _opened

TEXT = "E653:E670:E652"
# The combinations that hold ss03 and ss04 both, in `spec_facts.combined_configs` order: the mini spec's ss02 and ss05 rename ·Tea, so each is combined beside them.
CHANGED = ["ss03+ss04", "ss02+ss03+ss04", "ss03+ss04+ss05", "ss02+ss03+ss04+ss05"]


def _with_policy(spec, rune: str, **records):
    held = spec.runes[rune]
    policy = dataclasses.replace(held.policy, **records)
    return dataclasses.replace(spec, runes={**spec.runes, rune: dataclasses.replace(held, policy=policy)})


def _accepted_spec():
    """The mini fixture with ·It taken out of the letters ·Tea refuses a baseline entry from."""
    spec = kernable_spec()
    first, *rest = spec.runes["qsTea"].policy.refuse
    assert first.when.left is not None and "qsIt" in first.when.left.family
    family = tuple(name for name in first.when.left.family if name != "qsIt")
    left = dataclasses.replace(first.when.left, family=family)
    first = dataclasses.replace(first, when=dataclasses.replace(first.when, left=left))
    return _with_policy(spec, "qsTea", refuse=(first, *rest))


SPEC = _accepted_spec()


def _edited_spec(*refusals: tuple[Condition, str | None]):
    """`SPEC` with ·It refusing its baseline exit after each left side given and before ·Tea, with the feature beside it on, or whatever is on."""
    records = tuple(
        PolicyRecord(
            kind="refuse",
            exit="baseline",
            when=When(
                self_entry="live",
                left=left,
                right=Condition(family=("qsTea",)),
                feature=feature,
            ),
            provenance=Provenance("glyph_data/runes/qsIt.yaml", f"policy.refuse[{at}]"),
        )
        for at, (left, feature) in enumerate(refusals, 9)
    )
    return _with_policy(SPEC, "qsIt", refuse=(*SPEC.runes["qsIt"].policy.refuse, *records))


DAY = Condition(family=("qsDay",))
EDITED = _edited_spec((DAY, "ss03"))


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("combinations")
    accepted = _mini_build(SPEC, root / "accepted", "fp-accepted")
    edited = _mini_build(EDITED, root / "edited", "fp-edited")
    home = root / "home"
    return accepted, edited, snapshot.take(accepted, home, repo_root=rune_store.checkout(SPEC)), home


def _corpus(out: Path, taken: snapshot.Snapshot, new: Path, spec, **keywords) -> tuple[dict, list[dict]]:
    manifest = build.build_table_diff(
        out, taken.directory, new, checkout=rune_store.checkout(spec), **keywords
    )
    units = [
        unit
        for meta in manifest["classes"]
        for part in meta["shards"]
        for unit in json.loads((out / part).read_text(encoding="utf-8"))
    ]
    return manifest, units


def _bare(build_dir: Path, out: Path) -> Path:
    """A copy of a build whose rules carry no certificate, so its texts come from the corpus build's context or the sweep's witnesses alone."""
    return _without_certificates(tree_copy.copytree(build_dir, out))


def _swept(
    root: Path, tables: Path, home: Path, spec, *, context: int = 0
) -> tuple[accept_sweep.Outcome, list[str]]:
    """The accept's sweep of the build in `tables` against the snapshot under `home`, its record under `root`, and the lines it said."""
    said: list[str] = []
    outcome = accept_sweep.ensure(
        store=root / "autosave.json",
        tables=tables,
        home=home,
        repo_root=rune_store.checkout(spec),
        say=said.append,
        threads=1,
        ordinary_context=context,
    )
    assert outcome.record is not None
    return outcome, said


def test_a_join_that_changes_under_a_combination_alone_is_one_unit_under_it(builds, tmp_path):
    """No join or rule reached under a settled configuration changes, so the units rest on the two fonts' runs under the combinations: the broken junction is one human unit, under each combination that shows it, the fewest sets first, its badge read over every combination of the sets. The other units are the letters after ·Tea that it joins in place of ·It, under the same combinations."""
    _accepted, edited, taken, _home = builds
    manifest, units = _corpus(tmp_path / "corpus", taken, edited, EDITED)
    (unit,) = [unit for unit in units if unit["codepoints"] == TEXT]
    assert unit["row_key"].split("; ") == [
        "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0",
        "settlement qsTea: qsTea.full.en-y0 -> qsTea.full",
    ]
    assert unit["before"]["junctions"] == ["y0", "y0"] and unit["after"]["junctions"] == ["y0", "break"]
    assert all(other["configs"] == CHANGED for other in units)
    assert [clause["text"] for clause in unit["config_gate"]] == ["only when ss03 is on", "and ss04 is on"]
    assert unit["id"] in manifest["human_unit_ids"]
    assert manifest["configs"] == list(labels.SETTLEMENT_CONFIGS)
    assert (
        manifest["combinations"]
        == CHANGED
        == [
            config
            for config in spec_facts.combined_configs(SPEC)
            if {"ss03", "ss04"} <= set(config.split("+"))
        ]
    )
    assert set(manifest["table_rows"]) == {table_module.TABLE}
    assert manifest["font_changes"]["unshown"] == []


def test_a_change_a_settled_configuration_shows_stays_its_unit(builds, tmp_path):
    """The same edit without its set shows under ss04, so no unit names a combination."""
    _accepted, _edited, taken, _home = builds
    spec = _edited_spec((DAY, None))
    new = _mini_build(spec, tmp_path / "new", "fp-new")
    manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [["ss04"]]
    assert all(set(unit["configs"]) <= set(labels.SETTLEMENT_CONFIGS) for unit in units)
    assert manifest["combinations"] == []


def _edited_by_stance():
    """`SPEC` with ·It refusing that exit after ·Day.full whatever is on, and after ·Day.half with ss03 on. With ss04 on, ·Day takes the half stance and keeps the junction in `·Day·It·Tea`, so that text loses it only with ss03 on too; a longer text, where ·Day stays full, loses it under ss04 alone."""
    full, half = (dataclasses.replace(DAY, stance=(stance,)) for stance in ("full", "half"))
    return _edited_spec((full, None), (half, "ss03"))


def test_a_change_a_settled_configuration_shows_in_another_text_alone_is_a_unit(builds, tmp_path):
    """The same cell changes show under ss04 in one text and only under the combinations in another, so each text is a unit: the settled one is not taken to show the other's. The changed rule's certificate is the text that shows it only under the combinations, so the settled text is the accept's sweep's, which refuses a corpus built without its record."""
    _accepted, _edited, taken, home = builds
    spec = _edited_by_stance()
    new = _mini_build(spec, tmp_path / "new", "fp-new")
    swept, _said = _swept(tmp_path, new, home, spec, context=2)
    unswept, _units = _corpus(tmp_path / "unswept", taken, new, spec)
    assert accept_sweep.refusal(unswept, swept)
    manifest, units = _corpus(tmp_path / "corpus", taken, new, spec, sweep_path=swept.path)
    assert not accept_sweep.refusal(manifest, swept)
    (combined,) = [unit for unit in units if unit["codepoints"] == TEXT and unit["configs"] == CHANGED]
    assert combined["after"]["junctions"] == ["y0", "break"]
    (settled,) = [
        unit for unit in units if unit["row_key"] == combined["row_key"] and unit["id"] != combined["id"]
    ]
    assert settled["configs"] == ["ss04"] and settled["codepoints"] != TEXT


SS02_CHANGED = ["ss02+ss04", "ss02+ss03+ss04", "ss02+ss04+ss05", "ss02+ss03+ss04+ss05"]


def test_a_rule_that_stops_applying_under_a_combination_alone_shows_where_its_text_changes(builds, tmp_path):
    """With ss02 on, ·It refuses its exit after ·Day before ·Tea, so the rule that gives ·It that exit stops applying under ss02+ss04 and the combinations that hold both, with its row and value as they were. `·Day·It·Tea` changes there and nowhere else: the corpus has a unit for it under those combinations, and the accept's sweep at a context of 0 and with no certificate finds the cell's change under ss02+ss04 in that text."""
    accepted, _edited, taken, _home = builds
    spec = _edited_spec((DAY, "ss02"))
    new = _mini_build(spec, tmp_path / "new", "fp-new")
    cell = "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0"
    _manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    (unit,) = [unit for unit in units if unit["codepoints"] == TEXT]
    assert unit["configs"] == SS02_CHANGED and cell in unit["row_key"].split("; ")
    home = tmp_path / "home"
    snapshot.take(_bare(accepted, tmp_path / "a"), home, repo_root=rune_store.checkout(SPEC))
    swept, _said = _swept(tmp_path, _bare(new, tmp_path / "e"), home, spec)
    record = swept.record
    assert record is not None
    assert ("ss02+ss04", cell, TEXT) in {
        (change["config"], change["change"], change["text"]) for change in record["changes"]
    }
    assert record["unwitnessed"] == []


def test_a_junction_a_set_changes_one_way_and_a_combination_another_is_a_unit_for_each(builds, tmp_path):
    """With ss04 alone ·It draws its exit in `·Day·It·Tea` longer, and with ss03 on beside it loses that exit: two changes of one letter at one place in one text. The second is the combinations' own, though the letter changes there with ss04 alone, in the corpus and in the accept's sweep alike."""
    accepted, _edited, _taken, _home = builds
    tea = Condition(family=("qsTea",))
    longer = PolicyRecord(
        kind="extend",
        stance="sole",
        exit="baseline",
        by=2,
        when=When(self_entry="live", left=DAY, right=tea),
        provenance=Provenance("glyph_data/runes/qsIt.yaml", "policy.extend[9]"),
    )
    spec = _with_policy(EDITED, "qsIt", extend=(*EDITED.runes["qsIt"].policy.extend, longer))
    new = _bare(_mini_build(spec, tmp_path / "new", "fp-new"), tmp_path / "e")
    home = tmp_path / "home"
    taken = snapshot.take(_bare(accepted, tmp_path / "a"), home, repo_root=rune_store.checkout(SPEC))
    cell = "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0"
    _manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    alone, both = [unit for unit in units if unit["codepoints"] == TEXT]
    assert alone["configs"] == ["ss04"] and both["configs"] == CHANGED
    assert f"{cell}.ex-y0.ex-ext-2" in alone["row_key"].split("; ")
    assert cell in both["row_key"].split("; ")
    swept, _said = _swept(tmp_path, new, home, spec)
    assert swept.record is not None
    assert {
        (change["config"], change["change"]) for change in swept.record["changes"] if change["text"] == TEXT
    } >= {("ss04", f"{cell}.ex-y0.ex-ext-2"), ("ss03+ss04", cell)}


def test_a_text_a_smaller_combination_shows_does_not_stand_for_a_larger_ones_own(builds, tmp_path):
    """·It loses its exit after ·Day.half with ss03 on and after ·Day.full with ss05 on. In a text where ·Day is a half already, ss03 and ss04 are enough. In `·Day·It·Tea` ·Day is one or the other as ·It keeps the junction or not, so it takes all three sets to break it. That text is a unit of its own under the three, though the same cell change shows under them, and under the smaller combination, in the other."""
    _accepted, _edited, taken, _home = builds
    full, half = (dataclasses.replace(DAY, stance=(stance,)) for stance in ("full", "half"))
    spec = _edited_spec((half, "ss03"), (full, "ss05"))
    new = _mini_build(spec, tmp_path / "new", "fp-new")
    _manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    cell = "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0"
    shown = {unit["codepoints"]: unit["configs"] for unit in units if unit["row_key"].split("; ")[0] == cell}
    assert shown[TEXT] == ["ss03+ss04+ss05", "ss02+ss03+ss04+ss05"]
    assert CHANGED in shown.values()


def test_the_accepts_sweep_finds_a_change_a_settled_configuration_shows_in_another_text(builds, tmp_path):
    """The sweep holds a combination to the corpus build's rule: at a context of 0 and with no certificate it finds the junction's change under ss04 in one text and under the combination in another, and neither stands for the other."""
    accepted, _edited, _taken, _home = builds
    spec = _edited_by_stance()
    new = _mini_build(spec, tmp_path / "new", "fp-new")
    bare_accepted = _without_certificates(tree_copy.copytree(accepted, tmp_path / "accepted"))
    bare_new = _without_certificates(tree_copy.copytree(new, tmp_path / "edited"))
    home = tmp_path / "home"
    snapshot.take(bare_accepted, home, repo_root=rune_store.checkout(SPEC))
    found = accept_sweep.ensure(
        store=tmp_path / "store" / "autosave.json",
        tables=bare_new,
        home=home,
        repo_root=rune_store.checkout(spec),
        say=lambda _line: None,
        threads=1,
        ordinary_context=0,
    )
    assert found.record is not None
    texts = {
        change["config"]: change["text"]
        for change in found.record["changes"]
        if change["change"] == "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0"
    }
    assert texts["ss03+ss04"] == TEXT and texts["ss04"] != TEXT


def test_the_accepted_build_against_itself_has_no_units(builds, tmp_path):
    accepted, _edited, taken, _home = builds
    manifest, units = _corpus(tmp_path / "corpus", taken, accepted, SPEC)
    assert units == [] and manifest["font_changes"]["unshown"] == []


def test_the_accepts_sweep_finds_a_change_under_a_combination_the_corpus_does_not_show(builds, tmp_path):
    """At a context of 0 and with no certificate, no candidate of the corpus build is `·Day·It·Tea`, so the sweep finds the change under the first combination that shows it, which holds the accept until the corpus shows it; a corpus built beside the record does. At the corpus build's own context its candidates show the change, so the sweep finds nothing."""
    accepted, edited, taken, home = builds
    own = accept_sweep.ensure(
        store=tmp_path / "own" / "autosave.json",
        tables=edited,
        home=home,
        repo_root=rune_store.checkout(EDITED),
        say=lambda _line: None,
        threads=1,
    )
    assert own.record is not None and own.record["changes"] == [] and own.record["unwitnessed"] == []
    assert own.record["cost"]["windows"] > 0

    bare_accepted = _without_certificates(tree_copy.copytree(accepted, tmp_path / "accepted"))
    bare_edited = _without_certificates(tree_copy.copytree(edited, tmp_path / "edited"))
    bare_home = tmp_path / "home"
    bare = snapshot.take(bare_accepted, bare_home, repo_root=rune_store.checkout(SPEC))
    store = tmp_path / "store" / "autosave.json"
    found = accept_sweep.ensure(
        store=store,
        tables=bare_edited,
        home=bare_home,
        repo_root=rune_store.checkout(EDITED),
        say=lambda _line: None,
        threads=1,
        ordinary_context=0,
    )
    assert found.record is not None
    changes = found.record["changes"]
    assert {change["config"] for change in changes} == {"ss03+ss04"}
    assert "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0" in [
        change["change"] for change in changes if change["text"] == TEXT
    ]
    assert found.record["unwitnessed"] == []

    _manifest, blind = _corpus(tmp_path / "blind", bare, bare_edited, EDITED, context=0)
    assert blind == []
    _manifest, units = _corpus(
        tmp_path / "beside", bare, bare_edited, EDITED, context=0, sweep_path=found.path
    )
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [CHANGED]
    assert {change["text"] for change in changes} <= {unit["codepoints"] for unit in units}


def _with_another_set(spec):
    """`spec` with one more unlock on ·Tea, for ss04, which never applies, since its left side is a letter the mini spec lacks: ·Tea has another name in the table wherever ss04 is on, and settles as it did."""
    tea = spec.runes["qsTea"]
    full = tea.stances["full"]
    unlock = Unlock(
        feature="ss04",
        pairing=Pairing("baseline", "baseline"),
        when=When(left=Condition(family=("qsEt",))),
        provenance=Provenance("glyph_data/runes/qsTea.yaml", "stances.full.surface.unlocks[2]"),
    )
    surface = dataclasses.replace(full.surface, unlocks=(*full.surface.unlocks, unlock))
    stances = {**tea.stances, "full": dataclasses.replace(full, surface=surface)}
    return dataclasses.replace(spec, runes={**spec.runes, "qsTea": dataclasses.replace(tea, stances=stances)})


@pytest.mark.parametrize("which", ("gains", "loses"))
def test_a_change_is_found_where_a_letter_gains_or_loses_a_set(tmp_path, which):
    """The table names ·Tea otherwise on the two sides under every combination with ss04, so none of its windows there has a label both sides hold. The sweep compares the windows of one combination at a time with the letter's name set aside, so it finds the broken junction as it does where the names agree, and the corpus finds it at its own context."""
    before, after = (
        (SPEC, _with_another_set(EDITED)) if which == "gains" else (_with_another_set(SPEC), EDITED)
    )
    accepted = _without_certificates(_mini_build(before, tmp_path / "a", "fp-a"))
    edited = _without_certificates(_mini_build(after, tmp_path / "e", "fp-e"))
    home = tmp_path / "home"
    taken = snapshot.take(accepted, home, repo_root=rune_store.checkout(before))
    found, _said = _swept(tmp_path, edited, home, after)
    assert found.record is not None
    assert ("ss03+ss04", "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0", TEXT) in [
        (change["config"], change["change"], change["text"]) for change in found.record["changes"]
    ]
    assert {change["config"] for change in found.record["changes"]} == {"ss03+ss04"}
    manifest, units = _corpus(tmp_path / "corpus", taken, edited, after)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [CHANGED]
    assert manifest["font_changes"]["unshown"] == [], "a rule that only names ·Tea otherwise is no change"


def test_a_changed_rule_of_the_table_that_no_unit_shows_is_named(builds, tmp_path):
    """At a context of 0 and with no certificate the corpus holds no text that shows the broken junction, and no settled configuration's rules changed; the manifest names the letter whose rules did, so the corpus is not read as no change. At a context of 1, which the scan widens by a letter for a combination of two groups, the text is among its candidates and nothing is left to name."""
    accepted, edited, _taken, _home = builds
    accepted, edited = _bare(accepted, tmp_path / "a"), _bare(edited, tmp_path / "e")
    taken = snapshot.take(accepted, tmp_path / "home", repo_root=rune_store.checkout(SPEC))
    manifest, units = _corpus(tmp_path / "blind", taken, edited, EDITED, context=0)
    assert units == [] and set(manifest["table_rows"]) == {table_module.TABLE}
    (line,) = manifest["font_changes"]["unshown"]
    assert line.startswith(
        "the rules for stylistic sets on in a configuration other than the settled ones changed for qsIt"
    )
    assert "no text of this corpus shows it; `make review-accept` looks for a longer text" in line
    manifest, units = _corpus(tmp_path / "wide", taken, edited, EDITED, context=1)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [CHANGED]
    assert manifest["font_changes"]["unshown"] == []


def _extended(left: Condition = DAY, right: Condition = Condition(family=("qsTea",))):
    """`SPEC` with ·It drawing its baseline exit two pixels longer after `left` and before `right` with ss03 on, a glyph that no text settles to but under ss03 and ss04 together."""
    record = PolicyRecord(
        kind="extend",
        stance="sole",
        exit="baseline",
        by=2,
        when=When(
            self_entry="live",
            left=left,
            right=right,
            feature="ss03",
        ),
        provenance=Provenance("glyph_data/runes/qsIt.yaml", "policy.extend[9]"),
    )
    return _with_policy(SPEC, "qsIt", extend=(*SPEC.runes["qsIt"].policy.extend, record))


LONG = "qsIt.sole.en-y0.ex-y0.ex-ext-2"


def test_a_new_glyph_that_no_text_shows_keeps_its_own_unit(builds, tmp_path):
    """The new glyph needs two letters before it, since ·Day is a half only after a letter, and two after it, and at a context of 0 with no certificate no text of the corpus has them, so the table's join rows name it and make no unit; the glyph's own unit is there to say that it is new."""
    accepted, _edited, _taken, _home = builds
    half = Condition(family=("qsDay",), stance=("half",))
    spec = _extended(half, Condition(family=("qsTea",), then=Condition(family=("qsMay",))))
    edited = _bare(_mini_build(spec, tmp_path / "new", "fp-new"), tmp_path / "e")
    taken = snapshot.take(
        _bare(accepted, tmp_path / "a"), tmp_path / "home", repo_root=rune_store.checkout(SPEC)
    )
    manifest, units = _corpus(tmp_path / "corpus", taken, edited, spec, context=0)
    assert manifest["font_changes"]["glyphs"] == {"added": 1}
    assert [unit["row_key"] for unit in units] == [f"glyph {LONG}: added"]


def test_a_redrawn_glyph_that_only_a_combination_reaches_shows_a_text_of_its_own(tmp_path):
    """No settled configuration's certificate settles to the glyph, so its unit's text is one of the table's certificates, under every combination whose run holds it."""
    spec = _extended()
    accepted = _mini_build(spec, tmp_path / "a", "fp-a")
    taken = snapshot.take(accepted, tmp_path / "home", repo_root=rune_store.checkout(spec))
    edited = tree_copy.copytree(accepted, tmp_path / "e")
    font = _opened(edited / "Senior-Regular.otf")
    drawn = font["CFF "].cff.topDictIndex[0].CharStrings
    drawn[LONG] = drawn["qsTea.full"]
    font.save(edited / "Senior-Regular.otf")
    _manifest, units = _corpus(tmp_path / "corpus", taken, edited, spec)
    (unit,) = [unit for unit in units if LONG in unit["row_key"]]
    assert unit["configs"] == CHANGED
    assert "E670" in unit["codepoints"].split(":")
