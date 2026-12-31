// The kerning view's changes on their way to the server: what the drawings show before the server has them, the queue that sends them one at a time, and the undo history. No DOM: kern-view.js draws what this holds, and hands it `model()`, `post(url, body)` (`{status, reply}`, status 0 when no reply came), and `on`, what to do when something happens (`createKernWrites`).
//
// The history holds one entry for each change from the moment it is made, and its journal seq once the server has replied. So `undo` always takes the newest entry not being undone yet: a change not sent yet is dropped, and one already sent gets an undo in the queue behind it, which finds the seq by the time its turn comes. Pressed three times, it undoes three changes, however many of them have a reply. The entry stays in its place until the server says the change is undone. When it does not, the entry can be undone again, and the undos of older changes behind it are called off, since each would find a newer change in its way. Changes are sent in the order they were made, which is the order the server undoes them in, newest first.
//
// An answer of the kerning feed is one `POST kern/answer`: the value each of its pairs showed, the value each is to have, the records that do it (`planWrites`) and the values to record as meant. The server writes all of it or none, so an answer has one entry and one undo. It is refused when a pair's value is no longer the one the card showed, and it is not sent again over the new value. A request whose reply is lost is sent again under its own `id`, which the server answers with what it did the first time. An undo names the change it undoes, so it can be sent again too: the server says when nothing is left of the change.
//
// An approval of a kern change (`POST kern/approve`) is written whether or not a pass runs, and it is no change of a value, so the server's journal has none and its undo is the opposite request. One that goes with an answer has no entry of its own (`along`): it is taken back with the answer, whether that is undone or not taken.
//
// What waits for a pass is not taken for written once nothing waits any more, since the journal reports only its newest drops: the view then asks what came of each answer, by its `id`, and of each undo, by sending it again.
//
// A poll's answer is taken only when nothing was sent or received since the poll was asked (`asked`, `receive`), so it never puts back a value, or a card, that a write has changed.

import {
  VALUES_FORMAT,
  appliedNote,
  deltaSet,
  facingScope,
  followsLetters,
  historyAfterReply,
  indexValues,
  lettersScope,
  lettersScopeOfPair,
  lettersValue,
  liveValue,
  pairLabel,
  refusalText,
  resendAfter,
  shownValue,
  signed,
  staleAnswer,
  valuesAfterFetch,
} from './kern.js';
import { planWrites, setOf } from './kern-feed-write.js';

// Presses on one scope this close together are one request.
export const COALESCE_MS = 330;
// How long to wait before each new try of an answer or an undo the server gave no reply to.
export const RETRY_MS = [500, 2000, 5000, 10000, 15000];
// How many pairs a refusal names before it counts the rest.
const PAIRS_NAMED = 3;

function newId() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

// The body of an answer's `POST kern/answer`, but for its `id`: `from`, the value each pair of `ids` showed on the card; `by`, the value it is to have; and `keep`, the pairs to record as meant against a suggestion, `{id, by, suggested}` each. `refusal` when no records can do it.
export function answerBody(model, values, { ids, from, by, keep = [] }) {
  const { doc } = model;
  const sidesOf = (id) => ({ lead: doc.sides[doc.pairs[id].lead].name, follow: doc.sides[doc.pairs[id].follow].name });
  const plan = ids.every((id) => from.get(id) === by) ? { writes: [], refusal: null } : planWrites(model, values, ids, by);
  if (plan.refusal) return { body: null, refusal: plan.refusal };
  return {
    body: {
      pairs: ids.map((id) => ({ ...sidesOf(id), from: from.get(id), to: by })),
      sets: plan.writes.map(setOf),
      keep: keep.map(({ id, by: value, suggested }) => ({ ...sidesOf(id), by: value, suggested })),
    },
    refusal: null,
  };
}

// What to say of an answer whose pairs stand at other values than the card showed, or null when they all stand where it showed them.
export function changedText(model, values, { ids, from }) {
  const changed = ids.filter((id) => liveValue(model, values, id) !== from.get(id));
  if (changed.length === 0) return null;
  const to = new Set(changed.map((id) => liveValue(model, values, id)));
  const what = changed.length === ids.length ? 'The value' : pairLabel(model, changed[0]);
  const others = changed.length === ids.length || changed.length === 1 ? '' : ` and ${changed.length - 1} more`;
  return `${what}${others} changed${to.size === 1 ? ` to ${signed([...to][0])}` : ''} before the answer reached the server, so nothing was written.`;
}

function listed(labels) {
  return labels.length > PAIRS_NAMED ? `${labels.slice(0, PAIRS_NAMED).join(', ')} and ${labels.length - PAIRS_NAMED} more` : labels.join(', ');
}

// What a refusal says of the pairs that are why (its `pairs`, each with a `reason`), for each reason the server gives, in the order they are looked for.
export const PAIR_REASONS = {
  unknown: (named) => `The current build has no ${named}, so nothing was written.`,
  changed: (named) => `${named} changed before this reached the server, so nothing was written.`,
  moved: (named) => `That would also move ${named}, so nothing was written.`,
  missed: (named) => `Another record decides ${named}, so nothing was written.`,
  contact: (named) => `The ink would touch or overlap in ${named}, so nothing was written.`,
};

// The letters of a refusal whose ink would touch across a letter between them, which a pair's own drawing cannot show, in the defect gate's words (`engine/build-blood/defects.blood`): what they are and between which. Null when a pair's own ink is why, or the refusal gives no such words.
function acrossWords(model, reply) {
  const letter = (glyph) => model.doc.runes[model.runeIndex.get(glyph.split('.')[0])]?.label ?? glyph;
  const found = new Set();
  for (const [code, text] of reply?.issues ?? []) {
    if (code !== 'E-CONTACT') continue;
    const across = /: (\S+) \+ (\S+) \+ (\S+): a kern of \S+ makes the outer two /u.exec(text);
    if (!across) return null;
    found.add(`${letter(across[1])} would touch ${letter(across[3])} in ${across.slice(1).map(letter).join('')}`);
  }
  return found.size === 0 ? null : `${listed([...found])}, so nothing was written.`;
}

// A pair of a refusal as the page names it, or by its two letters when the page's inventory lacks the pair.
function refusedLabel(model, { lead, follow }) {
  const id = model.pairByKey.get(`${lead}|${follow}`);
  if (id !== undefined) return pairLabel(model, id);
  const letter = (side) => model.doc.runes[model.runeIndex.get(side.split('[')[0])]?.label ?? 'another shape';
  return `${letter(lead)} | ${letter(follow)}`;
}

// Why the server took nothing of a change, in plain words when it names the pairs that are why, and otherwise in its own.
export function refusalWords(model, reply, status = 0) {
  for (const [reason, sentence] of Object.entries(PAIR_REASONS)) {
    const labels = (reply?.pairs ?? []).filter((one) => one.reason === reason).map((one) => refusedLabel(model, one));
    if (labels.length > 0) return (reason === 'contact' && acrossWords(model, reply)) || sentence(listed([...new Set(labels)]));
  }
  return refusalText(reply, status);
}

// Whether ink that would touch is why.
function isContact(reply) {
  return (reply?.pairs ?? []).some((one) => one.reason === 'contact');
}

// Why the server took nothing of an answer: a value that changed first, with the value that stands (`changedText`), or what `refusalWords` says.
export function answerRefusal(model, values, answer, reply, status = 0) {
  return changedText(model, values, answer) ?? refusalWords(model, reply, status).split('\n')[0];
}

// `on`: `change()` after anything the drawings show moved; `toast(text)`; `say(text)` for the live region; `message(scope, message)`, what to show beside two letters, or null to clear it; `refused(answer, text, contact)`, an answer the server did not take or dropped when a pass ended, `contact` being whether ink that would touch is why; `undone(answer)`, an answer being undone; `restored(answer)`, that undo having failed, so the answer stands; and `unapproved(approval)`, an approval, or the taking off of one, being undone.
export function createKernWrites({ model, post, on, coalesce = COALESCE_MS, retries = RETRY_MS, wait = (ms) => new Promise((done) => setTimeout(done, ms)) }) {
  const edits = new Map();
  const answered = new Map();
  // The approvals on their way, by pair id: `approval`, as the server will hold it, `{was, by}` or null, and the `order` of the request that says so.
  const approving = new Map();
  const timers = new Map();
  let values = null;
  let history = [];
  let queue = [];
  let current = null;
  let count = 0;
  let generation = 0;
  let seenSeq = null;

  // The change of the grid's that a facing pair shows, its own scope's before its letters', or null.
  function editOf(id) {
    const own = edits.get(facingScope(model(), id).key);
    if (own) return own;
    const letters = edits.get(lettersScopeOfPair(model(), id).key);
    return letters && followsLetters(model(), values, id) ? letters : null;
  }

  // The feed's answer a facing pair shows, or null when a later change of the grid's covers it.
  function answerOf(id) {
    const answer = answered.get(id);
    if (!answer) return null;
    const edit = editOf(id);
    return edit && edit.order > answer.order ? null : answer;
  }

  function valueOf(id) {
    return answerOf(id)?.by ?? shownValue(model(), values, edits, id);
  }

  // A pair's approval with those on their way applied, given the server's.
  function approvalOf(id, held) {
    return approving.has(id) ? approving.get(id).approval : held;
  }

  // The value of the record that names only two letters, an answer's of the feed included.
  function lettersValueOf(entry) {
    const { key } = lettersScope(model(), entry);
    for (const id of entry.pairs) {
      const answer = facingScope(model(), id).key === key ? answerOf(id) : null;
      if (answer) return answer.by;
    }
    return lettersValue(model(), values, edits, entry);
  }

  function forget(entry) {
    history = history.filter((one) => one !== entry);
  }

  function release(answer) {
    for (const [id, one] of answered) if (one === answer) answered.delete(id);
  }

  // Take the values of a reply, or of a poll that `receive` let through, and settle what waited for a pass: the server reports how many requests still wait, and those it dropped.
  function take(payload, polled = false) {
    if (payload?.format !== VALUES_FORMAT) return;
    const held = values?.payload?.journal;
    const { journal } = payload;
    if (held && journal && held.id !== journal.id) {
      // Another journal's seqs mean nothing to this history, and every drop in it is news.
      history = history.filter((entry) => entry.seq === null);
      seenSeq = 0;
    }
    values = indexValues(payload);
    seenSeq ??= journal?.seq ?? null;
    generation += 1;
    settle(journal, polled);
  }

  // Only a poll (`polled`) starts the asking, so that asks the server cannot answer yet do not set each other off.
  function settle(journal, polled) {
    const dropped = new Map((journal?.dropped ?? []).map((one) => [one.pending, one]));
    for (const entry of [...history].reverse()) {
      if (entry.waiting && dropped.has(entry.seq)) drop(entry, dropped.get(entry.seq));
      else if (entry.undoSeq !== null && dropped.has(entry.undoSeq)) restore(entry, refusalWords(model(), { ...dropped.get(entry.undoSeq), message: dropped.get(entry.undoSeq).reason }));
    }
    if (journal?.pending !== 0) return;
    for (const [key, edit] of edits) if (edit.state === 'waiting') edits.delete(key);
    for (const entry of [...history].reverse()) {
      if (entry.undoSeq !== null) {
        entry.undoSeq = null;
        enqueue({ kind: 'undo', entry });
      } else if (entry.waiting && entry.edit) {
        entry.waiting = false;
        entry.edit.state = 'done';
      } else if (polled && entry.waiting && !entry.undoing && !entry.asking) {
        entry.asking = true;
        enqueue({ kind: 'ask', entry });
      }
    }
  }

  // Take off a change that was dropped when a pass ended, and hand an answer back unless it is being undone.
  function drop(entry, { reason, pairs }) {
    forget(entry);
    const { answer: one } = entry;
    if (!one) return;
    release(one);
    unwind(entry);
    if (!one.cancelled) refuse(one, answerRefusal(model(), values, one, { pairs, message: reason }), isContact({ pairs }));
  }

  // An undo that failed leaves its change in the history, to be undone again, and calls off the undos of older changes that are still in the queue.
  function restore(entry, text) {
    const queued = new Set(queue.filter((item) => item.kind === 'undo').map((item) => item.entry));
    const back = history.slice(0, history.indexOf(entry) + 1).filter((one) => one === entry || queued.has(one));
    queue = queue.filter((item) => item.kind !== 'undo' || !back.includes(item.entry));
    for (const one of back) {
      one.undoing = false;
      one.undoSeq = null;
      if (!one.answer) continue;
      one.answer.cancelled = false;
      on.restored(one.answer);
    }
    const what = entry.answer ? `The answer to ${entry.answer.name} is not undone: ` : '';
    on.toast(`${what}${text.split('\n')[0]}${back.length > 1 ? ' The older changes were left alone too.' : ''}`);
    if (entry.edit) on.message(entry.edit.scope, { level: 'error', text });
  }

  function refuse(answer, text, contact = false) {
    on.refused(answer, text, contact);
    on.toast(`${answer.name}: ${text.split('\n')[0]}`);
  }

  function newEntry(key, edit, one) {
    return { key, edit, answer: one, approval: null, along: null, seq: null, waiting: false, asking: false, undoing: false, undoSeq: null, unsure: false };
  }

  // Send the changes of the grid's that still wait for another press, so that a newer change does not reach the server before them.
  function flush() {
    for (const { key, edit } of history) {
      if (edit?.state !== 'local' || !timers.has(key)) continue;
      clearTimeout(timers.get(key));
      timers.delete(key);
      enqueue({ kind: 'set', key });
    }
  }

  // Set `scope` to `by` (null drops its record) and, when given, its note, in the drawings at once, and send it once no press has come for `coalesce` ms, or at once with `now`.
  function change(scope, by, { why = undefined, now = false, quiet = false } = {}) {
    const previous = edits.get(scope.key);
    const local = previous?.state === 'local';
    let keptWhy = why !== undefined ? why : local ? previous.why : undefined;
    if (by === null) keptWhy = undefined;
    if (local) {
      forget(previous.entry);
      queue = queue.filter((item) => item.kind !== 'set' || item.key !== scope.key);
    }
    clearTimeout(timers.get(scope.key));
    timers.delete(scope.key);
    if (now) flush();
    count += 1;
    const edit = { scope, by, why: keptWhy, state: 'local', order: count, over: local ? previous.over : (previous ?? null), entry: null };
    edit.entry = newEntry(scope.key, edit, null);
    history = [...history, edit.entry];
    edits.set(scope.key, edit);
    const send = () => {
      timers.delete(scope.key);
      enqueue({ kind: 'set', key: scope.key });
    };
    if (now) send();
    else timers.set(scope.key, setTimeout(send, coalesce));
    on.say(`${scope.lead} | ${scope.follow}: ${by === null ? 'its own value dropped' : signed(by)}`);
    if (!quiet) on.change();
  }

  // Take one of a panel's answers and return it: `{name, ids, from, by, keep}` as `answerBody` has them, and whatever else its owner wants back with it. `keeping` of a pair is then whether the answer records its value as meant.
  function answer(asked) {
    flush();
    count += 1;
    const one = { ...asked, order: count, state: 'local', cancelled: false, sent: null };
    const entry = newEntry(null, null, one);
    history = [...history, entry];
    for (const id of one.ids) answered.set(id, one);
    enqueue({ kind: 'answer', answer: one, entry });
    return one;
  }

  // Approve changes, or take approvals off: `{name, pairs, approved, before}`, `pairs` being `{id, was, by}` each and `before` each one's approval until now by its id, for the undo. With `along`, the answer it goes with, it has no undo of its own, and there is none to make once that answer is refused.
  function approve(asked, { along = null } = {}) {
    flush();
    const one = { ...asked };
    if (along) {
      const entry = history.find((candidate) => candidate.answer === along);
      if (!entry) return;
      entry.along = one;
    } else {
      const entry = newEntry(null, null, null);
      entry.approval = one;
      history = [...history, entry];
    }
    sendOff(one);
  }

  // Put an approval in the queue, and show it as made.
  function sendOff(one) {
    count += 1;
    one.order = count;
    for (const { id, was, by } of one.pairs) approving.set(id, { order: count, approval: one.approved ? { was, by } : null });
    enqueue({ kind: 'approve', approval: one });
    on.change();
  }

  // Put each pair's approval back as it was before `one`: by dropping that while it has not been sent, and otherwise by sending what does it for `pairs`. An approval over another accepted value than this one's can never hold again and the server takes none, so a pair that had one goes without.
  function takeBack(one, pairs = one.pairs) {
    if (queue.some((item) => item.approval === one)) {
      queue = queue.filter((item) => item.approval !== one);
      for (const { id } of one.pairs) {
        if (approving.get(id)?.order !== one.order) continue;
        const older = [current, ...queue].map((item) => item?.approval).findLast((other) => other?.pairs.some((pair) => pair.id === id));
        if (older) approving.set(id, { order: older.order, approval: older.approved ? older.pairs.find((pair) => pair.id === id) : null });
        else approving.delete(id);
      }
      on.change();
      return;
    }
    const had = pairs.filter(({ id, was }) => one.before.get(id)?.was === was);
    const lacked = pairs.filter((pair) => !had.includes(pair));
    if (had.length > 0) sendOff({ name: one.name, pairs: had.map(({ id }) => ({ id, was: one.before.get(id).was, by: one.before.get(id).by })), approved: true, before: new Map() });
    if (lacked.length > 0) sendOff({ name: one.name, pairs: lacked, approved: false, before: new Map() });
  }

  // Take back the approval that went with an answer that does not stand.
  function unwind(entry) {
    const { along } = entry;
    entry.along = null;
    if (along) takeBack(along);
  }

  function enqueue(item) {
    queue.push(item);
    pump();
  }

  async function pump() {
    if (current) return;
    current = queue.shift() ?? null;
    if (!current) return;
    generation += 1;
    try {
      if (current.kind === 'undo') await sendUndo(current.entry);
      else if (current.kind === 'answer') await sendAnswer(current);
      else if (current.kind === 'ask') await sendAsk(current.entry);
      else if (current.kind === 'apart') await sendApart(current.body);
      else if (current.kind === 'approve') await sendApprove(current);
      else await sendSet(current.key);
    } finally {
      current = null;
      generation += 1;
      on.change();
      pump();
    }
  }

  // Give a change's history entry the seq of the server's reply, once its values are taken (a journal begun by this change is another one than the history's), or take the entry off when the server wrote nothing.
  function record(entry, status, reply) {
    const [taken] = historyAfterReply([], status, reply, entry.key);
    entry.seq = taken?.seq ?? null;
    entry.waiting = taken?.waiting ?? false;
    if (!taken) forget(entry);
  }

  // Send a scope's change. A conflict whose reply carries the block as it stands (a drain moved it since the view's last poll) is sent once more against that block; only a second conflict is shown.
  async function sendSet(key) {
    const edit = edits.get(key);
    if (!edit || edit.state !== 'local') return;
    edit.state = 'sending';
    let status;
    let reply;
    for (let retried = false; ; retried = true) {
      ({ status, reply } = await post('kern', { sets: [deltaSet(values, edit.scope, edit.by, edit.why)] }));
      if (!resendAfter(status, reply, retried) || edits.get(key) !== edit) break;
      take(reply?.values);
    }
    take(reply?.values);
    record(edit.entry, status, reply);
    const last = edits.get(key) === edit;
    edit.state = status === 202 ? 'waiting' : 'done';
    if (last && status !== 202) edits.delete(key);
    if (status === 200) {
      const text = appliedNote(reply.changes ?? [], edit.by);
      on.message(edit.scope, text === '' ? null : { level: 'info', text });
    } else if (status === 202) {
      on.message(edit.scope, { level: 'warn', text: reply?.message ?? 'A cycle pass holds the runes; the change is written when it ends.' });
    } else {
      const text = refusalWords(model(), reply, status);
      on.message(edit.scope, { level: 'error', text });
      on.toast(text.split('\n')[0]);
    }
  }

  // Send a request the server takes once however often it comes, again while no reply comes.
  async function persist(url, body) {
    let got = await post(url, body);
    for (const ms of retries) {
      if (got.status !== 0) break;
      await wait(ms);
      got = await post(url, body);
    }
    return got;
  }

  async function sendAnswer({ answer: one, entry }) {
    one.state = 'sending';
    const { body, refusal } = answerBody(model(), values, one);
    let status = 0;
    let reply = { message: refusal };
    if (body) {
      one.sent = { id: newId(), ...body };
      ({ status, reply } = await persist('kern/answer', one.sent));
    }
    take(reply?.values);
    record(entry, status, reply);
    one.state = status === 202 ? 'waiting' : 'done';
    if (status !== 202) release(one);
    if (status === 200 || status === 202) return;
    unwind(entry);
    if (one.cancelled) return;
    if (body && status === 0) refuse(one, 'The server has not answered, so whether this was written is not known. The card shows the last values it gave.');
    else refuse(one, answerRefusal(model(), values, one, reply, status), isContact(reply));
  }

  // Ask what came of an answer that waited for a pass, by sending it again under its `id`. Without a clear reply it goes on waiting, and the next poll that finds nothing waiting asks again.
  async function sendAsk(entry) {
    const { answer: one } = entry;
    if (!history.includes(entry) || entry.undoing) {
      entry.asking = false;
      return;
    }
    const { status, reply } = await post('kern/answer', one.sent);
    take(reply?.values);
    entry.asking = false;
    if (!history.includes(entry)) return;
    if (status === 200) {
      entry.waiting = false;
      one.state = 'done';
      release(one);
      if (reply?.status === 'applied' && !reply.undone) entry.seq = reply.seq;
      else if (!entry.undoing) forget(entry);
      if (reply?.undone || reply?.status === 'cancelled') unwind(entry);
    } else if (status === 409 && reply?.status === 'dropped') {
      drop(entry, { reason: reply.message, pairs: reply.pairs });
    }
  }

  // Ask the server to undo a change by its journal seq: one still waiting for a pass is cancelled, and a written one is reverted while it is the newest. A change the server wrote nothing for has nothing to undo. `unsure` is an undo that was sent before without its outcome being known: the server saying that nothing is left to undo then means that it was done.
  async function sendUndo(entry) {
    if (!history.includes(entry)) return;
    const { status, reply } = await persist('kern/undo', { undoes: entry.seq });
    const { answer: one, edit } = entry;
    if (status === 200) {
      forget(entry);
      if (one) release(one);
      else if (reply?.status === 'cancelled') {
        if (edits.get(entry.key) === edit) edits.delete(entry.key);
        on.message(edit.scope, null);
      }
    }
    take(reply?.values);
    if (status === 200) {
      unwind(entry);
      if (one) on.toast(`Undid the answer to ${one.name}`);
      else if (reply?.status === 'cancelled') on.toast('The change that was waiting for the pass is cancelled');
      else if (reply?.status === 'undone') on.toast(`Undid the last kern change (${reply.file})`);
      else on.toast(entry.unsure ? 'Undid the last kern change' : (reply?.message ?? 'Nothing to undo'));
    } else if (!history.includes(entry)) {
      // The journal was replaced meanwhile, and the change with it.
    } else if (status === 202) {
      entry.undoSeq = reply.seq;
      entry.unsure = true;
      on.toast('The undo waits for the cycle pass to end');
    } else if (status === 0) {
      entry.unsure = true;
      restore(entry, 'The server has not answered, so whether this was undone is not known. Undo again to find out.');
    } else {
      restore(entry, refusalWords(model(), reply, status));
    }
  }

  async function sendApart(body) {
    const { status, reply } = await post('kern/apart', body);
    take(reply?.values);
    if (status === 200) {
      const pairs = reply.pairs?.length ?? 0;
      on.say(`${pairs} facing pair${pairs === 1 ? '' : 's'} ${body.apart ? 'marked apart' : 'no longer marked apart'}`);
    } else {
      on.toast(refusalText(reply, status).split('\n')[0]);
    }
  }

  // Send an approval, which the server takes the same however often it comes. One it does not take leaves the pairs as the server has them.
  async function sendApprove({ approval: one }) {
    const { doc } = model();
    const known = one.pairs.filter(({ id }) => doc.pairs[id] !== undefined);
    const pairs = known.map(({ id, was, by }) => ({ lead: doc.sides[doc.pairs[id].lead].name, follow: doc.sides[doc.pairs[id].follow].name, ...(one.approved && { was, by }) }));
    const { status, reply } = pairs.length > 0 ? await persist('kern/approve', { pairs, approved: one.approved }) : { status: 200, reply: null };
    take(reply?.values);
    for (const [id, held] of approving) if (held.order === one.order) approving.delete(id);
    if (status === 200) return;
    history = history.filter((entry) => entry.approval !== one);
    on.toast(`${one.name}: ${status === 0 ? 'the server has not answered, so whether this approval, or its undo, was written is not known' : refusalText(reply, status).split('\n')[0]}`);
  }

  // Undo an approval, or the taking off of one.
  function undoApproval(entry) {
    const { approval: one } = entry;
    forget(entry);
    on.unapproved(one);
    // A newer value whose undo is on its way puts back, once it lands, the approval it took the place of. That is this one, so what it puts back is what was there before this one.
    const left = one.pairs.filter(({ id }) => {
      const newer = history.find((candidate) => candidate.undoing && candidate.along?.before.has(id));
      newer?.along.before.set(id, one.before.get(id) ?? null);
      return !newer;
    });
    takeBack(one, left);
  }

  // Undo the newest change of this tab's that is left and not being undone.
  function undo() {
    const entry = history.findLast((one) => !one.undoing);
    if (!entry) {
      on.toast('Nothing this tab changed is left to undo');
      return;
    }
    const { edit, answer: one } = entry;
    if (entry.approval) {
      undoApproval(entry);
      return;
    }
    if (edit?.state === 'local') {
      forget(entry);
      clearTimeout(timers.get(entry.key));
      timers.delete(entry.key);
      if (edit.over?.state === 'sending' || edit.over?.state === 'waiting') edits.set(entry.key, edit.over);
      else edits.delete(entry.key);
      on.say('The change was dropped before it was written.');
      on.change();
      return;
    }
    if (one) {
      one.cancelled = true;
      on.undone(one);
      if (one.state === 'local') {
        queue = queue.filter((item) => item.answer !== one);
        forget(entry);
        release(one);
        unwind(entry);
        on.change();
        return;
      }
    }
    entry.undoing = true;
    enqueue({ kind: 'undo', entry });
    on.change();
  }

  // What to hand `receive` with the answer of a poll asked for at this point.
  function asked() {
    return generation;
  }

  // Take the answer of a poll (`{ok, status, body, error}`) asked for at `since`: its `error`, or whether it is `stale` and left alone, since something was sent or came back in the meantime.
  function receive(fetched, since) {
    const after = valuesAfterFetch(values, fetched);
    if (after.error) {
      values ??= after.values;
      return { error: after.error, stale: false };
    }
    if (current || since !== generation || staleAnswer(values?.payload?.journal, fetched.body.journal)) return { error: null, stale: true };
    take(fetched.body, true);
    return { error: null, stale: false };
  }

  // Move the answers on their way to the pairs of a new inventory, whose numbers differ: `before` is the model they were made over. A pair the new one lacks is left out of what shows.
  function rebase(before) {
    const moved = (id) => model().pairByKey.get(before.pairKeys[id]);
    const kept = (id) => moved(id) !== undefined;
    answered.clear();
    for (const { answer: one } of history) {
      if (!one || one.state === 'done') continue;
      one.from = new Map([...one.from].filter(([id]) => kept(id)).map(([id, by]) => [moved(id), by]));
      one.keep = one.keep.filter(({ id }) => kept(id)).map((entry) => ({ ...entry, id: moved(entry.id) }));
      one.ids = one.ids.filter(kept).map(moved);
      for (const id of one.ids) answered.set(id, one);
    }
    const overlaid = [...approving].filter(([id]) => kept(id)).map(([id, held]) => [moved(id), held]);
    approving.clear();
    for (const [id, held] of overlaid) approving.set(id, held);
    const approvals = new Set([...history.flatMap((entry) => [entry.approval, entry.along]), ...queue.map((item) => item.approval), current?.approval].filter(Boolean));
    for (const one of approvals) {
      one.pairs = one.pairs.filter(({ id }) => kept(id)).map((pair) => ({ ...pair, id: moved(pair.id) }));
      one.before = new Map([...one.before].filter(([id]) => kept(id)).map(([id, held]) => [moved(id), held]));
    }
  }

  // How many changes and undos have no reply from the server yet, a set as the edit it sends. Asking what came of an answer changes nothing, so it is not one.
  function unsent() {
    const counts = (item) => item.kind !== 'set' && item.kind !== 'ask';
    let left = current && counts(current) ? 1 : 0;
    for (const edit of edits.values()) if (edit.state !== 'waiting') left += 1;
    for (const item of queue) if (counts(item)) left += 1;
    return left;
  }

  return {
    get values() {
      return values;
    },
    get seenSeq() {
      return seenSeq;
    },
    editFor: (scope) => edits.get(scope.key) ?? null,
    editOf,
    valueOf,
    lettersValueOf,
    keeping: (id) => Boolean(answered.get(id)?.keep.some((one) => one.id === id)),
    // Why pairs cannot take a value, or null when they can.
    refusal: (ids, by) => planWrites(model(), values, ids, by).refusal,
    change,
    answer,
    apart: (body) => enqueue({ kind: 'apart', body }),
    approve,
    approvalOf,
    undo,
    asked,
    receive,
    rebase,
    unsent,
    // Whether a request is on its way or about to go, so that leaving the page could lose a change.
    busy: () => Boolean(current) || queue.length > 0 || unsent() > 0,
  };
}
