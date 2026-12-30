import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { actionForKey, CHANGES_MAP, FEED_MAP, KEY_MAP, KERN_MAP, NEITHER_MENU_MAP, REJECT_MENU_MAP } from '../static/keyboard.js';

const EXPECTED = [
  ['a', 'skip'],
  ['s', 'reject'],
  ['d', 'either'],
  ['f', 'approve'],
  ['c', 'neither'],
  ['e', 'identical'],
  ['u', 'undo'],
  ['r', 'repeat'],
  ['n', 'note'],
  ['g', 'group-approve'],
  ['x', 'explain'],
  ['ArrowDown', 'next'],
  ['ArrowUp', 'prev'],
  ['k', 'next'],
  ['i', 'prev'],
  ['[', 'prev-class'],
  [']', 'next-class'],
  ['/', 'search'],
  ['?', 'help'],
  ['Backspace', 'clear-verdict'],
  ['Delete', 'clear-verdict'],
];

test('every planned binding dispatches its action', () => {
  for (const [key, action] of EXPECTED) {
    assert.equal(actionForKey(key), action, `key ${key}`);
  }
});

test('the key map carries no extra bindings beyond the plan', () => {
  assert.equal(KEY_MAP.size, EXPECTED.length + 1);
  assert.equal(KEY_MAP.get('Escape'), 'escape');
});

test('verdict keys are suppressed while typing in an input', () => {
  for (const [key] of EXPECTED) {
    assert.equal(actionForKey(key, { inInput: true }), null, `key ${key}`);
  }
});

test('Escape works even inside an input', () => {
  assert.equal(actionForKey('Escape', { inInput: true }), 'escape');
});

test('modified keys never dispatch', () => {
  assert.equal(actionForKey('a', { modified: true }), null);
  assert.equal(actionForKey(']', { modified: true }), null);
});

test('with an overlay open only help and escape act', () => {
  assert.equal(actionForKey('a', { overlayOpen: true }), null);
  assert.equal(actionForKey('?', { overlayOpen: true }), 'help');
  assert.equal(actionForKey('Escape', { overlayOpen: true }), 'escape');
});

test('unbound keys return null', () => {
  assert.equal(actionForKey('z'), null);
  assert.equal(actionForKey('Enter'), null);
});

test('slash focuses search, but types literally inside an input and yields to an open overlay', () => {
  assert.equal(actionForKey('/'), 'search');
  assert.equal(actionForKey('/', { inInput: true }), null);
  assert.equal(actionForKey('/', { overlayOpen: true }), null);
});

test('the retired j verdict key stays unbound; k is now a navigation alias', () => {
  assert.equal(actionForKey('j'), null);
  assert.equal(KEY_MAP.has('j'), false);
  assert.equal(actionForKey('k'), 'next');
  assert.equal(KEY_MAP.get('k'), 'next');
});

test('i and k mirror the arrow keys', () => {
  assert.equal(actionForKey('i'), actionForKey('ArrowUp'));
  assert.equal(actionForKey('k'), actionForKey('ArrowDown'));
  assert.equal(actionForKey('i', { inInput: true }), null);
  assert.equal(actionForKey('k', { inInput: true }), null);
  assert.equal(actionForKey('i', { overlayOpen: true }), null);
  assert.equal(actionForKey('k', { overlayOpen: true }), null);
});

test('while the reject menu is open, s/a/f/x/Escape map to the menu actions', () => {
  assert.equal(actionForKey('s', { rejectMenuOpen: true }), 'reject-no-comment');
  assert.equal(actionForKey('a', { rejectMenuOpen: true }), 'reject-old-way');
  assert.equal(actionForKey('f', { rejectMenuOpen: true }), 'reject-new-broken');
  assert.equal(actionForKey('x', { rejectMenuOpen: true }), 'reject-comment');
  assert.equal(actionForKey('z', { rejectMenuOpen: true }), 'reject-worse-extension');
  assert.equal(actionForKey('Escape', { rejectMenuOpen: true }), 'reject-cancel');
});

test('while the reject menu is open, every other key is suppressed', () => {
  for (const key of ['d', 'c', 'e', 'u', 'n', 'g', 'ArrowDown', 'ArrowUp', 'i', 'k', '[', ']', '?', 'q', 'Enter']) {
    assert.equal(actionForKey(key, { rejectMenuOpen: true }), null, `key ${key}`);
  }
});

test('while the neither menu is open, c/x/Escape map to the menu actions', () => {
  assert.equal(actionForKey('c', { neitherMenuOpen: true }), 'neither-no-comment');
  assert.equal(actionForKey('x', { neitherMenuOpen: true }), 'neither-comment');
  assert.equal(actionForKey('Escape', { neitherMenuOpen: true }), 'neither-cancel');
});

test('while the neither menu is open, every other key is suppressed', () => {
  for (const key of ['a', 's', 'd', 'f', 'e', 'z', 'u', 'n', 'g', 'ArrowDown', 'ArrowUp', 'i', 'k', '[', ']', '?', 'q', 'Enter']) {
    assert.equal(actionForKey(key, { neitherMenuOpen: true }), null, `key ${key}`);
  }
});

test('neither-menu choices respect input focus and modifiers, but Escape still cancels', () => {
  assert.equal(actionForKey('c', { neitherMenuOpen: true, inInput: true }), null);
  assert.equal(actionForKey('x', { neitherMenuOpen: true, modified: true }), null);
  assert.equal(actionForKey('Escape', { neitherMenuOpen: true, inInput: true }), 'neither-cancel');
});

test('Enter in the note input saves and advances; Enter elsewhere stays inert', () => {
  assert.equal(actionForKey('Enter', { inInput: true, noteInput: true }), 'note-advance');
  assert.equal(actionForKey('Enter', { inInput: true, noteInput: true, shift: true }), 'note-stay');
  assert.equal(actionForKey('Enter', { inInput: true }), null);
  assert.equal(actionForKey('Enter', {}), null);
  assert.equal(actionForKey('Enter', { inInput: true, noteInput: true, modified: true }), null);
  assert.equal(actionForKey('Enter', { rejectMenuOpen: true, noteInput: true }), null);
});

test('reject-menu choices respect input focus and modifiers, but Escape still cancels', () => {
  assert.equal(actionForKey('s', { rejectMenuOpen: true, inInput: true }), null);
  assert.equal(actionForKey('a', { rejectMenuOpen: true, modified: true }), null);
  assert.equal(actionForKey('Escape', { rejectMenuOpen: true, inInput: true }), 'reject-cancel');
});

test('while the reject menu is open, an unmapped digit picks a recent reject note', () => {
  assert.equal(actionForKey('1', { rejectMenuOpen: true }), 'reject-recent-1');
  assert.equal(actionForKey('7', { rejectMenuOpen: true }), 'reject-recent-7');
  assert.equal(actionForKey('9', { rejectMenuOpen: true }), 'reject-recent-9');
});

test('while the neither menu is open, an unmapped digit picks a recent neither note', () => {
  assert.equal(actionForKey('1', { neitherMenuOpen: true }), 'neither-recent-1');
  assert.equal(actionForKey('4', { neitherMenuOpen: true }), 'neither-recent-4');
  assert.equal(actionForKey('9', { neitherMenuOpen: true }), 'neither-recent-9');
});

test('the zero key selects the tenth recent note in either menu', () => {
  assert.equal(actionForKey('0', { rejectMenuOpen: true }), 'reject-recent-0');
  assert.equal(actionForKey('0', { neitherMenuOpen: true }), 'neither-recent-0');
});

test('menu digit shortcuts are suppressed under modifiers or input focus', () => {
  assert.equal(actionForKey('1', { rejectMenuOpen: true, modified: true }), null);
  assert.equal(actionForKey('1', { rejectMenuOpen: true, inInput: true }), null);
  assert.equal(actionForKey('0', { neitherMenuOpen: true, modified: true }), null);
  assert.equal(actionForKey('0', { neitherMenuOpen: true, inInput: true }), null);
});

test('digits stay unbound when no menu is open', () => {
  for (const key of ['0', '1', '5', '9']) {
    assert.equal(actionForKey(key), null, `key ${key}`);
    assert.equal(actionForKey(key, { overlayOpen: true }), null, `key ${key}`);
  }
});

const KERN_ANYWHERE = [
  ['e', 'kern-up'],
  ['s', 'kern-left'],
  ['d', 'kern-down'],
  ['f', 'kern-right'],
  ['w', 'kern-prev-split'],
  ['r', 'kern-next-split'],
  ['g', 'kern-section'],
  ['i', 'kern-prev-pair'],
  ['k', 'kern-next-pair'],
  ['j', 'kern-tighten'],
  ['l', 'kern-loosen'],
  ['0', 'kern-drop'],
  ['n', 'kern-note'],
  ['u', 'kern-undo'],
  ['y', 'kern-take'],
  ['m', 'kern-give'],
  ['p', 'kern-apart'],
  ['o', 'kern-compare'],
  ['-', 'kern-letters-tighten'],
  ['=', 'kern-letters-loosen'],
  ['+', 'kern-letters-loosen'],
  [']', 'kern-next-listed'],
  ['[', 'kern-prev-listed'],
  ['/', 'kern-jump'],
  ['q', 'kern-feed'],
  ['b', 'kern-changes'],
  ['?', 'help'],
];

test('the kerning view binds exactly its planned keys', () => {
  assert.deepEqual([...KERN_MAP], KERN_ANYWHERE);
  for (const [key, action] of KERN_ANYWHERE) assert.equal(actionForKey(key, { view: 'kern' }), action, key);
});

test('the kerning view leaves the arrow keys and Enter to the browser, and the keys it gave up do nothing', () => {
  for (const key of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Enter', 't', 'v', 'a', 'c', 'h', ';', ',']) assert.equal(actionForKey(key, { view: 'kern' }), null, key);
  assert.equal(actionForKey('r', { view: 'kern' }), 'kern-next-split');
  assert.equal(actionForKey('r'), 'repeat');
  assert.equal(actionForKey(']', { view: 'kern' }), 'kern-next-listed');
  assert.equal(actionForKey(']'), 'next-class');
  assert.equal(actionForKey('-', { view: 'kern', inInput: true }), null);
  assert.equal(actionForKey('j', { view: 'kern', inInput: true }), null);
});

const FEED_KEYS = [
  ['f', 'kern-feed-match'],
  ['d', 'kern-feed-keep'],
  ['m', 'kern-feed-others'],
  ['j', 'kern-feed-tighter'],
  ['l', 'kern-feed-looser'],
  ['a', 'kern-feed-skip'],
  ['u', 'kern-undo'],
  ['q', 'kern-feed-grid'],
  ['b', 'kern-changes'],
  ...['1', '2', '3', '4', '5', '6', '7', '8', '9'].map((key) => [key, `kern-feed-pair-${key}`]),
  ['ArrowRight', 'kern-feed-item-next'],
  ['ArrowLeft', 'kern-feed-item-prev'],
  ['(', 'kern-feed-part-1'],
  [')', 'kern-feed-part-2'],
  ['x', 'kern-feed-all'],
  ['/', 'kern-jump'],
  ['?', 'help'],
];

test('the kerning feed binds exactly its planned keys, and they yield to a field, a modifier and an open overlay', () => {
  assert.deepEqual([...FEED_MAP], FEED_KEYS);
  for (const [key, action] of FEED_KEYS) {
    assert.equal(actionForKey(key, { view: 'kern-feed' }), action, key);
    assert.equal(actionForKey(key, { view: 'kern-feed', inInput: true }), null, key);
    assert.equal(actionForKey(key, { view: 'kern-feed', modified: true }), null, key);
    assert.equal(actionForKey(key, { view: 'kern-feed', overlayOpen: true }), key === '?' ? 'help' : null, key);
  }
  assert.equal(actionForKey('Escape', { view: 'kern-feed' }), 'escape');
  for (const key of ['e', 's', 'y', 'h', 'i', 'k', 'p', '0', 'Enter', 'ArrowDown']) assert.equal(actionForKey(key, { view: 'kern-feed' }), null, key);
});

test('a key the feed and the grid both bind does the like in each, but for d and f, which only move the cursor in the grid', () => {
  const alike = { d: 'kern-down', f: 'kern-right', m: 'kern-give', j: 'kern-tighten', l: 'kern-loosen', u: 'kern-undo', q: 'kern-feed', b: 'kern-changes', '/': 'kern-jump', '?': 'help' };
  const shared = Object.fromEntries([...FEED_MAP.keys()].filter((key) => KERN_MAP.has(key)).map((key) => [key, KERN_MAP.get(key)]));
  assert.deepEqual(shared, alike);
});

test('no review key acts in the kerning view', () => {
  for (const [key] of EXPECTED) {
    const action = actionForKey(key, { view: 'kern' });
    assert.ok(action === null || action.startsWith('kern-') || action === 'help', `key ${key} gave ${action}`);
  }
  assert.equal(actionForKey('a', { view: 'kern' }), null);
  assert.equal(actionForKey('c', { view: 'kern' }), null);
  assert.equal(actionForKey('Backspace', { view: 'kern' }), null);
});

test('in the kerning view Escape blurs a field and does nothing more', () => {
  assert.equal(actionForKey('Escape', { view: 'kern' }), 'escape');
  assert.equal(actionForKey('Escape', { view: 'kern', inInput: true }), 'escape');
});

test('the kerning view’s keys yield to a field, a modifier and an open overlay, but for help', () => {
  assert.equal(actionForKey('e', { view: 'kern', inInput: true }), null);
  assert.equal(actionForKey('/', { view: 'kern', inInput: true }), null);
  assert.equal(actionForKey('k', { view: 'kern', modified: true }), null);
  assert.equal(actionForKey('k', { view: 'kern', overlayOpen: true }), null);
  assert.equal(actionForKey('?', { view: 'kern', overlayOpen: true }), 'help');
});

const CHANGES_KEYS = [
  ['f', 'kern-changes-approve'],
  ['d', 'kern-changes-back'],
  ['j', 'kern-changes-tighter'],
  ['l', 'kern-changes-looser'],
  ['a', 'kern-changes-next'],
  ['u', 'kern-undo'],
  ['q', 'kern-changes-leave'],
  ['g', 'kern-changes-grid'],
  ['ArrowUp', 'kern-changes-up'],
  ['ArrowDown', 'kern-changes-down'],
  ['ArrowLeft', 'kern-changes-left'],
  ['ArrowRight', 'kern-changes-right'],
  ['/', 'kern-jump'],
  ['?', 'help'],
];

test('the kerning changes bind exactly their planned keys, leave Enter to the change in focus, and yield to a field, a modifier and an open overlay', () => {
  assert.deepEqual([...CHANGES_MAP], CHANGES_KEYS);
  for (const [key, action] of CHANGES_KEYS) {
    assert.equal(actionForKey(key, { view: 'kern-changes' }), action, key);
    assert.equal(actionForKey(key, { view: 'kern-changes', inInput: true }), null, key);
    assert.equal(actionForKey(key, { view: 'kern-changes', modified: true }), null, key);
    assert.equal(actionForKey(key, { view: 'kern-changes', overlayOpen: true }), key === '?' ? 'help' : null, key);
  }
  assert.equal(actionForKey('Escape', { view: 'kern-changes' }), 'escape');
  for (const key of ['Enter', ' ', 'm', 's', 'e', '0', 'b']) assert.equal(actionForKey(key, { view: 'kern-changes' }), null, key);
});

test('a key the changes and the feed both bind does the like in each', () => {
  const alike = { f: 'kern-feed-match', d: 'kern-feed-keep', j: 'kern-feed-tighter', l: 'kern-feed-looser', a: 'kern-feed-skip', u: 'kern-undo', q: 'kern-feed-grid', ArrowRight: 'kern-feed-item-next', ArrowLeft: 'kern-feed-item-prev', '/': 'kern-jump', '?': 'help' };
  assert.deepEqual(Object.fromEntries([...CHANGES_MAP.keys()].filter((key) => FEED_MAP.has(key)).map((key) => [key, FEED_MAP.get(key)])), alike);
});

// The help overlay (`<dialog id="help">` in static/index.html) is where the keys are documented, so it is held to the maps here. A row's keys are the `<kbd>`s of its first cell; the rows after the one that opens with "In the kerning view" are that view's, those after "In the kerning changes" the changes', and those after "In the kerning feed" the feed's.
const HELP_HTML = readFileSync(new URL('../static/index.html', import.meta.url), 'utf8');
const KEY_GLYPHS = new Map([
  ['⌫', 'Backspace'],
  ['↓', 'ArrowDown'],
  ['↑', 'ArrowUp'],
  ['←', 'ArrowLeft'],
  ['→', 'ArrowRight'],
]);
// Rows whose keys act alike in both views: `?` opens and closes the overlay, and Escape closes it or leaves a field.
const SHARED_KEYS = new Set(['?', 'Escape']);
// Keys a row names in its description instead of its key column, by the key the row is for.
const NAMED_IN_A_ROW = new Map([['Delete', 'Backspace']]);

function kbds(html) {
  return [...html.matchAll(/<kbd>(.*?)<\/kbd>/gu)].map(([, key]) => KEY_GLYPHS.get(key) ?? key);
}

function helpRows() {
  const dialog = /<dialog id="help">([\s\S]*?)<\/dialog>/u.exec(HELP_HTML)[1];
  const review = [];
  const kern = [];
  const changes = [];
  const feed = [];
  let rows = review;
  for (const [, row] of dialog.matchAll(/<tr>([\s\S]*?)<\/tr>/gu)) {
    const cells = [...row.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/gu)].map(([, cell]) => cell);
    if (cells.length === 1 && cells[0].includes('In the kerning view')) {
      rows = kern;
      continue;
    }
    if (cells.length === 1 && cells[0].includes('In the kerning changes')) {
      rows = changes;
      continue;
    }
    if (cells.length === 1 && cells[0].includes('In the kerning feed')) {
      rows = feed;
      continue;
    }
    rows.push({ keys: kbds(cells[0]), text: cells[1] });
  }
  return { review, kern, changes, feed };
}

function documented(rows, shared) {
  return new Set([
    ...rows.filter((row) => !row.keys.every((key) => SHARED_KEYS.has(key))).flatMap((row) => row.keys),
    ...shared,
  ]);
}

test('the help overlay lists every key of each view, of the changes and of the feed, and no key they do not bind', () => {
  const { review, kern, changes, feed } = helpRows();
  const shared = [...review, ...kern, ...changes, ...feed]
    .filter((row) => row.keys.every((key) => SHARED_KEYS.has(key)))
    .flatMap((row) => row.keys);
  assert.deepEqual(new Set(shared), SHARED_KEYS);
  const reviewKeys = documented(review, shared);
  for (const [key, rowKey] of NAMED_IN_A_ROW) {
    const row = review.find((candidate) => candidate.keys.includes(rowKey));
    assert.ok(row?.text.includes(key), `the ${rowKey} row names ${key}`);
    reviewKeys.add(key);
  }
  assert.deepEqual(reviewKeys, new Set(KEY_MAP.keys()));
  assert.deepEqual(documented(kern, shared), new Set([...KERN_MAP.keys(), 'Escape']));
  assert.deepEqual(documented(changes, shared), new Set([...CHANGES_MAP.keys(), 'Escape']));
  assert.deepEqual(documented(feed, shared), new Set([...FEED_MAP.keys(), 'Escape']));
});

test('the help overlay lists each follow-up menu’s keys in its verdict’s row, with the digits that reuse a recent note', () => {
  const { review } = helpRows();
  for (const [verdictKey, menu] of [
    ['s', REJECT_MENU_MAP],
    ['c', NEITHER_MENU_MAP],
  ]) {
    const keys = kbds(review.find((row) => row.keys.includes(verdictKey)).text);
    assert.deepEqual(new Set(keys.filter((key) => !/^[0-9]$/u.test(key))), new Set(menu.keys()), verdictKey);
    assert.deepEqual(
      keys.filter((key) => /^[0-9]$/u.test(key)),
      ['1', '9', '0'],
      verdictKey,
    );
  }
});
