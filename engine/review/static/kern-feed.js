// The kerning feed's model: which facing pairs to ask the author about, in what order, and how to put the question. Pure functions over kern-alike.js's suggestions; nothing here fetches or touches the DOM.

import { SECTION_AFTER, SECTION_BEFORE, SECTION_LETTERS, SECTION_MARKS, isApart, pairLabel, signed } from './kern.js';
import { BY_PRECEDENTS, BY_RULE, MARK_FAMILIES, alikeContext, alikeIndex, handSetValue, hasRoom, isHeld, markFamily, markGroups, oncePerMeeting, precedentsOf, suggest, triedValues } from './kern-alike.js';

// The feed's sections, in the order it asks them: letters whose suggestion is sure, letters whose suggestion is likely, letters before marks, marks before letters, and marks beside marks, which is off until asked for.
export const FEED_SURE = 'letters-sure';
export const FEED_LIKELY = 'letters-likely';
export const FEED_BEFORE_MARKS = 'before-marks';
export const FEED_AFTER_MARKS = 'after-marks';
export const FEED_MARKS = 'marks';
export const FEED_SECTIONS = [FEED_SURE, FEED_LIKELY, FEED_BEFORE_MARKS, FEED_AFTER_MARKS, FEED_MARKS];
export const FEED_DEFAULT = [FEED_SURE, FEED_LIKELY, FEED_BEFORE_MARKS, FEED_AFTER_MARKS];
const FEED_LABELS = {
  [FEED_SURE]: 'Letters, sure',
  [FEED_LIKELY]: 'Letters, likely',
  [FEED_BEFORE_MARKS]: 'Letters before marks',
  [FEED_AFTER_MARKS]: 'Marks before letters',
  [FEED_MARKS]: 'Marks beside marks',
};
// Whether the author chose the value a card asks about, or nobody has kerned the pair yet.
export const INCONSISTENT = 'inconsistent';
export const UNDONE = 'undone';
// The confidence from which a suggestion between letters is sure, the least one the feed asks about, and the least share of the weight, the clearance rule's vote in it, that a suggestion beside a mark needs to be asked about.
export const SURE = 0.8;
export const LIKELY = 0.6;
export const MARK_SHARE = 0.75;
export const PRECEDENTS_SHOWN = 6;
export const COUNTER_SHOWN = 3;

const manualCounts = new WeakMap();

export function feedSectionLabel(section) {
  return FEED_LABELS[section] ?? section;
}

// How often each facing pair stands in the inventory's Manual texts.
function countsInManual(model) {
  if (manualCounts.has(model)) return manualCounts.get(model);
  const counts = new Int32Array(model.doc.pairs.length);
  for (const text of model.doc.texts) if (text.manual) for (const gap of text.gaps) if (gap >= 0) counts[gap] += 1;
  manualCounts.set(model, counts);
  return counts;
}

// The feed section a pair's suggestion goes in, or null when the feed does not ask about it. A share that equals a bar can come out a rounding error under it, so each bar is met from just below.
function sectionFor(context, pairId, suggestion) {
  const confidence = (suggestion.share ?? suggestion.confidence) + 1e-9;
  const section = context.index.section[pairId];
  if (section === SECTION_LETTERS) return confidence >= SURE ? FEED_SURE : confidence >= LIKELY ? FEED_LIKELY : null;
  if (confidence < MARK_SHARE) return null;
  return section === SECTION_AFTER ? FEED_BEFORE_MARKS : section === SECTION_BEFORE ? FEED_AFTER_MARKS : FEED_MARKS;
}

// Whether a pair's suggestion is a question to ask: it differs from the pair's value and leaves a clear pixel, the clearance rule or a value the author chose is behind it and no other value has as many chosen precedents by weight, and the pair is neither marked apart nor kept at this value against this suggestion. A value nobody chose is work not done, so a suggestion with nothing else behind it raises no question.
function isOpen(context, pairId, suggestion) {
  const { model, values, index, value } = context;
  if (!suggestion?.chosen || suggestion.outweighed || suggestion.value === value[pairId] || isApart(model, values, pairId)) return false;
  return leavesPixel(index, pairId, suggestion.value) && !isKept(context, pairId, suggestion.value);
}

// Whether a pair at a value has a clear pixel where its ink is closest, or no such place.
export function leavesPixel(index, pairId, by) {
  return index.closest[pairId] === null || index.closest[pairId] + by >= 1;
}

// Whether the author kept a pair at the value it has in the feed, against the value `suggested` or, without one, against any.
export function isKept(context, pairId, suggested = undefined) {
  const answer = context.kept.get(context.model.pairKeys[pairId]);
  return Boolean(answer) && answer.by === context.value[pairId] && (suggested === undefined || answer.suggested === suggested);
}

// Whether a pair's suggestion is one the feed asks about, before it weighs its questions against each other (`withoutContradictions`).
export function isAsked(context, pairId, suggestion = suggest(context.model, pairId, context)) {
  return hasRoom(context.model, pairId) && isOpen(context, pairId, suggestion) && sectionFor(context, pairId, suggestion) !== null;
}

// The key of the question about a pair: what meets at the break, the value now and the value suggested, in names a rebuild keeps. Pairs with one key are one question, so a letter's stances and the ligatures it ends or begins are asked about together, and so are all the marks of a family.
function cardKey(model, pairId, now, suggested) {
  const meeting = alikeIndex(model).meetings[pairId].map((name) => name.replaceAll(' ', '-'));
  return `${meeting.join(':')}:${now}:${suggested}`;
}

// The key of the card that asks one question of every letter on one side of a family of marks.
function lettersKey(context, card) {
  const [lead, follow] = context.index.meetings[card.exemplar].map((name) => name.replaceAll(' ', '-'));
  return `${context.index.section[card.exemplar] === SECTION_AFTER ? `letters:${follow}` : `${lead}:letters`}:${card.now}:${card.suggested}`;
}

// The examples a card shows from a list of precedents: the heaviest of each two letters, at most `limit`, nearest first; and how many such pairs of letters the whole list holds.
function examples(context, precedents, limit) {
  const votes = oncePerMeeting(context.model, precedents);
  const nearest = votes.slice(0, limit).sort((one, two) => one.distance - two.distance || two.weight - one.weight);
  return { ids: nearest.map((one) => one.id), votes: votes.length };
}

// How much of a card's support comes from the pairs of another, from 0 to 1, each two letters counted by their heaviest pair.
function leansOn(context, card, other) {
  const from = new Set(other.pairs);
  const all = oncePerMeeting(context.model, card.support);
  const sum = (list) => list.reduce((total, one) => total + one.weight, 0);
  return all.length === 0 ? 0 : sum(all.filter((one) => from.has(one.id))) / sum(all);
}

// The questions less one of every two that rest mainly on each other, each asking for the value the other has: the one with less support goes, since the answer to the other settles both.
function withoutContradictions(context, questions) {
  const asking = new Map(questions.flatMap((card) => card.pairs.map((id) => [id, card])));
  const dropped = new Set();
  for (const card of questions) {
    for (const other of new Set(card.support.map((one) => asking.get(one.id)))) {
      if (!other || other === card || dropped.has(card) || dropped.has(other)) continue;
      if (leansOn(context, card, other) < 0.5 || leansOn(context, other, card) < 0.5) continue;
      dropped.add(inSupport(card, other) <= 0 ? other : card);
    }
  }
  return questions.filter((card) => !dropped.has(card));
}

function inSupport(one, two) {
  return (two.best.confidence ?? 0) - (one.best.confidence ?? 0) || two.votes - one.votes || (one.key < two.key ? -1 : 1);
}

// The questions as cards. Beside a family of marks, those about values nobody chose that suggest the clearance rule's value are folded into one card for all the letters on that side of the family. A folded card stands on the question with the most support, or else the most common, and keeps its key while any of its letters is open, so answering some of them leaves the rest where they were.
function folded(context, questions) {
  const cards = new Map();
  for (const card of questions) {
    const alone = context.index.section[card.exemplar] === SECTION_LETTERS || context.index.section[card.exemplar] === SECTION_MARKS || card.kind !== UNDONE || card.tried || card.suggested !== card.best.rule;
    const key = alone ? card.key : lettersKey(context, card);
    if (!cards.has(key)) cards.set(key, []);
    cards.get(key).push(card);
  }
  return [...cards].map(([key, members]) => {
    const [first] = members.sort((one, two) => (two.best.confidence ?? 0) - (one.best.confidence ?? 0) || two.common - one.common || (one.key < two.key ? -1 : 1));
    return { ...first, key, pairs: members.flatMap((card) => card.pairs).sort((one, two) => one - two), held: members.some((card) => card.held), common: members.reduce((sum, card) => sum + card.common, 0) };
  });
}

// The feed's cards, in the order to ask them. `values` and `valueOf` are as for `alikeContext`. Of the options, `sections` lists the sections to include (`FEED_DEFAULT`); `before` gives the cards the feed showed until now, so that those still standing keep their order and each new one goes after the card it follows in the new order; `skipped` lists the keys of cards to put last, in the order they were skipped.
//
// A card: `key`; `section`; `kind`, `inconsistent` when the author chose the value of any of its pairs and `undone` otherwise; `now` and `suggested`; `pairs`, every facing pair it asks about, and `items` (`itemsOf`), the same pairs in the units a reader leaves out of an answer; `exemplar`, the one with the most confident suggestion, whose `confidence`, `relation` and `basis` it has, `confidence` being null when the basis is `BY_RULE`; `held`, whether a record keeps any of its pairs where it is only because an answer moved others; `tried`, whether the author has set any of its pairs to `suggested` before and changed it; `common`, how often its pairs stand in the Manual texts; `votes`, how many pairs of letters with a chosen value suggest `suggested` for the exemplar; `precedents`, up to `PRECEDENTS_SHOWN` of those, and `counter`, up to `COUNTER_SHOWN` with a chosen value that suggest another, each from different letters, nearest first. Beside a mark a precedent's own value can differ from the one it suggests (`precedentsOf`'s `gives`).
//
// In a section, cards whose suggestion was tried go last, and cards with precedents go before those with the clearance rule alone, which go by how common they are. Among those with precedents, cards that rest only on upside-down ones go last, inconsistent cards go before undone ones, then the more confident (to a hundredth) go first, then the more common.
export function feedCards(model, values, valueOf, { sections = FEED_DEFAULT, before = null, skipped = [] } = {}) {
  const context = alikeContext(model, values, valueOf);
  const counts = countsInManual(model);
  const questions = new Map();
  for (const id of model.pairKeys.keys()) {
    if (!hasRoom(model, id)) continue;
    const suggestion = suggest(model, id, context);
    if (!isAsked(context, id, suggestion)) continue;
    const now = context.value[id];
    const key = cardKey(model, id, now, suggestion.value);
    if (!questions.has(key)) questions.set(key, { key, now, suggested: suggestion.value, pairs: [], exemplar: id, best: suggestion, kind: UNDONE, held: false, tried: false, common: 0 });
    const card = questions.get(key);
    card.pairs.push(id);
    card.common += counts[id];
    if (context.decided(id)) card.kind = INCONSISTENT;
    if (isHeld(model, values, id)) card.held = true;
    if (triedValues(model, values, id, now).includes(card.suggested)) card.tried = true;
    if ((suggestion.confidence ?? 0) > (card.best.confidence ?? 0)) Object.assign(card, { exemplar: id, best: suggestion });
  }
  const asked = [];
  for (const card of questions.values()) {
    card.section = sectionFor(context, card.exemplar, card.best);
    if (!sections.includes(card.section)) continue;
    const own = new Set(card.pairs);
    const chosen = precedentsOf(model, card.exemplar, context).filter((one) => !one.ownLetters && !own.has(one.id) && context.decided(one.id));
    card.support = chosen.filter((one) => one.gives === card.suggested);
    const precedents = examples(context, card.support, PRECEDENTS_SHOWN);
    Object.assign(card, { precedents: precedents.ids, votes: precedents.votes, counter: examples(context, chosen.filter((one) => one.gives !== card.suggested), COUNTER_SHOWN).ids });
    asked.push(card);
  }
  const cards = folded(context, withoutContradictions(context, asked)).map((card) => ({
    key: card.key,
    section: card.section,
    kind: card.kind,
    now: card.now,
    suggested: card.suggested,
    confidence: card.best.confidence,
    relation: card.best.relation,
    basis: card.best.basis ?? BY_PRECEDENTS,
    held: card.held,
    tried: card.tried,
    pairs: card.pairs,
    items: itemsOf(model, card),
    exemplar: card.exemplar,
    precedents: card.precedents,
    counter: card.counter,
    votes: card.votes,
    common: card.common,
  }));
  cards.sort(inOrder);
  return skippedLast(before ? inOldOrder(before, cards) : cards, skipped);
}

function inOrder(one, two) {
  return (
    FEED_SECTIONS.indexOf(one.section) - FEED_SECTIONS.indexOf(two.section) ||
    one.tried - two.tried ||
    (one.basis === BY_RULE) - (two.basis === BY_RULE) ||
    (one.basis === BY_RULE ? two.common - one.common : 0) ||
    (one.relation === 'flip') - (two.relation === 'flip') ||
    (one.kind === UNDONE) - (two.kind === UNDONE) ||
    Math.round(two.confidence * 100) - Math.round(one.confidence * 100) ||
    two.common - one.common ||
    (one.key < two.key ? -1 : 1)
  );
}

function inOldOrder(before, after) {
  const standing = new Map(after.map((card) => [card.key, card]));
  const old = before.filter((card) => standing.has(card.key)).map((card) => card.key);
  const known = new Set(old);
  const first = [];
  const following = new Map();
  let place = first;
  for (const { key } of after) {
    if (known.has(key)) following.set(key, (place = []));
    else place.push(key);
  }
  return [...first, ...old.flatMap((key) => [key, ...following.get(key)])].map((key) => standing.get(key));
}

function skippedLast(cards, skipped) {
  const at = new Map([...skipped].map((key, index) => [key, index]));
  return [...cards.filter((card) => !at.has(card.key)), ...cards.filter((card) => at.has(card.key)).sort((one, two) => at.get(one.key) - at.get(two.key))];
}

// The card to show once the one at `key` is answered or skipped: the first after it in the old order (`before`) that still stands in `after`, or past the end of that order, the first card of `after`. Null when none is left but the card itself.
export function cardAfter(before, after, key) {
  const standing = new Map(after.map((card) => [card.key, card]));
  const at = before.findIndex((card) => card.key === key);
  const next = at < 0 ? undefined : before.slice(at + 1).find((card) => standing.has(card.key));
  return (next && standing.get(next.key)) ?? after.find((card) => card.key !== key) ?? null;
}

// How many cards each section holds, in the sections' order, and `total`.
export function feedStanding(cards) {
  const standing = Object.fromEntries(FEED_SECTIONS.map((section) => [section, 0]));
  for (const card of cards) standing[card.section] += 1;
  return { ...standing, total: cards.length };
}

// The marks that do not show well in a sentence, by glyph name: those that look like another, that read as the sentence's own punctuation, or that the page's font may not have.
const MARK_WORDS = {
  hyphen: 'the hyphen-minus',
  uni2010: 'the hyphen',
  uni2011: 'the non-breaking hyphen',
  uni2012: 'the figure dash',
  endash: 'the en dash',
  emdash: 'the em dash',
  comma: 'the comma',
  period: 'the period',
  uni2215: 'the division slash',
  quotesingle: 'the straight single quote',
  quotedbl: 'the straight double quote',
  periodcentered: 'the raised namer dot',
  'periodcentered.lowered': 'the lowered namer dot',
  qsAngleParenLeft: 'the left angle parenthesis',
  qsAngleParenRight: 'the right angle parenthesis',
};

// The families of marks (`MARK_FAMILIES`) a sentence names whole when a card holds every one of them, since each of their marks takes words of its own.
const FAMILY_WORDS = { dashes: 'the dashes', 'straight quotes': 'the straight quotes' };

function markText(rune) {
  return MARK_WORDS[rune.name] ?? rune.label;
}

function listed(texts) {
  return texts.length < 2 ? texts.join('') : `${texts.slice(0, -1).join(', ')} and ${texts.at(-1)}`;
}

// The marks on one side of a card in words, in the card's order, each whole family of `FAMILY_WORDS` once, where its first mark stands.
function marksText(marks) {
  const names = new Set(marks.map((mark) => mark.name));
  const texts = marks.map((mark) => {
    const family = markFamily(mark.name);
    return FAMILY_WORDS[family] && MARK_FAMILIES[family].every((name) => names.has(name)) ? FAMILY_WORDS[family] : mark.text;
  });
  return listed([...new Set(texts)]);
}

// A letter's side of a card in the notation of doc/data-expect.md: the rune its pairs share, or the letter that meets the break when they are of several, with its stance when they all take one stance of several.
function sideText(model, card, side) {
  const { doc } = model;
  const sides = card.pairs.map((id) => doc.sides[doc.pairs[id][side]]);
  const own = doc.sides[doc.pairs[card.exemplar][side]];
  const rune = doc.runes[own.rune];
  if (sides.some((one) => one.rune !== own.rune)) {
    const letter = rune.name.split('_').at(side === 'lead' ? -1 : 0);
    return (doc.runes[model.runeIndex.get(letter)] ?? rune).label;
  }
  const stances = new Set(doc.sides.filter((one) => one.rune === own.rune && one.facing === own.facing).map((one) => one.stance));
  return own.stance !== null && stances.size > 1 && sides.every((one) => one.stance === own.stance) ? `${rune.label}.${own.stance}` : rune.label;
}

// The marks a card asks about, for the reader to turn off the ones an answer leaves alone: each with its `side` (`lead` or `follow`), its glyph `name`, its `text`, the mark itself or a word for one that does not show well, and the card's `pairs` that hold it. None for two letters; a card of two marks lists each side's.
export function cardMarks(model, card) {
  const { doc } = model;
  const marks = new Map();
  for (const id of card.pairs) {
    for (const side of ['lead', 'follow']) {
      const rune = doc.runes[doc.sides[doc.pairs[id][side]].rune];
      if (!rune.glyph) continue;
      const key = `${side}:${rune.name}`;
      if (!marks.has(key)) marks.set(key, { side, name: rune.name, text: markText(rune), pairs: [] });
      marks.get(key).pairs.push(id);
    }
  }
  return [...marks.values()].sort((one, two) => (one.side === two.side ? 0 : one.side === 'lead' ? -1 : 1));
}

// The groups of marks a reader can pick out of a card's (`cardMarks`, one side of it): each group whose members are all among them, with its `name`, its `marks` by glyph name, and `whole` when it is all of them.
export function cardGroups(values, marks) {
  const names = new Set(marks.map((mark) => mark.name));
  return [...markGroups(values)].filter(([, members]) => members.length > 0 && members.every((member) => names.has(member))).map(([name, members]) => ({ name, marks: members, whole: members.length === names.size }));
}

// The letters a card asks about on the side of its marks they stand on: each with its rune `name`, its `text` and its `pairs`, all the stances of a letter and the ligatures it ends or begins being one. None for two marks.
function cardLetters(model, card) {
  const { doc } = model;
  const { meetings } = alikeIndex(model);
  const letters = new Map();
  for (const id of card.pairs) {
    const at = [doc.pairs[id].lead, doc.pairs[id].follow].findIndex((side) => !doc.runes[doc.sides[side].rune].glyph);
    if (at < 0) continue;
    const name = meetings[id][at];
    if (!letters.has(name)) letters.set(name, { name, text: doc.runes[model.runeIndex.get(name) ?? doc.sides[doc.pairs[id][at === 0 ? 'lead' : 'follow']].rune].label, pairs: [] });
    letters.get(name).pairs.push(id);
  }
  return [...letters.values()];
}

// A card's pairs in the units a reader switches on and off, each pair in one: `{key, label, pairs}`, `key` being a name a rebuild keeps. Between letters a unit is a facing pair. Beside marks it is a letter when the card asks about several, and otherwise a mark, of the side with more of them when both sides are marks.
export function itemsOf(model, card) {
  const { doc } = model;
  const marks = cardMarks(model, card);
  if (marks.length === 0) return card.pairs.map((id) => ({ key: model.pairKeys[id], label: pairLabel(model, id), pairs: [id] }));
  const letters = cardLetters(model, card);
  if (letters.length > 1) return letters.map(({ name, text, pairs }) => ({ key: name, label: text, pairs }));
  const [lead, follow] = ['lead', 'follow'].map((side) => marks.filter((mark) => mark.side === side));
  return (lead.length > follow.length ? lead : follow).map(({ name, text, pairs }) => ({ key: name, label: text.replace(/^the /u, ''), pairs }));
}

// How many letters a sentence names before it counts them instead.
const LETTERS_NAMED = 3;

// The letters and ligatures on one side of a card of two letters, by label, the letter that meets the break before the ligatures it ends or begins.
function sideRunes(model, card, side) {
  const { doc } = model;
  const runes = new Set(card.pairs.map((id) => doc.runes[doc.sides[doc.pairs[id][side]].rune]));
  return [...runes].sort((one, two) => one.name.split('_').length - two.name.split('_').length).map((rune) => rune.label);
}

// One side of a card of two letters in words: the letter or the ligature (`sideText`), or all of them by name when there are several, or, past `LETTERS_NAMED`, the letter and how many ligatures end or begin with it.
function runesText(model, card, side) {
  const labels = sideRunes(model, card, side);
  if (labels.length === 1) return sideText(model, card, side);
  if (labels.length <= LETTERS_NAMED) return listed(labels);
  const letter = sideText(model, card, side);
  const where = side === 'lead' ? 'ending in' : 'beginning with';
  return labels.includes(letter) ? `${letter} and ${labels.length - 1} ligatures ${where} it` : `${labels.length} ligatures ${where} ${letter}`;
}

// What a card asks about: two letters as `·Awe | ·Awe`, or `·Roe before ·See and ·See+Eat` when a side has several letters and ligatures, and with a mark on either side the marks by name, `·At before ) and ]`, `·At and ·Utter after ‘ and “` or `12 letters before / and ∕`.
export function cardLabel(model, card) {
  const marks = cardMarks(model, card);
  const [lead, follow] = ['lead', 'follow'].map((side) => marksText(marks.filter((mark) => mark.side === side)));
  if (lead && follow) return `${lead} before ${follow}`;
  if (!lead && !follow) {
    const several = ['lead', 'follow'].some((side) => sideRunes(model, card, side).length > 1);
    return `${runesText(model, card, 'lead')} ${several ? 'before' : '|'} ${runesText(model, card, 'follow')}`;
  }
  const letters = cardLetters(model, card);
  const text = letters.length === 1 ? sideText(model, card, lead ? 'follow' : 'lead') : letters.length > LETTERS_NAMED ? `${letters.length} letters` : listed(letters.map((letter) => letter.text));
  return lead ? `${text} after ${lead}` : `${text} before ${follow}`;
}

// A card's question in plain words: `·Awe | ·Awe is −3, but 13 similar pairs suggest −2.` Beside a mark, one or two similar pairs are said to be only that many, and a suggestion with none, or for several letters at once, is said to be the spacing rule's.
export function questionText(model, card) {
  const label = cardLabel(model, card);
  const text = label.charAt(0).toUpperCase() + label.slice(1);
  const letters = alikeIndex(model).section[card.exemplar] === SECTION_LETTERS;
  const undone = card.kind === UNDONE;
  // The subject is the leading letters, the letters beside the marks, or in a card of two marks the leading ones.
  const subjects = letters ? sideRunes(model, card, 'lead').length : cardLetters(model, card).length || cardMarks(model, card).filter((mark) => mark.side === 'lead').length;
  const verb = subjects > 1 ? 'are' : 'is';
  const state = `${text} ${verb} ${!undone || card.held ? signed(card.now) : card.now === 0 ? 'not kerned yet' : `at the default ${signed(card.now)}`}`;
  if (card.basis === BY_RULE) return `${state}; the spacing rule alone suggests ${signed(card.suggested)}.`;
  const similar = `${!letters && card.votes < 3 ? 'only ' : ''}${card.votes} similar pair${card.votes === 1 ? '' : 's'}${card.relation === 'flip' ? ', upside down,' : ''}`;
  if (!letters && cardLetters(model, card).length > 1) return `${state}; the spacing rule suggests ${signed(card.suggested)}.`;
  return `${state}, ${undone ? 'and' : 'but'} ${similar} suggest${card.votes === 1 ? 's' : ''} ${signed(card.suggested)}.`;
}

// What the author did to a card's pairs before, or null: they set the suggested value and changed it (`triedValues`), or else set the 0 that stands now, which the server's `decided` lists.
export function triedText(model, values, card) {
  const share = (test) => {
    const count = card.pairs.filter(test).length;
    return count === 0 ? null : count === card.pairs.length ? 'here' : 'for some of these';
  };
  const tried = share((id) => triedValues(model, values, id, card.now).includes(card.suggested));
  if (tried) return `You set ${signed(card.suggested)} ${tried} before, then changed it.`;
  const zero = card.now === 0 ? share((id) => handSetValue(model, values, id) === 0) : null;
  return zero ? `You set 0 ${zero} by hand.` : null;
}
