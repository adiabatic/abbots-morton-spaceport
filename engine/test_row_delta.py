"""Tests for the segment format, engine/pipeline/row_delta.py, whose module docstring states the format: the head as the single commit point and its integrity checks, the parts no head lists, the segment header's generation check, and the keyed merge readers stream. The keyed segments here are written in the test (`_keyed_segment`), line for line as the crate's `build-tables` writes the windows rows'."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from engine.pipeline import row_delta

OUTPUT = "rows.ndjson.gz"


def _base(directory: Path, rows: list[bytes], generation: int = 0) -> row_delta.Part:
    def fill(stream) -> tuple[int, int]:
        stream.write(b'{"format": "rows"}\n')
        for row in rows:
            stream.write(row)
        return len(rows), sum(map(len, rows))

    return row_delta.write_part(directory, row_delta.base_name(OUTPUT, generation), fill)


def _head(
    generation: int, content: int, base: row_delta.Part, segments: tuple[row_delta.Part, ...] = ()
) -> row_delta.Head:
    return row_delta.Head(OUTPUT, generation, content, {}, base, segments, row_delta.MERGE_KEY)


def _keyed_segment(directory: Path, number: int, rows: list[bytes], generation: int = 0) -> row_delta.Part:
    def fill(stream) -> tuple[int, int]:
        stream.write(row_delta.segment_header(OUTPUT, generation, number, row_delta.MERGE_KEY))
        for row in rows:
            stream.write(row)
        return len(rows), sum(map(len, rows))

    return row_delta.write_part(directory, row_delta.segment_name(OUTPUT, generation, number), fill)


def _key(row: bytes) -> list[bytes]:
    return row[: row.rindex(b"\t")].split(b"\t")


def _tombstone_key(payload: bytes) -> list[bytes]:
    return payload.rstrip(b"\n").split(b"\t")


def _materialized(directory: Path) -> list[bytes]:
    head = row_delta.read_head(directory, OUTPUT)
    assert head is not None
    with row_delta.open_parts(directory, head, sha256=True) as opened:
        opened.handles[0].seek(0)
        with gzip.GzipFile(fileobj=opened.handles[0], mode="rb") as stream:
            next(stream)
            segments = [
                row_delta.keyed_segment_rows(handle, OUTPUT, head.generation, number)
                for number, handle in enumerate(opened.handles[1:], start=1)
            ]
            return list(row_delta.merge_keyed(stream, segments, _key, _tombstone_key))


def test_a_reader_refuses_a_part_that_is_not_the_one_its_head_records(tmp_path):
    """The head records each part's size and sha256. A reader that seeks checks the size, and one that reads every byte checks the sha256 too, so a part rewritten under its head, whatever its size, is refused rather than read."""
    base = _base(tmp_path, [b"a\t1\n", b"b\t1\n"])
    head = _head(0, 0, base)
    row_delta.commit(tmp_path, head)
    path = tmp_path / base.name
    raw = path.read_bytes()
    with row_delta.open_parts(tmp_path, head, sha256=True):
        pass
    path.write_bytes(raw + b"\0")
    with pytest.raises(row_delta.HeadError, match="bytes its head records"):
        row_delta.open_parts(tmp_path, head)
    path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    with row_delta.open_parts(tmp_path, head):
        pass
    with pytest.raises(row_delta.HeadError, match="sha256"):
        row_delta.open_parts(tmp_path, head, sha256=True)
    path.unlink()
    with pytest.raises(row_delta.HeadError, match="missing"):
        row_delta.open_parts(tmp_path, head)


def test_a_part_no_head_lists_is_ignored_and_the_next_writer_deletes_it(tmp_path):
    """A failed pass can leave a written part that no head lists: a segment or a base of the next generation. A reader opens only the parts its head lists, and the next commit deletes every part of the output the new head does not list, the older generation's among them, and leaves a staging file, which is its writer's to delete before it writes (`remove_staging`)."""
    base = _base(tmp_path, [b"a\t1\n"])
    head = _head(0, 0, base)
    row_delta.commit(tmp_path, head)
    stray = _keyed_segment(tmp_path, 1, [b"+\ta\t9\n"])
    _base(tmp_path, [b"z\t1\n"], generation=1)
    (tmp_path / f"{row_delta.segment_name(OUTPUT, 0, 2)}.partial").write_bytes(b"")
    assert _materialized(tmp_path) == [b"a\t1\n"]
    following = _base(tmp_path, [b"b\t1\n"], generation=1)
    removed = row_delta.commit(tmp_path, _head(1, 1, following))
    assert removed == sorted([base.name, stray.name])
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [row_delta.head_name(OUTPUT), following.name, f"{row_delta.segment_name(OUTPUT, 0, 2)}.partial"]
    )
    assert _materialized(tmp_path) == [b"b\t1\n"]
    assert row_delta.remove_staging(tmp_path, OUTPUT) == [f"{row_delta.segment_name(OUTPUT, 0, 2)}.partial"]
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [row_delta.head_name(OUTPUT), following.name]
    )


def test_a_segment_whose_header_names_another_generation_is_refused(tmp_path):
    """A segment's rows index its generation's base, so its header names the generation and its number, and a reader refuses a segment the head lists under another, as when an old head is paired with a refolded base, instead of merging its rows against the wrong base."""
    base = _base(tmp_path, [b"a\t1\n", b"b\t1\n"])
    forged = _keyed_segment(tmp_path, 1, [b"+\ta\t2\n"], generation=1)
    listed = row_delta.segment_name(OUTPUT, 0, 1)
    (tmp_path / forged.name).rename(tmp_path / listed)
    head = _head(0, 0, base, (row_delta.Part(listed, forged.size, forged.sha256, 1, 7),))
    row_delta.commit(tmp_path, head)
    with pytest.raises(row_delta.HeadError, match="generation 1"):
        _materialized(tmp_path)
    document = json.loads(row_delta.head_path(tmp_path, OUTPUT).read_text())
    document["segments"][0]["name"] = row_delta.segment_name(OUTPUT, 1, 1)
    row_delta.head_path(tmp_path, OUTPUT).write_text(json.dumps(document))
    with pytest.raises(row_delta.HeadError, match="as segment 1 of generation 0"):
        row_delta.read_head(tmp_path, OUTPUT)


def test_the_fold_is_due_once_the_segments_reach_the_base_or_the_cap(monkeypatch):
    """The fold is due once the segments' row bytes reach the base's or their count reaches the cap."""
    base = row_delta.Part(row_delta.base_name(OUTPUT, 0), 1, "", 10, 100)
    segment = row_delta.Part(row_delta.segment_name(OUTPUT, 0, 1), 1, "", 1, 10)
    assert not row_delta.fold_due(_head(0, 0, base))
    assert not row_delta.fold_due(_head(0, 0, base, (segment,) * 9))
    assert row_delta.fold_due(_head(0, 0, base, (segment,) * 10))
    assert row_delta.fold_due(_head(0, 0, base, (segment,) * 3), cap=3)
    monkeypatch.setattr(row_delta, "SEGMENT_CAP", 2)
    assert row_delta.fold_due(_head(0, 0, base, (segment,) * 2))


def test_a_keyed_merge_lets_the_latest_part_win_at_each_key_and_says_so_in_every_header(tmp_path):
    """Parts that merge by key: the head and every segment header say so, a segment's rows are upserts and tombstones in key order, and the merge yields the live rows in key order, the latest part's row winning at each key, a tombstone removing it, and a key no earlier part holds added. Keys compare field by field, so `a\\tb` sorts before `ab`, as the crate sorts them, and a segment out of key order is refused."""
    base_rows = [b"a\tb\t1\n", b"ab\t\t1\n", b"c\tc\t1\n"]
    base = _base(tmp_path, base_rows)
    first = _keyed_segment(tmp_path, 1, [b"+\ta\tb\t2\n", b"-\tc\tc\n", b"+\td\td\t2\n"])
    second = _keyed_segment(tmp_path, 2, [b"+\ta\tb\t3\n", b"+\tc\tc\t3\n", b"-\td\td\n", b"-\tz\tz\n"])
    head = _head(0, 2, base, (first, second))
    row_delta.commit(tmp_path, head)
    assert json.loads(row_delta.head_path(tmp_path, OUTPUT).read_text())["merge"] == "key"
    read = row_delta.read_head(tmp_path, OUTPUT)
    assert read is not None and read == head
    assert _materialized(tmp_path) == [b"a\tb\t3\n", b"ab\t\t1\n", b"c\tc\t3\n"]
    backwards = [(row_delta.UPSERT, b"b\tb\t1\n"), (row_delta.UPSERT, b"a\ta\t1\n")]
    with pytest.raises(ValueError, match="out of key order"):
        list(row_delta.merge_keyed(iter(base_rows), [backwards], _key, _tombstone_key))


def test_one_output_folds_a_pass_and_one_at_its_overrun_folds_anyway(monkeypatch, tmp_path):
    """At most one output holds a pass's fold: under a cycle's run the claim is a file in the cycle's directory naming the run and the output, so a second output loses it for the rest of that run, the holder keeps it, and the next run's first claimant takes it over. Outside a cycle the process holds it, one a cycle directory. An output whose segments reach its cap plus `FOLD_OVERRUN` folds whatever the claim says, and one below that waits."""
    from engine.tools import cycle_paths, cycle_timings

    assert row_delta.CYCLE_RUN_ENV == cycle_timings.CYCLE_RUN_ENV
    monkeypatch.setattr(cycle_paths, "CYCLE_VAR", tmp_path / "process")
    assert row_delta.claim_fold("windows-default.tsv.gz")
    assert row_delta.claim_fold("windows-default.tsv.gz")
    assert not row_delta.claim_fold("windows-ss03.tsv.gz")
    monkeypatch.setattr(cycle_paths, "CYCLE_VAR", tmp_path / "cycle")
    monkeypatch.setenv(row_delta.CYCLE_RUN_ENV, "run-1")
    assert row_delta.claim_fold("windows-ss03.tsv.gz")
    assert not row_delta.claim_fold("another-output.tsv.gz")
    assert row_delta.claim_fold("windows-ss03.tsv.gz")
    claim = tmp_path / "cycle" / cycle_paths.FOLD_CLAIM_NAME
    assert json.loads(claim.read_text()) == {"run": "run-1", "output": "windows-ss03.tsv.gz"}
    monkeypatch.setenv(row_delta.CYCLE_RUN_ENV, "run-2")
    assert row_delta.claim_fold("another-output.tsv.gz")
    assert not row_delta.claim_fold("windows-ss03.tsv.gz")
    base = row_delta.Part(row_delta.base_name(OUTPUT, 0), 1, "", 10, 1000)
    segment = row_delta.Part(row_delta.segment_name(OUTPUT, 0, 1), 1, "", 1, 10)
    waiting = _head(0, 0, base, (segment,) * (row_delta.SEGMENT_CAP + row_delta.FOLD_OVERRUN - 1))
    assert row_delta.fold_due(waiting) and not row_delta.fold_forced(waiting)
    at_overrun = _head(0, 0, base, (segment,) * (row_delta.SEGMENT_CAP + row_delta.FOLD_OVERRUN))
    assert row_delta.fold_forced(at_overrun)


def test_a_segment_of_another_merge_and_a_head_that_names_none_are_refused(tmp_path):
    """Every segment header repeats how its output's parts merge, so the keyed stream reader refuses a header that names another merge, and a head that names none, or one this format does not have, is refused."""
    other = row_delta.write_part(
        tmp_path,
        row_delta.segment_name(OUTPUT, 0, 1),
        lambda stream: (stream.write(row_delta.segment_header(OUTPUT, 0, 1, "probe")), (0, 0))[1],
    )
    with open(tmp_path / other.name, "rb") as handle:
        with pytest.raises(
            row_delta.HeadError, match="merges by key, and segment 1's header says it merges by probe"
        ):
            list(row_delta.keyed_segment_rows(handle, OUTPUT, 0, 1))
    base = row_delta.Part(row_delta.base_name(OUTPUT, 0), 1, "", 1, 14)
    row_delta.commit(tmp_path, row_delta.Head(OUTPUT, 0, 0, {}, base, (other,), row_delta.MERGE_KEY))
    read = row_delta.read_head(tmp_path, OUTPUT)
    assert read is not None and read.merge == row_delta.MERGE_KEY
    assert set(read.document()["base"]) == {"name", "size", "sha256", "rows", "rows_bytes"}
    document = json.loads(row_delta.head_path(tmp_path, OUTPUT).read_text())
    document["merge"] = "probe"
    row_delta.head_path(tmp_path, OUTPUT).write_text(json.dumps(document))
    with pytest.raises(row_delta.HeadError, match="merges its parts by 'probe'"):
        row_delta.read_head(tmp_path, OUTPUT)
    del document["merge"]
    row_delta.head_path(tmp_path, OUTPUT).write_text(json.dumps(document))
    with pytest.raises(row_delta.HeadError, match="merges its parts by None"):
        row_delta.read_head(tmp_path, OUTPUT)
