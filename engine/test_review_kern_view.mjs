// What the kerning view sends and undoes (static/kern-writes.js), against the review server that engine/test_review_kern_view.py starts over a copy of the test alphabet and names in the environment: `KERN_SERVER`, its address; `KERN_PAIRS`, the build's facing pairs as `lead|follow` keys; `KERN_RUNE`, ·No's rune file; `KERN_ROUTES`, the server's source; and `KERN_HOLD`, a command that holds the cycle's pass lock until its input ends. ·No's ink touches ·Tea's at a kern of −2. Every test ends with the file as it began, and after the first that fails the rest are skipped, since what it left on the server would fail them.
import nodeTest from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, writeFileSync } from 'node:fs';
import { facingScope, indexInventory, liveValue } from './review/static/kern.js';
import { PAIR_REASONS, createKernWrites, refusalWords } from './review/static/kern-writes.js';

const { KERN_SERVER: SERVER, KERN_RUNE: RUNE } = process.env;
const HOLD = JSON.parse(process.env.KERN_HOLD);

const model = (() => {
  const doc = { runes: [], glyphs: [], sides: [], pairs: [], joined: [], texts: [], rune_pairs: [], configs: ['default'] };
  const at = (list, found, made) => {
    const index = list.findIndex(found);
    return index < 0 ? list.push(made) - 1 : index;
  };
  for (const key of JSON.parse(process.env.KERN_PAIRS)) {
    const [lead, follow] = key.split('|').map((name, index) => {
      const facing = index === 0 ? 'leading' : 'following';
      const runeName = name.split('[')[0];
      const rune = at(doc.runes, (one) => one.name === runeName, { name: runeName, label: runeName.replace('qs', '·'), letters: [] });
      return at(doc.sides, (one) => one.name === name && one.facing === facing, { name, facing, rune, stance: /\[(\w+)/u.exec(name)?.[1] ?? null });
    });
    const id = doc.pairs.push({ lead, follow, member: [0, 0], reach: ['word'], configs: [0] }) - 1;
    const runes = { lead: doc.sides[lead].rune, follow: doc.sides[follow].rune };
    const entry = at(doc.rune_pairs, (one) => one.lead === runes.lead && one.follow === runes.follow, { ...runes, pairs: [], joined: [], manual: [] });
    doc.rune_pairs[entry].pairs.push(id);
  }
  return indexInventory(doc);
})();
const [LOOP, FLIPPED] = ['qsNo[loop]|qsTea[full]', 'qsNo[flipped]|qsTea[half]'].map((key) => model.pairByKey.get(key));

async function request(url, options) {
  const response = await fetch(`${SERVER}/${url}`, options);
  return { ok: response.ok, status: response.status, body: await response.json() };
}

async function send(url, body) {
  const { status, body: reply } = await request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  return { status, reply };
}

const served = async () => (await request('kern')).body;
const kept = async () => (await served()).feed.kept.map((one) => [`${one.lead}|${one.follow}`, one.by, one.suggested]);

async function until(test, what) {
  for (const start = Date.now(); Date.now() - start < 60000; ) {
    if (await test()) return;
    await new Promise((done) => setTimeout(done, 25));
  }
  assert.fail(`waited too long for ${what}`);
}

// A tab of the view: its writes over the real server, with what it told the reader.
async function openTab({ post = send } = {}) {
  const told = { refused: [], undone: [], restored: [], unapproved: [], toasts: [], messages: [] };
  const on = {
    change() {},
    say() {},
    toast: (text) => told.toasts.push(text),
    message: (_scope, message) => message && told.messages.push(message.text),
    refused: (answer, text) => told.refused.push([answer.name, text]),
    undone: (answer) => told.undone.push(answer.name),
    restored: (answer) => told.restored.push(answer.name),
    unapproved: (approval) => told.unapproved.push(approval.name),
  };
  const writes = createKernWrites({ model: () => model, post, on, coalesce: 30, retries: [10, 10] });
  const tab = {
    writes,
    told,
    values: () => [LOOP, FLIPPED].map(writes.valueOf),
    live: () => [LOOP, FLIPPED].map((id) => liveValue(model, writes.values, id)),
    idle: () => until(() => !writes.busy(), 'the queue to empty'),
    poll: async () => {
      const asked = writes.asked();
      return writes.receive(await request('kern'), asked);
    },
    // Answer a card about `ids` as the feed does.
    answer: (name, ids, by, { from = ids.map(writes.valueOf), suggested = by } = {}) =>
      writes.answer({ name, ids, by, from: new Map(ids.map((id, at) => [id, from[at]])), keep: by === suggested ? [] : ids.map((id) => ({ id, by, suggested })) }),
    approvals: () => [LOOP, FLIPPED].map((id) => approvalIn(tab, id)),
    // Approve changes, or take approvals off, as the changes page does: `[id, was, by]` each. With `along` it goes with that answer.
    approve: (name, changes, { approved = true, along = null } = {}) =>
      writes.approve({ name, approved, pairs: changes.map(([id, was, by]) => ({ id, was, by })), before: new Map(changes.map(([id]) => [id, held(tab, id)])) }, { along }),
    step: (id, delta) => writes.change(facingScope(model, id), writes.valueOf(id) + delta),
  };
  await tab.poll();
  return tab;
}

// The tab's approval of a pair with those on their way applied, and its two values as text.
const held = ({ writes }, id) => writes.approvalOf(id, writes.values.payload.approved.pairs.find((one) => `${one.lead}|${one.follow}` === model.pairKeys[id]) ?? null);
const approvalIn = (tab, id) => {
  const one = held(tab, id);
  return one && `${one.was} to ${one.by}`;
};
const onServer = async () => (await served()).approved.pairs.map((one) => [`${one.lead}|${one.follow}`, one.was, one.by]);

let holder = null;

async function holdPass() {
  const child = spawn(HOLD[0], HOLD.slice(1), { stdio: ['pipe', 'pipe', 'inherit'] });
  holder = child;
  await once(child.stdout, 'data');
  return async () => {
    holder = null;
    child.stdin.end();
    await once(child, 'exit');
  };
}

const original = readFileSync(RUNE);
let failed = false;

async function releaseHolder() {
  if (!holder) return;
  const child = holder;
  holder = null;
  child.kill();
  await once(child, 'exit');
}

// A test between two looks at the server, which has to be as it was. Whatever fails, the pass lock is let go, and the tests after it are skipped.
function test(name, run) {
  nodeTest(name, async (t) => {
    if (failed) {
      t.skip('an earlier test failed');
      return;
    }
    failed = true;
    try {
      assert.deepEqual((await served()).live.values, []);
      await run(t);
      const { feed, approved } = await served();
      if (approved.pairs.length > 0) await send('kern/approve', { pairs: approved.pairs, approved: false });
      if (feed.kept.length > 0) await send('kern/feed', { pairs: feed.kept.map(({ lead, follow }) => ({ lead, follow })), kept: false });
      assert.ok(readFileSync(RUNE).equals(original), 'the test left the rune file changed');
      assert.equal(holder, null, 'the test left the pass lock held');
      failed = false;
    } finally {
      await releaseHolder();
    }
  });
}

test('every reason the server gives for a pair has a sentence', () => {
  const given = [...readFileSync(process.env.KERN_ROUTES, 'utf8').matchAll(/_why_pairs\(\s*"(\w+)"/gu)].map((found) => found[1]);
  assert.deepEqual([...new Set(given)].sort(), Object.keys(PAIR_REASONS).sort());
  for (const reason of given) {
    const text = refusalWords(model, { message: 'raw', issues: [['E-CONTACT', 'raw']], pairs: [{ lead: 'qsNo[loop]', follow: 'qsTea[full]', reason }] }, 422);
    assert.match(text, /·No\[loop\] \| ·Tea\[full\].*nothing was written\.$/u);
  }
  assert.match(refusalWords(model, { pairs: [{ lead: 'qsNo[gone]', follow: 'qsTea', reason: 'unknown' }] }), /no ·No \| ·Tea,/u);
});

test('ink that would touch across a letter names the letters that meet', () => {
  const told = (text) => refusalWords(model, { message: 'raw', issues: [['E-CONTACT', text]], pairs: [{ lead: 'qsNo[loop]', follow: 'qsTea[full]', reason: 'contact' }] }, 422);
  assert.equal(
    told('[contact:x]: qsTea.half.ex-y0 + qsNo.loop.en-y0 + qsTea.full: a kern of -2 makes the outer two touch at rows [7], pixel edges shared: 1'),
    '·Tea would touch ·Tea in ·Tea·No·Tea, so nothing was written.',
  );
  assert.match(told('[contact:x]: qsNo.loop + qsTea.full: a kern of -2 makes them touch'), /^The ink would touch or overlap in ·No\[loop\]/u);
});

test('an answer about two shapes is one request, one step of the journal and one undo', async () => {
  const urls = [];
  const tab = await openTab({ post: (url, body) => (urls.push(url), send(url, body)) });
  const { seq } = tab.writes.values.payload.journal;
  tab.answer('both', [LOOP, FLIPPED], -1);
  assert.deepEqual([tab.values(), tab.live()], [[-1, -1], [0, 0]], 'the drawings show it before the server has it');
  await tab.idle();
  assert.deepEqual([tab.live(), urls, tab.writes.values.payload.journal.seq], [[-1, -1], ['kern/answer'], seq + 1]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.undone, tab.told.refused], [[0, 0], ['both'], []]);
});

test('a value kept is undone like any other answer, in order', async () => {
  const tab = await openTab();
  tab.answer('kept', [LOOP], 0, { suggested: -1 });
  assert.equal(tab.writes.keeping(LOOP), true);
  tab.answer('matched', [FLIPPED], -1);
  await tab.idle();
  assert.deepEqual(await kept(), [['qsNo[loop]|qsTea[full]', 0, -1]]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), (await kept()).length], [[0, 0], 1]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual(await kept(), []);
});

test('three quick undos take back three answers, sent or not', async () => {
  const tab = await openTab();
  tab.answer('one', [LOOP], -1);
  await tab.idle();
  tab.answer('two', [FLIPPED], -1);
  tab.answer('three', [LOOP], 1);
  for (let press = 0; press < 3; press += 1) tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.values(), tab.told.undone], [[0, 0], [0, 0], ['three', 'two', 'one']]);
  tab.writes.undo();
  assert.equal(tab.told.toasts.at(-1), 'Nothing this tab changed is left to undo');
});

test('an answer the server refuses changes nothing, and leaves no step to undo', async () => {
  const tab = await openTab();
  tab.answer('touching', [LOOP, FLIPPED], -2);
  await tab.idle();
  assert.deepEqual([tab.values(), tab.told.refused], [[0, 0], [['touching', 'The ink would touch or overlap in ·No[flipped] | ·Tea[half], ·No[loop] | ·Tea[full], so nothing was written.']]]);
  tab.writes.undo();
  assert.deepEqual(tab.told.undone, []);
});

test('an answer made on a value another tab has changed is refused with the new value, and not sent again', async () => {
  const [one, two] = [await openTab(), await openTab()];
  one.answer('first', [LOOP], -1);
  await one.idle();
  two.answer('second', [LOOP, FLIPPED], 1);
  await two.idle();
  assert.deepEqual(two.values(), [-1, 0]);
  assert.deepEqual(two.told.refused, [['second', '·No[loop] | ·Tea[full] changed to −1 before the answer reached the server, so nothing was written.']]);
  two.answer('kept', [LOOP], 0, { from: [0], suggested: 1 });
  await two.idle();
  assert.deepEqual([two.told.refused.at(-1)[0], await kept()], ['kept', []], 'a value is kept only while it is the one the card showed');
  one.writes.undo();
  await one.idle();
});

test('an undo is refused once another tab has made a newer change', async () => {
  const [one, two] = [await openTab(), await openTab()];
  one.answer('first', [LOOP], -1);
  await one.idle();
  await two.poll();
  two.answer('second', [FLIPPED], -1);
  await two.idle();
  one.writes.undo();
  await one.idle();
  assert.deepEqual([one.live(), one.told.restored], [[-1, -1], ['first']]);
  two.writes.undo();
  await two.idle();
  one.writes.undo();
  await one.idle();
  assert.deepEqual([one.live(), one.told.toasts.at(-1)], [[0, 0], 'Undid the answer to first']);
});

test('a reply that is lost is asked for again under the same id, and the answer is written once', async () => {
  let lost = 2;
  const tab = await openTab({
    post: async (url, body) => {
      const got = await send(url, body);
      return url === 'kern/answer' && lost-- > 0 ? { status: 0, reply: { message: 'The server did not answer.' } } : got;
    },
  });
  const { seq } = tab.writes.values.payload.journal;
  tab.answer('lost', [LOOP], -1);
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.refused, tab.writes.values.payload.journal.seq], [[-1, 0], [], seq + 1]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual(tab.live(), [0, 0]);
});

test('an answer whose replies are all lost is not said to be unwritten, and the next poll shows what became of it', async () => {
  const tab = await openTab({
    post: async (url, body) => {
      const got = await send(url, body);
      return url === 'kern/answer' ? { status: 0, reply: { message: 'The server did not answer.' } } : got;
    },
  });
  tab.answer('lost', [LOOP], -1);
  await tab.idle();
  assert.match(tab.told.refused[0][1], /is not known/);
  await tab.poll();
  assert.deepEqual(tab.live(), [-1, 0]);
  assert.equal((await send('kern/undo', { undoes: tab.writes.values.payload.journal.seq })).status, 200);
});

test('an answer made during a pass shows until the pass ends, and is then the server’s', async () => {
  const tab = await openTab();
  const release = await holdPass();
  tab.answer('waiting', [LOOP], -1, { suggested: -2 });
  await tab.idle();
  await tab.poll();
  assert.deepEqual([tab.values(), tab.live(), tab.writes.keeping(LOOP)], [[-1, 0], [0, 0], true]);
  await release();
  await until(async () => (await tab.poll(), tab.live()[0] === -1), 'the answer to be written');
  await tab.idle();
  assert.deepEqual([tab.writes.keeping(LOOP), await kept()], [false, [['qsNo[loop]|qsTea[full]', -1, -2]]]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), await kept()], [[0, 0], []]);
});

test('an answer that waits for a pass can be undone before it is written', async () => {
  const tab = await openTab();
  const release = await holdPass();
  tab.answer('waiting', [LOOP], -1);
  await tab.idle();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.values(), tab.writes.values.payload.journal.pending], [[0, 0], 0]);
  await release();
});

test('an answer dropped when the pass ends comes back with the value that stands', async () => {
  const tab = await openTab();
  const release = await holdPass();
  tab.answer('dropped', [LOOP], -1);
  await tab.idle();
  writeFileSync(RUNE, `${original}kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: 1}\n`);
  await release();
  await until(async () => (await tab.poll(), tab.told.refused.length > 0), 'the drop to be reported');
  assert.deepEqual([tab.values(), tab.told.refused], [[1, 0], [['dropped', 'The value changed to +1 before the answer reached the server, so nothing was written.']]]);
  tab.writes.undo();
  assert.deepEqual(tab.told.undone, [], 'there is nothing of it to undo');
  writeFileSync(RUNE, original);
});

test('ink that would touch when the pass ends is why an answer comes back, in plain words', async () => {
  const tab = await openTab();
  const release = await holdPass();
  tab.answer('touching', [LOOP], -2);
  await tab.idle();
  await release();
  await until(async () => (await tab.poll(), tab.told.refused.length > 0), 'the drop to be reported');
  assert.deepEqual([tab.values(), tab.told.refused], [[0, 0], [['touching', 'The ink would touch or overlap in ·No[loop] | ·Tea[full], so nothing was written.']]]);
});

test('a change of the grid’s that would make ink touch is refused in plain words', async () => {
  const tab = await openTab();
  tab.step(LOOP, -2);
  await tab.idle();
  assert.deepEqual([tab.values(), tab.told.messages], [[0, 0], ['The ink would touch or overlap in ·No[loop] | ·Tea[full], so nothing was written.']]);
});

test('a poll asked before a change was made does not put the old values back', async () => {
  const tab = await openTab();
  const asked = tab.writes.asked();
  const old = await request('kern');
  tab.answer('kept', [LOOP], 0, { suggested: -1 });
  assert.deepEqual(tab.writes.receive(old, asked), { error: null, stale: true });
  await tab.idle();
  assert.deepEqual(tab.writes.receive(old, asked), { error: null, stale: true });
  assert.equal(tab.writes.values.payload.feed.kept.length, 1);
  assert.deepEqual(await tab.poll(), { error: null, stale: false });
  tab.writes.undo();
  await tab.idle();
});

test('presses on a pair whose answer is still waiting add up', async () => {
  const tab = await openTab();
  const release = await holdPass();
  tab.answer('waiting', [LOOP], -1);
  await tab.idle();
  for (let press = 0; press < 3; press += 1) tab.step(LOOP, 1);
  assert.deepEqual(tab.values(), [2, 0]);
  await tab.idle();
  assert.deepEqual(tab.values(), [2, 0]);
  await release();
  await until(async () => (await tab.poll(), tab.live()[0] === 2), 'the presses to be written');
  tab.writes.undo();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual(tab.live(), [0, 0]);
});

// A tab whose undos fail while `broken` is set: `status` is what it is told, and `lands` is whether the server gets the request.
async function openBroken(status, { lands = false } = {}) {
  const link = { broken: true, undos: [] };
  link.tab = await openTab({
    post: async (url, body) => {
      if (url !== 'kern/undo') return send(url, body);
      link.undos.push(body.undoes);
      const got = link.broken && !lands ? null : await send(url, body);
      return link.broken ? { status, reply: { message: 'The write failed.' } } : got;
    },
  });
  return link;
}

for (const [status, what] of [[0, 'gets no reply'], [500, 'the server could not write']]) {
  test(`an undo that ${what} is left to undo again, with the older ones behind it, in order`, async () => {
    const link = await openBroken(status);
    const { tab } = link;
    tab.answer('one', [LOOP], -1);
    tab.answer('two', [FLIPPED], -1);
    tab.answer('three', [LOOP], 1);
    await tab.idle();
    for (let press = 0; press < 3; press += 1) tab.writes.undo();
    await tab.idle();
    assert.deepEqual([tab.live(), new Set(link.undos).size, [...tab.told.restored].sort()], [[1, -1], 1, ['one', 'three', 'two']]);
    link.broken = false;
    tab.writes.undo();
    await tab.idle();
    assert.deepEqual([tab.live(), tab.told.toasts.at(-1)], [[-1, -1], 'Undid the answer to three']);
    tab.writes.undo();
    tab.writes.undo();
    await tab.idle();
    assert.deepEqual([tab.live(), tab.told.undone.slice(-3)], [[0, 0], ['three', 'two', 'one']]);
  });
}

test('a change of the grid’s whose undo failed can be undone again', async () => {
  const link = await openBroken(500);
  link.tab.step(LOOP, -1);
  await link.tab.idle();
  link.tab.writes.undo();
  await link.tab.idle();
  assert.deepEqual([link.tab.live(), link.tab.told.messages.length], [[-1, 0], 1]);
  link.broken = false;
  link.tab.writes.undo();
  await link.tab.idle();
  assert.deepEqual(link.tab.live(), [0, 0]);
});

test('an undo whose reply is lost is asked about before anything is said, and undoes nothing older', async () => {
  let lost = 1;
  const tab = await openTab({
    post: async (url, body) => {
      const got = await send(url, body);
      return url === 'kern/undo' && lost-- > 0 ? { status: 0, reply: { message: 'The server did not answer.' } } : got;
    },
  });
  tab.answer('one', [LOOP], -1);
  tab.answer('two', [FLIPPED], -1);
  await tab.idle();
  const said = tab.told.toasts.length;
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.toasts.slice(said), tab.told.restored], [[-1, 0], ['Undid the answer to two'], []]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual(tab.live(), [0, 0]);
});

test('an undo whose replies are all lost is said to be unknown, and undoing again finds that it was done', async () => {
  const link = await openBroken(0, { lands: true });
  const { tab } = link;
  tab.answer('one', [LOOP], -1);
  tab.answer('two', [FLIPPED], -1);
  await tab.idle();
  tab.writes.undo();
  await tab.idle();
  assert.match(tab.told.toasts.at(-1), /is not known/);
  link.broken = false;
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.toasts.at(-1)], [[-1, 0], 'Undid the answer to two']);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual(tab.live(), [0, 0]);
});

test('an undo that waits for a pass is done when it ends, and stays undoable when it is dropped', async () => {
  const tab = await openTab();
  tab.answer('one', [LOOP], -1);
  await tab.idle();
  let release = await holdPass();
  tab.writes.undo();
  await tab.idle();
  const before = readFileSync(RUNE);
  writeFileSync(RUNE, String(before).replace('by: -1', 'by: 1'));
  await release();
  await until(async () => (await tab.poll(), tab.told.restored.length > 0), 'the drop to be reported');
  assert.deepEqual([tab.live(), tab.told.restored], [[1, 0], ['one']]);
  writeFileSync(RUNE, before);
  release = await holdPass();
  tab.writes.undo();
  await tab.idle();
  await release();
  await until(async () => (await tab.poll(), tab.live()[0] === 0), 'the undo to be written');
  await tab.idle();
  assert.equal(tab.told.toasts.at(-1), 'Undid the answer to one');
  tab.writes.undo();
  assert.equal(tab.told.toasts.at(-1), 'Nothing this tab changed is left to undo');
});

test('every answer dropped when a pass ends comes back, however many the journal lists', async () => {
  const tab = await openTab();
  const release = await holdPass();
  const names = Array.from({ length: 27 }, (_, at) => `answer ${at}`);
  for (const name of names) tab.answer(name, [LOOP], -1, { from: [0] });
  tab.answer('fits', [FLIPPED], -1);
  await tab.idle();
  assert.equal(tab.writes.values.payload.journal.pending, 28);
  writeFileSync(RUNE, `${original}kern:\n- {stance: loop, right: {family: qsTea, stance: full}, by: 1}\n`);
  await release();
  await until(async () => (await tab.poll(), tab.told.refused.length >= 27 && !tab.writes.busy()), 'every drop to be reported');
  assert.ok(tab.writes.values.payload.journal.dropped.length < 27, 'the journal lists fewer drops than there are');
  assert.deepEqual(tab.told.refused.map(([name]) => name).sort(), [...names].sort());
  assert.deepEqual(tab.values(), [1, -1]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.undone], [[1, 0], ['fits']]);
  tab.writes.undo();
  assert.equal(tab.told.toasts.at(-1), 'Nothing this tab changed is left to undo');
  writeFileSync(RUNE, original);
});

test('a change of the grid’s goes out before an answer made after it, so both can be undone', async () => {
  const tab = await openTab();
  tab.step(LOOP, -1);
  tab.answer('newer', [FLIPPED], -1);
  await tab.idle();
  assert.deepEqual(tab.live(), [-1, -1]);
  tab.writes.undo();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.restored], [[0, 0], []]);
});

test('an undo takes the newest change, whichever of the grid and the feed made it', async () => {
  const tab = await openTab();
  tab.answer('answered', [LOOP], -1);
  tab.step(FLIPPED, -1);
  await tab.idle();
  assert.deepEqual(tab.live(), [-1, -1]);
  tab.step(FLIPPED, 2);
  tab.writes.undo();
  assert.deepEqual(tab.values(), [-1, -1], 'a change not sent yet is dropped');
  tab.writes.undo();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.told.undone], [[0, 0], ['answered']]);
});

// The accepted build of these tests has loop ·No before full ·Tea at 1 and the other pair at 0, so loop ·No's value of 0 is a change from the start.
test('an approval shows before the server has it, changes no value, and is undone by the opposite request', async () => {
  const urls = [];
  const tab = await openTab({ post: (url, body) => (urls.push([url, body.approved]), send(url, body)) });
  tab.approve('one', [[LOOP, 1, 0]]);
  assert.deepEqual(tab.approvals(), ['1 to 0', null]);
  await tab.idle();
  assert.deepEqual([await onServer(), tab.approvals()], [[[model.pairKeys[LOOP], 1, 0]], ['1 to 0', null]]);
  tab.writes.undo();
  assert.deepEqual([tab.approvals(), tab.told.unapproved], [[null, null], ['one']]);
  await tab.idle();
  assert.deepEqual([await onServer(), urls, tab.live()], [[], [['kern/approve', true], ['kern/approve', false]], [0, 0]]);
});

test('undoing an approval, or the taking off of one, puts back what each pair had', async () => {
  const tab = await openTab();
  tab.approve('first', [[LOOP, 1, 0]]);
  tab.approve('both', [[LOOP, 1, -1], [FLIPPED, 0, -1]]);
  await tab.idle();
  assert.deepEqual(tab.approvals(), ['1 to -1', '0 to -1']);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.approvals(), await onServer()], [['1 to 0', null], [[model.pairKeys[LOOP], 1, 0]]]);
  tab.approve('off', [[LOOP, 1, 0]], { approved: false });
  await tab.idle();
  assert.deepEqual([tab.approvals(), await onServer()], [[null, null], []]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.approvals(), await onServer()], [['1 to 0', null], [[model.pairKeys[LOOP], 1, 0]]]);
});

test('an approval undone before it is sent is never sent', async () => {
  const urls = [];
  const tab = await openTab({ post: (url, body) => (urls.push(url), send(url, body)) });
  tab.answer('answered', [FLIPPED], -1);
  tab.approve('one', [[LOOP, 1, 0]]);
  tab.writes.undo();
  assert.deepEqual(tab.approvals(), [null, null]);
  await tab.idle();
  assert.deepEqual([urls, tab.live()], [['kern/answer'], [0, -1]]);
  tab.writes.undo();
  await tab.idle();
});

test('the approval that goes with a value is undone with it, back to the one before', async () => {
  const tab = await openTab();
  tab.approve('as it is', [[LOOP, 1, 0]]);
  const answer = tab.answer('tighter', [LOOP], -1);
  tab.approve('tighter', [[LOOP, 1, -1]], { along: answer });
  await tab.idle();
  assert.deepEqual([tab.live(), tab.approvals()], [[-1, 0], ['1 to -1', null]]);
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.approvals(), await onServer()], [[0, 0], ['1 to 0', null], [[model.pairKeys[LOOP], 1, 0]]]);
  assert.deepEqual([tab.told.undone, tab.told.unapproved], [['tighter'], []], 'it is one step of the history');
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([await onServer(), tab.told.unapproved], [[], ['as it is']]);
});

test('the approval of a value the server refuses goes with it', async () => {
  const tab = await openTab();
  const other = await openTab();
  other.answer('other', [LOOP], 2);
  await other.idle();
  const answer = tab.answer('late', [LOOP], -1);
  tab.approve('late', [[LOOP, 1, -1]], { along: answer });
  await tab.idle();
  assert.deepEqual([tab.told.refused.map(([name]) => name), tab.approvals(), await onServer()], [['late'], [null, null], []]);
  other.writes.undo();
  await other.idle();
});

test('an approval over another accepted value is refused, shows as the server has it, and leaves no step to undo', async () => {
  const tab = await openTab();
  tab.approve('stale', [[LOOP, 0, -1]]);
  await tab.idle();
  assert.deepEqual([tab.approvals(), await onServer()], [[null, null], []]);
  assert.match(tab.told.toasts[0], /^stale: .*the accepted build has qsNo\[loop\] \| qsTea\[full\] at 1, not 0/u);
  tab.writes.undo();
  assert.equal(tab.told.toasts.at(-1), 'Nothing this tab changed is left to undo');
});

test('a value and the approval before it, undone one right after the other, leave neither', async () => {
  const tab = await openTab();
  tab.approve('as it is', [[LOOP, 1, 0]]);
  tab.approve('tighter', [[LOOP, 1, -1]], { along: tab.answer('tighter', [LOOP], -1) });
  await tab.idle();
  tab.writes.undo();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.live(), tab.approvals(), await onServer()], [[0, 0], [null, null], []]);
});

test('the approval that goes with a value waiting for a pass is taken back with it', async () => {
  const tab = await openTab();
  tab.approve('as it is', [[LOOP, 1, 0]]);
  await tab.idle();
  const release = await holdPass();
  tab.approve('tighter', [[LOOP, 1, -1]], { along: tab.answer('tighter', [LOOP], -1) });
  await tab.idle();
  assert.deepEqual([tab.values(), tab.approvals()], [[-1, 0], ['1 to -1', null]]);
  tab.writes.undo();
  await tab.idle();
  await release();
  await until(async () => (await tab.poll(), tab.writes.values.payload.journal.pending === 0 && !tab.writes.busy()), 'the pass to end');
  assert.deepEqual([tab.live(), tab.approvals(), await onServer()], [[0, 0], ['1 to 0', null], [[model.pairKeys[LOOP], 1, 0]]]);
});

test('undoing an approval that took the place of one over another accepted value leaves the pair without any', async () => {
  const tab = await openTab();
  tab.writes.approve({ name: 'again', approved: true, pairs: [{ id: LOOP, was: 1, by: 0 }], before: new Map([[LOOP, { was: 5, by: 0 }]]) });
  await tab.idle();
  tab.writes.undo();
  await tab.idle();
  assert.deepEqual([tab.approvals(), await onServer(), tab.told.toasts], [[null, null], [], []]);
});
