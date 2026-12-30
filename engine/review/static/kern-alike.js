// Which facing pairs are shaped like this one, and what value do they suggest? A pure model over what kern.js's `indexInventory` and `indexValues` return, for two letters and for a letter or a mark beside a mark.
//
// Both matchers read a pair as its two facing edges: on each row, the blank pixels from each side's ink to the junction at a value of 0. They differ in what they measure and in what a precedent votes for, and each keeps its own constants.
//
// Two letters (`LETTER_MEASURE`): go down the rows and add up how many pixels the two pairs' edges differ, with blank past a side's `cap` counted as that `cap`, a row whose ink faces nothing counted at `loneRow`, and `gapCost` px for each pixel of difference in the closest gap. Up to `limit` px in all the pairs are alike, upside down too, and a precedent votes for its own value. Precedents where the same two letters meet at the break share one vote.
//
// A mark on either side (`MARK_MEASURE`): a clearance rule gives a value, and each precedent votes for that value moved by as much as its own value differs from the rule's. So a precedent compares taste and not raw values, which depend on how much room each pair's shapes leave. All the marks of a family beside one letter share one vote.
//
// The geometry never changes for an inventory, so `alikeIndex` works it out once for a model. A context (`alikeContext`) holds one state of the values and the author's answers; build a new one after every answer.

import { SECTION_LETTERS, SECTION_MARKS, closestOf, decidersOf, isApart, liveValue, sectionOf, sideBlanks } from './kern.js';

// Everything that depends on an alphabet's proportions. `holds`: whether a rune is one of its letters. `flipSum`: a vertical flip sends row y to flipSum - y, so the baseline row and the x-height row change places. `short`: the rows of the Short zone. `flipInside` and `flipOutside`: an upside-down precedent's weight beside a same-way-up one at the same distance, when the close ink of both pairs stays inside the Short zone and when it does not (there the flip trades an ascender for a descender, whose limits differ).
export const QUIKSCRIPT = { name: 'Quikscript', holds: (rune) => rune.name.startsWith('qs'), flipSum: 5, short: [0, 5], flipInside: 0.6, flipOutside: 0.15 };
// The alphabets the matcher knows. A letter of none of them, and a pair of letters of two of them, takes no suggestion and is no precedent, and pairs of one alphabet are never precedents for another's.
export const SCRIPTS = [QUIKSCRIPT];

// `cap`: the blank at which a row counts as one without ink, on the leading side, whose blank holds the pixel a glyph's advance leaves after its ink, and on the following side. `falloff`: a precedent weighs exp(-distance / falloff). `doubt`: added to the total weight before the winning share is taken, so that one distant precedent never looks certain.
export const LETTER_MEASURE = { cap: { lead: 6, follow: 4 }, loneRow: 0.25, gapCost: 3, limit: 9, falloff: 2, doubt: 0.1 };
// `rows`: what a pixel of difference on a row costs, by how many rows it is from the nearest row the facing side inks. `gapCost`: what a pixel of difference between the closest gaps costs, both measured with the two sides' front ink in line. `need[k]`: the blank columns the rule keeps between ink `k` rows apart, rows further apart being free, and `overlap`, how many columns one side's front ink may reach past the other's. `ruleWeight`: the weight of the rule's own vote, that of a precedent at distance 0 in the same family and order being 1. `family`, `order` and `mirror`: the weight of a precedent of the same order and family of marks, of the same order and another family, and of the other order seen in a mirror.
export const MARK_MEASURE = { cap: 5, rows: [1, 1, 0.5, 0.25, 0.25], gapCost: 2, limit: 5, need: [1, 1, 1, 0], overlap: 0, ruleWeight: 0.5, family: 1, order: 0.5, mirror: 0.5 };
// What a suggestion beside a mark rests on: precedents whose value the author chose, or the clearance rule alone, which is an extrapolation for every mark but the dashes and the curly quotes.
export const BY_PRECEDENTS = 'precedents';
export const BY_RULE = 'rule';
// How much a value nobody is known to have chosen counts as evidence, beside 1 for a chosen one.
export const UNSET_WEIGHT = 0.1;

// The marks to kern together, by glyph name. A mark in no list is a family of its own.
export const MARK_FAMILIES = {
  dashes: ['hyphen', 'uni2010', 'uni2011', 'uni2012', 'endash', 'emdash'],
  'curly quotes': ['quoteleft', 'quoteright', 'quotedblleft', 'quotedblright'],
  'straight quotes': ['quotedbl', 'quotesingle'],
  stops: ['comma', 'period', 'ellipsis'],
  colons: ['colon', 'semicolon'],
  'question and exclamation marks': ['question', 'exclam'],
  brackets: ['parenleft', 'parenright', 'bracketleft', 'bracketright'],
  guillemets: ['guillemotleft', 'guillemotright', 'guilsinglleft', 'guilsinglright'],
  slashes: ['slash', 'uni2215'],
  'raised namer dot': ['periodcentered'],
  'lowered namer dot': ['periodcentered.lowered'],
  'angle parentheses': ['qsAngleParenLeft', 'qsAngleParenRight'],
};
// The families the author has kerned letter by letter, as `<mark before the letter>|`: an unset value there counts `UNSET_WEIGHT`, since the letter was at least passed over. Punctuation is unfinished, so an unset value beside any other mark counts nothing, and none anywhere is a decision.
export const PASSED_OVER = new Set(['dashes|', 'curly quotes|']);

const familyByMark = new Map(Object.entries(MARK_FAMILIES).flatMap(([family, names]) => names.map((name) => [name, family])));
const indexes = new WeakMap();

export function markFamily(name) {
  return familyByMark.get(name) ?? name;
}

// The groups of marks the server reports (`GET /kern`'s `groups`), each with its members by glyph name.
export function markGroups(values) {
  return new Map(Object.entries(values?.payload?.groups ?? {}).map(([name, group]) => [name, group.members]));
}

function runesOf(model, pairId) {
  const { doc } = model;
  const pair = doc.pairs[pairId];
  return [doc.runes[doc.sides[pair.lead].rune], doc.runes[doc.sides[pair.follow].rune]];
}

// The names of what meets at the break: a ligature leads with its last letter and follows with its first, and a mark is its family.
export function meetingOf(model, pairId) {
  const [lead, follow] = runesOf(model, pairId);
  return [lead.glyph ? markFamily(lead.name) : lead.name.split('_').at(-1), follow.glyph ? markFamily(follow.name) : follow.name.split('_')[0]];
}

// The alphabet of a pair's letters, '' for two marks, or null when they are of no known alphabet or of two.
function scriptOf(model, pairId) {
  let found = '';
  for (const rune of runesOf(model, pairId)) {
    if (rune.glyph) continue;
    const script = SCRIPTS.find((one) => one.holds(rune));
    if (!script || (found !== '' && found !== script)) return null;
    found = script;
  }
  return found;
}

function numberer() {
  const numbers = new Map();
  return { of: (text) => numbers.get(text) ?? (numbers.set(text, numbers.size), numbers.size - 1), count: () => numbers.size };
}

// The geometry of every facing pair, worked out once for a model. `closest` holds each pair's closest gap at a value of 0 (`closestOf`) and `section` its section of the grid.
export function alikeIndex(model) {
  if (indexes.has(model)) return indexes.get(model);
  const { doc } = model;
  const edges = doc.pairs.map((_pair, id) => ({ lead: sideBlanks(model, id, true), follow: sideBlanks(model, id, false) }));
  const closest = doc.pairs.map((_pair, id) => closestOf(model, id));
  const section = doc.pairs.map((pair) => sectionOf(model, { row: doc.sides[pair.lead].rune, col: doc.sides[pair.follow].rune }));
  const script = doc.pairs.map((_pair, id) => scriptOf(model, id));
  const meetings = doc.pairs.map((_pair, id) => meetingOf(model, id));
  let low = Infinity;
  let high = -Infinity;
  for (const { lead, follow } of edges) {
    for (const edge of [lead, follow]) {
      for (const y of edge.keys()) {
        low = Math.min(low, y);
        high = Math.max(high, y);
      }
    }
  }
  const shared = { model, edges, closest, section, script, meetings, low, span: Math.max(high - low + 1, 0) };
  const index = { closest, section, script, meetings, letters: lettersIndex(shared), marks: marksIndex(shared) };
  indexes.set(model, index);
  return index;
}

// Whether a closest gap and a clearance rule's value (0 between letters, which have none) leave a choice of value: 2 px or more at a value of 0, no ink facing any other, or a rule that sets the pair looser than 0.
function leavesRoom(closest, rule) {
  return closest === null || closest >= 2 || rule > 0;
}

// Whether a pair has a choice of value (`leavesRoom`).
export function hasRoom(model, pairId) {
  const { closest, marks } = alikeIndex(model);
  return leavesRoom(closest[pairId], marks.rule[pairId]);
}

// Two letters.

const NO_LINKS = { ids: new Int32Array(0), distances: new Float64Array(0), weights: new Float64Array(0), flips: new Uint8Array(0) };

function lettersIndex(shared) {
  const { doc } = shared.model;
  const meet = numberer();
  const meets = new Int32Array(doc.pairs.length);
  const links = new Map();
  for (const script of SCRIPTS) {
    const ids = [...doc.pairs.keys()].filter((id) => shared.section[id] === SECTION_LETTERS && shared.script[id] === script && shared.closest[id] >= 2);
    for (const id of ids) meets[id] = meet.of(shared.meetings[id].join('|'));
    letterLinks(shared, script, ids, links);
  }
  return { meets, meetCount: meet.count(), links };
}

// A pair of letters' rows as the letter measure compares them, the leading side's from the lowest row up and then the following side's: `blank`, each row's blank, up to the side's cap; `counts`, what a pixel of difference on it counts, 0 where the side has no ink; both again upside down (`turnedBlank`, `turnedCounts`); and `inside`, whether the ink within a pixel of the closest gap stays in the Short zone. `low` is the lowest row and `span` how many there are.
function letterRows({ lead, follow }, closest, script, low, span) {
  const { cap, loneRow } = LETTER_MEASURE;
  const caps = [cap.lead, cap.follow];
  const blank = Float64Array.from({ length: 2 * span }, (_none, at) => caps[at < span ? 0 : 1]);
  const counts = new Float64Array(2 * span);
  const turnedBlank = Float64Array.from(blank);
  const turnedCounts = new Float64Array(2 * span);
  let inside = true;
  for (const [side, [mine, other]] of [[lead, follow], [follow, lead]].entries()) {
    for (const [y, own] of mine) {
      let gap = Infinity;
      for (const step of [-1, 0, 1]) if (other.has(y + step)) gap = Math.min(gap, own + other.get(y + step));
      const base = side * span - low;
      blank[base + y] = turnedBlank[base + script.flipSum - y] = Math.min(own, caps[side]);
      counts[base + y] = turnedCounts[base + script.flipSum - y] = gap < Infinity ? 1 : loneRow;
      if (gap <= closest + 1 && (y < script.short[0] || y > script.short[1])) inside = false;
    }
  }
  return { blank, counts, turnedBlank, turnedCounts, inside };
}

// Every pair of letters of one alphabet with the ones like it, heaviest first. A pair of the same two runes in other stances is among them with a weight of 0, since it is no second opinion.
function letterLinks(shared, script, ids, links) {
  if (ids.length === 0) return;
  const { gapCost, limit, falloff } = LETTER_MEASURE;
  const { doc } = shared.model;
  const low = Math.min(shared.low, script.flipSum - (shared.low + shared.span - 1));
  const span = script.flipSum - low - low + 1;
  const width = 2 * span;
  const [blank, counts, turnedBlank, turnedCounts] = Array.from({ length: 4 }, () => new Float64Array(ids.length * width));
  const inside = new Uint8Array(ids.length);
  for (const [at, id] of ids.entries()) {
    const rows = letterRows(shared.edges[id], shared.closest[id], script, low, span);
    blank.set(rows.blank, at * width);
    counts.set(rows.counts, at * width);
    turnedBlank.set(rows.turnedBlank, at * width);
    turnedCounts.set(rows.turnedCounts, at * width);
    inside[at] = rows.inside ? 1 : 0;
  }
  const measure = (one, two, otherBlank, otherCounts) => {
    let total = gapCost * Math.abs(shared.closest[ids[one]] - shared.closest[ids[two]]);
    const from = one * width;
    const to = two * width;
    for (let at = 0; at < width && total <= limit; at += 1) {
      const weight = Math.max(counts[from + at], otherCounts[to + at]);
      if (weight > 0) total += weight * Math.abs(blank[from + at] - otherBlank[to + at]);
    }
    return total;
  };
  const found = ids.map(() => []);
  for (let one = 0; one < ids.length; one += 1) {
    for (let two = one + 1; two < ids.length; two += 1) {
      const upright = measure(one, two, blank, counts);
      const over = measure(one, two, turnedBlank, turnedCounts);
      let weight = upright <= limit ? Math.exp(-upright / falloff) : 0;
      let distance = upright;
      let flip = 0;
      if (over <= limit) {
        const flipped = (inside[one] && inside[two] ? script.flipInside : script.flipOutside) * Math.exp(-over / falloff);
        if (flipped > weight) [weight, distance, flip] = [flipped, over, 1];
      }
      if (weight === 0) continue;
      const [first, second] = [doc.pairs[ids[one]], doc.pairs[ids[two]]];
      if (doc.sides[first.lead].rune === doc.sides[second.lead].rune && doc.sides[first.follow].rune === doc.sides[second.follow].rune) weight = 0;
      found[one].push({ id: ids[two], distance, weight, flip });
      found[two].push({ id: ids[one], distance, weight, flip });
    }
  }
  for (const [at, list] of found.entries()) {
    list.sort(heavier);
    links.set(ids[at], { ids: Int32Array.from(list, (one) => one.id), distances: Float64Array.from(list, (one) => one.distance), weights: Float64Array.from(list, (one) => one.weight), flips: Uint8Array.from(list, (one) => one.flip) });
  }
}

// How far each part of two pairs of letters is apart, as `differenceOf` gives it: the sums that `letterLinks`' distance adds up.
function letterDifference(model, pairId, otherId, flip) {
  const { closest, script } = alikeIndex(model);
  const edges = [pairId, otherId].map((id) => ({ lead: sideBlanks(model, id, true), follow: sideBlanks(model, id, false) }));
  const { flipSum } = script[pairId];
  const inked = edges.flatMap(({ lead, follow }) => [...lead.keys(), ...follow.keys()]);
  const low = Math.min(...inked, flipSum - Math.max(...inked));
  const span = flipSum - low - low + 1;
  const [mine, other] = [pairId, otherId].map((id, at) => letterRows(edges[at], closest[id], script[id], low, span));
  const [blank, counts] = flip ? [other.turnedBlank, other.turnedCounts] : [other.blank, other.counts];
  const sides = [0, 0];
  for (let at = 0; at < 2 * span; at += 1) sides[at < span ? 0 : 1] += Math.max(mine.counts[at], counts[at]) * Math.abs(mine.blank[at] - blank[at]);
  return { lead: sides[0], follow: sides[1], gap: Math.abs(closest[pairId] - closest[otherId]) };
}

function letterPrecedents(context, pairId) {
  const { ids, distances, weights, flips } = context.index.letters.links.get(pairId) ?? NO_LINKS;
  const found = [];
  for (const [at, id] of ids.entries()) {
    const weight = weights[at] * context.trust[id];
    if (weight > 0 || weights[at] === 0) found.push({ id, relation: flips[at] ? 'flip' : 'same', distance: distances[at], weight, gives: context.value[id], ...(weights[at] === 0 && { ownLetters: true }) });
  }
  return found.sort(heavier);
}

function letterSuggestion(context, pairId) {
  const { meets, meetCount, links } = context.index.letters;
  const { ids, weights, flips } = links.get(pairId) ?? NO_LINKS;
  const { most, whole } = (context.scratch.letters ??= { most: new Float64Array(meetCount), whole: new Float64Array(meetCount) });
  const touched = [];
  for (let at = 0; at < ids.length; at += 1) {
    const weight = weights[at] * context.trust[ids[at]];
    if (weight === 0) continue;
    const meet = meets[ids[at]];
    if (most[meet] === 0) touched.push(meet);
    most[meet] = Math.max(most[meet], weight);
    whole[meet] += weight;
  }
  if (touched.length === 0) return null;
  const sums = new Map();
  let total = 0;
  for (const meet of touched) total += most[meet];
  for (let at = 0; at < ids.length; at += 1) {
    const weight = weights[at] * context.trust[ids[at]];
    if (weight === 0) continue;
    const meet = meets[ids[at]];
    const value = context.value[ids[at]];
    if (!sums.has(value)) sums.set(value, { value, weight: 0, voters: new Set(), upright: false, chosen: false });
    const sum = sums.get(value);
    sum.weight += (weight * most[meet]) / whole[meet];
    sum.voters.add(meet);
    if (!flips[at]) sum.upright = true;
    if (context.decided(ids[at])) sum.chosen = true;
  }
  for (const meet of touched) most[meet] = whole[meet] = 0;
  let best = null;
  for (const sum of [...sums.values()].sort((one, two) => one.value - two.value)) if (best === null || sum.weight > best.weight + 1e-9) best = sum;
  return { value: best.value, confidence: best.weight / (total + LETTER_MEASURE.doubt), votes: best.voters.size, against: touched.length - best.voters.size, relation: best.upright ? 'same' : 'flip', chosen: best.chosen };
}

// A mark on either side. Pairs that no measure or vote can tell apart (the same section, families, alphabet, edges, rule value and closest gap) form one place, so the distances are worked out between places and not between pairs.

function marksIndex(shared) {
  const { doc } = shared.model;
  const voters = numberer();
  const voter = new Int32Array(doc.pairs.length);
  const rule = new Int32Array(doc.pairs.length);
  const placeOf = new Int32Array(doc.pairs.length).fill(-1);
  const places = [];
  const shapes = [];
  const families = new Map();
  const placeNumbers = numberer();
  const shapeNumbers = numberer();
  for (const id of doc.pairs.keys()) {
    if (shared.section[id] === SECTION_LETTERS || shared.script[id] === null) continue;
    const runes = runesOf(shared.model, id);
    const bucket = runes.map((rune) => (rune.glyph ? markFamily(rune.name) : '')).join('|');
    for (const key of familyKeys(shared.model, id)) families.set(key, [...(families.get(key) ?? []), id]);
    voter[id] = voters.of(`${shared.section[id]} ${runes.map((rune) => (rune.glyph ? markFamily(rune.name) : rune.name)).join('|')}`);
    const shape = shapeOf(shared, id);
    rule[id] = shape.rule;
    const shapeAt = shapeNumbers.of(shape.key);
    if (shapeAt === shapes.length) shapes.push({ ...shape, places: [], near: null });
    const at = placeNumbers.of(`${shared.section[id]} ${bucket} ${shared.script[id].name ?? ''} ${shapeAt} ${shape.rule} ${shared.closest[id]}`);
    if (at === places.length) {
      places.push({ section: shared.section[id], families: bucket, script: shared.script[id], shape: shapeAt, rule: shape.rule, closest: shared.closest[id], members: [], links: null });
      shapes[shapeAt].places.push(at);
    }
    places[at].members.push(id);
    placeOf[id] = at;
  }
  return { voter, rule, placeOf, places, shapes, families };
}

// What a pair shares with the pairs that differ from it only by another mark of the same family: one key for each of its sides that is a mark.
function familyKeys(model, pairId) {
  const pair = model.doc.pairs[pairId];
  const [lead, follow] = runesOf(model, pairId);
  return [...(lead.glyph ? [`${markFamily(lead.name)}|${pair.follow}`] : []), ...(follow.glyph ? [`${pair.lead}|${markFamily(follow.name)}`] : [])];
}

// A pair's edges as the mark measure compares them: each side's blank behind that side's own front ink, by row, with what a pixel costs on each row, and the closest gap with the two fronts in line. `rule` is the tightest value that keeps every clearance, which is above 0 where the ink comes too near at 0.
function shapeOf(shared, pairId) {
  const { cap, rows, need, overlap } = MARK_MEASURE;
  const { lead, follow } = shared.edges[pairId];
  const fronts = [Math.min(...lead.values()), Math.min(...follow.values())];
  const box = fronts[0] + fronts[1];
  let slack = box + overlap;
  for (const [y, blank] of lead) {
    for (const [apart, clear] of need.entries()) {
      for (const row of apart === 0 ? [y] : [y - apart, y + apart]) if (follow.has(row)) slack = Math.min(slack, blank + follow.get(row) - clear);
    }
  }
  const dense = (edge, front) => Float64Array.from({ length: shared.span }, (_none, at) => Math.min((edge.get(at + shared.low) ?? Infinity) - front, cap));
  const costs = (facing) =>
    Float64Array.from({ length: shared.span }, (_none, at) => {
      const away = rows.findIndex((_cost, step) => facing.has(at + shared.low - step) || facing.has(at + shared.low + step));
      return away < 0 ? rows.at(-1) : rows[away];
    });
  const blanks = [dense(lead, fronts[0]), dense(follow, fronts[1])];
  const gap = shared.closest[pairId] === null ? null : shared.closest[pairId] - box;
  const inked = [lead, follow].map((edge) => [...edge.keys()].sort((one, two) => one - two).join());
  return { blanks, costs: [costs(follow), costs(lead)], gap, rule: 0 - slack, key: `${blanks[0].join()} ${blanks[1].join()} ${inked.join(' ')} ${gap}` };
}

// How far one side of shape `two` is from that side of `one`, which sets what each row costs, given up once the sum passes `limit`; `mirrored` takes the other side of `two`.
function edgeDistance(one, two, side, mirrored, limit = Infinity) {
  const mine = one.blanks[side];
  const other = two.blanks[mirrored ? 1 - side : side];
  const costs = one.costs[side];
  let total = 0;
  for (let at = 0; at < mine.length && total <= limit; at += 1) total += costs[at] * Math.abs(mine[at] - other[at]);
  return total;
}

// How far the edges of shape `two` are from those of `one`, or Infinity past the measure's limit; `mirrored` exchanges the two sides of `two`.
function shapeDistance(one, two, mirrored) {
  const { gapCost, limit } = MARK_MEASURE;
  if ((one.gap === null) !== (two.gap === null)) return Infinity;
  let total = one.gap === null ? 0 : gapCost * Math.abs(one.gap - two.gap);
  for (const side of [0, 1]) if (total <= limit) total += edgeDistance(one, two, side, mirrored, limit - total);
  return total <= limit ? total : Infinity;
}

function markDifference(model, pairId, otherId, mirrored) {
  const { shapes, places, placeOf } = alikeIndex(model).marks;
  const [one, two] = [pairId, otherId].map((id) => shapes[places[placeOf[id]].shape]);
  return { lead: edgeDistance(one, two, 0, mirrored), follow: edgeDistance(one, two, 1, mirrored), gap: one.gap === null ? 0 : Math.abs(one.gap - two.gap) };
}

function nearShapes(marks, shape, mirrored) {
  const near = [];
  for (const [index, other] of marks.shapes.entries()) {
    const distance = shapeDistance(shape, other, mirrored);
    if (distance < Infinity) near.push([index, distance]);
  }
  return near;
}

// The places whose pairs are precedents for a place's: each with its relation, its distance and the weight of a precedent there. Pairs without room are no precedents.
function placeLinks(marks, at) {
  const own = marks.places[at];
  if (own.links) return own.links;
  const shape = marks.shapes[own.shape];
  shape.near ??= [nearShapes(marks, shape, false), nearShapes(marks, shape, true)];
  own.links = [];
  for (const [mirrored, near] of [[false, shape.near[0]], [true, shape.near[1]]]) {
    if (mirrored && own.section === SECTION_MARKS) continue;
    for (const [index, distance] of near) {
      for (const place of marks.shapes[index].places) {
        const other = marks.places[place];
        if (other.script !== own.script || !leavesRoom(other.closest, other.rule)) continue;
        if (mirrored ? other.section === own.section || other.section === SECTION_MARKS : other.section !== own.section) continue;
        const source = mirrored ? 'mirror' : other.families === own.families ? 'family' : 'order';
        own.links.push({ place, relation: mirrored ? 'mirror' : 'same', distance, weight: MARK_MEASURE[source] / (1 + distance) ** 2 });
      }
    }
  }
  return own.links;
}

// The value a mark's precedent votes for: the rule's, moved by the precedent's departure from it, never looser than both 0 and the rule's and never leaving a closest gap under 1 px.
function markVote(place, departure) {
  const floor = place.closest === null ? -Infinity : 1 - place.closest;
  return Math.min(Math.max(0, place.rule), Math.max(floor, place.rule + departure));
}

// The pairs that are no evidence for a pair because they are the same letter beside another mark of its family. An answer can leave some marks of a family out on purpose, so the rest of a family never says that one mark should be moved, nor that a mark still open should stay. Those at the value the author chose for the pair do count: they show that the family splits there.
function familyLeftOut(context, pairId) {
  const left = new Set();
  const agreeing = context.decided(pairId);
  for (const key of familyKeys(context.model, pairId)) {
    for (const id of context.index.marks.families.get(key) ?? []) if (id !== pairId && context.trust[id] > 0 && !(agreeing && context.value[id] === context.value[pairId])) left.add(id);
  }
  return left;
}

function markPrecedents(context, pairId) {
  const { marks } = context.index;
  const at = marks.placeOf[pairId];
  if (at < 0) return [];
  const left = familyLeftOut(context, pairId);
  const found = [];
  for (const { place, relation, distance, weight } of placeLinks(marks, at)) {
    for (const id of marks.places[place].members) {
      if (id !== pairId && context.trust[id] > 0 && !left.has(id)) found.push({ id, relation, distance, weight: weight * context.trust[id], gives: markVote(marks.places[at], context.value[id] - marks.rule[id]) });
    }
  }
  return found.sort(heavier);
}

// What the pairs of a place vote for in a context: the most trusted of each voter's pairs at each departure from the rule, those in `without` left out.
function placeEvidence(context, at, without = null) {
  const { marks } = context.index;
  const held = new Map();
  for (const id of marks.places[at].members) {
    const trust = context.trust[id];
    if (trust === 0 || without?.has(id)) continue;
    const departure = context.value[id] - marks.rule[id];
    const key = `${marks.voter[id]} ${departure}`;
    const one = held.get(key);
    if (one) {
      one.trust = Math.max(one.trust, trust);
      one.chosen ||= context.decided(id);
    } else held.set(key, { voter: marks.voter[id], departure, trust, chosen: context.decided(id) });
  }
  return [...held.values()];
}

function markSuggestion(context, pairId) {
  const { marks } = context.index;
  const at = marks.placeOf[pairId];
  if (at < 0) return null;
  const { evidence, bare } = (context.scratch.marks ??= { evidence: new Map(), bare: new Map() });
  // Only a pair that is itself evidence, or has a family to leave out, needs a tally of its own.
  const without = familyLeftOut(context, pairId);
  if (context.trust[pairId] > 0) without.add(pairId);
  if (without.size === 0 && bare.has(at)) return bare.get(at);
  const apart = new Set([...without].map((id) => marks.placeOf[id]));
  const own = marks.places[at];
  const tally = new Map([[own.rule, { value: own.rule, weight: MARK_MEASURE.ruleWeight, voters: new Map(), chosen: new Map(), upright: false }]]);
  const everyone = new Set();
  for (const { place, relation, weight } of placeLinks(marks, at)) {
    if (!evidence.has(place)) evidence.set(place, placeEvidence(context, place));
    for (const { voter, departure, trust, chosen } of apart.has(place) ? placeEvidence(context, place, without) : evidence.get(place)) {
      const value = markVote(own, departure);
      if (!tally.has(value)) tally.set(value, { value, weight: 0, voters: new Map(), chosen: new Map(), upright: false });
      const vote = tally.get(value);
      const before = vote.voters.get(voter) ?? 0;
      if (weight * trust > before) {
        vote.weight += weight * trust - before;
        vote.voters.set(voter, weight * trust);
      }
      if (relation === 'same') vote.upright = true;
      if (chosen) vote.chosen.set(voter, Math.max(vote.chosen.get(voter) ?? 0, weight * trust));
      everyone.add(voter);
    }
  }
  let best = null;
  let total = 0;
  for (const vote of [...tally.values()].sort((one, two) => two.value - one.value)) {
    total += vote.weight;
    if (best === null || vote.weight > best.weight + 1e-9) best = vote;
  }
  const spoken = (vote) => [...vote.chosen.values()].reduce((sum, weight) => sum + weight, 0);
  const support = spoken(best);
  const outweighed = [...tally.values()].some((vote) => vote !== best && spoken(vote) > 0 && spoken(vote) >= support - 1e-9);
  const seconded = best.weight - (best.value === own.rule ? MARK_MEASURE.ruleWeight : 0);
  const suggestion = { value: best.value, confidence: support > 0 ? seconded / total : null, share: best.weight / total, basis: support > 0 ? BY_PRECEDENTS : BY_RULE, outweighed, votes: best.voters.size, against: everyone.size - best.voters.size, relation: best.voters.size === 0 ? null : best.upright ? 'same' : 'mirror', chosen: support > 0 || best.value === own.rule, rule: own.rule };
  if (without.size === 0) bare.set(at, suggestion);
  return suggestion;
}

// The interface for both.

function heavier(one, two) {
  return two.weight - one.weight || one.distance - two.distance || one.id - two.id;
}

const holds = new WeakMap();

// Whether a record keeps a pair at its value only because an answer moved its neighbors (`GET /kern`'s `holds`), which makes the value no choice of the author's.
export function isHeld(model, values, pairId) {
  const listed = values?.payload?.holds;
  if (!listed) return false;
  if (!holds.has(listed)) holds.set(listed, new Set(listed));
  return holds.get(listed).has(model.pairKeys[pairId]);
}

// The value the server's `decided` lists for a pair, the last one set by hand on the facing pair itself or else on its two letters, or undefined when it lists neither or the pair is held (`isHeld`). It can differ from the pair's value, when a wider record changed later.
export function handSetValue(model, values, pairId) {
  const decided = values?.payload?.decided;
  if (!decided || isHeld(model, values, pairId)) return undefined;
  return decided.facing?.[model.pairKeys[pairId]] ?? decided.letters?.[runesOf(model, pairId).map((rune) => rune.name).join('|')];
}

// The values the author set a pair to by hand and then replaced, on the facing pair itself or on its two letters, less the one it has: `GET /kern`'s `tried`, which maps each scope as `decided` does to the values set on it other than the last.
export function triedValues(model, values, pairId, value) {
  const tried = values?.payload?.tried;
  const letters = runesOf(model, pairId).map((rune) => rune.name).join('|');
  return [...new Set([...(tried?.facing?.[model.pairKeys[pairId]] ?? []), ...(tried?.letters?.[letters] ?? [])])].filter((one) => one !== value);
}

// One state of the values and the author's answers, for `suggest` and `precedentsOf`. `valueOf(pairId)` gives the values shown, the view's unconfirmed edits among them, and `values` (`indexValues`) the apart marks, the deciding records and the server's `decided` and `feed`, either of which may be missing. `decided(id)`: whether the author chose the pair's value. They did when they set the pair by hand, kept its value in the feed, or gave it one in an edit the server has not confirmed; between letters, also when it is any value but 0; beside a mark, also when any record sets it, a record of 0 included. A held pair (`isHeld`) is theirs only when they kept its value or an unconfirmed edit moves it. `trust` is each pair's weight as evidence: 1 for a chosen value, none for a pair marked apart or held, and `UNSET_WEIGHT` for the rest, or nothing beside a mark outside `PASSED_OVER`.
export function alikeContext(model, values, valueOf) {
  const index = alikeIndex(model);
  const count = model.doc.pairs.length;
  const value = new Int32Array(count);
  const trust = new Float64Array(count);
  const chosen = new Uint8Array(count);
  const kept = new Map((values?.payload?.feed?.kept ?? []).map((answer) => [`${answer.lead}|${answer.follow}`, answer]));
  const isChosen = (id) => {
    if (kept.get(model.pairKeys[id])?.by === value[id] || value[id] !== liveValue(model, values, id)) return true;
    if (isHeld(model, values, id)) return false;
    if (index.section[id] === SECTION_LETTERS && value[id] !== 0) return true;
    if (handSetValue(model, values, id) !== undefined) return true;
    return index.section[id] !== SECTION_LETTERS && decidersOf(model, values, id).length > 0;
  };
  const unsetWeight = (id) => {
    if (index.section[id] === SECTION_LETTERS) return UNSET_WEIGHT;
    const place = index.marks.places[index.marks.placeOf[id]];
    return place && PASSED_OVER.has(place.families) ? UNSET_WEIGHT : 0;
  };
  for (let id = 0; id < count; id += 1) {
    value[id] = valueOf(id);
    chosen[id] = isChosen(id) ? 1 : 0;
    trust[id] = isApart(model, values, id) ? 0 : chosen[id] ? 1 : isHeld(model, values, id) ? 0 : unsetWeight(id);
  }
  return { model, values, index, value, trust, kept, decided: (id) => chosen[id] === 1, suggestions: new Map(), scratch: {} };
}

// The pairs that count as evidence for a pair in a context, heaviest first: `id`; `relation`, 'same', 'flip' (upside down) or 'mirror' (the other order of letter and mark); `distance` in pixels; `weight`; and `gives`, the value it votes for, which beside a mark is not always its own value. Another stance of the same two letters is listed with `ownLetters` and a weight of 0.
export function precedentsOf(model, pairId, context) {
  return context.index.section[pairId] === SECTION_LETTERS ? letterPrecedents(context, pairId) : markPrecedents(context, pairId);
}

// Every pair shaped like a pair, by the drawings alone, nearest first: each one's `id`, its `relation` and its `distance`, as `precedentsOf` gives them, whatever its value and whoever chose it.
export function likeOf(model, pairId) {
  const { section, letters, marks } = alikeIndex(model);
  const byDistance = (one, two) => one.distance - two.distance || one.id - two.id;
  if (section[pairId] === SECTION_LETTERS) {
    const { ids, distances, flips } = letters.links.get(pairId) ?? NO_LINKS;
    return Array.from(ids, (id, at) => ({ id, relation: flips[at] ? 'flip' : 'same', distance: distances[at] })).sort(byDistance);
  }
  const at = marks.placeOf[pairId];
  if (at < 0) return [];
  return placeLinks(marks, at)
    .flatMap(({ place, relation, distance }) => marks.places[place].members.filter((id) => id !== pairId).map((id) => ({ id, relation, distance })))
    .sort(byDistance);
}

// Where the distance between a pair and one like it (`likeOf`, `precedentsOf`) comes from: `lead` and `follow`, how far that pair's edges are from this pair's leading and following edge, and `gap`, how many pixels apart the two closest gaps are, each of which counts for the measure's `gapCost`. In a mirror this pair's leading edge is compared with the other's following one.
export function differenceOf(model, pairId, { id, relation }) {
  return alikeIndex(model).section[pairId] === SECTION_LETTERS ? letterDifference(model, pairId, id, relation === 'flip') : markDifference(model, pairId, id, relation === 'mirror');
}

// The first pair of each two letters, or of a letter and a family of marks, in a list of pairs. Those that share a meeting share one vote, so in a list with the heaviest first these are the votes.
export function oncePerMeeting(model, pairs) {
  const { meetings } = alikeIndex(model);
  const seen = new Set();
  return pairs.filter(({ id }) => {
    const meeting = meetings[id].join('|');
    if (seen.has(meeting)) return false;
    seen.add(meeting);
    return true;
  });
}

// The value a pair's evidence suggests in a context: `value`; `confidence`, its share of the weight; `votes`, how many pairs of letters, or letters beside a family of marks, count for it, and `against`, how many count only for other values; `relation`, 'same' when any of them is the same way round, otherwise 'flip' or 'mirror', and null when only the clearance rule speaks for it; `chosen`, whether the rule or a value the author chose is behind it; and for a pair with a mark, `rule`, the clearance rule's value, `share`, the value's share of the weight with the rule's own vote in it, `basis`, `BY_PRECEDENTS` or `BY_RULE`, and `outweighed`, whether the precedents the author chose give another value as much weight or more, so that only the rule's vote decides it. Beside a mark `confidence` is the share that precedents alone give the value, so the rule's vote only ever counts as doubt, one precedent reaches two thirds at most and two reach four fifths, and it is null when the rule is the basis. Null when nothing speaks for any value.
export function suggest(model, pairId, context) {
  if (context.suggestions.has(pairId)) return context.suggestions.get(pairId);
  const found = context.index.section[pairId] === SECTION_LETTERS ? letterSuggestion(context, pairId) : markSuggestion(context, pairId);
  context.suggestions.set(pairId, found);
  return found;
}
