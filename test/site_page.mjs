// Runs a page of site/ in node for test/test_site_pages.py: `openTab` parses the page's own HTML into a small stand-in for the DOM and runs its module scripts over it, with the site's modules they import. It holds what those scripts use and nothing more: no layout, no styles and no animation. Tabs opened with one `storage` share it, and each hears the others' writes as `storage` events. Navigations and `storage` events arrive in a later task, as a browser's do, so a test awaits `settle()` before it looks.
import fs from 'node:fs';

const SITE = new URL('../site/', import.meta.url);
const VOID = new Set(['br', 'hr', 'img', 'input', 'link', 'meta']);
const NAMED = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0', zwnj: '\u200c', mdash: '—', ndash: '–', minus: '−', lsquo: '‘', rsquo: '’', ldquo: '“', rdquo: '”' };

export const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

function decode(text) {
  return text.replace(/&(?:#x([0-9a-f]+)|#(\d+)|(\w+));/gi, (whole, hex, decimal, name) =>
    hex ? String.fromCodePoint(parseInt(hex, 16)) : decimal ? String.fromCodePoint(Number(decimal)) : NAMED[name] ?? whole);
}

class Target {
  #listeners = new Map();

  addEventListener(type, listener, options) {
    if (!this.#listeners.has(type)) this.#listeners.set(type, []);
    this.#listeners.get(type).push({ listener, once: options?.once });
  }

  fire(type, event = {}) {
    const full = { type, target: this, stopped: false, preventDefault() {}, stopPropagation() { this.stopped = true; }, ...event };
    for (let at = this; at && !full.stopped; at = at.parentNode) {
      for (const entry of [...(at.heard(type))]) {
        if (entry.once) at.heard(type).splice(at.heard(type).indexOf(entry), 1);
        entry.listener(full);
      }
    }
  }

  heard(type) {
    return this.#listeners.get(type) ?? [];
  }
}

class TextNode {
  nodeType = 3;

  constructor(text) {
    this.textContent = text;
  }

  replaceWith(...nodes) {
    const siblings = this.parentNode.childNodes;
    siblings.splice(siblings.indexOf(this), 1, ...nodes.map((node) => adopt(this.parentNode, node)));
  }
}

function adopt(parent, node) {
  const child = typeof node === 'object' ? node : new TextNode(String(node));
  child.parentNode = parent;
  return child;
}

function compound(element, selector) {
  for (const [, tag, id, name, attribute, value, pseudo] of selector.matchAll(/([a-z]\w*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]|:([\w-]+)/gy)) {
    if (tag && element.tagName !== tag.toUpperCase()) return false;
    if (id && element.id !== id) return false;
    if (name && !element.classList.contains(name)) return false;
    if (attribute && !(element.attributes.has(attribute) && (value === undefined || element.attributes.get(attribute) === value))) return false;
    if (pseudo === 'checked' && !element.checked) return false;
    if (pseudo === 'first-child' && element.parentNode.children[0] !== element) return false;
    if (pseudo === 'popover-open' && !element.popoverOpen) return false;
  }
  return true;
}

function matches(element, selectors) {
  return selectors.split(',').some((selector) => {
    const parts = selector.trim().split(/\s+/);
    if (!compound(element, parts.pop())) return false;
    let at = element.parentNode;
    while (parts.length > 0 && at instanceof Element) {
      if (compound(at, parts.at(-1))) parts.pop();
      at = at.parentNode;
    }
    return parts.length === 0;
  });
}

class Element extends Target {
  nodeType = 1;
  childNodes = [];
  attributes = new Map();
  parentNode = null;
  isContentEditable = false;
  offsetHeight = 0;
  offsetWidth = 0;
  scrollHeight = 100;

  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase();
    const classes = () => (this.attributes.get('class') ?? '').split(/\s+/).filter(Boolean);
    const write = (names) => this.attributes.set('class', [...new Set(names)].join(' '));
    this.classList = {
      contains: (name) => classes().includes(name),
      add: (...names) => write([...classes(), ...names]),
      remove: (...names) => write(classes().filter((name) => !names.includes(name))),
      toggle: (name, on = !classes().includes(name)) => {
        if (on) this.classList.add(name);
        else this.classList.remove(name);
        return on;
      },
    };
    this.style = { setProperty: (name, value) => { this.style[name] = value; } };
    this.dataset = new Proxy({}, {
      get: (_, key) => this.attributes.get(`data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`),
      set: (_, key, value) => { this.attributes.set(`data-${key}`, String(value)); return true; },
    });
  }

  get id() { return this.attributes.get('id') ?? ''; }
  get className() { return this.attributes.get('class') ?? ''; }
  set className(value) { this.attributes.set('class', value); }
  get title() { return this.attributes.get('title') ?? ''; }
  set title(value) { this.attributes.set('title', value); }
  get hidden() { return this.attributes.has('hidden'); }
  set hidden(on) {
    if (on) this.attributes.set('hidden', '');
    else this.attributes.delete('hidden');
  }
  get value() { return this.typed ?? this.attributes.get('value') ?? ''; }
  set value(value) { this.typed = String(value); }
  set contentEditable(value) { this.isContentEditable = value === 'true'; }
  get children() { return this.childNodes.filter((node) => node instanceof Element); }
  get parentElement() { return this.parentNode instanceof Element ? this.parentNode : null; }
  get rows() { return this.querySelectorAll('tr'); }
  get cells() { return this.children; }
  get textContent() { return this.childNodes.map((node) => node.textContent).join(''); }
  set textContent(text) { this.childNodes = text === '' ? [] : [adopt(this, String(text))]; }
  set innerHTML(html) {
    if (html !== '') throw new Error('the stand-in only empties an element through innerHTML');
    this.childNodes = [];
  }

  append(...nodes) { this.childNodes.push(...nodes.map((node) => adopt(this, node))); }
  appendChild(node) { this.append(node); return node; }
  remove() { this.parentNode.childNodes = this.parentNode.childNodes.filter((node) => node !== this); }
  matches(selectors) { return matches(this, selectors); }
  closest(selectors) {
    for (let at = this; at instanceof Element; at = at.parentNode) if (matches(at, selectors)) return at;
    return null;
  }
  querySelectorAll(selectors) {
    const found = [];
    const walk = (element) => {
      for (const child of element.children) {
        if (matches(child, selectors)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  querySelector(selectors) { return this.querySelectorAll(selectors)[0] ?? null; }
  click() { this.fire('click'); }
  focus() {}
  scrollIntoView() {}
  showPopover() { this.popoverOpen = true; }
  hidePopover() { this.popoverOpen = false; }
}

function parse(html, window) {
  const document = new Element('#document');
  document.parentNode = window;
  document.createElement = (tag) => new Element(tag);
  document.createTextNode = (text) => new TextNode(text);
  document.getElementById = (id) => document.querySelector(`#${id}`);
  const scripts = [];
  let at = document;
  for (const [, tag, attributes, raw, end, text] of html.matchAll(/<!--.*?-->|<!doctype[^>]*>|<(\w+)((?:\s+[\w-]+(?:="[^"]*"|='[^']*')?)*)\s*\/?>(?:(?<=<(?:script|style)\b[^>]*>)(.*?)<\/(?:script|style)>)?|<\/(\w+)\s*>|([^<]+)/gis)) {
    if (tag) {
      const element = new Element(tag);
      for (const [, name, double, single] of attributes.matchAll(/([\w-]+)(?:="([^"]*)"|='([^']*)')?/g)) element.attributes.set(name, decode(double ?? single ?? ''));
      if (element.attributes.has('contenteditable')) element.isContentEditable = true;
      at.append(element);
      if (tag === 'script') scripts.push(raw);
      if (raw === undefined && !VOID.has(tag)) at = element;
    } else if (end) {
      if (at.tagName !== end.toUpperCase()) throw new Error(`</${end}> closes a <${at.tagName.toLowerCase()}>`);
      at = at.parentNode;
    } else if (text) at.append(decode(text));
  }
  document.documentElement = document.querySelector('html');
  document.body = document.querySelector('body');
  return { document, scripts };
}

// A module's source as part of one function body: its `export`s are plain declarations, and its imports are the modules put before it.
function inline(source, seen) {
  let before = '';
  const body = source.replace(/^\s*import \{[^}]*\} from ['"]\.\/([\w.-]+)['"];$/gm, (_, name) => {
    if (!seen.has(name)) {
      seen.add(name);
      before += inline(fs.readFileSync(new URL(name, SITE), 'utf8'), seen);
    }
    return '';
  }).replace(/^export /gm, '');
  return `${before}\n${body}`;
}

// A font file as far as `stylisticSetsOf` reads one: a GSUB whose feature list names `tags`.
export function fontWithSets(tags) {
  const table = 28;
  const view = new DataView(new ArrayBuffer(table + 10 + 2 + tags.length * 6));
  const tag = (at, text) => {
    for (const [i, letter] of [...text].entries()) view.setUint8(at + i, letter.charCodeAt(0));
  };
  view.setUint16(4, 1);
  tag(12, 'GSUB');
  view.setUint32(20, table);
  view.setUint16(table + 6, 10);
  view.setUint16(table + 10, tags.length);
  for (const [i, name] of tags.entries()) tag(table + 12 + i * 6, name);
  return view.buffer;
}

export function makeStorage(entries = {}) {
  const values = new Map(Object.entries(entries));
  return { values, tabs: [] };
}

// Storage as a page finds it where the browser blocks it: every use throws.
export function blockedStorage() {
  const refuse = () => {
    throw new DOMException('The operation is insecure.', 'SecurityError');
  };
  return { values: { get: refuse, set: refuse, delete: refuse, clear: refuse }, tabs: [] };
}

export function openTab(page, { hash = '', storage = makeStorage(), fonts = {} } = {}) {
  const window = new Target();
  const { document, scripts } = parse(fs.readFileSync(new URL(page, SITE), 'utf8'), window);
  const entries = [hash];
  const later = (type, event) => setTimeout(() => window.fire(type, event), 0);
  const location = {
    pathname: `/${page}`,
    search: '',
    reload() {},
    get hash() { return entries.at(-1); },
    set hash(value) {
      const next = value === '' || value.startsWith('#') ? value : `#${value}`;
      if (next === entries.at(-1)) return;
      entries.push(next);
      later('hashchange');
    },
  };
  const history = {
    replaceState(_state, _title, url) { entries[entries.length - 1] = url.includes('#') ? url.slice(url.indexOf('#')) : ''; },
  };
  const wrote = (key) => {
    for (const other of storage.tabs) if (other !== window) setTimeout(() => other.fire('storage', { key }), 0);
  };
  const localStorage = {
    getItem: (key) => storage.values.get(key) ?? null,
    setItem: (key, value) => { storage.values.set(key, String(value)); wrote(key); },
    removeItem: (key) => { storage.values.delete(key); wrote(key); },
    clear: () => { storage.values.clear(); wrote(null); },
  };
  const fetch = async (name) => ({ ok: name in fonts, status: 404, arrayBuffer: async () => fonts[name] });
  storage.tabs.push(window);
  const globals = { window, document, location, history, localStorage, fetch, navigator: {} };
  new Function(...Object.keys(globals), inline(scripts.join('\n'), new Set()))(...Object.values(globals));
  return {
    document,
    location,
    $: (selector) => document.querySelector(selector),
    all: (selector) => document.querySelectorAll(selector),
    back() { entries.pop(); later('hashchange'); },
  };
}
