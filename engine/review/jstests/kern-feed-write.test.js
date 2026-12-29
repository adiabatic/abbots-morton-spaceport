import test from 'node:test';
import assert from 'node:assert/strict';
import { indexInventory, indexValues } from '../static/kern.js';
import { SCOPE_GROUP, groupScope, keysOf, planWrites, setOf } from '../static/kern-feed-write.js';

// A small inventory whose shapes do not matter: every leading side before every following one, a mark or a letter each, two of the letters split into sides and one a ligature that ends in ·Zoo.
const QUOTES = ['quoteleft', 'quoteright', 'quotedblleft', 'quotedblright'];
const DASHES = ['hyphen', 'endash', 'emdash'];
const MARKS = [...QUOTES, ...DASHES, 'comma'];
const LEADS = ['qsZoo[full]', 'qsZoo[half]', 'qsThey_qsZoo', 'qsGay[sole entry=baseline]', 'qsGay[sole entry=none]', 'qsEat', ...MARKS];
const FOLLOWS = ['qsEat', 'qsPea', 'qsWhy[full exit=none]', 'qsWhy[full exit=x-height]', 'quoteleft', 'comma'];
const GROUPS = {
  'every-mark': MARKS,
  dashes: DASHES,
  'curly-quotes': QUOTES,
  'opening-quotes': ['quoteleft', 'quotedblleft'],
  'closing-quotes': ['quoteright', 'quotedblright'],
};

const model = (() => {
  const doc = { ink_x: 0, configs: ['default'], runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [] };
  const add = (facing) => (name) => {
    const { rune: runeName, stance } = keysOf(name);
    let rune = doc.runes.findIndex((one) => one.name === runeName);
    if (rune < 0) rune = doc.runes.push({ name: runeName, label: `·${runeName.replaceAll('_qs', '+').replace('qs', '')}`, letters: [], ...(MARKS.includes(runeName) && { glyph: true }) }) - 1;
    const glyph = doc.glyphs.push({ name, rune, rows: ['#'], y: 0, adv: 2 }) - 1;
    return { side: doc.sides.push({ facing, name, rune, stance }) - 1, glyph, rune };
  };
  const [leads, follows] = [LEADS.map(add('leading')), FOLLOWS.map(add('following'))];
  const rows = new Map();
  for (const one of leads) {
    for (const two of follows) {
      if (doc.runes[one.rune].glyph && doc.runes[two.rune].glyph) continue;
      const id = doc.pairs.push({ lead: one.side, follow: two.side, member: [one.glyph, two.glyph], reach: ['word'], configs: [0], witness: null }) - 1;
      const key = `${one.rune}|${two.rune}`;
      if (!rows.has(key)) rows.set(key, { lead: one.rune, follow: two.rune, pairs: [], joined: [], manual: [] });
      rows.get(key).pairs.push(id);
    }
  }
  doc.rune_pairs = [...rows.values()];
  return indexInventory(doc);
})();

const idOf = (key) => {
  const id = model.pairByKey.get(key);
  assert.notEqual(id, undefined, key);
  return id;
};
const idsOf = (...keys) => keys.map(idOf);
const before = (marks, follow) => marks.map((mark) => idOf(`${mark}|${follow}`));

// What the kernel makes of a set of records, worked out here from its rules and not from the plan's: `{owner, lead, follow, by}`, `owner` a rune or a group, `lead` its side or the group's name, and `follow` a following side, or `*` for every rune. The value and the record of each pair, or null for one where two records conflict.
function resolve(records) {
  const has = (scope, side) => scope.rune === side.rune && ['stance', 'state', 'bitmap'].every((key) => scope[key] === null || scope[key] === side[key]);
  const inside = (one, two) => ['stance', 'state', 'bitmap'].every((key) => two[key] === null || two[key] === one[key]);
  const isRune = (side) => side.rune.startsWith('qs');
  return model.pairKeys.map((key) => {
    const [lead, follow] = key.split('|').map(keysOf);
    const fitsFollow = (record) => (record.follow === '*' ? isRune(follow) : has(keysOf(record.follow), follow));
    const tiers = [records.filter((record) => record.owner === lead.rune && has(keysOf(record.lead), lead) && fitsFollow(record))];
    if (lead.rune.includes('_')) {
      tiers.push(records.filter((record) => record.owner === lead.rune.split('_').at(-1) && keysOf(record.lead).stance === null && keysOf(record.lead).state === null && fitsFollow(record)));
    }
    const groups = Object.entries(GROUPS).filter(([, members]) => members.includes(lead.rune)).sort((one, two) => one[1].length - two[1].length);
    for (const [name] of groups) tiers.push(records.filter((record) => record.owner === name && fitsFollow(record)));
    const tier = tiers.find((one) => one.length > 0);
    if (!tier) return { by: 0, record: null };
    const narrower = (one, two) => two.follow === '*' || (one.follow !== '*' && inside(keysOf(one.follow), keysOf(two.follow)));
    const own = (one, two) => one.owner in GROUPS || inside(keysOf(one.lead), keysOf(two.lead));
    const winner = tier.find((one) => tier.every((two) => one === two || (narrower(one, two) && own(one, two))));
    if (!winner) return null;
    return { by: winner.by, record: winner, inherited: winner.owner !== lead.rune && !(winner.owner in GROUPS) };
  });
}

function valuesOf(records) {
  const runes = {};
  const groups = Object.fromEntries(Object.entries(GROUPS).map(([name, members]) => [name, { sha256: `sha-${name}`, refusal: null, members, records: [] }]));
  const path = new Map();
  for (const name of [...new Set(LEADS.map((side) => keysOf(side).rune))]) runes[name] = { sha256: `sha-${name}`, records: [] };
  for (const record of records) {
    const isGroup = record.owner in GROUPS;
    const held = (isGroup ? groups : runes)[record.owner].records;
    path.set(record, `${isGroup ? `kern_groups.${record.owner}.` : ''}kern[${held.length}]`);
    held.push({ path: path.get(record), by: record.by, sides: record.follow === '*' ? null : [record.lead, record.follow] });
  }
  const values = resolve(records).flatMap((one, id) => {
    if (!one?.record) return [];
    const [lead, follow] = model.pairKeys[id].split('|');
    return [{ lead, follow, by: one.by, deciders: [{ file: 'x.yaml', path: path.get(one.record), inherited: one.inherited }] }];
  });
  return indexValues({ format: 'ams-kern-values/1', live: { values, error: null }, runes, groups });
}

const record = (owner, lead, follow, by) => ({ owner, lead, follow, by });
const group = (name, follow, by) => record(name, name, follow, by);
const letter = (lead, follow, by) => record(keysOf(lead).rune, lead, follow, by);
// A group's one record for every letter (`{right: {class: runes}}`), under every narrower one.
const EVERY_LETTER = group('every-mark', '*', -1);

function written(records, writes) {
  const held = [...records];
  for (const { scope, by } of writes) {
    const at = held.findIndex((one) => one.owner === scope.rune && one.lead === scope.lead && one.follow === scope.follow);
    if (at >= 0) held.splice(at, 1);
    held.push(record(scope.rune, scope.lead, scope.follow, by));
  }
  return held;
}

// Plan an answer, and check with `resolve` that it brings each of its pairs to `by` and moves no other.
function check(records, ids, by, message = '') {
  const values = valuesOf(records);
  const plan = planWrites(model, values, ids, by);
  if (plan.refusal) return plan;
  assert.equal(new Set(plan.writes.map((write) => write.scope.key)).size, plan.writes.length, `${message} two sets name one record`);
  const was = resolve(records);
  for (const [id, one] of resolve(written(records, plan.writes)).entries()) {
    const text = `${message} ${model.pairKeys[id]} after ${plan.writes.map((write) => `${write.scope.key}=${write.by}`).join(', ')}`;
    assert.equal(one?.by, ids.includes(id) ? by : was[id].by, text);
  }
  return plan;
}

const scopes = (plan) => plan.writes.map((write) => `${write.scope.lead}|${write.scope.follow}`);

test('a side’s name gives its keys', () => {
  assert.deepEqual(keysOf('qsWhy[full exit=none]'), { rune: 'qsWhy', stance: 'full', state: 'none', bitmap: null });
  assert.deepEqual(keysOf('qsTea[half exit=x-height bitmap=padded-left-1]'), { rune: 'qsTea', stance: 'half', state: 'x-height', bitmap: 'padded-left-1' });
  assert.deepEqual(keysOf('hyphen'), { rune: 'hyphen', stance: null, state: null, bitmap: null });
});

test('the marks of a whole group take one record of the group', () => {
  const plan = check([], before(QUOTES, 'qsPea'), -1);
  assert.deepEqual(scopes(plan), ['curly-quotes|qsPea']);
  assert.deepEqual(scopes(check([], before(QUOTES.filter((name) => name.endsWith('left')), 'qsPea'), -1)), ['opening-quotes|qsPea']);
  assert.deepEqual(scopes(check([], before(DASHES, 'qsWhy[full exit=none]'), -1)), ['dashes|qsWhy[full exit=none]']);
});

test('a mark turned off keeps its value, and the narrower group or the mark’s own record is written', () => {
  assert.deepEqual(scopes(check([], before(['quoteleft', 'quotedblleft', 'quoteright'], 'qsPea'), -1)), ['opening-quotes|qsPea', 'quoteright|qsPea']);
  assert.deepEqual(scopes(check([], before(['hyphen', 'endash'], 'qsPea'), -1)), ['hyphen|qsPea', 'endash|qsPea']);
  assert.deepEqual(scopes(check([], before(['hyphen'], 'qsPea'), -1)), ['hyphen|qsPea']);
});

test('a group’s record for every letter gives way to a narrower group’s, and to a mark’s own', () => {
  assert.deepEqual(scopes(check([EVERY_LETTER], before(QUOTES, 'qsPea'), -2)), ['curly-quotes|qsPea']);
  assert.deepEqual(scopes(check([EVERY_LETTER], before(['quoteleft', 'quotedblleft', 'quoteright'], 'qsPea'), -2)), ['opening-quotes|qsPea', 'quoteright|qsPea']);
  assert.deepEqual(scopes(check([EVERY_LETTER], before(['hyphen'], 'qsPea'), 0)), ['hyphen|qsPea']);
});

test('where narrower groups decide every mark of a broad one, each of them is written', () => {
  const records = [group('opening-quotes', 'qsEat', -2), group('closing-quotes', 'qsEat', -1)];
  assert.deepEqual(scopes(check(records, before(QUOTES, 'qsEat'), 0)), ['opening-quotes|qsEat', 'closing-quotes|qsEat']);
  const half = [group('opening-quotes', 'qsEat', -2)];
  assert.deepEqual(scopes(check(half, before(QUOTES, 'qsEat'), -1)), ['opening-quotes|qsEat', 'closing-quotes|qsEat'], 'of two records either way, the ones that decide all their marks');
});

test('a member with its own record gets one when it is on, and does not stop the group when it is off', () => {
  const records = [letter('quoteright', 'qsPea', 1)];
  assert.deepEqual(scopes(check(records, before(QUOTES, 'qsPea'), -1)), ['curly-quotes|qsPea', 'quoteright|qsPea']);
  assert.deepEqual(scopes(check(records, before(QUOTES.filter((name) => name !== 'quoteright'), 'qsPea'), -1)), ['curly-quotes|qsPea']);
});

test('a group that refuses edits is passed over', () => {
  const values = valuesOf([]);
  values.payload.groups['curly-quotes'].refusal = 'hand-written';
  assert.deepEqual(scopes(planWrites(model, values, before(QUOTES, 'qsPea'), -1)), ['opening-quotes|qsPea', 'closing-quotes|qsPea']);
});

test('a letter’s record that a ligature would take with it holds the ligature where it is', () => {
  // ·They+Zoo takes a record of ·Zoo that names no stance. The plan writes none like that for a split side, whose stance the kernel maps, so the hold is by the pair’s own record.
  const plan = check([], idsOf('qsZoo[full]|qsPea'), -1);
  assert.deepEqual(plan.writes.map((write) => [write.scope.lead, write.by, write.holds]), [['qsZoo[full]', -1, false], ['qsThey_qsZoo', 0, true]]);
  const own = check([letter('qsThey_qsZoo', 'qsPea', -2)], idsOf('qsZoo[full]|qsPea'), -1);
  assert.deepEqual(scopes(own), ['qsZoo[full]|qsPea'], 'its own record already holds it');
});

test('two sides of a letter before a mark take a record each, and a letter before marks one for each mark', () => {
  assert.deepEqual(scopes(check([], idsOf('qsGay[sole entry=baseline]|comma', 'qsGay[sole entry=none]|comma'), -1)), ['qsGay[sole entry=baseline]|comma', 'qsGay[sole entry=none]|comma']);
  assert.deepEqual(scopes(check([], idsOf('qsEat|quoteleft', 'qsEat|comma'), -1)), ['qsEat|quoteleft', 'qsEat|comma']);
});

test('pairs at the value already need no record', () => {
  assert.deepEqual(planWrites(model, valuesOf([]), before(QUOTES, 'qsPea'), 0).writes, []);
  assert.deepEqual(planWrites(model, valuesOf([group('curly-quotes', 'qsPea', -1)]), before(QUOTES, 'qsPea'), -1).writes, []);
  assert.deepEqual(planWrites(model, valuesOf([EVERY_LETTER]), before(QUOTES, 'qsPea'), -1).writes, []);
});

test('a server that reports no groups is asked for no group’s record', () => {
  const values = valuesOf([]);
  delete values.payload.groups;
  const plan = planWrites(model, values, before(QUOTES, 'qsPea'), -2);
  assert.deepEqual(plan.writes, []);
  assert.match(plan.refusal, /older code/);
  assert.equal(planWrites(model, values, idsOf('qsEat|qsPea'), -2).refusal, null);
});

test('a set gives its scope and value, and says when it only holds', () => {
  assert.deepEqual(setOf({ scope: groupScope('dashes', 'qsWhy[full exit=none]'), by: -2, holds: false }), { scope: SCOPE_GROUP, lead: 'dashes', follow: 'qsWhy[full exit=none]', by: -2 });
  assert.deepEqual(planWrites(model, valuesOf([]), idsOf('qsZoo[full]|qsPea'), -1).writes.map(setOf), [
    { scope: 'facing', lead: 'qsZoo[full]', follow: 'qsPea', by: -1 },
    { scope: 'letters', lead: 'qsThey_qsZoo', follow: 'qsPea', by: 0, hold: true },
  ]);
});

test('over many sets of records and answers, an answer moves its own pairs and no other', () => {
  let seed = 11;
  const random = (count) => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return Math.floor((seed / 2147483648) * count);
  };
  const some = (list) => list.filter(() => random(3) > 0);
  const counts = { planned: 0, refused: 0, groups: 0, holds: 0 };
  for (let round = 0; round < 4000; round += 1) {
    const records = random(4) > 0 ? [EVERY_LETTER] : [];
    for (let left = random(7); left > 0; left -= 1) {
      const follow = random(5) === 0 ? 'qsWhy' : FOLLOWS[random(FOLLOWS.length)];
      const names = Object.keys(GROUPS);
      const lead = random(5) === 0 ? 'qsZoo' : LEADS[random(LEADS.length)];
      const one = random(2) === 0 ? group(names[random(names.length)], follow, random(4) - 3) : letter(lead, follow, random(4) - 3);
      if (!records.some((other) => other.lead === one.lead && other.follow === one.follow)) records.push(one);
    }
    if (resolve(records).includes(null)) continue;
    const follow = FOLLOWS[random(FOLLOWS.length)];
    const family = [QUOTES, DASHES, MARKS, LEADS.filter((name) => name.startsWith('qs'))][random(4)];
    const ids = some(family).map((lead) => model.pairByKey.get(`${lead}|${follow}`)).filter((id) => id !== undefined);
    if (ids.length === 0) continue;
    const plan = check(records, ids, random(4) - 3, `round ${round}:`);
    counts[plan.refusal ? 'refused' : 'planned'] += 1;
    if (plan.writes.some((write) => write.scope.scope === SCOPE_GROUP)) counts.groups += 1;
    if (plan.writes.some((write) => write.holds)) counts.holds += 1;
  }
  assert.equal(counts.refused, 0);
  assert.ok(counts.planned > 1500 && counts.groups > 200 && counts.holds > 50, JSON.stringify(counts));
});
