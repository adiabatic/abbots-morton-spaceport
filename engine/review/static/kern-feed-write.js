// What an answer of the kerning feed writes: the records that bring the facing pairs left on to a value and leave every other pair's value as it is. Pure functions over the inventory and the values of `GET kern`; kern-writes.js posts what `planWrites` returns as the `sets` of one `POST kern/answer`, which the server takes whole or not at all.
//
// The plan follows the kern stage's precedence (**Tiers.** and **Precedence.** in engine/kernel-blood/kern_records.blood). A pair's first tier is its leading rune's own block. A ligature's second is its last letter's block, for a record that names neither an entry nor a bitmap, and a mark's others are the groups that hold it, the one with the fewest marks first. A pair takes the first tier with a record that fits it, and there the record with the most keys. So a record can reach pairs its author does not see beside it, and `planWrites` works out each record's reach over every pair of the inventory before it chooses: a group's record where the group's marks are all left on and none of the pairs it reaches would move, each mark's own record otherwise, and a record that holds a pair at its value where a letter's record would move it, a ligature that ends in the letter, say.

import { blockOf, facingScope, liveValue, pairLabel, runePairAt } from './kern.js';

export const SCOPE_GROUP = 'group';
// The most groups whose every combination a plan weighs.
const GROUPS_WEIGHED = 6;

const sideKeys = new Map();

// A side's or a scope's name as its keys: `qsWhy[full exit=none]` names the rune, the stance and the far-side state.
export function keysOf(name) {
  if (sideKeys.has(name)) return sideKeys.get(name);
  const [, rune, inside = ''] = /^([^[]*)(?:\[(.*)\])?$/u.exec(name);
  const keys = { rune, stance: null, state: null, bitmap: null };
  for (const token of inside.split(' ').filter(Boolean)) {
    const [key, value] = token.split('=');
    if (value === undefined) keys.stance = key;
    else keys[key === 'bitmap' ? 'bitmap' : 'state'] = value;
  }
  sideKeys.set(name, keys);
  return keys;
}

const NARROWING = ['stance', 'state', 'bitmap'];

// Whether a record with `keys` fits every cell of the side `side`: a key the record names must be the side's.
function fits(keys, side) {
  return keys.rune === side.rune && NARROWING.every((key) => keys[key] === null || keys[key] === side[key]);
}

// Whether every cell `narrow` fits, `broad` fits, by their keys alone.
function inside(narrow, broad) {
  return NARROWING.every((key) => broad[key] === null || broad[key] === narrow[key]);
}

export function groupScope(name, follow) {
  return { scope: SCOPE_GROUP, key: `${SCOPE_GROUP}:${name}|${follow}`, rune: name, followRune: keysOf(follow).rune, lead: name, follow };
}

// One write as a set of a `POST kern/answer`: `hold` marks a record that only keeps a pair where it is, so that the server does not take it for a value the author chose.
export function setOf({ scope, by, holds }) {
  return { scope: scope.scope, lead: scope.lead, follow: scope.follow, by, ...(holds && { hold: true }) };
}

// The values as a plan's writes would leave them: for each pair the record that decides it, `{tier, own, right, by, sure}`, `own` and `right` null for a hand-written record that names several letters, which any exact one is narrower than. `sure` is false where only the kernel knows whether a record fits: one that names a stance of a ligature's last letter.
class Outcome {
  constructor(model, values, held = new Map()) {
    this.model = model;
    this.values = values;
    this.held = held;
  }

  copy() {
    return new Outcome(this.model, this.values, new Map(this.held));
  }

  names(id) {
    const { doc } = this.model;
    const pair = doc.pairs[id];
    return [doc.sides[pair.lead].name, doc.sides[pair.follow].name];
  }

  leadOf(id) {
    const { doc } = this.model;
    return doc.runes[doc.sides[doc.pairs[id].lead].rune];
  }

  // The tier a record's owner has for a pair: 0 the leading rune's own block, 1 a ligature's last letter's, and for a mark 1 and on the groups that hold it. -1 when the pair takes nothing from that owner.
  tierOf(id, owner, isGroup) {
    const lead = this.leadOf(id);
    if (!isGroup) {
      if (lead.name === owner) return 0;
      return !lead.glyph && lead.name.includes('_') && lead.name.split('_').at(-1) === owner ? 1 : -1;
    }
    const groups = Object.entries(this.values?.payload?.groups ?? {}).filter(([, group]) => group.members.includes(lead.name));
    const at = groups.sort((one, two) => one[1].members.length - two[1].members.length).findIndex(([name]) => name === owner);
    return at < 0 ? -1 : at + 1;
  }

  decider(id) {
    if (this.held.has(id)) return this.held.get(id);
    const by = liveValue(this.model, this.values, id);
    const [first] = this.values?.live?.get(this.model.pairKeys[id])?.deciders ?? [];
    let decider = { tier: Infinity, own: null, right: null, by, sure: true };
    if (first) {
      const group = /^kern_groups\.(.+)\.kern\[/u.exec(first.path)?.[1];
      const owner = group ?? (first.inherited ? this.leadOf(id).name.split('_').at(-1) : this.leadOf(id).name);
      const block = group ? this.values.payload.groups?.[group] : blockOf(this.values, owner);
      const sides = block?.records.find((record) => record.path === first.path)?.sides;
      decider = { tier: this.tierOf(id, owner, Boolean(group)), own: sides ? keysOf(sides[0]) : null, right: sides ? keysOf(sides[1]) : null, by, sure: true };
    }
    this.held.set(id, decider);
    return decider;
  }

  value(id) {
    return this.decider(id).by;
  }

  // Every pair a scope's record can fit, by its owner's marks or by its letter and the ligatures that end in it.
  candidates(scope) {
    const { model, values } = this;
    const isGroup = scope.scope === SCOPE_GROUP;
    const follow = model.runeIndex.get(scope.followRune);
    const leads = isGroup ? values.payload.groups[scope.lead].members : model.doc.runes.filter((rune) => rune.name === scope.rune || (!rune.glyph && rune.name.endsWith(`_${scope.rune}`))).map((rune) => rune.name);
    return leads.flatMap((name) => runePairAt(model, model.runeIndex.get(name), follow)?.pairs ?? []);
  }

  // Take a write, and return the pairs it decides.
  write({ scope, by }) {
    const isGroup = scope.scope === SCOPE_GROUP;
    const own = keysOf(scope.lead);
    const right = keysOf(scope.follow);
    const decided = [];
    for (const id of this.candidates(scope)) {
      const [lead, follow] = this.names(id).map(keysOf);
      if (!fits(right, follow)) continue;
      const tier = this.tierOf(id, scope.rune, isGroup);
      if (tier < 0) continue;
      let sure = true;
      if (!isGroup && tier === 0 && !fits(own, lead)) continue;
      if (!isGroup && tier === 1) {
        if (own.state !== null || own.bitmap !== null) continue;
        sure = own.stance === null;
      }
      const now = this.decider(id);
      if (tier > now.tier) continue;
      if (tier === now.tier && now.right !== null && !(inside(right, now.right) && (isGroup || inside(own, now.own)))) continue;
      this.held.set(id, { tier, own, right, by, sure });
      decided.push(id);
    }
    return decided;
  }
}

function isMarkLed(model, id) {
  const { doc } = model;
  return Boolean(doc.runes[doc.sides[doc.pairs[id].lead].rune].glyph);
}

// The writes that bring the marks of `ids`, all before one following side, to `by`: the fewest records, those of groups whose every mark they decide before others. A group's record is among them only when it moves none but `ids`.
function markWrites(model, outcome, ids, by, on) {
  const { doc } = model;
  const { groups = {} } = outcome.values?.payload ?? {};
  const follow = doc.sides[doc.pairs[ids[0]].follow].name;
  const marks = new Set(ids.map((id) => outcome.leadOf(id).name));
  const usable = Object.entries(groups)
    .filter(([, group]) => group.refusal === null && group.members.filter((member) => marks.has(member)).length > 1)
    .map(([name, group]) => ({ name, size: group.members.length, write: { scope: groupScope(name, follow), by } }))
    .filter(({ write }) => {
      const trial = outcome.copy();
      return trial.write(write).every((id) => on.has(id) || trial.value(id) === outcome.value(id));
    })
    .sort((one, two) => two.size - one.size)
    .slice(0, GROUPS_WEIGHED);
  let best = null;
  for (let mask = 0; mask < 1 << usable.length; mask += 1) {
    const chosen = usable.filter((_group, at) => mask & (1 << at));
    const trial = outcome.copy();
    const writes = [];
    let whole = 0;
    let idle = false;
    for (const { size, write } of chosen) {
      const decided = trial.write(write).filter((id) => on.has(id));
      if (decided.length < 2) idle = true;
      if (decided.length === size) whole += 1;
      writes.push(write);
    }
    if (idle) continue;
    for (const id of ids) {
      if (trial.value(id) === by) continue;
      const write = { scope: facingScope(model, id), by };
      trial.write(write);
      writes.push(write);
    }
    if (best === null || writes.length < best.writes.length || (writes.length === best.writes.length && whole > best.whole)) best = { writes, whole, trial };
  }
  return best;
}

// The writes that bring the facing pairs `ids` to `by` and move no other pair, in the order they build on each other: `writes`, each `{scope, by, holds}`, `holds` being whether it only keeps a pair where it is; or `refusal`, why there are none.
export function planWrites(model, values, ids, by) {
  const on = new Set(ids);
  const start = new Outcome(model, values);
  let outcome = start.copy();
  const writes = [];
  const byFollow = new Map();
  const letters = [];
  for (const id of ids) {
    if (!isMarkLed(model, id)) {
      letters.push(id);
      continue;
    }
    const { follow } = model.doc.pairs[id];
    if (!byFollow.has(follow)) byFollow.set(follow, []);
    byFollow.get(follow).push(id);
  }
  if (byFollow.size > 0 && !values?.payload?.groups) return { writes: [], refusal: 'The review server is running older code that cannot write a group of marks. Restart it, then answer again.' };
  for (const facing of byFollow.values()) {
    const best = markWrites(model, outcome, facing, by, on);
    writes.push(...best.writes);
    outcome = best.trial;
  }
  // A letter's record reaches the ligatures that end in it, so the letters go first and a ligature they bring along needs none of its own.
  const parts = (id) => outcome.leadOf(id).name.split('_').length;
  for (const id of letters.sort((one, two) => parts(one) - parts(two))) {
    if (outcome.value(id) === by && outcome.decider(id).sure) continue;
    const write = { scope: facingScope(model, id), by };
    outcome.write(write);
    writes.push(write);
  }
  const moved = [...outcome.held.keys()].filter((id) => !on.has(id) && outcome.value(id) !== start.value(id));
  for (const id of moved.sort((one, two) => parts(one) - parts(two))) {
    const write = { scope: facingScope(model, id), by: start.value(id), holds: true };
    outcome.write(write);
    writes.push(write);
  }
  const astray = [...outcome.held.keys()].find((id) => outcome.value(id) !== (on.has(id) ? by : start.value(id)));
  if (astray !== undefined) {
    return {
      writes: [],
      refusal: on.has(astray) ? `No record can bring ${pairLabel(model, astray)} to that value by itself, so nothing was changed. Kern it in the grid.` : `That would also move ${pairLabel(model, astray)}, so nothing was changed. Kern the pair in the grid.`,
    };
  }
  return { writes: writes.map((write) => ({ holds: false, ...write })), refusal: null };
}
