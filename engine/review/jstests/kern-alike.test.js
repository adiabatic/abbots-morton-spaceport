import test from 'node:test';
import assert from 'node:assert/strict';
import { indexInventory, indexValues } from '../static/kern.js';
import { BY_PRECEDENTS, BY_RULE, QUIKSCRIPT, UNSET_WEIGHT, alikeContext, alikeIndex, handSetValue, hasRoom, markGroups, meetingOf, precedentsOf, suggest, triedValues } from '../static/kern-alike.js';

// Small hand-made inventories. A letter's drawing is its rows from the top one down, the bottom one on row `y`; every letter that leads faces every one that follows. A letter's right side is trimmed by a pixel, so two straight strokes start a pixel apart, and a mark's is not.
const ELL = ['#..', '#..', '#..', '#..', '#..', '###'];
const SEVEN = ['###', '..#', '..#', '..#', '..#', '..#'];
const GAMMA = ['###', '#..', '#..', '#..', '#..', '#..'];
const JAY = ['..#', '..#', '..#', '..#', '..#', '###'];
const BAR = ['#', '#', '#', '#', '#', '#'];

function inventoryOf(leads, follows) {
  const doc = { ink_x: 1, configs: ['default'], runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [] };
  const add = (facing) => ([name, rows, { y = 0, mark = false, stance = null } = {}]) => {
    let rune = doc.runes.findIndex((one) => one.name === name);
    if (rune < 0) rune = doc.runes.push({ name, label: name, letters: [], ...(mark && { glyph: true }) }) - 1;
    const glyph = doc.glyphs.push({ name, rune, rows, y, adv: rows[0].length + (mark ? 2 : 1) }) - 1;
    return { side: doc.sides.push({ facing, name: stance ? `${name}[${stance}]` : name, rune, stance }) - 1, glyph };
  };
  const right = leads.map(add('leading'));
  const left = follows.map(add('following'));
  for (const one of right) for (const two of left) doc.pairs.push({ lead: one.side, follow: two.side, member: [one.glyph, two.glyph], reach: ['word'], configs: [0] });
  return indexInventory(doc);
}

// The values by pair key, as `GET /kern` gives them, with the other parts of its answer a test needs. `blanket` lists the pairs that only the record for every letter after a mark sets.
function valuesOf(by, { decided, kept, apart = [], blanket = [], holds } = {}) {
  const values = Object.entries(by).map(([key, value]) => ({ lead: key.split('|')[0], follow: key.split('|')[1], by: value, deciders: [{ file: 'x.yaml', path: blanket.includes(key) ? 'kern_groups.untightened.kern[0]' : 'kern[0]' }] }));
  const payload = { format: 'ams-kern-values/1', live: { values, error: null }, apart: { pairs: apart }, ...(holds && { holds }), ...(decided && { decided: { facing: {}, letters: {}, ...decided } }), ...(kept && { feed: { kept, stale: [], error: null } }) };
  return indexValues(payload);
}

function contextOf(model, by, parts) {
  const values = valuesOf(by, parts);
  return alikeContext(model, values, (id) => values.live.get(model.pairKeys[id])?.by ?? 0);
}

const at = (model, key) => model.pairByKey.get(key);
const precedent = (model, context, own, other) => precedentsOf(model, at(model, own), context).find((one) => one.id === at(model, other));

const twins = inventoryOf([['qsOne', ELL], ['qsTwo', ELL], ['qsSix', ELL]], [['qsSeven', SEVEN], ['qsBar', BAR]]);

test('a pair of the same shape is a precedent at no distance and full weight, and its value is suggested', () => {
  const context = contextOf(twins, { 'qsTwo|qsSeven': -2, 'qsSix|qsSeven': -2 });
  assert.deepEqual(precedent(twins, context, 'qsOne|qsSeven', 'qsTwo|qsSeven'), { id: at(twins, 'qsTwo|qsSeven'), relation: 'same', distance: 0, weight: 1, gives: -2 });
  const found = suggest(twins, at(twins, 'qsOne|qsSeven'), context);
  assert.deepEqual([found.value, found.votes, found.against, found.relation], [-2, 2, 0, 'same']);
  assert.ok(Math.abs(found.confidence - 2 / 2.1) < 1e-9);
});

test('a pair a clear pixel apart has no room, takes no suggestion between letters and is no precedent', () => {
  const context = contextOf(twins, {});
  assert.equal(alikeIndex(twins).closest[at(twins, 'qsOne|qsBar')], 1);
  assert.equal(hasRoom(twins, at(twins, 'qsOne|qsBar')), false);
  assert.equal(hasRoom(twins, at(twins, 'qsOne|qsSeven')), true);
  assert.equal(suggest(twins, at(twins, 'qsOne|qsBar'), context), null);
  assert.equal(precedent(twins, context, 'qsOne|qsSeven', 'qsOne|qsBar'), undefined);
});

test('a 0 nobody set counts a tenth, a 0 set by hand or kept counts in full, and a pair marked apart counts nothing', () => {
  const weight = (by, parts) => precedent(twins, contextOf(twins, by, parts), 'qsOne|qsSeven', 'qsTwo|qsSeven')?.weight;
  assert.equal(weight({}), UNSET_WEIGHT);
  assert.equal(weight({}, { decided: { facing: { 'qsTwo|qsSeven': 0 } } }), 1);
  assert.equal(weight({}, { decided: { letters: { 'qsTwo|qsSeven': 0 } } }), 1);
  assert.equal(weight({}, { kept: [{ lead: 'qsTwo', follow: 'qsSeven', by: 0, suggested: -1 }] }), 1);
  assert.equal(weight({}, { kept: [{ lead: 'qsTwo', follow: 'qsSeven', by: -1, suggested: -2 }] }), UNSET_WEIGHT, 'an answer about another value says nothing of this one');
  assert.equal(weight({ 'qsTwo|qsSeven': -2 }), 1);
  assert.equal(weight({ 'qsTwo|qsSeven': -2 }, { apart: ['qsTwo|qsSeven'] }), undefined);
});

test('a pair set by hand counts as decided at the value it has, though `decided` lists another', () => {
  const values = valuesOf({}, { decided: { facing: { 'qsTwo|qsSeven': -3 } } });
  const context = alikeContext(twins, values, () => 0);
  assert.equal(handSetValue(twins, values, at(twins, 'qsTwo|qsSeven')), -3);
  assert.equal(context.decided(at(twins, 'qsTwo|qsSeven')), true);
  assert.equal(precedent(twins, context, 'qsOne|qsSeven', 'qsTwo|qsSeven').gives, 0);
});

test('a pair a record only holds where it is is no evidence and no choice, until the author keeps its value or moves it', () => {
  const by = { 'qsTwo|qsSeven': -2 };
  const holds = ['qsTwo|qsSeven'];
  const held = at(twins, 'qsTwo|qsSeven');
  const context = contextOf(twins, by, { holds, decided: { letters: { 'qsTwo|qsSeven': -1 } } });
  assert.deepEqual([context.decided(held), context.trust[held]], [false, 0]);
  assert.equal(precedent(twins, context, 'qsOne|qsSeven', 'qsTwo|qsSeven'), undefined);
  assert.equal(handSetValue(twins, valuesOf(by, { holds, decided: { letters: { 'qsTwo|qsSeven': -2 } } }), held), undefined);
  assert.equal(contextOf(twins, by, { holds, kept: [{ lead: 'qsTwo', follow: 'qsSeven', by: -2, suggested: -1 }] }).trust[held], 1);
  assert.equal(alikeContext(twins, valuesOf(by, { holds }), () => -1).trust[held], 1);
  assert.equal(contextOf(twins, by).trust[held], 1, 'a server that does not report holds');
});

test('a value the view shows before the server has it is one the author chose', () => {
  const context = alikeContext(twins, valuesOf({ 'qsTwo|qsSeven': -1 }), () => 0);
  assert.equal(context.decided(at(twins, 'qsTwo|qsSeven')), true, 'put back to 0 a moment ago');
  assert.equal(context.decided(at(twins, 'qsSix|qsSeven')), false);
});

test('two stances of the same two letters give each other no vote, and a ligature shares the vote of the letter it ends with', () => {
  const model = inventoryOf([['qsOne', ELL, { stance: 'plain' }], ['qsOne', ELL, { stance: 'curled' }], ['qsTwo', ELL], ['qsNine_qsTwo', ELL], ['qsSix', ELL]], [['qsSeven', SEVEN]]);
  assert.deepEqual(meetingOf(model, at(model, 'qsNine_qsTwo|qsSeven')), ['qsTwo', 'qsSeven']);
  const context = contextOf(model, { 'qsOne[curled]|qsSeven': -3, 'qsTwo|qsSeven': -2, 'qsNine_qsTwo|qsSeven': -2, 'qsSix|qsSeven': -1 });
  const other = precedent(model, context, 'qsOne[plain]|qsSeven', 'qsOne[curled]|qsSeven');
  assert.deepEqual([other.ownLetters, other.weight], [true, 0]);
  const found = suggest(model, at(model, 'qsOne[plain]|qsSeven'), context);
  assert.deepEqual([found.votes, found.against], [1, 1], '·Two is one vote however many ways it comes, ·Six is another, and ·One’s other stance is none');
  assert.ok(Math.abs(found.confidence - 1 / 2.1) < 1e-9);
});

test('an upside-down pair is weaker evidence, and weaker still outside the Short zone', () => {
  const short = inventoryOf([['qsOne', ELL], ['qsTwo', GAMMA]], [['qsSeven', SEVEN], ['qsJay', JAY]]);
  const inShort = precedent(short, contextOf(short, { 'qsTwo|qsJay': -2 }), 'qsOne|qsSeven', 'qsTwo|qsJay');
  assert.deepEqual([inShort.relation, inShort.distance, inShort.weight], ['flip', 0, QUIKSCRIPT.flipInside]);
  const tall = inventoryOf([['qsOne', ELL, { y: 3 }], ['qsTwo', GAMMA, { y: -3 }]], [['qsSeven', SEVEN, { y: 3 }], ['qsJay', JAY, { y: -3 }]]);
  const outside = precedent(tall, contextOf(tall, { 'qsTwo|qsJay': -2 }), 'qsOne|qsSeven', 'qsTwo|qsJay');
  assert.deepEqual([outside.relation, outside.distance, outside.weight], ['flip', 0, QUIKSCRIPT.flipOutside]);
});

test('a letter of no known alphabet takes no suggestion and is no precedent for Quikscript', () => {
  const model = inventoryOf([['qsOne', ELL], ['L', ELL]], [['qsSeven', SEVEN], ['seven', SEVEN]]);
  const context = contextOf(model, { 'L|seven': -2, 'L|qsSeven': -2, 'qsOne|seven': -2 });
  assert.equal(suggest(model, at(model, 'L|seven'), context), null);
  assert.equal(suggest(model, at(model, 'L|qsSeven'), context), null);
  assert.deepEqual(precedentsOf(model, at(model, 'qsOne|qsSeven'), context), []);
});

// ·One's foot reaches under a high mark, two rows above a Short letter's top, so there is room to move the mark a pixel closer.
const HIGH = ['#', '#'];
const high = (name) => [name, HIGH, { y: 7, mark: true }];
const beforeMarks = inventoryOf([['qsOne', ELL], ['qsTwo', ELL]], ['quoteright', 'quoteleft', 'asterisk'].map(high));

test('beside a mark the clearance rule speaks alone until the author has chosen a value, and an unset 0 there is no evidence', () => {
  const context = contextOf(beforeMarks, {});
  assert.deepEqual(suggest(beforeMarks, at(beforeMarks, 'qsOne|quoteright'), context), { value: -1, confidence: null, share: 1, basis: BY_RULE, outweighed: false, votes: 0, against: 0, relation: null, chosen: true, rule: -1 });
  assert.deepEqual(precedentsOf(beforeMarks, at(beforeMarks, 'qsOne|quoteright'), context), []);
});

test('a chosen value beside a mark votes for the rule’s value moved by its own departure from it, in full within its family of marks and by half outside it', () => {
  const by = { 'qsTwo|quoteright': -2, 'qsTwo|quoteleft': -2, 'qsTwo|asterisk': 0 };
  const context = contextOf(beforeMarks, by);
  const weights = Object.keys(by).map((key) => precedent(beforeMarks, context, 'qsOne|quoteright', key)).map((one) => [one.weight, one.gives]);
  assert.deepEqual(weights, [[1, -2], [1, -2], [0.5, 0]]);
  const found = suggest(beforeMarks, at(beforeMarks, 'qsOne|quoteright'), context);
  assert.deepEqual([found.value, found.votes, found.against, found.confidence], [-2, 1, 1, 0.5], 'the two quotes beside ·Two are one vote of 1, against the rule’s half and the asterisk’s half');
  assert.equal(found.outweighed, false);
});

test('beside a mark one precedent that agrees with the rule is two thirds of a confidence at most, two are four fifths, and values nobody chose are none', () => {
  const model = inventoryOf([['qsOne', ELL], ['qsTwo', ELL], ['qsSix', ELL]], [high('quoteright')]);
  const found = (by) => suggest(model, at(model, 'qsOne|quoteright'), contextOf(model, by));
  const one = found({ 'qsTwo|quoteright': -1 });
  assert.deepEqual([one.value, one.basis, one.votes, one.share], [-1, BY_PRECEDENTS, 1, 1]);
  assert.ok(Math.abs(one.confidence - 2 / 3) < 1e-9);
  assert.ok(Math.abs(found({ 'qsTwo|quoteright': -1, 'qsSix|quoteright': -1 }).confidence - 4 / 5) < 1e-9);
  const after = inventoryOf([high('quoteleft')], [['qsJay', JAY], ['qsJug', JAY]]);
  const unset = contextOf(after, { 'quoteleft|qsJug': -2 }, { blanket: ['quoteleft|qsJug'] });
  assert.deepEqual([suggest(after, at(after, 'quoteleft|qsJay'), unset).basis, suggest(after, at(after, 'quoteleft|qsJay'), unset).confidence], [BY_RULE, null]);
});

test('a suggestion that only the rule’s vote decides, the chosen precedents giving another value as much weight, is outweighed', () => {
  const outweighed = (by) => {
    const { value, outweighed: is } = suggest(beforeMarks, at(beforeMarks, 'qsOne|asterisk'), contextOf(beforeMarks, by));
    return [value, is];
  };
  assert.deepEqual(outweighed({ 'qsTwo|asterisk': -1, 'qsTwo|quoteright': -2 }), [-1, false]);
  assert.deepEqual(outweighed({ 'qsTwo|quoteright': 0, 'qsTwo|quoteleft': -1 }), [-1, true], 'half for 0 and half for −1, before the rule’s own vote');
  assert.deepEqual(outweighed({}), [-1, false]);
});

test('after a dash or a curly quote the blanket pixel is a tenth of a decision and never one, and after any other mark it is nothing', () => {
  const model = inventoryOf(['quoteleft', 'asterisk'].map(high), [['qsJay', JAY]]);
  const by = { 'quoteleft|qsJay': -1, 'asterisk|qsJay': -1 };
  const context = contextOf(model, by, { blanket: Object.keys(by) });
  assert.equal(context.trust[at(model, 'quoteleft|qsJay')], UNSET_WEIGHT);
  assert.equal(context.trust[at(model, 'asterisk|qsJay')], 0);
  for (const id of model.pairKeys.keys()) assert.equal(context.decided(id), false);
  assert.equal(contextOf(model, by).decided(at(model, 'asterisk|qsJay')), true, 'a record of the pair’s own is a choice');
});

test('a letter before a mark and the same edges after one are precedents seen in a mirror', () => {
  const model = inventoryOf([['qsOne', ELL], high('asterisk')], [high('asterisk'), ['qsJay', JAY]]);
  const found = precedent(model, contextOf(model, { 'asterisk|qsJay': -3 }), 'qsOne|asterisk', 'asterisk|qsJay');
  assert.deepEqual([found.relation, found.weight, found.gives], ['mirror', 0.5, -2], 'the rule gives −2 after the mark, whose side is not trimmed, and −1 before it, and the author went a pixel closer');
});

test('a mark set apart from the rest of its family takes no vote from them and gives them none, while those at one value still agree', () => {
  const model = inventoryOf(['quoteleft', 'quotedblleft', 'quoteright', 'quotedblright'].map(high), [['qsJay', JAY], ['qsJug', JAY]]);
  const by = { 'quoteleft|qsJay': -3, 'quotedblleft|qsJay': -3, 'quoteright|qsJay': -2, 'quotedblright|qsJay': -2 };
  const context = contextOf(model, by);
  const evidence = (key) => precedentsOf(model, at(model, key), context).map((one) => model.pairKeys[one.id]).filter((other) => other.endsWith('qsJay'));
  assert.deepEqual(evidence('quoteleft|qsJay'), ['quotedblleft|qsJay']);
  assert.deepEqual(evidence('quoteright|qsJay'), ['quotedblright|qsJay']);
  for (const [key, value] of Object.entries(by)) assert.equal(suggest(model, at(model, key), context).value, value, key);
  assert.equal(evidence('quoteleft|qsJug').length, 4, 'another letter hears all four');
  const left = contextOf(model, { ...by, 'quoteright|qsJay': -1, 'quotedblright|qsJay': -1 }, { blanket: ['quoteright|qsJay'] });
  assert.deepEqual(precedentsOf(model, at(model, 'quoteright|qsJay'), left).filter((one) => model.pairKeys[one.id].endsWith('qsJay')), [], 'a mark left out of an answer is neither called back by the rest nor held where it is by one kept there');
});

test('the groups of marks are the ones the server reports', () => {
  assert.deepEqual([...markGroups(indexValues({ format: 'ams-kern-values/1', groups: { singles: { members: ['quoteleft', 'quoteright'], text: '' } } }))], [['singles', ['quoteleft', 'quoteright']]]);
  assert.deepEqual([...markGroups(null)], []);
});

test('the values tried for a pair are those set on it or on its two letters and replaced, less the one it has', () => {
  const values = indexValues({ format: 'ams-kern-values/1', tried: { facing: { 'qsTwo|qsSeven': [-1, -3] }, letters: { 'qsTwo|qsSeven': [-3, -2] } } });
  assert.deepEqual(triedValues(twins, values, at(twins, 'qsTwo|qsSeven'), -2), [-1, -3]);
  assert.deepEqual(triedValues(twins, values, at(twins, 'qsOne|qsSeven'), 0), []);
  assert.deepEqual(triedValues(twins, valuesOf({}), at(twins, 'qsTwo|qsSeven'), 0), [], 'a server that does not report them');
});

test('the geometry is worked out once for a model', () => {
  assert.equal(alikeIndex(twins), alikeIndex(twins));
});
