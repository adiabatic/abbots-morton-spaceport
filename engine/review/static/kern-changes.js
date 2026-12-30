// The kerning changes as a pure model over the kern inventory and `GET /kern`'s answer: which facing pairs have another value than the accepted build gave them, which of those the author has approved, and how they are grouped for a page of them. kern-changes-view.js draws it. Nothing here fetches or touches the DOM.
//
// A change is a facing pair of the inventory whose value now (`valueOf`, the view's changes on their way included) is not the accepted build's (the answer's `accepted`, engine/review/kern_changes.py), so one appears as soon as a value is set, before any build. A pair the accepted build lacks counts as 0 there.
//
// A card is one question: the facing pairs of one meeting of letters (`alikeIndex`'s `meetings`, so a letter's stances and the ligatures it ends or begins stand together) that went from one value to one other.

import { isApart, runePairAt } from './kern.js';
import { alikeContext, alikeIndex, precedentsOf } from './kern-alike.js';

// The hash's `changes` for the page of every change; any other value is the key of the card that is open.
export const CHANGES_ALL = 'all';
// How many similar pairs a card shows.
export const SIMILAR_SHOWN = 8;
// How few cards may share a letter for the letter to head a group of its own.
export const GROUP_LEAST = 2;

const accepted = new WeakMap();
const approvals = new WeakMap();

// Whether the server's answer has the parts this rests on: a server that runs older code gives neither.
export function servesChanges(values) {
  const payload = values?.payload;
  return !payload || Boolean(payload.accepted && payload.approved);
}

// Why there is nothing to compare with, or null when there is an accepted build.
export function changesRefusal(values) {
  if (!servesChanges(values)) return 'The review server is running older code that does not give the accepted build’s kerning. Restart it, then reload this page.';
  const found = values?.payload?.accepted;
  if (!found || found.present) return null;
  if (found.error) return `${found.error.charAt(0).toUpperCase()}${found.error.slice(1)}`;
  return 'This machine has no snapshot of the accepted build, so there is nothing to compare the kerning with. make review-snapshot-remake builds the one engine/review-snapshot.json names.';
}

function cached(cache, holder, work) {
  if (!cache.has(holder)) cache.set(holder, work());
  return cache.get(holder);
}

// The accepted build's value for a facing pair.
export function acceptedValue(model, values, pairId) {
  const held = values?.payload?.accepted;
  if (!held) return 0;
  return cached(accepted, held, () => new Map(held.values.map(([lead, follow, by]) => [`${lead}|${follow}`, by]))).get(model.pairKeys[pairId]) ?? 0;
}

// The server's approval of a facing pair, `{by, was, time}`, or null.
export function approvalOf(model, values, pairId) {
  const held = values?.payload?.approved;
  if (!held) return null;
  return cached(approvals, held, () => new Map(held.pairs.map((one) => [`${one.lead}|${one.follow}`, one]))).get(model.pairKeys[pairId]) ?? null;
}

// Whether an approval is of the change from `was` to `by`. One of any other change is spent.
export function approves(approval, was, by) {
  return Boolean(approval) && approval.was === was && approval.by === by;
}

// Every facing pair whose value is not the accepted build's: `{id, was, now}`, in the inventory's order.
export function changedPairs(model, values, valueOf) {
  const changed = [];
  for (const id of model.doc.pairs.keys()) {
    const was = acceptedValue(model, values, id);
    const now = valueOf(id);
    if (was !== now) changed.push({ id, was, now });
  }
  return changed;
}

// The pair a card's large drawing shows: the shapes its two letters settle to when written alone (the rune pair's `rep`), of the pairs whose letters are no ligatures while any is, and otherwise the first.
function exemplarOf(model, pairs) {
  const { doc } = model;
  const runes = (id) => ['lead', 'follow'].map((side) => doc.runes[doc.sides[doc.pairs[id][side]].rune]);
  const plain = pairs.filter((id) => runes(id).every((rune) => !rune.name.includes('_')));
  const among = plain.length > 0 ? plain : pairs;
  const isRep = (id) => runePairAt(model, doc.sides[doc.pairs[id].lead].rune, doc.sides[doc.pairs[id].follow].rune)?.rep === id;
  return among.find(isRep) ?? among[0];
}

// The changes as cards, in the inventory's order: `key`, in names a rebuild keeps; `pairs`, the facing pairs; `exemplar`; `was` and `now`; `meeting`, the names of what meets at the break; and `approved`, whether every one of its pairs is. `approvalOf(id)` gives a pair's approval, the view's own on their way included.
export function changeCards(model, values, valueOf, approval = (id) => approvalOf(model, values, id)) {
  const { meetings } = alikeIndex(model);
  const cards = new Map();
  for (const { id, was, now } of changedPairs(model, values, valueOf)) {
    const meeting = meetings[id].map((name) => name.replaceAll(' ', '-'));
    const key = `${meeting.join(':')}:${was}:${now}`;
    if (!cards.has(key)) cards.set(key, { key, meeting, was, now, pairs: [] });
    cards.get(key).pairs.push(id);
  }
  return [...cards.values()].map((card) => ({ ...card, exemplar: exemplarOf(model, card.pairs), approved: card.pairs.every((id) => approves(approval(id), card.was, card.now)) }));
}

// The cards in groups that share a letter, `{side, name, cards}`: `side` is `follow` for the letters before one letter and `lead` for the letters after one, and `name` that letter's. The letter that takes the most of the cards left heads the next group, the first in the inventory's order of those that take as many, and the cards no letter gathers `GROUP_LEAST` of come last, under a null side.
export function groupCards(model, cards) {
  const groups = [];
  let left = cards;
  while (left.length > 0) {
    const counts = new Map();
    for (const card of left) {
      for (const [side, name] of [['follow', card.meeting[1]], ['lead', card.meeting[0]]]) {
        const key = `${side}:${name}`;
        if (!counts.has(key)) counts.set(key, { side, name, cards: [] });
        counts.get(key).cards.push(card);
      }
    }
    let best = null;
    for (const group of counts.values()) if (best === null || group.cards.length > best.cards.length) best = group;
    if (best.cards.length < GROUP_LEAST) {
      groups.push({ side: null, name: null, cards: left });
      break;
    }
    groups.push(best);
    const taken = new Set(best.cards);
    left = left.filter((card) => !taken.has(card));
  }
  return groups;
}

// A group's heading: `Before ·Thaw`, `After ·Ye`, or `Others`.
export function groupTitle(model, { side, name }) {
  if (side === null) return 'Others';
  const label = model.doc.runes[model.runeIndex.get(name)]?.label ?? name.replaceAll('-', ' ');
  return `${side === 'follow' ? 'Before' : 'After'} ${label}`;
}

// The pairs like each card's exemplar, by card key: each `{id, changed}`, one for each two letters, nearest first, at most `SIMILAR_SHOWN`. Those with the accepted build's value come first, since one that moved in the same change says less about whether the move is right.
export function similarPairs(model, values, valueOf, cards) {
  const { meetings } = alikeIndex(model);
  const context = alikeContext(model, values, valueOf);
  const found = new Map();
  for (const card of cards) {
    const own = card.meeting.join('|');
    const seen = new Set([own]);
    const list = [];
    for (const precedent of precedentsOf(model, card.exemplar, context)) {
      const meeting = meetings[precedent.id].map((name) => name.replaceAll(' ', '-')).join('|');
      if (precedent.weight === 0 || seen.has(meeting) || isApart(model, values, precedent.id)) continue;
      seen.add(meeting);
      list.push({ id: precedent.id, changed: acceptedValue(model, values, precedent.id) !== valueOf(precedent.id) });
    }
    found.set(card.key, [...list.filter((one) => !one.changed), ...list.filter((one) => one.changed)].slice(0, SIMILAR_SHOWN));
  }
  return found;
}

// How many cards there are, and how many of them are approved and not.
export function changesStanding(cards) {
  const approved = cards.filter((card) => card.approved).length;
  return { total: cards.length, approved, waiting: cards.length - approved };
}

// The next card not approved after the one at `key`, going round, or null when no other is. A key no card has starts from the first.
export function nextWaiting(cards, key) {
  const at = cards.findIndex((card) => card.key === key);
  const order = [...cards.slice(at + 1), ...cards.slice(0, Math.max(at, 0))];
  return order.find((card) => !card.approved && card.key !== key) ?? null;
}
