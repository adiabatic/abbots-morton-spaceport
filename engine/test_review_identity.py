"""Tests for what keeps a verdict on its unit from one table-diff corpus to the next (`UnitWriter.identity` in `engine/sweep-blood/review_fragment.blood`), over whole corpora of the mini fixture alphabet compared with one accepted snapshot. The edit under review gives ·Tea's half stance a new name, so every cell of it is a glyph only the new build has and no glyph unit says what it draws. A build that draws it otherwise gives every unit that shows the difference a new id, and the land sends the verdicts of the old ones to the orphan document, notes and all; a build that changes nothing those units show leaves every id as it was, so no verdict is asked for twice."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import rune_store
from engine.pipeline.model import Bitmap
from engine.pipeline import table as table_module
from engine.review import build, landing, snapshot, verdict_store
from engine.test_glyph_chain_exec import kernable_spec
from engine.test_review_diff_units import _append_join, _copy, _current, _kern_table, _mini_build

SEE = "E65A"
LONGER = Bitmap(("#", "#", "#", "#", "#", " ", " ", " ", " "))
LONGEST = Bitmap(("#", "#", "#", "#", "#", "#", " ", " ", " "))


def _renamed_half(name: str, bitmap: Bitmap):
    """The mini spec with ·Tea's half stance called `name` and drawn as `bitmap`."""
    spec = kernable_spec()
    tea = spec.runes["qsTea"]

    def renamed(records):
        return tuple(
            dataclasses.replace(record, stance=name) if record.stance == "half" else record
            for record in records
        )

    policy = dataclasses.replace(
        tea.policy,
        order=("full", name),
        refuse=renamed(tea.policy.refuse),
        extend=renamed(tea.policy.extend),
        contract=renamed(tea.policy.contract),
    )
    half = dataclasses.replace(tea.stances["half"], name=name, bitmap=bitmap)
    edited = dataclasses.replace(tea, stances={"full": tea.stances["full"], name: half}, policy=policy)
    return dataclasses.replace(spec, runes={**spec.runes, "qsTea": edited})


@dataclasses.dataclass(frozen=True)
class Corpus:
    out: Path
    manifest: dict
    units: dict[str, dict]

    @property
    def human(self) -> set[str]:
        return set(self.manifest["human_unit_ids"])


@pytest.fixture(scope="module")
def world(build_once):
    """The accepted build, its snapshot, and the spec, build and corpus of the edit as the owner first judges it, made once a run (`build_once`). A test writes its own builds and corpora under `tmp_path`."""
    spec = _renamed_half("demi", LONGER)

    def make(root: Path) -> None:
        accepted = _mini_build(kernable_spec(), root / "accepted", "fp-accepted")
        taken = snapshot.take(accepted, root / "home", repo_root=rune_store.checkout(kernable_spec()))
        _corpus(root, taken, _mini_build(spec, root / "judged", "fp-judged"), spec)

    root = build_once("review-identity", make)
    judged = root / "judged"
    return root / "accepted", _current(root / "home"), spec, judged, _read(root / f"out-{judged.name}")


def _corpus(root: Path, taken, new: Path, spec) -> Corpus:
    """Build the corpus of `new` against `taken` into `out-<name of new>` under `root`, and read it."""
    out = root / f"out-{new.name}"
    build.build_table_diff(out, taken.directory, new, checkout=rune_store.checkout(spec))
    return _read(out)


def _read(out: Path) -> Corpus:
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    units = {
        unit["id"]: unit
        for meta in manifest["classes"]
        for shard in meta["shards"]
        for unit in json.loads((out / shard).read_text(encoding="utf-8"))
    }
    return Corpus(out, manifest, units)


def test_a_stance_drawn_again_is_judged_again(world, tmp_path):
    """The new stance is drawn a pixel longer after its units were judged: every unit that shows the stance is another unit, although its cells, text and configurations are the same."""
    _accepted, taken, _spec, _judged, first = world
    spec = _renamed_half("demi", LONGEST)
    second = _corpus(tmp_path, taken, _mini_build(spec, tmp_path / "redrawn", "fp-redrawn"), spec)
    assert len(first.human) == len(second.human) > 50
    shown = {(unit["row_key"], unit["codepoints"], tuple(unit["configs"])) for unit in first.units.values()}
    again = {(unit["row_key"], unit["codepoints"], tuple(unit["configs"])) for unit in second.units.values()}
    assert shown == again
    kept = first.human & second.human
    assert all(first.units[unit]["cluster"] == second.units[unit]["cluster"] for unit in kept)
    moved = [unit for unit in second.human if second.units[unit]["cluster"] not in _clusters(first)]
    assert len(moved) > 50 and not kept.intersection(moved)
    _land_and_ask_again(first, second, tmp_path)


def _with_text(corpus: Corpus) -> set[str]:
    return {unit for unit in corpus.human if corpus.units[unit]["codepoints"]}


def _clusters(corpus: Corpus) -> set[str]:
    return {corpus.units[unit]["cluster"] for unit in corpus.human}


def _land_and_ask_again(first: Corpus, second: Corpus, tmp_path: Path) -> None:
    """Approve every unit of the first corpus but one rejected with a note, land the second, and find the unit blank and the note in the orphan document of the first corpus's stamp."""
    rejected = min(first.human - second.human)
    store = tmp_path / "verdicts-autosave.json"
    verdicts = {
        unit: {"unit": unit, "verdict": "approve", "note": "", "at": "2026-12-01T10:00:00.000Z"}
        for unit in first.human
    }
    verdicts[rejected] |= {"verdict": "reject", "note": "a pixel too short"}
    stamp = "2026-01-01T00:00:00Z"
    store.write_bytes(verdict_store.store_bytes(verdict_store.store_document(stamp, verdicts, {})))
    argv = landing.land_argv(store, tmp_path / "run", second.out, staged=None, live=None)
    landed = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert landed.returncode == 0, landed.stderr
    kept = {record["unit"] for record in json.loads(store.read_text(encoding="utf-8"))["verdicts"]}
    assert kept == first.human & second.human
    orphans = json.loads(
        verdict_store.orphan_path(verdict_store.orphans_dir_for(store), stamp).read_text(encoding="utf-8")
    )
    noted = {record["unit"]: record for record in orphans["verdicts"]}
    assert set(noted) == first.human - second.human
    assert (noted[rejected]["verdict"], noted[rejected]["note"]) == ("reject", "a pixel too short")


def test_a_renamed_stance_that_draws_the_same_keeps_every_verdict(world, tmp_path):
    _accepted, taken, _spec, _judged, first = world
    spec = _renamed_half("shorter", LONGER)
    second = _corpus(tmp_path, taken, _mini_build(spec, tmp_path / "renamed", "fp-renamed"), spec)
    # A unit with no text shows its glyphs' names and nothing else, so a rename is another unit there.
    assert _with_text(second) == _with_text(first) and len(_with_text(first)) > 90
    assert any("qsTea.shorter" in unit["row_key"] for unit in second.units.values())


def test_inputs_written_again_keep_every_verdict(world, tmp_path):
    _accepted, taken, spec, judged, first = world
    new = _copy(judged, tmp_path / "later")
    for path in new.iterdir():
        os.utime(path, (4_000_000_000, 4_000_000_000))
    second = _corpus(tmp_path, taken, new, spec)
    assert second.manifest["generated_at"] != first.manifest["generated_at"]
    assert set(second.units) == set(first.units)


def test_a_stamp_moves_when_an_older_file_replaces_an_input(world, tmp_path):
    """The land carries the store only onto a corpus with another stamp, so an input replaced by a file no newer than the rest still moves it."""
    _accepted, taken, spec, judged, first = world
    new = _copy(judged, tmp_path / "older")
    _append_join(new, "qsTea.full\tqsMay.loop.en-y9\tx-height\t0", ["ss03"])
    os.utime(table_module.joins_path(new), (1_000_000_000, 1_000_000_000))
    second = _corpus(tmp_path, taken, new, spec)
    assert set(second.units) != set(first.units)
    assert second.manifest["generated_at"] != first.manifest["generated_at"]


def test_a_change_under_one_more_configuration_keeps_every_verdict(world, tmp_path):
    """A join row added under ss04 alone is one more unit, and no unit judged before it moves."""
    _accepted, taken, spec, judged, first = world
    new = _copy(judged, tmp_path / "one-more")
    _append_join(new, "qsTea.full\tqsMay.loop.en-y9\tx-height\t0", ["ss04"])
    second = _corpus(tmp_path, taken, new, spec)
    assert first.human < second.human and len(second.human - first.human) == 1


def test_another_letter_drawn_again_moves_only_the_units_that_show_it(world, tmp_path):
    """·See drawn a pixel lower is a glyph unit for each of its glyphs, and moves the units whose text holds ·See, since their picture is another; every other verdict stays."""
    _accepted, taken, spec, judged, first = world
    new = _copy(judged, tmp_path / "see")
    font_path = new / "Senior-Regular.otf"
    font = TTFont(font_path)
    _shift_drawings(font, [name for name in font.getGlyphOrder() if name.startswith("qsSee")])
    font.save(font_path)
    second = _corpus(tmp_path, taken, new, spec)

    def holds_see(corpus: Corpus, unit: str) -> bool:
        return SEE in (corpus.units[unit]["codepoints"] or "").split(":")

    gone = first.human - second.human
    assert gone and all(holds_see(first, unit) for unit in gone)
    assert {unit for unit in first.human if not holds_see(first, unit)} <= second.human
    assert any(second.units[unit]["row_key"].startswith("glyph qsSee") for unit in second.human - first.human)


def test_a_unit_drawn_again_under_a_later_configuration_alone_is_another_unit(world, tmp_path):
    """·Low·Tea joins at the x-height under ss03 alone, so its kern unit draws other glyphs there than under the default. ·Low's extended glyph, which only ss03 reaches, is drawn a pixel lower: the pictures under the default are the same, and the unit is another."""
    accepted, taken, _spec, _judged, _first = world
    row = ("qsLow", "qsLow", "qsTea", "qsTea", -1, "glyph_data/runes/qsLow.yaml:kern[0]", "default,ss03", "")
    ids = []
    for name in ("kerned", "kerned-redrawn"):
        new = _copy(accepted, tmp_path / name)
        (new / "kern.tsv").write_text(_kern_table([row]), encoding="utf-8")
        if ids:
            font = TTFont(new / "Senior-Regular.otf")
            _shift_drawings(font, ["qsLow.sole.ex-y5.ex-ext-1"])
            font.save(new / "Senior-Regular.otf")
        units = _corpus(tmp_path, taken, new, kernable_spec()).units.values()
        (unit,) = [unit for unit in units if unit["row_key"].startswith("kern qsLow + qsTea")]
        assert unit["render_groups"] == [{"configs": ["default"]}, {"configs": ["ss03"]}]
        ids.append(unit["id"])
    assert ids[0] != ids[1]


def _shift_drawings(font: TTFont, names: list[str]) -> None:
    """Redraw each named glyph a pixel lower."""
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.transformPen import TransformPen

    glyphs = font.getGlyphSet()
    top = font["CFF "].cff.topDictIndex[0]
    drawn = {}
    for name in names:
        pen = T2CharStringPen(glyphs[name].width, None)
        glyphs[name].draw(TransformPen(pen, (1, 0, 0, 1, 0, -50)))
        old = top.CharStrings[name]
        drawn[name] = pen.getCharString(private=old.private, globalSubrs=old.globalSubrs)
    for name, drawing in drawn.items():
        top.CharStrings[name] = drawing
