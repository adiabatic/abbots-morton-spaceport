import test from 'node:test';
import assert from 'node:assert/strict';
import { indexInventory, indexValues, liveValue } from '../static/kern.js';
import { acceptedValue, approvalOf, approves, changeCards, changedPairs, changesRefusal, changesStanding, groupCards, groupTitle, nextWaiting, servesChanges, similarPairs } from '../static/kern-changes.js';
import { cardAt, meetingLabel, neighborTile, shapesText, standingText } from '../static/kern-changes-view.js';

// Hand-made inventories, as in kern-feed.test.js: each entry is a pair of a leading and a following shape, `[name, rows, options]`.
const ELL = ['#..', '#..', '#..', '#..', '#..', '###'];
const SEVEN = ['###', '..#', '..#', '..#', '..#', '..#'];
const BAR = ['#', '#', '#', '#', '#', '#'];

function inventoryOf(leads, follows) {
  const doc = { ink_x: 0, configs: ['default'], runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [] };
  const add = (facing) => ([name, rows, { stance = null } = {}]) => {
    let rune = doc.runes.findIndex((one) => one.name === name);
    if (rune < 0) rune = doc.runes.push({ name, label: `·${name.replaceAll('_qs', '+').replace('qs', '')}`, letters: [] }) - 1;
    const glyph = doc.glyphs.push({ name, rune, rows, y: 0, adv: rows[0].length + 1 }) - 1;
    return { side: doc.sides.push({ facing, name: stance ? `${name}[${stance}]` : name, rune, stance }) - 1, glyph };
  };
  const right = leads.map(add('leading'));
  const left = follows.map(add('following'));
  for (const one of right) for (const two of left) doc.pairs.push({ lead: one.side, follow: two.side, member: [one.glyph, two.glyph], reach: ['word'], configs: [0] });
  return indexInventory(doc);
}

// The server's answer, from `lead|follow` keys: the values now, the accepted build's, and the approvals as `[key, was, by]`.
function valuesOf(now, before, approved = []) {
  const rows = (by) => Object.entries(by).map(([key, value]) => [...key.split('|'), value]);
  return indexValues({
    format: 'ams-kern-values/1',
    live: { values: rows(now).map(([lead, follow, by]) => ({ lead, follow, by })), error: null },
    apart: { pairs: [] },
    accepted: { present: true, taken_at: 'then', values: rows(before), error: null },
    approved: { pairs: approved.map(([key, was, by]) => ({ lead: key.split('|')[0], follow: key.split('|')[1], was, by, time: 'then' })), stale: [], error: null },
  });
}

const cardsOf = (model, values) => changeCards(model, values, (id) => liveValue(model, values, id));
const told = (model, card) => `${card.pairs.map((id) => model.pairKeys[id]).join(' ')} ${card.was}→${card.now}${card.approved ? ' ✓' : ''}`;

test('a change is a pair whose value is not the accepted build’s, and one that build lacks counts as 0 there', () => {
  const model = inventoryOf([['qsA', ELL], ['qsB', BAR]], [['qsX', SEVEN], ['qsY', BAR]]);
  const values = valuesOf({ 'qsA|qsX': -1, 'qsA|qsY': -2 }, { 'qsA|qsY': -2, 'qsB|qsX': 1 });
  const live = (id) => liveValue(model, values, id);
  assert.deepEqual(changedPairs(model, values, live).map(({ id, was, now }) => [model.pairKeys[id], was, now]), [['qsA|qsX', 0, -1], ['qsB|qsX', 1, 0]]);
  assert.equal(acceptedValue(model, values, model.pairByKey.get('qsB|qsY')), 0);
  const typed = (id) => (model.pairKeys[id] === 'qsA|qsY' ? -3 : live(id));
  assert.equal(changedPairs(model, values, typed).length, 3, 'a value on its way counts before any build');
});

test('the shapes of two letters, and the ligatures that end or begin in them, share a card only while they make the same move', () => {
  const model = inventoryOf([['qsA', ELL, { stance: 'full' }], ['qsA', BAR, { stance: 'half' }], ['qsB_qsA', ELL]], [['qsX', SEVEN], ['qsX_qsB', SEVEN]]);
  const now = { 'qsA[full]|qsX': -1, 'qsA[half]|qsX': -1, 'qsB_qsA|qsX': -1, 'qsA[full]|qsX_qsB': -2 };
  const cards = cardsOf(model, valuesOf(now, {}));
  assert.deepEqual(cards.map((card) => told(model, card)), ['qsA[full]|qsX qsA[half]|qsX qsB_qsA|qsX 0→-1', 'qsA[full]|qsX_qsB 0→-2']);
  assert.deepEqual(cards.map((card) => card.key), ['qsA:qsX:0:-1', 'qsA:qsX:0:-2']);
  assert.equal(meetingLabel(model, cards[0]), '·A·X');
  assert.equal(meetingLabel(model, cards[1]), '·A·X+B', 'a side with ligatures alone names them');
  const [ligature] = cardsOf(model, valuesOf({ 'qsB_qsA|qsX': -1, 'qsA[half]|qsX': -1 }, {}));
  assert.equal(model.pairKeys[ligature.exemplar], 'qsA[half]|qsX', 'a ligature is not what the card draws while a letter is there');
});

test('a card is approved once each of its pairs is, as they are now', () => {
  const model = inventoryOf([['qsA', ELL, { stance: 'full' }], ['qsA', BAR, { stance: 'half' }]], [['qsX', SEVEN]]);
  const now = { 'qsA[full]|qsX': -1, 'qsA[half]|qsX': -1 };
  const with_ = (...approved) => cardsOf(model, valuesOf(now, {}, approved))[0].approved;
  assert.equal(with_(['qsA[full]|qsX', 0, -1]), false);
  assert.equal(with_(['qsA[full]|qsX', 0, -1], ['qsA[half]|qsX', 0, -1]), true);
  assert.equal(with_(['qsA[full]|qsX', 0, -1], ['qsA[half]|qsX', 0, -2]), false, 'another value');
  assert.equal(with_(['qsA[full]|qsX', 0, -1], ['qsA[half]|qsX', -2, -1]), false, 'another accepted value');
  assert.equal(approves(null, 0, -1), false);
  const values = valuesOf(now, {}, [['qsA[full]|qsX', 0, -1]]);
  assert.equal(approvalOf(model, values, 0).by, -1);
  assert.equal(approvalOf(model, values, 1), null);
});

test('the letter that takes the most changes heads the first group, and changes that share none come last', () => {
  const letters = ['qsA', 'qsB', 'qsC', 'qsD'].map((name) => [name, ELL]);
  const model = inventoryOf(letters, [['qsW', SEVEN], ['qsX', SEVEN], ['qsY', SEVEN], ['qsZ', SEVEN]]);
  const now = Object.fromEntries(['qsA|qsW', 'qsA|qsX', 'qsB|qsX', 'qsC|qsX', 'qsA|qsY', 'qsA|qsZ', 'qsD|qsW'].map((key) => [key, -1]));
  const cards = cardsOf(model, valuesOf(now, {}));
  const groups = groupCards(model, cards);
  assert.deepEqual(groups.map((group) => [groupTitle(model, group), group.cards.map((card) => told(model, card))]), [
    ['After ·A', ['qsA|qsW 0→-1', 'qsA|qsX 0→-1', 'qsA|qsY 0→-1', 'qsA|qsZ 0→-1']],
    ['Before ·X', ['qsB|qsX 0→-1', 'qsC|qsX 0→-1']],
    ['Others', ['qsD|qsW 0→-1']],
  ]);
  assert.equal(groupTitle(model, groupCards(model, cards.filter((card) => told(model, card) !== 'qsA|qsW 0→-1'))[0]), 'Before ·X', 'of two that take as many, the one the inventory comes to first');
  assert.deepEqual(groupCards(model, []), []);
});

test('the similar pairs are of other letters, and those that did not change come first', () => {
  const letters = ['qsA', 'qsB', 'qsC'].map((name) => [name, ELL]);
  const model = inventoryOf([...letters, ['qsD', BAR]], [['qsX', SEVEN]]);
  const values = valuesOf({ 'qsA|qsX': -1, 'qsB|qsX': -1, 'qsC|qsX': -2 }, { 'qsC|qsX': -2 });
  const cards = cardsOf(model, values);
  const found = similarPairs(model, values, (id) => liveValue(model, values, id), cards).get('qsA:qsX:0:-1');
  assert.deepEqual(found.slice(0, 2).map(({ id, changed }) => [model.pairKeys[id], changed]), [['qsC|qsX', false], ['qsB|qsX', true]]);
  assert.ok(found.every(({ id }) => model.pairKeys[id] !== 'qsA|qsX'));
});

test('the next change to look at is the next one not approved, going round, and never the same one', () => {
  const cards = [['a', true], ['b', false], ['c', true], ['d', false]].map(([key, approved]) => ({ key, approved }));
  assert.equal(nextWaiting(cards, 'b').key, 'd');
  assert.equal(nextWaiting(cards, 'd').key, 'b');
  assert.equal(nextWaiting(cards, 'gone').key, 'b');
  assert.equal(nextWaiting(cards.slice(0, 2), 'b'), null);
  assert.deepEqual(changesStanding(cards), { total: 4, approved: 2, waiting: 2 });
});

test('a link to a change opens the change of the same letters when the value has moved since, and none when there is no change of them', () => {
  const cards = [['qsA', 'qsX', 0, -1], ['qsA', 'qsXy', 0, -1]].map(([lead, follow, was, now]) => ({ key: `${lead}:${follow}:${was}:${now}`, meeting: [lead, follow] }));
  assert.equal(cardAt(cards, 'qsA:qsXy:0:-1'), cards[1]);
  assert.equal(cardAt(cards, 'qsA:qsX:0:-3'), cards[0]);
  assert.equal(cardAt(cards, 'qsB:qsX:0:-1'), undefined);
});

test('a server without the accepted build’s values, or a machine without that build, is said', () => {
  const format = 'ams-kern-values/1';
  assert.equal(servesChanges(null), true);
  assert.match(changesRefusal(indexValues({ format, live: { values: [] } })), /older code/u);
  const answer = (accepted) => indexValues({ format, live: { values: [] }, approved: { pairs: [], stale: [], error: null }, accepted: { present: false, taken_at: null, values: [], error: null, ...accepted } });
  assert.match(changesRefusal(answer({})), /no snapshot of the accepted build/u);
  assert.equal(changesRefusal(answer({ error: 'the table is torn' })), 'The table is torn');
  assert.equal(changesRefusal(answer({ present: true })), null);
});

test('the page counts what is left, and a tile says how many shapes it covers', () => {
  assert.equal(standingText({ total: 51, approved: 12, waiting: 39 }), '51 changes from the accepted build · 12 approved · 39 left');
  assert.equal(standingText({ total: 1, approved: 0, waiting: 1 }), '1 change from the accepted build · 0 approved · 1 left');
  assert.equal(shapesText({ pairs: [1] }), null);
  assert.equal(shapesText({ pairs: [1, 2, 3] }), '3 shapes');
});

test('the arrow keys go to the tile beside, or to the nearest one of the next row, across the groups', () => {
  const box = (column, top) => ({ left: column * 100, right: column * 100 + 90, top });
  // Two rows of a group, the second one short, and a row of another group.
  const boxes = [box(0, 0), box(1, 0), box(2, 0), box(0, 50), box(0, 200), box(1, 200)];
  assert.equal(neighborTile(boxes, 0, 'right'), 1);
  assert.equal(neighborTile(boxes, 0, 'left'), 0);
  assert.equal(neighborTile(boxes, 5, 'right'), 5);
  assert.equal(neighborTile(boxes, 2, 'down'), 3, 'the only tile of the next row');
  assert.equal(neighborTile(boxes, 3, 'down'), 4);
  assert.equal(neighborTile(boxes, 5, 'up'), 3);
  assert.equal(neighborTile(boxes, 3, 'up'), 0);
  assert.equal(neighborTile(boxes, 1, 'up'), 1);
  assert.equal(neighborTile(boxes, 4, 'down'), 4);
});
