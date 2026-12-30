import test from 'node:test';
import assert from 'node:assert/strict';
import { indexInventory, indexValues, liveValue, selectionOfPair, sideBlanks } from '../static/kern.js';
import { alikeContext } from '../static/kern-alike.js';
import { FEED_SECTIONS, feedCards } from '../static/kern-feed.js';
import { CLOSE_RELATIVE, askToGive, askedWith, nextAfterApart, relationText, relationWord, relativesNote, relativesOf, relativesToGive, splitStanding, stillAsked, valueToTake } from '../static/kern-relatives.js';

// Hand-made inventories, as in kern-alike.test.js: each entry is a leading or a following shape, `[name, rows, options]`, and every one that leads faces every one that follows. ELL before SEVEN has a closest gap of 3 px, and GAMMA before JAY is the same pair upside down. SLOPE is ELL with the blank of its two middle rows a pixel less, BEND with that of its four middle ones, CLOSED is ELL with a top stroke as long as its bottom one, whose closest gap is a pixel.
const ELL = ['#..', '#..', '#..', '#..', '#..', '###'];
const SLOPE = ['#..', '#..', '##.', '##.', '#..', '###'];
const BEND = ['#..', '##.', '##.', '##.', '##.', '###'];
const CLOSED = ['###', '#..', '#..', '#..', '#..', '###'];
const SEVEN = ['###', '..#', '..#', '..#', '..#', '..#'];
const GAMMA = ['###', '#..', '#..', '#..', '#..', '#..'];
const JAY = ['..#', '..#', '..#', '..#', '..#', '###'];
const HIGH = ['#', '#'];

function inventoryOf(leads, follows) {
  const doc = { ink_x: 0, configs: ['default'], runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [] };
  const add = (facing) => ([name, rows, { y = 0, mark = false, stance = null } = {}]) => {
    let rune = doc.runes.findIndex((one) => one.name === name);
    if (rune < 0) rune = doc.runes.push({ name, label: `·${name.replaceAll('_qs', '+').replace('qs', '')}`, letters: [], ...(mark && { glyph: true }) }) - 1;
    const glyph = doc.glyphs.push({ name, rune, rows, y, adv: rows[0].length + 1 }) - 1;
    return { side: doc.sides.push({ facing, name: stance ? `${name}[${stance}]` : name, rune, stance }) - 1, glyph };
  };
  const right = leads.map(add('leading'));
  const left = follows.map(add('following'));
  for (const one of right) {
    for (const two of left) {
      const id = doc.pairs.push({ lead: one.side, follow: two.side, member: [one.glyph, two.glyph], reach: ['word'], configs: [0] }) - 1;
      const [lead, follow] = [doc.sides[one.side].rune, doc.sides[two.side].rune];
      const entry = doc.rune_pairs.find((other) => other.lead === lead && other.follow === follow);
      if (entry) entry.pairs.push(id);
      else doc.rune_pairs.push({ lead, follow, pairs: [id], rep: id, joined: [], manual: [] });
    }
  }
  return indexInventory(doc);
}

function stateOf(model, by, { apart = [], kept = [], holds = [] } = {}) {
  const live = Object.entries(by).map(([key, value]) => ({ lead: key.split('|')[0], follow: key.split('|')[1], by: value, deciders: [{ file: 'x.yaml', path: 'kern[0]' }] }));
  const values = indexValues({ format: 'ams-kern-values/1', live: { values: live, error: null }, apart: { pairs: apart }, decided: { facing: {}, letters: {} }, tried: { facing: {}, letters: {} }, groups: {}, holds, feed: { kept, stale: [], error: null } });
  const valueOf = (id) => liveValue(model, values, id);
  return { values, valueOf, context: alikeContext(model, values, valueOf), split: splitStanding(model, values, valueOf) };
}

const at = (model, key) => model.pairByKey.get(key);
const keysOf = (model, list) => list.map((one) => model.pairKeys[one.id ?? one]);
const allAt = (model, by, other = {}) => Object.fromEntries(Object.entries({ ...Object.fromEntries(model.pairKeys.map((key) => [key, by])), ...other }).filter(([, value]) => value !== 0));

const names = ['qsOne', 'qsTwo', 'qsSix', 'qsTen', 'qsAce'];
const row = inventoryOf(names.map((name) => [name, ELL]), [['qsSeven', SEVEN]]);
const ONE = at(row, 'qsOne|qsSeven');

test('a pair’s relatives are the pairs whose two shapes are like its own, by the value each suggests, the value with the most behind it first', () => {
  const { context } = stateOf(row, allAt(row, -2, { 'qsAce|qsSeven': -1 }));
  const { groups, apart, silent } = relativesOf(context, ONE);
  assert.deepEqual(groups.map((group) => [group.gives, keysOf(row, group.relatives)]), [
    [-2, ['qsTwo|qsSeven', 'qsSix|qsSeven', 'qsTen|qsSeven']],
    [-1, ['qsAce|qsSeven']],
  ]);
  assert.deepEqual([apart, silent], [[], []]);
  const [first, second] = relativesOf(stateOf(row, { 'qsTwo|qsSeven': -2 }).context, ONE).groups;
  assert.deepEqual([first.gives, first.undone, second.gives, second.undone], [-2, 0, 0, 3], 'a 0 nobody set weighs a tenth');
});

test('a pair whose shapes differ is no relative, though it leaves the same gap on every row', () => {
  // From the top row down both pairs leave 3, 5, 5, 5, 5 and 3 px, ELL before SEVEN by a foot and a flag that point at each other's stroke, the other by a straight stroke before a bracket.
  const model = inventoryOf([['qsOne', ELL], ['qsStroke', ['#', '#', '#', '#', '#', '#']]], [['qsSeven', SEVEN], ['qsBracket', ['..###', '....#', '....#', '....#', '....#', '..###']]]);
  const [own, other] = ['qsOne|qsSeven', 'qsStroke|qsBracket'].map((key) => at(model, key));
  const gaps = (id) => [5, 4, 3, 2, 1, 0].map((y) => sideBlanks(model, id, true).get(y) + sideBlanks(model, id, false).get(y));
  assert.deepEqual(gaps(own), [3, 5, 5, 5, 5, 3]);
  assert.deepEqual(gaps(other), gaps(own));
  const { groups } = relativesOf(stateOf(model, allAt(model, -1)).context, own);
  assert.equal(groups.flatMap((group) => group.relatives).some((one) => one.id === other), false);
});

test('a ligature shares its last letter’s vote, and another stance of the pair’s own letters is no relative', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'half' }], ['qsOne', ELL, { stance: 'full' }], ['qsTwo', ELL], ['qsSix_qsTwo', ELL]], [['qsSeven', SEVEN]]);
  const { context } = stateOf(model, allAt(model, -2));
  const [group] = relativesOf(context, at(model, 'qsOne[half]|qsSeven')).groups;
  assert.deepEqual(keysOf(model, group.relatives), ['qsTwo|qsSeven', 'qsSix_qsTwo|qsSeven']);
  assert.deepEqual([keysOf(model, group.votes), group.undone], [['qsTwo|qsSeven'], 0]);
});

test('the ligatures of one letter do not outweigh two letters', () => {
  const model = inventoryOf([['qsOne', ELL], ...['qsTwo', 'qsSix_qsTwo', 'qsTen_qsTwo', 'qsAce', 'qsNew'].map((name) => [name, ELL])], [['qsSeven', SEVEN]]);
  const { context } = stateOf(model, { 'qsTwo|qsSeven': -1, 'qsSix_qsTwo|qsSeven': -1, 'qsTen_qsTwo|qsSeven': -1, 'qsAce|qsSeven': -2, 'qsNew|qsSeven': -2 });
  assert.deepEqual(relativesOf(context, at(model, 'qsOne|qsSeven')).groups.map((group) => [group.gives, group.relatives.length, group.votes.length]), [
    [-2, 2, 2],
    [-1, 3, 1],
  ]);
});

test('a relative marked apart is listed by itself, and one that only a record holds suggests nothing', () => {
  const { context } = stateOf(row, allAt(row, -2), { apart: ['qsTwo|qsSeven'], holds: ['qsSix|qsSeven'] });
  const { groups, apart, silent } = relativesOf(context, ONE);
  assert.deepEqual(groups.map((group) => keysOf(row, group.relatives)), [['qsTen|qsSeven', 'qsAce|qsSeven']]);
  assert.deepEqual(keysOf(row, apart), ['qsTwo|qsSeven']);
  assert.deepEqual(keysOf(row, silent), ['qsSix|qsSeven']);
});

test('the pairs kerned differently are the ones the feed asks about on other pairs’ evidence', () => {
  assert.equal(stateOf(row, allAt(row, -2)).split.count, 0);
  const odd = stateOf(row, allAt(row, -2, { 'qsOne|qsSeven': -1 }));
  assert.deepEqual([odd.split.count, keysOf(row, [...odd.split.pairs.keys()])], [1, ['qsOne|qsSeven']]);
  assert.deepEqual(feedCards(row, odd.values, odd.valueOf, { sections: FEED_SECTIONS }).map((card) => card.pairs), [[ONE]]);
  assert.equal(stateOf(row, allAt(row, -2, { 'qsOne|qsSeven': -1 }), { apart: ['qsOne|qsSeven'] }).split.count, 0);
  // Beside a mark the spacing rule alone raises a card, which rests on no other pair.
  const marks = inventoryOf([['qsOne', ELL]], [['asterisk', HIGH, { y: 7, mark: true }]]);
  const bare = stateOf(marks, {});
  assert.equal(feedCards(marks, bare.values, bare.valueOf, { sections: FEED_SECTIONS }).length, 1);
  assert.equal(bare.split.count, 0);
});

test('one press of the tour steps over the pairs one card asks about', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'half' }], ['qsOne', ELL, { stance: 'full' }], ...names.slice(1).map((name) => [name, ELL])], [['qsSeven', SEVEN]]);
  const { split } = stateOf(model, allAt(model, -2, { 'qsOne[half]|qsSeven': -1, 'qsOne[full]|qsSeven': -1 }));
  const both = ['qsOne[half]|qsSeven', 'qsOne[full]|qsSeven'];
  assert.deepEqual(keysOf(model, [...askedWith(split, at(model, both[0]))]), both);
  assert.deepEqual([...askedWith(split, at(model, 'qsTwo|qsSeven'))], [at(model, 'qsTwo|qsSeven')]);
});

test('marking a pair apart moves on to the next pair kerned differently, reading the mark as made', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'half' }], ['qsOne', ELL, { stance: 'full' }], ...names.slice(1).map((name) => [name, ELL])], [['qsSeven', SEVEN]]);
  const { values, valueOf } = stateOf(model, allAt(model, -2, { 'qsOne[half]|qsSeven': -1, 'qsOne[full]|qsSeven': -1 }));
  const from = selectionOfPair(model, at(model, 'qsOne[half]|qsSeven'));
  assert.deepEqual(nextAfterApart(model, values, valueOf, from.cursor, from.facing), selectionOfPair(model, at(model, 'qsOne[full]|qsSeven')));
  // ·Two differs only from ·One, the one pair like it that is kerned, so it differs from none once ·One is apart.
  const two = inventoryOf([['qsOne', ELL], ['qsTwo', ELL]], [['qsSeven', SEVEN]]);
  const pair = stateOf(two, { 'qsOne|qsSeven': -2 });
  assert.deepEqual(keysOf(two, [...pair.split.pairs.keys()]), ['qsTwo|qsSeven']);
  const { cursor, facing } = selectionOfPair(two, at(two, 'qsOne|qsSeven'));
  assert.equal(nextAfterApart(two, pair.values, pair.valueOf, cursor, facing), null);
});

test('the value to take is the one the relatives suggest, unless there is no room for it or none is suggested', () => {
  const { context } = stateOf(row, allAt(row, -2, { 'qsOne|qsSeven': 0 }));
  assert.deepEqual(valueToTake(context, ONE), { value: -2 });
  assert.match(valueToTake(stateOf(row, allAt(row, -3, { 'qsOne|qsSeven': 0 })).context, ONE).refusal, /suggest −3, which leaves no clear pixel/u);
  const model = inventoryOf([['qsOne', ELL], ['qsBox', CLOSED]], [['qsSeven', SEVEN]]);
  const lone = stateOf(model, {}).context;
  assert.match(valueToTake(stateOf(row, { 'qsOne|qsSeven': -1 }).context, ONE).refusal, /at 0 because nobody has kerned them/u);
  assert.match(valueToTake(lone, at(model, 'qsOne|qsSeven')).refusal, /No shape pair like this one/u);
  assert.match(valueToTake(lone, at(model, 'qsBox|qsSeven')).refusal, /a pixel apart or nearer/u);
});

test('a pair’s value goes only to its closest relatives the same way up, nearest first, less those marked apart or kept', () => {
  // ·Bend is 4 px off and has room for the value, so only its distance leaves it out.
  const model = inventoryOf([...names.map((name) => [name, ELL]), ['qsSlope', SLOPE], ['qsBend', BEND], ['qsGay', GAMMA]], [['qsSeven', SEVEN], ['qsJay', JAY]]);
  const by = { 'qsOne|qsSeven': -2, 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -1, 'qsTen|qsSeven': -1, 'qsAce|qsSeven': -1, 'qsSlope|qsSeven': -1, 'qsBend|qsSeven': -1, 'qsGay|qsJay': -1 };
  const kept = [{ lead: 'qsAce', follow: 'qsSeven', by: -1, suggested: -2 }];
  const { context } = stateOf(model, by, { apart: ['qsTen|qsSeven'], kept });
  const id = at(model, 'qsOne|qsSeven');
  const listed = relativesOf(context, id).groups.flatMap((group) => group.relatives);
  const relative = (key) => listed.find((one) => one.id === at(model, key));
  assert.ok(relative('qsSlope|qsSeven').distance <= CLOSE_RELATIVE && relative('qsBend|qsSeven').distance > CLOSE_RELATIVE);
  assert.equal(relative('qsGay|qsJay').relation, 'flip');
  assert.deepEqual(keysOf(model, relativesToGive(context, id).ids), ['qsSix|qsSeven', 'qsSlope|qsSeven']);
  // ·Six weighs less than ·Slope while nobody has kerned it, but is nearer.
  assert.deepEqual(keysOf(model, relativesToGive(stateOf(model, { ...by, 'qsSix|qsSeven': 0 }, { apart: ['qsTen|qsSeven'], kept }).context, id).ids), ['qsSix|qsSeven', 'qsSlope|qsSeven']);
});

test('a value that leaves no clear pixel is not given on', () => {
  const { context } = stateOf(row, allAt(row, -1, { 'qsOne|qsSeven': -3 }));
  assert.equal(context.index.closest[ONE], 3);
  assert.match(relativesToGive(context, ONE).refusal, /leaves it no clear pixel/u);
});

test('there is no value to give from a pair marked apart, not kerned or beside a mark, nor to give where no relative is close or left', () => {
  const refusal = (model, by, parts, key = 'qsOne|qsSeven') => relativesToGive(stateOf(model, by, parts).context, at(model, key)).refusal;
  assert.match(refusal(row, allAt(row, -1)), /left to change/u);
  assert.match(refusal(row, allAt(row, -1, { 'qsOne|qsSeven': 0 })), /You have not set/u);
  assert.match(refusal(row, allAt(row, -1, { 'qsOne|qsSeven': -2 }), { apart: ['qsOne|qsSeven'] }), /marked as kerned apart/u);
  const far = inventoryOf([['qsOne', ELL], ['qsBend', BEND]], [['qsSeven', SEVEN]]);
  assert.match(refusal(far, { 'qsOne|qsSeven': -1 }), /No relative the same way up is within 3 px/u);
  const marks = inventoryOf([['qsOne', ELL]], [['asterisk', HIGH, { y: 7, mark: true }]]);
  assert.match(refusal(marks, { 'qsOne|asterisk': -1 }, {}, 'qsOne|asterisk'), /Beside a mark/u);
});

test('a second press answers only the question that was shown', () => {
  const by = allAt(row, -1, { 'qsOne|qsSeven': -2 });
  const { context } = stateOf(row, by);
  const asked = askToGive(context, ONE);
  assert.deepEqual([asked.id, asked.value, keysOf(row, asked.ids)], [ONE, -2, ['qsTwo|qsSeven', 'qsSix|qsSeven', 'qsTen|qsSeven', 'qsAce|qsSeven']]);
  assert.equal(stillAsked(context, null, ONE), false);
  assert.equal(stillAsked(stateOf(row, by).context, asked, ONE), true, 'a reply that brings the same values leaves the question standing');
  assert.equal(stillAsked(context, asked, at(row, 'qsTwo|qsSeven')), false);
  assert.equal(stillAsked(stateOf(row, { ...by, 'qsOne|qsSeven': -1 }).context, asked, ONE), false);
  assert.equal(stillAsked(stateOf(row, { ...by, 'qsSix|qsSeven': -2 }).context, asked, ONE), false);
  // The same relatives at another value, and all but the last of them at the same one, are other questions.
  assert.equal(stillAsked(stateOf(row, { ...by, 'qsOne|qsSeven': 1 }).context, asked, ONE), false);
  assert.equal(stillAsked(stateOf(row, { ...by, 'qsAce|qsSeven': -2 }).context, asked, ONE), false);
});

test('the note says what the kerned relatives suggest, and only a pair the feed would ask about differs from them', () => {
  const noteOf = (by, parts) => {
    const { context, split } = stateOf(row, by, parts);
    return relativesNote(context, ONE, split);
  };
  const note = (text, differs = false) => ({ text, differs });
  assert.deepEqual(noteOf(allAt(row, -2)), note('All 4 kerned pairs like it suggest this value.'));
  assert.deepEqual(noteOf(allAt(row, -2, { 'qsOne|qsSeven': -1 })), note('All 4 kerned pairs like it suggest −2; this pair is −1.', true));
  assert.deepEqual(noteOf(allAt(row, -2, { 'qsOne|qsSeven': -1 }), { kept: [{ lead: 'qsOne', follow: 'qsSeven', by: -1, suggested: -2 }] }), note('All 4 kerned pairs like it suggest −2; you kept this pair at −1 in the feed.'));
  assert.deepEqual(noteOf(allAt(row, -2, { 'qsAce|qsSeven': -1 })), note('3 kerned pairs like it suggest this value and 1 suggests another.'));
  assert.deepEqual(noteOf({ 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -2, 'qsTen|qsSeven': -1, 'qsAce|qsSeven': -1, 'qsOne|qsSeven': -1 }), note('2 kerned pairs like it suggest −2 and 2 suggest another, but not clearly enough to mark this pair ≠.'));
  assert.deepEqual(noteOf(allAt(row, -3, { 'qsOne|qsSeven': -1 })), note('All 4 kerned pairs like it suggest −3; −3 leaves no clear pixel between these two shapes.'));
  // Pairs nobody kerned are not counted, since they hardly weigh.
  assert.deepEqual(noteOf({ 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -2 }), note('Both kerned pairs like it suggest −2; this pair is 0.', true));
  assert.deepEqual(noteOf({}), note('None of the pairs like it is kerned yet.'));
  assert.match(noteOf(allAt(row, -2), { apart: ['qsOne|qsSeven'] }).text, /^Marked as kerned apart/u);
  assert.deepEqual(noteOf(allAt(row, -2, { 'qsOne|qsSeven': -2 }), { apart: names.slice(1).map((name) => `${name}|qsSeven`) }), note('None of the pairs like it suggests a value.'));
});

test('of two pairs that each suggest the other’s value one is marked, and the note on the other says so', () => {
  const model = inventoryOf([['qsOne', ELL], ['qsTwo', ELL]], [['qsSeven', SEVEN]]);
  const { context, split } = stateOf(model, { 'qsOne|qsSeven': -1, 'qsTwo|qsSeven': -2 });
  assert.equal(split.pairs.size, 1);
  const other = model.pairKeys.map((key) => at(model, key)).find((id) => !split.pairs.has(id));
  assert.match(relativesNote(context, other, split).text, /one of them is marked ≠ because of this pair, and settling that one settles both/u);
});

test('a pair without a choice of value has no relatives, and the note says why a pair has none', () => {
  const noteOf = (model, by, key) => {
    const { context, split } = stateOf(model, by);
    return [relativesNote(context, at(model, key), split).text, relativesOf(context, at(model, key))];
  };
  const none = { groups: [], apart: [], silent: [] };
  const model = inventoryOf([['qsOne', ELL], ['qsBox', CLOSED], ['qsCrate', CLOSED]], [['qsSeven', SEVEN]]);
  const [alone, nothing] = noteOf(model, {}, 'qsOne|qsSeven');
  assert.match(alone, /^No other shape pair/u);
  assert.deepEqual(nothing, none);
  const [tight, empty] = noteOf(model, {}, 'qsBox|qsSeven');
  assert.match(tight, /^These two shapes are a pixel apart as drawn/u);
  assert.deepEqual(empty, none);
  // Before a mark, a stroke with the same edge set a pixel further back has room, and ·Bar has none.
  const STROKE = ['#', '#', '#', '#', '#', '#'];
  const marks = inventoryOf([['qsBar', STROKE], ['qsBack', STROKE.map((line) => `${line}.`)]], [['bar', STROKE, { mark: true }]]);
  const [, unlisted] = noteOf(marks, { 'qsBack|bar': -1 }, 'qsBar|bar');
  assert.deepEqual(unlisted, none);
  const stances = inventoryOf([['qsOne', ELL, { stance: 'half' }], ['qsOne', ELL, { stance: 'full' }]], [['qsSeven', SEVEN]]);
  assert.match(noteOf(stances, { 'qsOne[full]|qsSeven': -1 }, 'qsOne[half]|qsSeven')[0], /^Only other stances of the same two letters/u);
});

test('beside a mark the note tells the spacing rule’s suggestion from the kerned pairs’', () => {
  const model = inventoryOf([['qsOne', ELL], ['qsTwo', ELL]], [['asterisk', HIGH, { y: 7, mark: true }]]);
  const noteOf = (by) => {
    const { context, split } = stateOf(model, by);
    return relativesNote(context, at(model, 'qsOne|asterisk'), split).text;
  };
  assert.equal(noteOf({}), 'None of the pairs like it is kerned yet; the spacing rule alone suggests −1.');
  assert.equal(noteOf({ 'qsTwo|asterisk': -1 }), 'The one kerned pair like it suggests −1; this pair is 0.');
});

test('a tile says how far off a relative is, and its tooltip which side the difference is on', () => {
  assert.equal(relationWord({ relation: 'same', distance: 0 }), 'same edges');
  assert.equal(relationWord({ relation: 'flip', distance: 2.25 }), 'upside down, 2.25 px off');
  assert.equal(relationWord({ relation: 'mirror', distance: 0 }), 'mirrored, same edges');
  const model = inventoryOf([['qsOne', ELL], ['qsSlope', SLOPE], ['qsGay', GAMMA]], [['qsSeven', SEVEN], ['qsJay', JAY]]);
  const { context } = stateOf(model, allAt(model, -1));
  const id = at(model, 'qsOne|qsSeven');
  const find = (key) => relativesOf(context, id).groups.flatMap((group) => group.relatives).find((one) => one.id === at(model, key));
  assert.equal(relationText(model, id, find('qsSlope|qsSeven')), 'Shaped like the selected pair\nfirst shape: 2 px off\nsecond shape: the same edge\nclosest gap: the same');
  assert.equal(relationText(model, id, find('qsGay|qsJay')), 'Upside down, it is shaped like the selected pair\nfirst shape: the same edge\nsecond shape: the same edge\nclosest gap: the same');
});
