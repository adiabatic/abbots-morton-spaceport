export const LETTERS = [
  { code: 0xE650, name: 'Pea', family: 'qsPea' },
  { code: 0xE651, name: 'Bay', family: 'qsBay' },
  { code: 0xE652, name: 'Tea', family: 'qsTea' },
  { code: 0xE653, name: 'Day', family: 'qsDay' },
  { code: 0xE654, name: 'Key', family: 'qsKey' },
  { code: 0xE655, name: 'Gay', family: 'qsGay' },
  { code: 0xE656, name: 'Thaw', family: 'qsThaw' },
  { code: 0xE657, name: 'They', family: 'qsThey' },
  { code: 0xE658, name: 'Fee', family: 'qsFee' },
  { code: 0xE659, name: 'Vie', family: 'qsVie' },
  { code: 0xE65A, name: 'See', family: 'qsSee' },
  { code: 0xE65B, name: 'Zoo', family: 'qsZoo' },
  { code: 0xE65C, name: 'She', family: 'qsShe' },
  { code: 0xE65D, name: "J'ai", family: 'qsJai' },
  { code: 0xE65E, name: 'Cheer', family: 'qsCheer' },
  { code: 0xE65F, name: 'Jay', family: 'qsJay' },
  { code: 0xE660, name: 'Ye', family: 'qsYe' },
  { code: 0xE661, name: 'Way', family: 'qsWay' },
  { code: 0xE662, name: 'He', family: 'qsHe' },
  { code: 0xE663, name: 'Why', family: 'qsWhy' },
  { code: 0xE664, name: '-ing', family: 'qsIng' },
  { code: 0xE665, name: 'May', family: 'qsMay' },
  { code: 0xE666, name: 'No', family: 'qsNo' },
  { code: 0xE667, name: 'Low', family: 'qsLow' },
  { code: 0xE668, name: 'Roe', family: 'qsRoe' },
  { code: 0xE669, name: 'Loch', family: 'qsLoch' },
  { code: 0xE66A, name: 'Llan', family: 'qsLlan' },
  { code: 0xE66B, name: 'Excite', family: 'qsExcite' },
  { code: 0xE66C, name: 'Exam', family: 'qsExam' },
  { code: 0xE670, name: 'It', family: 'qsIt' },
  { code: 0xE671, name: 'Eat', family: 'qsEat' },
  { code: 0xE672, name: 'Et', family: 'qsEt' },
  { code: 0xE673, name: 'Eight', family: 'qsEight' },
  { code: 0xE674, name: 'At', family: 'qsAt' },
  { code: 0xE675, name: 'I', family: 'qsI' },
  { code: 0xE676, name: 'Ah', family: 'qsAh' },
  { code: 0xE677, name: 'Awe', family: 'qsAwe' },
  { code: 0xE678, name: 'Ox', family: 'qsOx' },
  { code: 0xE679, name: 'Oy', family: 'qsOy' },
  { code: 0xE67A, name: 'Utter', family: 'qsUtter' },
  { code: 0xE67B, name: 'Out', family: 'qsOut' },
  { code: 0xE67C, name: 'Owe', family: 'qsOwe' },
  { code: 0xE67D, name: 'Foot', family: 'qsFoot' },
  { code: 0xE67E, name: 'Ooze', family: 'qsOoze' },
];

const PIXEL_FONT_RE = /Abbots Morton Spaceport|Departure Mono/;

// Any code that sets --font-stack must also set --font-smoothing, --font-smoothing-osx, and --font-smooth to match. The first font in the stack decides: pixel fonts get smoothing off, and any other font gets the platform default.
function applyFontSmoothing(el, fontStack) {
  const pixel = PIXEL_FONT_RE.test(fontStack.split(',')[0]);
  el.style.setProperty('--font-smoothing', pixel ? 'none' : 'subpixel-antialiased');
  el.style.setProperty('--font-smoothing-osx', pixel ? 'grayscale' : 'auto');
  el.style.setProperty('--font-smooth', pixel ? 'never' : 'auto');
}

const QUIKSCRIPT_LETTER = /[\uE650-\uE67F]/u;
const ORDINARY_LETTER = /\p{L}/u;
// From one Quikscript letter to the last one before a letter of another script, with the marks that touch either end.
const QUIKSCRIPT_RUN = /[^\p{L}\s]*[\uE650-\uE67F](?:[^\p{L}]*[\uE650-\uE67F])*[^\p{L}\s]*/gu;

// Puts all the Quikscript under `element` in the class `quikscript`, so a page can style it apart from the prose around it. An element with no letter of another script takes the class whole, its punctuation and digits with it, and each run of Quikscript amid such letters gets a span of its own. Quikscript is in the Private Use Area, so `\p{L}` matches none of it.
export function markQuikscript(element) {
  const text = element.textContent;
  if (!QUIKSCRIPT_LETTER.test(text)) return;
  if (!ORDINARY_LETTER.test(text)) {
    element.classList.add('quikscript');
    return;
  }
  for (const node of [...element.childNodes]) {
    if (node.nodeType === 1) markQuikscript(node);
    else if (node.nodeType === 3 && QUIKSCRIPT_LETTER.test(node.textContent)) {
      const parts = [];
      let end = 0;
      for (const run of node.textContent.matchAll(QUIKSCRIPT_RUN)) {
        const span = document.createElement('span');
        span.className = 'quikscript';
        span.textContent = run[0];
        parts.push(node.textContent.slice(end, run.index), span);
        end = run.index + run[0].length;
      }
      node.replaceWith(...parts, node.textContent.slice(end));
    }
  }
}

export function hashParams() {
  return new URLSearchParams(location.hash.slice(1));
}

// Rewrites the URL in place, so a change of view adds no step to the reader's history.
export function replaceHash(params) {
  const hash = params.toString();
  history.replaceState(null, '', hash === '' ? location.pathname + location.search : `#${hash}`);
}

// The font a page shows, as its URL's hash holds it: `font=mono`, `level=junior` and `weight=bold`. Each is left out for Sans, Senior and Regular, which a page opens in.
export function readFontParams(params) {
  return {
    isSans: params.get('font') !== 'mono',
    isSenior: params.get('level') !== 'junior',
    weightIndex: params.get('weight') === 'bold' ? 1 : 0,
  };
}

export function writeFontParams(params, { isSans, isSenior, weightIndex }) {
  for (const [name, value, shown] of [['font', 'mono', !isSans], ['level', 'junior', !isSenior], ['weight', 'bold', weightIndex === 1]]) {
    if (shown) params.set(name, value);
    else params.delete(name);
  }
}

// `opts.initial` is the font to open in, as `readFontParams` gives it. `opts.onApply` is called whenever the page takes a state, and `opts.onChange` only when a button changed it.
export function initToggles(opts = {}) {
  const fontOrderToggle = opts.fontOrderToggle && document.getElementById(opts.fontOrderToggle);
  const fontToggle = opts.fontToggle && document.getElementById(opts.fontToggle);
  const levelToggle = opts.levelToggle && document.getElementById(opts.levelToggle);
  const weightToggle = opts.weightToggle && document.getElementById(opts.weightToggle);
  const titleEl = opts.titleEl && document.querySelector(opts.titleEl);

  const sizeContainer = opts.sizeToggle && document.getElementById(opts.sizeToggle);
  const sizeDown = sizeContainer && sizeContainer.querySelector('.size-down');
  const sizeDisplay = sizeContainer && sizeContainer.querySelector('.size-display');
  const sizeUp = sizeContainer && sizeContainer.querySelector('.size-up');

  let { isSans, isSenior, weightIndex } = opts.initial ?? readFontParams(new URLSearchParams());
  let dmFirst = false;
  const weights = [400, 700];
  const weightLabels = ['Regular', 'Bold'];
  const sizes = [11, 22, 33, 44, 55, 66, 77, 88];
  let sizeIndex = 1;

  function applyState() {
    let fontFamily, fontTitle;
    if (isSans) {
      const level = isSenior ? 'Senior' : 'Junior';
      fontFamily = `'Abbots Morton Spaceport Sans ${level}'`;
      fontTitle = `Abbots Morton Spaceport Sans ${level}`;
      if (levelToggle) levelToggle.hidden = false;
    } else {
      fontFamily = "'Abbots Morton Spaceport Mono'";
      fontTitle = 'Abbots Morton Spaceport Mono';
      if (levelToggle) levelToggle.hidden = true;
    }

    const fontStack = dmFirst
      ? `'Departure Mono', ${fontFamily}, monospace`
      : `${fontFamily}, 'Departure Mono', monospace`;

    document.documentElement.style.setProperty('--font-stack', fontStack);
    applyFontSmoothing(document.documentElement, fontStack);
    // How far short of its last letter's advance an underline stops: the blank pixel that ends a Sans letter. A Mono letter, Departure Mono's included, has blank pixels on both sides.
    document.documentElement.style.setProperty('--line-trim', isSans && !dmFirst ? 'calc(1em / 11)' : '0px');
    document.documentElement.style.setProperty('--font-weight', String(weights[weightIndex]));
    // Departure Mono has no Bold, so in Mono Bold what it draws stays Regular beside the letters AMS Mono Bold draws.
    document.documentElement.style.setProperty('--font-synthesis-weight', isSans || weightIndex === 0 ? 'auto' : 'none');
    if (titleEl) titleEl.textContent = fontTitle;
    if (fontToggle) fontToggle.textContent = isSans ? 'Sans' : 'Mono';
    if (levelToggle) levelToggle.textContent = isSenior ? 'Senior' : 'Junior';
    if (weightToggle) weightToggle.textContent = weightLabels[weightIndex];

    if (sizeDisplay) {
      document.documentElement.style.setProperty('--font-size', sizes[sizeIndex] + 'px');
      sizeDisplay.textContent = sizes[sizeIndex] + 'px';
    }

    if (opts.onApply) opts.onApply({ isSans, isSenior, dmFirst, fontTitle, fontStack });
  }

  function getState() {
    return { isSans, isSenior, dmFirst, weightIndex };
  }

  function setState(state) {
    ({ isSans, isSenior, weightIndex } = state);
    applyState();
  }

  function changed() {
    applyState();
    if (opts.onChange) opts.onChange(getState());
  }

  if (fontToggle) {
    fontToggle.addEventListener('click', () => {
      isSans = !isSans;
      changed();
    });
  }

  if (levelToggle) {
    levelToggle.addEventListener('click', () => {
      isSenior = !isSenior;
      changed();
    });
  }

  if (weightToggle) {
    weightToggle.addEventListener('click', () => {
      weightIndex = (weightIndex + 1) % weights.length;
      changed();
    });
  }

  if (sizeDown) {
    sizeDown.addEventListener('click', () => {
      if (sizeIndex > 0) sizeIndex--;
      changed();
    });
  }

  if (sizeUp) {
    sizeUp.addEventListener('click', () => {
      if (sizeIndex < sizes.length - 1) sizeIndex++;
      changed();
    });
  }

  if (fontOrderToggle) {
    fontOrderToggle.addEventListener('click', () => {
      dmFirst = !dmFirst;
      fontOrderToggle.textContent = dmFirst ? 'DM first' : 'AMS first';
      changed();
    });
  }

  applyState();

  return { applyState, getState, setState };
}

// Every localStorage key the site uses. `openHighlights` is the only code that writes to localStorage, and it takes only a key named here, so `wipeSettings` clears all the site keeps and nothing else: every project page of the same GitHub account shares this origin's localStorage.
export const STORAGE_KEYS = {
  manualHighlights: 'ams-highlights',
  tablesHighlights: 'ams-joins-highlights',
};

export function wipeSettings() {
  for (const key of Object.values(STORAGE_KEYS)) localStorage.removeItem(key);
}

// The marks kept under one key, shared by every open tab. `highlighted` is the live set. `set` and `clear` read what the other tabs have kept before they write, and `onChange` is called when another tab's write changes the set, so the page can draw it.
export function openHighlights(storageKey, onChange) {
  if (!Object.values(STORAGE_KEYS).includes(storageKey)) throw new Error(`${storageKey} is not in STORAGE_KEYS`);

  const highlighted = new Set();

  function read() {
    let kept;
    try {
      kept = new Set(JSON.parse(localStorage.getItem(storageKey)) || []);
    } catch {
      return; // Storage is blocked or holds something else: the page goes on with the marks it has.
    }
    highlighted.clear();
    for (const path of kept) highlighted.add(path);
  }

  function save() {
    localStorage.setItem(storageKey, JSON.stringify([...highlighted]));
  }

  read();
  window.addEventListener('storage', (event) => {
    // A `clear()` of the whole storage names no key.
    if (event.key !== storageKey && event.key !== null) return;
    read();
    onChange();
  });

  return {
    highlighted,
    set(path, on) {
      read();
      if (on) highlighted.add(path);
      else highlighted.delete(path);
      save();
    },
    clear() {
      highlighted.clear();
      save();
    },
  };
}

export function initHighlights(opts = {}) {
  const tableSelector = opts.tableSelector || '.pairings';
  const spanSelector = 'span[data-expect], span[data-expect-noncanonically]';
  const tables = [...document.querySelectorAll(tableSelector)];
  const wordLists = opts.wordListSelector ? [...document.querySelectorAll(opts.wordListSelector)] : [];
  const passages = opts.passageSelector ? [...document.querySelectorAll(opts.passageSelector)] : [];

  // A path names a table's cell by its table, row and column, a word list's term (`dt-`) by its list and place, and a passage's word (`span-`) likewise.
  function elementAt(path) {
    const [kind, ...rest] = path.split('-');
    if (kind === 'dt') return wordLists[rest[0]]?.querySelectorAll('dt')[rest[1]];
    if (kind === 'span') return passages[rest[0]]?.querySelectorAll(spanSelector)[rest[1]];
    return tables[kind]?.rows[rest[0]]?.cells[rest[1]];
  }

  function draw() {
    for (const el of document.querySelectorAll('.highlighted')) el.classList.remove('highlighted');
    for (const path of store.highlighted) elementAt(path)?.classList.add('highlighted');
  }

  const store = openHighlights(opts.storageKey, draw);
  draw();

  function toggle(el, path) {
    store.set(path, el.classList.toggle('highlighted'));
  }

  for (const [ti, table] of tables.entries()) {
    table.addEventListener('click', (e) => {
      const td = e.target.closest('td');
      if (!td || td.isContentEditable) return;
      const row = td.parentElement;
      toggle(td, `${ti}-${[...table.rows].indexOf(row)}-${[...row.cells].indexOf(td)}`);
    });
  }

  for (const [di, dl] of wordLists.entries()) {
    dl.addEventListener('click', (e) => {
      const dt = e.target.closest('dt');
      if (dt) toggle(dt, `dt-${di}-${[...dl.querySelectorAll('dt')].indexOf(dt)}`);
    });
  }

  for (const [pi, passage] of passages.entries()) {
    passage.addEventListener('click', (e) => {
      const span = e.target.closest(spanSelector);
      if (span) toggle(span, `span-${pi}-${[...passage.querySelectorAll(spanSelector)].indexOf(span)}`);
    });
  }

  function clearAllHighlights() {
    for (const el of document.querySelectorAll('.highlighted')) el.classList.remove('highlighted');
    store.clear(); // Last, since it throws where the browser blocks storage.
  }

  return { clearAllHighlights };
}

export function initEscapeToClear(clearFn) {
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') clearFn();
  });
}
