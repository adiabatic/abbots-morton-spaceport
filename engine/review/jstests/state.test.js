import test from 'node:test';
import assert from 'node:assert/strict';
import { parseHash, writeHash, STATE_KEYS, shedWorklist } from '../static/state.js';

test('parseHash returns nulls for an empty hash', () => {
  const state = parseHash('');
  for (const key of STATE_KEYS) assert.equal(state[key], null);
});

test('parseHash reads every key and coerces batch to an integer', () => {
  const state = parseHash('#class=join-dropped&batch=3&unit=u-0005&group=qsRoe:qsMay&config=ss05&family=qsMay&status=unverdicted');
  assert.equal(state.class, 'join-dropped');
  assert.equal(state.batch, 3);
  assert.equal(state.unit, 'u-0005');
  assert.equal(state.group, 'qsRoe:qsMay');
  assert.equal(state.config, 'ss05');
  assert.equal(state.family, 'qsMay');
  assert.equal(state.status, 'unverdicted');
});

test('parseHash rejects malformed and negative batch values', () => {
  assert.equal(parseHash('#batch=nope').batch, null);
  assert.equal(parseHash('#batch=-2').batch, null);
});

test('writeHash omits null and empty values', () => {
  const serialized = writeHash({ class: null, batch: 0, unit: '', group: null, config: null, family: null, status: null });
  assert.equal(serialized, 'batch=0');
});

test('hash state round-trips', () => {
  const state = {
    class: 'ss03-tea-oy-ligature-kept',
    batch: 6,
    unit: 'u-0412',
    group: 'qsTea:qsOy',
    config: 'ss02+ss03',
    family: null,
    status: 'reject',
  };
  const reparsed = parseHash(`#${writeHash(state)}`);
  assert.deepEqual(reparsed, { ...state, family: null, machine: null, units: null, order: null, queue: null, decision: null, stamp: null, view: null, pair: null, facing: null, pairs: null, feed: null, changes: null });
});

test('a units worklist is stored in the hash and round-trips', () => {
  assert.equal(parseHash('#units=u-1163,u-2224').units, 'u-1163,u-2224');
  assert.equal(parseHash('#batch=0').units, null);
  const serialized = writeHash({ batch: 0, units: 'u-1163,u-2224' });
  assert.equal(parseHash(`#${serialized}`).units, 'u-1163,u-2224');
});

test('a worklist order is stored in the hash beside the units it orders and round-trips', () => {
  const parsed = parseHash('#units=u-0002,u-0001&order=given');
  assert.equal(parsed.units, 'u-0002,u-0001');
  assert.equal(parsed.order, 'given');
  assert.equal(parseHash('#units=u-0001,u-0002').order, null);
  const serialized = writeHash({ units: 'u-0002,u-0001', order: 'given' });
  const reparsed = parseHash(`#${serialized}`);
  assert.equal(reparsed.units, 'u-0002,u-0001');
  assert.equal(reparsed.order, 'given');
});

test('the queue cursor is stored in the hash beside a units worklist and round-trips', () => {
  const parsed = parseHash('#units=u-0001,u-0002&queue=1');
  assert.equal(parsed.units, 'u-0001,u-0002');
  assert.equal(parsed.queue, '1');
  assert.equal(parseHash('#batch=0').queue, null);
  const serialized = writeHash({ units: 'u-0001,u-0002', queue: '1' });
  const reparsed = parseHash(`#${serialized}`);
  assert.equal(reparsed.units, 'u-0001,u-0002');
  assert.equal(reparsed.queue, '1');
});

test('shedWorklist drops the units worklist, the queue cursor, the view, and the kerning view’s selection and list of pairs when a navigation patch changes class, batch, group, config, family, or status', () => {
  for (const [key, value] of [['class', 'join-dropped'], ['batch', 2], ['group', 'qsTea:qsOy'], ['config', 'ss04'], ['family', 'qsMay'], ['status', 'verdicted']]) {
    assert.deepEqual(shedWorklist({ [key]: value }), { units: null, order: null, queue: null, decision: null, stamp: null, view: null, pair: null, facing: null, pairs: null, feed: null, changes: null, [key]: value }, `changing ${key} must shed the worklist, queue cursor, view, and kerning selection and list`);
  }
  const cleared = shedWorklist({ family: null, config: null, status: null, group: null });
  assert.equal(cleared.units, null, 'clear-filters sheds the worklist alongside the other filters');
  assert.equal(cleared.order, null, 'clear-filters sheds the worklist order alongside the worklist itself');
  assert.equal(cleared.queue, null, 'clear-filters sheds the queue cursor alongside the other filters');
  assert.equal(cleared.stamp, null, 'clear-filters sheds the worklist corpus stamp alongside the worklist it pins');
  assert.equal(cleared.view, null, 'clear-filters leaves the queue view too');
});

test('shedWorklist keeps a cursor move or machine toggle inside the worklist, injecting no queue key', () => {
  assert.deepEqual(shedWorklist({ unit: 'u-0001' }), { unit: 'u-0001' });
  assert.deepEqual(shedWorklist({ unit: 'u-0003' }), { unit: 'u-0003' });
  assert.deepEqual(shedWorklist({ machine: '1' }), { machine: '1' });
  assert.deepEqual(shedWorklist({}), {});
});

test('the corpus stamp is stored in the hash beside a queue worklist and round-trips', () => {
  const parsed = parseHash('#units=u-0001,u-0002&queue=1&stamp=2026-08-23T20%3A08%3A03Z');
  assert.equal(parsed.stamp, '2026-08-23T20:08:03Z');
  assert.equal(parseHash('#units=u-0001,u-0002&queue=1').stamp, null);
  const serialized = writeHash({ units: 'u-0001,u-0002', queue: '1', stamp: '2026-08-23T20:08:03Z' });
  const reparsed = parseHash(`#${serialized}`);
  assert.equal(reparsed.queue, '1');
  assert.equal(reparsed.stamp, '2026-08-23T20:08:03Z');
});

test('the decision key is stored in the hash beside a queue worklist and round-trips, the singleton run included', () => {
  assert.equal(parseHash('#units=u-0030&queue=1&decision=%23singletons').decision, '#singletons');
  assert.equal(parseHash('#units=u-0030&queue=1').decision, null);
  for (const decision of ['#singletons', 'c-bbe6acfa']) {
    const reparsed = parseHash(`#${writeHash({ units: 'u-0030', queue: '1', decision })}`);
    assert.equal(reparsed.units, 'u-0030');
    assert.equal(reparsed.decision, decision);
  }
});

test('the queue view is stored in the hash and round-trips', () => {
  assert.equal(parseHash('#view=queue').view, 'queue');
  assert.equal(parseHash('#batch=0').view, null);
  const serialized = writeHash({ view: 'queue' });
  assert.equal(serialized, 'view=queue');
  assert.equal(parseHash(`#${serialized}`).view, 'queue');
});

test('the machine toggle is stored in the hash and round-trips', () => {
  assert.equal(parseHash('#machine=1').machine, '1');
  assert.equal(parseHash('#batch=0').machine, null);
  const serialized = writeHash({ batch: 0, machine: '1' });
  assert.equal(serialized, 'batch=0&machine=1');
  assert.equal(parseHash(`#${serialized}`).machine, '1');
  assert.equal(writeHash({ batch: 0, machine: null }), 'batch=0');
});

test('round-trip preserves characters needing escaping', () => {
  const state = parseHash(`#${writeHash({ batch: 1, config: 'ss02+ss03+ss05', group: 'qsTea:qsOy' })}`);
  assert.equal(state.config, 'ss02+ss03+ss05');
  assert.equal(state.group, 'qsTea:qsOy');
});

test('the kerning view and its selection are stored in the hash and round-trip', () => {
  const serialized = writeHash({ view: 'kern', pair: 'qsNo:qsTea', facing: 'qsNo[flipped]|qsTea[half exit=x-height]' });
  const parsed = parseHash(`#${serialized}`);
  assert.equal(parsed.view, 'kern');
  assert.equal(parsed.pair, 'qsNo:qsTea');
  assert.equal(parsed.facing, 'qsNo[flipped]|qsTea[half exit=x-height]');
  assert.equal(parseHash('#view=kern').pair, null);
  assert.deepEqual(shedWorklist({ pair: 'qsNo:qsTea', facing: null }), { pair: 'qsNo:qsTea', facing: null });
});

test('the kerning view’s list of pairs is stored in the hash beside the focused pair, round-trips, and is shed with the selection', () => {
  const pairs = 'qsSee:qsOwe,qsZoo:qsOwe,qsDay_qsUtter:qsTea';
  const parsed = parseHash(`#view=kern&pairs=${pairs}`);
  assert.equal(parsed.pairs, pairs);
  assert.equal(parsed.pair, null);
  const reparsed = parseHash(`#${writeHash({ view: 'kern', pair: 'qsZoo:qsOwe', pairs })}`);
  assert.equal(reparsed.pairs, pairs);
  assert.equal(reparsed.pair, 'qsZoo:qsOwe');
  assert.equal(parseHash('#view=kern&pair=qsNo:qsTea').pairs, null);
  assert.equal(shedWorklist({ class: 'join-dropped' }).pairs, null);
  assert.deepEqual(shedWorklist({ pair: 'qsSee:qsOwe', facing: null, pairs }), { pair: 'qsSee:qsOwe', facing: null, pairs });
});

test('the kerning view’s changes are stored in the hash, the page of all of them and one’s card alike, and shed when a navigation leaves the view', () => {
  for (const changes of ['all', 'qsYe:qsDay:0:-1']) assert.equal(parseHash(`#${writeHash({ view: 'kern', changes })}`).changes, changes);
  assert.equal(parseHash('#view=kern&feed=next').changes, null);
  assert.equal(shedWorklist({ class: 'join-dropped' }).changes, null);
});

test('the kerning view’s feed card is stored in the hash beside the focused pair, round-trips, and is shed when a navigation leaves the view', () => {
  const feed = 'qsAwe|qsAwe:-3>-2';
  const parsed = parseHash(`#${writeHash({ view: 'kern', pair: 'qsAwe:qsAwe', feed })}`);
  assert.equal(parsed.view, 'kern');
  assert.equal(parsed.feed, feed);
  assert.equal(parsed.pair, 'qsAwe:qsAwe');
  assert.equal(parseHash('#view=kern&pair=qsNo:qsTea').feed, null);
  assert.equal(shedWorklist({ class: 'join-dropped' }).feed, null);
  assert.equal(shedWorklist({ batch: 2 }).feed, null);
  assert.deepEqual(shedWorklist({ pair: 'qsNo:qsTea', facing: null, feed }), { pair: 'qsNo:qsTea', facing: null, feed });
});
