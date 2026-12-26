import test from 'node:test';
import assert from 'node:assert/strict';
import { indexInventory, indexValues } from '../static/kern.js';
import { besideMark, clickGate, frameOf, gapWords, historyText, keptEntries, lettersLabel, nextCard, notationText, othersToChange, relationPhrase, servesFeed, wordOf } from '../static/kern-feed-view.js';

const cardsOf = (...keys) => keys.map((key) => ({ key }));

// Two letters before a letter and before a mark, and the mark before the letter, with the texts that hold them.
const model = (() => {
  const side = (facing, rune, name, stance = null) => ({ facing, name, rune, stance });
  const pair = (lead, follow, witness = null, at = 0) => ({ lead, follow, member: [0, 0], reach: ['word'], configs: [0], witness, at });
  return indexInventory({
    ink_x: 1,
    configs: ['default'],
    runes: [
      { name: 'qsPea', label: '·Pea', letters: [] },
      { name: 'qsTea', label: '·Tea', letters: [] },
      { name: 'hyphen', label: '-', letters: [], glyph: true },
    ],
    glyphs: [{ name: 'qsPea', rune: 0, rows: ['#'], y: 0, adv: 2 }],
    sides: [side('leading', 0, 'qsPea'), side('leading', 1, 'qsTea[half]', 'half'), side('leading', 2, 'hyphen'), side('following', 1, 'qsTea'), side('following', 2, 'hyphen')],
    pairs: [pair(0, 3), pair(1, 3, 2, 1), pair(0, 4), pair(2, 3)],
    joined: [],
    texts: [
      { manual: true, notation: 'long', gaps: [null, 0, null], glyphs: [0, 0, 0, 0], x: [] },
      { manual: true, notation: 'short', gaps: [0], glyphs: [0, 0], x: [] },
      { manual: false, notation: 'witness', gaps: [null, 1], glyphs: [0, 0, 0], x: [] },
    ],
    rune_pairs: [
      { lead: 0, follow: 1, pairs: [0], joined: [], manual: [0, 1] },
      { lead: 1, follow: 1, pairs: [1], joined: [], manual: [] },
      { lead: 0, follow: 2, pairs: [2], joined: [], manual: [] },
      { lead: 2, follow: 1, pairs: [3], joined: [], manual: [] },
    ],
  });
})();
const [LETTERS, HALF, BEFORE_MARK, AFTER_MARK] = [0, 1, 2, 3];
const cardOf = (exemplar, rest = {}) => ({ exemplar, pairs: [exemplar], precedents: [], kind: 'inconsistent', now: 0, suggested: -1, ...rest });

test('the next card is the one after the answered one, and a skipped card waits for the others', () => {
  const before = cardsOf('a', 'b', 'c', 'd');
  assert.equal(nextCard(before, cardsOf('a', 'c', 'd'), 'b').key, 'c');
  assert.equal(nextCard(before, cardsOf('a', 'c', 'd'), 'b', { skipped: ['c'] }).key, 'd');
  assert.equal(nextCard(before, cardsOf('a', 'c'), 'b', { skipped: ['a', 'c'] }).key, 'c');
  assert.equal(nextCard(before, [], 'b'), null);
});

test('a card the server refused to change comes next, though it was skipped', () => {
  const before = cardsOf('a', 'b', 'c', 'd');
  assert.equal(nextCard(before, cardsOf('a', 'c', 'd'), 'b', { skipped: ['a'], refused: ['a'] }).key, 'a');
  assert.equal(nextCard(before, before, 'b', { refused: ['b'] }).key, 'c', 'the card in front is not its own next');
});

test('a server without the feed’s parts is told from one that has not answered', () => {
  const format = 'ams-kern-values/1';
  assert.equal(servesFeed(null), true);
  assert.equal(servesFeed(indexValues({ format, live: { values: [] } })), false);
  assert.equal(servesFeed(indexValues({ format, live: { values: [] }, decided: { facing: {}, letters: {} }, feed: { kept: [], stale: [], error: null } })), true);
});

test('a value kept against another suggestion is said on the card', () => {
  const values = indexValues({ format: 'ams-kern-values/1', live: { values: [] }, feed: { kept: [{ lead: 'qsPea', follow: 'qsTea', by: 0, suggested: -2 }], stale: [], error: null } });
  assert.equal(historyText(model, values, cardOf(LETTERS)), 'You kept 0 here before, when the suggestion was −2.');
  assert.equal(historyText(model, values, cardOf(HALF)), '');
});

test('the others to change are the precedents at another value, and none beside a mark or for a value nobody chose', () => {
  const valueOf = (id) => (id === HALF ? -2 : 0);
  assert.deepEqual(othersToChange(model, cardOf(LETTERS, { precedents: [HALF, LETTERS] }), valueOf), [HALF]);
  assert.deepEqual(othersToChange(model, cardOf(LETTERS, { kind: 'undone', precedents: [HALF, LETTERS] }), valueOf), []);
  assert.equal(besideMark(model, cardOf(LETTERS)), false);
  for (const id of [BEFORE_MARK, AFTER_MARK]) {
    assert.equal(besideMark(model, cardOf(id)), true);
    assert.deepEqual(othersToChange(model, cardOf(id, { precedents: [HALF] }), valueOf), []);
  }
});

test('a card’s word is the shortest of the Manual that holds its pair, else the witness text', () => {
  const shown = (card) => {
    const found = wordOf(model, card);
    return found && [found.text.notation, found.at, found.manual];
  };
  assert.deepEqual(shown(cardOf(LETTERS)), ['short', 0, true]);
  assert.deepEqual(shown(cardOf(HALF)), ['witness', 1, false]);
  assert.deepEqual(shown(cardOf(HALF, { pairs: [HALF, LETTERS] })), ['short', 0, true]);
  assert.equal(shown(cardOf(AFTER_MARK)), null);
});

test('two drawings share one frame, so what does not move stands still', () => {
  const { scale, originX } = frameOf([{ minX: 0, maxX: 9 }, { minX: -2, maxX: 7 }], 140, 30);
  assert.equal(scale, 10);
  assert.equal(originX, 30);
  assert.equal(frameOf([{ minX: 0, maxX: 9 }], 1000, 30).scale, 30);
  assert.equal(frameOf([{ minX: 0, maxX: 99 }], 20, 30).scale, 1);
});

test('labels leave out the sides’ keys, and a relation reads as words', () => {
  assert.equal(lettersLabel(model, HALF), '·Tea | ·Tea');
  assert.equal(relationPhrase('flip'), 'upside down');
  assert.equal(relationPhrase('mirror'), 'mirrored');
});

test('a caption says how near the ink comes, and whether it meets', () => {
  assert.deepEqual(gapWords({ gap: 3, shared: true, y: 0 }, 2), { text: '2 px of space', contact: false });
  assert.deepEqual(gapWords({ gap: -3, shared: false, y: null }, 2), { text: '2 px of space', contact: false });
  assert.deepEqual(gapWords({ gap: -3, shared: false, y: null }, null), { text: 'no near ink', contact: false });
  assert.deepEqual(gapWords({ gap: 1, shared: true, y: 0 }, 0), { text: 'corners touch', contact: false });
  for (const closest of [{ gap: 0, shared: true, y: 0 }, { gap: -1, shared: true, y: 0 }, { gap: 1, shared: true, overlap: true, y: 0 }]) assert.equal(gapWords(closest, 1).contact, true);
});

test('a sample’s notation shows a mark as written', () => {
  assert.equal(notationText(model, { notation: 'hyphen | ·See | ·Zoo' }), '- | ·See | ·Zoo');
});

test('a card’s own pairs are kept against its suggestion', () => {
  assert.deepEqual(keptEntries(model, null, () => 0, [LETTERS, HALF], -2, -1), [
    { id: LETTERS, by: -2, suggested: -1 },
    { id: HALF, by: -2, suggested: -1 },
  ]);
});

test('a double click counts once, separate clicks and presses of the keyboard each time', () => {
  const counts = clickGate(400);
  const click = (detail, timeStamp) => counts({ detail, timeStamp });
  assert.deepEqual([click(1, 1000), click(2, 1100), click(3, 1200)], [true, false, false]);
  assert.deepEqual([click(1, 2000), click(1, 2100)], [true, false], 'a double tap whose taps each count as a first click');
  assert.deepEqual([click(1, 3000), click(2, 3450)], [true, false], 'a slow double click');
  assert.deepEqual([click(1, 4000), click(1, 5000)], [true, true]);
  assert.deepEqual([click(0, 5010), click(0, 5020)], [true, true]);
});
