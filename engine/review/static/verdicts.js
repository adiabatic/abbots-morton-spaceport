export const VERDICT_KINDS = ['approve', 'reject', 'either', 'identical', 'neither', 'skip'];

export const EXPORT_FORMAT = 'ams-review-verdicts/1';
export const DELTA_FORMAT = 'ams-review-verdicts-delta/1';

// `unexported` holds the units changed since the last download; the status bar's unexported count and the beforeunload prompt read it. `dirty` holds the units changed since the last autosave the server accepted; each flush empties it, and a failed flush puts the ids back. `touch` adds a unit to both, and different events clear each one. `serverAt` maps a unit to the `at` of the record the server last acknowledged holding for it, or null when it acknowledged holding none, and each save sends it as `base_at`, so a server that carries the save onto a rebuilt corpus can tell a stale change from one made over what it holds. `clearedAt` maps a cleared unit to when it was cleared, here or in another session, and `changedAt` maps each unit to when this page last changed it, which a sync compares against a record another session saved while the change waits to be sent. Every change to a unit, a note edit and an undo among them, gives the record or the clear it leaves an `at` of its own (`changeTime`), since another session takes a record only when its `at` tells it apart from the one that session has.
export function createStore() {
  return {
    records: new Map(),
    undoStack: [],
    unexported: new Set(),
    dirty: new Set(),
    serverAt: new Map(),
    clearedAt: new Map(),
    changedAt: new Map(),
  };
}

// When a change to `unitId` made in this page is dated: this moment, or the first whole millisecond that sorts after every time the page knows for the unit (its record's `at`, the server's, and its last change or clear here), whichever is later. So two changes within one millisecond are told apart, and so is a change to a record dated ahead of this clock. Times are compared as the store compares them, as strings, in which `…:00Z` sorts after `…:00.999Z`; a time that is not a date is left out.
export function changeTime(store, unitId, now = Date.now()) {
  let time = now;
  for (const known of [
    store.records.get(unitId)?.at,
    store.serverAt.get(unitId),
    store.changedAt.get(unitId),
    store.clearedAt.get(unitId),
  ]) {
    const parsed = /^\d{4}-/u.test(known ?? '') ? Date.parse(known) : NaN;
    if (Number.isNaN(parsed) || new Date(time).toISOString() > known) continue;
    time = Math.max(time, parsed + 1);
    if (new Date(time).toISOString() <= known) time = (Math.floor(time / 1000) + 1) * 1000;
  }
  return new Date(time).toISOString();
}

// Files the unit under what is to be downloaded and saved, and dates the page's change to it at `at`.
function touch(store, unitId, at) {
  store.unexported.add(unitId);
  store.dirty.add(unitId);
  store.changedAt.set(unitId, at);
  if (store.records.has(unitId)) store.clearedAt.delete(unitId);
  else store.clearedAt.set(unitId, at);
}

// Makes `record` the unit's record as a change made now, or clears the unit when it is null: the way a note edit and an undo write the store, neither of which has an `at` of its own to keep.
function rewrite(store, unitId, record) {
  const at = changeTime(store, unitId);
  if (record) store.records.set(unitId, { ...record, at });
  else store.records.delete(unitId);
  touch(store, unitId, at);
}

export function recordVerdict(store, unitId, verdict, { note = '', at = changeTime(store, unitId) } = {}) {
  if (verdict !== null && !VERDICT_KINDS.includes(verdict)) throw new Error(`unknown verdict: ${verdict}`);
  const prev = store.records.get(unitId) ?? null;
  if (verdict === null && !prev) return null;
  if (verdict === null) {
    store.records.delete(unitId);
  } else {
    store.records.set(unitId, { unit: unitId, verdict, note, at });
  }
  store.undoStack.push({ type: 'verdict', unit: unitId, prev });
  touch(store, unitId, at);
  return store.records.get(unitId) ?? null;
}

export function updateNote(store, unitId, note) {
  const record = store.records.get(unitId);
  if (!record || record.note === note) return false;
  rewrite(store, unitId, { ...record, note });
  return true;
}

export function groupApprove(store, unitIds, { at = null } = {}) {
  const entries = [];
  for (const unitId of unitIds) {
    if (store.records.has(unitId)) continue;
    entries.push({ unit: unitId, prev: null });
    const approvedAt = at ?? changeTime(store, unitId);
    store.records.set(unitId, { unit: unitId, verdict: 'approve', note: '', at: approvedAt });
    touch(store, unitId, approvedAt);
  }
  if (entries.length > 0) store.undoStack.push({ type: 'group', entries });
  const applied = [];
  for (const entry of entries) applied.push(entry.unit);
  return applied;
}

export function undo(store) {
  const action = store.undoStack.pop();
  if (!action) return null;
  if (action.type === 'verdict') {
    rewrite(store, action.unit, action.prev);
    return { units: [action.unit], cursor: action.unit };
  }
  const units = [];
  for (const entry of action.entries) {
    rewrite(store, entry.unit, entry.prev);
    units.push(entry.unit);
  }
  return { units, cursor: units[0] };
}

export function assembleExport(store, manifestGeneratedAt, exportedAt = new Date().toISOString()) {
  const verdicts = [];
  for (const record of store.records.values()) {
    verdicts.push({ unit: record.unit, verdict: record.verdict, note: record.note, at: record.at });
  }
  verdicts.sort((a, b) => (a.unit < b.unit ? -1 : a.unit > b.unit ? 1 : 0));
  return { format: EXPORT_FORMAT, manifest_generated_at: manifestGeneratedAt, exported_at: exportedAt, verdicts };
}

export function markExported(store) {
  store.unexported.clear();
}

// The autosave body for a set of units: each unit's current record under `sets`, or `{ unit, base_at, at }` under `clears` when it has no record, where `at` is when it was cleared. Both carry the unit's `serverAt` as `base_at`. The caller takes the ids from the store's `dirty` set and puts them back if the save fails.
export function assembleDelta(store, manifestGeneratedAt, unitIds) {
  const sets = [];
  const clears = [];
  for (const unitId of [...unitIds].sort()) {
    const record = store.records.get(unitId);
    const baseAt = store.serverAt.get(unitId) ?? null;
    if (record) {
      sets.push({ unit: record.unit, verdict: record.verdict, note: record.note, at: record.at, base_at: baseAt });
    } else {
      clears.push({ unit: unitId, base_at: baseAt, at: store.clearedAt.get(unitId) ?? new Date().toISOString() });
    }
  }
  return { format: DELTA_FORMAT, manifest_generated_at: manifestGeneratedAt, sets, clears };
}

// Mirrors the rule `engine.review.verdict_store.parse_delta_payload` applies to each set, which refuses a whole delta holding one set that fails it: an object with a string `unit` and `verdict` whose `base_at`, `at` and `note` are each, when present, a string or null. It is not `wellFormed`'s record rule: a set may leave out `at` or give it as null, and its note is a string or null, where the record rule also takes a note of false, 0, [] or {}.
export function wellFormedSet(set) {
  if (set === null || typeof set !== 'object' || Array.isArray(set)) return false;
  if (typeof set.unit !== 'string' || typeof set.verdict !== 'string') return false;
  for (const key of ['base_at', 'at', 'note']) {
    const value = set[key];
    if (value !== undefined && value !== null && typeof value !== 'string') return false;
  }
  return true;
}

function replaySet(entry) {
  return { ...entry.record, unit: entry.unit, base_at: entry.base_at ?? null };
}

// Whether `wellFormedSet` takes the set `replayDelta` sends for an outbox entry (`outbox.js`, with its `unit`); true for an entry holding a clear, which it does not test.
export function replayable(entry) {
  return !entry.record || wellFormedSet(replaySet(entry));
}

// The body that sends outbox entries (`outbox.js`) again: each entry's record under `sets`, or a clear dated when the entry was written, with the `base_at` the entry recorded. `replay: true` says so to the server.
export function replayDelta(stamp, entries) {
  const sets = [];
  const clears = [];
  for (const entry of entries) {
    if (entry.record) sets.push(replaySet(entry));
    else clears.push({ unit: entry.unit, base_at: entry.base_at ?? null, at: entry.written_at });
  }
  return { format: DELTA_FORMAT, manifest_generated_at: stamp, replay: true, sets, clears };
}

// Records what the server now holds after it accepted `delta`: each set's `at`, and null for each clear.
export function acknowledgeDelta(store, delta) {
  for (const record of delta.sets) store.serverAt.set(record.unit, record.at);
  for (const clear of delta.clears) store.serverAt.set(clear.unit, null);
}

// Records the `at` of records the server sent (a restore or a sync).
export function noteServerRecords(store, records) {
  for (const record of records) {
    if (record && typeof record.unit === 'string') store.serverAt.set(record.unit, record.at ?? '');
  }
}

// Records what the server's tombstones say, `{ unit, at }` for each unit cleared and not set since: it holds no record for the unit, and none dated before `at` is news. A unit this page changed after `at`, or whose change made then or later `pendingAt` says is waiting to be sent, keeps what it has. Any other unit loses its record here too, and its change made earlier is no longer to be sent, since the server refuses it. Returns the units that lost a record, and all the units the clears settled.
export function takeServerClears(store, cleared, pendingAt = null) {
  const removed = [];
  const settled = [];
  for (const clear of Array.isArray(cleared) ? cleared : []) {
    if (typeof clear?.unit !== 'string' || typeof clear.at !== 'string') continue;
    const { unit, at } = clear;
    const held = store.records.get(unit);
    if (held && held.at > at) continue;
    if ((pendingAt?.(unit) ?? '') >= at) continue;
    if (held) {
      store.records.delete(unit);
      removed.push(unit);
    }
    store.serverAt.set(unit, null);
    if (!(store.clearedAt.get(unit) > at)) store.clearedAt.set(unit, at);
    store.dirty.delete(unit);
    store.unexported.delete(unit);
    settled.push(unit);
  }
  return { removed, settled };
}

// Takes what the server sends in answer to a sync: the changes since the page's token, or the whole store when it has no token the server knows. A record replaces the page's as in an import, the newer `at` winning, and the server's winning over one of the same `at` the page has nothing waiting to change; a clear removes the page's as `takeServerClears` says. Nothing it takes is to be saved or downloaded again. `pendingAt` is `importVerdicts`'s. Returns `{ ok: true, before, set, cleared, settled }`: the page's records as they were, the units whose record was replaced or added, those whose record a clear removed, and every unit whose waiting change, if any, is not to be sent; or `importVerdicts`'s refusal.
export function takeServerChanges(store, data, manifestGeneratedAt, { pendingAt = null } = {}) {
  const incoming = data?.format === DELTA_FORMAT ? { ...data, format: EXPORT_FORMAT, verdicts: data.sets } : data;
  const before = new Map(store.records);
  const result = importVerdicts(store, incoming, manifestGeneratedAt, { pendingAt, serverHolds: true });
  if (!result.ok) return result;
  noteServerRecords(store, incoming.verdicts);
  for (const unit of result.units) {
    store.dirty.delete(unit);
    store.unexported.delete(unit);
  }
  const { removed, settled } = takeServerClears(store, incoming.cleared, pendingAt);
  return { ok: true, before, set: result.units, cleared: removed, settled: [...result.units, ...settled] };
}

// What a unit's note box should hold once a sync replaced the record `before` with `after` (null for none), or null when it should keep `shown`, the text in it. A box that still holds the note of the record replaced has nothing of the reader's in it, so it takes the new record's note, an empty one too.
export function syncedNote(shown, before, after) {
  return before && shown === (before.note ?? '') ? (after?.note ?? '') : null;
}

function copiedRecord(unit, record) {
  return { unit, verdict: record.verdict, note: record.note ?? '', at: record.at ?? '' };
}

function sameJudgment(record, other) {
  return record.verdict === other.verdict && (record.note ?? '') === (other.note ?? '');
}

// Replaces the tab's record for `unitId` with the server's (null when the server holds none) after the server refused the tab's change as a conflict.
export function adoptServerRecord(store, unitId, record) {
  if (record) {
    store.records.set(unitId, copiedRecord(unitId, record));
  } else {
    store.records.delete(unitId);
  }
  store.serverAt.set(unitId, record ? (record.at ?? '') : null);
  store.dirty.delete(unitId);
  store.unexported.delete(unitId);
}

// Mirrors `engine.review.verdict_store.well_formed`, the record shape the store keeps, down to Python's truthiness: a note Python reads as false (missing, null, false, 0, or an empty list or object) passes, and a strict import writes it as '', as the store does, since a save takes only a string or null note.
function wellFormed(entry) {
  if (entry === null || typeof entry !== 'object' || Array.isArray(entry)) return false;
  for (const key of ['unit', 'verdict', 'at']) {
    if (typeof entry[key] !== 'string') return false;
  }
  const { note } = entry;
  if (typeof note === 'string' || !note) return true;
  if (Array.isArray(note)) return note.length === 0;
  return typeof note === 'object' && Object.keys(note).length === 0;
}

// The files that hold outbox entries (`outbox.js`, each with its `unit`) a page could not send, as `{ name, payload }`, each an `ams-review-verdicts/1` document: per corpus the entries were made on, the records a strict Import refuses (`wellFormed`, the store's rule too) go in a separate verdicts-unsaved-malformed-<stamp>.json, apart from the rest of their corpus's entries, so they cannot make an Import refuse the file holding the rest, and verdicts-unsaved-<stamp>.json holds the other records and the clears (as a `cleared` list of { unit, at }).
export function unsavedFiles(entries, exportedAt = new Date().toISOString()) {
  const files = new Map();
  for (const entry of entries) {
    const verdict = entry.record ? { ...entry.record, unit: entry.unit } : null;
    const kind = verdict && !wellFormed(verdict) ? 'malformed-' : '';
    const key = `${kind} ${entry.stamp}`;
    if (!files.has(key)) {
      files.set(key, {
        name: `verdicts-unsaved-${kind}${entry.stamp.replace(/[^0-9A-Za-z.-]/gu, '.')}.json`,
        payload: { format: EXPORT_FORMAT, manifest_generated_at: entry.stamp, exported_at: exportedAt, verdicts: [] },
      });
    }
    const { payload } = files.get(key);
    if (verdict) payload.verdicts.push(verdict);
    else (payload.cleared ??= []).push({ unit: entry.unit, at: entry.written_at });
  }
  return [...files.values()];
}

// `pendingAt(unit)` returns when this page made a change to the unit that the server has not yet acknowledged, or undefined when it has none: an incoming record replaces such a unit only when it is newer than that change, so a sync never reverts a clear or an undo waiting to be sent. With `serverHolds`, which a sync passes, an incoming record with the `at` of the page's own but another verdict or note replaces it when the page has no such change waiting: two sessions judged the unit in one millisecond, and the server kept the one that came last. With `strict`, which the Import dialog passes, a document holding a record `wellFormed` refuses is refused whole, as the store refuses a file holding one (`verdict_store.well_formed`), and before its stamp is compared with `manifestGeneratedAt`, so the dialog refuses it without first asking whether to merge a file stamped for another manifest, and a record on a unit cleared since it was made is dated now, since the server keeps a clear over an older record; without it, as for a restore or a sync of the server's records, a record is skipped and counted in `invalid` only when it has no string unit or its verdict is not a known kind.
export function importVerdicts(
  store,
  data,
  manifestGeneratedAt,
  { force = false, strict = false, pendingAt = null, serverHolds = false } = {},
) {
  if (!data || data.format !== EXPORT_FORMAT || !Array.isArray(data.verdicts)) {
    return { ok: false, error: `not an ${EXPORT_FORMAT} document` };
  }
  let entries = data.verdicts;
  if (strict) {
    const malformed = entries.findIndex((entry) => !wellFormed(entry));
    if (malformed !== -1) {
      const unit = entries[malformed]?.unit;
      const where = typeof unit === 'string' ? `on ${unit}` : `at index ${malformed} of its verdicts list`;
      return {
        ok: false,
        error: `the file holds a verdict record ${where} that is not an object with a string unit, verdict and at and a note, if any, that is a string or false-valued`,
      };
    }
    entries = entries.map((entry) => ({ ...entry, note: typeof entry.note === 'string' ? entry.note : '' }));
  }
  const mismatch = data.manifest_generated_at !== manifestGeneratedAt;
  if (mismatch && !force) return { ok: false, mismatch };
  let added = 0;
  let replaced = 0;
  let keptNewer = 0;
  let invalid = 0;
  const units = [];
  for (const entry of entries) {
    if (!entry || typeof entry.unit !== 'string' || !VERDICT_KINDS.includes(entry.verdict)) {
      invalid += 1;
      continue;
    }
    const existing = store.records.get(entry.unit);
    const pending = pendingAt?.(entry.unit);
    const kept = [existing?.at, pending].filter((at) => typeof at === 'string');
    const tied =
      serverHolds && pending === undefined && existing?.at === (entry.at ?? '') && !sameJudgment(existing, entry);
    if (!tied && kept.some((at) => at >= (entry.at ?? ''))) {
      keptNewer += 1;
      continue;
    }
    const taken = copiedRecord(entry.unit, entry);
    if (strict && store.clearedAt.get(entry.unit) >= taken.at) taken.at = changeTime(store, entry.unit);
    store.records.set(entry.unit, taken);
    touch(store, entry.unit, new Date().toISOString());
    units.push(entry.unit);
    if (existing) replaced += 1;
    else added += 1;
  }
  return { ok: true, mismatch, added, replaced, keptNewer, invalid, units };
}

export function recentNotes(store, verdict = null, { limit = 10, exclude = [] } = {}) {
  const excluded = new Set(exclude);
  const newestAt = new Map();
  for (const record of store.records.values()) {
    if (verdict !== null && record.verdict !== verdict) continue;
    const note = record.note;
    if (!note || excluded.has(note)) continue;
    const seen = newestAt.get(note);
    if (seen === undefined || record.at > seen) newestAt.set(note, record.at);
  }
  const notes = [...newestAt.keys()];
  notes.sort((a, b) => (newestAt.get(a) < newestAt.get(b) ? 1 : newestAt.get(a) > newestAt.get(b) ? -1 : 0));
  return notes.slice(0, limit);
}

// The records under each verdict.
export function verdictCounts(store) {
  const counts = { approve: 0, reject: 0, either: 0, identical: 0, neither: 0, skip: 0 };
  for (const record of store.records.values()) {
    counts[record.verdict] += 1;
  }
  return counts;
}
