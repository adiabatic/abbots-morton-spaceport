"""Tests for the review of what changes only with several stylistic sets on together that have no settlement table of their own (`engine/sweep-blood/combined.blood`): the corpus build's units, the snapshot without the table for every combination, and the accept's sweep.

The fonts are real builds of the pipeline's mini fixture spec that ship that table, as the full build's do. In the accepted spec ·Tea takes a baseline entry from ·It, so `·Day ~b~ ·It ~b~ ·Tea` joins with ss04 on, the one set that lets ·It join at the baseline on both sides. The edit refuses ·It that exit after ·Day, which breaks the ·It·Tea junction. With `feature="ss03"` the refusal holds only with ss03 on, so the text changes under ss03+ss04 and under every combination that has both, and under no settled configuration. Without a feature it shows under ss04 alone too.
"""

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from engine.pipeline import every_set
from engine.pipeline.model import Condition, Pairing, PolicyRecord, Provenance, Unlock, When
from engine.review import accept_sweep, build, snapshot
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_accept_sweep import _without_certificates
from engine.test_review_diff_units import _mini_build
from engine.test_review_rest import _opened
from engine.tools import sweep_binary

TEXT = "E653:E670:E652"
CHANGED = ["ss03+ss04", "ss03+ss04+ss05"]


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


@pytest.fixture(autouse=True)
def _patient_with_other_workers(monkeypatch):
    """Let a test wait for the sweep binary's relink lock, which the workers take turns at."""
    monkeypatch.setattr(sweep_binary, "BUSY_WAIT_SECONDS", sweep_binary.TIMEOUT)


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    root = tmp_path_factory.mktemp("combinations")
    accepted = _mini_build(SPEC, root / "accepted", "fp-accepted", ships=every_set.TABLE)
    edited = _mini_build(EDITED, root / "edited", "fp-edited", ships=every_set.TABLE)
    home = root / "home"
    return accepted, edited, snapshot.take(accepted, home, spec=SPEC), home


def _corpus(out: Path, taken: snapshot.Snapshot, new: Path, spec, **keywords) -> tuple[dict, list[dict]]:
    manifest = build.build_table_diff(out, taken.directory, new, spec=spec, **keywords)
    assert build.check_output_dir(out) == []
    units = [
        unit
        for meta in manifest["classes"]
        for part in meta["shards"]
        for unit in json.loads((out / part).read_text(encoding="utf-8"))
    ]
    return manifest, units


def _without_the_table(build_dir: Path) -> Path:
    for path in build_dir.glob(f"*{snapshot.EVERY_SET}*"):
        path.unlink()
    return build_dir


def _bare(build_dir: Path, out: Path) -> Path:
    """A copy of a build whose rules carry no certificate, so its texts come from the corpus build's context or the sweep's witnesses alone."""
    return _without_certificates(Path(shutil.copytree(build_dir, out)))


def _swept(
    root: Path, tables: Path, home: Path, spec, *, context: int = 0
) -> tuple[accept_sweep.Outcome, list[str]]:
    """The accept's sweep of the build in `tables` against the snapshot under `home`, its record under `root`, and the lines it said."""
    said: list[str] = []
    outcome = accept_sweep.ensure(
        store=root / "autosave.json",
        tables=tables,
        home=home,
        spec=spec,
        say=said.append,
        threads=1,
        ordinary_context=context,
    )
    assert outcome.record is not None
    return outcome, said


def _unchecked(manifest: dict) -> list[str]:
    return [line for line in manifest["font_changes"]["unshown"] if line.startswith("NOT CHECKED: ")]


def test_a_join_that_changes_under_a_combination_alone_is_one_unit_under_it(builds, tmp_path):
    """No settled configuration's table changes, so the units rest on the two fonts' runs under the combinations: the broken junction is one human unit, under each combination that shows it, the fewest sets first, its badge read over every combination of the sets. The other units are the letters after ·Tea that it joins in place of ·It, under the same combinations."""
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
    assert manifest["configs"] == list(snapshot.SETTLED_CONFIGS)
    assert manifest["combinations"] == CHANGED
    assert set(manifest["table_rows"]) == {snapshot.EVERY_SET}
    assert not _unchecked(manifest)


def test_a_change_a_settled_configuration_shows_stays_its_unit(builds, tmp_path):
    """The same edit without its set shows under ss04, so no unit names a combination, and the units are the ones a snapshot and a build without the table for every combination give, which say that they checked none."""
    accepted, _edited, taken, _home = builds
    spec = _edited_spec((DAY, None))
    new = _mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE)
    manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [["ss04"]]
    assert all(set(unit["configs"]) <= set(snapshot.SETTLED_CONFIGS) for unit in units)
    assert manifest["combinations"] == []

    settled = snapshot.take(accepted, tmp_path / "settled", spec=SPEC, configs=snapshot.SETTLED_CONFIGS)
    for path in new.glob(f"*{snapshot.EVERY_SET}*"):
        path.unlink()
    without, known = _corpus(tmp_path / "without", settled, new, spec)
    assert units == known and len(_unchecked(without)) == 1


def _edited_by_stance():
    """`SPEC` with ·It refusing that exit after ·Day.full whatever is on, and after ·Day.half with ss03 on. With ss04 on, ·Day takes the half stance and keeps the junction in `·Day·It·Tea`, so that text loses it only with ss03 on too; a longer text, where ·Day stays full, loses it under ss04 alone."""
    full, half = (dataclasses.replace(DAY, stance=(stance,)) for stance in ("full", "half"))
    return _edited_spec((full, None), (half, "ss03"))


def test_a_change_a_settled_configuration_shows_in_another_text_alone_is_a_unit(builds, tmp_path):
    """The same cell changes show under ss04 in one text and only under the combinations in another, so each text is a unit: the settled one is not taken to show the other's."""
    _accepted, _edited, taken, _home = builds
    spec = _edited_by_stance()
    new = _mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE)
    _manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    (combined,) = [unit for unit in units if unit["codepoints"] == TEXT and unit["configs"] == CHANGED]
    assert combined["after"]["junctions"] == ["y0", "break"]
    (settled,) = [
        unit for unit in units if unit["row_key"] == combined["row_key"] and unit["id"] != combined["id"]
    ]
    assert settled["configs"] == ["ss04"] and settled["codepoints"] != TEXT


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
    new = _bare(_mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE), tmp_path / "e")
    home = tmp_path / "home"
    taken = snapshot.take(_bare(accepted, tmp_path / "a"), home, spec=SPEC)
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
    new = _mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE)
    _manifest, units = _corpus(tmp_path / "corpus", taken, new, spec)
    cell = "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0"
    shown = {unit["codepoints"]: unit["configs"] for unit in units if unit["row_key"].split("; ")[0] == cell}
    assert shown[TEXT] == ["ss03+ss04+ss05"]
    assert CHANGED in shown.values()


def test_the_accepts_sweep_finds_a_change_a_settled_configuration_shows_in_another_text(builds, tmp_path):
    """The sweep holds a combination to the corpus build's rule: at a context of 0 and with no certificate it finds the junction's change under ss04 in one text and under the combination in another, and neither stands for the other."""
    accepted, _edited, _taken, _home = builds
    spec = _edited_by_stance()
    new = _mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE)
    bare_accepted = _without_certificates(Path(shutil.copytree(accepted, tmp_path / "accepted")))
    bare_new = _without_certificates(Path(shutil.copytree(new, tmp_path / "edited")))
    home = tmp_path / "home"
    snapshot.take(bare_accepted, home, spec=SPEC)
    found = accept_sweep.ensure(
        store=tmp_path / "store" / "autosave.json",
        tables=bare_new,
        home=home,
        spec=spec,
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


def test_a_snapshot_without_the_table_says_the_combinations_are_not_checked(builds, tmp_path, capsys):
    """A snapshot taken without the table loads, and the corpus says what is not checked and what mends it, where it would say nothing of the change."""
    accepted, edited, _taken, _home = builds
    old = snapshot.take(accepted, tmp_path / "home", spec=SPEC, configs=snapshot.SETTLED_CONFIGS)
    manifest, units = _corpus(tmp_path / "corpus", old, edited, EDITED)
    assert units == []
    (line,) = _unchecked(manifest)
    assert "accepted snapshot has no every-set table" in line and "make review-accept ARGS=--apply" in line
    said: list[str] = []
    outcome = accept_sweep.ensure(
        store=tmp_path / "store" / "autosave.json",
        tables=edited,
        home=tmp_path / "home",
        spec=EDITED,
        say=said.append,
        threads=1,
    )
    assert outcome.record is not None
    assert any("NOT CHECKED: " in line for line in said), said


def test_the_accepts_sweep_finds_a_change_under_a_combination_the_corpus_does_not_show(builds, tmp_path):
    """At a context of 0 and with no certificate, no candidate of the corpus build is `·Day·It·Tea`, so the sweep finds the change under the first combination that shows it, which holds the accept until the corpus shows it; a corpus built beside the record does. At the corpus build's own context its candidates show the change, so the sweep finds nothing."""
    accepted, edited, taken, home = builds
    own = accept_sweep.ensure(
        store=tmp_path / "own" / "autosave.json",
        tables=edited,
        home=home,
        spec=EDITED,
        say=lambda _line: None,
        threads=1,
    )
    assert own.record is not None and own.record["changes"] == [] and own.record["unwitnessed"] == []
    assert own.record["cost"]["windows"] > 0

    bare_accepted = _without_certificates(Path(shutil.copytree(accepted, tmp_path / "accepted")))
    bare_edited = _without_certificates(Path(shutil.copytree(edited, tmp_path / "edited")))
    bare_home = tmp_path / "home"
    bare = snapshot.take(bare_accepted, bare_home, spec=SPEC)
    store = tmp_path / "store" / "autosave.json"
    found = accept_sweep.ensure(
        store=store,
        tables=bare_edited,
        home=bare_home,
        spec=EDITED,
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
    """`spec` with one more unlock on ·Tea, for ss04, which never applies, since its left side is a letter the mini spec lacks: ·Tea has another name in the table for every combination wherever ss04 is on, and settles as it did."""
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
    accepted = _without_certificates(_mini_build(before, tmp_path / "a", "fp-a", ships=every_set.TABLE))
    edited = _without_certificates(_mini_build(after, tmp_path / "e", "fp-e", ships=every_set.TABLE))
    home = tmp_path / "home"
    taken = snapshot.take(accepted, home, spec=before)
    found, said = _swept(tmp_path, edited, home, after)
    assert found.record is not None
    assert ("ss03+ss04", "settlement qsIt: qsIt.sole.en-y0.ex-y0.ex-ext-1 -> qsIt.sole.en-y0", TEXT) in [
        (change["config"], change["change"], change["text"]) for change in found.record["changes"]
    ]
    assert {change["config"] for change in found.record["changes"]} == {"ss03+ss04"}
    assert found.record["unchecked"] is None and not any("NOT CHECKED" in line for line in said)
    manifest, units = _corpus(tmp_path / "corpus", taken, edited, after)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [CHANGED]
    assert manifest["font_changes"]["unshown"] == [], "a rule that only names ·Tea otherwise is no change"


def test_a_changed_rule_of_the_table_that_no_unit_shows_is_named(builds, tmp_path):
    """At a context of 0 and with no certificate the corpus holds no text that shows the broken junction, and no settled configuration's rules changed; the manifest names the letter whose rules did, so the corpus is not read as no change. At a context of 1, which the scan widens by a letter for a combination of two groups, the text is among its candidates and nothing is left to name."""
    accepted, edited, _taken, _home = builds
    accepted, edited = _bare(accepted, tmp_path / "a"), _bare(edited, tmp_path / "e")
    taken = snapshot.take(accepted, tmp_path / "home", spec=SPEC)
    manifest, units = _corpus(tmp_path / "blind", taken, edited, EDITED, context=0)
    assert units == [] and set(manifest["table_rows"]) == {snapshot.EVERY_SET}
    (line,) = manifest["font_changes"]["unshown"]
    assert line.startswith("the rules for two or more stylistic sets on together changed for qsIt")
    assert "no text of this corpus shows it; `make review-accept` looks for a longer text" in line
    manifest, units = _corpus(tmp_path / "wide", taken, edited, EDITED, context=1)
    assert [unit["configs"] for unit in units if unit["codepoints"] == TEXT] == [CHANGED]
    assert manifest["font_changes"]["unshown"] == []


def test_a_build_without_the_table_is_said_and_is_refused_a_snapshot(builds, tmp_path):
    """With the table on neither side the corpus and the sweep say that nothing was checked and name the build, and a snapshot of the build is refused, so an accept does not put one without the table in the place of one with it."""
    accepted, edited, _taken, _home = builds
    edited = _without_the_table(Path(shutil.copytree(edited, tmp_path / "e")))
    home = tmp_path / "home"
    old = snapshot.take(accepted, home, spec=SPEC, configs=snapshot.SETTLED_CONFIGS)
    manifest, _units = _corpus(tmp_path / "corpus", old, edited, EDITED)
    (line,) = _unchecked(manifest)
    assert "neither the accepted snapshot nor the build" in line and "engine.pipeline.run_build" in line
    _found, said = _swept(tmp_path, edited, home, EDITED)
    assert any(line in heard for heard in said), said
    with pytest.raises(snapshot.SnapshotError, match="engine.pipeline.run_build"):
        snapshot.take(edited, home, spec=EDITED)
    assert snapshot.current(home) == old.directory


def test_a_record_swept_without_the_table_does_not_answer_once_it_is_there(builds, tmp_path):
    """A sweep of a build without the table records that it compared no combination. The record answers again for the same inputs, and says so again; once the build has the table the sweep runs again and finds the change."""
    accepted, edited, _taken, _home = builds
    accepted, edited = _bare(accepted, tmp_path / "a"), _bare(edited, tmp_path / "e")
    part = _without_the_table(Path(shutil.copytree(edited, tmp_path / "part")))
    home = tmp_path / "home"
    snapshot.take(accepted, home, spec=SPEC)
    for swept in (True, False):
        found, said = _swept(tmp_path, part, home, EDITED)
        assert found.record is not None
        assert found.swept is swept and found.record["changes"] == []
        assert [line for line in said if line.startswith("accept sweep: NOT CHECKED: ")] == [
            f"accept sweep: {found.record['unchecked']}"
        ]
    for path in edited.glob(f"*{snapshot.EVERY_SET}*"):
        shutil.copy2(path, part / path.name)
    found, said = _swept(tmp_path, part, home, EDITED)
    assert found.record is not None
    assert found.swept and TEXT in {change["text"] for change in found.record["changes"]}
    assert not any("NOT CHECKED" in line for line in said)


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
    edited = _bare(_mini_build(spec, tmp_path / "new", "fp-new", ships=every_set.TABLE), tmp_path / "e")
    taken = snapshot.take(_bare(accepted, tmp_path / "a"), tmp_path / "home", spec=SPEC)
    manifest, units = _corpus(tmp_path / "corpus", taken, edited, spec, context=0)
    assert manifest["font_changes"]["glyphs"] == {"added": 1}
    assert [unit["row_key"] for unit in units] == [f"glyph {LONG}: added"]


def test_a_redrawn_glyph_that_only_a_combination_reaches_shows_a_text_of_its_own(tmp_path):
    """No settled configuration's certificate settles to the glyph, so its unit's text is one of the table's certificates, under every combination whose run holds it."""
    spec = _extended()
    accepted = _mini_build(spec, tmp_path / "a", "fp-a", ships=every_set.TABLE)
    taken = snapshot.take(accepted, tmp_path / "home", spec=spec)
    edited = Path(shutil.copytree(accepted, tmp_path / "e"))
    font = _opened(edited / "Senior-Regular.otf")
    drawn = font["CFF "].cff.topDictIndex[0].CharStrings
    drawn[LONG] = drawn["qsTea.full"]
    font.save(edited / "Senior-Regular.otf")
    _manifest, units = _corpus(tmp_path / "corpus", taken, edited, spec)
    (unit,) = [unit for unit in units if LONG in unit["row_key"]]
    assert unit["configs"] == CHANGED
    assert "E670" in unit["codepoints"].split(":")
