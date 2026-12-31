"""Tests for the deep replay's decisions, with the walk stubbed out: which runes it walks after an edit, which inputs it refuses, what its structure stamp covers, what it records on a pass and withdraws on a failure, how the cycle reports its status, the units it walks in and the width it walks them at, and the memo ceiling it passes to the kernel. Each unit's walk is a `kernel_exec.replay_strings` call. The build's own length-4 replay exercises it everywhere except the `memo_windows` and `last` keywords, which the build never passes. `TestTheStringReplay` in engine/test_kernel_exec.py tests both through the subcommand."""

import json
from types import SimpleNamespace
from typing import cast

import pytest

from engine.pipeline import conform, spec_load
from engine.pipeline.model import ResolvedSpec
from engine.tools import cycle_paths, green_record, skip_keys
from engine.tools import deep_replay, deep_sweep, write_meter

RUNES = {"qsPea": "p1", "qsTea": "t1", "qsIt": "i1"}
JOURNAL: list = []
STRUCTURE = {"stamp": "structure-1"}


# The stub spec's alphabet: its boundary token and its three letters, in code point order.
ALPHABET = (" ", "\ue650", "\ue652", "\ue670")


class Spec:
    """Three letters with code points and one boundary token, an alphabet of four symbols (`ALPHABET`)."""

    runes = {
        name: SimpleNamespace(codepoint=codepoint)
        for name, codepoint in zip(RUNES, (0xE650, 0xE652, 0xE670), strict=True)
    }
    registry = SimpleNamespace(boundary_tokens={"space": SimpleNamespace(codepoint=0x20)})


def every_text(max_length: int, symbols: int = len(ALPHABET)) -> int:
    return sum(symbols**length for length in range(1, max_length + 1))


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A stub repo root: rune digests come from `RUNES`, the table's stamp counts as current, the table's head reads the same before and after a walk, the structure stamp reads `STRUCTURE["stamp"]`, each rune's closure is itself, the combinations walked are the settlement configurations, each over every text, the kernel counts as built, `AMS_DEEP_REPLAY_MEMO_WINDOWS` and `AMS_DEEP_REPLAY_THREADS` are unset so the walk uses the default ceiling and width whatever the developer's shell sets, and every record is redirected into tmp_path."""
    store = tmp_path / "engine" / "out" / "deep-replay-green.json"
    monkeypatch.setattr(deep_replay, "targeted_configs", lambda spec: conform.SETTLEMENT_CONFIGS)
    monkeypatch.setattr(conform, "combined_groups", lambda spec, config: ())
    monkeypatch.setattr(conform, "renamed_runes", lambda spec, config: frozenset({"qsTea"}))
    monkeypatch.delenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", raising=False)
    monkeypatch.delenv("AMS_DEEP_REPLAY_THREADS", raising=False)
    monkeypatch.setattr(deep_replay.ams_program, "ensure_current", lambda: None)
    monkeypatch.setattr(deep_replay, "ROOT", tmp_path)
    monkeypatch.setattr(cycle_paths, "DEEP_REPLAY_GREEN", store)
    monkeypatch.setattr(deep_replay, "tables_stamped", lambda: True)
    monkeypatch.setattr(deep_replay, "table_head", lambda: "head-1")
    STRUCTURE["stamp"] = "structure-1"
    monkeypatch.setattr(
        deep_replay, "deep_replay_structure_stamp", lambda root=None, spec=None: STRUCTURE["stamp"]
    )
    monkeypatch.setattr(
        skip_keys, "deep_replay_structure_stamp", lambda root=None, spec=None: STRUCTURE["stamp"]
    )
    JOURNAL.clear()
    monkeypatch.setattr(
        deep_replay, "record_check", lambda result, **kw: JOURNAL.append((result.outcome, kw.get("argv")))
    )
    monkeypatch.setattr(deep_replay, "load_default_spec", lambda: Spec())
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(RUNES))
    monkeypatch.setattr(
        deep_replay.spec_load, "rune_closure", lambda spec: {name: frozenset({name}) for name in RUNES}
    )
    return tmp_path


def _stub_walk(
    monkeypatch,
    walked=None,
    disagree=None,
    ceilings=None,
    calls=None,
    disagree_on=None,
    short=None,
):
    """Stub `kernel_exec.replay_strings` with a unit's walk as the kernel answers it over `ALPHABET`: one combination on one thread, every text ending in the unit's symbol walked in one window settle, nothing skipped. `walked` and `ceilings` get one entry a run, from the run's first unit; `calls` gets every unit's combination and symbol as it starts. `disagree` makes a unit fail with that message, every unit or only the `disagree_on` one. The `short` unit answers one text fewer than it should."""

    def fake(
        spec,
        out_dir,
        configs,
        *,
        max_length,
        families,
        threads,
        memo_windows,
        last,
        timings=False,
    ):
        (config,) = configs
        assert threads == 1
        if calls is not None:
            calls.append((config, last))
        if (config, last) == (conform.SETTLEMENT_CONFIGS[0], ALPHABET[0]):
            if walked is not None:
                walked.append((max_length, families))
            if ceilings is not None:
                ceilings.append(memo_windows)
        if disagree is not None and disagree_on in (None, (config, last)):
            raise deep_replay.kernel_exec.ReplayDisagreement(disagree)
        texts = sum(len(ALPHABET) ** (length - 1) for length in range(1, max_length + 1))
        if (config, last) == short:
            texts -= 1
        return {config: {"texts": texts, "windows": 1, "skipped": 0}}

    monkeypatch.setattr(deep_replay.kernel_exec, "replay_strings", fake)


def test_a_max_length_at_or_below_the_builds_own_is_refused(bench, monkeypatch):
    _stub_walk(monkeypatch)
    with pytest.raises(SystemExit, match="no deeper than the build's own replay"):
        deep_replay.main(["--max-length", str(skip_keys.CONFORM_MAX_LENGTH_DEFAULT)])


@pytest.mark.parametrize("answers", [(False,), (True, False)])
def test_a_stale_tables_stamp_is_refused(bench, monkeypatch, answers):
    """The walk checks the table's stamp before it reads the rune digests and the structure stamp, and again after, so a source edit saved while it reads them refuses the walk instead of being recorded against a table built before the edit."""
    walked: list = []
    _stub_walk(monkeypatch, walked)
    stamped = iter(answers)
    monkeypatch.setattr(deep_replay, "tables_stamped", lambda: next(stamped))
    with pytest.raises(SystemExit, match="stale relative to the runes"):
        deep_replay.main([])
    assert walked == []


def test_without_a_record_a_bare_walk_walks_every_text_and_records_every_rune(bench, monkeypatch, capsys):
    """With no record there is no last walk to cut a delta against, so the never-run note names the bare walk, and a bare walk says why it covers every text and records every rune at its depth, as `--all` does."""
    walked: list = []
    _stub_walk(monkeypatch, walked)
    status, note = skip_keys.deep_replay_status(bench)
    assert status == "never-run"
    assert note.endswith("run `make replay-deep`, which walks every text")
    assert "ARGS='--max-length 6'" in skip_keys.deep_replay_status(bench, 6)[1]
    assert deep_replay.main(["--threads", "2"]) == 0
    assert walked == [(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT, None)]
    assert (
        "there is no record to cut a delta against, so this walk covers every text" in capsys.readouterr().out
    )
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None
    assert record["files"] == RUNES
    assert record["max_length"] == skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT
    assert skip_keys.deep_replay_status(bench) == (
        "current",
        f"maximum length {skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT}",
    )


def test_without_a_record_a_family_walk_records_only_its_runes(bench, monkeypatch):
    walked: list = []
    _stub_walk(monkeypatch, walked)
    assert deep_replay.main(["--families", "qsTea", "--threads", "2"]) == 0
    assert walked == [(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT, ["qsTea"])]
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None
    assert record["files"] == {"qsTea": "t1"}
    assert record["max_length"] == skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT
    assert record["structure"] == "structure-1"
    assert skip_keys.deep_replay_status(bench)[0] == "due"
    assert (
        "qsIt" in skip_keys.deep_replay_status(bench)[1] and "qsPea" in skip_keys.deep_replay_status(bench)[1]
    )


def test_all_walks_every_text_and_records_every_rune(bench, monkeypatch, capsys):
    walked: list = []
    _stub_walk(monkeypatch, walked)
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert walked == [(skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT, None)]
    assert JOURNAL == [("green", ["--all", "--threads", "1"])]
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None and record["files"] == RUNES
    assert skip_keys.deep_replay_status(bench) == (
        "current",
        f"maximum length {skip_keys.DEEP_REPLAY_MAX_LENGTH_DEFAULT}",
    )
    assert deep_replay.main(["--status"]) == 0
    assert "current" in capsys.readouterr().out


def test_a_rune_edit_walks_the_moved_runes_and_their_readers(bench, monkeypatch):
    """The record holds every rune's digest. After an edit the walk covers the runes whose digest changed plus the runes whose records read them, and the new record holds the new digests beside the unchanged ones."""
    walked: list = []
    _stub_walk(monkeypatch, walked)
    skip_keys.record_deep_replay_green(
        dict(RUNES),
        5,
        "structure-1",
        path=bench / "engine" / "out" / "deep-replay-green.json",
    )
    assert deep_replay.main(["--threads", "1"]) == 0
    assert walked == []
    moved = {**RUNES, "qsPea": "p2"}
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(moved))
    monkeypatch.setattr(
        deep_replay.spec_load,
        "rune_closure",
        lambda spec: {
            "qsPea": frozenset({"qsPea"}),
            "qsTea": frozenset({"qsTea", "qsPea"}),
            "qsIt": frozenset({"qsIt"}),
        },
    )
    assert skip_keys.deep_replay_status(bench)[0] == "due"
    assert "qsPea" in skip_keys.deep_replay_status(bench)[1]
    assert deep_replay.main(["--threads", "3"]) == 0
    assert walked == [(5, ["qsPea", "qsTea"])]
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None and record["files"] == moved
    assert skip_keys.deep_replay_status(bench)[0] == "current"


def test_a_family_walk_covers_the_readers_of_the_runes_it_names(bench, monkeypatch):
    """An edit to a rune can settle the texts of a rune that reads it otherwise. A walk over the edited rune alone would record it as current, and no later walk would reach its readers."""
    walked: list = []
    _stub_walk(monkeypatch, walked)
    record = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=record)
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: {**RUNES, "qsPea": "p2"})
    closure = {name: frozenset({name}) for name in RUNES} | {"qsTea": frozenset({"qsTea", "qsPea"})}
    monkeypatch.setattr(deep_replay.spec_load, "rune_closure", lambda spec: closure)
    assert deep_replay.main(["--families", "qsPea", "--threads", "1"]) == 0
    assert walked == [(5, ["qsPea", "qsTea"])]
    assert skip_keys.deep_replay_status(bench)[0] == "current"


def test_a_disagreement_records_nothing(bench, monkeypatch, capsys):
    _stub_walk(
        monkeypatch,
        disagree="(qsBay, qsUtter.mono.ex-y5.ex-ext-1, qsGay, qsIt, qsPea, #EDGE) at position 1 of qsUtter qsBay qsGay qsIt qsPea: settlement says qsBay.sole.en-y5.ex-y0, rules say qsBay.sole.en-y5",
    )
    assert deep_replay.main(["--families", "qsPea", "--threads", "1"]) == 1
    assert green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json") is None
    assert JOURNAL == [("red", ["--families", "qsPea", "--threads", "1"])]
    assert "qsUtter qsBay qsGay qsIt qsPea" in capsys.readouterr().err


def test_a_disagreement_withdraws_the_walked_runes_from_a_green_record(bench, monkeypatch):
    """A red walk over runes the record holds green at their current digests withdraws those runes, so the status reports them due and a bare walk covers them again, while the record keeps the runes the walk did not cover. A red `--all` walk deletes the record."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=path)
    _stub_walk(monkeypatch, disagree="replay disagreement at position 1 of qsPea qsIt")
    assert deep_replay.main(["--families", "qsPea", "--threads", "1"]) == 1
    record = green_record.read_green_record(path)
    assert record is not None
    assert record["files"] == {"qsTea": "t1", "qsIt": "i1"}
    assert record["max_length"] == 5 and record["structure"] == "structure-1"
    status, note = skip_keys.deep_replay_status(bench)
    assert status == "due" and "qsPea" in note and "qsTea" not in note
    walked: list = []
    _stub_walk(monkeypatch, walked)
    assert deep_replay.main(["--threads", "1"]) == 0
    assert walked == [(5, ["qsPea"])]
    assert skip_keys.deep_replay_status(bench)[0] == "current"
    _stub_walk(monkeypatch, disagree="replay disagreement at position 1 of qsTea qsIt")
    assert deep_replay.main(["--all", "--threads", "1"]) == 1
    assert green_record.read_green_record(path) is None
    assert skip_keys.deep_replay_status(bench)[0] == "never-run"


def test_a_disagreeing_bare_walk_withdraws_the_moved_runes_and_their_readers(bench, monkeypatch):
    """A red walk whose runes come from the record withdraws every rune it walked, including a reader whose own digest has not changed, and keeps the rest of the record, so the status names the reader due instead of reporting "nothing moved"."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=path)
    moved = {**RUNES, "qsPea": "p2"}
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(moved))
    monkeypatch.setattr(
        deep_replay.spec_load,
        "rune_closure",
        lambda spec: {
            "qsPea": frozenset({"qsPea"}),
            "qsTea": frozenset({"qsTea", "qsPea"}),
            "qsIt": frozenset({"qsIt"}),
        },
    )
    walked: list = []
    _stub_walk(monkeypatch, walked, disagree="replay disagreement at position 1 of qsTea qsPea")
    assert deep_replay.main(["--threads", "1"]) == 1
    assert walked == [(5, ["qsPea", "qsTea"])]
    record = green_record.read_green_record(path)
    assert record is not None
    assert record["files"] == {"qsIt": "i1"}
    assert record["max_length"] == 5 and record["structure"] == "structure-1"
    status, note = skip_keys.deep_replay_status(bench)
    assert status == "due" and "qsTea" in note


def test_the_walk_hands_the_binary_its_memo_ceiling(bench, monkeypatch, capsys):
    """Every walk passes the kernel a memo ceiling: `DEEP_REPLAY_MEMO_WINDOWS` when `AMS_DEEP_REPLAY_MEMO_WINDOWS` is unset, its value when set, and a `RuntimeError` before any walk when the value is not a count. The per-combination line reports `windows` as window settles, because a window can be settled again after a memo release. The journal line records the walk's peak RSS beside its elapsed time, which `make cycle-timings ARGS='--by-step'` prints for `check:replay-deep`."""
    ceilings: list = []
    _stub_walk(monkeypatch, ceilings=ceilings)
    checks: list = []
    monkeypatch.setattr(deep_replay, "record_check", lambda result, **kw: checks.append((result.outcome, kw)))
    monkeypatch.setattr(deep_replay.peak_rss, "peak_rss_children_bytes", lambda: 123)
    assert deep_replay.main(["--families", "qsTea", "--threads", "1"]) == 0
    assert ceilings == [deep_replay.DEEP_REPLAY_MEMO_WINDOWS]
    out = capsys.readouterr().out
    assert f"at most {deep_replay.DEEP_REPLAY_MEMO_WINDOWS} windows memoized per walk" in out
    assert f"deep replay[default]: {every_text(5)} texts, {len(ALPHABET)} window settles, 0 skipped" in out
    assert [(outcome, kw["peak_rss_bytes"]) for outcome, kw in checks] == [("green", 123)]
    assert isinstance(checks[0][1]["written"], write_meter.WriteFigure)
    monkeypatch.setenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", "2000000")
    assert deep_replay.main(["--families", "qsTea", "--threads", "1"]) == 0
    assert ceilings == [deep_replay.DEEP_REPLAY_MEMO_WINDOWS, 2_000_000]
    assert "at most 2000000 windows memoized per walk" in capsys.readouterr().out
    monkeypatch.setenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", "2M")
    with pytest.raises(RuntimeError, match="AMS_DEEP_REPLAY_MEMO_WINDOWS"):
        deep_replay.main(["--families", "qsTea", "--threads", "1"])
    assert len(ceilings) == 2
    monkeypatch.delenv("AMS_DEEP_REPLAY_MEMO_WINDOWS")
    _stub_walk(monkeypatch, disagree="replay disagreement at position 1 of qsTea qsIt")
    assert deep_replay.main(["--families", "qsTea", "--threads", "1"]) == 1
    assert [(outcome, kw["peak_rss_bytes"]) for outcome, kw in checks[2:]] == [("red", 123)]
    assert isinstance(checks[2][1]["written"], write_meter.WriteFigure)


def _heads(monkeypatch, *answers):
    """Read the table's head through the real `deep_sweep.table_head`, with `table.read_head_line` answering each of `answers` in turn: a head with those stamps, or an exception it raises."""
    queue = iter(answers)

    def read(out_dir):
        answer = next(queue)
        if isinstance(answer, BaseException):
            raise answer
        return SimpleNamespace(stamps=answer), b""

    monkeypatch.setattr(deep_replay, "table_head", deep_sweep.table_head)
    monkeypatch.setattr(deep_sweep.table, "read_head_line", read)


HEAD = {
    "inputs": "sources-1",
    "table_digest": "table-1",
    "head_file": {"name": "h", "size": 1, "sha256": "s"},
}


def _edit_mid_walk(monkeypatch, current: dict[str, str]):
    """Have every rune digest read come from `current`, and edit qsIt in it while the first unit walks, as a rune saved to disk with no build after it."""
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(current))
    walk = deep_replay.kernel_exec.replay_strings

    def editing(*args, **kwargs):
        current["qsIt"] = "i2"
        return walk(*args, **kwargs)

    monkeypatch.setattr(deep_replay.kernel_exec, "replay_strings", editing)


def test_a_rune_edited_mid_walk_under_a_held_head_records_the_walk_at_the_digests_it_read_first(
    bench, monkeypatch, capsys
):
    """A rune edit that no build follows leaves the tables every unit read and the spec the walk loaded the ones the digests read at the start describe, so the walk is recorded at those digests, and the status then names the edited rune as moved since."""
    _stub_walk(monkeypatch)
    _heads(monkeypatch, HEAD, dict(HEAD))
    _edit_mid_walk(monkeypatch, dict(RUNES))
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    record = green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json")
    assert record is not None and record["files"] == RUNES
    assert "green at maximum length" in capsys.readouterr().out
    assert deep_replay.main(["--status"]) == 1
    assert "deep replay: due — qsIt moved since the last walk" in capsys.readouterr().out


@pytest.mark.parametrize(
    "after",
    [
        {**HEAD, "inputs": "sources-2"},
        {**HEAD, "table_digest": "table-2"},
        {**HEAD, "head_file": {**HEAD["head_file"], "sha256": "t"}},
        ValueError("the head file is not the one the head records"),
        FileNotFoundError("no windows head"),
    ],
)
def test_a_head_rewritten_or_unread_after_the_walk_records_nothing(bench, monkeypatch, capsys, after):
    """A build that commits other tables while the walk runs hands its later units those, so a head whose stamps moved records nothing, and so does a head that does not read once the walk ends, as a build caught partway leaves it."""
    _stub_walk(monkeypatch)
    _heads(monkeypatch, HEAD, after)
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json") is None
    assert "changed or did not read while it ran — green not recorded" in capsys.readouterr().out


@pytest.mark.parametrize("after", [HEAD, OSError("no windows head")], ids=["read-after", "unread-after"])
def test_a_head_that_does_not_read_before_the_walk_records_nothing(bench, monkeypatch, capsys, after):
    """A head that does not read before the walk records nothing, whether or not it reads once the walk ends, so two head reads that both fail do not match each other."""
    _stub_walk(monkeypatch)
    _heads(monkeypatch, OSError("no windows head"), after)
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json") is None
    assert "green not recorded" in capsys.readouterr().out


def test_a_family_walk_deeper_than_the_record_stays_at_the_depth_its_carried_runes_reached(
    bench, monkeypatch, capsys
):
    """A family walk deeper than the record carries the runes it did not walk at the depth they were walked to, so the record stays at that depth, the status at the walk's depth is due and names the bare walk at that depth, which walks every text, and the green line says where the record stays. An `--all` walk at that depth raises it too."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=path)
    _stub_walk(monkeypatch)
    assert deep_replay.main(["--families", "qsTea", "--max-length", "6", "--threads", "1"]) == 0
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == RUNES and record["max_length"] == 5
    status, note = skip_keys.deep_replay_status(bench, 6)
    assert status == "due" and note.endswith("run `make replay-deep ARGS='--max-length 6'`")
    assert (
        "green at maximum length 6 — deep-replay-green.json stays at maximum length 5"
        in capsys.readouterr().out
    )
    assert deep_replay.main(["--all", "--max-length", "6", "--threads", "1"]) == 0
    assert skip_keys.deep_replay_status(bench, 6) == ("current", "maximum length 6")


def test_a_bare_walk_deeper_than_the_record_walks_every_text_and_raises_it(bench, monkeypatch, capsys):
    """A bare walk deeper than the record walks every text although nothing moved, says why, and records every rune at its depth, after which a bare walk at or below that depth finds nothing moved. A red one deletes the record, as a red `--all` walk does."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=path)
    walked: list = []
    _stub_walk(monkeypatch, walked)
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 0
    assert walked == [(6, None)]
    assert "the record holds maximum length 5, so raising it to 6 walks every text" in capsys.readouterr().out
    assert skip_keys.deep_replay_status(bench, 6) == ("current", "maximum length 6")
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 0
    assert deep_replay.main(["--threads", "1"]) == 0
    assert walked == [(6, None)]
    _stub_walk(monkeypatch, walked, disagree="replay disagreement at position 1 of qsPea qsIt")
    assert deep_replay.main(["--max-length", "7", "--threads", "1"]) == 1
    assert walked == [(6, None), (7, None)]
    assert green_record.read_green_record(path) is None


def test_a_bare_walk_deeper_than_the_record_walks_every_text_when_runes_moved(bench, monkeypatch, capsys):
    """With a rune moved, a bare walk deeper than the record walks every text rather than the moved runes' texts, and records every rune at its depth. A record without a maximum length counts as shallower than any walk."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 5, "structure-1", path=path)
    moved = {**RUNES, "qsPea": "p2"}
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(moved))
    walked: list = []
    _stub_walk(monkeypatch, walked)
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 0
    assert walked == [(6, None)]
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == moved and record["max_length"] == 6
    path.write_text(json.dumps({"fingerprint": "f", "structure": "structure-1", "files": moved}))
    assert deep_replay.main(["--threads", "1"]) == 0
    assert walked == [(6, None), (5, None)]
    assert (
        "the record holds no maximum length, so raising it to 5 walks every text" in capsys.readouterr().out
    )


def test_a_shallower_walk_or_sweep_over_unchanged_runes_keeps_a_deeper_record(bench, monkeypatch, capsys):
    """A walk or a deep sweep's refresh shallower than the record keeps the recorded depth when every rune it covers has the digest the record holds, under the record's structure stamp, and the green line says so. A changed rune records the shallower depth, since the deeper walk never settled what changed, and a moved structure stamp leaves the record no claim, so the walk records its own depth."""
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 6, "structure-1", path=path)
    _stub_walk(monkeypatch)
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert skip_keys.deep_replay_status(bench, 6) == ("current", "maximum length 6")
    assert (
        "green at maximum length 5 — deep-replay-green.json keeps maximum length 6" in capsys.readouterr().out
    )
    assert deep_sweep.refresh_deep_replay(5, 5, dict(RUNES), "structure-1") == skip_keys.ReplayDepths(6)
    assert deep_sweep.refresh_deep_replay(
        5, 5, {**RUNES, "qsIt": "i2"}, "structure-1"
    ) == skip_keys.ReplayDepths(5)
    skip_keys.record_deep_replay_green(dict(RUNES), 6, "structure-1", path=path)
    STRUCTURE["stamp"] = "structure-2"
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert skip_keys.deep_replay_status(bench, 6)[0] == "due"


def test_a_deeper_record_is_current_and_a_shallower_one_is_due(bench, monkeypatch):
    """A record at or past the depth asked about is current. A due status names the bare walk at the depth asked about, which clears it whether or not the record reaches that depth, since a bare walk past the record's depth walks every text."""
    skip_keys.record_deep_replay_green(
        dict(RUNES),
        6,
        "structure-1",
        path=bench / "engine" / "out" / "deep-replay-green.json",
    )
    monkeypatch.setattr("engine.pipeline.fingerprint.rune_digests", lambda root: dict(RUNES))
    assert skip_keys.deep_replay_status(bench, 5) == ("current", "maximum length 6")
    status, note = skip_keys.deep_replay_status(bench, 7)
    assert status == "due" and note.endswith("run `make replay-deep ARGS='--max-length 7'`")
    monkeypatch.setattr("engine.pipeline.fingerprint.rune_digests", lambda root: {**RUNES, "qsPea": "p2"})
    assert skip_keys.deep_replay_status(bench, 5)[1].endswith("run `make replay-deep`")
    assert skip_keys.deep_replay_status(bench, 6)[1].endswith("run `make replay-deep ARGS='--max-length 6'`")
    assert skip_keys.deep_replay_status(bench, 7)[1].endswith("run `make replay-deep ARGS='--max-length 7'`")


def test_a_moved_structure_stamp_makes_the_replay_due_and_walks_every_text(bench, monkeypatch, capsys):
    """The structure stamp is the record's identity beside the rune digests, so when it moves the status is due though no rune moved, `--status` says so, a family walk keeps no claim or depth the record held for another rune, and a bare walk covers every text and records the new stamp at its own depth."""
    walked: list = []
    _stub_walk(monkeypatch, walked)
    path = bench / "engine" / "out" / "deep-replay-green.json"
    skip_keys.record_deep_replay_green(dict(RUNES), 6, "structure-1", path=path)
    assert skip_keys.deep_replay_status(bench, 5) == ("current", "maximum length 6")
    STRUCTURE["stamp"] = "structure-2"
    status, note = skip_keys.deep_replay_status(bench, 5)
    assert status == "due" and "the kernel" in note and note.endswith("which walks every text")
    assert deep_replay.main(["--status"]) == 1
    assert "deep replay: due — the kernel" in capsys.readouterr().out
    assert deep_replay.main(["--families", "qsTea", "--threads", "1"]) == 0
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == {"qsTea": "t1"}
    assert record["structure"] == "structure-2" and record["max_length"] == 5
    skip_keys.record_deep_replay_green(dict(RUNES), 6, "structure-1", path=path)
    capsys.readouterr()
    assert deep_replay.main(["--threads", "1"]) == 0
    assert walked[-1] == (5, None)
    assert (
        "capability features moved since the last walk, so this walk covers every text"
        in capsys.readouterr().out
    )
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == RUNES
    assert record["structure"] == "structure-2" and record["max_length"] == 5
    assert skip_keys.deep_replay_status(bench, 5) == ("current", "maximum length 5")


def test_the_structure_stamp_hashes_the_kernel_the_structure_and_the_capabilities(tmp_path, monkeypatch):
    """The deep replay's structure stamp moves with the kernel package's code and manifest, the workspace's lock, the cross-rune structure and the capability features. A whole-line comment of the kernel's and an edit to the build-side Python leave it alone."""
    kernel = tmp_path / "engine" / "kernel-blood"
    kernel.mkdir(parents=True)
    manifest = kernel / "package.blood"
    manifest.write_text('Package { name: "kernel" }\n')
    lock = tmp_path / "engine" / "package.lock"
    lock.write_text("Lock {}\n")
    engine = kernel / "engine.blood"
    engine.write_text("fn settle() -> u8 {\n    1\n}\n")
    compiler = tmp_path / "engine" / "pipeline" / "compile_exec.py"
    compiler.parent.mkdir(parents=True)
    compiler.write_text("RULES = 1\n")
    inputs: dict = {"structure": "s1", "capabilities": ["ss03"]}
    monkeypatch.setattr("engine.pipeline.spec_load.spec_structure_digest", lambda spec: inputs["structure"])
    monkeypatch.setattr(
        "engine.pipeline.spec_load.capability_features", lambda spec: list(inputs["capabilities"])
    )
    spec = cast(ResolvedSpec, Spec())
    base = skip_keys.deep_replay_structure_stamp(tmp_path, spec)
    compiler.write_text("RULES = 2\n")
    engine.write_text("// settles one window\nfn settle() -> u8 {\n    1\n}\n")
    assert skip_keys.deep_replay_structure_stamp(tmp_path, spec) == base
    for edit in (
        lambda: engine.write_text("fn settle() -> u8 {\n    2\n}\n"),
        lambda: lock.write_text("Lock { deps: [] }\n"),
        lambda: manifest.write_text('Package { name: "kernel2" }\n'),
        lambda: inputs.update(structure="s2"),
        lambda: inputs.update(capabilities=["ss03", "ss05"]),
    ):
        before = skip_keys.deep_replay_structure_stamp(tmp_path, spec)
        edit()
        assert skip_keys.deep_replay_structure_stamp(tmp_path, spec) != before


def test_the_width_is_the_cores_or_the_stated_knob(monkeypatch):
    monkeypatch.delenv("AMS_DEEP_REPLAY_THREADS", raising=False)
    monkeypatch.setattr(deep_replay, "usable_cores", lambda: 7)
    assert deep_replay.replay_threads() == 7
    monkeypatch.setenv("AMS_DEEP_REPLAY_THREADS", "2")
    assert deep_replay.replay_threads() == 2
    monkeypatch.setenv("AMS_DEEP_REPLAY_THREADS", "2GB")
    with pytest.raises(RuntimeError):
        deep_replay.replay_threads()


def test_the_memo_ceiling_is_the_stated_knob_or_the_checked_in_default(monkeypatch):
    """The ceiling is `AMS_DEEP_REPLAY_MEMO_WINDOWS` when set and `DEEP_REPLAY_MEMO_WINDOWS` otherwise. A set value that is not a bare decimal count of at least one raises an error naming the variable instead of falling back to the default."""
    monkeypatch.delenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", raising=False)
    assert deep_replay.replay_memo_windows() == deep_replay.DEEP_REPLAY_MEMO_WINDOWS
    monkeypatch.setenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", "2000000")
    assert deep_replay.replay_memo_windows() == 2_000_000
    for stated in ("2M", "0", "-5", "", "2.5e6"):
        monkeypatch.setenv("AMS_DEEP_REPLAY_MEMO_WINDOWS", stated)
        with pytest.raises(RuntimeError, match="AMS_DEEP_REPLAY_MEMO_WINDOWS"):
            deep_replay.replay_memo_windows()


def test_the_units_partition_every_text_and_each_combination_merges_its_own(bench, monkeypatch, capsys):
    """A walk over every text runs one unit per combination and alphabet symbol, each once, at the stated width, and each combination's line sums its own units: every text of its lengths, one window settle a unit."""
    calls: list = []
    _stub_walk(monkeypatch, calls=calls)
    assert deep_replay.main(["--all", "--threads", "3"]) == 0
    assert sorted(calls) == sorted(
        (config, symbol) for config in conform.SETTLEMENT_CONFIGS for symbol in ALPHABET
    )
    out = capsys.readouterr().out
    units = len(conform.SETTLEMENT_CONFIGS) * len(ALPHABET)
    assert f"in {units} units of one combination and one last symbol, 3 at a time" in out
    for config in conform.SETTLEMENT_CONFIGS:
        assert (
            f"deep replay[{config}]: {every_text(5)} texts, {len(ALPHABET)} window settles, 0 skipped" in out
        )


FEW = 7
COMBINED = ("default", "ss03+ss04")


def _stub_combined_walk(
    monkeypatch, calls: list, taken: dict[str, int], narrowed: list | None = None
) -> None:
    """Walk `COMBINED` alone, `ss03+ss04` over the texts that hold a letter of its one group, and stub `kernel_exec.replay_strings` as `_stub_walk` does: `calls` gets each unit's combination and last symbol, `narrowed` each unit's combination and the families it is narrowed to, and `taken` says how many texts a combination walked whole takes."""
    narrowed = [] if narrowed is None else narrowed
    monkeypatch.setattr(deep_replay, "targeted_configs", lambda spec: COMBINED)
    monkeypatch.setattr(conform, "combined_groups", lambda spec, config: ["few"] if "+" in config else [])
    monkeypatch.setattr(conform, "trigger_letters", lambda spec, runes: runes)
    monkeypatch.setattr(
        deep_replay,
        "texts_holding",
        lambda alphabet, groups, length: int(length == 5) * FEW if groups else len(alphabet) ** length,
    )

    def replay(spec, out_dir, configs, *, max_length, last, families, **_):
        (config,) = configs
        calls.append((config, last))
        narrowed.append((config, families))
        if last is None:
            texts, skipped = taken[config], every_text(max_length) - taken[config]
        else:
            texts, skipped = every_text(max_length) // len(ALPHABET), 0
        return {config: {"texts": texts, "windows": 1, "skipped": skipped}}

    monkeypatch.setattr(deep_replay.kernel_exec, "replay_strings", replay)


def test_a_combination_of_few_texts_is_one_unit_and_reports_under_its_name(bench, monkeypatch, capsys):
    """A walk takes `default` a symbol at a time and a combination of few texts in one unit, and reports each combination under its own name. A combination whose texts are not the ones it is counted to take records nothing."""
    calls: list = []
    taken = {"ss03+ss04": FEW}
    _stub_combined_walk(monkeypatch, calls, taken)
    assert deep_replay.main(["--all", "--threads", "1"]) == 0
    assert calls == [*(("default", symbol) for symbol in ALPHABET), ("ss03+ss04", None)]
    out = capsys.readouterr().out
    assert f"deep replay[default]: {every_text(5)} texts" in out
    assert f"deep replay[ss03+ss04]: {FEW} texts" in out
    path = bench / "engine" / "out" / "deep-replay-green.json"
    assert (green_record.read_green_record(path) or {})["files"] == RUNES
    path.unlink()
    taken["ss03+ss04"] = FEW - 1
    with pytest.raises(RuntimeError, match=f"ss03.ss04.* not every one of the {FEW} texts it takes"):
        deep_replay.main(["--all", "--threads", "1"])
    assert green_record.read_green_record(path) is None


def test_a_combination_with_a_set_that_renames_no_letter_of_the_alphabet_is_not_walked():
    """Over an alphabet without the letters ss07 renames, the table is walked under every combination of the other sets and under none with ss07, which the kernel refuses to walk. Over the whole alphabet no combination is left out."""
    live = spec_load.load_default_spec()

    def walked(spec: ResolvedSpec) -> set[str]:
        return {walk.config for walk in deep_replay.walks(spec, 5)}

    assert walked(live) == set(deep_replay.targeted_configs(live))
    few = spec_load.narrowed(live, ("qsIt", "qsPea", "qsTea"))
    assert conform.renamed_runes(live, "ss07") and not conform.renamed_runes(few, "ss07")
    assert walked(few) == {config for config in walked(live) if "ss07" not in config}
    assert {"default", "ss03+ss04+ss05"} <= walked(few)


def test_units_that_miss_a_text_record_nothing(bench, monkeypatch):
    """A combination whose units do not sum to every text of its lengths stops the walk before anything is recorded, so a lost unit cannot pass as a green."""
    _stub_walk(monkeypatch, short=(conform.SETTLEMENT_CONFIGS[-1], ALPHABET[-1]))
    with pytest.raises(RuntimeError, match=f"not every one of the {every_text(5)} texts"):
        deep_replay.main(["--all", "--threads", "2"])
    assert JOURNAL == []
    assert green_record.read_green_record(bench / "engine" / "out" / "deep-replay-green.json") is None


def test_a_disagreeing_unit_stops_the_units_not_yet_started(bench, monkeypatch, capsys):
    """A disagreement in one unit starts none of the units queued behind it, and the walk reports the disagreement and records the red."""
    calls: list = []
    second = (conform.SETTLEMENT_CONFIGS[0], ALPHABET[1])
    _stub_walk(
        monkeypatch,
        calls=calls,
        disagree="replay disagreement at position 1 of qsTea qsPea",
        disagree_on=second,
    )
    assert deep_replay.main(["--all", "--threads", "1"]) == 1
    assert calls == [(conform.SETTLEMENT_CONFIGS[0], ALPHABET[0]), second]
    assert JOURNAL == [("red", ["--all", "--threads", "1"])]
    assert "position 1 of qsTea qsPea" in capsys.readouterr().err


def test_a_green_deep_sweep_refreshes_the_replays_record(tmp_path, monkeypatch):
    """The deep HarfBuzz sweep settles every text it shapes, in `default` alone where a configuration settles it as `default` does, so a passing sweep at the replay's maximum length covers the replay. Its refresh records every rune at the digest the sweep read before it started, under the structure stamp the caller read then."""
    monkeypatch.setattr(
        cycle_paths, "DEEP_REPLAY_GREEN", tmp_path / "engine" / "out" / "deep-replay-green.json"
    )
    deep_sweep.refresh_deep_replay(6, 6, dict(RUNES), "structure-1")
    record = green_record.read_green_record(tmp_path / "engine" / "out" / "deep-replay-green.json")
    assert record is not None and record["files"] == RUNES and record["max_length"] == 6
    assert record["structure"] == "structure-1"
    assert "imports" not in record


def test_a_bare_walk_past_a_deep_sweeps_record_takes_only_the_combinations_the_sweep_left_shallower(
    bench, monkeypatch, capsys
):
    """A green length-6 deep sweep takes the combinations only to `conform.COMBINED_MAX_LENGTH`, so its refresh holds the settlement configurations at 6 and the other combinations at 5. A bare walk at 6 then takes only those combinations, over every text, and the record holds every walk at 6. A red one withdraws the claim for the combinations it walked and keeps the settlement configurations' claims."""
    calls: list = []
    _stub_combined_walk(monkeypatch, calls, {"ss03+ss04": FEW})
    path = bench / "engine" / "out" / "deep-replay-green.json"
    refreshed = deep_sweep.refresh_deep_replay(6, conform.COMBINED_MAX_LENGTH, dict(RUNES), "structure-1")
    assert refreshed == skip_keys.ReplayDepths(5, dict.fromkeys(conform.SETTLEMENT_CONFIGS, 6))
    record = green_record.read_green_record(path)
    assert record is not None and record["max_length"] == 5
    assert record["walk_max_lengths"] == dict.fromkeys(sorted(conform.SETTLEMENT_CONFIGS), 6)
    assert deep_replay.main(["--status"]) == 0
    status, note = skip_keys.deep_replay_status(bench, 6)
    assert status == "due" and "shorter than 6 in every combination but default, ss03" in note
    assert note.endswith("run `make replay-deep ARGS='--max-length 6'`")

    def disagree(*args, **kw):
        raise deep_replay.kernel_exec.ReplayDisagreement("replay disagreement at position 1 of qsTea qsIt")

    monkeypatch.setattr(deep_replay.kernel_exec, "replay_strings", disagree)
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 1
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == RUNES
    assert skip_keys.ReplayDepths.of_record(record).of("default") == 6
    assert skip_keys.ReplayDepths.of_record(record).of("ss03+ss04") is None
    assert skip_keys.deep_replay_status(bench)[0] == "due"

    _stub_combined_walk(monkeypatch, calls, {"ss03+ss04": FEW})
    capsys.readouterr()
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 0
    assert calls == [("ss03+ss04", None)]
    out = capsys.readouterr().out
    assert "so raising ss03+ss04 to 6 walks every text of those" in out
    assert "over every text of ss03+ss04, in 1 units" in out
    assert "green at maximum length 6 — recorded in deep-replay-green.json" in out
    record = green_record.read_green_record(path)
    assert record is not None and record["max_length"] == 6 and "walk_max_lengths" not in record
    assert deep_replay.main(["--status", "--max-length", "6"]) == 0
    assert skip_keys.deep_replay_status(bench, 6) == ("current", "maximum length 6")


def test_a_bare_walk_with_a_rune_moved_takes_the_shallower_combinations_whole_and_the_rest_over_the_moved_families(
    bench, monkeypatch, capsys
):
    """With a rune moved since a deep sweep's refresh, a bare walk at 6 takes the combinations the record holds at 5 over every text and the settlement configurations over the moved runes' families, and records every walk at 6 with the new digest."""
    calls: list = []
    narrowed: list = []
    _stub_combined_walk(monkeypatch, calls, {"ss03+ss04": FEW}, narrowed)
    path = bench / "engine" / "out" / "deep-replay-green.json"
    deep_sweep.refresh_deep_replay(6, conform.COMBINED_MAX_LENGTH, dict(RUNES), "structure-1")
    moved = {**RUNES, "qsPea": "p2"}
    monkeypatch.setattr(deep_replay.fingerprint, "rune_digests", lambda root: dict(moved))
    assert deep_replay.main(["--max-length", "6", "--threads", "1"]) == 0
    assert {(config, None if families is None else tuple(families)) for config, families in narrowed} == {
        ("default", ("qsPea",)),
        ("ss03+ss04", None),
    }
    assert calls[-1] == ("ss03+ss04", None) and len(calls) == len(ALPHABET) + 1
    assert "over every text of ss03+ss04 and 1 families (qsPea) in the others" in capsys.readouterr().out
    record = green_record.read_green_record(path)
    assert record is not None and record["files"] == moved
    assert skip_keys.ReplayDepths.of_record(record) == skip_keys.ReplayDepths(6)


def test_a_record_holds_each_walk_at_the_least_depth_over_its_runes():
    """`ReplayDepths` reads a record without per-walk depths as every walk at its one maximum length, names the walks a record holds at another depth, and says which walks fall short of a depth."""
    old = skip_keys.ReplayDepths.of_record({"max_length": 6})
    assert old.of("ss03+ss04") == 6 and old.reaches(6) and old.describe() == "maximum length 6"
    mixed = skip_keys.ReplayDepths(5, {"default": 6, "ss03": 6, "ss03+ss04": None})
    assert mixed.short_of(["default", "ss03+ss04", "ss04+ss05"], 6) == ["ss03+ss04", "ss04+ss05"]
    assert not mixed.reaches(5) and mixed.claims()
    assert mixed.describe() == "maximum length 5; none in ss03+ss04; 6 in default, ss03"
    assert mixed.shortfall(6) == "every combination but default, ss03"
    assert skip_keys.ReplayDepths(6, {"ss03+ss04": 5}).shortfall(6) == "ss03+ss04"
    assert not skip_keys.ReplayDepths(None, {"ss03": None}).claims()
