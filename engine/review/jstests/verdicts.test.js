import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import {
  createStore,
  changeTime,
  recordVerdict,
  updateNote,
  groupApprove,
  undo,
  assembleExport,
  markExported,
  importVerdicts,
  recentNotes,
  verdictCounts,
  assembleDelta,
  replayDelta,
  wellFormedSet,
  acknowledgeDelta,
  noteServerRecords,
  adoptServerRecord,
  takeServerChanges,
  takeServerClears,
  syncedNote,
  DELTA_FORMAT,
  EXPORT_FORMAT,
} from '../static/verdicts.js';

const verdictRecordSamples = JSON.parse(
  await readFile(new URL('../fixtures/verdict-record-samples.json', import.meta.url), 'utf8'),
);
const deltaSetSamples = JSON.parse(
  await readFile(new URL('../fixtures/delta-set-samples.json', import.meta.url), 'utf8'),
);
test('recordVerdict stores the whole-unit record shape', () => {
  const store = createStore();
  recordVerdict(store, 'u-0413', 'reject', { note: 'junction looks reached-for', at: '2026-06-10T18:21:40Z' });
  assert.deepEqual(store.records.get('u-0413'), {
    unit: 'u-0413',
    verdict: 'reject',
    note: 'junction looks reached-for',
    at: '2026-06-10T18:21:40Z',
  });
  assert.ok(store.unexported.has('u-0413'));
});

test('recordVerdict rejects unknown verdict kinds', () => {
  const store = createStore();
  assert.throws(() => recordVerdict(store, 'u-0001', 'maybe'));
});

test('a null verdict retracts and is undoable', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve', { at: 't1' });
  recordVerdict(store, 'u-0001', null);
  assert.equal(store.records.size, 0);
  const result = undo(store);
  assert.deepEqual(result, { units: ['u-0001'], cursor: 'u-0001' });
  assert.equal(store.records.get('u-0001').verdict, 'approve');
});

test('retracting an absent record is a no-op that pushes no undo action', () => {
  const store = createStore();
  assert.equal(recordVerdict(store, 'u-0001', null), null);
  assert.equal(store.undoStack.length, 0);
  assert.equal(undo(store), null);
});

test('undo restores the previous record, not just deletes', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve', { at: 't1' });
  recordVerdict(store, 'u-0001', 'reject', { at: 't2' });
  const result = undo(store);
  assert.equal(result.cursor, 'u-0001');
  assert.equal(store.records.get('u-0001').verdict, 'approve');
  undo(store);
  assert.equal(store.records.has('u-0001'), false);
});

test('groupApprove only touches unverdicted units, and undoes as one action', () => {
  const store = createStore();
  recordVerdict(store, 'u-0002', 'reject', { at: 't1' });
  const applied = groupApprove(store, ['u-0001', 'u-0002', 'u-0003'], { at: 't2' });
  assert.deepEqual(applied, ['u-0001', 'u-0003']);
  assert.equal(store.records.get('u-0002').verdict, 'reject');
  const result = undo(store);
  assert.deepEqual(result.units, ['u-0001', 'u-0003']);
  assert.equal(result.cursor, 'u-0001');
  assert.equal(store.records.size, 1);
});

test('groupApprove with nothing to do pushes no undo action', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve');
  assert.deepEqual(groupApprove(store, ['u-0001']), []);
  assert.equal(store.undoStack.length, 1);
});

test('updateNote edits the live record and marks it unexported', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve', { at: 't1' });
  markExported(store);
  assert.equal(updateNote(store, 'u-0001', 'hmm'), true);
  assert.equal(store.records.get('u-0001').note, 'hmm');
  assert.ok(store.unexported.has('u-0001'));
  assert.equal(updateNote(store, 'u-0404', 'orphan note'), false);
});

test('assembleExport emits the export document sorted by unit id', () => {
  const store = createStore();
  recordVerdict(store, 'u-0413', 'reject', { note: 'junction looks reached-for', at: '2026-06-10T18:21:40Z' });
  recordVerdict(store, 'u-0412', 'approve', { at: '2026-06-10T18:21:09Z' });
  const doc = assembleExport(store, '2026-06-10T17:02:11Z', '2026-06-10T18:40:02Z');
  assert.deepEqual(doc, {
    format: EXPORT_FORMAT,
    manifest_generated_at: '2026-06-10T17:02:11Z',
    exported_at: '2026-06-10T18:40:02Z',
    verdicts: [
      { unit: 'u-0412', verdict: 'approve', note: '', at: '2026-06-10T18:21:09Z' },
      { unit: 'u-0413', verdict: 'reject', note: 'junction looks reached-for', at: '2026-06-10T18:21:40Z' },
    ],
  });
});

test('export and import round-trip', () => {
  const store = createStore();
  recordVerdict(store, 'u-0412', 'approve', { at: 't1' });
  recordVerdict(store, 'u-0413', 'either', { at: 't2', note: 'fine both ways' });
  recordVerdict(store, 'u-0414', 'neither', { at: 't3', note: 'both joins look wrong' });
  recordVerdict(store, 'u-0415', 'identical', { at: 't4', note: 'cannot see the flagged difference' });
  const doc = assembleExport(store, 'gen-1');
  const fresh = createStore();
  const result = importVerdicts(fresh, doc, 'gen-1');
  assert.equal(result.ok, true);
  assert.equal(result.added, 4);
  assert.deepEqual(fresh.records.get('u-0413'), store.records.get('u-0413'));
  assert.deepEqual(fresh.records.get('u-0414'), store.records.get('u-0414'));
  assert.equal(fresh.records.get('u-0414').verdict, 'neither');
  assert.deepEqual(fresh.records.get('u-0415'), store.records.get('u-0415'));
  assert.equal(fresh.records.get('u-0415').verdict, 'identical');
});

test('import refuses a manifest mismatch unless forced', () => {
  const store = createStore();
  const doc = {
    format: EXPORT_FORMAT,
    manifest_generated_at: 'gen-old',
    verdicts: [{ unit: 'u-0001', verdict: 'approve', note: '', at: 't1' }],
  };
  const refused = importVerdicts(store, doc, 'gen-new');
  assert.deepEqual(refused, { ok: false, mismatch: true });
  assert.equal(store.records.size, 0);
  const forced = importVerdicts(store, doc, 'gen-new', { force: true });
  assert.equal(forced.ok, true);
  assert.equal(forced.mismatch, true);
  assert.equal(store.records.size, 1);
});

test('import merges by unit id and the newer record wins', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve', { at: '2026-06-10T10:00:00Z' });
  recordVerdict(store, 'u-0002', 'approve', { at: '2026-06-10T10:00:00Z' });
  const doc = {
    format: EXPORT_FORMAT,
    manifest_generated_at: 'gen-1',
    verdicts: [
      { unit: 'u-0001', verdict: 'reject', note: '', at: '2026-06-10T09:00:00Z' },
      { unit: 'u-0002', verdict: 'reject', note: '', at: '2026-06-10T11:00:00Z' },
      { unit: 'u-0003', verdict: 'skip', note: '', at: '2026-06-10T11:00:00Z' },
      { unit: 42, verdict: 'approve' },
      { unit: 'u-0004', verdict: 'banana' },
    ],
  };
  const result = importVerdicts(store, doc, 'gen-1');
  assert.equal(result.keptNewer, 1);
  assert.equal(result.replaced, 1);
  assert.equal(result.added, 1);
  assert.equal(result.invalid, 2);
  assert.equal(store.records.get('u-0001').verdict, 'approve');
  assert.equal(store.records.get('u-0002').verdict, 'reject');
  assert.equal(store.records.get('u-0003').verdict, 'skip');
});

test('import rejects non-export documents', () => {
  const store = createStore();
  assert.equal(importVerdicts(store, { format: 'something-else' }, 'gen-1').ok, false);
  assert.equal(importVerdicts(store, null, 'gen-1').ok, false);
});

test('a strict import refuses a file holding a record the store refuses, naming it, and imports nothing from it, forced or not', () => {
  const good = { unit: 'u-1', verdict: 'approve', note: '', at: 't1' };
  const cases = [
    [{ unit: 'u-2', verdict: 'approve', at: 5 }, 'on u-2'],
    [{ unit: 'u-2', note: '', at: 't2' }, 'on u-2'],
    [{ unit: 'u-2', verdict: 'reject', note: 7, at: 't2' }, 'on u-2'],
    [{ unit: 'u-2', verdict: 'approve', note: ['x'], at: 't2' }, 'on u-2'],
    [{ unit: 'u-2', verdict: 'approve', note: { k: 1 }, at: 't2' }, 'on u-2'],
    [{ unit: 42, verdict: 'approve', note: '', at: 't2' }, 'at index 1 of its verdicts list'],
  ];
  for (const [bad, where] of cases) {
    for (const [stamp, force] of [
      ['gen-1', false],
      ['gen-0', true],
    ]) {
      const store = createStore();
      const doc = { format: EXPORT_FORMAT, manifest_generated_at: stamp, verdicts: [good, bad] };
      const result = importVerdicts(store, doc, 'gen-1', { strict: true, force });
      assert.equal(result.ok, false);
      assert.ok(result.error.includes(`verdict record ${where} `), result.error);
      assert.equal(store.records.size, 0);
      assert.equal(store.dirty.size, 0);
    }
  }
});

test('a strict import of a file stamped for another manifest refuses a malformed record before asking to merge it, and asks for a well-formed one', () => {
  const store = createStore();
  const good = { unit: 'u-1', verdict: 'approve', note: '', at: 't1' };
  const bad = { unit: 'u-2', verdict: 'approve', at: 5 };
  const doc = (verdicts) => ({ format: EXPORT_FORMAT, manifest_generated_at: 'gen-0', verdicts });
  const malformed = importVerdicts(store, doc([good, bad]), 'gen-1', { strict: true });
  assert.equal(malformed.ok, false);
  assert.equal(malformed.mismatch, undefined);
  assert.ok(malformed.error.includes('verdict record on u-2 '), malformed.error);
  assert.deepEqual(importVerdicts(store, doc([good]), 'gen-1', { strict: true }), { ok: false, mismatch: true });
  assert.equal(store.records.size, 0);
});

test('a strict import takes a record whose note is missing or false-valued, as the store does, writes the note as empty so a save takes it, and skips one whose verdict is not a known kind', () => {
  const store = createStore();
  const doc = {
    format: EXPORT_FORMAT,
    manifest_generated_at: 'gen-1',
    verdicts: [
      { unit: 'u-1', verdict: 'approve', at: 't1' },
      { unit: 'u-2', verdict: 'reject', note: null, at: 't2' },
      { unit: 'u-3', verdict: 'either', note: [], at: 't3' },
      { unit: 'u-4', verdict: 'neither', note: 'both joins look wrong', at: 't4' },
      { unit: 'u-5', verdict: 'approve', note: false, at: 't5' },
      { unit: 'u-6', verdict: 'reject', note: 0, at: 't6' },
      { unit: 'u-7', verdict: 'skip', note: {}, at: 't7' },
      { unit: 'u-8', verdict: 'banana', note: '', at: 't8' },
    ],
  };
  const result = importVerdicts(store, doc, 'gen-1', { strict: true });
  assert.equal(result.ok, true);
  assert.equal(result.added, 7);
  assert.equal(result.invalid, 1);
  const units = ['u-1', 'u-2', 'u-3', 'u-4', 'u-5', 'u-6', 'u-7'];
  const notes = assembleDelta(store, 'gen-1', units).sets.map((set) => set.note);
  assert.deepEqual(notes, ['', '', '', 'both joins look wrong', '', '', '']);
});

test('a strict import takes or refuses each shared sample as verdict_store.well_formed does', () => {
  for (const { record, well_formed: wellFormed } of verdictRecordSamples) {
    const store = createStore();
    const doc = { format: EXPORT_FORMAT, manifest_generated_at: 'gen-1', verdicts: [record] };
    const result = importVerdicts(store, doc, 'gen-1', { strict: true });
    assert.equal(result.ok, wellFormed, JSON.stringify(record));
  }
});

test('a restore of the server store takes a record the store refuses but whose verdict is a known kind, so a group approval passes over it', () => {
  const store = createStore();
  const payload = {
    format: EXPORT_FORMAT,
    manifest_generated_at: 'gen-1',
    token: 'boot:1',
    verdicts: [
      { unit: 'u-b', verdict: 'reject', note: { k: 1 }, at: 't1' },
      { unit: 'u-c', verdict: 'neither', note: '', at: 't1' },
      { unit: 'u-y', verdict: 'skip', note: '', at: 5 },
      { unit: 'u-z', verdict: null, note: '', at: 't1' },
    ],
  };
  const result = importVerdicts(store, payload, 'gen-1');
  assert.equal(result.ok, true);
  assert.equal(result.added, 3);
  assert.equal(result.invalid, 1);
  assert.deepEqual([...store.records.keys()], ['u-b', 'u-c', 'u-y']);
  const group = ['u-a', 'u-b', 'u-c', 'u-y'];
  assert.deepEqual(groupApprove(store, group, { at: 't2' }), ['u-a']);
  assert.equal(store.records.get('u-b').verdict, 'reject');
  assert.equal(store.records.get('u-y').verdict, 'skip');
});

test('markExported clears the dirty set and counts stay accurate', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'approve');
  recordVerdict(store, 'u-0002', 'skip');
  recordVerdict(store, 'u-0003', 'either');
  recordVerdict(store, 'u-0004', 'neither');
  recordVerdict(store, 'u-0005', 'identical');
  markExported(store);
  assert.equal(store.unexported.size, 0);
  assert.deepEqual(verdictCounts(store), {
    approve: 1,
    reject: 0,
    either: 1,
    identical: 1,
    neither: 1,
    skip: 1,
  });
});

test('neither is a first-class verdict kind: recordable, countable, undoable', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'neither', { note: 'needs follow-up authoring', at: 't1' });
  assert.deepEqual(store.records.get('u-0001'), {
    unit: 'u-0001',
    verdict: 'neither',
    note: 'needs follow-up authoring',
    at: 't1',
  });
  assert.equal(verdictCounts(store).neither, 1);
  undo(store);
  assert.equal(store.records.has('u-0001'), false);
});

test('identical is a first-class verdict kind: recordable, countable, undoable', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'identical', { note: 'the highlighted portion looks the same', at: 't1' });
  assert.deepEqual(store.records.get('u-0001'), {
    unit: 'u-0001',
    verdict: 'identical',
    note: 'the highlighted portion looks the same',
    at: 't1',
  });
  assert.equal(verdictCounts(store).identical, 1);
  undo(store);
  assert.equal(store.records.has('u-0001'), false);
});

test('recentNotes returns distinct notes newest-first by their at stamp', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { note: 'oldest note', at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'reject', { note: 'middle note', at: '2026-06-10T10:00:00Z' });
  recordVerdict(store, 'u-0003', 'reject', { note: 'newest note', at: '2026-06-10T11:00:00Z' });
  assert.deepEqual(recentNotes(store), ['newest note', 'middle note', 'oldest note']);
});

test('recentNotes dedupes a note across units and ranks it by its newest stamp', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { note: 'reached-for junction', at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'reject', { note: 'clean baseline join', at: '2026-06-10T10:00:00Z' });
  recordVerdict(store, 'u-0003', 'reject', { note: 'reached-for junction', at: '2026-06-10T11:00:00Z' });
  assert.deepEqual(recentNotes(store), ['reached-for junction', 'clean baseline join']);
});

test('recentNotes filters by verdict kind, and null gathers every kind', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { note: 'reject note', at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'neither', { note: 'neither note', at: '2026-06-10T10:00:00Z' });
  recordVerdict(store, 'u-0003', 'reject', { note: 'later reject note', at: '2026-06-10T11:00:00Z' });
  assert.deepEqual(recentNotes(store, 'reject'), ['later reject note', 'reject note']);
  assert.deepEqual(recentNotes(store, 'neither'), ['neither note']);
  assert.deepEqual(recentNotes(store, null), ['later reject note', 'neither note', 'reject note']);
  assert.deepEqual(recentNotes(store), ['later reject note', 'neither note', 'reject note']);
});

test('recentNotes drops notes matching an exclude entry', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { note: 'keep me', at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'reject', { note: 'drop me', at: '2026-06-10T10:00:00Z' });
  assert.deepEqual(recentNotes(store, 'reject', { exclude: ['drop me'] }), ['keep me']);
});

test('recentNotes caps the result at the requested limit', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { note: 'note one', at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'reject', { note: 'note two', at: '2026-06-10T10:00:00Z' });
  recordVerdict(store, 'u-0003', 'reject', { note: 'note three', at: '2026-06-10T11:00:00Z' });
  assert.deepEqual(recentNotes(store, 'reject', { limit: 2 }), ['note three', 'note two']);
});

test('recentNotes never returns an empty note', () => {
  const store = createStore();
  recordVerdict(store, 'u-0001', 'reject', { at: '2026-06-10T09:00:00Z' });
  recordVerdict(store, 'u-0002', 'reject', { note: 'real note', at: '2026-06-10T10:00:00Z' });
  assert.deepEqual(recentNotes(store), ['real note']);
});

test('every mutation marks its units dirty for the next autosave', () => {
  const store = createStore();
  recordVerdict(store, 'u-1', 'approve');
  recordVerdict(store, 'u-2', 'reject');
  recordVerdict(store, 'u-3', 'reject');
  groupApprove(store, ['u-4']);
  updateNote(store, 'u-1', 'note');
  assert.deepEqual([...store.dirty].sort(), ['u-1', 'u-2', 'u-3', 'u-4']);
  store.dirty.clear();
  undo(store);
  assert.deepEqual([...store.dirty], ['u-4']);
  store.dirty.clear();
  recordVerdict(store, 'u-1', null);
  assert.deepEqual([...store.dirty], ['u-1']);
  markExported(store);
  assert.deepEqual([...store.dirty], ['u-1']);
});

test('assembleDelta carries a record per dirty unit that has one and a dated clear for each that does not', () => {
  const store = createStore();
  recordVerdict(store, 'u-2', 'approve', { note: 'n', at: '2026-07-03T00:00:00Z' });
  recordVerdict(store, 'u-1', 'reject', { at: '2026-07-03T00:00:01Z' });
  recordVerdict(store, 'u-1', null);
  const clearedAt = store.clearedAt.get('u-1');
  assert.equal(typeof clearedAt, 'string');
  const delta = assembleDelta(store, '2026-07-03T23:31:04Z', store.dirty);
  assert.deepEqual(delta, {
    format: DELTA_FORMAT,
    manifest_generated_at: '2026-07-03T23:31:04Z',
    sets: [{ unit: 'u-2', verdict: 'approve', note: 'n', at: '2026-07-03T00:00:00Z', base_at: null }],
    clears: [{ unit: 'u-1', base_at: null, at: clearedAt }],
  });
});

test('assembleDelta sends the at the server last acknowledged as base_at on sets and clears', () => {
  const store = createStore();
  noteServerRecords(store, [
    { unit: 'u-1', verdict: 'approve', note: '', at: 't1' },
    { unit: 'u-2', verdict: 'reject', note: '', at: 't2' },
  ]);
  store.records.set('u-2', { unit: 'u-2', verdict: 'reject', note: '', at: 't2' });
  recordVerdict(store, 'u-1', 'reject', { at: 't3' });
  recordVerdict(store, 'u-2', null);
  const delta = assembleDelta(store, 's', ['u-1', 'u-2']);
  assert.equal(delta.sets[0].base_at, 't1');
  assert.equal(delta.clears[0].base_at, 't2');
  assert.equal(delta.clears[0].unit, 'u-2');
});

test('an undo across an acknowledged flush sends the acknowledged at as base_at', () => {
  const store = createStore();
  recordVerdict(store, 'u-1', 'approve', { at: 't1' });
  acknowledgeDelta(store, assembleDelta(store, 's', ['u-1']));
  recordVerdict(store, 'u-1', 'reject', { at: 't2' });
  acknowledgeDelta(store, assembleDelta(store, 's', ['u-1']));
  assert.equal(store.serverAt.get('u-1'), 't2');
  undo(store);
  const delta = assembleDelta(store, 's', ['u-1']);
  const { at } = store.records.get('u-1');
  assert.match(at, /^\d{4}-/u);
  assert.deepEqual(delta.sets, [{ unit: 'u-1', verdict: 'approve', note: '', at, base_at: 't2' }]);
  undo(store);
  const cleared = assembleDelta(store, 's', ['u-1']);
  assert.deepEqual(cleared.sets, []);
  assert.equal(cleared.clears[0].base_at, 't2');
  acknowledgeDelta(store, cleared);
  assert.equal(store.serverAt.get('u-1'), null);
});

test('replayDelta sends outbox entries with their own base_at, dating a clear by when it was written', () => {
  const delta = replayDelta('old-stamp', [
    { unit: 'u-1', record: { verdict: 'approve', note: 'x', at: 't5' }, base_at: 't1', written_at: 'w1' },
    { unit: 'u-2', record: null, base_at: 't2', written_at: 'w2' },
  ]);
  assert.deepEqual(delta, {
    format: DELTA_FORMAT,
    manifest_generated_at: 'old-stamp',
    replay: true,
    sets: [{ unit: 'u-1', verdict: 'approve', note: 'x', at: 't5', base_at: 't1' }],
    clears: [{ unit: 'u-2', base_at: 't2', at: 'w2' }],
  });
});

test('wellFormedSet takes or refuses each shared sample as verdict_store.parse_delta_payload does', () => {
  for (const { set, well_formed: wellFormed } of deltaSetSamples) {
    assert.equal(wellFormedSet(set), wellFormed, JSON.stringify(set));
  }
});

test('adoptServerRecord takes the server record after a conflict and forgets the local change', () => {
  const store = createStore();
  recordVerdict(store, 'u-1', 'reject', { at: 't1' });
  adoptServerRecord(store, 'u-1', { unit: 'u-1', verdict: 'approve', note: 'filled', at: 't9' });
  assert.deepEqual(store.records.get('u-1'), { unit: 'u-1', verdict: 'approve', note: 'filled', at: 't9' });
  assert.equal(store.serverAt.get('u-1'), 't9');
  assert.equal(store.dirty.has('u-1'), false);
  adoptServerRecord(store, 'u-1', null);
  assert.equal(store.records.has('u-1'), false);
  assert.equal(store.serverAt.get('u-1'), null);
});

// The review server as a tab meets it: `engine.review.verdict_store`'s rule 1 for a save, and its answer to a sync, the changes since a token or the whole store.
class Server {
  constructor(...records) {
    this.records = new Map(records.map((record) => [record.unit, record]));
    this.cleared = new Map();
    this.changes = [];
  }

  // Whether a set or clear made at `at` over `base` may replace what the store holds.
  admits(unit, at, base) {
    const held = this.records.get(unit);
    return held ? held.at === base || at >= held.at : !(this.cleared.get(unit) > at);
  }

  // Applies `delta` and returns the units it refused.
  receive(delta) {
    const conflicts = [];
    for (const { base_at: base, ...record } of delta.sets) {
      if (!this.admits(record.unit, record.at, base)) {
        conflicts.push(record.unit);
        continue;
      }
      this.records.set(record.unit, record);
      this.cleared.delete(record.unit);
      this.changes.push(record.unit);
    }
    for (const { unit, base_at: base, at } of delta.clears) {
      if (!this.records.has(unit)) continue;
      if (!this.admits(unit, at, base)) {
        conflicts.push(unit);
        continue;
      }
      this.records.delete(unit);
      this.cleared.set(unit, at);
      this.changes.push(unit);
    }
    return conflicts;
  }

  // Takes what `store` has waiting, as a flush sends it.
  take(store) {
    const delta = assembleDelta(store, 's', store.dirty);
    store.dirty.clear();
    acknowledgeDelta(store, delta);
    const conflicts = this.receive(delta);
    for (const unit of conflicts) adoptServerRecord(store, unit, this.records.get(unit) ?? null);
    return conflicts;
  }

  // The answer to a GET with `token`, or with none.
  answer(token = null) {
    const units = new Set(this.changes.slice(token ?? 0));
    const named = (unit) => token === null || units.has(unit);
    const verdicts = [...this.records.values()].filter(({ unit }) => named(unit)).map((record) => ({ ...record }));
    const cleared = [...this.cleared].filter(([unit]) => named(unit)).map(([unit, at]) => ({ unit, at }));
    const head = { manifest_generated_at: 's', token: this.changes.length, cleared };
    if (token === null) return { ...head, format: EXPORT_FORMAT, verdicts };
    return { ...head, format: DELTA_FORMAT, sets: verdicts, clears: cleared.map(({ unit }) => unit) };
  }

  // What the app does with that answer when a tab regains the focus; returns the units whose record moved.
  sync(store, token = null) {
    const pendingAt = (unit) => (store.dirty.has(unit) ? store.changedAt.get(unit) : undefined);
    const taken = takeServerChanges(store, this.answer(token), 's', { pendingAt });
    assert.equal(taken.ok, true);
    return [...taken.set, ...taken.cleared];
  }
}

function twoTabs(record) {
  const server = new Server(record);
  const tabs = [createStore(), createStore()];
  for (const tab of tabs) assert.deepEqual(server.sync(tab), [record.unit]);
  return { server, tabs };
}

const REJECTED = { unit: 'u-1', verdict: 'reject', note: '', at: '2026-01-01T00:00:00.000Z' };

test('a note typed in one tab reaches the other, whose next verdict keeps it', () => {
  const {
    server,
    tabs: [first, second],
  } = twoTabs(REJECTED);
  assert.equal(updateNote(first, 'u-1', 'a pixel too short'), true);
  assert.ok(first.records.get('u-1').at > REJECTED.at);
  server.take(first);
  assert.deepEqual(server.sync(second), ['u-1']);
  const { note } = second.records.get('u-1');
  assert.equal(note, 'a pixel too short');
  recordVerdict(second, 'u-1', 'neither', { note });
  server.take(second);
  assert.deepEqual(server.sync(first), ['u-1']);
  assert.equal(first.records.get('u-1').verdict, 'neither');
  assert.equal(server.records.get('u-1').note, 'a pixel too short');
});

test('an undo in one tab reaches the other', () => {
  const {
    server,
    tabs: [first, second],
  } = twoTabs(REJECTED);
  recordVerdict(first, 'u-1', 'approve');
  server.take(first);
  assert.deepEqual(server.sync(second), ['u-1']);
  const approvedAt = second.records.get('u-1').at;
  undo(first);
  assert.ok(first.records.get('u-1').at > approvedAt);
  server.take(first);
  assert.deepEqual(server.sync(second), ['u-1']);
  assert.equal(second.records.get('u-1').verdict, 'reject');
  assert.equal(REJECTED.at, '2026-01-01T00:00:00.000Z');
});

test('an undo to blank, or a clear, in one tab reaches the other, by the whole store or by the changes since its token', () => {
  for (const token of [null, 0]) {
    const server = new Server();
    const [first, second] = [createStore(), createStore()];
    recordVerdict(first, 'u-1', 'approve', { note: 'looks right' });
    server.take(first);
    assert.deepEqual(server.sync(second, token), ['u-1']);
    undo(first);
    server.take(first);
    assert.deepEqual(server.sync(second, token), ['u-1']);
    assert.equal(second.records.has('u-1'), false);
    assert.equal(second.serverAt.get('u-1'), null);
    assert.equal(second.dirty.size + second.unexported.size, 0);
    assert.deepEqual(server.sync(second, token), []);
    // The next verdict there is dated after the clear, so the server takes it.
    recordVerdict(second, 'u-1', 'reject');
    assert.deepEqual(server.take(second), []);
    assert.deepEqual(server.sync(first, token), ['u-1']);
    assert.equal(first.records.get('u-1').verdict, 'reject');
  }
});

test('a clear from the server leaves a record made after it, and a change waiting to be sent that is as late', () => {
  const at = '2026-02-01T00:00:00.000Z';
  const later = '2026-02-01T00:00:00.001Z';
  const cleared = [{ unit: 'u-1', at }, { unit: 'u-2' }, null];
  const saved = createStore();
  recordVerdict(saved, 'u-1', 'approve', { at: later });
  saved.dirty.clear();
  assert.deepEqual(takeServerClears(saved, cleared), { removed: [], settled: [] });
  assert.equal(saved.records.get('u-1').at, later);
  const waiting = createStore();
  recordVerdict(waiting, 'u-1', 'approve', { at });
  assert.deepEqual(
    takeServerClears(waiting, cleared, () => at),
    { removed: [], settled: [] },
  );
  assert.deepEqual([...waiting.dirty], ['u-1']);
  // One made earlier is refused by the server, so it is not sent.
  assert.deepEqual(
    takeServerClears(waiting, cleared, () => REJECTED.at),
    { removed: ['u-1'], settled: ['u-1'] },
  );
  assert.equal(waiting.dirty.size, 0);
  assert.equal(waiting.clearedAt.get('u-1'), at);
});

test('a save that arrives late does not replace a newer verdict and its note', () => {
  const server = new Server();
  const [first, second] = [createStore(), createStore()];
  recordVerdict(second, 'u-1', 'approve', { at: '2026-02-01T00:00:00.000Z' });
  recordVerdict(first, 'u-1', 'reject', { note: 'a pixel too short', at: '2026-02-01T00:00:03.000Z' });
  assert.deepEqual(server.take(first), []);
  assert.deepEqual(server.take(second), ['u-1']);
  for (const store of [first, second]) assert.equal(store.records.get('u-1').note, 'a pixel too short');
  assert.equal(server.records.get('u-1').verdict, 'reject');
});

test('a sync records what the server holds, which the next change is sent over', () => {
  const server = new Server(REJECTED);
  const store = createStore();
  server.sync(store);
  assert.equal(store.serverAt.get('u-1'), REJECTED.at);
  recordVerdict(store, 'u-1', 'approve');
  assert.equal(assembleDelta(store, 's', store.dirty).sets[0].base_at, REJECTED.at);
  // The page keeps its own change over an older record, and still sends it over what the server holds.
  const other = { ...REJECTED, note: 'theirs', at: '2026-01-02T00:00:00.000Z' };
  server.receive({ sets: [{ ...other, base_at: REJECTED.at }], clears: [] });
  assert.deepEqual(server.sync(store), []);
  assert.equal(assembleDelta(store, 's', store.dirty).sets[0].base_at, other.at);
});

test('a sync of another corpus is refused and changes nothing', () => {
  const store = createStore();
  const taken = takeServerChanges(store, new Server(REJECTED).answer(), 'another');
  assert.deepEqual(taken, { ok: false, mismatch: true });
  assert.equal(store.records.size + store.serverAt.size, 0);
});

test('a note box takes the synced note only while it holds the note of the record replaced', () => {
  const noted = (note) => ({ ...REJECTED, note });
  assert.equal(syncedNote('', noted(''), noted('a pixel too short')), 'a pixel too short');
  assert.equal(syncedNote('one', noted('one'), noted('')), '');
  assert.equal(syncedNote('one', noted('one'), undefined), '');
  assert.equal(syncedNote('one, and more', noted('one'), noted('two')), null);
  assert.equal(syncedNote('typed before any verdict', undefined, noted('two')), null);
});

test("the app syncs from a GET's token alone, through takeServerChanges and syncedNote, and saves as the page is left", async () => {
  const app = await readFile(new URL('../static/app.js', import.meta.url), 'utf8');
  // A save's reply has a token too, which covers what other tabs saved and this page was never sent.
  const tokens = [...app.matchAll(/autosaveToken = ([^;]*);/gu)].map((match) => match[1]);
  assert.deepEqual(tokens, ['null', 'data.token', 'data.token']);
  const start = app.indexOf('async function syncVerdictsFromServer()');
  const body = app.slice(start, app.indexOf('\n}\n', start));
  assert.match(body, /takeServerChanges\(store, data, manifest\.generated_at, \{ pendingAt \}\)/u);
  assert.match(body, /showSyncedNote\(id, taken\.before\.get\(id\)\);/u);
  assert.match(body, /for \(const id of taken\.settled\) outboxMirror\.delete\(id\);/u);
  assert.match(
    body,
    /if \(outboxStorage && taken\.settled\.length > 0\) dropOutbox\(outboxStorage, taken\.settled, TAB_ID\);/u,
  );
  const boot = app.slice(app.indexOf('async function restoreAutosave('));
  assert.match(boot.slice(0, boot.indexOf('\n}\n')), /\n {2}takeServerClears\(store, data\.cleared\);/u);
  assert.match(app, /syncedNote\(note\.value, before, store\.records\.get\(unitId\)\)/u);
  assert.match(app, /addEventListener\('blur', \(\) => flushAutosave\(\)\);/u);
  assert.match(app, /if \(document\.hidden\) \{\n\s*flushAutosave\(\);/u);
});

test('two tabs that judge a unit in one millisecond end with what the server kept', () => {
  const {
    server,
    tabs: [first, second],
  } = twoTabs(REJECTED);
  const at = '2026-02-01T00:00:00.000Z';
  recordVerdict(first, 'u-1', 'approve', { at });
  recordVerdict(second, 'u-1', 'either', { at });
  server.take(first);
  assert.deepEqual(server.sync(second), [], 'a change waiting to be sent is kept over one of its own time');
  server.take(second);
  assert.deepEqual(server.sync(first), ['u-1']);
  assert.equal(first.records.get('u-1').verdict, 'either');
  assert.deepEqual(server.sync(first), []);
  assert.deepEqual(server.sync(second), []);
});

test('an imported file does not replace a record of the same time', () => {
  const store = createStore();
  recordVerdict(store, 'u-1', 'reject', { note: 'mine', at: REJECTED.at });
  const file = { format: EXPORT_FORMAT, manifest_generated_at: 's', verdicts: [{ ...REJECTED, note: 'the file’s' }] };
  assert.equal(importVerdicts(store, file, 's', { strict: true }).keptNewer, 1);
  assert.equal(store.records.get('u-1').note, 'mine');
});

test('a file imported over a clear newer than its record dates the record now, so the server takes it', () => {
  const server = new Server(REJECTED);
  const store = createStore();
  server.sync(store);
  recordVerdict(store, 'u-1', null);
  server.take(store);
  const file = { format: EXPORT_FORMAT, manifest_generated_at: 's', verdicts: [REJECTED] };
  assert.deepEqual(importVerdicts(store, file, 's', { strict: true }).units, ['u-1']);
  assert.ok(store.records.get('u-1').at > server.cleared.get('u-1'));
  assert.deepEqual(server.take(store), []);
  const other = createStore();
  importVerdicts(other, file, 's', { strict: true });
  assert.equal(other.records.get('u-1').at, REJECTED.at);
});

test('a change is dated after every time the page knows for its unit', () => {
  const now = Date.parse('2026-06-01T00:00:00.500Z');
  const dated = (at) => {
    const store = createStore();
    store.records.set('u-1', { ...REJECTED, at });
    const time = changeTime(store, 'u-1', now);
    assert.equal(new Date(time).toISOString(), time);
    return time;
  };
  assert.equal(dated('2026-01-01T00:00:00Z'), '2026-06-01T00:00:00.500Z');
  assert.equal(dated('2026-06-01T00:00:00.500Z'), '2026-06-01T00:00:00.501Z');
  assert.equal(dated('2999-01-01T00:00:00.999Z'), '2999-01-01T00:00:01.000Z');
  // A time written to the second sorts after every millisecond of that second.
  assert.equal(dated('2999-01-01T00:00:00Z'), '2999-01-01T00:00:01.000Z');
  assert.equal(dated('2999-01-01T00:00:00.123456Z'), '2999-01-01T00:00:00.124Z');
  assert.equal(dated(''), '2026-06-01T00:00:00.500Z');
  assert.equal(dated('a while ago'), '2026-06-01T00:00:00.500Z');
  for (const known of ['serverAt', 'changedAt', 'clearedAt']) {
    const store = createStore();
    store[known].set('u-1', '2026-06-01T00:00:00.700Z');
    assert.equal(changeTime(store, 'u-1', now), '2026-06-01T00:00:00.701Z', known);
  }
});

test('a group approval is dated as a verdict is, after every time the page knows for each unit', () => {
  const store = createStore();
  store.clearedAt.set('u-1', '2999-01-01T00:00:00.000Z');
  store.serverAt.set('u-2', '2999-01-01T00:00:00.500Z');
  assert.deepEqual(groupApprove(store, ['u-1', 'u-2']), ['u-1', 'u-2']);
  assert.equal(store.records.get('u-1').at, '2999-01-01T00:00:00.001Z');
  assert.equal(store.records.get('u-2').at, '2999-01-01T00:00:00.501Z');
});

test('a note edit or an undo on a record dated ahead of this clock is still later than the record', () => {
  const ahead = { ...REJECTED, at: '2999-01-01T00:00:00Z' };
  const {
    server,
    tabs: [first, second],
  } = twoTabs(ahead);
  for (const note of ['one', 'two']) {
    updateNote(first, 'u-1', note);
    server.take(first);
    assert.deepEqual(server.sync(second), ['u-1']);
    assert.equal(second.records.get('u-1').note, note);
  }
  recordVerdict(first, 'u-1', null);
  undo(first);
  server.take(first);
  assert.deepEqual(server.sync(second), ['u-1']);
  assert.deepEqual(second.records.get('u-1'), first.records.get('u-1'));
});

test('importVerdicts marks what it took as dirty, so an imported file reaches the autosave', () => {
  const store = createStore();
  const result = importVerdicts(
    store,
    { format: EXPORT_FORMAT, manifest_generated_at: 's', verdicts: [{ unit: 'u-7', verdict: 'approve', at: '1' }] },
    's',
  );
  assert.deepEqual(result.units, ['u-7']);
  assert.deepEqual([...store.dirty], ['u-7']);
});

test('a sync keeps a clear or an undo waiting to be sent over an older record another session saved', () => {
  const store = createStore();
  recordVerdict(store, 'u-1', 'approve', { at: '2020-01-01T00:00:00.000Z' });
  markExported(store);
  store.dirty.clear();
  recordVerdict(store, 'u-1', null);
  recordVerdict(store, 'u-2', 'approve', { at: '2020-01-01T00:00:00.000Z' });
  undo(store);
  assert.equal(store.records.has('u-1'), false);
  assert.equal(store.records.has('u-2'), false);
  const pendingAt = (unit) => (store.dirty.has(unit) ? store.changedAt.get(unit) : undefined);
  const older = {
    format: EXPORT_FORMAT,
    manifest_generated_at: 'gen-1',
    verdicts: [
      { unit: 'u-1', verdict: 'approve', note: '', at: '2020-01-01T00:00:00.000Z' },
      { unit: 'u-2', verdict: 'approve', note: '', at: '2020-01-01T00:00:00.000Z' },
    ],
  };
  const kept = importVerdicts(store, older, 'gen-1', { pendingAt });
  assert.deepEqual(kept.units, []);
  assert.equal(store.records.has('u-1'), false);
  assert.equal(store.records.has('u-2'), false);
  const newer = {
    ...older,
    verdicts: [{ unit: 'u-1', verdict: 'reject', note: '', at: '2999-01-01T00:00:00.000Z' }],
  };
  assert.deepEqual(importVerdicts(store, newer, 'gen-1', { pendingAt }).units, ['u-1']);
  assert.equal(store.records.get('u-1').verdict, 'reject');
});
