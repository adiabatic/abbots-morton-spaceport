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

// The kerning view's keys (`#view=kern`). Its keys act the same wherever the focus is, the left hand's on the grid and the right hand's on the detail panel (`KERN_MAP`). `e`, `s`, `d` and `f` move the grid's cursor up, left, down and right, `w` and `r` move to the previous and the next facing pair kerned differently from a relative, a facing pair whose junction is the same one, mirrored, upside down or turned half round, passing over the selected pair's own relatives, and `g` steps through the grid's sections: letter before letter, letter before punctuation mark, mark before letter, and mark before mark. `i` and `k` choose the previous and the next facing pair of the detail panel, `j` and `l` tighten and loosen the selected scope, `0` drops the scope's own record, `n` opens the note of the scope's record, and `u` undoes the last change; `y` sets the selected facing pair to the value most of its relatives take, `m` gives its value to every relative that has another, and `p` marks it as kerned apart from them on purpose and moves on as `r` does, or takes that mark off; `o` steps through what the relatives section lists, the same-junction relatives, the pairs with a like first shape before the same second shape, and those with a like second shape after the same first, and `y`, `m` and `p` act only while it lists the relatives. `-` and `=` (or `+`) tighten and loosen the value set on the focused pair of letters, for every facing pair of the two that has no record of its own. The arrow keys and Enter are not the view's: they keep what the browser gives them, scrolling the pane that has focus and pressing a focused button. In list mode (the URL hash's `pairs`) the grid pane holds only the listed pairs of letters: the grid's moves take its cursor to the previous (up and left) or the next (down and right) listed pair, and `]` and `[`, and a move past either end of the detail panel's facing pairs, go to the next and the previous listed pair, stopping at either end.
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
  ['?', 'help'],
]);

function kernActionForKey(key, { inInput, overlayOpen, modified }) {
  if (key === 'Escape') return 'escape';
  if (modified || inInput) return null;
  if (overlayOpen) return key === '?' ? 'help' : null;
  return KERN_MAP.get(key) ?? null;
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
  if (view === 'kern') return kernActionForKey(key, { inInput, overlayOpen, modified });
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
