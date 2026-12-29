import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { appliedNote, clearanceOf, indexInventory, runePairAt, sideEdge } from '../static/kern.js';
import {
  STAGE_ROWS,
  STAGE_TOP,
  cellDrawList,
  drawingsOf,
  glyphSquares,
  gridCellPixels,
  paintGuides,
  paintSquares,
  pairDrawList,
  textDrawList,
} from '../static/kern-draw.js';

const fixtureDir = new URL('../fixtures/', import.meta.url);
const inventory = JSON.parse(await readFile(new URL('kern-inventory.json', fixtureDir), 'utf8'));
const model = indexInventory(inventory);
const rune = (name) => model.runeIndex.get(name);

function recorder() {
  const calls = [];
  return {
    calls,
    set fillStyle(value) {
      calls.push(['fillStyle', value]);
    },
    fillRect(...args) {
      calls.push(['fillRect', ...args]);
    },
  };
}

test('a glyph’s squares sit right of its pen position by the drawing’s left bearing, its bottom row at its y', () => {
  const glyph = { rows: ['# ', ' #'], y: -1, adv: 3 };
  assert.deepEqual(glyphSquares(glyph, 5, 1), [
    { x: 6, y: 0 },
    { x: 7, y: -1 },
  ]);
  assert.deepEqual(glyphSquares(glyph, 5, 0), [
    { x: 5, y: 0 },
    { x: 6, y: -1 },
  ]);
});

test('an inventory that does not say how far right of its pen position a drawing starts has it start there', () => {
  const { ink_x: _inkX, ...rest } = inventory;
  const silent = indexInventory(rest);
  const zero = indexInventory({ ...inventory, ink_x: 0 });
  const [pair] = inventory.pairs;
  assert.deepEqual(pairDrawList(silent, pair.member, 0), pairDrawList(zero, pair.member, 0));
  assert.equal(pairDrawList(silent, pair.member, 0).minX, 0);
  assert.equal(gridCellPixels(silent), gridCellPixels(zero));
  assert.deepEqual([...sideEdge(silent, 0)], [...sideEdge(zero, 0)]);
});

test('a text is drawn at the inventory’s positions with each break shifted, the junction’s glyphs marked', () => {
  const noTea = runePairAt(model, rune('qsNo'), rune('qsTea'));
  const id = noTea.pairs.find((pairId) => inventory.pairs[pairId].witness !== null);
  const pair = inventory.pairs[id];
  const text = inventory.texts[pair.witness];
  const still = textDrawList(model, text, () => 0, pair.at);
  const moved = textDrawList(model, text, (gap) => (gap === id ? -1 : 0), pair.at);
  const following = (draw) => draw.squares.filter((square) => square.role === 'follow' || square.role === 'hit');
  assert.ok(still.squares.some((square) => square.role === 'lead'));
  assert.ok(following(still).length > 0);
  const stillFollow = following(still).map((square) => square.x).sort((a, b) => a - b);
  const movedFollow = following(moved).map((square) => square.x).sort((a, b) => a - b);
  assert.deepEqual(movedFollow, stillFollow.map((x) => x - 1));
  assert.equal(moved.closest.gap, still.closest.gap - 1);
});

test('ink two glyphs share is drawn as a hit in both', () => {
  const glyphs = [
    { name: 'a', rune: 0, rows: ['##'], y: 0, adv: 3 },
    { name: 'b', rune: 0, rows: ['#'], y: 0, adv: 2 },
  ];
  const tiny = indexInventory({ ...inventory, glyphs, pairs: [], rune_pairs: [], texts: [] });
  const draw = pairDrawList(tiny, [0, 1], -2);
  assert.deepEqual(
    draw.squares.map((square) => [square.x, square.role]),
    [
      [0, 'lead'],
      [1, 'hit'],
      [1, 'hit'],
    ],
  );
  assert.equal(draw.closest.gap, -1);
});

test('a grid cell draws its representative facing pair at its value, with the count of facing pairs, and an empty rune pair draws nothing', () => {
  const noTea = runePairAt(model, rune('qsNo'), rune('qsTea'));
  const cell = cellDrawList(model, noTea, (id) => (id === noTea.rep ? -2 : 0));
  assert.equal(cell.rep, noTea.rep);
  assert.equal(cell.value, -2);
  assert.equal(cell.count, noTea.pairs.length);
  assert.equal(cellDrawList(model, null, () => 0), null);
  assert.equal(cellDrawList(model, { ...noTea, pairs: [] }, () => 0), null);
  assert.ok(gridCellPixels(model) >= cell.maxX - cell.minX);
});

test('the painters fill a square per pixel in its role’s color, and the baseline and x-height as hairlines', () => {
  const context = recorder();
  paintSquares(context, [{ x: 2, y: 0, role: 'lead' }, { x: 3, y: 8, role: 'unknown' }], {
    scale: 4,
    originX: 10,
    originY: 20,
    colors: { lead: 'teal', other: 'gray' },
  });
  assert.deepEqual(context.calls, [
    ['fillStyle', 'teal'],
    ['fillRect', 18, 20 + STAGE_TOP * 4, 4, 4],
    ['fillStyle', 'gray'],
    ['fillRect', 22, 20, 4, 4],
  ]);
  const guides = recorder();
  paintGuides(guides, { width: 50, scale: 2, originX: 0, originY: 0, color: 'line' });
  assert.deepEqual(guides.calls, [
    ['fillStyle', 'line'],
    ['fillRect', 0, (STAGE_TOP + 1) * 2, 50, 1],
    ['fillRect', 0, (STAGE_TOP - 5) * 2, 50, 1],
  ]);
  assert.equal(STAGE_ROWS, 12);
});

test('a grid cell draws the shapes the two letters settle to alone, its rune pair’s rep_member, not the member its witness shows', () => {
  const noTea = runePairAt(model, rune('qsNo'), rune('qsTea'));
  const pair = inventory.pairs[noTea.rep];
  const other = inventory.glyphs.findIndex((glyph, index) => glyph.rune === rune('qsNo') && index !== noTea.rep_member[0]);
  assert.ok(other >= 0);
  const entry = { ...noTea, rep_member: [other, noTea.rep_member[1]] };
  const drawn = cellDrawList(model, entry, () => 0);
  const expected = pairDrawList(model, entry.rep_member, 0);
  assert.deepEqual(drawn.squares, expected.squares);
  assert.deepEqual(cellDrawList(model, noTea, () => 0).squares, pairDrawList(model, noTea.rep_member, 0).squares);
  assert.ok(pair.member);
});

test('a facing pair draws each of its drawings only when a mixed side gives it more than one', () => {
  assert.deepEqual(drawingsOf({ member: [0, 1] }), []);
  assert.deepEqual(drawingsOf({ member: [0, 1], drawings: [[0, 1]] }), []);
  assert.deepEqual(drawingsOf({ member: [0, 1], drawings: [[0, 1], [2, 1]] }), [[0, 1], [2, 1]]);
});

test('a clip leaves out every square that would not lie wholly inside it, so a wide pair stays in its grid cell', () => {
  const context = recorder();
  paintSquares(context, [{ x: 0, y: 0, role: 'lead' }, { x: 3, y: 0, role: 'follow' }, { x: 5, y: 0, role: 'follow' }], {
    scale: 2,
    originX: 10,
    originY: 0,
    colors: { lead: 'a', follow: 'b', other: 'c' },
    clip: { left: 10, right: 18 },
  });
  assert.deepEqual(
    context.calls.filter((call) => call[0] === 'fillRect').map((call) => call[1]),
    [10, 16],
  );
});

// A half letter over the letter that joins it, and the same mirrored: each is kerned by itself, and the letter beyond it comes nearer the break than its own ink does.
const apart = indexInventory({
  ink_x: 0,
  runes: [{ name: 'qsLlan' }, { name: 'qsTea' }, { name: 'qsRoe' }],
  glyphs: [
    { name: 'low', rune: 0, rows: ['  ', '  ', '##'], y: 0, adv: 3 },
    { name: 'half', rune: 1, rows: ['#', ' ', ' '], y: 0, adv: 2 },
    { name: 'half.over-next', rune: 1, rows: ['#', ' ', ' '], y: 0, adv: 2 },
    { name: 'under', rune: 2, rows: ['##', ' #', '##'], y: 0, adv: 3 },
    { name: 'half.under-last', rune: 1, rows: ['#', ' ', ' '], y: 0, adv: 2 },
    { name: 'far', rune: 2, rows: ['##', '# ', ' #'], y: 0, adv: 3 },
  ],
  sides: [
    { name: 'qsLlan', rune: 0, facing: 'leading', bitmap: null, cells: [0] },
    { name: 'qsTea[half]', rune: 1, facing: 'following', bitmap: null, cells: [1] },
    { name: 'qsTea[half exit=x-height bitmap=over-next]', rune: 1, facing: 'following', bitmap: 'over-next', cells: [2] },
    { name: 'qsTea[half entry=baseline bitmap=under-last]', rune: 1, facing: 'leading', bitmap: 'under-last', cells: [4] },
    { name: 'qsLlan', rune: 0, facing: 'following', bitmap: null, cells: [0] },
  ],
  pairs: [
    { lead: 0, follow: 1, member: [0, 1] },
    { lead: 0, follow: 2, member: [0, 2] },
    { lead: 3, follow: 4, member: [4, 0] },
  ],
  joined: [
    { lead: 1, follow: 2, member: [2, 5], witness: 0, at: 1 },
    { lead: 1, follow: 2, member: [2, 3], witness: 1, at: 0 },
    { lead: 2, follow: 1, member: [3, 4], witness: 2, at: 0 },
    { lead: 2, follow: 1, member: [3, 4], witness: null, at: null },
  ],
  texts: [
    { glyphs: [0, 2, 5], x: [0, 3, 4] },
    { glyphs: [2, 3], x: [0, -1] },
    { glyphs: [3, 4], x: [0, 1] },
  ],
  rune_pairs: [],
});

test('a shape kerned by itself is drawn with the nearest letter that joins it, whose ink counts as its side’s', () => {
  const alone = pairDrawList(apart, [0, 1], 0);
  assert.deepEqual([alone.squares.length, alone.closest.shared], [3, false]);
  const over = pairDrawList(apart, [0, 2], 0);
  // Of the two letters that join it, the one a pixel further left meets the leading letter's foot first.
  assert.deepEqual(over.squares.filter((square) => square.role === 'other').map(({ x, y }) => `${x},${y}`), ['2,2', '3,1', '2,0', '3,0']);
  assert.deepEqual([over.closest.gap, over.closest.y], [0, 0]);
  const under = pairDrawList(apart, [4, 0], 0);
  assert.deepEqual([under.minX, under.closest.gap, under.closest.y], [-1, 1, 0]);
});

test('the space of a shape kerned by itself counts the letters that join it', () => {
  assert.equal(clearanceOf(apart, 0, 0), null);
  assert.equal(clearanceOf(apart, 1, 0), 0);
  assert.equal(clearanceOf(apart, 1, -1), -1);
  assert.equal(clearanceOf(apart, 2, 0), 1);
  assert.deepEqual([...sideEdge(apart, 2)], [[2, -1], [1, 0], [0, -1]]);
  assert.deepEqual([...sideEdge(apart, 1)], [[2, 0]]);
});

test('a text counts the letter that joins a shape kerned by itself', () => {
  const text = { glyphs: [0, 2, 3], x: [0, 3, 2], gaps: [1, -1] };
  assert.deepEqual([textDrawList(apart, text, () => 0, 0).closest.gap, textDrawList(apart, { ...text, glyphs: [0, 1, 3] }, () => 0, 0).closest.shared], [0, false]);
});

test('an edit the server wrote says which shapes it left where they have room', () => {
  const own = { scope: 'qsVie | qsHe[half]', after: '- {right: {family: qsHe, stance: half}, by: -1}' };
  assert.equal(appliedNote([own], -1), '');
  assert.equal(appliedNote([own, { scope: 'qsVie | qsHe[half exit=x-height bitmap=over-next]', after: '- {}', hold: true }], -1), 'qsVie | qsHe[half exit=x-height bitmap=over-next] is looser, since the letter joined to it would bump.');
  assert.match(appliedNote([{ ...own, after: null }], -1), /file holds none/);
  assert.equal(appliedNote([{ ...own, after: null }], null), '');
});
