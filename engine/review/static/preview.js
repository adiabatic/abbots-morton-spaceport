export const LETTER_CODEPOINTS = new Map([
  ['pea', 0xe650],
  ['bay', 0xe651],
  ['tea', 0xe652],
  ['day', 0xe653],
  ['key', 0xe654],
  ['gay', 0xe655],
  ['thaw', 0xe656],
  ['they', 0xe657],
  ['fee', 0xe658],
  ['vie', 0xe659],
  ['see', 0xe65a],
  ['zoo', 0xe65b],
  ['she', 0xe65c],
  ['jai', 0xe65d],
  ['cheer', 0xe65e],
  ['jay', 0xe65f],
  ['ye', 0xe660],
  ['way', 0xe661],
  ['he', 0xe662],
  ['why', 0xe663],
  ['ing', 0xe664],
  ['may', 0xe665],
  ['no', 0xe666],
  ['low', 0xe667],
  ['roe', 0xe668],
  ['loch', 0xe669],
  ['llan', 0xe66a],
  ['excite', 0xe66b],
  ['exam', 0xe66c],
  ['it', 0xe670],
  ['eat', 0xe671],
  ['et', 0xe672],
  ['eight', 0xe673],
  ['at', 0xe674],
  ['i', 0xe675],
  ['ah', 0xe676],
  ['awe', 0xe677],
  ['ox', 0xe678],
  ['oy', 0xe679],
  ['utter', 0xe67a],
  ['out', 0xe67b],
  ['owe', 0xe67c],
  ['foot', 0xe67d],
  ['ooze', 0xe67e],
]);

const SPECIAL_TOKENS = new Map([
  ['zwnj', '\u200c'],
  ['◊zwnj', '\u200c'],
  ['␣', ' '],
]);

// Only the apostrophe inside J’ai and the hyphen that opens -ing belong to a name, so quotes and dashes around a name stay punctuation ('·Pea' keeps its quotes).
export function normalizeName(piece) {
  return piece
    .toLowerCase()
    .replace(/(?<=\p{L})['’](?=\p{L})/gu, '')
    .replace(/^-(?=ing$)/u, '');
}

function hexChar(piece) {
  const explicit = piece.match(/^(?:u\+|uni)([0-9a-f]{4,6})$/i);
  const bare = explicit ? null : piece.match(/^[0-9a-f]{4}$/i);
  if (!explicit && !bare) return null;
  const code = parseInt(explicit ? explicit[1] : piece, 16);
  // Bare four-digit hex counts only inside the BMP Private Use Area, so an ordinary word that is also hex ("deed") is reported as an unknown name instead of becoming a surrogate or an unrelated character.
  if (!explicit && !(code >= 0xe000 && code <= 0xf8ff)) return null;
  if (code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) return null;
  return String.fromCodePoint(code);
}

function resolveToken(piece) {
  const special = SPECIAL_TOKENS.get(piece.toLowerCase());
  if (special !== undefined) return special;
  const codepoint = LETTER_CODEPOINTS.get(normalizeName(piece));
  if (codepoint !== undefined) return String.fromCodePoint(codepoint);
  return hexChar(piece);
}

// Resolves a token with punctuation stuck to either end of it (·Pea, (·Tea) “·Low”), keeping the punctuation as literal text. The widest span that names a token wins, so -ing keeps its hyphen and ◊zwnj its diamond.
function resolveWithPunctuation(piece) {
  const whole = resolveToken(piece);
  if (whole !== null) return whole;
  const lead = piece.match(/^[^\p{L}\p{N}]*/u)[0].length;
  const trail = piece.match(/[^\p{L}\p{N}]*$/u)[0].length;
  for (let start = 0; start <= lead; start += 1) {
    for (let end = piece.length; end >= Math.max(piece.length - trail, start + 1); end -= 1) {
      if (start === 0 && end === piece.length) continue;
      const core = resolveToken(piece.slice(start, end));
      if (core !== null) return piece.slice(0, start) + core + piece.slice(end);
    }
  }
  return null;
}

// A piece resolves to its token with any punctuation around it, or, when it holds no Latin letter, to itself (3, ?!, pasted Quikscript). `token` says which, since only a token can sit on either side of a separating dot.
function resolveSegment(segment) {
  const resolved = resolveWithPunctuation(segment);
  if (resolved !== null) return { text: resolved, token: true };
  if (!/[a-z]/iu.test(segment)) return { text: segment, token: false };
  return null;
}

// A plain dot separates letters (.Day.Utter) where a token follows it and a token or the start of the piece precedes it, provided every lettered stretch between dots resolves. Every other dot is a literal period, as in ·Day. or 3.14.
function resolveDotted(piece) {
  const segments = piece.split('.');
  const resolved = segments.map(resolveSegment);
  if (resolved.some((segment) => segment === null)) return null;
  let text = resolved[0].text;
  for (let index = 1; index < segments.length; index += 1) {
    const previousOpens = resolved[index - 1].token || (index === 1 && segments[0] === '');
    if (!(resolved[index].token && previousOpens)) text += '.';
    text += resolved[index].text;
  }
  return text;
}

export function parsePreview(input) {
  const unknown = [];
  const words = [];
  for (const word of input.trim().split(/\s+/u)) {
    if (word === '') continue;
    if (word === '·') {
      words.push('·');
      continue;
    }
    let text = '';
    // In a run of middots the last one separates letters and the rest are literal namer dots, so ··Roe writes a namer dot before ·Roe.
    for (const piece of word.split(/(?=◊)|(·+)/u)) {
      if (piece === undefined || piece === '') continue;
      if (piece.startsWith('·')) {
        text += piece.slice(1);
        continue;
      }
      const dotted = piece.includes('.') ? resolveDotted(piece) : null;
      const resolved = dotted ?? resolveSegment(piece)?.text ?? null;
      if (resolved !== null) text += resolved;
      else unknown.push(piece);
    }
    words.push(text);
  }
  return { text: words.join(' '), unknown };
}

const STYLISTIC_SET_TAG = /^ss(?:0[1-9]|1\d|20)$/u;

// Returns the stylistic sets (ss01–ss20) that a font's GSUB or GPOS feature list declares, sorted and without repeats, so the preview offers exactly the sets the font carries. `bytes` is the whole font file, as an ArrayBuffer or a Uint8Array.
export function stylisticSetsOf(bytes) {
  const data = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
  const tagAt = (offset) => String.fromCharCode(...data.subarray(offset, offset + 4));
  const sets = new Set();
  const tableCount = view.getUint16(4);
  for (let record = 12; record < 12 + tableCount * 16; record += 16) {
    const table = tagAt(record);
    if (table !== 'GSUB' && table !== 'GPOS') continue;
    const tableStart = view.getUint32(record + 8);
    const featureList = tableStart + view.getUint16(tableStart + 6);
    const featureCount = view.getUint16(featureList);
    for (let index = 0; index < featureCount; index += 1) {
      const feature = tagAt(featureList + 2 + index * 6);
      if (STYLISTIC_SET_TAG.test(feature)) sets.add(feature);
    }
  }
  return [...sets].sort();
}
