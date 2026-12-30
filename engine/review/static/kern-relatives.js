// The kerning view's relatives: the facing pairs shaped like the selected one, what they suggest, and which pairs of the grid are kerned differently from theirs. Pure functions over kern-alike.js, which says what is alike, and kern-feed.js, which says what is worth asking about, so the grid, the detail panel and the feed never disagree.

import { SECTION_LETTERS, isApart, nextSplit, runePairAt, signed } from './kern.js';
import { BY_PRECEDENTS, BY_RULE, differenceOf, hasRoom, likeOf, oncePerMeeting, precedentsOf, suggest } from './kern-alike.js';
import { FEED_SECTIONS, feedCards, isAsked, isKept, leavesPixel } from './kern-feed.js';

// How many pixels off, at most, a relative the same way up can be and be given the selected pair's value (`relativesToGive`). The further off a relative is, the less often one value suits both.
export const CLOSE_RELATIVE = 3;

// The facing pairs kerned differently from the ones shaped like them, which are those the feed asks about on other pairs' evidence and not on the spacing rule's alone: `pairs`, each one's feed card by id, and `count`, how many cards there are.
export function splitStanding(model, values, valueOf) {
  const cards = feedCards(model, values, valueOf, { sections: FEED_SECTIONS }).filter((card) => card.basis === BY_PRECEDENTS);
  return { pairs: new Map(cards.flatMap((card) => card.pairs.map((id) => [id, card]))), count: cards.length };
}

// The facing pairs that one press of the tour steps over with a pair: those its card asks about, or itself.
export function askedWith(split, pairId) {
  return new Set(split.pairs.get(pairId)?.pairs ?? [pairId]);
}

// Where the apart key moves the selection once it marks the selected facing pair apart: the next pair kerned differently, another of the same card's among them, reading the mark as made, since its reply has not come back yet. Null when none is left.
export function nextAfterApart(model, values, valueOf, cursor, facing) {
  const id = runePairAt(model, cursor.row, cursor.col)?.pairs[facing];
  if (id === undefined) return null;
  const after = { ...values, apart: new Set([...(values?.apart ?? []), model.pairKeys[id]]) };
  return nextSplit(model, splitStanding(model, after, valueOf).pairs, cursor, facing, 1);
}

// A facing pair's relatives in a context (`alikeContext`): `groups`, those that count as evidence for its value, by the value each suggests, the value with the most weight first; `apart`, those marked as kerned apart on purpose; and `silent`, those that suggest nothing, since nobody chose their value or they are the same letter beside another mark of its family. A group is `{gives, relatives, votes, undone}`: its relatives, heaviest first; `votes`, the first of each two letters among them, which share one vote (`oncePerMeeting`); and `undone`, how many of the votes rest on values nobody chose, which count for little. Another stance of the same two letters is no relative, and a pair with no choice of value (`hasRoom`) has none.
export function relativesOf(context, pairId) {
  const { model, values } = context;
  if (!hasRoom(model, pairId)) return { groups: [], apart: [], silent: [] };
  const precedents = precedentsOf(model, pairId, context);
  const known = new Set(precedents.map((one) => one.id));
  const byValue = new Map();
  for (const one of precedents) {
    if (one.ownLetters) continue;
    if (!byValue.has(one.gives)) byValue.set(one.gives, []);
    byValue.get(one.gives).push(one);
  }
  const weigh = (group) => group.votes.reduce((sum, one) => sum + one.weight, 0);
  const groups = [...byValue].map(([gives, relatives]) => {
    const votes = oncePerMeeting(model, relatives);
    return { gives, relatives, votes, undone: votes.length - oncePerMeeting(model, relatives.filter((one) => context.decided(one.id))).length };
  });
  groups.sort((one, two) => weigh(two) - weigh(one) || two.gives - one.gives);
  const others = likeOf(model, pairId).filter((one) => !known.has(one.id));
  return { groups, apart: others.filter((one) => isApart(model, values, one.id)), silent: others.filter((one) => !isApart(model, values, one.id)) };
}

// The value the take key gives a facing pair, the one its relatives suggest, as `{value}`; or `{refusal}`, why there is none to take.
export function valueToTake(context, pairId) {
  const { model, index } = context;
  if (!hasRoom(model, pairId)) return { refusal: 'These two shapes are a pixel apart or nearer as drawn, so there is no tighter value to take' };
  const suggestion = suggest(model, pairId, context);
  if (suggestion === null) return { refusal: 'No shape pair like this one suggests a value to take' };
  if (!suggestion.chosen) return { refusal: `Most pairs like it are at ${signed(suggestion.value)} because nobody has kerned them, so there is no value to take` };
  if (!leavesPixel(index, pairId, suggestion.value)) return { refusal: `The pairs like it suggest ${signed(suggestion.value)}, which leaves no clear pixel between these two shapes` };
  return { value: suggestion.value };
}

// The relatives the give key would move to a facing pair's value, as `{ids}`, nearest first: those the same way up and at most `CLOSE_RELATIVE` px off that have another value, except where the author marked one apart or kept it where it is in the feed, or where the value leaves it no clear pixel. Or `{refusal}`, why there is nothing to give.
export function relativesToGive(context, pairId) {
  const { model, values, index, value } = context;
  if (index.section[pairId] !== SECTION_LETTERS) return { refusal: 'Beside a mark each pair’s own clearance decides its value, so there is no one value to give its relatives' };
  if (isApart(model, values, pairId)) return { refusal: 'This pair is marked as kerned apart from its relatives, so its value is not one to give them' };
  if (!context.decided(pairId)) return { refusal: 'You have not set this pair’s value, so there is none to give its relatives' };
  const close = precedentsOf(model, pairId, context)
    .filter((one) => !one.ownLetters && one.relation === 'same' && one.distance <= CLOSE_RELATIVE)
    .sort((one, two) => one.distance - two.distance || one.id - two.id)
    .map((one) => one.id);
  if (close.length === 0) return { refusal: `No relative the same way up is within ${CLOSE_RELATIVE} px of this pair, so there is none to give its value` };
  const ids = close.filter((id) => value[id] !== value[pairId] && !isKept(context, id) && leavesPixel(index, id, value[pairId]));
  return ids.length > 0 ? { ids } : { refusal: `No relative within ${CLOSE_RELATIVE} px is left to change: each has this value, or you kept it at its own, or this value leaves it no clear pixel` };
}

// What the give key asks before it writes, as `{id, value, ids}`: whether to set the relatives `ids` to the value of the pair `id`. Or `{refusal}`, as `relativesToGive` gives it.
export function askToGive(context, pairId) {
  const { ids, refusal } = relativesToGive(context, pairId);
  return refusal ? { refusal } : { id: pairId, value: context.value[pairId], ids };
}

// Whether what the give key asked still holds in a context where `pairId` is the selected pair: a second press answers only the question that was shown.
export function stillAsked(context, asked, pairId) {
  if (!asked || asked.id !== pairId || asked.value !== context.value[pairId]) return false;
  const { ids = [] } = relativesToGive(context, pairId);
  return ids.length === asked.ids.length && ids.every((id, at) => id === asked.ids[at]);
}

function listed(values) {
  const texts = [...values].sort((one, two) => one - two).map(signed);
  return texts.length < 2 ? texts.join('') : `${texts.slice(0, -1).join(', ')} and ${texts.at(-1)}`;
}

// `count` kerned pairs that suggest `what`: "The one kerned pair like it suggests −1", or with `against`, how many suggest something else, "9 kerned pairs like it suggest −1 and 1 suggests another value".
function kernedText(count, what, against) {
  const suggest = (many) => (many === 1 ? 'suggests' : 'suggest');
  if (against > 0) return `${count} kerned pair${count === 1 ? '' : 's'} like it ${suggest(count)} ${what} and ${against} ${suggest(against)} another`;
  const who = count === 1 ? 'The one kerned pair' : count === 2 ? 'Both kerned pairs' : `All ${count} kerned pairs`;
  return `${who} like it ${suggest(count)} ${what}`;
}

// What the relatives section says of a facing pair before it lists them: `text`, and `differs`, whether the pair is kerned differently from them (`splitStanding`). It counts only the relatives whose value the author chose, as `relativesOf`'s votes do, each two letters once for each value they suggest.
export function relativesNote(context, pairId, split) {
  const { model, values, index } = context;
  const own = context.value[pairId];
  const say = (text, differs = false) => ({ text, differs });
  if (!hasRoom(model, pairId)) return say(`These two shapes ${index.closest[pairId] < 1 ? 'meet as drawn' : 'are a pixel apart as drawn, where they are closest'}, so there is no tighter value to choose and nothing to compare.`);
  const { groups, apart, silent } = relativesOf(context, pairId);
  if (groups.length + apart.length + silent.length === 0) return say(likeOf(model, pairId).length === 0 ? 'No other shape pair with a choice of value is shaped like this one.' : 'Only other stances of the same two letters are shaped like this pair, and they are no second opinion.');
  if (isApart(model, values, pairId)) return say('Marked as kerned apart from its relatives on purpose, so none of them says what its value should be.');
  const suggestion = suggest(model, pairId, context);
  if (suggestion === null) return say('None of the pairs like it suggests a value.');
  const { value } = suggestion;
  const differs = split.pairs.has(pairId);
  const chosen = groups.flatMap((group) => group.relatives).filter((one) => context.decided(one.id));
  const count = (list) => oncePerMeeting(model, list).length;
  const votes = count(chosen.filter((one) => one.gives === value));
  const others = chosen.filter((one) => one.gives !== value);
  const against = count(others);
  const what = value === own ? 'this value' : signed(value);
  if (votes === 0) {
    const kerned = against === 0 ? null : `the ${against === 1 ? 'one that is' : `${against} that are`} ${against === 1 ? 'suggests' : 'suggest'} ${listed(new Set(others.map((one) => one.gives)))}`;
    if (suggestion.basis === BY_RULE) return say(kerned ? `The spacing rule suggests ${what}. Few pairs like it are kerned, and ${kerned}.` : `None of the pairs like it is kerned yet; the spacing rule alone suggests ${what}.`, differs);
    return say(kerned ? `Most pairs like it are not kerned yet, and ${kerned}.` : 'None of the pairs like it is kerned yet.');
  }
  const text = kernedText(votes, what, against);
  if (value === own) return say(`${text}.`);
  if (differs) return say(`${text}; this pair is ${signed(own)}.`, true);
  if (isKept(context, pairId, value)) return say(`${text}; you kept this pair at ${signed(own)} in the feed.`);
  if (!leavesPixel(index, pairId, value)) return say(`${text}; ${signed(value)} leaves no clear pixel between these two shapes.`);
  if (isAsked(context, pairId)) return say(`${text}; one of them is marked ≠ because of this pair, and settling that one settles both.`);
  return say(`${text}, but not clearly enough to mark this pair ≠.`);
}

const pixels = (count) => `${Number(count.toFixed(2))} px`;
const RELATION_WORDS = { flip: 'upside down', mirror: 'mirrored' };

// How like the selected pair a relative is, in a word or two, for its tile.
export function relationWord({ relation, distance }) {
  return [RELATION_WORDS[relation], distance === 0 ? 'same edges' : `${pixels(distance)} off`].filter(Boolean).join(', ');
}

// The same at length, for the tile's tooltip: where the difference is, on the first shape, on the second or in the closest gap (`differenceOf`).
export function relationText(model, pairId, relative) {
  const { lead, follow, gap } = differenceOf(model, pairId, relative);
  const how = { flip: 'Upside down, it is shaped like the selected pair', mirror: 'In a mirror, it is shaped like the selected pair' }[relative.relation] ?? 'Shaped like the selected pair';
  const [first, second] = relative.relation === 'mirror' ? [follow, lead] : [lead, follow];
  const edge = (count) => (count === 0 ? 'the same edge' : `${pixels(count)} off`);
  return `${how}\nfirst shape: ${edge(first)}\nsecond shape: ${edge(second)}\nclosest gap: ${gap === 0 ? 'the same' : `${pixels(gap)} off`}`;
}
