// The kerning feed's DOM (`#view=kern&feed=<card key>`): one card at a time in the grid's place, each a group of facing pairs whose value is not the one similar pairs take, with the pair drawn now and as suggested, the keys that answer it, and the evidence. kern-view.js creates it (`createKernFeed`) and hands it what it draws from and writes through (`host`), so an answer goes out, and is undone, as that view's own changes are (kern-writes.js); kern-feed.js says which cards there are and in what order. The functions before `createKernFeed` are pure.
//
// Order: the feed keeps the order it has shown (`feedCards`'s `before`), so an answer, which works the cards out again, never moves a card the reader has yet to reach. A skipped card goes behind every other one for this tab (sessionStorage), and a card whose answer the server refused comes next (`nextCard`).
//
// Items: a card's pairs come in the units a reader switches on and off (`items`), letters, marks or shapes, each a button with its own drawing now and as suggested. The large drawing shows the item in focus, which the left and right arrow keys move, so on a card about twenty letters it stands for no one of them.
//
// Layout: the drawing's scale comes from the window and the inventory's widest pair, not from the card, and every line above the evidence has its height reserved, so the drawing and the buttons stand in one place from card to card.

import { formatCount } from './render.js';
import { BY_LIMIT, clearanceOf, pairLabel, runePairAt, signed } from './kern.js';
import { STAGE_ROWS, gridCellPixels, paintGuides, paintSquares, pairDrawList, textDrawList } from './kern-draw.js';
import { alikeContext, precedentsOf, suggest } from './kern-alike.js';
import { FEED_SECTIONS, INCONSISTENT, cardAfter, cardGroups, cardLabel, cardMarks, feedCards, feedSectionLabel, feedStanding, itemsOf, questionText, triedText } from './kern-feed.js';

// The hash's `feed` when it names no card: the feed opens on whichever is next.
export const FEED_NEXT = 'next';
export const MATCH = 'match';
export const KEEP = 'keep';
export const OTHERS = 'others';

// The card to show once the one at `key` is answered or skipped: one of `refused` (keys of cards holding a pair the server refused to change), else the next one not skipped (`cardAfter`), else the next of all, the skipped ones going round in the order they were skipped. Null when `after` holds no other card than the one at `key`.
export function nextCard(before, after, key, { skipped = [], refused = [] } = {}) {
  const passed = new Set(skipped);
  const open = (cards) => cards.filter((card) => card.key === key || !passed.has(card.key));
  return after.find((card) => card.key !== key && refused.includes(card.key)) ?? cardAfter(open(before), open(after), key) ?? cardAfter(before, after, key);
}

function plural(count, one, many = `${one}s`) {
  return `${formatCount(count)} ${count === 1 ? one : many}`;
}

// The two letters of a facing pair, without its sides' own keys.
export function lettersLabel(model, pairId) {
  const { doc } = model;
  const pair = doc.pairs[pairId];
  return `${doc.runes[doc.sides[pair.lead].rune].label} | ${doc.runes[doc.sides[pair.follow].rune].label}`;
}

// Whether the server's answer has the parts the feed rests on: a server that runs older code gives neither, and the feed then asks for a restart.
export function servesFeed(values) {
  const payload = values?.payload;
  return !payload || Boolean(payload.decided && payload.feed);
}

// What the author has answered about the card's pairs before: a value kept against another suggestion, or a value tried and put back (`triedText`). Empty when there is nothing to say.
export function historyText(model, values, card) {
  const keys = new Set(card.pairs.map((id) => model.pairKeys[id]));
  const kept = (values?.payload?.feed?.kept ?? []).find((one) => keys.has(`${one.lead}|${one.follow}`));
  if (kept) return `You kept ${signed(kept.by)} here before, when the suggestion was ${signed(kept.suggested)}.`;
  return triedText(model, values, card) ?? '';
}

function startsWithMark(model, pairId) {
  const { doc } = model;
  return Boolean(doc.runes[doc.sides[doc.pairs[pairId].lead].rune].glyph);
}

// Whether a card asks about a letter beside a punctuation mark.
export function besideMark(model, card) {
  const { doc } = model;
  return startsWithMark(model, card.exemplar) || Boolean(doc.runes[doc.sides[doc.pairs[card.exemplar].follow].rune].glyph);
}

// The listed precedents whose value is not the card's, which `m` gives the card's value. None unless the author chose the card's value, since a value nobody chose is none to give; and none beside a mark, where a precedent's value rightly differs with its own clearance.
export function othersToChange(model, card, valueOf) {
  return card.kind !== INCONSISTENT || besideMark(model, card) ? [] : card.precedents.filter((id) => valueOf(id) !== card.now);
}

// The entries of an answer's `keep`, `{id, by, suggested}`: the pairs `ids` recorded as meant at `by`. For the card's own pairs `suggested` is the card's; for others (`suggested` null) it is what each would be told once all of `ids` stand at `by`.
export function keptEntries(model, values, valueOf, ids, by, suggested = null) {
  if (suggested !== null) return ids.map((id) => ({ id, by, suggested }));
  const given = new Set(ids);
  const context = alikeContext(model, values, (id) => (given.has(id) ? by : valueOf(id)));
  return ids.map((id) => ({ id, by, suggested: suggest(model, id, context)?.value ?? by }));
}

// How near the ink of a drawing comes, in a few words for a caption, and `contact`, whether it overlaps, touches or passes the other side's on a row both ink. The space is `clearance` (`clearanceOf`), which counts ink on neighboring rows, so a caption and the similar pairs' tiles give one measure; it is null when the sides ink no row in common or neighboring.
export function gapWords(closest, clearance) {
  if (!closest) return { text: '', contact: false };
  if (closest.overlap) return { text: 'ink overlaps', contact: true };
  if (closest.shared && closest.gap < 0) return { text: 'strokes pass each other', contact: true };
  if (closest.shared && closest.gap === 0) return { text: 'ink touches', contact: true };
  if (clearance === null) return { text: 'no near ink', contact: false };
  if (clearance === 0) return { text: 'corners touch', contact: false };
  return { text: clearance < 0 ? 'no space' : `${clearance} px of space`, contact: false };
}

// A sample text's notation with each mark as it is written, not by its glyph's name.
export function notationText(model, text) {
  const labels = new Map(model.doc.runes.filter((rune) => rune.glyph).map((rune) => [rune.name, rune.label]));
  return text.notation.split(' ').map((token) => labels.get(token) ?? token).join(' ');
}

export function relationPhrase(relation) {
  return { flip: 'upside down', mirror: 'mirrored' }[relation] ?? relation;
}

// A real word holding one of the card's pairs at a break, `{text, at, manual}`: the shortest word of the Manual that does, the exemplar's before another pair's, else a pair's witness text. Null when no text holds one.
export function wordOf(model, card) {
  const { doc } = model;
  const ids = [card.exemplar, ...card.pairs.filter((id) => id !== card.exemplar)];
  for (const id of ids) {
    const pair = doc.pairs[id];
    const entry = runePairAt(model, doc.sides[pair.lead].rune, doc.sides[pair.follow].rune);
    let best = null;
    for (const textId of entry?.manual ?? []) {
      const text = doc.texts[textId];
      const at = text.gaps.indexOf(id);
      if (at >= 0 && (best === null || text.glyphs.length < best.text.glyphs.length)) best = { text, at, manual: true };
    }
    if (best) return best;
  }
  for (const id of ids) {
    const pair = doc.pairs[id];
    if (pair.witness !== null) return { text: doc.texts[pair.witness], at: pair.at, manual: false };
  }
  return null;
}

// The scale and the left edge that put several drawings into canvases of one width at one place, so the letters that do not move stand still from one to the next: the scale wanted, or the largest whole one that fits.
export function frameOf(draws, width, wanted) {
  const minX = Math.min(...draws.map((draw) => draw.minX));
  const maxX = Math.max(...draws.map((draw) => draw.maxX));
  const pixels = maxX - minX + 1;
  const scale = Math.max(1, Math.min(wanted, Math.floor(width / (pixels + 2))));
  return { scale, originX: Math.round((width - pixels * scale) / 2) - minX * scale };
}

// The keys of the first two groups of marks a card can be narrowed to: for the curly quotes, the opening and the closing ones.
const PART_KEYS = ['(', ')'];
// How many items a line names before it counts them instead.
const ITEMS_NAMED = 4;
const ANSWER_ACTIONS = new Set(['kern-feed-match', 'kern-feed-keep', 'kern-feed-others', 'kern-feed-skip']);
// How soon after a click another one is taken for the rest of a double click.
const CLICK_GAP_MS = 400;

// Tell separate clicks on a button from the second click of a double click: the function returned takes each click event and says whether it counts. A press of the keyboard on the button (`detail` 0) always does.
export function clickGate(gap = CLICK_GAP_MS) {
  let last = -Infinity;
  return ({ detail, timeStamp }) => {
    if (detail === 0) return true;
    const counts = detail === 1 && timeStamp - last >= gap;
    last = timeStamp;
    return counts;
  };
}

const SESSION_KEY = 'ams-review-kern-feed';
const WORD_SCALE = 5;
const TILE_SCALE = 3;
const ITEM_SCALE = 6;
const PAIR_SCALE = { least: 6, most: 30 };
// The share of the window's height the drawing takes.
const PAIR_HEIGHT = 0.36;
const GAP_BETWEEN = 16;

function loadSession() {
  try {
    const held = JSON.parse(sessionStorage.getItem(SESSION_KEY) ?? 'null');
    if (Array.isArray(held?.skipped) && [held.matched, held.kept, held.others].every(Number.isInteger)) return held;
  } catch {}
  return { skipped: [], matched: 0, kept: 0, others: 0 };
}

// Create the feed in `root`. `host` is kern-view.js's: `model`, `values`, `colors` and `valueOf` to draw from, `answer(given)` to write (`createKernWrites`'s, which hands the same object back to `refused`, `undone` and `restored`), `refusal(ids, by)` for why it cannot, `keeping(id)` for whether a "keep" of a pair has no reply yet, `unsent()` for how many changes are on their way, `write(key)` for the URL hash, `openPair(id)` for the grid, `clickUndo(event)` for a click on Undo, `say` for the live region, `toast`, and the DOM helpers `el`, `button` and `sizedContext`. Beside what is written, an answer carries its card's `key`, its `exemplar` by key, and the `tally` it counts in.
export function createKernFeed({ root, host }) {
  const { el, button, sizedContext } = host;
  const feed = {
    // The cards in the feed's order, the key of the one in front, and that one's precedents by pair id (`precedentsOf`), worked out when its evidence is first drawn.
    cards: [],
    key: null,
    evidence: null,
    // The value the right drawing shows: the suggestion until `j` or `l` moves it.
    proposed: 0,
    // The card's pairs turned off, by id: an answer leaves them as they are, and they stay open. `part` is the group of marks `(` or `)` narrowed the card to, as its pairs, or null.
    off: new Set(),
    part: null,
    // The key of the item in focus, which the large drawing shows; null for the exemplar's.
    at: null,
    // When a click brought the card in front there.
    clickedAt: -Infinity,
    // Whether `m` was pressed once, so the listed pairs it would change are marked.
    confirming: false,
    // What the server said of a pair it refused to change, by pair id, until the pair is answered again; `refused` holds those whose card has not been in front since.
    notes: new Map(),
    refused: new Set(),
    returnTo: null,
    session: loadSession(),
    error: null,
    dom: null,
    size: null,
  };

  function saveSession() {
    try {
      sessionStorage.setItem(SESSION_KEY, JSON.stringify(feed.session));
    } catch {}
  }

  function card() {
    return feed.cards.find((one) => one.key === feed.key) ?? null;
  }

  // The card's pairs an answer covers, and the one the large drawings show: the exemplar while it is among them.
  function covered(one) {
    return one.pairs.filter((id) => !feed.off.has(id));
  }

  // The pair a drawing of an item shows: the card's exemplar when the item holds it, and otherwise its first pair, of those that are on while any is.
  function pairOf(one, item) {
    const on = item.pairs.filter((id) => !feed.off.has(id));
    const among = on.length > 0 ? on : item.pairs;
    return among.includes(one.exemplar) ? one.exemplar : among[0];
  }

  function itemInFocus(one) {
    return one.items.find((item) => item.key === feed.at) ?? one.items.find((item) => item.pairs.includes(one.exemplar)) ?? one.items[0];
  }

  function drawnPair(one) {
    return pairOf(one, itemInFocus(one));
  }

  // The items with a pair that is on whose ink would meet at the value at the right.
  function inContact(one) {
    const model = host.model();
    return one.items.filter((item) => item.pairs.some((id) => !feed.off.has(id) && gapWords(pairDrawList(model, model.doc.pairs[id].member, feed.proposed).closest, null).contact));
  }

  // Work the cards out from the values as they stand, and return the cards before. A pair that waits for the reply to a "keep" is left out, since the reader has answered it.
  function compute() {
    let cards = [];
    feed.error = null;
    if (!servesFeed(host.values())) {
      feed.error = 'The review server is running older code that gives no feed. Restart it, then reload this page.';
    } else {
      try {
        cards = feedCards(host.model(), host.values(), host.valueOf, { before: feed.cards, skipped: feed.session.skipped });
      } catch (error) {
        feed.error = `The feed could not be worked out: ${error.message}`;
        console.error(error);
      }
    }
    cards = cards.flatMap((one) => {
      const pairs = one.pairs.filter((id) => !host.keeping(id));
      if (pairs.length === one.pairs.length) return [one];
      if (pairs.length === 0) return [];
      const left = { ...one, pairs, exemplar: pairs.includes(one.exemplar) ? one.exemplar : pairs[0] };
      return [{ ...left, items: itemsOf(host.model(), left) }];
    });
    const before = feed.cards;
    feed.cards = cards;
    feed.evidence = null;
    return before;
  }

  function stands(key) {
    return feed.cards.some((one) => one.key === key);
  }

  function show(key) {
    feed.key = key;
    feed.evidence = null;
    feed.confirming = false;
    feed.off.clear();
    feed.part = null;
    feed.at = null;
    feed.proposed = card()?.suggested ?? 0;
    for (const id of card()?.pairs ?? []) feed.refused.delete(id);
  }

  // The next card's key. A card that is the only one left stays in front.
  function next(before) {
    const refused = feed.cards.filter((one) => one.pairs.some((id) => feed.refused.has(id))).map((one) => one.key);
    return nextCard(before, feed.cards, feed.key, { skipped: feed.session.skipped, refused })?.key ?? card()?.key ?? null;
  }

  // Work the cards out again after a change of the values. The card in front stays while it stands, as it is or under another key (its suggestion moved with the evidence), and gives way to the next one when it does not; a card an undo brought back is shown.
  function refresh({ answered = false } = {}) {
    const key = feed.key;
    const was = card();
    const before = compute();
    if (feed.returnTo !== null && stands(feed.returnTo)) {
      show(feed.returnTo);
      feed.returnTo = null;
    } else if (answered || !stands(feed.key)) {
      const moved = !answered && was ? feed.cards.find((one) => one.pairs.includes(was.exemplar))?.key : undefined;
      show(moved ?? next(before));
    }
    render();
    if (feed.key !== key) {
      host.write(feed.key);
      announce();
    }
  }

  // Open the feed on the card `key` names, or, when it names none that stands, on the one last in front or the next.
  function open(key) {
    root.hidden = false;
    root.tabIndex = -1;
    if (!feed.dom) build();
    const before = compute();
    if (stands(key)) {
      if (feed.key !== key) show(key);
    } else if (!stands(feed.key)) show(next(before));
    measure();
    render();
    if (feed.key !== key) host.write(feed.key);
    announce();
  }

  function close() {
    root.hidden = true;
    feed.confirming = false;
  }

  function announce() {
    const one = card();
    host.say(one ? questionText(host.model(), one) : (feed.error ?? 'Nothing is left to ask.'));
  }

  function build() {
    const head = el('div', 'kern-feed-head');
    const progress = el('p', 'kern-feed-progress');
    const sections = el('div', 'kern-feed-sections');
    sections.setAttribute('role', 'group');
    sections.setAttribute('aria-label', 'Go to a section of the feed');
    head.append(progress, sections);
    const question = el('h3', 'kern-feed-question');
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
    answers.setAttribute('aria-label', 'Answers');
    const buttons = {};
    const labels = {};
    for (const [name, text, action, key, title] of [
      ['keep', '', 'kern-feed-keep', 'd', 'The value is meant: ask again only if it or the suggestion changes'],
      ['match', '', 'kern-feed-match', 'f', 'Set what is checked to the value at the right'],
      ['others', '', 'kern-feed-others', 'm', 'Give the listed similar pairs that differ this pair’s value; asks once more first'],
      ['tighter', 'Tighter', 'kern-feed-tighter', 'j', 'Tighten the drawing at the right by a pixel; nothing is written until you match'],
      ['looser', 'Looser', 'kern-feed-looser', 'l', 'Loosen the drawing at the right by a pixel; nothing is written until you match'],
      ['skip', 'Skip', 'kern-feed-skip', 'a', 'Leave the card open and bring it back after the others in this tab'],
      ['undo', 'Undo', 'kern-undo', 'u', 'Undo the last answer and return to its card'],
      ['grid', 'Open in grid', 'kern-feed-grid', 'q', 'Show this pair in the grid; the browser’s Back returns to the card'],
    ]) {
      const node = button('', action, title);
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
    const pairs = el('div', 'kern-feed-pairs');
    const similar = el('div', 'kern-feed-similar');
    const word = el('div', 'kern-feed-word');
    const empty = el('div', 'kern-feed-empty');
    const body = el('div', 'kern-feed-card');
    body.append(question, names, pair, answers, line, pairs, similar, word);
    root.replaceChildren(head, body, empty);
    feed.dom = { progress, sections, question, names, sides, buttons, labels, line, pairs, similar, word, empty, body };
    root.addEventListener('click', (event) => {
      const pressed = event.target.closest?.('button');
      if (!pressed) return;
      const { section, goto, toggle, action } = pressed.dataset;
      if (pressed.getAttribute('aria-disabled') === 'true') {
        if (action === 'kern-feed-others') handle(action);
        return;
      }
      // The second click of a double click lands on the next card, which nobody has looked at yet.
      if (ANSWER_ACTIONS.has(action) && performance.now() - feed.clickedAt < CLICK_GAP_MS) return;
      if (section) goToSection(section);
      else if (goto) host.openPair(Number(goto));
      else if (toggle) toggleItem(toggle);
      else if (action === 'kern-feed-cancel') cancel();
      else if (action === 'kern-undo') host.clickUndo(event);
      else if (action) {
        const { key } = feed;
        handle(action);
        if (feed.key !== key) feed.clickedAt = performance.now();
      }
    });
    const fit = () => {
      if (!root.hidden && measure()) render();
    };
    new ResizeObserver(fit).observe(root);
    window.addEventListener('resize', fit);
  }

  // The size of the two drawings, from the feed's width, the window's height and the inventory's widest pair. Whether it changed.
  function measure() {
    const model = host.model();
    const styles = getComputedStyle(root);
    const inner = root.clientWidth - parseFloat(styles.paddingLeft) - parseFloat(styles.paddingRight);
    if (!model || !(inner > 0)) return false;
    const width = Math.floor((inner - GAP_BETWEEN) / 2);
    const wanted = Math.min(Math.floor((window.innerHeight * PAIR_HEIGHT) / STAGE_ROWS), Math.floor(width / (gridCellPixels(model) + 2)));
    const scale = Math.max(PAIR_SCALE.least, Math.min(PAIR_SCALE.most, wanted));
    if (feed.size?.width === width && feed.size?.scale === scale) return false;
    feed.size = { width, scale };
    return true;
  }

  function paint(canvas, draw, frame, width, height) {
    const context = sizedContext(canvas, width, height);
    const originY = Math.floor((height - STAGE_ROWS * frame.scale) / 2);
    paintGuides(context, { width, scale: frame.scale, originX: 0, originY, color: host.colors().guide });
    paintSquares(context, draw.squares, { scale: frame.scale, originX: frame.originX, originY, colors: host.colors() });
  }

  function renderHead() {
    const { dom, session } = feed;
    const skipped = session.skipped.filter(stands).length;
    const unsent = host.unsent();
    dom.progress.textContent = [
      `${formatCount(feed.cards.length - skipped)} left`,
      `${formatCount(session.matched + session.kept + session.others)} answered`,
      ...(skipped > 0 ? [`${formatCount(skipped)} skipped`] : []),
      ...(unsent > 0 ? [`writing ${formatCount(unsent)}…`] : []),
    ].join(' · ');
    const current = card()?.section ?? null;
    const standing = feedStanding(feed.cards);
    dom.sections.replaceChildren(
      ...FEED_SECTIONS.filter((section) => standing[section] > 0).map((section) => {
        const node = button(`${feedSectionLabel(section)} ${formatCount(standing[section])}`, 'kern-feed-section', 'Go to the first open card of this section');
        node.dataset.section = section;
        node.dataset.focus = `section-${section}`;
        if (section === current) node.setAttribute('aria-current', 'true');
        return node;
      }),
    );
  }

  function renderEmpty() {
    const { session } = feed;
    if (feed.error) {
      feed.dom.empty.replaceChildren(el('h3', null, 'The feed is not available'), el('p', null, feed.error));
      return;
    }
    const kept = host.values()?.payload?.feed?.kept?.length ?? 0;
    const counts = [
      `${plural(session.matched, 'card')} matched`,
      `${formatCount(session.kept)} kept`,
      ...(session.others > 0 ? [`${formatCount(session.others)} answered by changing the other pairs`] : []),
    ];
    feed.dom.empty.replaceChildren(
      el('h3', null, 'Nothing is left to ask'),
      el('p', null, `In this tab: ${counts.join(', ')}. ${plural(kept, 'shape pair is', 'shape pairs are')} kept in all.`),
    );
  }

  // Draw the card, and keep the focus where it was: on the button that took the place of the one it was on, or on the feed itself when none did.
  function render() {
    const active = root.contains(document.activeElement) ? document.activeElement : null;
    draw();
    if (!active || (root.contains(document.activeElement) && document.activeElement.checkVisibility())) return;
    const { focus } = active.dataset;
    const instead = focus ? [...root.querySelectorAll('[data-focus]')].find((node) => node.dataset.focus === focus && node.checkVisibility()) : null;
    (instead ?? root).focus({ preventScroll: true });
  }

  function draw() {
    if (root.hidden || !feed.dom || !feed.size || !host.colors()) return;
    const { dom } = feed;
    const one = card();
    renderHead();
    dom.body.hidden = !one;
    dom.empty.hidden = Boolean(one);
    if (!one) {
      renderEmpty();
      return;
    }
    const model = host.model();
    dom.question.textContent = questionText(model, one);
    const drawn = drawnPair(one);
    const several = one.items.length > 1;
    const on = one.items.filter((item) => item.pairs.some((id) => !feed.off.has(id))).length;
    const name = besideMark(model, one) ? cardLabel(model, { ...one, pairs: [drawn], exemplar: drawn }) : pairLabel(model, drawn);
    dom.names.textContent = several ? `${name} · ${on === one.items.length ? `all ${on}` : `${on} of ${one.items.length}`} checked` : name;
    const touching = inContact(one);
    renderPair(one);
    renderItems(one, touching);
    renderSimilar(one);
    renderAnswers(one, touching);
    renderLine(one, touching);
  }

  // The two drawings, and the word under the evidence, at the card's value and at the proposed one.
  function renderPair(one) {
    const model = host.model();
    const { width, scale } = feed.size;
    const { member } = model.doc.pairs[drawnPair(one)];
    const at = (value) => pairDrawList(model, member, value);
    const draws = [at(one.now), at(feed.proposed)];
    // Framed by the card's own two values, so a pixel tighter or looser moves only the second letter.
    const frame = frameOf([at(one.now), at(one.suggested)], width, scale);
    const captions = ['now', feed.proposed === one.suggested ? 'suggested' : `yours, not ${signed(one.suggested)}`];
    for (const [index, side] of feed.dom.sides.entries()) {
      const value = index === 0 ? one.now : feed.proposed;
      const gap = gapWords(draws[index].closest, clearanceOf(model, drawnPair(one), value));
      side.caption.replaceChildren(el('strong', null, signed(value)), ` ${captions[index]} · `, el('span', gap.contact ? 'kern-gap touch' : 'kern-gap', gap.text));
      side.canvas.setAttribute('aria-label', `${feed.dom.names.textContent.split(' · ')[0]} at ${signed(value)}, ${gap.text}`);
      paint(side.canvas, draws[index], frame, width, STAGE_ROWS * scale);
    }
    renderWord(one, width);
  }

  function renderWord(one, width) {
    const model = host.model();
    const found = wordOf(model, { ...one, exemplar: drawnPair(one) });
    if (!found) {
      feed.dom.word.replaceChildren();
      return;
    }
    const own = new Set(covered(one));
    const notation = notationText(model, found.text);
    const draws = [one.now, feed.proposed].map((value) => textDrawList(model, found.text, (id) => (own.has(id) ? value : host.valueOf(id)), found.at));
    const frame = frameOf(draws, width, WORD_SCALE);
    const row = el('div', 'kern-feed-pair');
    for (const [index, draw] of draws.entries()) {
      const canvas = el('canvas');
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', `${notation} at ${signed(index === 0 ? one.now : feed.proposed)}`);
      paint(canvas, draw, frame, width, STAGE_ROWS * WORD_SCALE);
      row.append(canvas);
    }
    const title = el('h4', null, found.manual ? 'In a word from the Manual ' : 'In a sample text ');
    title.append(el('code', null, notation));
    feed.dom.word.replaceChildren(title, row);
  }

  // The card's items when it has several, each a toggle with its drawing now and at the value at the right.
  function renderItems(one, touching) {
    const box = feed.dom.pairs;
    if (one.items.length < 2) {
      box.replaceChildren();
      return;
    }
    const model = host.model();
    const focused = itemInFocus(one);
    const list = el('ol');
    for (const [index, item] of one.items.entries()) {
      const on = item.pairs.some((id) => !feed.off.has(id));
      const key = index < 9 ? String(index + 1) : null;
      const node = el('button');
      node.type = 'button';
      node.dataset.toggle = item.key;
      node.dataset.focus = `item-${item.key}`;
      node.setAttribute('aria-pressed', String(on));
      if (item === focused) node.setAttribute('aria-current', 'true');
      if (key) node.setAttribute('aria-keyshortcuts', key);
      if (touching.includes(item)) node.classList.add('touching');
      if (item.pairs.length > 1) node.title = item.pairs.map((id) => pairLabel(model, id)).join('\n');
      const id = pairOf(one, item);
      const box = el('span', 'kern-feed-item-check', on ? '☑' : '☐');
      box.setAttribute('aria-hidden', 'true');
      const what = el('span', 'kern-feed-item-head');
      what.append(box, ...(key ? [el('kbd', null, key)] : []), el('span', 'kern-feed-item-name', item.label));
      node.append(what, smallDrawing(id, one.now, ITEM_SCALE, one.now), el('span', 'kern-feed-item-arrow', '→'), smallDrawing(id, feed.proposed, ITEM_SCALE, one.now));
      const entry = el('li');
      entry.append(node);
      list.append(entry);
    }
    const picks = partsOf(one).map((part, index) => ({ text: `Only ${part.name}`, action: `kern-feed-part-${index + 1}`, key: PART_KEYS[index] }));
    const head = el('div', 'kern-feed-pairs-head');
    head.append(el('h4', null, 'Uncheck any to leave alone'));
    for (const { text, action, key } of [...picks, { text: 'Check all', action: 'kern-feed-all', key: 'x' }]) {
      const node = button(text, action, null, key ? [key] : []);
      node.dataset.focus = action;
      head.append(node);
    }
    box.replaceChildren(head, list);
  }

  // The groups of marks that are part of the card's, each a shortcut that leaves only its marks on.
  function partsOf(one) {
    const marks = cardMarks(host.model(), one);
    return cardGroups(host.values(), marks)
      .filter((group) => !group.whole)
      .map((group) => ({ name: group.name.replaceAll('-', ' '), ids: marks.filter((mark) => group.marks.includes(mark.name)).flatMap((mark) => mark.pairs) }));
  }

  function leaveOn(ids, name) {
    const on = new Set(ids);
    feed.off = new Set(card().pairs.filter((id) => !on.has(id)));
    feed.part = feed.off.size > 0 ? on : null;
    feed.confirming = false;
    render();
    host.say(`${name} checked`);
  }

  // Turn an item off, or on again, within the group of marks the card is narrowed to when the item has any of it. The item comes into focus, so the large drawing shows it.
  function toggleItem(key) {
    const item = card()?.items.find((one) => one.key === key);
    if (!item) return;
    const on = item.pairs.some((id) => !feed.off.has(id));
    const within = item.pairs.filter((id) => feed.part?.has(id));
    if (on) for (const id of item.pairs) feed.off.add(id);
    else for (const id of within.length > 0 ? within : item.pairs) feed.off.delete(id);
    feed.at = item.key;
    feed.confirming = false;
    render();
    host.say(`${item.label} ${on ? 'unchecked' : 'checked'}`);
  }

  // Move the focus to the item `step` places on, which the large drawing then shows.
  function moveItem(step) {
    const one = card();
    if (one.items.length < 2) return;
    const to = one.items.indexOf(itemInFocus(one)) + step;
    if (to < 0 || to >= one.items.length) return;
    feed.at = one.items[to].key;
    render();
    const node = [...root.querySelectorAll('[data-toggle]')].find((button) => button.dataset.toggle === feed.at);
    node.focus({ preventScroll: true });
    node.scrollIntoView({ block: 'nearest' });
  }

  // A pair's two shapes alone at a value, small, for a list: as wide as at the value `room` at least, so a pixel tighter moves nothing after it.
  function smallDrawing(id, value, scale = TILE_SCALE, room = value) {
    const model = host.model();
    const at = (by) => pairDrawList(model, model.doc.pairs[id].member, by);
    const draw = at(value);
    const maxX = Math.max(draw.maxX, at(room).maxX);
    const canvas = el('canvas');
    canvas.setAttribute('aria-hidden', 'true');
    paint(canvas, draw, { scale, originX: (1 - draw.minX) * scale }, (maxX - draw.minX + 3) * scale, STAGE_ROWS * scale);
    return canvas;
  }

  // A listed precedent as the model gives it: how its junction relates to the card's exemplar's, and the value it speaks for.
  function precedentOf(id, one) {
    const model = host.model();
    feed.evidence ??= new Map(precedentsOf(model, one.exemplar, alikeContext(model, host.values(), host.valueOf)).map((precedent) => [precedent.id, precedent]));
    return feed.evidence.get(id);
  }

  function tile(id, one, changing) {
    const model = host.model();
    const value = host.valueOf(id);
    const canvas = smallDrawing(id, value);
    const open = el('button', null, lettersLabel(model, id));
    open.type = 'button';
    open.dataset.goto = String(id);
    open.title = `${pairLabel(model, id)}\nOpen in the grid`;
    const { relation = 'same', gives = value } = precedentOf(id, one) ?? {};
    // Beside a mark a precedent can speak for another value than its own, since the two pairs' clearances differ.
    const notes = [...(relation === 'same' ? [] : [relationPhrase(relation)]), ...(gives === value ? [] : [`speaks for ${signed(gives)}`])];
    const change = (from, to) => (changing ? `${from} → ${to}` : from);
    const clearance = clearanceOf(model, id, value);
    const figures = el('div', 'kern-feed-figures');
    if (clearance !== null) figures.append(el('span', 'kern-feed-space', `${change(String(clearance), String(clearanceOf(model, id, one.now)))} px`));
    figures.append(el('span', null, change(signed(value), signed(one.now))));
    const what = el('div');
    what.append(
      figures,
      open,
      ...notes.map((note) => el('span', 'kern-feed-relation', note)),
    );
    const node = el('li', changing ? 'changing' : null);
    node.append(canvas, what);
    return node;
  }

  function renderSimilar(one) {
    const changing = new Set(feed.confirming ? othersToChange(host.model(), one, host.valueOf) : []);
    const nodes = [];
    for (const [title, ids] of [
      [one.relation === 'flip' ? 'Similar pairs, upside down' : 'Similar pairs', one.precedents],
      ['Similar, but at another value', one.counter],
    ]) {
      if (ids.length === 0) continue;
      const group = el('section');
      const list = el('ol');
      list.append(...ids.map((id) => tile(id, one, changing.has(id))));
      group.append(el('h4', null, title), list);
      nodes.push(group);
    }
    feed.dom.similar.replaceChildren(...nodes);
  }

  function renderAnswers(one, touching) {
    const { labels, buttons } = feed.dom;
    const others = othersToChange(host.model(), one, host.valueOf).length;
    labels.match.textContent = `Match ${signed(feed.proposed)}`;
    labels.keep.textContent = `Keep ${signed(one.now)}`;
    if (feed.confirming) labels.others.textContent = 'Yes, change them';
    else labels.others.textContent = others === 0 ? 'Change the others' : others === 1 ? 'Change the other' : `Change the ${others} others`;
    // `aria-disabled` and not `disabled`, which would take the focus off a button in use.
    const none = covered(one).length === 0;
    for (const [node, off] of [[buttons.others, others === 0], [buttons.match, none || touching.length > 0], [buttons.keep, none]]) node.setAttribute('aria-disabled', String(off));
  }

  // The line under the answers: the question `m` asks, else which items' ink would meet, else what the server said of the last answer, else what was answered before.
  function renderLine(one, touching) {
    const { line } = feed.dom;
    line.className = 'kern-feed-line';
    if (feed.confirming) {
      const ids = othersToChange(host.model(), one, host.valueOf);
      const names = ids.map((id) => `${lettersLabel(host.model(), id)} (${signed(host.valueOf(id))})`);
      line.classList.add('asking');
      line.replaceChildren(
        el('span', null, `Set ${ids.length === 1 ? 'this pair' : `these ${ids.length} pairs`} to ${signed(one.now)}? ${names.join(', ')}`),
        button('Change', 'kern-feed-others', null, ['m']),
        button('Cancel', 'kern-feed-cancel', null, ['Esc']),
      );
      for (const node of line.querySelectorAll('button')) node.dataset.focus = 'others';
      return;
    }
    const met = one.items.length > 1 && touching.length > 0 ? `At ${signed(feed.proposed)} the ink meets for ${touching.length > ITEMS_NAMED ? `${touching.length} of these` : touching.map((item) => item.label).join(', ')}.` : null;
    const note = met ?? one.pairs.map((id) => feed.notes.get(id)).find(Boolean);
    if (note) line.classList.add('error');
    line.replaceChildren(el('span', null, note ?? historyText(host.model(), host.values(), one)));
  }

  function goToSection(section) {
    const passed = new Set(feed.session.skipped);
    const inSection = feed.cards.filter((one) => one.section === section).map((one) => one.key);
    const key = inSection.find((one) => !passed.has(one)) ?? inSection[0];
    if (key === undefined) return;
    show(key);
    render();
    host.write(key);
    announce();
  }

  // Count an answer in this tab's tally, or take it off again once it is undone or refused.
  function count(group, on) {
    if (Boolean(group.counted) === on) return;
    group.counted = on;
    feed.session[group.tally] = Math.max(0, feed.session[group.tally] + (on ? 1 : -1));
    saveSession();
  }

  // Write an answer and go on to the next card at once. A value that is not the suggestion would be asked about again, so matching to one records it as meant too, and matching to the value the pairs have is keeping it. The pairs turned off are left as they are, so what is left of the card stays open.
  function answer(kind, one) {
    const model = host.model();
    const ids = kind === OTHERS ? othersToChange(model, one, host.valueOf) : covered(one);
    if (ids.length === 0) {
      host.toast('Everything on the card is off, so there is nothing to answer');
      render();
      return;
    }
    if (kind === MATCH && inContact(one).length > 0) {
      host.toast('The ink meets at that value');
      return;
    }
    const by = kind === MATCH ? feed.proposed : one.now;
    const sets = kind === OTHERS || by !== one.now;
    const refusal = sets ? host.refusal(ids, by) : null;
    if (refusal) {
      feed.notes.set(one.exemplar, refusal);
      render();
      return;
    }
    let keep = [];
    if (kind === OTHERS) keep = keptEntries(model, host.values(), host.valueOf, ids, by);
    else if (by !== one.suggested) keep = keptEntries(model, host.values(), host.valueOf, ids, by, one.suggested);
    feed.session.skipped = feed.session.skipped.filter((key) => key !== one.key);
    feed.returnTo = null;
    for (const id of [...ids, one.exemplar]) feed.notes.delete(id);
    const given = {
      name: cardLabel(model, one),
      ids,
      from: new Map(ids.map((id) => [id, kind === OTHERS ? host.valueOf(id) : one.now])),
      by,
      keep,
      key: one.key,
      exemplar: model.pairKeys[one.exemplar],
      tally: kind === OTHERS ? 'others' : sets ? 'matched' : 'kept',
      counted: false,
    };
    count(given, true);
    host.answer(given);
    refresh({ answered: true });
  }

  function step(delta) {
    const to = feed.proposed + delta;
    if (Math.abs(to) > BY_LIMIT) {
      host.toast(`A kern value stays within ${BY_LIMIT} pixels either way`);
      return;
    }
    feed.proposed = to;
    host.say(`${signed(to)} at the right; y sets it`);
  }

  function handle(action) {
    const one = card();
    if (action === 'kern-feed-grid') {
      host.openPair(one ? drawnPair(one) : null);
      return;
    }
    if (!one) return;
    if (action.startsWith('kern-feed-part-')) {
      const part = partsOf(one)[Number(action.slice('kern-feed-part-'.length)) - 1];
      if (part) leaveOn(part.ids, `Only ${part.name}`);
      return;
    }
    if (action === 'kern-feed-item-next' || action === 'kern-feed-item-prev') {
      moveItem(action === 'kern-feed-item-next' ? 1 : -1);
      return;
    }
    if (action === 'kern-feed-all') {
      leaveOn(one.pairs, 'Everything');
      return;
    }
    if (action.startsWith('kern-feed-pair-')) {
      const item = one.items.length > 1 ? one.items[Number(action.slice('kern-feed-pair-'.length)) - 1] : undefined;
      if (item) toggleItem(item.key);
      return;
    }
    const confirming = feed.confirming;
    feed.confirming = false;
    if (action === 'kern-feed-match') {
      answer(MATCH, one);
    } else if (action === 'kern-feed-keep') {
      answer(KEEP, one);
    } else if (action === 'kern-feed-others') {
      const others = othersToChange(host.model(), one, host.valueOf).length;
      if (others > 0 && confirming) {
        answer(OTHERS, one);
        return;
      }
      if (one.kind !== INCONSISTENT) host.toast('You have not set this pair’s value, so there is none to give the others');
      else if (besideMark(host.model(), one)) host.toast('Beside a mark each pair’s own clearance decides its value, so there is no one value to give the others');
      else if (others === 0) host.toast('Every listed pair already has this pair’s value');
      else host.say(`Set ${plural(others, 'listed pair')} to ${signed(one.now)}? m again to confirm, Escape to cancel`);
      feed.confirming = others > 0;
      render();
    } else if (action === 'kern-feed-tighter' || action === 'kern-feed-looser') {
      step(action === 'kern-feed-tighter' ? -1 : 1);
      render();
    } else if (action === 'kern-feed-skip') {
      feed.returnTo = null;
      feed.session.skipped = [...feed.session.skipped.filter((key) => key !== one.key && stands(key)), one.key];
      saveSession();
        refresh({ answered: true });
    }
  }

  function cancel() {
    if (!feed.confirming) return;
    feed.confirming = false;
    render();
  }

  // The server took nothing of an answer: its card comes next, as it stands now, with `text` on it. `contact`: ink that would touch is why, which turning part of the card off can avoid.
  function refused(given, text, contact) {
    count(given, false);
    const exemplar = host.model().pairByKey.get(given.exemplar);
    if (exemplar === undefined) return;
    feed.notes.set(exemplar, contact && given.ids.length > 1 ? `${text} Turn those off to answer for the rest.` : text);
    feed.refused.add(exemplar);
  }

  // An answer is being undone, so its card comes back in front once the values say so.
  function undone(group) {
    count(group, false);
    feed.returnTo = group.key;
  }

  // The undo of an answer failed, so it counts again and its card need not come back.
  function restored(group) {
    count(group, true);
    if (feed.returnTo === group.key) feed.returnTo = null;
  }

  // Another inventory numbers the pairs anew, so what is held by number goes.
  function forget() {
    feed.off.clear();
    feed.part = null;
    feed.notes.clear();
    feed.refused.clear();
    feed.cards = [];
  }

  // How many cards are open, for the button that opens the feed, or null when the feed cannot say.
  function openCount() {
    if (root.hidden) compute();
    return feed.error ? null : feed.cards.length;
  }

  return { open, close, refresh, render, handle, cancel, refused, undone, restored, forget, openCount };
}
