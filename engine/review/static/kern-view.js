// The kerning view's DOM (`#view=kern`): the grid of leading rune by following rune, the detail panel of the focused pair of runes with its editing controls, and the status lines. It is the app's second DOM module beside app.js, and nothing touches the DOM until `createKernView` is called. Its model and drawing are the pure modules kern.js and kern-draw.js; it fetches the inventory (`GET kern/inventory`) once and the values (`GET kern`) on every refresh, and draws every pixel from them, shaping nothing.
//
// Editing: a change applies to the drawings at once and goes to the server through kern-writes.js, which holds the changes on their way, the values, and the tab's undo history. Presses on one scope close together become one `POST kern`, and one request goes at a time, each against the block the last reply named. A reply that took the change gives the server's values, which replace the edit; a conflict whose reply carries the block as it stands is sent once more against that block; a refusal or a second conflict drops the edit, so the drawing goes back, and shows the server's message beside the pair; a reply that says a cycle pass holds the runes keeps the edit, marked as waiting, until `GET kern` reports no pending change. `u` takes back the tab's newest change: one not sent yet is dropped, and any other the server undoes by its journal seq (`POST kern/undo`), or cancels while it still waits for a pass.
//
// Relatives: under the facing pairs, the detail panel lists the selected facing pair's relatives (kern-relatives.js), the facing pairs whose two shapes are like its own, each side's edge compared with the same side's, by the value they suggest. It is the feed's measure (kern-alike.js), and a pair is kerned differently from its relatives (`splitStanding`) when the feed would ask about it on their evidence: it is marked in the grid and in its detail row, `r` and `w` move to the next and the previous such pair, `y` sets the selected pair to the value its relatives suggest, `m` gives its value to the closest ones that differ, once it is pressed again to confirm, and `p` marks it as apart on purpose (`POST kern/apart`), which leaves it out of the comparison, and moves on.
//
// Layout: the facing pairs are listed by second shape (`facingOrder`), under a line naming it when the two letters have several, and only those with the selected pair's second shape are listed in full, the others as one line each, unless the checkbox above the list (`view.expandAll`, kept in localStorage) lists every second shape in full; the relatives and comparables are tiles, a small drawing with a name, a line and its buttons, the rest in the tile's tooltip.
//
// List mode: with the URL hash's `pairs` (`parsePairList`), the grid pane shows only the listed pairs, in the listed order, one cell each, drawn as the grid draws its cells (`paintCell`), a listed facing pair drawn and opened as itself, with a line above it that counts them and a button that leaves the list for the whole grid. A listed pair the inventory does not know, or whose letters never meet at a break, keeps its place with a note saying which (`listedNote`), and the cursor passes over the ones the inventory does not know. The grid's moves, `]` and `[`, and a move past either end of the detail panel's facing pairs stay among the listed pairs; any other move to a pair outside the list, the jump box's among them, leaves list mode as a new history entry, so the browser's Back returns to the list.
//
// Sections: an inventory with punctuation marks (the registry's kern glyphs) has four grids, of which the pane shows one (`view.section`): every letter before every letter, every letter before every mark, every mark before every letter, and every mark before every mark. The buttons beside the title, and `g`, choose it, and a move to a pair of another section (the jump box, a relative's tile, `r` and `w`) shows that pair's section. A mark is a rune of the inventory like any letter, with one shape on each side, so the detail panel and the edits treat a pair with one as any other, while its relatives suggest a value by the clearance each has and not by its own value; its record is written to the letter's rune file when the letter leads, and to the mark's own entry of glyph_data/punctuation.yaml when the mark does. The namer dot is two marks, `·` and its lowered form before a Short letter, and Chromium kerns neither against a letter beside it, since it shapes the dot in a run of its own.
//
// Comparables: the section's three buttons, and `o`, choose what it lists (`view.compare`): the relatives, or the facing pairs with the same second shape whose first shape is like the selected pair's (`comparablesOf` with `COMPARE_LEAD`: every letter shaped like ·Ye before half ·Way), or those with the same first shape and a like second shape. Each row gives how alike the two shapes are, how far apart the pair's ink is where it is closest (`clearanceOf`) against the selected pair's, and buttons that tighten or loosen that pair in place or set it to the selected pair's clearance.
//
// Changes: with the URL hash's `changes`, the pairs kerned differently from the accepted build (kern-changes-view.js) stand in the grid's place, as the feed does, opened by the Changes button and `b`. The feed and the changes are the two panels (`view.panel`), of which one at most is open, and what holds for the one below holds for the other.
//
// Feed: with the URL hash's `feed`, a card of the kerning feed (kern-feed-view.js) stands in the grid's place, opened by the Feed button and `q`, which returns to the grid at the card's pair as a new history entry. An answer is one request and one step of the undo history, however many pairs it covers. While the feed is open the grid is not redrawn, and it is drawn again as the feed closes.

import { formatCount } from './render.js';
import {
  BY_LIMIT,
  COMPARE_BOTH,
  COMPARE_FOLLOW,
  COMPARE_LEAD,
  SCOPE_FACING,
  SCOPE_LETTERS,
  SECTIONS,
  SECTION_LETTERS,
  blockOf,
  builtValue,
  carriedFacing,
  clearanceOf,
  comparablesOf,
  configNames,
  countRows,
  decidersOf,
  deciderText,
  facingOrder,
  facingScope,
  followsLetters,
  hasFacingPairs,
  hasMarks,
  heightPhrase,
  indexInventory,
  inkGapText,
  inventoryMoved,
  inventoryRefusal,
  isApart,
  journalLines,
  listLine,
  listedAt,
  listedFacing,
  listedNote,
  lettersScope,
  likenessText,
  manualTexts,
  moveFacing,
  moveGridCursor,
  moveListCursor,
  nextComparison,
  nextSection,
  nextSplit,
  notInFont,
  pairFromQuery,
  pairLabel,
  pairListText,
  parsePairList,
  reachChip,
  reachText,
  resolvePairList,
  runePairAt,
  scopeRecord,
  sectionAxes,
  sectionCursor,
  sectionLabel,
  sectionOf,
  selectionFromState,
  selectionOfPair,
  sideLabel,
  signed,
  stalenessLines,
  stepInOrder,
  stepListed,
  stateFromSelection,
  valueForClearance,
  worstInk,
} from './kern.js';
import {
  ROLES,
  STAGE_ROWS,
  cellDrawList,
  drawingsOf,
  gridCellPixels,
  paintGuides,
  paintSquares,
  pairDrawList,
  textDrawList,
} from './kern-draw.js';
import { alikeContext } from './kern-alike.js';
import { CLOSE_RELATIVE, askToGive, askedWith, nextAfterApart, relationText, relationWord, relativesNote, relativesOf, splitStanding, stillAsked, valueToTake } from './kern-relatives.js';
import { FEED_NEXT, clickGate, createKernFeed } from './kern-feed-view.js';
import { CHANGES_ALL } from './kern-changes.js';
import { CHANGES_OWNER, createKernChanges } from './kern-changes-view.js';
import { createKernWrites } from './kern-writes.js';

const GRID_SCALE = 2;
const STAGE_SCALE = 6;
const TILE_SCALE = 4;
const CELL_TOP = 12;
const CELL_BOTTOM = 10;
const CELL_SLACK = 4;
const STAGE_MARGIN = 1;
// The panels that can stand in the grid's place.
const FEED = 'feed';
const CHANGES = 'changes';
// How long after the last change the counts on the two panels' buttons are worked out again while neither is open.
const FEED_COUNT_MS = 600;
const COLOR_ROLES = [...ROLES, 'guide', 'text', 'muted', 'mark', 'differs'];
// How many relatives a group of the detail panel lists before its "show all" button.
const GROUP_SHOWN = 8;
const GRID_CHIPS = { 'only across a ZWNJ': 'ZWNJ', 'only under ss10': 'ss10', 'only across a ZWNJ or under ss10': 'ZWNJ ss10' };
// What to call the marks whose character no font of the page has, which the inventory labels with their glyph's name.
const MARK_LABELS = { 'periodcentered.lowered': 'lowered namer dot', qsAngleParenLeft: 'left angle parenthesis', qsAngleParenRight: 'right angle parenthesis' };
// The buttons a held Enter presses again: each moves a value by a pixel.
const STEP_ACTIONS = new Set(['kern-tighten', 'kern-loosen', 'kern-row-tighten', 'kern-row-loosen', 'kern-feed-tighter', 'kern-feed-looser', 'kern-changes-tighter', 'kern-changes-looser']);
const EDIT_STATES = { local: 'not sent yet', sending: 'being written', waiting: 'waiting for the cycle pass to end' };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

// A button of the detail panel, with its keys shown after its label the way the verdict buttons show theirs.
function button(text, action, title, keys = []) {
  const node = el('button', null, text);
  node.type = 'button';
  node.dataset.action = action;
  if (title) node.title = title;
  for (const key of keys) node.append(' ', el('kbd', null, key));
  return node;
}

function sizedContext(canvas, width, height) {
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(width * ratio));
  canvas.height = Math.max(1, Math.round(height * ratio));
  // The height follows from the width and the backing store's proportions, so a stage narrowed to fit its panel keeps square pixels.
  canvas.style.width = `${width}px`;
  const context = canvas.getContext('2d');
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  return context;
}

async function fetchJson(url) {
  const response = await fetch(url, { cache: 'no-store' });
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return { ok: response.ok, status: response.status, body };
}

async function postJson(url, body) {
  try {
    const response = await fetch(url, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    let reply = null;
    try {
      reply = await response.json();
    } catch {
      reply = null;
    }
    return { status: response.status, reply };
  } catch (error) {
    return { status: 0, reply: { message: `The server did not answer (${error.message}); the change may not have been written.` } };
  }
}

// The detail panel's "every second shape in full" checkbox, kept in this browser's localStorage so it holds across pairs, reloads and corpora.
const EXPAND_STORAGE_KEY = 'ams-review-kern-expand-all';

function loadExpandAll() {
  try {
    return localStorage.getItem(EXPAND_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function saveExpandAll(on) {
  try {
    localStorage.setItem(EXPAND_STORAGE_KEY, on ? '1' : '0');
  } catch {}
}

// Create the view in `root`, the app's `#kern` section, with its controls in `bar`, an element of the header strip. `toast` shows a short message; `writeSelection` puts the selection's `pair` and `facing`, list mode's `pairs`, and the open panel's card as `feed` or `changes`, in the URL hash without moving the page, as a new history entry when its second argument has `push`.
export function createKernView({ root, bar, toast, writeSelection }) {
  const view = {
    model: null,
    cursor: { row: 0, col: 0 },
    facing: 0,
    // The grid's section and its rows and columns, as rune indexes (`sectionAxes`).
    section: SECTION_LETTERS,
    axes: { rows: [], cols: [] },
    // List mode: the hash's `pairs` as parsed (`listed`) and as it reads (`listText`, null with no list), and the listed pairs resolved against the inventory (`list`, null outside list mode), with the one the cursor is on (`listAt`).
    listed: [],
    listText: null,
    list: null,
    listAt: -1,
    scopeMode: SCOPE_FACING,
    loading: null,
    error: null,
    colors: null,
    dom: null,
    cell: { width: 0, height: 0 },
    pending: null,
    drawn: null,
    refreshError: null,
    requested: { pair: null, facing: null },
    messages: new Map(),
    note: null,
    split: { pairs: new Map(), count: 0 },
    // The state of the values that the relatives are read from, null once a value moves; what `m` asked (`askToGive`), until it is answered or no longer holds; and whether values came in while a note was open, which leaves the panes to redraw as it closes.
    context: null,
    giving: null,
    missed: false,
    opened: new Set(),
    compare: COMPARE_BOTH,
    // Whether every second shape's facing pairs are listed in full, not only the selected pair's (`EXPAND_STORAGE_KEY`).
    expandAll: loadExpandAll(),
    // The panel in the grid's place (`FEED`, `CHANGES`, or null for the grid), each one's URL key, and what the hidden grid needs as it closes (`paint` for its cells, `build` for its rows too).
    panel: null,
    feedKey: null,
    changesKey: null,
    behind: null,
    countTimer: null,
  };

  // The changes on their way to the server, and the values with them applied.
  const writes = createKernWrites({
    model: () => view.model,
    post: postJson,
    on: {
      change: redraw,
      toast,
      say: (text) => {
        view.dom.live.textContent = text;
      },
      message: setMessage,
      refused: (answer, text, contact) => ownerOf(answer).refused(answer, text, contact),
      undone: (answer) => ownerOf(answer).undone(answer),
      restored: (answer) => ownerOf(answer).restored(answer),
      unapproved: (approval) => view.changes.unapproved(approval),
    },
  });
  const { valueOf } = writes;
  const separateClick = clickGate();

  // The panel an answer came from.
  function ownerOf(answer) {
    return answer.owner === CHANGES_OWNER ? view.changes : view.feed;
  }

  // The open panel, or null while the grid shows.
  function panelNow() {
    if (view.panel === null) return null;
    return view.panel === CHANGES ? view.changes : view.feed;
  }

  // A double click on Undo, in the grid or the feed, undoes one change.
  function clickUndo(event) {
    if (separateClick(event)) writes.undo();
  }

  // The state of the values, with the view's changes applied, that the relatives are read from, and with it `view.split`, the facing pairs kerned differently from theirs.
  function contextNow() {
    if (view.context === null) {
      view.context = alikeContext(view.model, writes.values, valueOf);
      view.split = splitStanding(view.model, writes.values, valueOf);
    }
    return view.context;
  }

  function splitNow() {
    contextNow();
    return view.split;
  }

  // Take back what `m` asked, and the live region's words for it.
  function dropGiving(said = '') {
    if (!view.giving) return;
    view.giving = null;
    view.dom.live.textContent = said;
  }

  // Redraw the panes if values came in while a note was open, and say whether they did.
  function redrawMissed() {
    if (!view.missed) return false;
    redrawPanes();
    return true;
  }

  // What a change of the values redraws when it differs from the last one drawn.
  function drawnOf(body) {
    return JSON.stringify([body?.live ?? null, body?.built ?? null, body?.journal ?? null, body?.apart ?? null, body?.feed ?? null, body?.accepted?.taken_at ?? null, body?.accepted?.error ?? null, body?.approved ?? null]);
  }

  function readColors() {
    const colors = {};
    for (const swatch of view.dom.swatches.children) colors[swatch.dataset.role] = getComputedStyle(swatch).color;
    return colors;
  }

  function buildScopeBox() {
    const box = el('div', 'kern-scope');
    const toggle = el('div', 'kern-scope-toggle');
    toggle.setAttribute('role', 'group');
    toggle.setAttribute('aria-label', 'What a change sets');
    const facingButton = button('This shape pair', 'kern-scope-facing', 'Set the selected facing pair’s own record');
    const lettersButton = button('All unjoined', 'kern-scope-letters', 'Set the record that names only the two letters, which every facing pair of the two without a record of its own takes');
    toggle.append(facingButton, lettersButton);
    const record = el('p', 'kern-record');
    const actions = el('div', 'kern-actions');
    const amount = el('span', 'kern-scope-value');
    actions.append(
      button('tighten', 'kern-tighten', 'Pull the follower a pixel closer', ['j']),
      amount,
      button('loosen', 'kern-loosen', 'Push the follower a pixel away', ['l']),
      button('drop own value', 'kern-drop', 'Remove this scope’s own record, so it takes what it inherits', ['0']),
      button('note', 'kern-note', 'Write the why: of this scope’s record', ['n']),
      button('undo', 'kern-undo', 'Undo the last change', ['u']),
    );
    const why = el('p', 'kern-why');
    const noteForm = el('form', 'kern-note-form');
    noteForm.hidden = true;
    const noteInput = el('input');
    noteInput.type = 'text';
    noteInput.spellcheck = true;
    noteInput.placeholder = 'Why this pair is kerned this way (Enter saves, an empty note removes it, Escape cancels)';
    noteForm.append(noteInput);
    const message = el('p', 'kern-message');
    message.setAttribute('role', 'status');
    box.append(toggle, record, actions, why, noteForm, message);
    box.addEventListener('click', (event) => {
      const action = event.target.closest?.('button[data-action]')?.dataset.action;
      if (!action) return;
      if (action === 'kern-scope-facing' || action === 'kern-scope-letters') {
        setScope(action === 'kern-scope-letters' ? SCOPE_LETTERS : SCOPE_FACING);
      } else if (action === 'kern-undo') {
        clickUndo(event);
      } else {
        handle(action);
      }
      if (!view.note) view.dom.detail.focus();
    });
    noteForm.addEventListener('submit', (event) => {
      event.preventDefault();
      saveNote();
    });
    noteInput.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      closeNote();
    });
    noteInput.addEventListener('input', () => {
      if (view.note) view.note.draft = noteInput.value;
    });
    return { box, facingButton, lettersButton, record, amount, why, noteForm, noteInput, message, actions };
  }

  function build() {
    const counts = el('button', 'detail-chip');
    counts.type = 'button';
    counts.id = 'kern-counts-chip';
    counts.title = 'How many pairs of letters and facing pairs there are, and how many are kerned';
    counts.setAttribute('popovertarget', 'kern-counts');
    counts.hidden = true;
    const countsDetail = el('div', 'detail-popover');
    countsDetail.id = 'kern-counts';
    countsDetail.popover = 'auto';
    const countsBody = el('tbody');
    const countsTable = el('table');
    countsTable.append(countsBody);
    countsDetail.append(
      countsTable,
      el('p', null, 'A pair of letters is a first and a second letter in that order, ligatures and punctuation marks included: one cell of the grid.'),
      el('p', null, 'A facing pair is one shape of the first letter’s right side before one shape of the second letter’s left side, where the two meet without joining. Each has its own kern value.'),
    );
    const jump = el('label', 'kern-jump');
    const input = el('input');
    input.type = 'search';
    input.placeholder = '·no·tea (/)';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.setAttribute('aria-keyshortcuts', '/');
    input.title = 'Jump to a pair of letters: their names joined with middots or spaces (·no·tea, no tea), a ligature’s with a plus (·day+utter·tea), or the two Quikscript characters themselves, pasted. A punctuation mark is its character or its glyph name, with a space between the two (no . or “ pea).';
    jump.append('Pair ', input);
    const sections = el('div', 'kern-scope-toggle kern-sections');
    sections.setAttribute('role', 'group');
    sections.setAttribute('aria-label', 'Which pairs the grid shows');
    sections.hidden = true;
    for (const section of SECTIONS) {
      const node = button(sectionLabel(section), 'kern-section-set', 'Show this grid: the first of the two down the side, the second across the top');
      node.dataset.section = section;
      sections.append(node);
    }
    sections.append(el('kbd', null, 'g'));
    sections.addEventListener('click', (event) => {
      const section = event.target.closest?.('button[data-section]')?.dataset.section;
      if (!section || !view.model) return;
      leavePanel();
      setSection(section);
      view.dom.grid.focus();
    });
    const feedButton = button('', 'kern-feed', 'One card at a time: the pairs whose value is not the one similar pairs take, and the pairs not kerned yet', ['q']);
    feedButton.classList.add('kern-feed-button');
    const feedLabel = el('span', null, 'Feed');
    feedButton.prepend(feedLabel);
    feedButton.addEventListener('click', () => {
      if (view.model && view.panel !== FEED) openPanel(FEED, FEED_NEXT, { push: true });
    });
    const changesButton = button('', 'kern-changes', 'Every pair kerned differently from the accepted build, before and after, with the ones you have approved; the number is how many you have not', ['b']);
    changesButton.classList.add('kern-feed-button');
    const changesLabel = el('span', null, 'Changes');
    changesButton.prepend(changesLabel);
    changesButton.addEventListener('click', () => {
      if (view.model) openPanel(CHANGES, CHANGES_ALL, { push: view.panel !== CHANGES });
    });
    bar.replaceChildren(counts, countsDetail, sections, changesButton, feedButton, jump);
    const status = el('div', 'kern-status');
    status.setAttribute('role', 'status');
    const listLineNode = el('p', 'kern-list-line');
    listLineNode.hidden = true;
    listLineNode.addEventListener('click', (event) => {
      if (event.target.closest?.('button[data-action]')?.dataset.action !== 'kern-list-leave') return;
      leaveList();
      placeCursor();
      grid.focus();
    });
    const grid = el('div', 'kern-grid');
    grid.tabIndex = 0;
    const detail = el('section', 'kern-detail');
    detail.tabIndex = 0;
    detail.setAttribute('aria-label', 'The focused pair of letters; up and down choose a facing pair, left and right tighten and loosen');
    const panes = el('div', 'kern-panes');
    panes.append(grid, detail);
    const live = el('p', 'kern-live');
    live.setAttribute('aria-live', 'polite');
    const swatches = el('div', 'kern-swatches');
    swatches.setAttribute('aria-hidden', 'true');
    for (const role of COLOR_ROLES) {
      const swatch = el('span');
      swatch.dataset.role = role;
      swatches.append(swatch);
    }
    const relatives = el('section', 'kern-relatives');
    relatives.setAttribute('aria-label', 'Relatives of the selected facing pair');
    relatives.addEventListener('click', (event) => {
      const pressed = event.target.closest?.('button[data-action]');
      if (pressed) {
        // A double click asks and does not answer.
        if (pressed.dataset.action !== 'kern-give' || separateClick(event)) relativesAction(pressed.dataset);
        view.dom.detail.focus();
        return;
      }
      const row = event.target.closest?.('[data-goto]');
      if (row) {
        goTo(selectionOfPair(view.model, Number(row.dataset.goto)), { push: true });
        view.dom.detail.focus();
      }
    });
    const expand = el('label', 'kern-expand');
    const expandBox = el('input');
    expandBox.type = 'checkbox';
    expandBox.checked = view.expandAll;
    expand.title = 'List the facing pairs of every second shape in full, each in its witness, not only those of the selected pair’s second shape';
    expand.append(expandBox, ' Every second shape in full');
    expandBox.addEventListener('change', () => {
      view.expandAll = expandBox.checked;
      saveExpandAll(view.expandAll);
      renderDetail();
      view.dom.detail.querySelector('[data-facing][aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
    });
    const feedRoot = el('section', 'kern-feed');
    feedRoot.setAttribute('aria-label', 'Kerning feed');
    feedRoot.hidden = true;
    const changesRoot = el('section', 'kern-feed kern-changes');
    changesRoot.setAttribute('aria-label', 'Kerning changes');
    changesRoot.hidden = true;
    root.replaceChildren(status, listLineNode, panes, feedRoot, changesRoot, live, swatches);
    view.dom = { counts, countsBody, input, status, sections, listLine: listLineNode, panes, grid, detail, live, swatches, relatives, expand, rows: new Map(), cursor: null, head: null, listRows: [], listCanvases: [], scope: buildScopeBox(), feedButton, feedLabel, changesButton, changesLabel };
    // A button held under Enter is pressed again and again by the browser, which would answer card after card or undo change after change. Only a step by a pixel repeats.
    const holding = (event) => {
      if (!event.repeat || (event.key !== 'Enter' && event.key !== ' ')) return;
      const pressed = event.target.closest?.('button');
      if (pressed && !STEP_ACTIONS.has(pressed.dataset.action)) event.preventDefault();
    };
    root.addEventListener('keydown', holding);
    bar.addEventListener('keydown', holding);
    view.feed = createKernFeed({ root: feedRoot, host: panelHost(FEED) });
    view.changes = createKernChanges({ root: changesRoot, host: panelHost(CHANGES) });

    input.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      event.preventDefault();
      const found = view.model ? pairFromQuery(input.value, view.model) : null;
      if (!found) {
        toast(`No pair of letters “${input.value}” in the kern inventory`);
        return;
      }
      input.blur();
      setCursor({ row: found.lead, col: found.follow });
      grid.focus();
    });
    grid.addEventListener('click', (event) => {
      const listed = event.target.closest?.('[data-at]');
      if (listed && view.list) {
        const item = view.list[Number(listed.dataset.at)];
        if (item?.cursor) goListed(Number(listed.dataset.at));
        return;
      }
      const canvas = event.target.closest?.('canvas[data-row]');
      if (!canvas || view.cell.width === 0) return;
      const col = view.axes.cols[Math.floor(event.offsetX / view.cell.width)];
      if (col !== undefined) setCursor({ row: Number(canvas.dataset.row), col });
    });
    detail.addEventListener('click', (event) => {
      const option = event.target.closest?.('[data-facing]');
      if (option) setFacing(Number(option.dataset.facing));
    });
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      if (!view.model) return;
      view.colors = readColors();
      if (view.panel) {
        view.behind ??= 'paint';
        panelNow().render();
        return;
      }
      paintRows();
      renderDetail();
    });
  }

  function renderStatus() {
    const lines = view.error
      ? [{ level: 'error', text: view.error }]
      : [
          ...stalenessLines(view.model, writes.values, view.refreshError),
          ...journalLines(writes.values, writes.seenSeq),
          ...(writes.values?.payload?.apart?.error ? [{ level: 'error', text: `The apart marks cannot be read: ${writes.values.payload.apart.error}` }] : []),
          ...(writes.values?.payload?.feed?.error ? [{ level: 'error', text: `The feed’s kept answers cannot be read: ${writes.values.payload.feed.error}` }] : []),
          ...(writes.values?.payload?.approved?.error ? [{ level: 'error', text: `The approved changes cannot be read: ${writes.values.payload.approved.error}` }] : []),
        ];
    const nodes = [];
    for (const line of lines) {
      const node = el('p', `kern-status-line ${line.level}`, line.text);
      for (const [code, message] of line.issues ?? []) node.append(el('span', 'kern-issue', `${code}: ${message}`));
      nodes.push(node);
    }
    view.dom.status.replaceChildren(...nodes);
    view.dom.status.hidden = nodes.length === 0;
    if (!view.model) {
      view.dom.counts.hidden = true;
      return;
    }
    const doc = view.model.doc;
    let kerned = 0;
    let unbuilt = 0;
    for (const id of doc.pairs.keys()) {
      if (valueOf(id) !== 0) kerned += 1;
      if (notInFont(view.model, writes.values, id)) unbuilt += 1;
    }
    const withPairs = doc.rune_pairs.filter((entry) => entry.pairs.length > 0).length;
    const unsent = writes.unsent();
    const split = splitNow().count;
    view.dom.counts.textContent = `${formatCount(doc.pairs.length)} facing pairs`;
    view.dom.counts.hidden = false;
    const rows = countRows({ runePairs: withPairs, facingPairs: doc.pairs.length, kerned, unbuilt, unsent, split });
    view.dom.countsBody.replaceChildren(
      ...rows.map((row) => {
        const line = el('tr', row.sub ? 'sub' : null);
        const term = el('th', null, row.label);
        term.scope = 'row';
        if (row.title) line.title = row.title;
        line.append(term, el('td', null, row.value));
        return line;
      }),
    );
  }

  // The grid pane: the whole grid, or in list mode the listed pairs alone, with the line above it.
  function renderPane() {
    const listing = Boolean(view.list);
    view.cell = {
      width: (gridCellPixels(view.model, listing ? view.list.map((item) => item.entry).filter(Boolean) : []) + CELL_SLACK) * GRID_SCALE,
      height: CELL_TOP + STAGE_ROWS * GRID_SCALE + CELL_BOTTOM,
    };
    view.dom.panes.classList.toggle('listing', listing);
    const grid = view.dom.grid;
    grid.setAttribute('role', listing ? 'listbox' : 'grid');
    grid.setAttribute(
      'aria-label',
      listing
        ? 'The listed pairs of letters, in the link’s order; e, s, d and f move the cursor, - and = tighten and loosen the two letters'
        : 'Kerning grid: the leading letter down the side, the following letter across the top; e, s, d and f move the cursor, - and = tighten and loosen the two letters',
    );
    view.dom.listLine.hidden = !listing || Boolean(view.panel);
    view.dom.sections.hidden = listing || !hasMarks(view.model);
    for (const node of view.dom.sections.querySelectorAll('button[data-section]')) node.setAttribute('aria-pressed', String(!view.panel && node.dataset.section === view.section));
    if (listing) {
      const leave = button('Show the whole grid', 'kern-list-leave', 'Leave the list for the grid of every pair of letters, keeping the focused pair; the browser’s Back returns to the list');
      view.dom.listLine.replaceChildren(el('span', null, listLine(view.list)), ' ', leave);
      renderList();
    } else {
      view.dom.listLine.replaceChildren();
      renderGrid();
    }
  }

  // List mode's pane: one row a listed pair, in the list's order, each its letters' names or its two shapes', its grid cell, and why it has nothing to draw when it has nothing.
  function renderList() {
    const list = el('ol', 'kern-list');
    list.setAttribute('role', 'presentation');
    list.style.setProperty('--kern-cell-width', `${view.cell.width}px`);
    list.style.setProperty('--kern-cell-height', `${view.cell.height}px`);
    const rows = [];
    const canvases = [];
    for (const [at, item] of view.list.entries()) {
      const row = el('li', 'kern-list-row');
      row.dataset.at = String(at);
      const note = listedNote(item);
      let label;
      if (item.cursor) {
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        label = el(
          'span',
          'kern-list-label',
          item.id === null ? `${view.model.doc.runes[item.cursor.row].label}${view.model.doc.runes[item.cursor.col].label}` : pairLabel(view.model, item.id),
        );
      } else {
        row.classList.add('unknown');
        label = el('code', 'kern-list-label', item.name);
      }
      label.title = item.name;
      const canvas = el('canvas', 'kern-list-canvas');
      row.append(label, canvas);
      if (note) row.append(el('span', `kern-list-note${note.unknown ? ' unknown' : ''}`, note.text));
      list.append(row);
      rows.push(row);
      canvases.push(canvas);
    }
    view.dom.grid.replaceChildren(list);
    view.dom.rows = new Map();
    view.dom.cursor = null;
    view.dom.head = null;
    view.dom.listRows = rows;
    view.dom.listCanvases = canvases;
    paintRows();
    placeCursor(false);
  }

  function renderGrid() {
    const { model } = view;
    const inner = el('div', 'kern-grid-inner');
    inner.style.setProperty('--kern-cell-width', `${view.cell.width}px`);
    inner.style.setProperty('--kern-cell-height', `${view.cell.height}px`);
    view.axes = sectionAxes(model, view.section);
    const head = el('div', 'kern-cols');
    head.append(el('span', 'kern-corner', 'first ↓ second →'));
    for (const index of view.axes.cols) {
      const rune = model.doc.runes[index];
      // A mark labeled by its character is set upright and larger, since a punctuation mark turned on its side with the letters' names is hard to tell from its neighbors.
      const label = el('span', rune.glyph && rune.label !== rune.name ? 'kern-col mark' : 'kern-col', rune.label);
      label.title = rune.name;
      head.append(label);
    }
    inner.append(head);
    const rows = new Map();
    for (const index of view.axes.rows) {
      const rune = model.doc.runes[index];
      const row = el('div', 'kern-row');
      const label = el('span', 'kern-row-label', rune.label);
      label.title = rune.name;
      if (rune.glyph && rune.label !== rune.name) label.append(' ', el('span', 'kern-mark-name', rune.name));
      const canvas = el('canvas', 'kern-row-canvas');
      canvas.dataset.row = String(index);
      row.append(label, canvas);
      inner.append(row);
      rows.set(index, canvas);
    }
    const cursor = el('div', 'kern-cursor');
    inner.append(cursor);
    view.dom.grid.replaceChildren(inner);
    view.dom.rows = rows;
    view.dom.cursor = cursor;
    view.dom.head = head;
    view.dom.listRows = [];
    view.dom.listCanvases = [];
    paintRows();
    placeCursor(false);
  }

  function paintRows() {
    contextNow();
    if (view.list) {
      for (const [at, item] of view.list.entries()) paintCell(cellContext(view.dom.listCanvases[at], view.cell.width), 0, item.entry);
      return;
    }
    for (const row of view.dom.rows.keys()) paintRow(row);
  }

  // Show the section that holds the grid cursor, drawing the grid again when it is another one. Whether the grid was drawn again.
  function syncSection() {
    if (!view.model || view.list) return false;
    const section = sectionOf(view.model, view.cursor);
    if (section === view.section) return false;
    view.section = section;
    renderPane();
    return true;
  }

  // Show a section of the grid, moving the cursor into it when it is outside (`sectionCursor`).
  function setSection(section) {
    if (!view.model || view.list || section === view.section) return;
    setCursor(sectionCursor(view.model, section, view.cursor));
    if (view.section !== section) {
      // The cursor names a pair of another section only when this one has no row or column to hold it.
      view.section = section;
      renderPane();
    }
  }

  // A canvas `width` wide and a cell high, set up for a cell's text.
  function cellContext(canvas, width) {
    const context = sizedContext(canvas, width, view.cell.height);
    context.font = '9px system-ui, sans-serif';
    context.textBaseline = 'alphabetic';
    return context;
  }

  function paintRow(row) {
    const { model, cell } = view;
    const context = cellContext(view.dom.rows.get(row), cell.width * view.axes.cols.length);
    for (const [at, col] of view.axes.cols.entries()) paintCell(context, at * cell.width, runePairAt(model, row, col));
  }

  // One cell at `x0` of a row's canvas, a grid row's or a listed pair's: the rune pair's representative facing pair at its value, the value, `×N` for several facing pairs, the reach chip, the kerned-differently mark, and the dashed outline of a value the built font lacks. A rune pair with no facing pair leaves the cell blank.
  function paintCell(context, x0, entry) {
    const { model, colors, cell } = view;
    context.fillStyle = colors.guide;
    context.fillRect(x0, 0, 1, cell.height);
    const draw = cellDrawList(model, entry, valueOf);
    if (!draw) return;
    paintSquares(context, draw.squares, {
      scale: GRID_SCALE,
      originX: x0 + (STAGE_MARGIN - Math.min(draw.minX, 0)) * GRID_SCALE,
      originY: CELL_TOP,
      colors,
      clip: { left: x0 + 1, right: x0 + cell.width },
    });
    context.fillStyle = colors.text;
    context.textAlign = 'left';
    if (draw.value !== 0) context.fillText(signed(draw.value), x0 + 2, CELL_TOP - 3);
    if (draw.count > 1) {
      context.fillStyle = colors.muted;
      context.textAlign = 'right';
      context.fillText(`×${draw.count}`, x0 + cell.width - 2, CELL_TOP - 3);
    }
    const chip = reachChip(model, entry);
    if (chip) {
      context.fillStyle = colors.muted;
      context.textAlign = 'left';
      context.fillText(GRID_CHIPS[chip] ?? chip, x0 + 2, cell.height - 2);
    }
    if (entry.pairs.some((id) => view.split.pairs.has(id))) {
      context.fillStyle = colors.differs;
      context.textAlign = 'center';
      context.font = 'bold 11px system-ui, sans-serif';
      context.fillText('≠', x0 + cell.width / 2, CELL_TOP - 2);
      context.font = '9px system-ui, sans-serif';
    }
    if (entry.pairs.some((id) => notInFont(model, writes.values, id))) {
      context.strokeStyle = colors.mark;
      context.setLineDash([3, 2]);
      context.strokeRect(x0 + 1.5, 1.5, cell.width - 3, cell.height - 3);
      context.setLineDash([]);
    }
  }

  function placeCursor(scroll = true) {
    if (view.list) {
      const at = listedAt(view.list, view.cursor, selectedPair(), view.listAt);
      view.listAt = at;
      for (const [index, row] of view.dom.listRows.entries()) if (row.hasAttribute('aria-selected')) row.setAttribute('aria-selected', String(index === at));
      if (scroll && at >= 0) view.dom.listRows[at].scrollIntoView({ block: 'nearest' });
      return;
    }
    const canvas = view.dom.rows.get(view.cursor.row);
    const at = view.axes.cols.indexOf(view.cursor.col);
    if (!view.dom.cursor) return;
    view.dom.cursor.hidden = !canvas || at < 0;
    if (!canvas || at < 0) return;
    const left = canvas.offsetLeft + at * view.cell.width;
    const top = canvas.offsetTop;
    const box = view.dom.cursor;
    box.style.left = `${left}px`;
    box.style.top = `${top}px`;
    if (!scroll) return;
    const grid = view.dom.grid;
    const labelWidth = canvas.offsetLeft;
    const headHeight = view.dom.head.offsetHeight;
    if (left - labelWidth < grid.scrollLeft) grid.scrollLeft = left - labelWidth;
    if (left + view.cell.width > grid.scrollLeft + grid.clientWidth) grid.scrollLeft = left + view.cell.width - grid.clientWidth;
    if (top - headHeight < grid.scrollTop) grid.scrollTop = top - headHeight;
    if (top + view.cell.height > grid.scrollTop + grid.clientHeight) grid.scrollTop = top + view.cell.height - grid.clientHeight;
  }

  function stage(draw, scale = STAGE_SCALE) {
    const pixels = draw.maxX - draw.minX + 1 + 2 * STAGE_MARGIN;
    const width = pixels * scale;
    const height = STAGE_ROWS * scale;
    const canvas = el('canvas', 'kern-stage');
    const context = sizedContext(canvas, width, height);
    paintGuides(context, { width, scale, originX: 0, originY: 0, color: view.colors.guide });
    paintSquares(context, draw.squares, {
      scale,
      originX: (STAGE_MARGIN - draw.minX) * scale,
      originY: 0,
      colors: view.colors,
    });
    return canvas;
  }

  function gapLine(closest, suffix = '') {
    const gap = inkGapText(closest);
    return el('span', `kern-gap ${gap.level}`.trim(), gap.text + suffix);
  }

  function facingRow(id, index) {
    const { model } = view;
    const { values } = writes;
    const doc = model.doc;
    const pair = doc.pairs[id];
    const value = valueOf(id);
    const text = pair.witness === null ? null : doc.texts[pair.witness];
    const draw = text ? textDrawList(model, text, valueOf, pair.at) : pairDrawList(model, pair.member, value);
    const row = el('li', 'kern-facing-row');
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', String(index === view.facing));
    row.dataset.facing = String(index);
    const follows = followsLetters(model, values, id);
    if (view.scopeMode === SCOPE_LETTERS && follows) row.classList.add('in-scope');
    const what = el('div', 'kern-what');
    const notation = text ? text.notation : `${doc.glyphs[pair.member[0]].name} | ${doc.glyphs[pair.member[1]].name}`;
    what.append(el('code', null, notation));
    what.append(
      el(
        'span',
        null,
        `${doc.sides[pair.lead].name} | ${doc.sides[pair.follow].name} · ${pair.members} glyph pair${pair.members === 1 ? '' : 's'} · ${reachText(pair.reach)} · ${configNames(model, pair.configs)}`,
      ),
    );
    if (text && text.config !== 0) what.append(el('span', null, `witnessed under ${doc.configs[text.config]}`));
    if (!text) what.append(el('span', 'kern-mark', 'No witness text: the two shapes are drawn alone.'));
    const drawings = drawingsOf(pair).map((member) => pairDrawList(model, member, value));
    if (drawings.length > 0) {
      what.append(
        el('span', null, `${drawings.length} drawings: a side mixes shapes no record can tell apart, so each is drawn below and the closest ink is the worst of them`),
      );
      what.append(gapLine(worstInk([draw.closest, ...drawings.map((one) => one.closest)]), ` (worst of ${drawings.length + 1})`));
      const shelf = el('div', 'kern-drawings');
      for (const one of drawings) shelf.append(stage(one));
      what.append(shelf);
    } else {
      what.append(gapLine(draw.closest));
    }
    const source = deciderText(decidersOf(model, values, id));
    what.append(el('span', null, source ? `decided by ${source}` : 'no record: the default spacing'));
    if (view.scopeMode === SCOPE_LETTERS && !follows) {
      what.append(el('span', 'kern-keeps', `keeps its own value${source ? `, from ${source}` : ''}: a change to the two letters does not move it`));
    }
    const edit = writes.editOf(id);
    if (edit) what.append(el('span', `kern-pending ${edit.state}`, `changed here, ${EDIT_STATES[edit.state]}`));
    if (view.split.pairs.has(id)) what.append(el('span', 'kern-differs', 'kerned differently from its relatives, listed below'));
    if (isApart(model, values, id)) what.append(el('span', 'kern-apart', 'kerned apart from its relatives on purpose (p takes the mark off)'));
    if (notInFont(model, values, id)) what.append(el('span', 'kern-mark', `not in the built font yet, which has ${signed(builtValue(model, values, id))}`));
    const number = el('div', `kern-value${value === 0 ? ' zero' : ''}`, signed(value));
    row.append(stage(draw), what, number);
    return row;
  }

  // A facing pair whose second shape is not the selected pair's, as one line: its two sides, its marks and its value. Selecting it opens its group in full.
  function compactFacingRow(id, index) {
    const { model } = view;
    const { values } = writes;
    const row = el('li', 'kern-facing-row compact');
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', 'false');
    row.dataset.facing = String(index);
    const what = el('div', 'kern-what');
    what.append(el('code', null, pairLabel(model, id)));
    if (view.split.pairs.has(id)) what.append(el('span', 'kern-differs', '≠'));
    if (notInFont(model, values, id)) what.append(el('span', 'kern-mark', 'not built'));
    const value = valueOf(id);
    row.append(what, el('div', `kern-value${value === 0 ? ' zero' : ''}`, signed(value)));
    return row;
  }

  function joinedRow(groupId) {
    const { model } = view;
    const doc = model.doc;
    const group = doc.joined[groupId];
    const row = el('li', 'kern-joined-row');
    const what = el('div', 'kern-what');
    const text = group.witness === null ? null : doc.texts[group.witness];
    what.append(el('code', null, text ? text.notation : `${doc.glyphs[group.member[0]].name} ${doc.glyphs[group.member[1]].name}`));
    what.append(
      el(
        'span',
        null,
        `${group.lead_stance} joins ${group.follow_stance} ${heightPhrase(group.height)} · ${group.members} glyph pair${group.members === 1 ? '' : 's'} · ${configNames(model, group.configs)}`,
      ),
    );
    if (text) {
      const draw = textDrawList(model, text, valueOf, group.at);
      row.append(stage(draw), what);
    } else {
      what.append(el('span', 'kern-mark', 'No witness text.'));
      row.append(what);
    }
    return row;
  }

  function manualRow({ id, focus }) {
    const { model } = view;
    const text = model.doc.texts[id];
    const row = el('li', 'kern-manual-row');
    const draw = textDrawList(model, text, valueOf, focus.gap);
    const what = el('div', 'kern-what');
    what.append(el('code', null, text.notation));
    if (!focus.joined) what.append(gapLine(draw.closest));
    row.append(stage(draw), what);
    return row;
  }

  // Whether list mode has no listed pair the inventory knows to select, so the cursor names no pair.
  function unlisted() {
    return Boolean(view.list) && listedAt(view.list, view.cursor) < 0;
  }

  function currentEntry() {
    return view.model && !unlisted() ? runePairAt(view.model, view.cursor.row, view.cursor.col) : null;
  }

  function pairKeyOf(entry) {
    return `${view.model.doc.runes[entry.lead].name}:${view.model.doc.runes[entry.follow].name}`;
  }

  // The scope the detail panel's keys set: the selected facing pair's, or the two letters'.
  function selectedScope() {
    const entry = currentEntry();
    if (!hasFacingPairs(entry)) return null;
    if (view.scopeMode === SCOPE_LETTERS) return lettersScope(view.model, entry);
    return facingScope(view.model, entry.pairs[view.facing] ?? entry.pairs[0]);
  }

  // The value the selected scope stands at: the two letters' value, or the selected facing pair's.
  function scopeValue(entry) {
    if (view.scopeMode === SCOPE_LETTERS) return writes.lettersValueOf(entry);
    return valueOf(entry.pairs[view.facing] ?? entry.pairs[0]);
  }

  function renderScope(entry) {
    const parts = view.dom.scope;
    const doc = view.model.doc;
    const lead = doc.runes[entry.lead];
    const follow = doc.runes[entry.follow];
    parts.lettersButton.textContent = `All unjoined ${lead.label}${follow.label}`;
    parts.facingButton.setAttribute('aria-pressed', String(view.scopeMode === SCOPE_FACING));
    parts.lettersButton.setAttribute('aria-pressed', String(view.scopeMode === SCOPE_LETTERS));
    const scope = selectedScope();
    const block = blockOf(writes.values, scope.rune);
    const record = scopeRecord(writes.values, scope);
    const edit = writes.editFor(scope);
    const file = block?.file ?? `${scope.rune}.yaml`;
    const recordNodes = [el('span', 'kern-file', file)];
    if (record) recordNodes.push(el('code', null, record.line ?? `- ${record.text}`));
    else if (scope.scope === SCOPE_LETTERS) recordNodes.push(el('span', null, ` holds no record that names only ${lead.label} and ${follow.label}`));
    else recordNodes.push(el('span', null, ` holds no record of ${scope.lead} | ${scope.follow} of its own`));
    if (edit) recordNodes.push(el('span', `kern-pending ${edit.state}`, ` — ${edit.by === null ? 'dropping it' : `setting ${signed(edit.by)}`}, ${EDIT_STATES[edit.state]}`));
    parts.record.replaceChildren(...recordNodes);
    if (block?.refusal) parts.record.append(el('span', 'kern-refusal', `The editor cannot write this file’s kern block: ${block.refusal}`));
    parts.amount.textContent = signed(scopeValue(entry));
    parts.why.textContent = record?.why ? `why: ${record.why}` : '';
    parts.why.hidden = !record?.why;
    const message = view.messages.get(pairKeyOf(entry));
    parts.message.textContent = message?.text ?? '';
    parts.message.className = `kern-message ${message?.level ?? ''}`.trim();
    parts.message.hidden = !message;
    const noteOpen = Boolean(view.note && view.note.key === scope.key);
    parts.noteForm.hidden = !noteOpen;
    if (noteOpen && parts.noteInput.value !== view.note.draft) parts.noteInput.value = view.note.draft;
  }

  function renderDetail() {
    const { model } = view;
    if (!model) return;
    const typing = document.activeElement === view.dom.scope.noteInput;
    contextNow();
    if (unlisted()) {
      view.dom.detail.replaceChildren(el('p', 'kern-empty', 'No listed pair names two letters the kern inventory has; the list says what it lacks.'));
      return;
    }
    const doc = model.doc;
    const lead = doc.runes[view.cursor.row];
    const follow = doc.runes[view.cursor.col];
    const entry = currentEntry();
    const nodes = [];
    const heading = el('h3', null, `${lead.label} → ${follow.label}`);
    const chip = entry ? reachChip(model, entry) : null;
    if (chip) heading.append(el('span', 'kern-chip', chip));
    nodes.push(heading);
    if (!hasFacingPairs(entry)) {
      nodes.push(el('p', 'kern-empty', 'These two letters have no facing pair: they never meet at a break.'));
    } else {
      renderScope(entry);
      nodes.push(view.dom.scope.box);
      const list = el('ol', 'kern-facing');
      list.setAttribute('role', 'listbox');
      list.setAttribute('aria-label', 'Facing pairs');
      const selected = model.doc.pairs[entry.pairs[view.facing] ?? entry.pairs[0]].follow;
      const several = new Set(entry.pairs.map((id) => model.doc.pairs[id].follow)).size > 1;
      if (several) nodes.push(view.dom.expand);
      let shown = null;
      for (const index of facingOrder(model, entry)) {
        const id = entry.pairs[index];
        const follow = model.doc.pairs[id].follow;
        if (several && follow !== shown) {
          const head = el('li', 'kern-facing-head', `before ${sideLabel(model, follow)}`);
          head.setAttribute('role', 'presentation');
          list.append(head);
          shown = follow;
        }
        list.append(follow === selected || view.expandAll ? facingRow(id, index) : compactFacingRow(id, index));
      }
      nodes.push(list);
      renderRelatives();
      nodes.push(view.dom.relatives);
    }
    if (entry && entry.joined.length > 0) {
      nodes.push(el('h4', null, 'Joined, not kerned'));
      const list = el('ol', 'kern-joined');
      for (const id of entry.joined) list.append(joinedRow(id));
      nodes.push(list);
    }
    const manual = manualTexts(model, entry);
    if (manual.length > 0) {
      nodes.push(el('h4', null, 'In the Manual'));
      const list = el('ul', 'kern-manual');
      for (const found of manual) list.append(manualRow(found));
      nodes.push(list);
    }
    view.dom.detail.replaceChildren(...nodes);
    if (typing && view.note) view.dom.scope.noteInput.focus();
  }

  function announce() {
    const { model } = view;
    if (unlisted()) return;
    const entry = currentEntry();
    const lead = model.doc.runes[view.cursor.row].label;
    const follow = model.doc.runes[view.cursor.col].label;
    view.dom.live.textContent = hasFacingPairs(entry)
      ? `${lead} before ${follow}: ${entry.pairs.length} facing pair${entry.pairs.length === 1 ? '' : 's'}, the first at ${signed(valueOf(entry.rep ?? entry.pairs[0]))}`
      : `${lead} before ${follow}: no facing pair`;
  }

  function writeState({ push = false } = {}) {
    if (view.panel) {
      writeSelection({ pair: null, facing: null, pairs: null, feed: view.panel === FEED ? (view.feedKey ?? FEED_NEXT) : null, changes: view.panel === CHANGES ? (view.changesKey ?? CHANGES_ALL) : null }, { push });
      return;
    }
    const selection = unlisted() ? { pair: null, facing: null } : stateFromSelection(view.model, view.cursor, view.facing);
    writeSelection({ ...selection, pairs: view.list ? pairListText(view.listed) : null, feed: null, changes: null }, { push });
  }

  // What a panel draws from and writes through.
  function panelHost(panel) {
    return {
      el,
      button,
      sizedContext,
      toast,
      model: () => view.model,
      values: () => writes.values,
      colors: () => view.colors,
      valueOf,
      clickUndo,
      unsent: writes.unsent,
      say: (text) => {
        view.dom.live.textContent = text;
      },
      keeping: writes.keeping,
      refusal: writes.refusal,
      answer: (given) => {
        // The answer moves the drawings at once, before its reply redraws anything.
        view.context = null;
        view.behind ??= 'paint';
        return writes.answer(given);
      },
      approve: writes.approve,
      approvalOf: writes.approvalOf,
      write: (key, { push = false } = {}) => {
        if (panel === FEED) view.feedKey = key;
        else view.changesKey = key;
        if (root.hidden || view.panel !== panel) return;
        writeState({ push });
        countPanels();
      },
      openPair: (id) => {
        leavePanel();
        if (id !== null) goTo(selectionOfPair(view.model, id));
        view.dom.grid.focus();
      },
    };
  }

  // Put a panel in the place of the grid or of the other panel, on the card `key` names. With `push` it is a new history entry, so the browser's Back returns to what was there.
  function openPanel(panel, key, { push = false } = {}) {
    if (view.panel !== panel) {
      panelNow()?.close();
      view.panel = panel;
      view.note = null;
      if (view.missed || view.giving) view.behind ??= 'paint';
      dropGiving();
      view.missed = false;
      showPanel();
    }
    if (panel === FEED) view.feedKey = key;
    else view.changesKey = key;
    if (push) writeState({ push });
    panelNow().open(key);
    countPanels();
  }

  // Show the grid again, drawn from the values as they stand.
  function closePanel() {
    if (!view.panel) return;
    panelNow().close();
    view.panel = null;
    showPanel();
    const { behind } = view;
    view.behind = null;
    if (behind === 'build') renderPane();
    else if (behind === 'paint') paintRows();
    if (behind) renderDetail();
    placeCursor();
  }

  // Close the panel for a move into the grid, as a new history entry, so the browser's Back returns to the card.
  function leavePanel() {
    if (!view.panel) return;
    closePanel();
    writeState({ push: true });
  }

  function showPanel() {
    view.dom.panes.hidden = Boolean(view.panel);
    view.dom.listLine.hidden = Boolean(view.panel) || !view.list;
    view.dom.feedButton.setAttribute('aria-pressed', String(view.panel === FEED));
    view.dom.changesButton.setAttribute('aria-pressed', String(view.panel === CHANGES));
    for (const node of view.dom.sections.querySelectorAll('button[data-section]')) node.setAttribute('aria-pressed', String(!view.panel && node.dataset.section === view.section));
  }

  // Put how many cards the feed has open, and how many changes are not approved, on their buttons: an open panel's at once, since it has them, and the rest once no change has come for a while.
  function countPanels() {
    clearTimeout(view.countTimer);
    const counts = {
      [FEED]: () => {
        const count = view.feed.openCount();
        view.dom.feedLabel.textContent = count === null ? 'Feed' : `Feed ${formatCount(count)}`;
      },
      [CHANGES]: () => {
        const standing = view.changes.standing();
        view.dom.changesLabel.textContent = standing === null || standing.total === 0 ? 'Changes' : `Changes ${formatCount(standing.waiting)}`;
      },
    };
    if (!view.model) return;
    if (view.panel) counts[view.panel]();
    view.countTimer = setTimeout(() => {
      if (view.model) for (const panel of [FEED, CHANGES]) if (panel !== view.panel) counts[panel]();
    }, FEED_COUNT_MS);
  }

  // Move the cursor to the listed pair at `at`, and when it is a facing pair, select it.
  function goListed(at) {
    setCursor(view.list[at].cursor, { at });
  }

  // Bring the detail panel's row of the facing pair that the list names into sight.
  function showListed() {
    const item = view.list?.[view.listAt];
    if (item && item.id !== null && item.id === selectedPair()) view.dom.detail.querySelector('[data-facing][aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }

  // Move the cursor to a pair of letters, leaving list mode first when the pair is not a listed one; `at` is the listed pair it is, when a move in the list chose it. With `push` the move is a new history entry; leaving list mode makes one either way.
  function setCursor(cursor, { push = false, at = null } = {}) {
    if (!view.model) return;
    leavePanel();
    const leaving = Boolean(view.list) && listedAt(view.list, cursor) < 0;
    if (leaving) leaveList();
    const previous = selectedPair();
    view.cursor = cursor;
    if (at !== null) view.listAt = at;
    const item = at === null ? null : view.list[at];
    view.facing = item && item.id !== null ? listedFacing(currentEntry(), item) : carriedFacing(view.model, currentEntry(), previous);
    view.note = null;
    dropGiving();
    view.opened.clear();
    syncSection();
    placeCursor();
    if (!redrawMissed()) renderDetail();
    showListed();
    announce();
    writeState({ push: push && !leaving });
  }

  function setFacing(index, { push = false } = {}) {
    const entry = currentEntry();
    if (!hasFacingPairs(entry)) return;
    const before = view.model.doc.pairs[entry.pairs[view.facing] ?? entry.pairs[0]].follow;
    view.facing = moveFacing(index, 0, entry.pairs.length);
    view.opened.clear();
    dropGiving();
    if (!view.expandAll && view.model.doc.pairs[entry.pairs[view.facing]].follow !== before) {
      // Another second shape: its group opens in full and the one left collapses.
      renderDetail();
      view.dom.detail.querySelector('[data-facing][aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
    } else {
      for (const option of view.dom.detail.querySelectorAll('[data-facing]')) {
        const selected = Number(option.dataset.facing) === view.facing;
        option.setAttribute('aria-selected', String(selected));
        if (selected) option.scrollIntoView({ block: 'nearest' });
      }
      if (view.scopeMode === SCOPE_FACING) renderScope(entry);
      renderRelatives();
    }
    if (view.list) placeCursor();
    writeState({ push });
  }

  // Leave list mode for the whole grid, keeping the focused pair, as a new history entry, so the browser's Back returns to the list.
  function leaveList() {
    view.listed = [];
    view.listText = null;
    view.list = null;
    view.listAt = -1;
    if (view.model) view.section = sectionOf(view.model, view.cursor);
    renderPane();
    renderStatus();
    writeState({ push: true });
  }

  function resolveList() {
    view.list = view.model && view.listed.length > 0 ? resolvePairList(view.model, view.listed) : null;
  }

  // Take the hash's `pairs`, and when it lists other pairs than the view holds, draw the grid pane again for them once the inventory is loaded. Whether the list moved.
  function takeList(pairs) {
    const listed = parsePairList(pairs);
    const text = pairListText(listed);
    if (text === view.listText) return false;
    view.listed = listed;
    view.listText = text;
    view.listAt = -1;
    if (view.model) {
      resolveList();
      renderPane();
      renderStatus();
    }
    return true;
  }

  function setScope(mode) {
    view.scopeMode = mode;
    view.note = null;
    if (!redrawMissed()) renderDetail();
  }

  // Redraw what a change to the values or the edits moves: the grid's cells, the detail panel and the status lines.
  function redraw() {
    redrawPanes();
    renderStatus();
  }

  // The open panel, or the grid's cells and the detail panel, with the counts on the panels' buttons.
  function redrawPanes() {
    view.context = null;
    view.missed = false;
    if (view.panel) {
      view.behind ??= 'paint';
      panelNow().refresh();
    } else {
      paintRows();
      renderDetail();
    }
    countPanels();
  }

  function setMessage(scope, message) {
    const key = `${scope.rune}:${scope.followRune}`;
    if (message) view.messages.set(key, message);
    else view.messages.delete(key);
  }

  function step(scope, value, delta) {
    const by = value + delta;
    if (Math.abs(by) > BY_LIMIT) {
      toast(`A kern value stays within ${BY_LIMIT} pixels either way`);
      return;
    }
    writes.change(scope, by);
  }

  function editScope(action) {
    const entry = currentEntry();
    const scope = selectedScope();
    if (!scope) {
      toast('These two letters never meet at a break, so there is nothing to kern');
      return;
    }
    if (action === 'kern-tighten' || action === 'kern-loosen') {
      step(scope, scopeValue(entry), action === 'kern-tighten' ? -1 : 1);
    } else if (action === 'kern-drop') {
      if (!scopeRecord(writes.values, scope) && !writes.editFor(scope)) {
        toast('This scope has no record of its own to drop');
        return;
      }
      writes.change(scope, null);
    } else if (action === 'kern-note') {
      openNote(scope);
    }
  }

  function openNote(scope) {
    const record = scopeRecord(writes.values, scope);
    const edit = writes.editFor(scope);
    if (!record && (!edit || edit.by === null)) {
      toast('This scope has no record of its own to hold a note; give it a value first');
      return;
    }
    view.note = { key: scope.key, draft: edit?.why ?? record?.why ?? '' };
    renderScope(currentEntry());
    view.dom.scope.noteInput.focus();
    view.dom.scope.noteInput.select();
  }

  function closeNote() {
    view.note = null;
    if (!redrawMissed()) renderScope(currentEntry());
    view.dom.detail.focus();
  }

  function saveNote() {
    const scope = selectedScope();
    if (!scope || !view.note || view.note.key !== scope.key) return;
    const edit = writes.editFor(scope);
    const record = scopeRecord(writes.values, scope);
    const by = edit && edit.by !== null ? edit.by : record?.by;
    const why = view.dom.scope.noteInput.value;
    view.note = null;
    if (by === undefined || by === null) {
      redrawMissed();
      return;
    }
    writes.change(scope, by, { why, now: true });
    view.dom.detail.focus();
  }

  function editLetters(action) {
    const entry = currentEntry();
    if (!hasFacingPairs(entry)) {
      toast('These two letters never meet at a break, so there is nothing to kern');
      return;
    }
    const scope = lettersScope(view.model, entry);
    step(scope, writes.lettersValueOf(entry), action === 'kern-letters-tighten' ? -1 : 1);
  }

  async function loadInventory() {
    const asked = writes.asked();
    const [inventory, values] = await Promise.all([
      fetchJson('kern/inventory'),
      fetchJson('kern').catch((error) => ({ ok: false, status: 0, body: null, error })),
    ]);
    if (!inventory.ok) {
      view.error = inventory.body?.error ?? `GET kern/inventory answered ${inventory.status}`;
      view.model = null;
      return;
    }
    const refusal = inventoryRefusal(inventory.body);
    if (refusal) {
      view.error = refusal;
      view.model = null;
      return;
    }
    view.error = null;
    const before = view.model;
    for (const rune of inventory.body.runes) if (rune.label === rune.name && MARK_LABELS[rune.name]) rune.label = MARK_LABELS[rune.name];
    view.model = indexInventory(inventory.body);
    if (before) {
      writes.rebase(before);
      view.feed.forget();
      view.changes.forget();
    }
    const { error, stale } = writes.receive(values, asked);
    view.context = null;
    dropGiving();
    view.refreshError = error;
    if (!error && !stale) view.drawn = drawnOf(values.body);
    view.colors = readColors();
    resolveList();
    if (view.panel) view.behind = 'build';
    else renderPane();
    countPanels();
  }

  async function load() {
    if (!view.dom) build();
    view.dom.status.replaceChildren(el('p', 'kern-status-line warn', 'Loading the kern inventory…'));
    view.dom.status.hidden = false;
    try {
      await loadInventory();
    } catch (error) {
      view.error = `The kern inventory did not load: ${error.message}`;
      view.model = null;
    }
    renderStatus();
  }

  function applySelection(pair, facing) {
    if (!view.model) return;
    const chosen = selectionFromState(view.model, pair, facing, view.list);
    view.cursor = chosen.cursor;
    view.facing = chosen.facing;
    dropGiving();
    syncSection();
    placeCursor();
    renderDetail();
    showListed();
  }

  // The panel a hash asks for and its card's key, or null for the grid.
  function panelAsked({ feed, changes }) {
    if (feed) return [FEED, feed];
    return changes ? [CHANGES, changes] : null;
  }

  // Show the view with the selection and the list of pairs, or the panel and its card, the URL hash names, loading the inventory the first time.
  async function show({ pair = null, facing = null, pairs = null, feed = null, changes = null } = {}) {
    const requested = { pair, facing, pairs, feed, changes };
    view.requested = requested;
    const panel = panelAsked(requested);
    const listMoved = panel ? false : takeList(pairs);
    if (!view.loading) view.loading = load();
    await view.loading;
    if (!view.model || view.requested.feed !== feed || view.requested.changes !== changes) return;
    if (panel) {
      openPanel(...panel);
      return;
    }
    closePanel();
    const before = stateFromSelection(view.model, view.cursor, view.facing);
    if (listMoved || !view.dom.detail.firstChild || before.pair !== pair || before.facing !== facing) applySelection(pair, facing);
  }

  // Load the inventory again after a load that failed (before the first build, or while the server restarted), and show the selection the hash last named.
  async function retryLoad() {
    view.loading = load();
    await view.loading;
    if (!view.model) return;
    const panel = panelAsked(view.requested);
    if (panel) openPanel(...panel);
    else applySelection(view.requested.pair, view.requested.facing);
  }

  // Fetch the values again, and the inventory too when the server holds another one, and redraw. A failed fetch keeps the values the view has and says so; a view whose inventory never loaded tries the load again.
  async function refresh() {
    if (view.pending || !view.dom) return;
    if (!view.model) {
      view.pending = retryLoad();
      try {
        await view.pending;
      } finally {
        view.pending = null;
      }
      return;
    }
    view.pending = (async () => {
      const asked = writes.asked();
      const values = await fetchJson('kern').catch((error) => ({ ok: false, status: 0, body: null, error }));
      const { error, stale } = writes.receive(values, asked);
      view.refreshError = error;
      if (error || stale) {
        renderStatus();
        return;
      }
      const drawn = drawnOf(values.body);
      const changed = drawn !== view.drawn;
      view.drawn = drawn;
      view.context = null;
      if (inventoryMoved(view.model, writes.values)) {
        const selection = stateFromSelection(view.model, view.cursor, view.facing);
        await loadInventory();
        if (view.model && view.panel) panelNow().open(view.panel === FEED ? view.feedKey : view.changesKey);
        else if (view.model) applySelection(selection.pair, selection.facing);
      } else if (changed && view.note) {
        view.missed = true;
      } else if (changed) {
        redrawPanes();
      }
      renderStatus();
    })();
    try {
      await view.pending;
    } finally {
      view.pending = null;
    }
  }

  function handle(action) {
    if (!view.model) return;
    const entry = currentEntry();
    if (action === 'kern-feed') {
      if (view.panel !== FEED) openPanel(FEED, view.feedKey ?? FEED_NEXT, { push: true });
    } else if (action === 'kern-changes') {
      if (view.panel !== CHANGES) openPanel(CHANGES, view.changesKey ?? CHANGES_ALL, { push: true });
    } else if (action.startsWith('kern-feed-')) {
      if (view.panel === FEED) view.feed.handle(action);
    } else if (action.startsWith('kern-changes-')) {
      if (view.panel === CHANGES) view.changes.handle(action);
    } else if (action === 'kern-up' || action === 'kern-down' || action === 'kern-left' || action === 'kern-right') {
      if (!view.list) setCursor(moveGridCursor(view.cursor, action, view.model.size, view.axes));
      else if (!unlisted()) goListed(moveListCursor(view.list, view.listAt, action));
    } else if (action === 'kern-prev-pair' || action === 'kern-next-pair') {
      const step = action === 'kern-next-pair' ? 1 : -1;
      const at = entry ? stepInOrder(facingOrder(view.model, entry), view.facing, step) : null;
      if (at === null) moveOn(step);
      else setFacing(at);
    } else if (action === 'kern-jump') {
      view.dom.input.focus();
      view.dom.input.select();
    } else if (action === 'kern-tighten' || action === 'kern-loosen' || action === 'kern-drop' || action === 'kern-note') {
      editScope(action);
    } else if (action === 'kern-letters-tighten' || action === 'kern-letters-loosen') {
      editLetters(action);
    } else if (action === 'kern-undo') {
      writes.undo();
    } else if (action === 'kern-next-listed' || action === 'kern-prev-listed') {
      moveOn(action === 'kern-next-listed' ? 1 : -1);
    } else if (action === 'kern-next-split' || action === 'kern-prev-split') {
      jumpSplit(action === 'kern-next-split' ? 1 : -1);
    } else if (action === 'kern-section') {
      if (view.list) toast('The list shows its own pairs; its button leaves it for the grid');
      else if (!hasMarks(view.model)) toast('The kern inventory has no punctuation marks, so the grid has one section');
      else setSection(nextSection(view.model, view.section));
    } else if (action === 'kern-compare') {
      setCompare(nextComparison(view.compare));
    } else if (action === 'kern-take' || action === 'kern-give' || action === 'kern-apart') {
      if (view.compare !== COMPARE_BOTH) toast('y, m and p act on the relatives; o shows them');
      else if (action === 'kern-take') takeRelatives();
      else if (action === 'kern-give') giveRelatives();
      else markApart();
    }
  }

  // Choose what the relatives section lists: the relatives, or the pairs with a like first or second shape.
  function setCompare(compare) {
    view.compare = compare;
    dropGiving();
    view.opened.clear();
    renderRelatives();
  }

  // The facing pair the detail panel has selected, or null for two letters with none.
  function selectedPair() {
    const entry = currentEntry();
    return hasFacingPairs(entry) ? (entry.pairs[view.facing] ?? entry.pairs[0]) : null;
  }

  // Select a facing pair. With `push` the move is one new history entry, so the browser's Back returns to the pair before.
  function goTo({ cursor, facing }, { push = false } = {}) {
    const moves = cursor.row !== view.cursor.row || cursor.col !== view.cursor.col;
    if (moves) setCursor(cursor, { push });
    setFacing(facing, { push: push && !moves });
  }

  // Move to the next (`step` 1) or the previous (`step` -1) facing pair kerned differently from its relatives, past the ones the feed asks about together with the selected pair.
  function jumpSplit(step) {
    const id = selectedPair();
    const split = splitNow();
    const found = nextSplit(view.model, split.pairs, view.cursor, view.facing, step, id === null ? null : askedWith(split, id));
    if (found) goTo(found);
    else toast(split.count > 0 ? 'No other shape pair is kerned differently from its relatives' : 'No shape pair is kerned differently from its relatives');
  }

  // Set the selected facing pair's own record to `value`.
  function takeValue(id, value) {
    if (value === valueOf(id)) {
      toast('This shape pair already has that value');
      return;
    }
    writes.change(facingScope(view.model, id), value);
  }

  // Set the selected facing pair to the value its relatives suggest.
  function takeRelatives() {
    const id = selectedPair();
    if (id === null) return;
    const { value, refusal } = valueToTake(contextNow(), id);
    if (refusal) toast(refusal);
    else takeValue(id, value);
  }

  // Give the selected facing pair's value to its closest relatives that have another (`askToGive`), each as its own record's change, once the key is pressed again on the list of them.
  function giveRelatives() {
    const id = selectedPair();
    if (id === null) return;
    const context = contextNow();
    const count = (ids) => `${ids.length} relative${ids.length === 1 ? '' : 's'}`;
    if (stillAsked(context, view.giving, id)) {
      const { value, ids } = view.giving;
      dropGiving(`${signed(value)} given to ${count(ids)}`);
      for (const target of ids) writes.change(facingScope(view.model, target), value, { now: true, quiet: true });
      redraw();
      return;
    }
    const { refusal, ...asked } = askToGive(context, id);
    if (refusal) {
      toast(refusal);
      return;
    }
    view.giving = asked;
    renderRelatives();
    view.dom.relatives.querySelector('.kern-giving')?.scrollIntoView({ block: 'nearest' });
    view.dom.live.textContent = `Set ${count(asked.ids)} to ${signed(asked.value)}? m again to confirm, Escape to cancel`;
  }

  // Leave the relatives `m` asked about as they are.
  function cancelGiving() {
    if (!view.giving) return;
    dropGiving('The relatives were left as they are');
    renderRelatives();
  }

  function apartBody(ids, apart) {
    return { pairs: ids.map((id) => ({ lead: view.model.doc.sides[view.model.doc.pairs[id].lead].name, follow: view.model.doc.sides[view.model.doc.pairs[id].follow].name })), apart };
  }

  // Mark the selected facing pair as kerned apart from its relatives on purpose and move to the next one kerned differently, or take the mark off and stay.
  function markApart() {
    const id = selectedPair();
    if (id === null) return;
    if (isApart(view.model, writes.values, id)) {
      writes.apart(apartBody([id], false));
      return;
    }
    const { groups, apart, silent } = relativesOf(contextNow(), id);
    if (groups.length + apart.length + silent.length === 0) {
      toast('This shape pair has no relative to be kerned apart from');
      return;
    }
    writes.apart(apartBody([id], true));
    const next = nextAfterApart(view.model, writes.values, valueOf, view.cursor, view.facing);
    if (next) goTo(next);
    else toast('No other shape pair is kerned differently from its relatives');
  }

  // A button of the relatives section: take a group's value, list a group in full, choose what the section lists, kern a tile's own pair, or do what a key does.
  function relativesAction(data) {
    const id = selectedPair();
    if (id === null) return;
    if (data.action === 'kern-take-value') {
      takeValue(id, Number(data.value));
    } else if (data.action === 'kern-give-cancel') {
      cancelGiving();
    } else if (data.action === 'kern-show-group') {
      view.opened.add(data.group);
      renderRelatives();
    } else if (data.action === 'kern-compare-set') {
      setCompare(data.compare);
    } else if (data.action === 'kern-row-tighten' || data.action === 'kern-row-loosen') {
      const other = Number(data.pair);
      step(facingScope(view.model, other), valueOf(other), data.action === 'kern-row-tighten' ? -1 : 1);
    } else if (data.action === 'kern-row-match') {
      const other = Number(data.pair);
      const value = valueForClearance(view.model, other, clearanceOf(view.model, id, valueOf(id)));
      if (value === null) toast('These two shapes come near each other on no row, so there is no clearance to match');
      else if (value === valueOf(other)) toast('That pair’s ink is already as far apart as this one’s');
      else if (Math.abs(value) > BY_LIMIT) toast(`A kern value stays within ${BY_LIMIT} pixels either way`);
      else writes.change(facingScope(view.model, other), value);
    } else {
      handle(data.action);
    }
  }

  // A row button that acts on the row's own facing pair, without leaving the selected one.
  function rowButton(text, action, title, id) {
    const node = button(text, action, title);
    node.dataset.pair = String(id);
    return node;
  }

  function clearanceText(clearance) {
    return clearance === null ? 'no ink on the same or neighboring rows' : `closest ink ${clearance} px, rows one apart counted`;
  }

  // A tile of the relatives section: a facing pair drawn small as its two shapes alone at its value, its name (`label`), a line under it, and the buttons that tighten and loosen it in place. A relative's line is how like the selected pair it is; with `ownClearance` given the tile is a comparable, its line is its clearance, in color when it is not the selected pair's, and it has the button that sets it to that clearance. The rest is in the tile's tooltip, and a click on the tile goes to the pair as a new history entry.
  function relativeTile(relative, own, label, ownClearance = undefined) {
    const { model } = view;
    const { values } = writes;
    const pair = model.doc.pairs[relative.id];
    const value = valueOf(relative.id);
    const comparable = ownClearance !== undefined;
    const clearance = clearanceOf(model, relative.id, value);
    const tile = el('li', 'kern-tile');
    tile.dataset.goto = String(relative.id);
    const source = deciderText(decidersOf(model, values, relative.id));
    tile.title = [
      pairLabel(model, relative.id),
      comparable ? likenessText(relative) : relationText(model, own.id, relative),
      ...(relative.gives !== undefined && relative.gives !== value ? [`at ${signed(value)}, with its own clearance, it suggests ${signed(relative.gives)} for the selected pair`] : []),
      clearanceText(clearance),
      reachText(pair.reach),
      source ? `decided by ${source}` : 'no record: the default spacing',
      'Click to go to this shape pair',
    ].join('\n');
    const edit = writes.editOf(relative.id);
    const line = comparable
      ? el('span', `kern-clearance${clearance === ownClearance ? '' : ' differs'}`, clearance === null ? 'no near ink' : `${clearance} px apart`)
      : el('span', 'kern-relation', relationWord(relative));
    const number = el('span', `kern-value${value === 0 ? ' zero' : ''}${comparable || (relative.gives ?? value) === own.value ? '' : ' differs'}${edit ? ' pending' : ''}`, signed(value));
    const adjust = el('div', 'kern-row-actions');
    adjust.append(
      rowButton('−', 'kern-row-tighten', 'Tighten this pair by a pixel, as its own record', relative.id),
      number,
      rowButton('+', 'kern-row-loosen', 'Loosen this pair by a pixel, as its own record', relative.id),
    );
    if (comparable) adjust.append(rowButton('=', 'kern-row-match', 'Set this pair so its ink is as far apart, where it is closest, as the selected pair’s', relative.id));
    tile.append(stage(pairDrawList(model, pair.member, value), TILE_SCALE), el('code', null, label), line, adjust);
    return tile;
  }

  // The selected facing pair as the first tile of a list, for comparison with the tiles after it.
  function ownTile({ id, value: own }, line) {
    const tile = el('li', 'kern-tile own');
    tile.title = `${pairLabel(view.model, id)}\nthe selected shape pair, drawn alone`;
    const adjust = el('div', 'kern-row-actions');
    adjust.append(el('span', `kern-value${own === 0 ? ' zero' : ''}`, signed(own)));
    tile.append(stage(pairDrawList(view.model, view.model.doc.pairs[id].member, own), TILE_SCALE), el('code', null, 'this pair'), el('span', 'kern-clearance', line), adjust);
    return tile;
  }

  function tileList(tiles) {
    const list = el('ol', 'kern-tiles');
    list.append(...tiles);
    return list;
  }

  // The buttons that choose what the relatives section lists, named after the selected pair's two shapes.
  function compareToggle(id) {
    const pair = view.model.doc.pairs[id];
    const lead = sideLabel(view.model, pair.lead);
    const follow = sideLabel(view.model, pair.follow);
    const toggle = el('div', 'kern-scope-toggle');
    toggle.setAttribute('role', 'group');
    toggle.setAttribute('aria-label', 'What to compare this shape pair with');
    const choices = [
      [COMPARE_BOTH, 'Both shapes alike', 'The shape pairs whose first and second shapes are both like this pair’s'],
      [COMPARE_LEAD, `Like ${lead} before ${follow}`, `The first shapes shaped like ${lead} that meet ${follow} at a break`],
      [COMPARE_FOLLOW, `Like ${follow} after ${lead}`, `The second shapes shaped like ${follow} that ${lead} meets at a break`],
    ];
    for (const [compare, text, title] of choices) {
      const node = button(text, 'kern-compare-set', title);
      node.dataset.compare = compare;
      node.setAttribute('aria-pressed', String(view.compare === compare));
      toggle.append(node);
    }
    toggle.append(el('kbd', null, 'o'));
    return toggle;
  }

  // The relatives section while it compares across one side: the selected pair drawn alone, the pairs that share its other side and whose shape on this side is like its own, most alike first, and behind a button the rest of that row or column of the grid.
  function comparableNodes(id) {
    const { model } = view;
    const pair = model.doc.pairs[id];
    const lead = sideLabel(model, pair.lead);
    const follow = sideLabel(model, pair.follow);
    const leading = view.compare === COMPARE_LEAD;
    const own = { id, value: valueOf(id) };
    const ownClearance = clearanceOf(model, id, own.value);
    const found = comparablesOf(model, id, view.compare);
    const nodes = [el('h4', null, leading ? `Before ${follow}: first shapes like ${lead}` : `After ${lead}: second shapes like ${follow}`)];
    const shape = leading ? lead : follow;
    nodes.push(
      el(
        'p',
        'kern-relatives-note',
        found.like.length === 0
          ? `No other ${leading ? 'first' : 'second'} shape ${leading ? `before ${follow}` : `after ${lead}`} is shaped like ${shape}.`
          : `${found.like.length} shaped like ${shape}; a clearance in color is not this pair’s. − and + kern a pair here, = gives it this pair’s clearance.`,
      ),
    );
    const label = (comparable) => sideLabel(model, leading ? model.doc.pairs[comparable.id].lead : model.doc.pairs[comparable.id].follow);
    const ownLine = ownClearance === null ? 'no near ink' : `${ownClearance} px apart`;
    nodes.push(tileList([ownTile(own, ownLine), ...found.like.map((comparable) => relativeTile(comparable, own, label(comparable), ownClearance))]));
    if (found.rest.length > 0) {
      if (view.opened.has('rest')) {
        nodes.push(el('h4', null, leading ? `The other first shapes before ${follow}` : `The other second shapes after ${lead}`));
        nodes.push(tileList(found.rest.map((comparable) => relativeTile(comparable, own, label(comparable), ownClearance))));
      } else {
        const more = button(`show the other ${found.rest.length} ${leading ? `before ${follow}` : `after ${lead}`}`, 'kern-show-group', 'List every other shape pair that shares this side');
        more.dataset.group = 'rest';
        nodes.push(more);
      }
    }
    return nodes;
  }

  // A group of relatives under a heading, with its buttons: `shown`, or all of `relatives` once the group is opened in full. A heading that counts each two letters once counts fewer than the button does, which counts every facing pair.
  function relativeGroup(name, title, { relatives, shown = relatives.slice(0, GROUP_SHOWN) }, own, buttons = []) {
    const group = el('div', 'kern-relative-group');
    const head = el('div', 'kern-relative-head');
    head.append(el('span', null, title), ...buttons);
    const open = view.opened.has(name) || relatives.length <= shown.length;
    group.append(head, tileList((open ? relatives : shown).map((relative) => relativeTile(relative, own, pairLabel(view.model, relative.id)))));
    if (!open) {
      const more = button(`show all ${relatives.length} shape pairs`, 'kern-show-group', 'List every relative of this group. The heading counts two letters once, however many of their stances and ligatures are here');
      more.dataset.group = name;
      group.append(more);
    }
    return group;
  }

  // The relatives `m` is about to change, with the buttons that change them and that leave them.
  function givingGroup(own, relatives) {
    const group = relativeGroup('giving', `Set ${relatives.length === 1 ? 'this relative' : `these ${relatives.length} relatives`} to ${signed(own.value)}?`, { relatives, shown: relatives }, own, [
      button('change', 'kern-give', 'Give each of these the selected pair’s value, as its own record', ['m']),
      button('cancel', 'kern-give-cancel', 'Leave them as they are', ['Esc']),
    ]);
    group.classList.add('kern-giving');
    return group;
  }

  // The relatives section of the detail panel, for the selected facing pair: what its relatives suggest, the keys' buttons, the pair drawn alone for comparison, its relatives grouped by the value each suggests, the one with the most behind it first and in each group one for each two letters until it is opened in full, those marked apart, and those that suggest nothing.
  function renderRelatives() {
    const { model } = view;
    const box = view.dom.relatives;
    const id = selectedPair();
    if (id === null) {
      box.replaceChildren();
      return;
    }
    if (view.compare !== COMPARE_BOTH) {
      box.replaceChildren(compareToggle(id), ...comparableNodes(id));
      return;
    }
    const context = contextNow();
    if (!stillAsked(context, view.giving, id)) dropGiving();
    const own = { id, value: valueOf(id) };
    const letters = sectionOf(model, view.cursor) === SECTION_LETTERS;
    const { groups, apart, silent } = relativesOf(context, id);
    const { text, differs } = relativesNote(context, id, view.split);
    const actions = el('div', 'kern-actions');
    const marked = isApart(model, writes.values, id);
    actions.append(
      button('take their value', 'kern-take', 'Set this shape pair to the value its relatives suggest', ['y']),
      ...(letters ? [button('give them this value', 'kern-give', `Set the relatives at most ${CLOSE_RELATIVE} px off that have another value, and are not marked apart, to this shape pair’s value; asks once more first`, ['m'])] : []),
      button(marked ? 'not apart' : 'apart on purpose', 'kern-apart', 'Mark this shape pair as kerned apart from its relatives on purpose, so it is compared with none of them, and move to the next one kerned differently; on a marked pair, take the mark off', ['p']),
      button('previous', 'kern-prev-split', 'The previous shape pair kerned differently from its relatives', ['w']),
      button('next', 'kern-next-split', 'The next shape pair kerned differently from its relatives', ['r']),
    );
    const nodes = [compareToggle(id), el('h4', null, `Relatives of ${pairLabel(model, id)}`), el('p', `kern-relatives-note${differs ? ' differs' : ''}`, text), actions];
    if (view.giving) {
      const relatives = new Map(groups.flatMap((group) => group.relatives).map((relative) => [relative.id, relative]));
      nodes.push(givingGroup(own, view.giving.ids.map((target) => relatives.get(target))));
    }
    if (groups.length + apart.length + silent.length > 0) {
      const clearance = clearanceOf(model, id, own.value);
      nodes.push(tileList([ownTile(own, clearance === null ? 'no near ink' : `${clearance} px apart`)]));
    }
    for (const { gives, relatives, votes, undone } of groups) {
      const take = button(`take ${signed(gives)}`, 'kern-take-value', `Set this shape pair to ${signed(gives)}`);
      take.dataset.value = String(gives);
      const count = `${votes.length} ${letters ? 'at' : votes.length === 1 ? 'suggests' : 'suggest'} ${signed(gives)}`;
      const title = [count, ...(gives === own.value ? ['as this one'] : []), ...(undone > 0 ? [`${undone === votes.length ? '' : `${undone} of them `}not kerned yet`] : [])].join(', ');
      nodes.push(relativeGroup(`value:${gives}`, title, { relatives, shown: votes.slice(0, GROUP_SHOWN) }, own, gives === own.value ? [] : [take]));
    }
    if (apart.length > 0) nodes.push(relativeGroup('apart', `${apart.length} marked apart on purpose, and not compared`, { relatives: apart }, own));
    if (silent.length > 0) nodes.push(relativeGroup('silent', `${silent.length} like it that suggest${silent.length === 1 ? 's' : ''} nothing`, { relatives: silent }, own));
    box.replaceChildren(...nodes);
  }

  // What `]` and `[` do, and up and down past either end of the detail panel: in list mode, move to the next (`step` 1) or the previous (`step` -1) listed pair, stopping at either end; outside list mode, nothing.
  function moveOn(step) {
    if (!view.list) return;
    const at = stepListed(view.list, view.listAt, step);
    if (at !== null) goListed(at);
    else if (!unlisted()) toast(step > 0 ? 'This is the last listed pair' : 'This is the first listed pair');
  }

  // Take back what a key asked about before writing it.
  function cancel() {
    if (view.panel) panelNow().cancel();
    else cancelGiving();
  }

  // Take the focus back from a field that Escape left, so the keys an element in focus answers to, such as Enter on a change, go on working.
  function takeFocus() {
    panelNow()?.takeFocus?.();
  }

  return { show, refresh, handle, cancel, takeFocus, unsent: writes.busy };
}
