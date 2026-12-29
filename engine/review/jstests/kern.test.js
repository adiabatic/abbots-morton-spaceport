import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import {
  ACROSS_ZWNJ,
  INVENTORY_FORMAT,
  OVERLAY,
  BY_LIMIT,
  SCOPE_FACING,
  SCOPE_LETTERS,
  SECTION_AFTER,
  SECTION_BEFORE,
  SECTION_LETTERS,
  SECTION_MARKS,
  WORD,
  blockOf,
  builtValue,
  carriedFacing,
  classMembers,
  clearanceOf,
  countRows,
  comparablesOf,
  configNames,
  edgeLikeness,
  closestInk,
  decidersOf,
  deciderText,
  deltaSet,
  facingOrder,
  facingScope,
  followsLetters,
  hasMarks,
  historyAfterReply,
  indexInventory,
  indexValues,
  inkGapText,
  inventoryMoved,
  inventoryRefusal,
  isApart,
  journalLines,
  junctionOf,
  listLine,
  listedAt,
  listedFacing,
  listedNote,
  lettersScope,
  lettersValue,
  likenessText,
  liveValue,
  manualTexts,
  moveFacing,
  moveGridCursor,
  moveListCursor,
  nearRelativesOf,
  nextAfterApart,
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
  refusalText,
  resolvePairList,
  relationText,
  relationWord,
  relativesIndex,
  relativesOf,
  relativesToGive,
  relativesValue,
  resendAfter,
  runePairAt,
  scopeRecord,
  sectionAxes,
  sectionCursor,
  sectionOf,
  selectionFromState,
  selectionOfPair,
  shiftedPositions,
  shownValue,
  signed,
  splitStanding,
  staleAnswer,
  stalenessLines,
  stepInOrder,
  stepListed,
  stateFromSelection,
  textFocus,
  valueForClearance,
  valuesAfterFetch,
  worstInk,
} from '../static/kern.js';

// The fixture is a slice of a build's inventory (engine/build-blood/kern_inventory.blood) to ·No, ·Tea and ·It and what their witnesses need, which a test of the build package's shape check holds to the inventory's shape (engine/build-blood/inventory_shape.blood); the values fixture is `GET /kern`'s shape (engine/review/kern_routes.py), set ·No.flipped before half ·Tea by −1 in the rune files, by that facing pair's own record, and ·No.loop before full ·Tea by −1 in the built font.
const fixtureDir = new URL('../fixtures/', import.meta.url);
const inventory = JSON.parse(await readFile(new URL('kern-inventory.json', fixtureDir), 'utf8'));
const payload = JSON.parse(await readFile(new URL('kern-values.json', fixtureDir), 'utf8'));
const model = indexInventory(inventory);
const values = indexValues(payload);
const rune = (name) => model.runeIndex.get(name);
const noTea = runePairAt(model, rune('qsNo'), rune('qsTea'));
const pairNamed = (lead, follow) => model.pairByKey.get(`${lead}|${follow}`);
const flippedHalf = pairNamed('qsNo[flipped]', 'qsTea[half exit=x-height]');
const loopFull = pairNamed('qsNo[loop]', 'qsTea[full]');

test('the fixture is an inventory the view accepts, and anything else is refused with a reason', () => {
  assert.equal(inventoryRefusal(inventory), null);
  assert.match(inventoryRefusal({ ...inventory, format: 'ams-kern-inventory/0' }), new RegExp(INVENTORY_FORMAT));
  assert.match(inventoryRefusal({ ...inventory, texts: null }), /texts/);
  assert.ok(inventoryRefusal(null));
});

test('a rune pair is found by its two runes, and lists facing pairs that face those runes', () => {
  assert.ok(noTea);
  assert.equal(noTea.pairs.length, 4);
  for (const id of noTea.pairs) {
    const pair = inventory.pairs[id];
    assert.equal(inventory.sides[pair.lead].rune, rune('qsNo'));
    assert.equal(inventory.sides[pair.follow].rune, rune('qsTea'));
  }
  assert.ok(noTea.pairs.includes(noTea.rep));
  assert.equal(runePairAt(model, rune('qsNo'), 999), null);
});

test('the live values come with their deciders, and a facing pair no record decides reads 0', () => {
  assert.equal(liveValue(model, values, flippedHalf), -1);
  assert.equal(deciderText(decidersOf(model, values, flippedHalf)), 'qsNo.yaml kern[0]');
  assert.equal(liveValue(model, values, loopFull), 0);
  assert.equal(deciderText(decidersOf(model, values, loopFull)), null);
  assert.equal(deciderText([{ file: 'glyph_data/runes/qsUtter.yaml', path: 'kern[2]', inherited: true }]), 'qsUtter.yaml kern[2] (inherited)');
});

test('a value the built font lacks, or one it has that the rune files no longer set, is marked', () => {
  assert.equal(builtValue(model, values, loopFull), -1);
  assert.equal(notInFont(model, values, flippedHalf), true);
  assert.equal(notInFont(model, values, loopFull), true);
  for (const id of noTea.pairs) {
    if (id !== flippedHalf && id !== loopFull) assert.equal(notInFont(model, values, id), false);
  }
});

test('while the rune files do not resolve, the view shows the built values and marks nothing', () => {
  const broken = indexValues({ ...payload, live: { values: [], error: { message: 'the kern blocks on disk do not resolve', issues: [['E-KERN-UNMATCHED', 'qsNo.yaml:kern[0] matches no break']] } } });
  assert.equal(liveValue(model, broken, loopFull), -1);
  assert.equal(liveValue(model, broken, flippedHalf), 0);
  assert.equal(notInFont(model, broken, loopFull), false);
  assert.deepEqual(decidersOf(model, broken, flippedHalf), []);
  const lines = stalenessLines(model, broken);
  assert.equal(lines[0].level, 'error');
  assert.deepEqual(lines[0].issues, [['E-KERN-UNMATCHED', 'qsNo.yaml:kern[0] matches no break']]);
});

test('no values at all read as 0 everywhere, and the status says so', () => {
  const none = indexValues(null);
  assert.equal(liveValue(model, none, flippedHalf), 0);
  assert.equal(notInFont(model, none, flippedHalf), false);
  assert.equal(stalenessLines(model, none)[0].level, 'error');
});

test('the staleness lines name a running pass, stale tables, an inventory over other tables, and a moved Manual or glyph-name map', () => {
  assert.deepEqual(stalenessLines(model, values), []);
  const stale = indexValues({
    ...payload,
    pass: { pid: '4242' },
    tables: { inputs: 'x', current: false },
    inventory: { ...payload.inventory, tables_current: false, manual_current: false },
  });
  const texts = stalenessLines(model, stale).map((line) => line.text);
  assert.ok(texts.some((text) => text.includes('4242')));
  assert.ok(texts.some((text) => text.includes('make artifact-cycle')));
  assert.ok(texts.some((text) => text.includes('other tables')));
  assert.ok(texts.some((text) => text.includes('Manual') && text.includes('glyph-name map')));
});

test('the view loads the inventory again only when the server holds one with another stamp', () => {
  assert.equal(inventoryMoved(model, values), false);
  const moved = indexValues({ ...payload, inventory: { ...payload.inventory, stamp: { ...inventory.stamp, tables: 'other' } } });
  assert.equal(inventoryMoved(model, moved), true);
  assert.equal(inventoryMoved(model, indexValues({ ...payload, inventory: { present: false, stamp: null } })), false);
});

test('a rune pair reached mid-word has no chip; one reached only across a ZWNJ or under ss10 says which', () => {
  assert.equal(reachChip(model, noTea), null);
  const fake = (reaches) => {
    const doc = { ...inventory, pairs: reaches.map((reach) => ({ ...inventory.pairs[0], reach })) };
    return [indexInventory(doc), { pairs: reaches.map((_reach, index) => index) }];
  };
  assert.equal(reachChip(...fake([[ACROSS_ZWNJ], [ACROSS_ZWNJ]])), 'only across a ZWNJ');
  assert.equal(reachChip(...fake([[OVERLAY]])), 'only under ss10');
  assert.equal(reachChip(...fake([[ACROSS_ZWNJ, OVERLAY], [ACROSS_ZWNJ]])), 'only across a ZWNJ or under ss10');
  assert.equal(reachChip(...fake([[ACROSS_ZWNJ], [WORD, ACROSS_ZWNJ]])), null);
  assert.equal(reachText([WORD, ACROSS_ZWNJ, OVERLAY]), 'mid-word, across a ZWNJ, under ss10');
});

test('the grid cursor moves one cell at a time and stays inside the grid', () => {
  assert.deepEqual(moveGridCursor({ row: 0, col: 0 }, 'kern-up', 5), { row: 0, col: 0 });
  assert.deepEqual(moveGridCursor({ row: 0, col: 0 }, 'kern-down', 5), { row: 1, col: 0 });
  assert.deepEqual(moveGridCursor({ row: 4, col: 4 }, 'kern-right', 5), { row: 4, col: 4 });
  assert.deepEqual(moveGridCursor({ row: 2, col: 2 }, 'kern-left', 5), { row: 2, col: 1 });
  assert.deepEqual(moveGridCursor({ row: 2, col: 2 }, 'kern-jump', 5), { row: 2, col: 2 });
  assert.equal(moveFacing(0, -1, 4), 0);
  assert.equal(moveFacing(3, 1, 4), 3);
  assert.equal(moveFacing(1, 1, 4), 2);
});

// The fixture's inventory with two punctuation marks after its letters, as a build with kern glyphs lists them (`glyph: true`).
const marked = indexInventory({
  ...inventory,
  runes: [...inventory.runes, { name: 'period', label: '.', letters: [0x2e], glyph: true }, { name: 'periodcentered.lowered', label: 'periodcentered.lowered', letters: [0xb7], glyph: true }],
});
const markAt = (name) => marked.runeIndex.get(name);

test('an inventory with punctuation marks has four grids: letters, a letter before a mark, a mark before a letter, and two marks', () => {
  assert.equal(hasMarks(model), false);
  assert.equal(hasMarks(marked), true);
  const letters = [...inventory.runes.keys()];
  const leads = marked.leadLetters;
  const marks = [markAt('period'), markAt('periodcentered.lowered')];
  assert.deepEqual(sectionAxes(marked, SECTION_LETTERS), { rows: leads, cols: letters });
  assert.deepEqual(sectionAxes(marked, SECTION_AFTER), { rows: leads, cols: marks });
  assert.deepEqual(sectionAxes(marked, SECTION_BEFORE), { rows: marks, cols: letters });
  assert.deepEqual(sectionAxes(marked, SECTION_MARKS), { rows: marks, cols: marks });
  assert.deepEqual(sectionAxes(model, SECTION_AFTER), { rows: leads, cols: letters }, 'with no mark every section is the letters');
  assert.deepEqual(sectionAxes(model, SECTION_MARKS), { rows: leads, cols: letters });
  assert.equal(sectionOf(marked, { row: 0, col: 1 }), SECTION_LETTERS);
  assert.equal(sectionOf(marked, { row: 0, col: marks[0] }), SECTION_AFTER);
  assert.equal(sectionOf(marked, { row: marks[1], col: 0 }), SECTION_BEFORE);
  assert.equal(sectionOf(marked, { row: marks[0], col: marks[1] }), SECTION_MARKS);
  assert.equal(nextSection(marked, SECTION_LETTERS), SECTION_AFTER);
  assert.equal(nextSection(marked, SECTION_AFTER), SECTION_BEFORE);
  assert.equal(nextSection(marked, SECTION_BEFORE), SECTION_MARKS);
  assert.equal(nextSection(marked, SECTION_MARKS), SECTION_LETTERS);
  assert.equal(nextSection(model, SECTION_LETTERS), SECTION_LETTERS);
});

test('a ligature’s row follows its last letter, and its column does not move; a ligature with ·Out keeps its row', () => {
  const names = ['qsDay', 'qsDay_qsUtter', 'qsWhy', 'qsWhy_qsUtter', 'qsUtter', 'qsOut', 'qsOut_qsTea', 'qsTea', 'qsTea_qsOy', 'qsOy'];
  const ligatured = indexInventory({ ...inventory, runes: names.map((name) => ({ name, label: name, letters: [] })), rune_pairs: [], pairs: [], sides: [] });
  const { rows, cols } = sectionAxes(ligatured, SECTION_LETTERS);
  assert.deepEqual(rows.map((index) => names[index]), ['qsDay', 'qsWhy', 'qsUtter', 'qsDay_qsUtter', 'qsWhy_qsUtter', 'qsOut', 'qsOut_qsTea', 'qsTea', 'qsOy', 'qsTea_qsOy']);
  assert.deepEqual(cols, [...names.keys()]);
});

test('a section opens at the cursor’s own letter, and the two mark sections exchange the pair', () => {
  const no = markAt('qsNo');
  const tea = markAt('qsTea');
  const period = markAt('period');
  assert.deepEqual(sectionCursor(marked, SECTION_AFTER, { row: no, col: tea }), { row: no, col: period });
  assert.deepEqual(sectionCursor(marked, SECTION_BEFORE, { row: no, col: period }), { row: period, col: no });
  assert.deepEqual(sectionCursor(marked, SECTION_AFTER, { row: period, col: no }), { row: no, col: period });
  assert.deepEqual(sectionCursor(marked, SECTION_LETTERS, { row: period, col: tea }), { row: tea, col: tea });
  const lowered = markAt('periodcentered.lowered');
  assert.deepEqual(sectionCursor(marked, SECTION_MARKS, { row: no, col: period }), { row: period, col: period }, 'the mark the cursor has, on both axes');
  assert.deepEqual(sectionCursor(marked, SECTION_MARKS, { row: period, col: no }), { row: period, col: period });
  assert.deepEqual(sectionCursor(marked, SECTION_MARKS, { row: no, col: tea }), { row: period, col: period }, 'with no mark, the first row and column');
  assert.deepEqual(sectionCursor(marked, SECTION_BEFORE, { row: period, col: lowered }), { row: period, col: 0 });
  assert.deepEqual(sectionCursor(marked, SECTION_AFTER, { row: period, col: lowered }), { row: 0, col: lowered });
});

test('in a section the grid’s moves go through its rows and columns alone, held at its edges', () => {
  const axes = sectionAxes(marked, SECTION_AFTER);
  const first = { row: axes.rows[0], col: axes.cols[0] };
  assert.deepEqual(moveGridCursor(first, 'kern-right', marked.size, axes), { row: axes.rows[0], col: axes.cols[1] });
  assert.deepEqual(moveGridCursor({ row: axes.rows[0], col: axes.cols[1] }, 'kern-right', marked.size, axes), { row: axes.rows[0], col: axes.cols[1] });
  assert.deepEqual(moveGridCursor(first, 'kern-left', marked.size, axes), first);
  assert.deepEqual(moveGridCursor(first, 'kern-down', marked.size, axes), { row: axes.rows[1], col: axes.cols[0] });
  assert.deepEqual(moveGridCursor({ row: axes.rows.at(-1), col: axes.cols[0] }, 'kern-down', marked.size, axes), { row: axes.rows.at(-1), col: axes.cols[0] });
});

test('a query names a punctuation mark by its character or its glyph name, with a space between the two', () => {
  const no = markAt('qsNo');
  assert.deepEqual(pairFromQuery('no .', marked), { lead: no, follow: markAt('period') });
  assert.deepEqual(pairFromQuery('. ·no', marked), { lead: markAt('period'), follow: no });
  assert.deepEqual(pairFromQuery('·no period', marked), { lead: no, follow: markAt('period') });
  assert.deepEqual(pairFromQuery('no periodcentered.lowered', marked), { lead: no, follow: markAt('periodcentered.lowered') });
  assert.deepEqual(pairFromQuery('·no·tea', marked), { lead: no, follow: markAt('qsTea') });
  assert.equal(pairFromQuery('no ,', marked), null);
});

test('a query of pasted Quikscript names the runes its Private Use Area characters are typed with, as their names would', () => {
  const char = (name) => String.fromCodePoint(inventory.runes.find((one) => one.name === name).letters[0]);
  const [day, no, utter] = [char('qsDay'), char('qsNo'), char('qsUtter')];
  assert.deepEqual(pairFromQuery(`${day}${no}`, model), { lead: rune('qsDay'), follow: rune('qsNo') });
  assert.deepEqual(pairFromQuery(` ${day} ${no} `, model), { lead: rune('qsDay'), follow: rune('qsNo') });
  assert.deepEqual(pairFromQuery(`${day}·no`, model), { lead: rune('qsDay'), follow: rune('qsNo') });
  assert.deepEqual(pairFromQuery(`${day}${utter}`, model), { lead: rune('qsDay'), follow: rune('qsUtter') }, 'two letters, never their ligature');
  assert.deepEqual(pairFromQuery(`${no}‌${day}`, model), { lead: rune('qsNo'), follow: rune('qsDay') }, 'a ZWNJ is ignored');
  assert.deepEqual(pairFromQuery(`${no}︀${day}︁`, model), { lead: rune('qsNo'), follow: rune('qsDay') }, 'variation selectors are ignored');
  assert.equal(pairFromQuery(day, model), null);
  assert.equal(pairFromQuery(`${day}${no}${day}`, model), null);
  const angled = indexInventory({ ...inventory, runes: [...inventory.runes, { name: 'qsAngleParenLeft', label: 'qsAngleParenLeft', letters: [0xe66e], glyph: true }, { name: 'period', label: '.', letters: [0x2e], glyph: true }] });
  const at = (name) => angled.runeIndex.get(name);
  assert.deepEqual(pairFromQuery(`\u{E66E}${no}`, angled), { lead: at('qsAngleParenLeft'), follow: at('qsNo') });
  assert.deepEqual(pairFromQuery(`${no}.`, angled), { lead: at('qsNo'), follow: at('period') });
});

test('a query names a pair of runes by their letters, ligatures with a plus', () => {
  assert.deepEqual(pairFromQuery('·no·tea', model), { lead: rune('qsNo'), follow: rune('qsTea') });
  assert.deepEqual(pairFromQuery('No Tea', model), { lead: rune('qsNo'), follow: rune('qsTea') });
  assert.deepEqual(pairFromQuery('.it.no', model), { lead: rune('qsIt'), follow: rune('qsNo') });
  assert.equal(pairFromQuery('·no', model), null);
  assert.equal(pairFromQuery('·no·nothing', model), null);
  const ligature = inventory.runes.find((one) => one.name.includes('_'));
  if (ligature) {
    const typed = ligature.label.replace('·', '');
    assert.deepEqual(pairFromQuery(`${typed} ·no`, model), { lead: rune(ligature.name), follow: rune('qsNo') });
  }
});

test('the selection round-trips through the URL hash, and a hash the inventory cannot read selects the first cell', () => {
  const cursor = { row: rune('qsNo'), col: rune('qsTea') };
  const facing = noTea.pairs.indexOf(flippedHalf);
  const state = stateFromSelection(model, cursor, facing);
  assert.deepEqual(state, { pair: 'qsNo:qsTea', facing: 'qsNo[flipped]|qsTea[half exit=x-height]' });
  assert.deepEqual(selectionFromState(model, state.pair, state.facing), { cursor, facing });
  assert.deepEqual(selectionFromState(model, 'qsNope:qsTea', null), { cursor: { row: 0, col: 0 }, facing: 0 });
  assert.deepEqual(selectionFromState(model, 'qsNo:qsTea', 'no such pair'), { cursor, facing: 0 });
});

// A list of pairs as a link gives it: a rune the fixture lacks, two letters it has, two that never meet at a break, ·No·Tea, and a token that is not lead:follow.
const listed = resolvePairList(model, parsePairList('qsSeee:qsTea,qsIt:qsNo,qsPea:qsBay,qsNo:qsTea,qsNope'));
const noTeaCursor = { row: rune('qsNo'), col: rune('qsTea') };
const itNoCursor = { row: rune('qsIt'), col: rune('qsNo') };

test('a list of pairs is read in its order, each pair once, and a token that is not lead:follow keeps its place', () => {
  assert.deepEqual(parsePairList(' qsNo:qsTea, qsIt:qsNo,,qsNo:qsTea,qsNope,a:b:c'), [
    { name: 'qsNo:qsTea', lead: 'qsNo', follow: 'qsTea', facing: null },
    { name: 'qsIt:qsNo', lead: 'qsIt', follow: 'qsNo', facing: null },
    { name: 'qsNope', lead: null, follow: null, facing: null },
    { name: 'a:b:c', lead: null, follow: null, facing: null },
  ]);
  assert.deepEqual(parsePairList(null), []);
  assert.deepEqual(parsePairList(' , '), []);
  assert.equal(pairListText(parsePairList('qsNo:qsTea,qsIt:qsNo,qsNo:qsTea')), 'qsNo:qsTea,qsIt:qsNo');
  assert.equal(pairListText([]), null);
  const text = 'qsSee:qsOwe,qsZoo:qsOwe,qsDay_qsUtter:qsTea';
  assert.equal(pairListText(parsePairList(text)), text);
});

test('each listed pair is resolved against the inventory, and one it does not know, or whose letters never meet, says which', () => {
  assert.deepEqual(
    listed.map((item) => item.cursor),
    [null, itNoCursor, { row: rune('qsPea'), col: rune('qsBay') }, noTeaCursor, null],
  );
  assert.equal(listed[3].entry, noTea);
  assert.equal(listed[2].entry, null);
  assert.deepEqual(listed[0].missing, ['qsSeee']);
  assert.deepEqual(resolvePairList(model, parsePairList('qsZz:qsZz'))[0].missing, ['qsZz']);
  assert.deepEqual(
    listed.map((item) => listedNote(item)),
    [
      { unknown: true, text: 'the kern inventory has no qsSeee' },
      null,
      { unknown: false, text: 'never meet at a break' },
      null,
      { unknown: true, text: 'not two letters written lead:follow, or two shapes written lead|follow' },
    ],
  );
  assert.equal(listLine(listed), 'The link lists 5 pairs of letters, 2 not in the kern inventory and 1 whose letters never meet at a break.');
  assert.equal(listLine(listed.slice(1, 2)), 'The link lists 1 pair of letters.');
});

test('the list’s cursor steps over the pairs the inventory does not know, and its moves hold it at either end', () => {
  assert.equal(listedAt(listed, noTeaCursor), 3);
  assert.equal(listedAt(listed, { row: 0, col: 0 }), -1);
  assert.equal(stepListed(listed, 1, 1), 2);
  assert.equal(stepListed(listed, 2, 1), 3);
  assert.equal(stepListed(listed, 3, 1), null);
  assert.equal(stepListed(listed, 1, -1), null);
  assert.equal(stepListed(listed, -1, 1), 1);
  assert.equal(moveListCursor(listed, 1, 'kern-up'), 1);
  assert.equal(moveListCursor(listed, 1, 'kern-down'), 2);
  assert.equal(moveListCursor(listed, 2, 'kern-right'), 3);
  assert.equal(moveListCursor(listed, 3, 'kern-right'), 3);
  assert.equal(moveListCursor(listed, 3, 'kern-left'), 2);
  assert.equal(moveListCursor(listed, 2, 'kern-jump'), 2);
});

test('in list mode the hash’s pair is focused when it is listed, and otherwise the first listed pair the inventory knows', () => {
  const facing = noTea.pairs.indexOf(flippedHalf);
  assert.deepEqual(selectionFromState(model, null, null, listed), { cursor: itNoCursor, facing: 0 });
  assert.deepEqual(selectionFromState(model, 'qsNo:qsTea', 'qsNo[flipped]|qsTea[half exit=x-height]', listed), { cursor: noTeaCursor, facing });
  assert.deepEqual(selectionFromState(model, 'qsTea:qsTea', null, listed), { cursor: itNoCursor, facing: 0 });
  assert.deepEqual(selectionFromState(model, 'qsNope:qsTea', null, listed), { cursor: itNoCursor, facing: 0 });
  const unknown = resolvePairList(model, parsePairList('qsSeee:qsTea'));
  assert.deepEqual(selectionFromState(model, 'qsNo:qsTea', null, unknown), { cursor: noTeaCursor, facing: 0 });
});

test('a listed facing pair is drawn as itself, opened on, and told from another of the same two letters', () => {
  const key = 'qsNo[flipped]|qsTea[half exit=x-height]';
  const other = model.pairKeys[noTea.pairs.find((id) => id !== flippedHalf)];
  assert.deepEqual(parsePairList(key), [{ name: key, lead: 'qsNo', follow: 'qsTea', facing: key }]);
  assert.equal(pairListText(parsePairList(`${key},qsIt:qsNo`)), `${key},qsIt:qsNo`);
  const list = resolvePairList(model, parsePairList(`qsIt:qsNo,${other},${key},qsNo:qsTea,qsNo[gone]|qsTea,a|b|c`));
  assert.deepEqual(list[2].entry.pairs, [flippedHalf]);
  assert.equal(list[2].entry.rep, flippedHalf);
  assert.deepEqual([list[2].id, list[3].id, list[3].entry], [flippedHalf, null, noTea]);
  assert.deepEqual(listedNote(list[4]), { unknown: true, text: 'the kern inventory has no qsNo[gone]|qsTea' });
  assert.equal(listedNote(list[5]).unknown, true);
  assert.equal(listLine(list.slice(0, 4)), 'The link lists 4 pairs.');
  assert.equal(listedFacing(noTea, list[2]), noTea.pairs.indexOf(flippedHalf));
  assert.equal(listedFacing(noTea, list[3]), 0);
  // The selected facing pair says which, then where the cursor was; two letters listed as such keep the cursor.
  assert.equal(listedAt(list, noTeaCursor), 1);
  assert.equal(listedAt(list, noTeaCursor, flippedHalf), 2);
  assert.equal(listedAt(list, noTeaCursor, flippedHalf, 1), 2);
  assert.equal(listedAt(list, noTeaCursor, -5, 2), 2);
  assert.equal(listedAt(list, noTeaCursor, flippedHalf, 3), 3);
  assert.equal(listedAt(list, itNoCursor, null, 2), 0);
  const alone = resolvePairList(model, parsePairList(key));
  const chosen = { cursor: noTeaCursor, facing: noTea.pairs.indexOf(flippedHalf) };
  assert.deepEqual(selectionFromState(model, null, null, alone), chosen);
  assert.deepEqual(selectionFromState(model, 'qsNo:qsTea', null, alone), chosen);
  assert.deepEqual(selectionFromState(model, 'qsNo:qsTea', other, alone), { cursor: noTeaCursor, facing: noTea.pairs.indexOf(model.pairKeys.indexOf(other)) });
});

test('a value shifts every glyph after its break, and a join never moves', () => {
  const text = { x: [0, 5, 11, 12], gaps: [-1, 7, -1] };
  assert.deepEqual(shiftedPositions(text, () => -1), [0, 5, 10, 11]);
  assert.deepEqual(shiftedPositions({ x: [0, 4, 9], gaps: [3, 4] }, (id) => (id === 3 ? -1 : 2)), [0, 3, 10]);
  assert.deepEqual(shiftedPositions(text, () => 0), text.x);
});

test('the closest ink is measured on the closest shared row, or between boxes with none', () => {
  const left = [{ x: 3, y: 0 }, { x: 4, y: 1 }];
  assert.deepEqual(closestInk(left, [{ x: 6, y: 0 }, { x: 6, y: 1 }]), { gap: 1, y: 1, shared: true, overlap: false });
  assert.deepEqual(closestInk(left, [{ x: 5, y: 1 }]), { gap: 0, y: 1, shared: true, overlap: false });
  assert.deepEqual(closestInk(left, [{ x: 7, y: 5 }]), { gap: 2, y: null, shared: false, overlap: false });
  assert.equal(closestInk([], left), null);
  assert.equal(inkGapText({ gap: 0, y: 1, shared: true, overlap: false }).level, 'touch');
  assert.equal(inkGapText({ gap: 2, y: 5, shared: true, overlap: false }).text, 'closest ink 2 px, at y=5');
  assert.equal(signed(-2), '−2');
  assert.equal(signed(1), '+1');
  assert.equal(signed(0), '0');
});

test('every witness text in the fixture holds its facing pair at its gap', () => {
  for (const [id, pair] of inventory.pairs.entries()) {
    if (pair.witness === null) continue;
    assert.equal(inventory.texts[pair.witness].gaps[pair.at], id);
  }
});

test('only a pixel both sides ink is an overlap; strokes that pass each other without one are told apart', () => {
  const left = [{ x: 3, y: 0 }, { x: 4, y: 1 }];
  const shared = closestInk(left, [{ x: 4, y: 1 }]);
  assert.equal(shared.overlap, true);
  assert.deepEqual(inkGapText(shared), { level: 'over', text: 'ink overlaps' });
  const passing = closestInk(left, [{ x: 3, y: 1 }, { x: 5, y: 0 }]);
  assert.equal(passing.overlap, false);
  assert.equal(passing.gap, -2);
  assert.equal(inkGapText(passing).level, 'touch');
  assert.match(inkGapText(passing).text, /pass each other at y=1, sharing no pixel/);
  assert.doesNotMatch(inkGapText(passing).text, /overlap/);
});

test('the worst of several junctions is a shared pixel first, then the smallest gap', () => {
  const clear = { gap: 2, y: 1, shared: true, overlap: false };
  const passing = { gap: -1, y: 3, shared: true, overlap: false };
  const shared = { gap: 0, y: 4, shared: true, overlap: true };
  assert.equal(worstInk([clear, null, passing]), passing);
  assert.equal(worstInk([passing, shared, clear]), shared);
  assert.equal(worstInk([null]), null);
});

test('the Manual words list the ones that hold the pair at a break first, each focused there, and those that hold it only joined after', () => {
  const listed = manualTexts(model, noTea);
  assert.ok(listed.length > 0 && listed.length <= noTea.manual.length);
  const firstJoined = listed.findIndex((found) => found.focus.joined);
  assert.ok(firstJoined > 0, 'the fixture holds both kinds');
  assert.ok(listed.slice(firstJoined).every((found) => found.focus.joined));
  for (const { id, focus } of listed) {
    const text = inventory.texts[id];
    assert.equal(inventory.glyphs[text.glyphs[focus.gap]].rune, rune('qsNo'));
    assert.equal(inventory.glyphs[text.glyphs[focus.gap + 1]].rune, rune('qsTea'));
    if (focus.joined) {
      assert.equal(text.gaps[focus.gap], -1);
      assert.ok(inventory.joined[focus.group].height);
      assert.ok(text.gaps.every((pairId, gap) => pairId === -1 || inventory.glyphs[text.glyphs[gap]].rune !== rune('qsNo') || inventory.glyphs[text.glyphs[gap + 1]].rune !== rune('qsTea')));
    } else {
      assert.ok(text.gaps[focus.gap] >= 0);
    }
  }
});

test('a text whose only meeting of the two runes is a join is focused on that join, and one where they never meet is not focused', () => {
  const text = { glyphs: [0, 1, 2], gaps: [-1, 3], joins: [5, null] };
  const tiny = indexInventory({
    ...inventory,
    glyphs: [
      { name: 'a', rune: 1, rows: ['#'], y: 0, adv: 2 },
      { name: 'b', rune: 2, rows: ['#'], y: 0, adv: 2 },
      { name: 'c', rune: 3, rows: ['#'], y: 0, adv: 2 },
    ],
  });
  assert.deepEqual(textFocus(tiny, text, 1, 2), { gap: 0, joined: true, group: 5 });
  assert.deepEqual(textFocus(tiny, text, 2, 3), { gap: 1, joined: false, group: null });
  assert.equal(textFocus(tiny, text, 1, 3), null);
});

test('a failed fetch of the values keeps the last ones and says why; a good one replaces them', () => {
  const kept = valuesAfterFetch(values, { ok: false, status: 503, body: { error: 'restarting' } });
  assert.equal(kept.values, values);
  assert.equal(kept.error, 'GET kern answered 503');
  assert.equal(liveValue(model, kept.values, flippedHalf), -1);
  assert.equal(valuesAfterFetch(values, { ok: false, status: 0, body: null, error: new Error('Failed to fetch') }).error, 'Failed to fetch');
  assert.match(valuesAfterFetch(values, { ok: true, status: 200, body: { error: 'x' } }).error, /no kern values/);
  const fresh = valuesAfterFetch(values, { ok: true, status: 200, body: payload });
  assert.equal(fresh.error, null);
  assert.notEqual(fresh.values, values);
  assert.equal(liveValue(model, fresh.values, flippedHalf), -1);
  assert.equal(valuesAfterFetch(null, { ok: false, status: 404 }).values.payload, null);
  const lines = stalenessLines(model, values, 'GET kern answered 503');
  assert.equal(lines[0].level, 'warn');
  assert.match(lines[0].text, /could not be refreshed \(GET kern answered 503\); these are the last ones/);
});

test('a scope names the record an edit sets, and a facing pair of two whole runes is its letters scope', () => {
  const letters = lettersScope(model, noTea);
  assert.deepEqual(letters, { scope: SCOPE_LETTERS, key: 'letters:qsNo|qsTea', rune: 'qsNo', followRune: 'qsTea', lead: 'qsNo', follow: 'qsTea' });
  const facing = facingScope(model, flippedHalf);
  assert.equal(facing.scope, SCOPE_FACING);
  assert.equal(facing.key, 'facing:qsNo[flipped]|qsTea[half exit=x-height]');
  assert.equal(facing.followRune, 'qsTea');
  const whole = inventory.pairs.findIndex((pair) => !inventory.sides[pair.lead].name.includes('[') && !inventory.sides[pair.follow].name.includes('['));
  assert.ok(whole >= 0);
  assert.equal(facingScope(model, whole).scope, SCOPE_LETTERS);
  assert.equal(scopeRecord(values, facing).path, 'kern[0]');
  assert.equal(scopeRecord(values, letters), null);
  assert.equal(blockOf(values, 'qsNo').file, 'glyph_data/runes/qsNo.yaml');
});

test('a change to the letters moves every facing pair of the two but one with its own record, and a facing pair’s own change moves it alone', () => {
  assert.equal(followsLetters(model, values, flippedHalf), false);
  assert.equal(followsLetters(model, values, loopFull), true);
  assert.equal(lettersValue(model, values, new Map(), noTea), 0);
  const letters = lettersScope(model, noTea);
  const lettersEdit = new Map([[letters.key, { scope: letters, by: -2, state: 'local' }]]);
  assert.equal(shownValue(model, values, lettersEdit, loopFull), -2);
  assert.equal(shownValue(model, values, lettersEdit, flippedHalf), -1);
  assert.equal(lettersValue(model, values, lettersEdit, noTea), -2);
  const facing = facingScope(model, flippedHalf);
  const both = new Map([...lettersEdit, [facing.key, { scope: facing, by: -3, state: 'sending' }]]);
  assert.equal(shownValue(model, values, both, flippedHalf), -3);
  assert.equal(shownValue(model, values, both, loopFull), -2);
  const dropped = new Map([...lettersEdit, [facing.key, { scope: facing, by: null, state: 'local' }]]);
  assert.equal(shownValue(model, values, dropped, flippedHalf), -2);
  assert.equal(shownValue(model, values, new Map(), flippedHalf), liveValue(model, values, flippedHalf));
});

test('a set carries the block it was made against, and a note only when one is given', () => {
  const facing = facingScope(model, flippedHalf);
  assert.deepEqual(deltaSet(values, facing, -2), {
    scope: 'facing',
    lead: 'qsNo[flipped]',
    follow: 'qsTea[half exit=x-height]',
    by: -2,
    base: payload.runes.qsNo.sha256,
  });
  assert.equal(deltaSet(values, lettersScope(model, noTea), -1, '').why, '');
});

test('a refusal shows the server’s message and the build’s first issues', () => {
  const reply = { message: 'the defect gate refuses the result', issues: [['E-CONTACT', 'a'], ['E-CONTACT', 'b'], ['E-CONTACT', 'c'], ['E-CONTACT', 'd']] };
  assert.equal(refusalText(reply, 422), 'the defect gate refuses the result\nE-CONTACT: a\nE-CONTACT: b\nE-CONTACT: c\nand 1 more');
  assert.match(refusalText(null, 500), /answered 500/);
});

test('the journal’s pending changes and the ones dropped since the view loaded are reported', () => {
  assert.deepEqual(journalLines(values, 1), []);
  const busy = indexValues({ ...payload, journal: { seq: 5, pending: 2, dropped: [{ seq: 5, reason: 'stale' }, { seq: 1, reason: 'old' }] } });
  const lines = journalLines(busy, 3);
  assert.equal(lines.length, 2);
  assert.match(lines[0].text, /2 changes wait for the cycle pass to end/);
  assert.match(lines[1].text, /dropped when it ended: stale/);
});

test('a dropped record carries no note, so a note saved just before a drop cannot turn the drop into a refused request', () => {
  const facing = facingScope(model, flippedHalf);
  assert.equal('why' in deltaSet(values, facing, null, 'a note'), false);
  assert.equal(deltaSet(values, facing, -1, 'a note').why, 'a note');
});

test('only a change the server wrote or queued goes on the undo history, with its seq', () => {
  let history = historyAfterReply([], 200, { status: 'unchanged' }, 'k');
  assert.deepEqual(history, []);
  history = historyAfterReply(history, 422, { status: 'refused' }, 'k');
  history = historyAfterReply(history, 409, { status: 'conflict', block: {} }, 'k');
  assert.deepEqual(history, []);
  history = historyAfterReply(history, 200, { status: 'applied', seq: 4 }, 'a');
  history = historyAfterReply(history, 202, { status: 'pending', seq: 5 }, 'b');
  assert.deepEqual(history, [
    { seq: 4, key: 'a', waiting: false },
    { seq: 5, key: 'b', waiting: true },
  ]);
});

test('a conflict that carries the block is sent once more, and only once', () => {
  assert.equal(resendAfter(409, { block: { sha256: 'x' } }, false), true);
  assert.equal(resendAfter(409, { block: { sha256: 'x' } }, true), false);
  assert.equal(resendAfter(409, { message: 'stale' }, false), false);
  assert.equal(resendAfter(422, { block: {} }, false), false);
});

test('a poll older than a write the view saw is ignored, but a restarted journal’s answers are taken', () => {
  assert.equal(staleAnswer({ id: 'a', seq: 9 }, { id: 'a', seq: 8 }), true);
  assert.equal(staleAnswer({ id: 'a', seq: 9 }, { id: 'a', seq: 9 }), false);
  assert.equal(staleAnswer({ id: 'a', seq: 9 }, { id: 'b', seq: 1 }), false);
  assert.equal(staleAnswer({ id: 'a', seq: 9 }, { id: null, seq: 0 }), false);
  assert.equal(staleAnswer(null, { id: 'a', seq: 1 }), false);
  assert.equal(BY_LIMIT, 64);
});

// A hand-made inventory for the relatives: ·A is a diagonal rising to the right and ·B its mirror image, which is also ·A upside down; ·S is a stem; ·C is ·A with one pixel of its second row from the top a column to the left; ·D is ·A under a Tall stem set far back from its right edge. Each rune has one leading and one following side, and the facing pairs are listed in `RELATIVE_PAIRS`' order.
const DIAGONAL = ['     #', '    # ', '   #  ', '  #   ', ' #    ', '#     '];
const RELATIVE_GLYPHS = {
  qsA: { rows: DIAGONAL, adv: 7 },
  qsB: { rows: DIAGONAL.map((row) => [...row].reverse().join('')), adv: 7 },
  qsS: { rows: ['#', '#', '#', '#', '#', '#'], adv: 2 },
  qsC: { rows: ['     #', '   #  ', '   #  ', '  #   ', ' #    ', '#     '], adv: 7 },
  qsD: { rows: ['#     ', '#     ', '#     ', ...DIAGONAL], adv: 7 },
};
const RELATIVE_PAIRS = [
  ['qsA', 'qsS'],
  ['qsS', 'qsB'],
  ['qsB', 'qsS'],
  ['qsS', 'qsA'],
  ['qsS', 'qsS'],
  ['qsC', 'qsS'],
  ['qsD', 'qsS'],
];

function relativesModel(glyphs = RELATIVE_GLYPHS, pairs = RELATIVE_PAIRS) {
  const names = Object.keys(glyphs);
  const count = names.length;
  const doc = {
    format: INVENTORY_FORMAT,
    ink_x: 0,
    configs: ['default'],
    runes: names.map((name) => ({ name, label: `·${name.slice(2)}`, letters: [], glyph: Boolean(glyphs[name].glyph) })),
    glyphs: names.map((name, index) => ({ name: `${name}.sole`, rune: index, y: 0, ...glyphs[name] })),
    sides: [
      ...names.map((name, index) => ({ facing: 'leading', name, rune: index, cells: [index] })),
      ...names.map((name, index) => ({ facing: 'following', name, rune: index, cells: [index] })),
    ],
    pairs: pairs.map(([lead, follow]) => ({
      lead: names.indexOf(lead),
      follow: count + names.indexOf(follow),
      member: [names.indexOf(lead), names.indexOf(follow)],
      reach: [WORD],
      configs: [0],
      members: 1,
      witness: null,
      at: null,
    })),
    joined: [],
    texts: [],
    rune_pairs: pairs.map(([lead, follow], id) => ({ lead: names.indexOf(lead), follow: names.indexOf(follow), pairs: [id], rep: id, joined: [], manual: [] })),
  };
  return indexInventory(doc);
}

const relModel = relativesModel();
const [AS, SB, BS, SA, SS, CS, DS] = RELATIVE_PAIRS.keys();
const valuesWith = (by = {}, apart = []) => ({ values: { apart: new Set(apart.map((id) => relModel.pairKeys[id])) }, valueOf: (id) => by[id] ?? 0 });

test('a junction is every gap between the two sides’ ink on one row or on neighboring rows, with the side bearings summed', () => {
  const gaps = junctionOf(relModel, AS);
  // ·A's blank right of its ink is 1 on its top row and 6 on its bottom row, and ·S's ink starts at its pen position on every row.
  assert.deepEqual([...gaps.values()].sort((one, other) => one - other).slice(0, 2), [1, 1]);
  assert.equal(Math.min(...gaps.values()), 1);
  assert.equal(Math.max(...gaps.values()), 6);
  assert.equal(gaps.size, 16);
  assert.equal(junctionOf(relModel, SS).size, 16);
});

test('a facing pair’s relatives are the pairs with its junction as it is, mirrored, upside down or turned half round', () => {
  assert.deepEqual(relativesOf(relModel, AS), [
    { id: SB, relation: 'mirror', exact: true },
    { id: BS, relation: 'flip', exact: true },
    { id: SA, relation: 'turn', exact: true },
    { id: DS, relation: 'same', exact: false },
  ]);
  assert.deepEqual(
    relativesOf(relModel, SB).map((relative) => [relative.id, relative.relation]),
    [
      [AS, 'mirror'],
      [BS, 'turn'],
      [SA, 'flip'],
      [DS, 'mirror'],
    ],
  );
  assert.deepEqual(relativesOf(relModel, SS), []);
  assert.deepEqual([...classMembers(relModel, AS)], [AS, SB, BS, SA, DS]);
  assert.deepEqual([...classMembers(relModel, SS)], [SS]);
  assert.equal(relativesIndex(relModel), relativesIndex(relModel));
});

test('a pair of two letters and a pair with a punctuation mark are no relatives, near or otherwise', () => {
  const glyphs = { ...RELATIVE_GLYPHS, period: { ...RELATIVE_GLYPHS.qsS, glyph: true } };
  const pairs = [
    ['qsA', 'qsS'],
    ['qsS', 'qsB'],
    ['qsA', 'period'],
    ['period', 'qsB'],
    ['qsC', 'period'],
  ];
  const model = relativesModel(glyphs, pairs);
  const [AS, SB, AP, PB, CP] = pairs.keys();
  assert.deepEqual(relativesOf(model, AS), [{ id: SB, relation: 'mirror', exact: true }]);
  assert.deepEqual(relativesOf(model, AP), [{ id: PB, relation: 'mirror', exact: true }]);
  assert.deepEqual(nearRelativesOf(model, AS), []);
  assert.deepEqual(
    nearRelativesOf(model, CP).map((relative) => relative.id),
    [AP, PB],
  );
});

test('ink set well back from the junction makes a relative that is not pixel for pixel one, and the view says which', () => {
  assert.equal(relationText({ relation: 'mirror', exact: true }), 'its mirror image, pixel for pixel');
  assert.equal(relationText({ relation: 'same', exact: false }), 'the same two edges, as far as 3 px past the closest ink');
  assert.equal(relationText({ relation: 'flip', distance: 2 }), 'nearly the same junction upside down: 2 px of difference in all');
});

// A bowl before a stem under a loop: ·U’s bowl sticks out furthest a row or two below the x-height, and ·K is ·U under a Tall stem 3 px behind the bowl’s front; ·Y’s loop leans 1 px out from its stem toward that stem, and ·F’s top row 2 px out.
const BOWL_BELOW_X = ['    ### ', '   ##  #', '  # #  #', ' #   ## ', '#       ', '#       '];
const SET_BACK_GLYPHS = {
  qsU: { rows: BOWL_BELOW_X, adv: 9 },
  qsK: { rows: ['    #   ', '    #   ', '    #   ', ...BOWL_BELOW_X], adv: 9 },
  qsY: { rows: ['  # ', ' # #', '### ', ...Array(6).fill(' #  ')], adv: 5 },
  qsF: { rows: ['###', ...Array(8).fill('  #')], adv: 4 },
};
const SET_BACK_PAIRS = [
  ['qsU', 'qsY'],
  ['qsK', 'qsY'],
  ['qsU', 'qsF'],
  ['qsK', 'qsF'],
];

test('ink set back behind the rest of its side counts only where it comes within a pixel of the closest gap', () => {
  const model = relativesModel(SET_BACK_GLYPHS, SET_BACK_PAIRS);
  const [UY, KY, UF, KF] = SET_BACK_PAIRS.keys();
  // ·K’s stem is 4 px from ·Y’s loop, 2 px looser than the bowl is from ·Y’s stem, so ·K before ·Y is ·U before ·Y.
  assert.equal(Math.min(...junctionOf(model, KY).values()), 2);
  assert.deepEqual(relativesOf(model, UY), [{ id: KY, relation: 'same', exact: false }]);
  // ·K’s stem is 4 px from ·F’s top row, 1 px looser than the bowl is from ·F’s stem, so ·K before ·F is not ·U before ·F.
  assert.equal(Math.min(...junctionOf(model, KF).values()), 3);
  assert.deepEqual(relativesOf(model, UF), []);
  assert.deepEqual(relativesOf(model, KF), []);
});

// Shapes that meet only at a corner: ·O has a rounded shoulder, ·T is ·O under a Tall stem set back, ·V has a steeper shoulder, ·P sits above all three, ·Q is ·P with one more pixel below, and ·M is ·O’s mirror image.
const BOWL = ['###  ', '#  # ', '#   #', '#   #', '#   #', '#   #'];
const CAP = [' ## ', '#  #', '#  #'];
const CORNER_GLYPHS = {
  qsO: { rows: BOWL, adv: 6 },
  qsT: { rows: ['#    ', '#    ', '#    ', ...BOWL], adv: 6 },
  qsV: { rows: ['###  ', '# #  ', '#  # ', '#  # ', '#  # ', '#  # '], adv: 6 },
  qsP: { rows: CAP, adv: 5, y: 6 },
  qsQ: { rows: [...CAP, '   #'], adv: 5, y: 5 },
  qsM: { rows: BOWL.map((row) => [...row].reverse().join('')), adv: 6 },
};
const CORNER_PAIRS = [
  ['qsO', 'qsP'],
  ['qsO', 'qsQ'],
  ['qsT', 'qsP'],
  ['qsV', 'qsP'],
  ['qsP', 'qsM'],
];

test('two shapes that meet only at a corner are relatives by their edges going away from it, not by the one pixel where they meet', () => {
  const model = relativesModel(CORNER_GLYPHS, CORNER_PAIRS);
  const [OP, OQ, TP, VP, PM] = CORNER_PAIRS.keys();
  assert.deepEqual(junctionOf(model, VP), junctionOf(model, OP));
  assert.deepEqual(relativesOf(model, OP), [
    { id: OQ, relation: 'same', exact: false, corner: true },
    { id: TP, relation: 'same', exact: false, corner: true },
    { id: PM, relation: 'mirror', exact: true, corner: true },
  ]);
  assert.deepEqual(relativesOf(model, VP), []);
  assert.deepEqual(nearRelativesOf(model, OP), []);
  assert.equal(relationText(relativesOf(model, OP)[1]), 'the same two edges, as far as 5 rows from the corner');
});

test('a near relative’s junction differs by a few pixels in all, and a pair further off is none', () => {
  assert.deepEqual(nearRelativesOf(relModel, AS), [{ id: CS, relation: 'same', distance: 3 }]);
  assert.deepEqual(
    nearRelativesOf(relModel, CS).map((relative) => relative.id),
    [AS, SB, BS, SA, DS],
  );
  assert.deepEqual(nearRelativesOf(relModel, SS), []);
});

test('relatives that take more than one value are kerned inconsistently, until the odd one is marked apart', () => {
  const even = valuesWith();
  assert.deepEqual(splitStanding(relModel, even.values, even.valueOf), { pairs: new Set(), classes: 0 });
  const odd = valuesWith({ [AS]: -1 });
  const standing = splitStanding(relModel, odd.values, odd.valueOf);
  assert.equal(standing.classes, 1);
  assert.deepEqual([...standing.pairs], [AS, SB, BS, SA, DS]);
  const marked = valuesWith({ [AS]: -1 }, [AS]);
  assert.equal(isApart(relModel, marked.values, AS), true);
  assert.equal(isApart(relModel, marked.values, SB), false);
  assert.equal(splitStanding(relModel, marked.values, marked.valueOf).classes, 0);
  // A near relative is in no count.
  const near = valuesWith({ [CS]: -2 });
  assert.equal(splitStanding(relModel, near.values, near.valueOf).classes, 0);
});

test('the value to take is the one most relatives have, and the relatives to give a value to are those that differ', () => {
  const odd = valuesWith({ [AS]: -1 });
  assert.deepEqual(relativesValue(relModel, odd.values, odd.valueOf, AS), { value: 0, tied: [0] });
  assert.deepEqual(relativesToGive(relModel, odd.values, odd.valueOf, AS, -1), [SB, BS, SA, DS]);
  const tied = valuesWith({ [SB]: -1, [BS]: -1 });
  assert.deepEqual(relativesValue(relModel, tied.values, tied.valueOf, AS), { value: null, tied: [-1, 0] });
  assert.deepEqual(relativesValue(relModel, tied.values, tied.valueOf, SS), { value: null, tied: [] });
  const apart = valuesWith({ [SB]: -1, [BS]: -1 }, [SB]);
  assert.deepEqual(relativesValue(relModel, apart.values, apart.valueOf, AS), { value: 0, tied: [0] });
  assert.deepEqual(relativesToGive(relModel, apart.values, apart.valueOf, AS, 0), [BS]);
});

test('the tour of inconsistent pairs moves in reading order, wraps round, and leaves the selected pair’s own class behind', () => {
  const split = new Set([AS, SB, SS]);
  const at = (id) => selectionOfPair(relModel, id);
  assert.deepEqual(at(SB), { cursor: { row: 2, col: 1 }, facing: 0 });
  assert.deepEqual(nextSplit(relModel, split, at(AS).cursor, 0, 1), at(SB));
  assert.deepEqual(nextSplit(relModel, split, at(AS).cursor, 0, -1), at(SS));
  assert.deepEqual(nextSplit(relModel, split, at(AS).cursor, 0, 1, classMembers(relModel, AS)), at(SS));
  assert.deepEqual(nextSplit(relModel, split, at(SS).cursor, 0, 1), at(AS));
  assert.equal(nextSplit(relModel, new Set([AS]), at(AS).cursor, 0, 1), null);
  assert.equal(nextSplit(relModel, new Set(), at(AS).cursor, 0, 1), null);
});

test('marking a pair apart moves on to the next class still kerned inconsistently, reading the mark as made', () => {
  const odd = valuesWith({ [AS]: -1 });
  const from = selectionOfPair(relModel, AS);
  assert.equal(nextAfterApart(relModel, odd.values, odd.valueOf, from.cursor, from.facing, [relModel.pairKeys[AS]]), null);
});

test('the server’s apart marks are read by facing pair key, and a side is named by its letter', () => {
  assert.deepEqual([...values.apart], []);
  const marked = indexValues({ ...payload, apart: { pairs: ['qsNo[loop]|qsTea[full]'], stale: [], error: null } });
  assert.equal(isApart(model, marked, loopFull), true);
  assert.equal(isApart(model, marked, flippedHalf), false);
  assert.deepEqual([...indexValues(null).apart], []);
  assert.equal(pairLabel(model, flippedHalf), '·No[flipped] | ·Tea[half exit=x-height]');
  assert.equal(pairLabel(relModel, AS), '·A | ·S');
});

test('the first shapes to compare before one second shape are those with a like edge, most alike first, and the rest of the column after', () => {
  // ·C is ·A but for a pixel on one row; the stem, the Tall ·D and the mirrored ·B are further off than a pixel a row.
  assert.deepEqual(comparablesOf(relModel, AS, 'lead'), {
    budget: 6,
    like: [{ id: CS, distance: 1, offset: 0 }],
    rest: [
      { id: SS, distance: 9, offset: -3 },
      { id: DS, distance: 12, offset: 0 },
      { id: BS, distance: 18, offset: -1 },
    ],
  });
  // After ·S, ·A's diagonal and ·B's are as far from a stem as each other, and a pair is never its own comparable.
  const after = comparablesOf(relModel, SB, 'follow');
  assert.deepEqual(after.like, []);
  assert.deepEqual(
    after.rest.map((one) => one.id),
    [SS, SA],
  );
});

test('two edges are alike once the distance each is set from the junction is taken out, and a row only one inks counts against them', () => {
  const edge = (blanks) => new Map(blanks.map((blank, y) => [y, blank]));
  assert.deepEqual(edgeLikeness(edge([1, 2, 3]), edge([3, 4, 5])), { distance: 0, offset: 2 });
  assert.deepEqual(edgeLikeness(edge([1, 2, 3]), edge([1, 2, 5])), { distance: 2, offset: 0 });
  assert.deepEqual(edgeLikeness(edge([1, 2, 3]), edge([1, 2])), { distance: 4, offset: 0 });
  assert.equal(edgeLikeness(edge([1]), new Map([[7, 1]])), null);
  assert.equal(likenessText({ distance: 0, offset: 0 }), 'the same edge');
  assert.equal(likenessText({ distance: 3, offset: 2 }), '3 px from the same edge in all, set 2 px further from the junction');
  assert.equal(likenessText({ distance: 3, offset: -1 }), '3 px from the same edge in all, set 1 px nearer to the junction');
  assert.equal(likenessText({ distance: Infinity, offset: 0 }), 'inks none of the same rows');
});

test('a pair’s clearance is its closest gap moved by its value, and the value for a clearance undoes that', () => {
  assert.equal(clearanceOf(relModel, AS, 0), 1);
  assert.equal(clearanceOf(relModel, AS, -1), 0);
  assert.equal(valueForClearance(relModel, CS, 0), -1);
  assert.equal(valueForClearance(relModel, SS, 2), 1);
  assert.equal(valueForClearance(relModel, SS, null), null);
});

test('the comparison key steps through the relatives, the like first shapes and the like second shapes, and round again', () => {
  assert.equal(nextComparison('junction'), 'lead');
  assert.equal(nextComparison('lead'), 'follow');
  assert.equal(nextComparison('follow'), 'junction');
});

test('a pair of letters’ facing pairs are listed by second shape, so the pairs that share one stand together', () => {
  const order = facingOrder(model, noTea);
  assert.deepEqual([...order].sort((one, other) => one - other), [...noTea.pairs.keys()]);
  const follows = order.map((index) => model.doc.pairs[noTea.pairs[index]].follow);
  assert.deepEqual(follows, [...follows].sort((one, other) => one - other));
  const leadsWithin = order.filter((index) => model.doc.pairs[noTea.pairs[index]].follow === follows[0]).map((index) => model.doc.pairs[noTea.pairs[index]].lead);
  assert.deepEqual(leadsWithin, [...leadsWithin].sort((one, other) => one - other));
  assert.deepEqual(facingOrder(model, null), []);
  // A made-up entry whose pairs alternate between two second shapes comes out with each shape's pairs together.
  const made = { doc: { pairs: [{ lead: 0, follow: 5 }, { lead: 0, follow: 6 }, { lead: 1, follow: 5 }, { lead: 1, follow: 6 }] } };
  assert.deepEqual(facingOrder(made, { pairs: [0, 1, 2, 3] }), [0, 2, 1, 3]);
});

test('moving to another pair of letters keeps the selected facing pair’s kind of shape on each side, or takes the first facing pair', () => {
  const side = (stance, state = null, bitmap = null) => ({ stance, state, bitmap });
  // Sides: 0 a whole mark; 1 and 2 full and half ·Way; 3 a whole ·Bay; 4, 5 and 6 half ·Tea joining at the x-height, its padded drawing, and full ·Tea; 7 and 8 flipped and plain ·No.
  const sides = [side(null), side('full'), side('half'), side(null), side('half', 'x-height'), side('half', 'x-height', 'padded-left-1'), side('full'), side('flipped'), side('plain')];
  const pairs = [
    { lead: 0, follow: 1 },
    { lead: 0, follow: 2 },
    { lead: 0, follow: 3 },
    { lead: 0, follow: 6 },
    { lead: 0, follow: 5 },
    { lead: 0, follow: 4 },
    { lead: 8, follow: 1 },
    { lead: 7, follow: 1 },
    { lead: 7, follow: 2 },
    { lead: 8, follow: 2 },
    { lead: 7, follow: 0 },
  ];
  const made = { doc: { sides, pairs } };
  const markWay = { pairs: [0, 1] };
  const markBay = { pairs: [2] };
  const markTea = { pairs: [3, 4, 5] };
  const noWay = { pairs: [6, 7, 8, 9] };
  // From half ·Way, the half shape is kept: the plain half ·Tea comes first in the panel's order, before its padded drawing.
  assert.equal(carriedFacing(made, markTea, 1), 2);
  assert.equal(carriedFacing(made, noWay, 1), 2);
  // A padded half ·Tea keeps its bitmap where it can.
  assert.equal(carriedFacing(made, markTea, 4), 1);
  // The leading side counts as well: from flipped ·No before a mark, flipped ·No before full ·Way, listed after the plain ·No it shares a second shape with.
  assert.equal(carriedFacing(made, noWay, 10), 1);
  // Nothing to keep, or no selection, gives the first facing pair.
  assert.equal(carriedFacing(made, markBay, 1), 0);
  assert.equal(carriedFacing(made, markWay, 2), 0);
  assert.equal(carriedFacing(made, markWay, null), 0);
  assert.equal(carriedFacing(made, null, 1), 0);
});

test('up and down step through that order, and past either end give way to another pair of letters', () => {
  const order = [0, 2, 1, 3];
  assert.equal(stepInOrder(order, 0, 1), 2);
  assert.equal(stepInOrder(order, 2, 1), 1);
  assert.equal(stepInOrder(order, 1, -1), 2);
  assert.equal(stepInOrder(order, 3, 1), null);
  assert.equal(stepInOrder(order, 0, -1), null);
  assert.equal(stepInOrder([], 0, 1), null);
});

test('a tile names a relative’s relation in a word or two', () => {
  assert.equal(relationWord({ relation: 'mirror', exact: true }), 'mirror');
  assert.equal(relationWord({ relation: 'flip', exact: false }), '≈ upside down');
  assert.equal(relationWord({ relation: 'turn', distance: 2 }), 'near half turn, 2 px');
});

test('the counts list the built font’s lag, the unwritten changes and the split groups only when there are any', () => {
  const settled = { runePairs: 7, facingPairs: 1234, kerned: 5, unbuilt: 0, unsent: 0, split: 0 };
  assert.deepEqual(
    countRows(settled).map((row) => [row.label, row.value, Boolean(row.sub)]),
    [
      ['pairs of letters', '7', false],
      ['facing pairs', '1,234', false],
      ['kerned', '5', true],
    ],
  );
  assert.deepEqual(
    countRows({ ...settled, unbuilt: 2, unsent: 1, split: 3 })
      .slice(3)
      .map((row) => [row.label, row.value]),
    [
      ['not in the built font yet', '2'],
      ['changes being written', '1'],
      ['shape-pair groups kerned differently', '3'],
    ],
  );
});

test('a pair names the configurations that reach it, and says so when none does', () => {
  const model = { doc: { configs: ['default', 'ss03+ss05'] } };
  assert.equal(configNames(model, [0, 1]), 'default, ss03+ss05');
  assert.equal(configNames(model, []), 'only under some combination of stylistic sets');
});
