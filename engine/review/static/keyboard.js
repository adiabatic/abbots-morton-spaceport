export const KEY_MAP = new Map([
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
  ['Escape', 'escape'],
]);

export const REJECT_MENU_MAP = new Map([
  ['s', 'reject-no-comment'],
  ['a', 'reject-old-way'],
  ['f', 'reject-new-broken'],
  ['x', 'reject-comment'],
  ['z', 'reject-worse-extension'],
  ['Escape', 'reject-cancel'],
]);

export const NEITHER_MENU_MAP = new Map([
  ['c', 'neither-no-comment'],
  ['x', 'neither-comment'],
  ['Escape', 'neither-cancel'],
]);

// The kerning view's keys (`#view=kern`). Its keys act the same wherever the focus is, the left hand's on the grid and the right hand's on the detail panel (`KERN_MAP`). `e`, `s`, `d` and `f` move the grid's cursor up, left, down and right, `w` and `r` move to the previous and the next facing pair kerned differently from its relatives, the facing pairs whose two shapes are like its own (kern-relatives.js), passing over the ones the feed asks about together with the selected pair, and `g` steps through the grid's sections: letter before letter, letter before punctuation mark, mark before letter, and mark before mark. `i` and `k` choose the previous and the next facing pair of the detail panel, `j` and `l` tighten and loosen the selected scope, `0` drops the scope's own record, `n` opens the note of the scope's record, and `u` undoes the last change; `y` sets the selected facing pair to the value its relatives suggest, `m` gives its value to the closest relatives that have another once it is pressed again to confirm (Escape takes that back), and `p` marks it as kerned apart from them on purpose and moves on as `r` does, or takes that mark off; `o` steps through what the relatives section lists, the relatives, the pairs with a like first shape before the same second shape, and those with a like second shape after the same first, and `y`, `m` and `p` act only while it lists the relatives. `-` and `=` (or `+`) tighten and loosen the value set on the focused pair of letters, for every facing pair of the two that has no record of its own. The arrow keys and Enter are not the view's: they keep what the browser gives them, scrolling the pane that has focus and pressing a focused button. In list mode (the URL hash's `pairs`) the grid pane holds only the listed pairs of letters: the grid's moves take its cursor to the previous (up and left) or the next (down and right) listed pair, and `]` and `[`, and a move past either end of the detail panel's facing pairs, go to the next and the previous listed pair, stopping at either end. `q` opens the kerning feed.
export const KERN_MAP = new Map([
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
]);

// The kerning feed's keys (`#view=kern&feed=`), which act while a card stands in the grid's place (`FEED_MAP`). `f` takes the value the similar pairs suggest, as it approves a unit in the review, and `d` keeps the pair's value as meant; in the grid the same two keys only move the cursor. Every other key both maps bind does the like in each: `m` gives this pair's value to the listed ones that differ, once asked and once more to confirm, `j` and `l` tighten and loosen, on the card alone until `f` sets it, `u` undoes the last answer or change, `/` jumps to a pair of letters in the grid, and `q` changes between the grid and the feed. `1` to `9` take one of the letters, marks or shapes a card asks about out of the answer or back into it, the left and right arrow keys move between them, `(` and `)` leave only the first or the second group of marks on the card in it, the opening or the closing quotation marks, and `x` takes everything back into it, and `a` skips the card, as it skips a unit in the review. Escape takes back an unconfirmed `m`.
export const FEED_MAP = new Map([
  ['f', 'kern-feed-match'],
  ['d', 'kern-feed-keep'],
  ['m', 'kern-feed-others'],
  ['j', 'kern-feed-tighter'],
  ['l', 'kern-feed-looser'],
  ['a', 'kern-feed-skip'],
  ['u', 'kern-undo'],
  ['q', 'kern-feed-grid'],
  ['b', 'kern-changes'],
  ...Array.from({ length: 9 }, (_none, index) => [String(index + 1), `kern-feed-pair-${index + 1}`]),
  ['ArrowRight', 'kern-feed-item-next'],
  ['ArrowLeft', 'kern-feed-item-prev'],
  ['(', 'kern-feed-part-1'],
  [')', 'kern-feed-part-2'],
  ['x', 'kern-feed-all'],
  ['/', 'kern-jump'],
  ['?', 'help'],
]);

// The keys of the kerning changes (`#view=kern&changes=`), on the page of all of them and on one's card alike (`CHANGES_MAP`). The two drawings are the accepted build's at the left and the value now at the right, and `d` and `f` choose between them as they do on a card of the feed: `f` approves the value at the right, setting it first when `j` or `l` has moved it, and `d` puts the accepted value back. `a` moves to the next change not approved, the arrow keys move among the changes, `q` goes from a card to the page and from the page to the grid, and `g` shows the change's pair in the grid. Enter opens the change in focus, being its button.
export const CHANGES_MAP = new Map([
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
]);

function kernActionForKey(map, key, { inInput, overlayOpen, modified }) {
  if (key === 'Escape') return 'escape';
  if (modified || inInput) return null;
  if (overlayOpen) return key === '?' ? 'help' : null;
  return map.get(key) ?? null;
}

export function actionForKey(
  key,
  {
    inInput = false,
    overlayOpen = false,
    modified = false,
    rejectMenuOpen = false,
    neitherMenuOpen = false,
    noteInput = false,
    shift = false,
    view = null,
  } = {},
) {
  if (view === 'kern') return kernActionForKey(KERN_MAP, key, { inInput, overlayOpen, modified });
  if (view === 'kern-changes') return kernActionForKey(CHANGES_MAP, key, { inInput, overlayOpen, modified });
  if (view === 'kern-feed') return kernActionForKey(FEED_MAP, key, { inInput, overlayOpen, modified });
  if (rejectMenuOpen) {
    if (key === 'Escape') return 'reject-cancel';
    if (modified || inInput) return null;
    return REJECT_MENU_MAP.get(key) ?? (/^[0-9]$/.test(key) ? `reject-recent-${key}` : null);
  }
  if (neitherMenuOpen) {
    if (key === 'Escape') return 'neither-cancel';
    if (modified || inInput) return null;
    return NEITHER_MENU_MAP.get(key) ?? (/^[0-9]$/.test(key) ? `neither-recent-${key}` : null);
  }
  if (key === 'Escape') return 'escape';
  if (key === 'Enter' && noteInput && !modified) return shift ? 'note-stay' : 'note-advance';
  if (modified || inInput) return null;
  if (overlayOpen) return key === '?' ? 'help' : null;
  return KEY_MAP.get(key) ?? null;
}

export function isEditableTarget(target) {
  return Boolean(target && typeof target.closest === 'function' && target.closest('input, textarea, select'));
}
