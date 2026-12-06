"""Tests for the serialization at the kernel interface in `engine/pipeline/kernel_io.py`, the resolved-spec dump and the kern request.

The resolved-spec dump is how the Rust kernel reads a spec, and the kern request how its kern break collection reads the kern stage's inputs beside it; `TestTheCrateEchoesTheKernRequestByteForByte` sends a request through the crate's `kern-echo`. These tests cover the value round trip, canonical form, the collection order the dump preserves, and the errors that stop a wrong dump from parsing as a partial one. They run on the mini fixture, widened by `_reaching_mini` so the encoder meets every shape it meets on the live alphabet, which `TestTheMiniReachesEveryShapeTheLiveDumpDoes` checks. The live alphabet is used there and in `TestTheCrateEchoesTheDumpByteForByte`, where the dump goes through the crate's `spec-echo` and must come back byte for byte; that is where a Rust model lagging a `model.py` change shows up.
"""

import dataclasses
import json
import warnings

import pytest

from engine.pipeline import fixtures, kernel_exec, kernel_io, spec_load
from engine.pipeline.model import (
    KERNEL_FIELD,
    Bitmap,
    Condition,
    KernBlock,
    KernFollower,
    KernRecord,
    Pairing,
    PolicyRecord,
    ResolvedSpec,
    Rune,
    SurfaceRow,
    Unlock,
    When,
)

CONTEXT = 48


def _reaching_mini() -> ResolvedSpec:
    """The mini fixture plus three encoder shapes it does not reach by itself: a populated `Bitmap | None` (`Rune.mono`), a `When | None` set to None (an `Unlock` with no `when`), and a populated `tuple[str, str | None]` (a resolve record's `against`, as in the live `qsTea_qsOy`). They are added here, not in `fixtures.mini_spec`, because an unconditional unlock and a resolve record change settlement and would move every mini-built table and settle test; this spec is only dumped, never settled."""
    spec = fixtures.mini_spec()
    runes = dict(spec.runes)
    it = runes["qsIt"]
    sole = it.stances["sole"]
    surface = dataclasses.replace(
        sole.surface,
        unlocks=(
            *sole.surface.unlocks,
            Unlock(feature="ss04", pairing=Pairing("baseline", "baseline")),
        ),
    )
    runes["qsIt"] = dataclasses.replace(
        it,
        mono=Bitmap(("#",) * 6),
        stances={**it.stances, "sole": dataclasses.replace(sole, surface=surface)},
    )
    tea_oy = runes["qsTea_qsOy"]
    runes["qsTea_qsOy"] = dataclasses.replace(
        tea_oy,
        policy=dataclasses.replace(
            tea_oy.policy,
            resolve=(
                PolicyRecord(
                    kind="resolve",
                    against=("qsIt", "withhold-before-no-after-oy"),
                    when=When(right=Condition(family=("qsIt",), then=Condition(family=("qsDay",)))),
                    pick={"exit": "baseline"},
                ),
            ),
        ),
    )
    return dataclasses.replace(spec, runes=runes)


SPEC = _reaching_mini()


def _first_difference(written: bytes, echoed: bytes) -> str:
    """Describe where two byte strings first differ: the offset of the first differing byte, or the shorter length when one is a prefix of the other, with the surrounding bytes of each."""
    shared = min(len(written), len(echoed))
    offset = next((index for index in range(shared) if written[index] != echoed[index]), shared)
    start = max(0, offset - CONTEXT)
    stop = offset + CONTEXT
    return (
        f"first difference at byte {offset} of {len(written)} written, {len(echoed)} echoed\n"
        f"  python[{start}:{stop}] {written[start:stop]!r}\n"
        f"  kernel[{start}:{stop}] {echoed[start:stop]!r}"
    )


@pytest.fixture(scope="module")
def spec() -> ResolvedSpec:
    return SPEC


@pytest.fixture(scope="module")
def live_spec() -> ResolvedSpec:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", spec_load.SpecWarning)
        return spec_load.load_default_spec()


def _multi_stance_rune(spec: ResolvedSpec) -> tuple[str, Rune]:
    for name, rune in spec.runes.items():
        if len(rune.stances) > 1:
            return name, rune
    pytest.fail("the spec has no rune with more than one stance, so stance order proves nothing")


def _multi_exit_stance(spec: ResolvedSpec) -> tuple[str, str]:
    for rune_name, rune in spec.runes.items():
        for stance_name, stance in rune.stances.items():
            if len(stance.surface.exits) > 1:
                return rune_name, stance_name
    pytest.fail("the spec has no stance with more than one exit, so exit order proves nothing")


def _first_entry_row(spec: ResolvedSpec) -> tuple[str, str, str, SurfaceRow]:
    for rune_name, rune in spec.runes.items():
        for stance_name, stance in rune.stances.items():
            for height, row in stance.surface.entries.items():
                return rune_name, stance_name, height, row
    pytest.fail("the spec has no entry row to mutate")


def _replace_stances(spec: ResolvedSpec, rune_name: str, stances) -> ResolvedSpec:
    runes = dict(spec.runes)
    runes[rune_name] = dataclasses.replace(spec.runes[rune_name], stances=stances)
    return dataclasses.replace(spec, runes=runes)


class TestRoundTrip:
    def test_the_dump_parses_back_to_an_equal_spec(self, spec):
        assert kernel_io.spec_of(kernel_io.spec_json(spec)) == spec

    def test_dumping_a_parsed_dump_returns_the_same_text(self, spec):
        text = kernel_io.spec_json(spec)
        assert kernel_io.spec_json(kernel_io.spec_of(text)) == text

    def test_two_dumps_of_one_spec_are_identical(self, spec):
        assert kernel_io.spec_json(spec) == kernel_io.spec_json(spec)

    def test_the_dump_is_in_canonical_json_form(self, spec):
        """Checks the two parts of canonical form a value round trip cannot see: compact separators and ASCII-only text. Re-encoding the parsed payload with those settings must reproduce the dump byte for byte. The ASCII check can fail: with `ensure_ascii=False` the same payload is not ASCII, because the prose in the spec contains `·` wherever it names a letter."""
        text = kernel_io.spec_json(spec)
        assert text.isascii()
        assert not json.dumps(json.loads(text), ensure_ascii=False).isascii()
        assert text == json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=True)

    def test_the_dump_declares_its_format_first(self, spec):
        payload = json.loads(kernel_io.spec_json(spec))
        assert list(payload) == ["format", "runes", "registry"]
        assert payload["format"] == kernel_io.SPEC_FORMAT

    def test_a_written_file_reads_back_as_the_same_spec(self, spec, tmp_path):
        """The file holds exactly the bytes `build-tables` reads through its pipe, and reads back as the spec."""
        path = tmp_path / "nested" / "spec.json"
        kernel_io.write_spec(spec, path)
        assert path.read_bytes() == kernel_io.spec_bytes(spec)
        assert kernel_io.read_spec(path) == spec

    def test_the_declared_container_types_come_back(self, spec):
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        rune = next(iter(parsed.runes.values()))
        assert isinstance(rune.stances[rune.default_stance].traits, tuple)
        assert all(isinstance(members, frozenset) for members in parsed.registry.predicate_classes.values())
        grouped = [rune for rune in parsed.runes.values() if rune.policy.groups]
        assert grouped, "the spec resolves no rune-local groups, so the frozenset shape proves nothing"
        assert all(isinstance(members, frozenset) for members in grouped[0].policy.groups.values())


class TestOrderIsPreserved:
    def test_the_runes_keep_their_resolved_order(self, spec):
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        assert list(parsed.runes) == list(spec.runes)

    def test_a_runes_stances_keep_their_declaration_order(self, spec):
        name, rune = _multi_stance_rune(spec)
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        assert list(parsed.runes[name].stances) == list(rune.stances)

    def test_a_stances_exits_keep_their_declaration_order(self, spec):
        rune_name, stance_name = _multi_exit_stance(spec)
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        expected = list(spec.runes[rune_name].stances[stance_name].surface.exits)
        assert list(parsed.runes[rune_name].stances[stance_name].surface.exits) == expected

    def test_the_registry_heights_keep_their_order(self, spec):
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        assert list(parsed.registry.heights) == list(spec.registry.heights)

    def test_reordering_stances_moves_the_dump(self, spec):
        name, rune = _multi_stance_rune(spec)
        reversed_stances = dict(reversed(list(rune.stances.items())))
        shuffled = _replace_stances(spec, name, reversed_stances)
        assert kernel_io.spec_json(shuffled) != kernel_io.spec_json(spec)
        assert list(kernel_io.spec_of(kernel_io.spec_json(shuffled)).runes[name].stances) == list(
            reversed_stances
        )


class TestTheDumpSeesTheWholeTree:
    def test_a_field_deep_in_the_tree_moves_the_dump(self, spec):
        rune_name, stance_name, height, row = _first_entry_row(spec)
        rune = spec.runes[rune_name]
        stance = rune.stances[stance_name]
        entries = dict(stance.surface.entries)
        entries[height] = dataclasses.replace(row, x=row.x + 1)
        stances = dict(rune.stances)
        stances[stance_name] = dataclasses.replace(
            stance, surface=dataclasses.replace(stance.surface, entries=entries)
        )
        moved = _replace_stances(spec, rune_name, stances)
        assert kernel_io.spec_json(moved) != kernel_io.spec_json(spec)
        assert kernel_io.spec_of(kernel_io.spec_json(moved)) == moved

    def test_prose_survives_the_round_trip(self, spec):
        parsed = kernel_io.spec_of(kernel_io.spec_json(spec))
        assert all(parsed.runes[name].ductus == rune.ductus for name, rune in spec.runes.items())
        assert all(parsed.runes[name].notes == rune.notes for name, rune in spec.runes.items())


class TestAnOutgrownCodecFailsLoudly:
    """The codec reads `model.py` through its type hints, not a field list. These tests call the encoder directly with shapes no current field has, so a new field of an unsupported shape raises `TypeError` instead of being dropped from the dump."""

    def test_a_container_shape_with_no_rule_is_refused(self):
        @dataclasses.dataclass(frozen=True)
        class Outgrown:
            items: list[str]

        with pytest.raises(TypeError):
            kernel_io._encode(Outgrown, Outgrown(["a"]))

    def test_a_union_that_is_not_merely_optional_is_refused(self):
        @dataclasses.dataclass(frozen=True)
        class Widened:
            pick: int | str | None

        with pytest.raises(TypeError):
            kernel_io._encode(Widened, Widened(3))


class TestFieldsOutsideTheKernel:
    """A field whose metadata sets `model.KERNEL_FIELD` to False is the one kind of field the codec skips: the dump leaves it out, and a parsed dump gives it its default."""

    def test_a_field_marked_outside_the_kernel_is_left_out_of_the_dump_and_defaulted_on_the_way_back(self):
        @dataclasses.dataclass(frozen=True)
        class Marked:
            kept: str
            skipped: list[str] = dataclasses.field(default_factory=list, metadata={KERNEL_FIELD: False})

        assert kernel_io._encode(Marked, Marked("a", ["b"])) == {"kept": "a"}
        assert kernel_io._decode(Marked, {"kept": "a"}) == Marked("a")
        with pytest.raises(ValueError):
            kernel_io._decode(Marked, {"kept": "a", "skipped": []})

    def test_a_runes_kern_block_never_reaches_the_dump(self, spec):
        rune = next(iter(spec.runes.values()))
        record = KernRecord(rune=rune.name, right=KernFollower(family=(rune.name,)), by=-1)
        kerned = dataclasses.replace(
            spec,
            runes={**spec.runes, rune.name: dataclasses.replace(rune, kern=KernBlock(records=(record,)))},
        )
        assert kernel_io.spec_json(kerned) == kernel_io.spec_json(spec)
        assert "kern" not in json.loads(kernel_io.spec_json(kerned))["runes"][rune.name]

    def test_a_specs_narrowing_never_reaches_the_dump(self, spec):
        """A narrowed alphabet's spec dumps as the same runes unmarked would, so the mark moves no byte the crate reads and no stamp over the dump, and a spec read back from a dump is never marked."""
        marked = dataclasses.replace(spec, narrowed=True)
        assert kernel_io.spec_json(marked) == kernel_io.spec_json(spec)
        assert not kernel_io.spec_of(kernel_io.spec_json(marked)).narrowed


class TestRefusals:
    def test_text_without_a_format_marker_is_refused(self):
        with pytest.raises(ValueError):
            kernel_io.spec_of(json.dumps({"runes": {}, "registry": {}}))

    def test_text_marked_as_another_format_is_refused(self):
        with pytest.raises(ValueError):
            kernel_io.spec_of(json.dumps({"format": "ams-spec/0", "runes": {}, "registry": {}}))

    def test_text_that_is_not_an_object_is_refused(self):
        with pytest.raises(ValueError):
            kernel_io.spec_of(json.dumps([kernel_io.SPEC_FORMAT]))

    def test_a_record_missing_a_field_is_refused(self, spec):
        payload = json.loads(kernel_io.spec_json(spec))
        rune = next(iter(payload["runes"].values()))
        del rune["notes"]
        with pytest.raises(ValueError):
            kernel_io.spec_of(json.dumps(payload))

    def test_a_record_carrying_an_unknown_field_is_refused(self, spec):
        payload = json.loads(kernel_io.spec_json(spec))
        next(iter(payload["runes"].values()))["ligature"] = None
        with pytest.raises(ValueError):
            kernel_io.spec_of(json.dumps(payload))


class TestTheMiniReachesEveryShapeTheLiveDumpDoes:
    """The codec reads `model.py` through its type hints, so which codec paths are tested depends on which hints the encoder receives. This test spies on `_encode` and fails if the live dump reaches a shape (a hint, and whether its value is None) that the widened mini does not. That lets the tests above run on the mini alone."""

    def test_the_widened_mini_hands_the_encoder_every_live_shape(self, monkeypatch, live_spec):
        original = kernel_io._encode
        seen: set[tuple[str, bool]] = set()

        def spy(hint, value):
            seen.add((repr(hint), value is None))
            return original(hint, value)

        monkeypatch.setattr(kernel_io, "_encode", spy)

        def reach(target: ResolvedSpec) -> set[tuple[str, bool]]:
            seen.clear()
            kernel_io.spec_json(target)
            return set(seen)

        missing = reach(live_spec) - reach(SPEC)
        assert (
            missing == set()
        ), f"the live dump hands the encoder shapes the mini never does: {sorted(missing)} — widen `_reaching_mini` until it reaches them, or those codec paths go untested"


@pytest.mark.parametrize("case", ["mini", "live"])
class TestTheCrateEchoesTheDumpByteForByte:
    """Checks that the crate's spec ingest loses nothing: `spec-echo` parses the dump into the crate's model and emits it again from that model alone, so a field the model does not carry, a reordered mapping, or a differently escaped string shows up as a byte difference. A `model.py` change the crate has not followed fails here. The mini case runs beside the live one because it is cheap and exercises the crate's `against`, `mono`, and `when: null` emit paths even if the live alphabet has none of those shapes. The spawn goes through `kernel_exec._run_kernel` so the binary relink lock orders it against a concurrent `ensure_built`."""

    def test_the_dump_comes_back_out_of_the_binary_unchanged(self, case, live_spec, tmp_path):
        subject = SPEC if case == "mini" else live_spec
        path = tmp_path / f"spec-{case}.json"
        kernel_io.write_spec(subject, path)
        kernel_exec.ensure_built()
        finished = kernel_exec._run_kernel(
            [str(kernel_exec.BINARY), "spec-echo", str(path)], "spec-echo", timeout=kernel_exec.TIMEOUT
        )
        written = path.read_bytes()
        assert (
            finished.returncode == 0
        ), f"the kernel exited {finished.returncode}: {finished.stderr.decode(errors='replace').strip()}"
        assert (
            finished.stderr == b""
        ), f"the kernel wrote to stderr on a clean exit: {finished.stderr.decode(errors='replace').strip()}"
        assert finished.stdout == written, _first_difference(written, finished.stdout)


def _kerned_mini() -> ResolvedSpec:
    """The widened mini with a kern record that sets every key, an `except_` and a class among them, on one rune, a ligature stance's inheritance on another, a kern glyph with anchors, an advance and a record of its own, and a kern group: the kern shapes the mini spec has none of, so the kern request's echo runs through each of them."""
    from engine.pipeline.model import GlyphRecord, KernGlyph, KernGroup, Provenance

    record = KernRecord(
        rune="qsIt",
        right=KernFollower(
            family=("qsPea", "qsTea"),
            stance="half",
            exit="none",
            bitmap="pulled-back",
            except_=(KernFollower(klass="halves", stance="half"),),
        ),
        by=-2,
        stance="sole",
        entry="baseline",
        why='The \u00b7It\u2014\u00b7Pea gap reads "wide".',
        provenance=Provenance("glyph_data/runes/qsIt.yaml", "kern[0]"),
    )
    mark = GlyphRecord(
        "period",
        ("#", "# "),
        y_offset=-1,
        entry=(0, 5),
        entry_curs_only=(1, 2),
        advance_width=4,
        exit_ink_y=3,
        convention_exempt=("entry",),
        safety_checks=(("exit", "baseline"),),
        provenance="punctuation.yaml",
    )
    glyph_record = KernRecord(rune="period", right=KernFollower(glyph=("period",)), by=1)
    runes = dict(SPEC.runes)
    runes["qsIt"] = dataclasses.replace(runes["qsIt"], kern=KernBlock(records=(record,)))
    runes["qsTea_qsOy"] = dataclasses.replace(
        runes["qsTea_qsOy"], kern=KernBlock(inherits={"joined": "sole"})
    )
    return dataclasses.replace(
        SPEC,
        runes=runes,
        kern_glyphs={"period": KernGlyph("period", mark, KernBlock(records=(glyph_record,)))},
        kern_groups={"dots": KernGroup("dots", ("period",), KernBlock(records=(glyph_record,)))},
        narrowed=True,
    )


INVENTORY = kernel_io.inventory_section(
    [(0xE670, 0x200C, 0xE652), (0x2E,)], {"period": 0x2E}, {"tables": "tables-é", "manual": "manual"}
)
"""An inventory section for `_kerned_mini`, whose one kern glyph is the period: two of the Manual's words, the period's code point, and a stamp with a character outside ASCII."""


def _kern_request(subject: ResolvedSpec, inventory: dict | None = None) -> str:
    """A kern request over `subject`: its kern records, the isolated cells of its first two runes as minted cells and its third's as a realized one, each with the glyph record `geometry.realize` gives it, a table whose head lists two of them under every key but one, a table handed alone, an ss10 copy of each, and the inventory section `inventory`."""
    from engine.pipeline import geometry, surface
    from engine.pipeline import table as table_module
    from engine.pipeline.settle import cell_label

    cells = []
    for name in list(subject.runes)[:3]:
        cell = geometry.isolated_cell(subject, name)
        cells.append(
            (
                cell,
                geometry.realize(
                    subject, surface.resolve_cell(subject, cell), name=cell_label(subject, cell)
                ),
            )
        )
    labels = [record.name for _cell, record in cells]
    beside: dict[str, frozenset[str] | None] = {
        key: frozenset(labels[:2]) for key in table_module.BESIDE_KEYS
    }
    beside["namer_dot_after"] = None
    tables = [("default", "/dev/fd/9", beside), ("ss03", "joins-ss03.tsv", None)]
    ss10 = [(f"{cell.rune}.ss10", index) for index, (cell, _record) in enumerate(cells)]
    return kernel_io.kern_request_json(subject, cells[:2], cells[2:], tables, ss10, inventory)


class TestTheKernRequest:
    def test_the_inventory_section_follows_the_copies_and_is_null_for_a_resolution(self):
        """The request's keys come in the crate's order, the inventory section last: `null` for a resolution, and for an inventory the Manual's words as code point lists, each kern glyph's code point and the stamp's two parts."""
        assert list(json.loads(_kern_request(_kerned_mini()))) == [
            "format",
            "kern",
            "cells",
            "realized",
            "tables",
            "ss10",
            "inventory",
        ]
        assert json.loads(_kern_request(_kerned_mini()))["inventory"] is None
        assert json.loads(_kern_request(_kerned_mini(), INVENTORY))["inventory"] == {
            "words": [[0xE670, 0x200C, 0xE652], [0x2E]],
            "marks": {"period": 0x2E},
            "stamp": {"tables": "tables-é", "manual": "manual"},
        }

    def test_the_canned_answers_spell_each_slot_as_a_cell_or_a_label(self):
        """A canned-answer document names its configuration or `null` for every one, the text's code points and its slots, a cell as `[rune, stance, entry, exit, [adjustments]]` and a boundary as its label, or `null` for a refusal; an `unlisted` other than `refused` or `error` is refused."""
        from engine.pipeline.model import CellId

        cell = CellId("qsIt", "sole", None, "baseline", ("locked",))
        document = json.loads(
            kernel_io.settle_answers_json(
                [(None, (0xE670, 0x200C), [cell, "uni200C"]), ("ss03", (0xE670,), None)], unlisted="error"
            )
        )
        assert document == {
            "format": kernel_io.SETTLE_ANSWERS_FORMAT,
            "unlisted": "error",
            "answers": [
                [None, [0xE670, 0x200C], [["qsIt", "sole", None, "baseline", ["locked"]], "uni200C"]],
                ["ss03", [0xE670], None],
            ],
        }
        with pytest.raises(ValueError, match="unlisted"):
            kernel_io.settle_answers_json([], unlisted="ignored")

    def test_the_request_carries_the_kern_records_the_dump_leaves_out(self):
        """The kern payload holds every rune's kern block in the spec's order, the kern glyphs and the kern groups, and the spec dump of the same spec holds none of them."""
        kerned = _kerned_mini()
        payload = json.loads(_kern_request(kerned))["kern"]
        assert list(payload) == ["narrowed", "runes", "kern_glyphs", "kern_groups"]
        assert list(payload["runes"]) == list(kerned.runes)
        assert payload["runes"]["qsIt"]["records"][0]["by"] == -2
        assert list(payload["kern_glyphs"]) == ["period"] and list(payload["kern_groups"]) == ["dots"]
        assert kernel_io.spec_json(kerned) == kernel_io.spec_json(SPEC)

    def test_the_request_is_in_canonical_json_form(self):
        text = _kern_request(_kerned_mini())
        assert text.isascii()
        assert text == json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=True)


class TestTheLigatureOutgoingRequest:
    def test_the_request_carries_the_configurations_and_each_declaration(self):
        """The request names its format, the configurations in the order given and each mapping's ligature, stance, source stance or `null`, exception keys in order and replacements, in canonical JSON."""
        text = kernel_io.outgoing_request_json(
            [
                kernel_io.OutgoingMapping("qsDay_qsEat", "full"),
                kernel_io.OutgoingMapping(
                    "qsTea_qsOy",
                    "sole",
                    source="sole",
                    exceptions=("surface.exits.baseline", "policy.prefer[0]"),
                    replacements=(("policy.prefer[0]", "policy.prefer[1]"),),
                ),
            ],
            ["default", "ss03+ss05"],
        )
        assert text == (
            '{"format":"ams-outgoing-request/1","configs":["default","ss03+ss05"],"mappings":['
            '{"ligature":"qsDay_qsEat","stance":"full","source":null,"exceptions":[],"replacements":{}},'
            '{"ligature":"qsTea_qsOy","stance":"sole","source":"sole","exceptions":["surface.exits.baseline","policy.prefer[0]"],'
            '"replacements":{"policy.prefer[0]":"policy.prefer[1]"}}]}'
        )

    def test_the_canned_answers_hold_a_pair_of_projections_per_configuration(self):
        """The canned-answer document holds, for each mapping and configuration, the actual projection's case results and the expected one's, a list of strings or `null` each."""
        text = kernel_io.outgoing_answers_json([[(["a\tb"], None), (None, [])]])
        assert text == '{"format":"ams-outgoing-answers/1","answers":[[[["a\\tb"],null],[null,[]]]]}'


@pytest.mark.parametrize("case", ["mini", "inventory", "live"])
class TestTheCrateEchoesTheKernRequestByteForByte:
    """Checks that the crate's kern request ingest loses nothing, as the spec-echo test checks the dump's: `kern-echo` parses the request into the crate's model and emits it again from that model alone, so a `KernRecord`, `KernFollower`, `KernGlyph`, `KernGroup` or `GlyphRecord` field the crate does not carry, or a request key it reads otherwise, shows up as a byte difference. The mini case carries a kern record of every key, a kern glyph and a kern group (`_kerned_mini`); the inventory case the same with an inventory section (`INVENTORY`); the live case every kern record of the live alphabet."""

    def test_the_request_comes_back_out_of_the_binary_unchanged(self, case, live_spec, tmp_path):
        subject = live_spec if case == "live" else _kerned_mini()
        path = tmp_path / f"kern-request-{case}.json"
        path.write_text(_kern_request(subject, INVENTORY if case == "inventory" else None) + "\n")
        kernel_exec.ensure_built()
        finished = kernel_exec._run_kernel(
            [str(kernel_exec.BINARY), "kern-echo", str(path)], "kern-echo", timeout=kernel_exec.TIMEOUT
        )
        written = path.read_bytes()
        assert (
            finished.returncode == 0
        ), f"the kernel exited {finished.returncode}: {finished.stderr.decode(errors='replace').strip()}"
        assert finished.stderr == b""
        assert finished.stdout == written, _first_difference(written, finished.stdout)
