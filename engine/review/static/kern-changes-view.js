// The kerning changes' DOM (`#view=kern&changes=`), in the grid's place: a page of every facing pair whose value is not the accepted build's (`changes=all`), each drawn as it was and as it is beside a similar pair, and one change's card (`changes=<card key>`), large, with the keys that approve it, move it or put it back. kern-view.js creates it (`createKernChanges`) and hands it what it draws from and writes through (`host`); kern-changes.js says which changes there are, how they are grouped and which are approved. The functions before `createKernChanges` are pure.
//
// Approving writes no value: it says that the author has looked at the change and means it, and holds while the change stays the same (engine/review/kern_changes.py). Setting another value on a card approves it too, since the author chose it there. An approval is one step of the undo history, a group's together, and so is a value with the approval that went with it.
//
// The page and the card have one selection, the card's key, so leaving a card returns to its place on the page. A value set gives a card another key; the selection then follows its pair.

import { formatCount } from './render.js';
import { BY_LIMIT, clearanceOf, deciderText, decidersOf, pairLabel, signed } from './kern.js';
import { STAGE_ROWS, gridCellPixels, paintGuides, paintSquares, pairDrawList, textDrawList } from './kern-draw.js';
import { cardLabel } from './kern-feed.js';
import { clickGate, frameOf, gapWords, lettersLabel, notationText, wordOf } from './kern-feed-view.js';
import { CHANGES_ALL, approvalOf, changeCards, changesRefusal, changesStanding, groupCards, groupTitle, nextWaiting, similarPairs } from './kern-changes.js';

// Whose an answer is that goes out through kern-writes.js, beside the feed's.
export const CHANGES_OWNER = 'changes';
const SESSION_KEY = 'ams-review-kern-changes';
const TILE_SCALE = 5;
const SIMILAR_SCALE = 3;
const WORD_SCALE = 5;
const PAIR_SCALE = { least: 6, most: 30 };
// The share of the window's height the card's drawing takes.
const PAIR_HEIGHT = 0.36;
const GAP_BETWEEN = 16;
// How many changes the page draws at once: past this the rest wait behind a button, since a change to every pair of a mark can move thousands.
export const PAGE_SHOWN = 300;
// What a click may do once and not again within a double click, whose second click lands on another change, or takes the first one's approval off.
const ONCE = new Set(['kern-changes-approve', 'kern-changes-back', 'kern-changes-next', 'kern-changes-group']);

// The two letters of a change without what sets its pairs apart: `·Utter·Thaw`. A side that only ligatures stand on names them.
export function meetingLabel(model, card) {
  const { doc } = model;
  const side = (name, which) => {
    const runes = [...new Set(card.pairs.map((id) => doc.sides[doc.pairs[id][which]].rune))];
    if (runes.length === 0 || runes.includes(model.runeIndex.get(name))) return doc.runes[model.runeIndex.get(name)]?.label ?? name.replaceAll('-', ' ');
    return runes.map((rune) => doc.runes[rune].label).join('/');
  };
  return `${side(card.meeting[0], 'lead')}${side(card.meeting[1], 'follow')}`;
}

// The card a link's key names: the one with that key, or, when its value has moved since, the one of the same two letters. Undefined when neither is there.
export function cardAt(cards, key) {
  return cards.find((one) => one.key === key) ?? cards.find((one) => String(key).startsWith(`${one.meeting.join(':')}:`));
}

// How many shapes a change covers beyond the one drawn, in words, or null for one alone.
export function shapesText(card) {
  return card.pairs.length > 1 ? `${formatCount(card.pairs.length)} shapes` : null;
}

// What the page's heading counts: `51 changes from the accepted build · 12 approved · 39 left`.
export function standingText({ total, approved, waiting }) {
  return `${formatCount(total)} change${total === 1 ? '' : 's'} from the accepted build · ${formatCount(approved)} approved · ${formatCount(waiting)} left`;
}

// The tile an arrow key moves to from the one at `from`: the next or the previous for left and right, and for up and down the one in the nearest row that way whose middle is nearest. `boxes` holds each tile's `{left, right, top}` in page order. The index itself when nothing is that way.
export function neighborTile(boxes, from, action) {
  if (action === 'left' || action === 'right') return Math.min(Math.max(from + (action === 'right' ? 1 : -1), 0), boxes.length - 1);
  const own = boxes[from];
  const middle = (box) => (box.left + box.right) / 2;
  const down = action === 'down';
  let best = from;
  for (const [index, box] of boxes.entries()) {
    if (down ? box.top <= own.top + 1 : box.top >= own.top - 1) continue;
    const nearer = Math.abs(box.top - own.top) - Math.abs(boxes[best].top - own.top);
    if (best === from || nearer < -1 || (Math.abs(nearer) <= 1 && Math.abs(middle(box) - middle(own)) < Math.abs(middle(boxes[best]) - middle(own)))) best = index;
  }
  return best;
}

function loadHidden() {
  try {
    return sessionStorage.getItem(SESSION_KEY) === 'hide-approved';
  } catch {
    return false;
  }
}

// Create the changes in `root`. `host` is kern-view.js's, as `createKernFeed`'s is, with `approve(asked, options)` and `approvalOf(id, held)` of `createKernWrites`.
export function createKernChanges({ root, host }) {
  const { el, button, sizedContext } = host;
  const state = {
    cards: [],
    groups: [],
    similar: new Map(),
    // The selected change's key, and whether its card is open in the page's place.
    key: null,
    open: false,
    // The value the card's right drawing shows: the pair's own until `j` or `l` moves it.
    proposed: 0,
    hidden: loadHidden(),
    whole: false,
    // What the server said of a change it did not take, by the exemplar's pair key, until the change is answered again.
    notes: new Map(),
    // The exemplar's pair key of a change an undo brings back, which the selection goes to unless the author does something first.
    returnTo: null,
    error: null,
    dom: null,
    size: null,
  };
  const separateClick = clickGate();

  function card() {
    return state.cards.find((one) => one.key === state.key) ?? null;
  }

  function keyOf(one) {
    return host.model().pairKeys[one.exemplar];
  }

  function approvalNow(id) {
    return host.approvalOf(id, approvalOf(host.model(), host.values(), id));
  }

  // The changes the page shows, in its order: the ones not approved alone while the approved are hidden, but the selected one too while any is left, so approving it does not take it from under the cursor.
  function shown() {
    const all = state.groups.flatMap((group) => group.cards);
    if (!state.hidden) return all;
    return all.every((one) => one.approved) ? [] : all.filter((one) => !one.approved || one.key === state.key);
  }

  function compute() {
    const model = host.model();
    const values = host.values();
    state.error = changesRefusal(values);
    if (state.error) {
      state.cards = [];
      state.groups = [];
      state.similar = new Map();
      return;
    }
    try {
      const cards = changeCards(model, values, host.valueOf, approvalNow);
      state.groups = groupCards(model, cards);
      state.cards = state.groups.flatMap((group) => group.cards);
      state.similar = similarPairs(model, values, host.valueOf, cards);
    } catch (error) {
      state.error = `The changes could not be worked out: ${error.message}`;
      state.cards = [];
      state.groups = [];
      console.error(error);
    }
  }

  // Select a change, with the card's right drawing back at its value.
  function select(key) {
    state.key = key;
    state.proposed = card()?.now ?? 0;
  }

  // Work the changes out again after a change of the values, and keep the selection on its pair: the change that holds it, whatever its key is now, or, when its value went back to the accepted one, the next one not approved.
  function refresh() {
    const was = card();
    const before = state.cards;
    const at = before.indexOf(was);
    compute();
    const back = state.returnTo === null ? undefined : state.cards.find((one) => one.pairs.some((id) => host.model().pairKeys[id] === state.returnTo));
    if (back) {
      state.returnTo = null;
      select(back.key);
    } else if (!card()) {
      const same = was && state.cards.find((one) => one.pairs.includes(was.exemplar));
      const later = before.slice(at + 1).find((one) => state.cards.some((left) => left.key === one.key && !left.approved));
      select((same ?? later ?? state.cards.find((one) => !one.approved) ?? state.cards[0])?.key ?? null);
      if (state.key === null) state.open = false;
    }
    render();
    write();
  }

  // Put what is open in the URL hash, with `push` as a new history entry, so the browser's Back returns to what was open before.
  function write({ push = false } = {}) {
    host.write(state.open && state.key !== null ? state.key : CHANGES_ALL, { push });
  }

  function open(key) {
    root.hidden = false;
    root.tabIndex = -1;
    state.returnTo = null;
    if (!state.dom) build();
    compute();
    const asked = key === CHANGES_ALL ? undefined : cardAt(state.cards, key);
    if (asked) {
      if (state.key !== asked.key) select(asked.key);
      state.open = true;
    } else {
      if (key !== CHANGES_ALL && !state.error) host.toast('The change that link names is not here any more: its value is the accepted build’s');
      state.open = false;
      if (!card()) select((state.cards.find((one) => !one.approved) ?? state.cards[0])?.key ?? null);
    }
    measure();
    render();
    write();
    focusSelected();
    announce();
  }

  function close() {
    root.hidden = true;
  }

  function announce() {
    const one = card();
    if (state.error) host.say(state.error);
    else if (state.open && one) host.say(titleText(one));
    else host.say(standingText(changesStanding(state.cards)));
  }

  function titleText(one) {
    const label = cardLabel(host.model(), one);
    const several = / and |, /u.test(label.split(/ before | after /u)[0]);
    return `${label.charAt(0).toUpperCase()}${label.slice(1)} ${several ? 'were' : 'was'} ${signed(one.was)} in the accepted build and ${several ? 'are' : 'is'} ${signed(one.now)} now.`;
  }

  function build() {
    const head = el('div', 'kern-changes-head');
    const back = button('All changes', 'kern-changes-leave', 'Back to the page of every change', ['q']);
    back.dataset.focus = 'back';
    const progress = el('p', 'kern-changes-progress');
    const hide = button('Hide approved', 'kern-changes-hide', 'Leave the approved changes off this page');
    hide.classList.add('kern-changes-hide');
    hide.dataset.focus = 'hide';
    head.append(back, progress, hide);
    const page = el('div', 'kern-changes-page');
    const body = el('div', 'kern-feed-card');
    const title = el('h3', 'kern-feed-question');
    const names = el('p', 'kern-feed-names');
    const pair = el('div', 'kern-feed-pair');
    const sides = ['now', 'then'].map((name) => {
      const figure = el('figure', `kern-feed-side ${name}`);
      const caption = el('figcaption');
      const canvas = el('canvas');
      canvas.setAttribute('role', 'img');
      figure.append(caption, canvas);
      pair.append(figure);
      return { caption, canvas };
    });
    const answers = el('div', 'kern-feed-answers');
    answers.setAttribute('role', 'group');
    answers.setAttribute('aria-label', 'What to do with this change');
    const buttons = {};
    const labels = {};
    for (const [name, text, action, key, hint] of [
      ['keep', '', 'kern-changes-back', 'd', 'Put the accepted build’s value back, so this is no change any more'],
      ['match', '', 'kern-changes-approve', 'f', 'Approve the value at the right, setting it first if you moved it, and go to the next change not approved'],
      ['tighter', 'Tighter', 'kern-changes-tighter', 'j', 'Tighten the drawing at the right by a pixel; nothing is written until you set it'],
      ['looser', 'Looser', 'kern-changes-looser', 'l', 'Loosen the drawing at the right by a pixel; nothing is written until you set it'],
      ['skip', 'Next', 'kern-changes-next', 'a', 'Go to the next change not approved'],
      ['undo', 'Undo', 'kern-undo', 'u', 'Undo the last approval or change of this tab'],
      ['grid', 'Open in grid', 'kern-changes-grid', 'g', 'Show this pair in the grid; the browser’s Back returns here'],
    ]) {
      const node = button('', action, hint);
      const label = el('span', null, text);
      node.append(label, el('kbd', null, key));
      node.setAttribute('aria-keyshortcuts', key);
      node.classList.add(name);
      node.dataset.focus = name;
      answers.append(node);
      buttons[name] = node;
      labels[name] = label;
    }
    const line = el('div', 'kern-feed-line');
    const shapes = el('div', 'kern-feed-pairs');
    const similar = el('div', 'kern-feed-similar');
    const word = el('div', 'kern-feed-word');
    body.append(title, names, pair, answers, line, shapes, similar, word);
    const empty = el('div', 'kern-feed-empty');
    root.replaceChildren(head, page, body, empty);
    state.dom = { back, progress, hide, page, body, title, names, sides, buttons, labels, line, shapes, similar, word, empty };
    root.addEventListener('click', (event) => {
      const pressed = event.target.closest?.('button');
      if (!pressed || pressed.getAttribute('aria-disabled') === 'true') return;
      if (pressed.dataset.action !== 'kern-undo') state.returnTo = null;
      const { open: opened, approve: toggled, group, goto, action } = pressed.dataset;
      if ((toggled || ONCE.has(action)) && !separateClick(event)) return;
      if (opened) openCard(opened);
      else if (toggled) toggle(toggled);
      else if (group) approveGroup(Number(group));
      else if (goto) host.openPair(Number(goto));
      else if (action === 'kern-changes-more') {
        state.whole = true;
        render();
      } else if (action === 'kern-changes-hide') {
        state.hidden = !state.hidden;
        try {
          sessionStorage.setItem(SESSION_KEY, state.hidden ? 'hide-approved' : '');
        } catch {}
        render();
      } else if (action === 'kern-undo') host.clickUndo(event);
      else if (action) handle(action);
    });
    root.addEventListener('focusin', (event) => {
      const held = event.target.closest?.('li[data-key]')?.dataset.key;
      if (held && !state.open && held !== state.key) {
        select(held);
        markSelected();
      }
    });
    const fit = () => {
      if (!root.hidden && measure() && state.open) render();
    };
    new ResizeObserver(fit).observe(root);
    window.addEventListener('resize', fit);
  }

  // The size of the card's two drawings, as the feed works out its own. Whether it changed.
  function measure() {
    const model = host.model();
    const styles = getComputedStyle(root);
    const inner = Math.min(root.clientWidth - parseFloat(styles.paddingLeft) - parseFloat(styles.paddingRight), 1240);
    if (!model || !(inner > 0)) return false;
    const width = Math.floor((inner - GAP_BETWEEN) / 2);
    const wanted = Math.min(Math.floor((window.innerHeight * PAIR_HEIGHT) / STAGE_ROWS), Math.floor(width / (gridCellPixels(model) + 2)));
    const scale = Math.max(PAIR_SCALE.least, Math.min(PAIR_SCALE.most, wanted));
    if (state.size?.width === width && state.size?.scale === scale) return false;
    state.size = { width, scale };
    return true;
  }

  function paint(canvas, draw, frame, width, height) {
    const context = sizedContext(canvas, width, height);
    const originY = Math.floor((height - STAGE_ROWS * frame.scale) / 2);
    paintGuides(context, { width, scale: frame.scale, originX: 0, originY, color: host.colors().guide });
    paintSquares(context, draw.squares, { scale: frame.scale, originX: frame.originX, originY, colors: host.colors() });
  }

  // A pair's two shapes at a value, small, in a canvas as wide as they are at any of `room`, so drawings of one pair at several values are one size and their first letters stand in one place.
  function smallDrawing(id, value, scale, room = [value]) {
    const model = host.model();
    const at = (by) => pairDrawList(model, model.doc.pairs[id].member, by);
    const draws = room.map(at);
    const minX = Math.min(...draws.map((draw) => draw.minX));
    const maxX = Math.max(...draws.map((draw) => draw.maxX));
    const canvas = el('canvas');
    canvas.setAttribute('aria-hidden', 'true');
    paint(canvas, at(value), { scale, originX: (1 - minX) * scale }, (maxX - minX + 3) * scale, STAGE_ROWS * scale);
    return canvas;
  }

  function render() {
    if (root.hidden || !state.dom || !host.colors()) return;
    const active = root.contains(document.activeElement) ? document.activeElement : null;
    const focus = active?.dataset.focus ?? null;
    const { dom } = state;
    const one = card();
    const carded = state.open && Boolean(one) && Boolean(state.size);
    const standing = changesStanding(state.cards);
    const unsent = host.unsent();
    dom.back.hidden = !carded;
    dom.hide.hidden = carded || state.cards.length === 0;
    dom.hide.setAttribute('aria-pressed', String(state.hidden));
    dom.progress.textContent = state.cards.length === 0 ? '' : [standingText(standing), ...(unsent > 0 ? [`writing ${formatCount(unsent)}…`] : [])].join(' · ');
    dom.page.hidden = carded || state.cards.length === 0;
    dom.body.hidden = !carded;
    dom.empty.hidden = state.cards.length > 0;
    if (state.cards.length === 0) {
      dom.empty.replaceChildren(
        el('h3', null, state.error ? 'The changes are not available' : 'Nothing is kerned differently'),
        el('p', null, state.error ?? 'Every pair has the value the accepted build gave it.'),
      );
    } else if (carded) drawCard(one);
    else drawPage();
    // A selected change that comes back to a page with none takes the focus the page itself held.
    if (active === root && !carded) {
      focusSelected();
      return;
    }
    if (!active || (root.contains(document.activeElement) && document.activeElement.checkVisibility())) return;
    // A tile that takes the focus becomes the selected one, so a selected change that moved on is not given it back.
    if (focus?.startsWith('tile-')) {
      focusSelected();
      return;
    }
    const instead = focus ? [...root.querySelectorAll('[data-focus]')].find((node) => node.dataset.focus === focus && node.checkVisibility()) : null;
    if (instead) instead.focus({ preventScroll: true });
    else focusSelected();
  }

  // The page.

  function drawPage() {
    const visible = new Set(shown());
    let room = state.whole ? Infinity : PAGE_SHOWN;
    const nodes = [];
    for (const [index, group] of state.groups.entries()) {
      const cards = group.cards.filter((one) => visible.has(one));
      if (cards.length === 0 || room <= 0) continue;
      const drawn = cards.slice(0, room);
      room -= drawn.length;
      const section = el('section', 'kern-changes-group');
      const head = el('header');
      const waiting = group.cards.filter((one) => !one.approved).length;
      head.append(el('h3', null, groupTitle(host.model(), group)), el('span', 'kern-changes-count', waiting === 0 ? 'all approved' : `${formatCount(waiting)} of ${formatCount(group.cards.length)} left`));
      if (waiting > 0) {
        const all = button(waiting === 1 ? 'Approve it' : `Approve all ${formatCount(waiting)}`, 'kern-changes-group', 'Approve every change of this group that is not approved yet; one undo takes it back');
        all.dataset.group = String(index);
        all.dataset.focus = `group-${group.side}-${group.name}`;
        head.append(all);
      }
      const list = el('ol');
      list.append(...drawn.map(tile));
      section.append(head, list);
      nodes.push(section);
    }
    const left = visible.size - [...visible].slice(0, state.whole ? Infinity : PAGE_SHOWN).length;
    if (left > 0) nodes.push(button(`Show the other ${formatCount(left)}`, 'kern-changes-more', 'Draw the rest of the changes'));
    if (visible.size === 0) nodes.push(el('p', 'kern-changes-done', 'Every change is approved.'));
    state.dom.page.replaceChildren(...nodes);
    markSelected();
  }

  function figure(canvas, caption, className = null) {
    const node = el('span', className ? `kern-changes-figure ${className}` : 'kern-changes-figure');
    node.append(canvas, el('span', null, caption));
    return node;
  }

  function tile(one) {
    const model = host.model();
    const node = el('li', one.approved ? 'approved' : null);
    node.dataset.key = one.key;
    const label = cardLabel(model, one);
    const opener = el('button', 'kern-changes-open');
    opener.type = 'button';
    opener.dataset.open = one.key;
    opener.dataset.focus = `tile-${keyOf(one)}`;
    opener.title = [label, ...(one.pairs.length > 1 ? one.pairs.map((id) => pairLabel(model, id)) : []), 'Open it large'].join('\n');
    opener.setAttribute('aria-label', `${label}, ${signed(one.was)} before, ${signed(one.now)} now${one.approved ? ', approved' : ''}`);
    const name = el('span', 'kern-changes-name');
    name.append(el('strong', null, meetingLabel(model, one)));
    const shapes = shapesText(one);
    if (shapes) name.append(' ', el('span', null, shapes));
    const drawings = el('span', 'kern-changes-drawings');
    const room = [one.was, one.now];
    drawings.append(figure(smallDrawing(one.exemplar, one.was, TILE_SCALE, room), signed(one.was)), el('span', 'kern-changes-arrow', '→'), figure(smallDrawing(one.exemplar, one.now, TILE_SCALE, room), signed(one.now), 'now'));
    const [like] = state.similar.get(one.key) ?? [];
    if (like) drawings.append(figure(smallDrawing(like.id, host.valueOf(like.id), TILE_SCALE), `like ${lettersLabel(model, like.id).replace(' | ', '')} ${signed(host.valueOf(like.id))}`, 'like'));
    opener.append(name, drawings);
    const check = el('button', 'kern-changes-check', one.approved ? '✓ Approved' : 'Approve');
    check.type = 'button';
    check.dataset.approve = one.key;
    check.dataset.focus = `check-${keyOf(one)}`;
    check.setAttribute('aria-pressed', String(one.approved));
    check.setAttribute('aria-label', `Approve ${label}`);
    node.append(opener, check);
    const note = state.notes.get(keyOf(one));
    if (note) node.append(el('span', 'kern-changes-note', note));
    return node;
  }

  function tiles() {
    return [...state.dom.page.querySelectorAll('li[data-key]')];
  }

  function markSelected() {
    for (const node of tiles()) {
      if (node.dataset.key === state.key) node.setAttribute('aria-current', 'true');
      else node.removeAttribute('aria-current');
    }
  }

  // Put the focus on the selected change of the page, or on the view, from its top, when a card is open or nothing is selected.
  function focusSelected() {
    const node = state.open ? null : tiles().find((one) => one.dataset.key === state.key);
    const target = node?.querySelector('button[data-open]') ?? root;
    target.focus({ preventScroll: true });
    if (node) node.scrollIntoView({ block: 'nearest' });
    else if (state.open) window.scrollTo(0, 0);
  }

  // The card.

  function drawCard(one) {
    const model = host.model();
    const { dom, size } = state;
    const { exemplar } = one;
    dom.title.textContent = titleText(one);
    const deciders = decidersOf(model, host.values(), exemplar);
    dom.names.textContent = [pairLabel(model, exemplar), ...(deciders.length > 0 ? [deciderText(deciders)] : [])].join(' · ');
    const { member } = model.doc.pairs[exemplar];
    const at = (value) => pairDrawList(model, member, value);
    const draws = [at(one.was), at(state.proposed)];
    // Framed by the change's own two values, so a pixel tighter or looser moves only the second letter.
    const frame = frameOf([at(one.was), at(one.now)], size.width, size.scale);
    const captions = ['accepted', state.proposed === one.now ? 'now' : `yours, not ${signed(one.now)}`];
    for (const [index, side] of dom.sides.entries()) {
      const value = index === 0 ? one.was : state.proposed;
      const gap = gapWords(draws[index].closest, clearanceOf(model, exemplar, value));
      side.caption.replaceChildren(el('strong', null, signed(value)), ` ${captions[index]} · `, el('span', gap.contact ? 'kern-gap touch' : 'kern-gap', gap.text));
      side.canvas.setAttribute('aria-label', `${pairLabel(model, exemplar)} at ${signed(value)}, ${gap.text}`);
      paint(side.canvas, draws[index], frame, size.width, STAGE_ROWS * size.scale);
    }
    const moved = state.proposed !== one.now;
    const touching = inContact(one);
    dom.labels.keep.textContent = `Put back ${signed(one.was)}`;
    dom.labels.match.textContent = moved ? `Set ${signed(state.proposed)}` : one.approved ? `Approved ${signed(one.now)}` : `Approve ${signed(one.now)}`;
    dom.buttons.match.setAttribute('aria-disabled', String(moved && touching.length > 0));
    drawLine(one, moved ? touching : []);
    drawShapes(one);
    drawSimilar(one);
    drawWord(one);
  }

  // The change's pairs whose ink would meet at the value at the right.
  function inContact(one) {
    const model = host.model();
    return one.pairs.filter((id) => gapWords(pairDrawList(model, model.doc.pairs[id].member, state.proposed).closest, null).contact);
  }

  function drawLine(one, touching) {
    const { line } = state.dom;
    const met = touching.length > 0 ? `At ${signed(state.proposed)} the ink meets for ${touching.length === one.pairs.length && one.pairs.length > 1 ? `all ${touching.length} shapes` : pairLabel(host.model(), touching[0])}${touching.length > 1 && touching.length < one.pairs.length ? ` and ${touching.length - 1} more` : ''}.` : null;
    const note = met ?? state.notes.get(keyOf(one)) ?? null;
    line.className = note ? 'kern-feed-line error' : 'kern-feed-line';
    const at = state.cards.indexOf(one) + 1;
    line.replaceChildren(el('span', null, note ?? `${formatCount(at)} of ${formatCount(state.cards.length)}${one.approved ? ' · you approved this' : ''}`));
  }

  function drawShapes(one) {
    const box = state.dom.shapes;
    if (one.pairs.length < 2) {
      box.replaceChildren();
      return;
    }
    const model = host.model();
    const head = el('div', 'kern-feed-pairs-head');
    head.append(el('h4', null, `The ${formatCount(one.pairs.length)} shapes this covers`));
    const list = el('ol');
    for (const id of one.pairs) {
      const node = el('button');
      node.type = 'button';
      node.dataset.goto = String(id);
      node.title = `${pairLabel(model, id)}\nOpen in the grid, where it can have a value of its own`;
      const what = el('span', 'kern-feed-item-head');
      what.append(el('span', 'kern-feed-item-name', pairLabel(model, id)));
      const room = [one.was, one.now];
      node.append(what, smallDrawing(id, one.was, TILE_SCALE, room), el('span', 'kern-feed-item-arrow', '→'), smallDrawing(id, state.proposed, TILE_SCALE, [...room, state.proposed]));
      const entry = el('li');
      entry.append(node);
      list.append(entry);
    }
    box.replaceChildren(head, list);
  }

  function drawSimilar(one) {
    const model = host.model();
    const found = state.similar.get(one.key) ?? [];
    if (found.length === 0) {
      state.dom.similar.replaceChildren();
      return;
    }
    const list = el('ol');
    for (const { id, changed } of found) {
      const value = host.valueOf(id);
      const open = el('button', null, lettersLabel(model, id));
      open.type = 'button';
      open.dataset.goto = String(id);
      open.title = `${pairLabel(model, id)}\nOpen in the grid`;
      const figures = el('div', 'kern-feed-figures');
      const clearance = clearanceOf(model, id, value);
      if (clearance !== null) figures.append(el('span', 'kern-feed-space', `${clearance} px`));
      figures.append(el('span', null, signed(value)));
      const what = el('div');
      what.append(figures, open, ...(changed ? [el('span', 'kern-feed-relation', 'changed too')] : []));
      const node = el('li');
      node.append(smallDrawing(id, value, SIMILAR_SCALE), what);
      list.append(node);
    }
    const group = el('section');
    group.append(el('h4', null, 'Similar pairs'), list);
    state.dom.similar.replaceChildren(group);
  }

  function drawWord(one) {
    const model = host.model();
    const found = wordOf(model, one);
    if (!found) {
      state.dom.word.replaceChildren();
      return;
    }
    const own = new Set(one.pairs);
    const { width } = state.size;
    const draws = [one.was, state.proposed].map((value) => textDrawList(model, found.text, (id) => (own.has(id) ? value : host.valueOf(id)), found.at));
    const frame = frameOf(draws, width, WORD_SCALE);
    const notation = notationText(model, found.text);
    const row = el('div', 'kern-feed-pair');
    for (const [index, draw] of draws.entries()) {
      const canvas = el('canvas');
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', `${notation} at ${signed(index === 0 ? one.was : state.proposed)}`);
      paint(canvas, draw, frame, width, STAGE_ROWS * WORD_SCALE);
      row.append(canvas);
    }
    const title = el('h4', null, found.manual ? 'In a word from the Manual ' : 'In a sample text ');
    title.append(el('code', null, notation));
    state.dom.word.replaceChildren(title, row);
  }

  // What the keys and the buttons do.

  function asked(cards, approved) {
    const pairs = cards.flatMap((one) => one.pairs.map((id) => ({ id, was: one.was, by: one.now })));
    return { name: cards.length === 1 ? cardLabel(host.model(), cards[0]) : `${formatCount(cards.length)} changes`, pairs, approved, before: new Map(pairs.map(({ id }) => [id, approvalNow(id)])) };
  }

  // Select the next change not approved after the one at hand, or stay when none is left.
  function advance() {
    const next = nextWaiting(state.cards, state.key);
    if (next) select(next.key);
    else {
      host.say('Every other change is approved');
      if (state.open) state.open = false;
    }
    render();
    write();
    focusSelected();
  }

  function approve(one) {
    if (!one.approved) {
      state.notes.delete(keyOf(one));
      host.approve(asked([one], true));
      host.say(`${cardLabel(host.model(), one)} approved`);
    }
    advance();
  }

  function toggle(key) {
    const one = state.cards.find((found) => found.key === key);
    if (!one) return;
    state.notes.delete(keyOf(one));
    select(key);
    host.approve(asked([one], !one.approved));
  }

  function approveGroup(index) {
    const cards = (state.groups[index]?.cards ?? []).filter((one) => !one.approved);
    if (cards.length === 0) return;
    // The button goes with its group's last approval, and the focus then stays with the group.
    if (!state.groups[index].cards.some((one) => one.key === state.key)) select(cards[0].key);
    host.approve(asked(cards, true));
    host.say(`${formatCount(cards.length)} changes approved`);
  }

  // Give the change's pairs another value. One that is not the accepted build's is approved with it, being the author's choice.
  function set(one, by) {
    const model = host.model();
    const refusal = host.refusal(one.pairs, by);
    if (refusal) {
      state.notes.set(keyOf(one), refusal);
      host.toast(refusal.split('\n')[0]);
      render();
      return;
    }
    state.notes.delete(keyOf(one));
    const name = cardLabel(model, one);
    const answer = host.answer({ owner: CHANGES_OWNER, name, ids: one.pairs, from: new Map(one.pairs.map((id) => [id, one.now])), by, keep: [], exemplar: keyOf(one) });
    if (by !== one.was) host.approve({ ...asked([one], true), pairs: one.pairs.map((id) => ({ id, was: one.was, by })) }, { along: answer });
    host.say(`${name} ${by === one.was ? 'put back to' : 'set to'} ${signed(by)}`);
    refresh();
    if (by !== one.was) advance();
    else focusSelected();
  }

  // Show a change's card, as a new history entry from the page and in the last card's place from a card.
  function openCard(key) {
    const push = !state.open;
    select(key);
    state.open = true;
    measure();
    render();
    write({ push });
    focusSelected();
    announce();
  }

  function closeCard() {
    if (!state.open) return false;
    state.open = false;
    state.proposed = card()?.now ?? 0;
    render();
    write();
    focusSelected();
    announce();
    return true;
  }

  function move(direction) {
    if (state.open) {
      const cards = shown();
      const at = cards.findIndex((one) => one.key === state.key);
      const to = cards[at + (direction === 'right' || direction === 'down' ? 1 : -1)];
      if (to) openCard(to.key);
      return;
    }
    const nodes = tiles();
    const from = nodes.findIndex((node) => node.dataset.key === state.key);
    if (from < 0) {
      if (nodes.length > 0) select(nodes[0].dataset.key);
    } else {
      const boxes = nodes.map((node) => node.getBoundingClientRect());
      const to = neighborTile(boxes, from, direction);
      select(nodes[to].dataset.key);
      // Back on the first row, show what stands over it too.
      if (boxes[to].top <= boxes[0].top + 1) window.scrollTo(0, 0);
    }
    markSelected();
    focusSelected();
  }

  function handle(action) {
    state.returnTo = null;
    if (action === 'kern-changes-leave') {
      if (!closeCard()) host.openPair(card()?.exemplar ?? null);
      return;
    }
    const one = card();
    if (!one) return;
    if (action === 'kern-changes-grid') host.openPair(one.exemplar);
    else if (action.endsWith('-up') || action.endsWith('-down') || action.endsWith('-left') || action.endsWith('-right')) move(action.slice(action.lastIndexOf('-') + 1));
    else if (action === 'kern-changes-next') advance();
    else if (action === 'kern-changes-back') set(one, one.was);
    else if (action === 'kern-changes-tighter' || action === 'kern-changes-looser') {
      const to = state.proposed + (action === 'kern-changes-tighter' ? -1 : 1);
      if (Math.abs(to) > BY_LIMIT) {
        host.toast(`A kern value stays within ${BY_LIMIT} pixels either way`);
        return;
      }
      if (!state.open) openCard(one.key);
      state.proposed = to;
      render();
      host.say(`${signed(to)} at the right; f sets it`);
    } else if (action === 'kern-changes-approve') {
      if (state.proposed === one.now) approve(one);
      else if (inContact(one).length > 0) host.toast('The ink meets at that value');
      else set(one, state.proposed);
    }
  }

  // The server took nothing of an answer, so its change stands as it did, not approved, with `text` on it.
  function refused(given, text) {
    state.notes.set(given.exemplar, text);
  }

  // A value is being put back, or an approval taken back, so the selection goes to its change.
  function undone(given) {
    state.returnTo = given.exemplar;
  }

  function restored(given) {
    if (state.returnTo === given.exemplar) state.returnTo = null;
  }

  function unapproved(approval) {
    const id = approval.pairs[0]?.id;
    if (id !== undefined) state.returnTo = host.model().pairKeys[id];
  }

  // Another inventory numbers the pairs anew.
  function forget() {
    state.cards = [];
    state.groups = [];
    state.similar = new Map();
  }

  // How the changes stand, for the button that opens them, or null when that is not known.
  function standing() {
    if (root.hidden) compute();
    return state.error ? null : changesStanding(state.cards);
  }

  return { open, close, refresh, render, handle, takeFocus: focusSelected, cancel: closeCard, refused, undone, restored, unapproved, forget, standing };
}
