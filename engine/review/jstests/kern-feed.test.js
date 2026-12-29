import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { indexInventory, indexValues, liveValue } from '../static/kern.js';
import { alikeContext, precedentsOf, suggest, triedValues } from '../static/kern-alike.js';
import {
  FEED_AFTER_MARKS,
  FEED_BEFORE_MARKS,
  FEED_DEFAULT,
  FEED_LIKELY,
  FEED_MARKS,
  FEED_SECTIONS,
  FEED_SURE,
  LIKELY,
  cardAfter,
  cardGroups,
  cardLabel,
  cardMarks,
  feedCards,
  feedSectionLabel,
  feedStanding,
  questionText,
  triedText,
} from '../static/kern-feed.js';

// Hand-made inventories, as in kern-alike.test.js: each entry is a pair of a leading and a following shape, `[name, rows, options]`. Every pair of ELL and SEVEN is one shape, with a closest gap of 3 px, and GAMMA and JAY make the same one upside down.
const ELL = ['#..', '#..', '#..', '#..', '#..', '###'];
const SEVEN = ['###', '..#', '..#', '..#', '..#', '..#'];
const GAMMA = ['###', '#..', '#..', '#..', '#..', '#..'];
const JAY = ['..#', '..#', '..#', '..#', '..#', '###'];
const BAR = ['#', '#', '#', '#', '#', '#'];
const HIGH = ['#', '#'];
const high = (name, label) => [name, HIGH, { y: 7, mark: true, label }];

function inventoryOf(leads, follows, { manual = [] } = {}) {
  const doc = { ink_x: 0, configs: ['default'], runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [] };
  const add = (facing) => ([name, rows, { y = 0, mark = false, stance = null, label = null } = {}]) => {
    let rune = doc.runes.findIndex((one) => one.name === name);
    if (rune < 0) rune = doc.runes.push({ name, label: label ?? `·${name.replaceAll('_qs', '+').replace('qs', '')}`, letters: [], ...(mark && { glyph: true }) }) - 1;
    const glyph = doc.glyphs.push({ name, rune, rows, y, adv: rows[0].length + 1 }) - 1;
    return { side: doc.sides.push({ facing, name: stance ? `${name}[${stance}]` : name, rune, stance }) - 1, glyph };
  };
  const right = leads.map(add('leading'));
  const left = follows.map(add('following'));
  for (const one of right) for (const two of left) doc.pairs.push({ lead: one.side, follow: two.side, member: [one.glyph, two.glyph], reach: ['word'], configs: [0] });
  const model = indexInventory(doc);
  for (const key of manual) doc.texts.push({ manual: true, gaps: [model.pairByKey.get(key)], glyphs: [], x: [] });
  return model;
}

const GROUPS = { 'curly-quotes': { members: ['quoteleft', 'quoteright', 'quotedblleft', 'quotedblright'] }, 'opening-quotes': { members: ['quoteleft', 'quotedblleft'] }, 'closing-quotes': { members: ['quoteright', 'quotedblright'] } };

function valuesOf(by, { decided, tried, kept = [], apart = [], holds = [] } = {}) {
  const values = Object.entries(by).map(([key, value]) => ({ lead: key.split('|')[0], follow: key.split('|')[1], by: value, deciders: [{ file: 'x.yaml', path: 'kern[0]' }] }));
  return indexValues({ format: 'ams-kern-values/1', live: { values, error: null }, apart: { pairs: apart }, decided: { facing: {}, letters: {}, ...decided }, tried: { facing: {}, letters: {}, ...tried }, groups: GROUPS, holds, feed: { kept, stale: [], error: null } });
}

function feedOf(model, by, parts = {}, options = {}) {
  const values = valuesOf(by, parts);
  return feedCards(model, values, (id) => liveValue(model, values, id), options);
}

const keys = (cards) => cards.map((card) => card.key);
const names = (model, ids) => ids.map((id) => model.pairKeys[id]);
const kept = (key, by, suggested) => ({ lead: key.split('|')[0], follow: key.split('|')[1], by, suggested, time: '2026-12-25T00:00:00.000Z' });
// Every pair of `model` at `by`, but for those `other` gives.
const allAt = (model, by, other = {}) => Object.fromEntries(Object.entries({ ...Object.fromEntries(model.pairKeys.map((key) => [key, by])), ...other }).filter(([, value]) => value !== 0));

const ells = ['qsOne', 'qsTwo', 'qsSix', 'qsTen', 'qsAce'].map((name) => [name, ELL]);
const row = inventoryOf(ells, [['qsSeven', SEVEN]], { manual: ['qsTwo|qsSeven', 'qsTwo|qsSeven', 'qsSix|qsSeven'] });

test('a pair unlike the pairs of its shape is one card, with the pairs behind the suggestion', () => {
  const [card, ...rest] = feedOf(row, allAt(row, -2, { 'qsOne|qsSeven': -1 }));
  assert.deepEqual(rest, []);
  assert.deepEqual([card.key, card.section, card.kind, card.now, card.suggested, card.votes], ['qsOne:qsSeven:-1:-2', FEED_SURE, 'inconsistent', -1, -2, 4]);
  assert.deepEqual(names(row, card.pairs), ['qsOne|qsSeven']);
  assert.deepEqual(names(row, card.precedents).sort(), ['qsAce|qsSeven', 'qsSix|qsSeven', 'qsTen|qsSeven', 'qsTwo|qsSeven']);
  assert.deepEqual(card.counter, []);
  assert.equal(questionText(row, card), '·One | ·Seven is −1, but 4 similar pairs suggest −2.');
});

test('pairs that agree raise nothing, and values nobody chose raise nothing by themselves', () => {
  assert.deepEqual(feedOf(row, allAt(row, -2)), []);
  assert.deepEqual(feedOf(row, {}), []);
  assert.deepEqual(feedOf(row, { 'qsOne|qsSeven': -1 }).filter((card) => card.suggested === 0), [], 'four unset zeros do not ask for the one kerned pair back');
});

test('an answer may arrive with no `decided` and no `feed` part', () => {
  const values = indexValues({ format: 'ams-kern-values/1', live: { values: [{ lead: 'qsTwo', follow: 'qsSeven', by: -2 }], error: null } });
  assert.deepEqual(keys(feedCards(row, values, (id) => liveValue(row, values, id))).length, 4);
});

test('in a section, inconsistent cards go before undone ones, then the more confident, then the more common', () => {
  const found = feedOf(row, { 'qsTen|qsSeven': -2, 'qsAce|qsSeven': -2 }, { decided: { facing: { 'qsOne|qsSeven': 0 } } }, { sections: [FEED_SURE, FEED_LIKELY] });
  assert.deepEqual(keys(found), ['qsOne:qsSeven:0:-2', 'qsTwo:qsSeven:0:-2', 'qsSix:qsSeven:0:-2']);
  assert.deepEqual(found.map((card) => card.kind), ['inconsistent', 'undone', 'undone']);
  assert.ok(found[0].confidence > found[1].confidence);
  assert.equal(found[1].confidence, found[2].confidence);
  assert.deepEqual(found.slice(1).map((card) => card.common), [2, 1]);
});

test('sure letters go before likely ones, and a card resting only on upside-down pairs goes last in its section', () => {
  // ·Gam before ·Jay is ·Ell before ·Seven upside down, so with its own shape unkerned it has nothing else to go by.
  const model = inventoryOf([...ells, ['qsGam', GAMMA]], [['qsSeven', SEVEN], ['qsJay', JAY]]);
  const by = Object.fromEntries(['qsTwo', 'qsSix', 'qsTen', 'qsAce'].map((name) => [`${name}|qsSeven`, -2]));
  const found = feedOf(model, by, { apart: model.pairKeys.filter((key) => key.endsWith('qsJay') !== key.startsWith('qsGam')) });
  assert.deepEqual(found.map((card) => [card.key, card.relation, card.section]), [['qsOne:qsSeven:0:-2', 'same', FEED_SURE], ['qsGam:qsJay:0:-2', 'flip', FEED_SURE]]);
  assert.equal(questionText(model, found[1]), '·Gam | ·Jay is not kerned yet, and 4 similar pairs, upside down, suggest −2.');
  assert.deepEqual(FEED_SECTIONS.slice(0, 2), [FEED_SURE, FEED_LIKELY]);
  const likely = feedOf(row, { 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -2, 'qsTen|qsSeven': -1 }, { apart: ['qsAce|qsSeven'] }).find((card) => card.key.startsWith('qsOne'));
  assert.deepEqual([likely.key, likely.section], ['qsOne:qsSeven:0:-2', FEED_LIKELY]);
  assert.deepEqual(names(row, likely.counter), ['qsTen|qsSeven']);
});

test('the stances of a letter and the ligatures it ends are one card, and pairs at another value are another', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'plain' }], ['qsOne', ELL, { stance: 'curled' }], ['qsNine_qsOne', ELL], ['qsNine_qsOne', ELL, { stance: 'half' }], ...ells.slice(1)], [['qsSeven', SEVEN]]);
  const found = feedOf(model, allAt(model, -2, { 'qsOne[plain]|qsSeven': 0, 'qsOne[curled]|qsSeven': 0, 'qsNine_qsOne|qsSeven': 0, 'qsNine_qsOne[half]|qsSeven': -1 }));
  assert.deepEqual(found.map((card) => [card.key, names(model, card.pairs)]), [
    ['qsOne:qsSeven:-1:-2', ['qsNine_qsOne[half]|qsSeven']],
    ['qsOne:qsSeven:0:-2', ['qsOne[plain]|qsSeven', 'qsOne[curled]|qsSeven', 'qsNine_qsOne|qsSeven']],
  ]);
  assert.deepEqual(found.map((card) => cardLabel(model, card)), ['·Nine+One.half | ·Seven', '·One and ·Nine+One before ·Seven']);
  assert.match(questionText(model, found[1]), /^·One and ·Nine\+One before ·Seven are not kerned yet, /u);
});

test('a card of two letters names each letter and ligature it covers, and counts the ligatures past three names', () => {
  const lead = inventoryOf([['qsOne', ELL], ['qsNine_qsOne', ELL], ['qsTwo_qsOne', ELL], ['qsSix_qsOne', ELL]], [['qsSeven', SEVEN]]);
  const follow = inventoryOf([['qsOne', ELL]], [['qsSeven_qsTen', SEVEN], ['qsSeven', SEVEN], ['qsSeven_qsSix', SEVEN], ['qsSeven_qsTwo', SEVEN]]);
  const label = (model, keys) => cardLabel(model, { pairs: keys.map((key) => model.pairKeys.indexOf(key)), exemplar: model.pairKeys.indexOf(keys[0]) });
  assert.equal(label(lead, lead.pairKeys), '·One and 3 ligatures ending in it before ·Seven');
  assert.equal(label(follow, ['qsOne|qsSeven_qsTen', 'qsOne|qsSeven']), '·One before ·Seven and ·Seven+Ten');
  assert.equal(label(follow, ['qsOne|qsSeven_qsTen', 'qsOne|qsSeven_qsSix']), '·One before ·Seven+Ten and ·Seven+Six');
  assert.equal(label(follow, follow.pairKeys), '·One before ·Seven and 3 ligatures beginning with it');
});

test('a card’s key and order come from names, so an inventory numbered another way gives the same feed', () => {
  const by = { 'qsTwo|qsSeven': -2, 'qsTen|qsSeven': -2 };
  const other = inventoryOf([...ells].reverse(), [['qsSeven', SEVEN]], { manual: ['qsTwo|qsSeven', 'qsTwo|qsSeven', 'qsSix|qsSeven'] });
  assert.ok(keys(feedOf(row, by)).length > 1);
  assert.deepEqual(keys(feedOf(row, by)), keys(feedOf(other, by)));
});

test('a pair marked apart is never asked about and suggests nothing', () => {
  const by = allAt(row, -2, { 'qsOne|qsSeven': -1 });
  assert.deepEqual(feedOf(row, by, { apart: ['qsOne|qsSeven'] }), []);
  const [card] = feedOf(row, by, { apart: ['qsTwo|qsSeven'] });
  assert.ok(!names(row, card.precedents).includes('qsTwo|qsSeven'));
});

test('a kept answer hides its pair until its value or the suggestion changes', () => {
  const by = allAt(row, -2, { 'qsOne|qsSeven': 0 });
  const answer = { kept: [kept('qsOne|qsSeven', 0, -2)] };
  assert.deepEqual(feedOf(row, by, answer), []);
  assert.deepEqual(keys(feedOf(row, { ...by, 'qsOne|qsSeven': -1 }, answer)), ['qsOne:qsSeven:-1:-2'], 'the value moved');
  assert.deepEqual(keys(feedOf(row, allAt(row, -1, { 'qsOne|qsSeven': 0 }), answer)), ['qsOne:qsSeven:0:-1'], 'the suggestion moved');
});

test('an answer goes on to the next card of the old order that still stands, and the cards after it keep their places', () => {
  const by = { 'qsTen|qsSeven': -2, 'qsAce|qsSeven': -2 };
  const model = inventoryOf([...ells, ['qsBig', ELL], ['qsCub', ELL]], [['qsSeven', SEVEN]], { manual: ['qsTwo|qsSeven', 'qsSix|qsSeven'] });
  const before = feedOf(model, by);
  assert.deepEqual(keys(before), ['qsSix', 'qsTwo', 'qsBig', 'qsCub', 'qsOne'].map((name) => `${name}:qsSeven:0:-2`));
  const after = feedOf(model, { ...by, 'qsTwo|qsSeven': -2 }, {}, { before });
  assert.deepEqual(keys(after), ['qsSix', 'qsBig', 'qsCub', 'qsOne'].map((name) => `${name}:qsSeven:0:-2`));
  assert.equal(cardAfter(before, after, 'qsTwo:qsSeven:0:-2').key, 'qsBig:qsSeven:0:-2');
  assert.equal(cardAfter(before, after, 'qsOne:qsSeven:0:-2').key, 'qsSix:qsSeven:0:-2', 'past the end, the first card left');
  assert.equal(cardAfter(before, [], 'qsTwo:qsSeven:0:-2'), null);
});

test('the current card stays where it is when a refresh would rank it elsewhere, and a new card joins where it belongs', () => {
  const by = { 'qsTen|qsSeven': -2, 'qsAce|qsSeven': -2 };
  const before = feedOf(row, by);
  assert.deepEqual(keys(before), ['qsTwo:qsSeven:0:-2', 'qsSix:qsSeven:0:-2', 'qsOne:qsSeven:0:-2']);
  // ·One is put back to 0 by hand in another tab, which ranks its card first.
  const moved = [by, { decided: { facing: { 'qsOne|qsSeven': 0 } } }];
  assert.equal(feedOf(row, ...moved)[0].key, 'qsOne:qsSeven:0:-2');
  const after = feedOf(row, ...moved, { before });
  assert.deepEqual(keys(after), keys(before));
  const without = before.filter((card) => !card.key.startsWith('qsSix'));
  assert.deepEqual(keys(feedOf(row, by, {}, { before: without })), keys(before), 'a new card goes after the one it follows in the new order');
});

test('skipped cards go to the back in the order they were skipped', () => {
  const by = { 'qsTen|qsSeven': -2, 'qsAce|qsSeven': -2 };
  const skipped = ['qsSix:qsSeven:0:-2', 'qsTwo:qsSeven:0:-2'];
  assert.deepEqual(keys(feedOf(row, by, {}, { skipped })), ['qsOne:qsSeven:0:-2', ...skipped]);
});

const curly = [high('quoteleft', '‘'), high('quoteright', '’'), high('quotedblleft', '“'), high('quotedblright', '”')];
const quoted = inventoryOf([...curly, high('asterisk', '*'), high('dagger', '†')], [['qsJay', JAY]]);

test('the marks of a family beside a letter are one card, which names them and the groups among them', () => {
  const card = feedOf(quoted, {}).find((one) => one.key.startsWith('curly-quotes'));
  assert.deepEqual([card.key, card.section, card.kind, card.pairs.length], ['curly-quotes:letters:0:-1', FEED_AFTER_MARKS, 'undone', 4]);
  assert.equal(questionText(quoted, card), '·Jay after ‘, ’, “ and ” is not kerned yet; the spacing rule alone suggests −1.');
  const marks = cardMarks(quoted, card);
  assert.deepEqual(marks.map((mark) => [mark.side, mark.name, mark.text, names(quoted, mark.pairs)]), [
    ['lead', 'quoteleft', '‘', ['quoteleft|qsJay']],
    ['lead', 'quoteright', '’', ['quoteright|qsJay']],
    ['lead', 'quotedblleft', '“', ['quotedblleft|qsJay']],
    ['lead', 'quotedblright', '”', ['quotedblright|qsJay']],
  ]);
  assert.deepEqual(cardGroups(valuesOf({}), marks).map((group) => [group.name, group.whole]), [['curly-quotes', true], ['opening-quotes', false], ['closing-quotes', false]]);
  assert.deepEqual(card.items, marks.map((mark) => ({ key: mark.name, label: mark.text, pairs: mark.pairs })));
});

test('an answer for some of a card’s marks leaves the rest an open card with the same key and place', () => {
  const before = feedOf(quoted, {});
  assert.equal(before.length, 3);
  const card = before.find((one) => one.key.startsWith('curly-quotes'));
  const answered = { 'quoteleft|qsJay': -1, 'quotedblleft|qsJay': -1 };
  const after = feedOf(quoted, answered, {}, { before });
  assert.deepEqual(keys(after), keys(before));
  const left = after.find((one) => one.key === card.key);
  assert.deepEqual([left.kind, names(quoted, left.pairs)], ['undone', ['quoteright|qsJay', 'quotedblright|qsJay']]);
  const keeping = feedOf(quoted, answered, { kept: [kept('quoteright|qsJay', 0, -1)] }, { before });
  assert.deepEqual(names(quoted, keeping.find((one) => one.key === card.key).pairs), ['quotedblright|qsJay'], 'a mark the author keeps is off the card');
});

test('an answer for some of a letter’s stances leaves the rest an open card with the same key', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'plain' }], ['qsOne', ELL, { stance: 'curled' }], ...ells.slice(1)], [['qsSeven', SEVEN]]);
  const by = allAt(model, -2, { 'qsOne[plain]|qsSeven': 0, 'qsOne[curled]|qsSeven': 0 });
  const [before] = feedOf(model, by);
  const [after] = feedOf(model, { ...by, 'qsOne[plain]|qsSeven': -2 });
  assert.equal(before.pairs.length, 2);
  assert.deepEqual([after.key, names(model, after.pairs)], [before.key, ['qsOne[curled]|qsSeven']]);
});

test('a family of quotes the author split, opening from closing or single from double, raises no card on membership alone', () => {
  // The clearance rule gives −1 here, and the marks that differ from it are the only ones with a choice behind them for this letter.
  const model = inventoryOf(curly, [['qsJay', JAY]]);
  const opening = { 'quoteleft|qsJay': -2, 'quotedblleft|qsJay': -2, 'quoteright|qsJay': -1, 'quotedblright|qsJay': -1 };
  assert.deepEqual(feedOf(model, opening), []);
  const single = { 'quoteleft|qsJay': -2, 'quoteright|qsJay': -2, 'quotedblleft|qsJay': -1, 'quotedblright|qsJay': -1 };
  assert.deepEqual(feedOf(model, single), []);
  // Before a stem it gives 0, which is the value of the one mark no record sets.
  const stem = inventoryOf(curly, [['qsBar', BAR]]);
  const leftOut = { 'quoteleft|qsBar': -1, 'quotedblleft|qsBar': -1, 'quotedblright|qsBar': -1 };
  assert.deepEqual(feedOf(stem, leftOut), [], 'one mark left out of an answer');
});

test('marks beside marks are asked about only when the reader turns their section on', () => {
  const model = inventoryOf([['qsOne', ELL], high('quoteright', '’')], [high('asterisk', '*'), ['qsJay', JAY], ['period', ['#'], { mark: true, label: '.' }]]);
  const sections = (options) => new Set(feedOf(model, {}, {}, options).map((card) => card.section));
  assert.deepEqual(sections({}), new Set([FEED_BEFORE_MARKS, FEED_AFTER_MARKS]));
  assert.deepEqual(sections({ sections: FEED_SECTIONS }), new Set([FEED_BEFORE_MARKS, FEED_AFTER_MARKS, FEED_MARKS]));
  assert.ok(!FEED_DEFAULT.includes(FEED_MARKS));
  const standing = feedStanding(feedOf(model, {}, {}, { sections: FEED_SECTIONS }));
  assert.deepEqual(Object.keys(standing), [...FEED_SECTIONS, 'total']);
  assert.equal(standing.total, FEED_SECTIONS.reduce((sum, section) => sum + standing[section], 0));
  for (const section of FEED_SECTIONS) assert.notEqual(feedSectionLabel(section), section);
});

test('a mark and a letter whose ink comes too near at 0 are asked about, to be set looser', () => {
  // Half ·Tea stands over the next letter, whose stem starts a pixel left of it and so touches the stem before it.
  const model = inventoryOf([['colon', BAR, { mark: true, label: ':' }]], [['qsTea', ['#'], { y: 8 }]]);
  const { doc } = model;
  Object.assign(doc.sides[1], { bitmap: 'over-next', cells: [1] });
  doc.glyphs.push({ name: 'next', rune: 1, rows: BAR, y: 0, adv: 2 });
  doc.texts.push({ manual: false, gaps: [-1], glyphs: [1, 2], x: [0, -1] });
  doc.joined.push({ member: [1, 2], witness: 0, at: 0 });
  const [card, ...rest] = feedOf(model, {});
  assert.deepEqual(rest, []);
  assert.deepEqual([card.key, card.section, card.kind], ['colons:letters:0:1', FEED_AFTER_MARKS, 'undone']);
  assert.equal(questionText(model, card), '·Tea after : is not kerned yet; the spacing rule alone suggests +1.');
  assert.deepEqual(feedOf(model, { 'colon|qsTea': 1 }), []);
});

test('the letters on one side of a family of marks that the rule speaks for are one card, the most common first', () => {
  const marks = [high('quoteright', '’'), high('quoteleft', '‘'), high('asterisk', '*'), high('dagger', '†')];
  const model = inventoryOf([['qsOne', ELL, { stance: 'plain' }], ['qsOne', ELL, { stance: 'curled' }], ['qsNine_qsOne', ELL], ['qsTwo', ELL]], marks, { manual: ['qsTwo|dagger', 'qsTwo|dagger', 'qsTwo|asterisk'] });
  const found = feedOf(model, {});
  assert.deepEqual(keys(found), ['letters:dagger:0:-1', 'letters:asterisk:0:-1', 'letters:curly-quotes:0:-1']);
  for (const card of found) assert.deepEqual([card.basis, card.confidence, card.votes, card.kind], ['rule', null, 0, 'undone']);
  const quotes = found[2];
  assert.deepEqual(quotes.items.map((item) => [item.key, item.label, item.pairs.length]), [['qsOne', '·One', 6], ['qsTwo', '·Two', 2]], 'the stances of a letter and the ligature it ends are one item');
  assert.deepEqual(quotes.items.flatMap((item) => item.pairs).sort((one, two) => one - two), quotes.pairs);
  assert.equal(questionText(model, quotes), '·One and ·Two before ’ and ‘ are not kerned yet; the spacing rule alone suggests −1.');
});

test('a folded card answered for some of its letters keeps its key and its other letters', () => {
  const model = inventoryOf(['qsOne', 'qsTwo', 'qsSix', 'qsTen'].map((name) => [name, ELL]), [high('quoteright', '’'), high('asterisk', '*')]);
  const before = feedOf(model, {});
  assert.equal(questionText(model, before.find((card) => card.key === 'letters:asterisk:0:-1')), '4 letters before * are not kerned yet; the spacing rule alone suggests −1.');
  const after = feedOf(model, { 'qsOne|asterisk': -1, 'qsTwo|asterisk': -1 }, {}, { before });
  assert.deepEqual(keys(after), keys(before));
  const left = after.find((card) => card.key === 'letters:asterisk:0:-1');
  assert.deepEqual(left.items.map((item) => item.key), ['qsSix', 'qsTen']);
  assert.equal(left.basis, 'precedents');
  assert.equal(questionText(model, left), '·Six and ·Ten before * are not kerned yet; the spacing rule suggests −1.');
});

test('a value the author chose beside a mark, and a suggestion that is not the rule’s, are asked about by themselves', () => {
  const model = inventoryOf(['qsOne', 'qsTwo', 'qsSix'].map((name) => [name, ELL]), [high('asterisk', '*')]);
  assert.deepEqual(keys(feedOf(model, { 'qsOne|asterisk': -1, 'qsTwo|asterisk': -1 }, { decided: { facing: { 'qsSix|asterisk': 0 } } })), ['qsSix:asterisk:0:-1']);
  const [card] = feedOf(model, { 'qsOne|asterisk': -2, 'qsTwo|asterisk': -2 });
  assert.equal(card.key, 'qsSix:asterisk:0:-2');
  assert.equal(questionText(model, card), '·Six before * is not kerned yet, and only 2 similar pairs suggest −2.');
  assert.deepEqual(card.items, [{ key: 'asterisk', label: '*', pairs: card.pairs }]);
});

test('a letter card’s items are its shapes', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'plain' }], ['qsOne', ELL, { stance: 'curled' }], ...ells.slice(1)], [['qsSeven', SEVEN]]);
  const [card] = feedOf(model, allAt(model, -2, { 'qsOne[plain]|qsSeven': 0, 'qsOne[curled]|qsSeven': 0 }));
  assert.deepEqual(card.items.map((item) => [item.key, item.label, item.pairs]), card.pairs.map((id) => [model.pairKeys[id], `·One${model.pairKeys[id].slice('qsOne'.length, model.pairKeys[id].indexOf('|'))} | ·Seven`, [id]]));
  assert.equal(card.items.length, 2);
});

test('a card names every mark it asks about, in a word where the mark does not show well', () => {
  const marks = [high('parenright', ')'), high('bracketright', ']'), high('periodcentered.lowered', 'periodcentered.lowered'), high('qsAngleParenLeft', 'qsAngleParenLeft')];
  // Low marks before the high ones, so that two marks have room between them as a letter and a mark do.
  const low = (name, label) => [name, HIGH, { mark: true, label }];
  const model = inventoryOf([['qsOne', ELL], low('parenright', ')'), low('bracketright', ']')], marks);
  const found = new Map(feedOf(model, {}, {}, { sections: FEED_SECTIONS }).map((card) => [card.key, card]));
  const label = (key) => cardLabel(model, found.get(key));
  assert.equal(label('letters:brackets:0:-1'), '·One before ) and ]');
  assert.equal(label('letters:lowered-namer-dot:0:-1'), '·One before the lowered namer dot');
  assert.equal(label('letters:angle-parentheses:0:-1'), '·One before the left angle parenthesis');
  assert.equal(found.get('letters:angle-parentheses:0:-1').items[0].label, 'left angle parenthesis');
  const two = found.get('brackets:brackets:0:-1');
  assert.match(questionText(model, two), /^\) and \] before \) and \] are not kerned yet;/u);
  assert.deepEqual(two.items.flatMap((item) => item.pairs).sort((one, other) => one - other), two.pairs, 'each pair is in one item');
});

test('a card whose suggestion the author set before and changed goes last in its section and says so', () => {
  const row = inventoryOf([...ells, ['qsBig', ELL], ['qsCub', ELL], ['qsDot', ELL]], [['qsSeven', SEVEN]]);
  const by = { ...Object.fromEntries(['qsTen', 'qsAce', 'qsBig', 'qsCub', 'qsDot'].map((name) => [`${name}|qsSeven`, -2])), 'qsOne|qsSeven': -1 };
  const parts = { tried: { facing: { 'qsOne|qsSeven': [-2] } } };
  assert.equal(feedOf(row, by)[0].key, 'qsOne:qsSeven:-1:-2');
  const found = feedOf(row, by, parts);
  assert.deepEqual([found.at(-1).key, found.at(-1).tried], ['qsOne:qsSeven:-1:-2', true]);
  assert.deepEqual(found.map((card) => card.section), [FEED_SURE, FEED_SURE, FEED_SURE]);
  assert.equal(triedText(row, valuesOf(by, parts), found.at(-1)), 'You set −2 here before, then changed it.');
  assert.equal(triedText(row, valuesOf(by, parts), found[0]), null);
  const other = { tried: { facing: { 'qsOne|qsSeven': [-3] } } };
  assert.equal(feedOf(row, by, other)[0].tried, false, 'another value was tried, not this one');
});

test('a 0 set by hand is said to be that and no more', () => {
  const by = allAt(row, -2, { 'qsOne|qsSeven': 0 });
  const said = (values, parts) => triedText(row, valuesOf(values, parts), feedOf(row, values, parts)[0]);
  assert.equal(said(by, {}), null);
  assert.equal(said(by, { decided: { letters: { 'qsOne|qsSeven': 0 } } }), 'You set 0 here by hand.');
  assert.equal(said({ ...by, 'qsOne|qsSeven': -1 }, { decided: { facing: { 'qsOne|qsSeven': 0 } } }), null, 'the value stands at −1 since');
});

test('a held pair is still asked about, as one nobody chose, and speaks for no other', () => {
  const by = allAt(row, -2, { 'qsOne|qsSeven': -1 });
  const [card, ...rest] = feedOf(row, by, { holds: ['qsOne|qsSeven'] });
  assert.deepEqual(rest, []);
  assert.deepEqual([card.key, card.kind, card.held], ['qsOne:qsSeven:-1:-2', 'undone', true]);
  assert.equal(questionText(row, card), '·One | ·Seven is −1, and 4 similar pairs suggest −2.');
  assert.deepEqual(feedOf(row, { 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -2 }, { holds: ['qsTwo|qsSeven', 'qsSix|qsSeven'] }), []);
});

test('of two pairs that each ask for the other’s value on the other’s evidence, one is asked about', () => {
  const model = inventoryOf(ells.slice(0, 2), [['qsSeven', SEVEN]]);
  const [card, ...rest] = feedOf(model, { 'qsOne|qsSeven': -1, 'qsTwo|qsSeven': -2 });
  assert.deepEqual(rest, []);
  assert.deepEqual([card.key, names(model, card.precedents)], ['qsOne:qsSeven:-1:-2', ['qsTwo|qsSeven']]);
  assert.deepEqual(feedOf(model, { 'qsOne|qsSeven': -2, 'qsTwo|qsSeven': -2 }), [], 'and its answer settles both');
});

test('a mark card whose chosen precedents favor another value is not asked', () => {
  const model = inventoryOf([['qsOne', ELL], ['qsTwo', ELL]], [high('quoteright', '’'), high('asterisk', '*')]);
  assert.ok(keys(feedOf(model, {})).includes('letters:asterisk:0:-1'));
  const decided = { facing: { 'qsTwo|quoteright': 0 } };
  assert.ok(!feedOf(model, {}, { decided }).some((card) => card.pairs.includes(model.pairByKey.get('qsOne|asterisk'))), 'the one kerned pair says 0, which ·One before * has');
});

// The repository's fixtures (kern.test.js says what they hold), whose values set flipped ·No before half ·Tea to −1 and nothing else. ·Bay before half ·Tea is the one pair shaped at all like it, 4 px away.
const fixtureDir = new URL('../fixtures/', import.meta.url);
const inventory = indexInventory(JSON.parse(await readFile(new URL('kern-inventory.json', fixtureDir), 'utf8')));
const payload = JSON.parse(await readFile(new URL('kern-values.json', fixtureDir), 'utf8'));

test('the server’s `tried` in the repository’s fixture names the value a pair was set to before the one it has', () => {
  const id = inventory.pairByKey.get('qsNo[flipped]|qsTea[half exit=x-height]');
  assert.deepEqual(triedValues(inventory, indexValues(payload), id, -1), [-2]);
  assert.equal(triedText(inventory, indexValues(payload), { pairs: [id], now: -1, suggested: -2 }), 'You set −2 here before, then changed it.');
});

test('over the repository’s fixtures, one distant pair suggests its value to the pair like it and is too little to ask on', () => {
  const values = indexValues(payload);
  const valueOf = (id) => liveValue(inventory, values, id);
  const context = alikeContext(inventory, values, valueOf);
  const bayTea = inventory.pairByKey.get('qsBay|qsTea[half exit=x-height]');
  const [only, ...rest] = precedentsOf(inventory, bayTea, context);
  assert.deepEqual(rest, []);
  assert.deepEqual([inventory.pairKeys[only.id], only.relation, only.distance, only.gives], ['qsNo[flipped]|qsTea[half exit=x-height]', 'same', 4, -1]);
  const found = suggest(inventory, bayTea, context);
  assert.equal(found.value, -1);
  assert.ok(found.confidence < LIKELY);
  assert.deepEqual(feedCards(inventory, values, valueOf, { sections: FEED_SECTIONS }), []);
  assert.equal(context.decided(inventory.pairByKey.get('qsNo[loop]|qsTea[full]')), true, 'kept at 0 in the fixture’s feed');
});
