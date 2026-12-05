//! The settle memo's two row-by-row passes: the compare, a full replay's refill probed against the standing parts of its configuration's settle memo, for `conform.compare_replay`, which lays out the segment of what differs from the flags this returns; and the index build ([`build_index`]), the probe index every part carries, for `conform._memo_index`.
//!
//! The settle memo is the Python walk's (`conform._MemoStore`): a base and its segments, each part six id columns, a value column and an open-addressed probe index, and each segment a blocked Bloom filter besides (`engine/pipeline/row_delta.py`). Its headers and its label and outcome tables are pickles, which only Python reads, so the caller reads them, moves the refill's ids into the standing memo's id space as two maps, and hands this module the sections a probe reads and nothing else. This module is the probe `conform._MemoStore._locate` makes, with the same hash, the same filter test and the same chain, so a refill row finds here the standing row a walk's probe would serve.
//!
//! **The plan** ([`parse_plan`]) is tab-separated lines: `# ams-memo-compare/1`; `refill`, with the refill's row count, its key and value column widths in bytes and the rows a block of its stream holds; `labels` and `outcomes`, each the standing id of every refill id in id order, or `-1` for one the standing tables lack; then one `part` line a standing part, base first, with the path its sections are read from, its row count, its two widths, its index's slot count, how many labels the tables list through it, and its filter's block count.
//!
//! **A part's stream** ([`Part::read`]) is its sections in file order with no padding between them, each little-endian: the six key columns, the value column, the index (four bytes a slot, row + 1 or 0 for empty), the filter (64 bytes a block; the base has none), and then a byte a row that is nonzero where the row is dead to this compare. **The refill's stream** is its rows a block at a time, each block column-major: the six key columns' ids for the block's rows, then the value column's.
//!
//! [`compare`] answers with two flag arrays, a byte a row: `taken`, over the refill's rows, flags the rows the segment holds, and `named`, over every standing part's rows in part order, flags the standing rows the segment's dead bitmaps name. A standing memo whose index does not read, a chain longer than its part's rows or a slot naming a row past its columns, answers [`Unreadable`] instead, as does a refill id past its map; the caller then writes the refill whole.
//!
//! The process holds every part's sections in its heap, since the crate maps no file, beside three flags a standing row and one a refill row, and one block of the refill's stream; the refill's rows pass through a block at a time.
//!
//! **The index build** takes a part's six key columns whole ([`read_columns`]) and gives the index a reader probes ([`Part::chain`]): the smallest power-of-two slot count at least twice the rows ([`index_slots`]), each slot row + 1 or 0 for empty, each row placed at the first empty slot from its hash's top bits. A row whose key an earlier row holds takes no slot: it is reported with that first row ([`Indexed::merged`]), the caller gives the first row its value and drops it, and the index names the rows as they number once every such row is dropped. The process holds the six columns and the index, and, where rows repeat a key, those rows and the number each row takes once they are dropped.

use std::fmt;
use std::io::Read;

/// The plan's first line after `# `.
pub const PLAN_FORMAT: &str = "ams-memo-compare/1";

/// The odd constant each key column's id is multiplied by before the six are summed, `conform._MEMO_MIX`.
const MIX: [u64; KEY_COLUMNS] = [
    0x9E37_79B9_7F4A_7C15,
    0xBF58_476D_1CE4_E5B9,
    0x94D0_49BB_1331_11EB,
    0xD6E8_FEB8_6659_FD93,
    0xA076_1D64_78BD_642F,
    0xE703_7ED1_A0B4_28DB,
];

/// A window's key columns: the input, the left and the four rights.
pub const KEY_COLUMNS: usize = 6;

/// The bytes of one Bloom filter block, `row_delta.BLOOM_BLOCK_BITS` bits.
const BLOOM_BLOCK_BYTES: usize = 64;

/// The bits a key sets in its block, `row_delta.BLOOM_PROBES`.
const BLOOM_PROBES: u32 = 7;

/// The width of the hash field that places each of those bits, `row_delta._BLOOM_FIELD`.
const BLOOM_FIELD: u32 = 9;

/// The odd constant a hash is multiplied by before its fields are read, `row_delta._BLOOM_REMIX`.
const BLOOM_REMIX: u64 = 0xC2B2_AE3D_27D4_EB4F;

/// The bytes of one index slot.
const SLOT_BYTES: usize = 4;

/// The width of an id column: two bytes while the table it indexes fits in sixteen bits, otherwise four (`conform._memo_typecode`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Width {
    Narrow,
    Wide,
}

impl Width {
    pub fn parse(text: &str) -> Option<Width> {
        match text {
            "2" => Some(Width::Narrow),
            "4" => Some(Width::Wide),
            _ => None,
        }
    }

    pub fn bytes(self) -> usize {
        match self {
            Width::Narrow => 2,
            Width::Wide => 4,
        }
    }
}

/// The id at place `at` of `bytes`, a run of little-endian ids of `width`, or `None` past its end.
fn id_at(bytes: &[u8], width: Width, at: usize) -> Option<u32> {
    match width {
        Width::Narrow => {
            let start = at.checked_mul(2)?;
            let pair = bytes.get(start..start.checked_add(2)?)?;
            Some(u32::from(u16::from_le_bytes([pair[0], pair[1]])))
        }
        Width::Wide => {
            let start = at.checked_mul(4)?;
            let word = bytes.get(start..start.checked_add(4)?)?;
            Some(u32::from_le_bytes([word[0], word[1], word[2], word[3]]))
        }
    }
}

/// One standing part as a plan line names it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PartPlan {
    pub path: String,
    pub rows: usize,
    pub width: Width,
    pub value_width: Width,
    pub slots: usize,
    pub labels: usize,
    pub blocks: usize,
}

/// A compare as its plan states it (the module docs).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Plan {
    pub rows: usize,
    pub width: Width,
    pub value_width: Width,
    pub block_rows: usize,
    pub labels: Vec<Option<u32>>,
    pub outcomes: Vec<Option<u32>>,
    pub parts: Vec<PartPlan>,
}

fn count(text: &str) -> Option<usize> {
    if text.is_empty() || !text.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    text.parse().ok()
}

/// One map line's ids after its tag: a standing id each, or `-1` for none.
fn id_map<'a>(fields: impl Iterator<Item = &'a str>) -> Option<Vec<Option<u32>>> {
    fields
        .map(|field| {
            if field == "-1" {
                return Some(None);
            }
            u32::try_from(count(field)?).ok().map(Some)
        })
        .collect()
}

/// Parses a plan, or says what line it does not read at.
pub fn parse_plan(text: &str) -> Result<Plan, String> {
    let mut lines = text.lines();
    let expected = format!("# {PLAN_FORMAT}");
    if lines.next() != Some(expected.as_str()) {
        return Err(format!("not a {PLAN_FORMAT} plan"));
    }
    let malformed = |line: &str| format!("a malformed plan line: {line:?}");
    let refill = lines.next().unwrap_or_default();
    let fields: Vec<&str> = refill.split('\t').collect();
    let ["refill", rows, width, value_width, block_rows] = fields.as_slice() else {
        return Err(malformed(refill));
    };
    let (Some(rows), Some(width), Some(value_width), Some(block_rows)) = (
        count(rows),
        Width::parse(width),
        Width::parse(value_width),
        count(block_rows).filter(|rows| *rows > 0),
    ) else {
        return Err(malformed(refill));
    };
    let mut map = |tag: &str| {
        let line = lines.next().unwrap_or_default();
        let mut fields = line.split('\t');
        if fields.next() != Some(tag) {
            return Err(malformed(line));
        }
        id_map(fields).ok_or_else(|| malformed(line))
    };
    let labels = map("labels")?;
    let outcomes = map("outcomes")?;
    let mut parts = Vec::new();
    for line in lines {
        let fields: Vec<&str> = line.split('\t').collect();
        let [
            "part",
            path,
            rows,
            width,
            value_width,
            slots,
            labels,
            blocks,
        ] = fields.as_slice()
        else {
            return Err(malformed(line));
        };
        let (Some(rows), Some(width), Some(value_width), Some(slots), Some(labels), Some(blocks)) = (
            count(rows),
            Width::parse(width),
            Width::parse(value_width),
            count(slots),
            count(labels),
            count(blocks),
        ) else {
            return Err(malformed(line));
        };
        if path.is_empty() {
            return Err(malformed(line));
        }
        parts.push(PartPlan {
            path: (*path).to_owned(),
            rows,
            width,
            value_width,
            slots,
            labels,
            blocks,
        });
    }
    Ok(Plan {
        rows,
        width,
        value_width,
        block_rows,
        labels,
        outcomes,
        parts,
    })
}

/// Why a compare gives no flags: the standing memo's index does not read, or the refill names an id its map does not hold. The caller writes the refill whole.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unreadable {
    /// A probe chain longer than its part's rows, which only a corrupt index holds: a valid index is at least half empty.
    ChainPastRows,
    /// An index slot naming a row past its part's columns.
    RowPastColumns,
    /// A refill id past the map that moves it into the standing memo's id space.
    IdPastMap,
}

impl fmt::Display for Unreadable {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Unreadable::ChainPastRows => "a probe chain past its rows",
            Unreadable::RowPastColumns => "an index slot naming a row past its columns",
            Unreadable::IdPastMap => "a refill id past its map",
        })
    }
}

/// A key's 64-bit hash, as every writer of the memo hashes it: each id times its column's constant in [`MIX`], summed modulo 2^64.
pub fn key_hash(key: &[u32; KEY_COLUMNS]) -> u64 {
    key.iter().zip(MIX).fold(0u64, |total, (id, mix)| {
        total.wrapping_add(u64::from(*id).wrapping_mul(mix))
    })
}

/// The bits a hash sets within its filter block, as the block's eight little-endian words (`row_delta.bloom_mask`).
fn bloom_mask(hashed: u64) -> [u64; BLOOM_BLOCK_BYTES / 8] {
    let mixed = hashed.wrapping_mul(BLOOM_REMIX);
    let mut mask = [0u64; BLOOM_BLOCK_BYTES / 8];
    for probe in 0..BLOOM_PROBES {
        let bit = (mixed >> (BLOOM_FIELD * probe)) & (BLOOM_BLOCK_BYTES as u64 * 8 - 1);
        mask[(bit / 64) as usize] |= 1 << (bit % 64);
    }
    mask
}

/// One standing part's sections, held in heap as the bytes its stream carried, with what a probe derives from its plan line.
pub struct Part {
    rows: usize,
    width: Width,
    value_width: Width,
    labels: usize,
    blocks: usize,
    columns: [Vec<u8>; KEY_COLUMNS],
    values: Vec<u8>,
    index: Vec<u8>,
    filter: Vec<u8>,
    dead: Vec<u8>,
    shift: u32,
    mask: usize,
    live: usize,
}

fn section<R: Read>(source: &mut R, bytes: usize, what: &str) -> Result<Vec<u8>, String> {
    let mut held = vec![0u8; bytes];
    source
        .read_exact(&mut held)
        .map_err(|error| format!("ends inside its {what}: {error}"))?;
    Ok(held)
}

impl Part {
    /// Reads one part's sections from its stream (the module docs), checking its plan line as `conform._memo_part_layout` checks a header: a part with rows has a power-of-two slot count at least twice them, and one with none has no slot. `segment` says the part follows the base, which alone has no filter. A stream shorter or longer than the plan line lays out is an error.
    pub fn read<R: Read>(plan: &PartPlan, segment: bool, mut source: R) -> Result<Part, String> {
        let rows = plan.rows;
        let sized = if rows == 0 {
            plan.slots == 0
        } else {
            plan.slots.is_power_of_two()
                && rows.checked_mul(2).is_some_and(|least| plan.slots >= least)
                && u32::try_from(rows).is_ok()
        };
        if !sized {
            return Err(format!("an index of {} slots over {rows} rows", plan.slots));
        }
        if !segment && plan.blocks != 0 {
            return Err("a base with a filter".to_owned());
        }
        if u32::try_from(plan.blocks).is_err() {
            return Err(format!("a filter of {} blocks", plan.blocks));
        }
        let overflow = || "sections past what this machine addresses".to_owned();
        let key_bytes = rows.checked_mul(plan.width.bytes()).ok_or_else(overflow)?;
        let value_bytes = rows
            .checked_mul(plan.value_width.bytes())
            .ok_or_else(overflow)?;
        let index_bytes = plan.slots.checked_mul(SLOT_BYTES).ok_or_else(overflow)?;
        let filter_bytes = plan
            .blocks
            .checked_mul(BLOOM_BLOCK_BYTES)
            .ok_or_else(overflow)?;
        let mut columns: [Vec<u8>; KEY_COLUMNS] = Default::default();
        for column in &mut columns {
            *column = section(&mut source, key_bytes, "key columns")?;
        }
        let values = section(&mut source, value_bytes, "value column")?;
        let index = section(&mut source, index_bytes, "index")?;
        let filter = section(&mut source, filter_bytes, "filter")?;
        let dead = section(&mut source, rows, "dead flags")?;
        let mut past = [0u8; 1];
        if source
            .read(&mut past)
            .map_err(|error| format!("does not read to its end: {error}"))?
            != 0
        {
            return Err("holds more bytes than its plan line lays out".to_owned());
        }
        let live = dead.iter().filter(|flag| **flag == 0).count();
        Ok(Part {
            rows,
            width: plan.width,
            value_width: plan.value_width,
            labels: plan.labels,
            blocks: plan.blocks,
            columns,
            values,
            index,
            filter,
            dead,
            shift: u64::BITS - plan.slots.trailing_zeros(),
            mask: plan.slots.wrapping_sub(1),
            live,
        })
    }

    /// Whether this part's filter may hold the key hashed to `hashed`, whose [`bloom_mask`] is `mask` (`row_delta.bloom_contains`). A filter of no block holds nothing.
    fn may_hold(&self, hashed: u64, mask: &[u64; BLOOM_BLOCK_BYTES / 8]) -> bool {
        if self.blocks == 0 {
            return false;
        }
        let block = (((hashed >> 32) * self.blocks as u64) >> 32) as usize;
        let Some(bytes) = self
            .filter
            .get(block * BLOOM_BLOCK_BYTES..(block + 1) * BLOOM_BLOCK_BYTES)
        else {
            return false;
        };
        bytes
            .as_chunks::<8>()
            .0
            .iter()
            .zip(mask)
            .all(|(word, wanted)| u64::from_le_bytes(*word) & wanted == *wanted)
    }

    /// The row of this part whose ids are `key`, whose hash is `hashed`, or `None` (`conform._MemoStore._chain`): linear probing from the hash's top bits, at most one read past the part's rows.
    fn chain(&self, key: &[u32; KEY_COLUMNS], hashed: u64) -> Result<Option<usize>, Unreadable> {
        let mut slot = (hashed >> self.shift) as usize;
        for _ in 0..=self.rows {
            let entry = id_at(&self.index, Width::Wide, slot).unwrap_or(0);
            if entry == 0 {
                return Ok(None);
            }
            let row = entry as usize - 1;
            if row >= self.rows {
                return Err(Unreadable::RowPastColumns);
            }
            if self
                .columns
                .iter()
                .zip(key)
                .all(|(column, id)| id_at(column, self.width, row) == Some(*id))
            {
                return Ok(Some(row));
            }
            slot = (slot + 1) & self.mask;
        }
        Err(Unreadable::ChainPastRows)
    }
}

/// Every standing part of one memo, base first, with the place of each part's first row among all their rows.
pub struct Standing {
    parts: Vec<Part>,
    offsets: Vec<usize>,
    rows: usize,
}

impl Standing {
    pub fn new(parts: Vec<Part>) -> Standing {
        let mut offsets = Vec::with_capacity(parts.len());
        let mut rows = 0;
        for part in &parts {
            offsets.push(rows);
            rows += part.rows;
        }
        Standing {
            parts,
            offsets,
            rows,
        }
    }

    /// Every part's rows together.
    pub fn rows(&self) -> usize {
        self.rows
    }

    /// The part and the row within it of the newest row whose ids are `key` and that its part's dead flags do not flag, or `None` (`conform._MemoStore._locate`): each segment newest first through its filter and then its index, then the base. A part with no live row, or one whose labels end at or before the key's highest id, cannot hold the key and is not probed.
    fn locate(&self, key: &[u32; KEY_COLUMNS]) -> Result<Option<(usize, usize)>, Unreadable> {
        let hashed = key_hash(key);
        let top = key.iter().copied().max().unwrap_or(0) as usize;
        let mut mask = None;
        for (number, part) in self.parts.iter().enumerate().rev() {
            if part.live == 0 || top >= part.labels {
                continue;
            }
            if number > 0 && !part.may_hold(hashed, mask.get_or_insert_with(|| bloom_mask(hashed)))
            {
                continue;
            }
            if let Some(row) = part.chain(key, hashed)?
                && part.dead[row] == 0
            {
                return Ok(Some((number, row)));
            }
        }
        Ok(None)
    }
}

/// What a compare found: a byte a refill row, one where the segment takes the row (`taken`), and a byte a standing row, in part order, one where the segment's dead bitmaps name the row (`named`).
#[derive(Debug, PartialEq, Eq)]
pub struct Flags {
    pub taken: Vec<u8>,
    pub named: Vec<u8>,
}

/// A compare's answer: its flags, or why the memo or the refill does not read.
#[derive(Debug, PartialEq, Eq)]
pub enum Answer {
    Compared(Flags),
    Unreadable(Unreadable),
}

/// Compares the refill `rows` carries, as `plan` lays it out, with `standing` (`conform._probe_refill`'s contract). Each refill row's window is probed in the standing memo. The newest live row at it is kept when it settles alike, and named, with the refill row taken, when it does not. A refill row whose window names a label the standing tables lack, whose window no live standing row holds, or whose standing row is already named, is taken. Then every live standing row no refill row kept is named. A stream shorter or longer than the plan's rows is an error.
pub fn compare<R: Read>(standing: &Standing, plan: &Plan, mut rows: R) -> Result<Answer, String> {
    let key_bytes = plan.width.bytes();
    let row_bytes = KEY_COLUMNS * key_bytes + plan.value_width.bytes();
    let mut taken = vec![0u8; plan.rows];
    let mut named = vec![0u8; standing.rows];
    let mut kept = vec![0u8; standing.rows];
    let mut block = vec![0u8; plan.block_rows.min(plan.rows) * row_bytes];
    let mut done = 0;
    while done < plan.rows {
        let count = plan.block_rows.min(plan.rows - done);
        let held = &mut block[..count * row_bytes];
        rows.read_exact(held).map_err(|error| {
            format!(
                "the refill ends inside the block at row {done} of {}: {error}",
                plan.rows
            )
        })?;
        let (keys, values) = held.split_at(KEY_COLUMNS * count * key_bytes);
        for at in 0..count {
            let mut key = [0u32; KEY_COLUMNS];
            let mut lacking = false;
            for (column, slot) in keys.chunks_exact(count * key_bytes).zip(&mut key) {
                let id = id_at(column, plan.width, at).expect("a block holds its rows");
                match plan.labels.get(id as usize) {
                    None => return Ok(Answer::Unreadable(Unreadable::IdPastMap)),
                    Some(None) => lacking = true,
                    Some(Some(standing_id)) => *slot = *standing_id,
                }
            }
            let value = id_at(values, plan.value_width, at).expect("a block holds its rows");
            let Some(value) = plan.outcomes.get(value as usize) else {
                return Ok(Answer::Unreadable(Unreadable::IdPastMap));
            };
            let row = done + at;
            if lacking {
                taken[row] = 1;
                continue;
            }
            let found = match standing.locate(&key) {
                Ok(found) => found,
                Err(unreadable) => return Ok(Answer::Unreadable(unreadable)),
            };
            let Some((number, local)) = found else {
                taken[row] = 1;
                continue;
            };
            let place = standing.offsets[number] + local;
            if named[place] != 0 {
                taken[row] = 1;
                continue;
            }
            let part = &standing.parts[number];
            if id_at(&part.values, part.value_width, local) == *value {
                kept[place] = 1;
            } else {
                named[place] = 1;
                kept[place] = 0;
                taken[row] = 1;
            }
        }
        done += count;
    }
    let mut past = [0u8; 1];
    if rows
        .read(&mut past)
        .map_err(|error| format!("the refill does not read to its end: {error}"))?
        != 0
    {
        return Err(format!(
            "the refill holds more row bytes than its plan counts, {} rows of {row_bytes}",
            plan.rows
        ));
    }
    for (part, offset) in standing.parts.iter().zip(&standing.offsets) {
        for (local, dead) in part.dead.iter().enumerate() {
            let place = offset + local;
            named[place] = u8::from(*dead == 0 && kept[place] == 0);
        }
    }
    Ok(Answer::Compared(Flags { taken, named }))
}

/// The slots of the index over `rows` rows: the smallest power of two at least twice them, and none for no row (`conform._memo_index`). `None` past what this machine addresses.
pub fn index_slots(rows: usize) -> Option<usize> {
    if rows == 0 {
        return Some(0);
    }
    rows.checked_mul(2)?.checked_next_power_of_two()
}

/// Reads a part's six key columns from `source`, `rows` little-endian ids of `width` each, one column after another. A stream shorter or longer than that is an error.
pub fn read_columns<R: Read>(
    mut source: R,
    rows: usize,
    width: Width,
) -> Result<[Vec<u8>; KEY_COLUMNS], String> {
    let bytes = rows
        .checked_mul(width.bytes())
        .ok_or_else(|| "columns past what this machine addresses".to_owned())?;
    let mut columns: [Vec<u8>; KEY_COLUMNS] = Default::default();
    for column in &mut columns {
        *column = section(&mut source, bytes, "key columns")?;
    }
    let mut past = [0u8; 1];
    if source
        .read(&mut past)
        .map_err(|error| format!("does not read to its end: {error}"))?
        != 0
    {
        return Err(format!("holds more bytes than six columns of {rows} rows"));
    }
    Ok(columns)
}

/// What [`build_index`] built: the index, a slot row + 1 or 0, and each row whose key an earlier row holds, with that first row, in row order. The index numbers the rows as they stand once every merged row is dropped.
#[derive(Debug, PartialEq, Eq)]
pub struct Indexed {
    pub index: Vec<u32>,
    pub merged: Vec<(u32, u32)>,
}

/// Builds the probe index over `columns`, six key columns of `rows` ids of `width` each (`conform._memo_index`'s contract; the module docs). The rows are placed in row order, so the index is the one every writer of the layout builds over the same rows.
pub fn build_index(
    columns: &[Vec<u8>; KEY_COLUMNS],
    rows: usize,
    width: Width,
) -> Result<Indexed, String> {
    let slots = index_slots(rows)
        .filter(|_| u32::try_from(rows).is_ok())
        .ok_or_else(|| format!("{rows} rows are past what an index numbers"))?;
    if columns
        .iter()
        .any(|column| column.len() != rows * width.bytes())
    {
        return Err(format!("columns that are not {rows} rows"));
    }
    let mut index = vec![0u32; slots];
    let mut merged: Vec<(u32, u32)> = Vec::new();
    if rows == 0 {
        return Ok(Indexed { index, merged });
    }
    let shift = u64::BITS - slots.trailing_zeros();
    let mask = slots - 1;
    let key_at = |row: usize| -> [u32; KEY_COLUMNS] {
        let mut key = [0u32; KEY_COLUMNS];
        for (id, column) in key.iter_mut().zip(columns) {
            *id = id_at(column, width, row).expect("a column holds its rows");
        }
        key
    };
    for row in 0..rows {
        let key = key_at(row);
        let mut slot = (key_hash(&key) >> shift) as usize;
        loop {
            let entry = index[slot];
            if entry == 0 {
                index[slot] = row as u32 + 1;
                break;
            }
            let first = entry - 1;
            if key_at(first as usize) == key {
                merged.push((row as u32, first));
                break;
            }
            slot = (slot + 1) & mask;
        }
    }
    if !merged.is_empty() {
        let mut numbered = vec![0u32; rows + 1];
        let mut dropped = merged.iter().map(|(row, _)| *row as usize).peekable();
        let mut kept = 0u32;
        for row in 0..rows {
            if dropped.peek() == Some(&row) {
                dropped.next();
            } else {
                kept += 1;
            }
            numbered[row + 1] = kept;
        }
        for entry in &mut index {
            *entry = numbered[*entry as usize];
        }
    }
    Ok(Indexed { index, merged })
}

#[cfg(test)]
mod tests {
    use super::*;

    type Row = ([u32; KEY_COLUMNS], u32);

    fn ids(values: impl Iterator<Item = u32>, width: Width) -> Vec<u8> {
        let mut bytes = Vec::new();
        for value in values {
            match width {
                Width::Narrow => bytes.extend_from_slice(
                    &u16::try_from(value)
                        .expect("a narrow id fits sixteen bits")
                        .to_le_bytes(),
                ),
                Width::Wide => bytes.extend_from_slice(&value.to_le_bytes()),
            }
        }
        bytes
    }

    /// The probe index `conform._memo_index` builds over `rows`, whose keys are distinct: the smallest power-of-two slot count at least twice the rows, each slot row + 1 or 0, probed linearly from the hash's top bits.
    fn index_of(rows: &[Row]) -> Vec<u32> {
        if rows.is_empty() {
            return Vec::new();
        }
        let slots = (2 * rows.len()).next_power_of_two();
        let shift = u64::BITS - slots.trailing_zeros();
        let mut index = vec![0u32; slots];
        for (row, (key, _)) in rows.iter().enumerate() {
            let mut slot = (key_hash(key) >> shift) as usize;
            while index[slot] != 0 {
                slot = (slot + 1) & (slots - 1);
            }
            index[slot] = u32::try_from(row + 1).expect("a test part is small");
        }
        index
    }

    /// The blocked Bloom filter `row_delta.bloom_filter` builds over `rows`' keys, with its block count.
    fn filter_of(rows: &[Row]) -> (usize, Vec<u8>) {
        let blocks = (rows.len() * 10).div_ceil(BLOOM_BLOCK_BYTES * 8);
        let mut filter = vec![0u8; blocks * BLOOM_BLOCK_BYTES];
        for (key, _) in rows {
            let hashed = key_hash(key);
            let block = (((hashed >> 32) * blocks as u64) >> 32) as usize;
            for (word, bits) in bloom_mask(hashed).iter().enumerate() {
                let start = block * BLOOM_BLOCK_BYTES + word * 8;
                for (byte, bits) in filter[start..start + 8].iter_mut().zip(bits.to_le_bytes()) {
                    *byte |= bits;
                }
            }
        }
        (blocks, filter)
    }

    /// One part's plan line and stream over `rows`, with `dead` flagging its dead rows.
    struct Laid {
        plan: PartPlan,
        stream: Vec<u8>,
    }

    fn laid(rows: &[Row], dead: &[usize], labels: usize, segment: bool, width: Width) -> Laid {
        laid_with(rows, dead, labels, segment, width, index_of(rows))
    }

    fn laid_with(
        rows: &[Row],
        dead: &[usize],
        labels: usize,
        segment: bool,
        width: Width,
        index: Vec<u32>,
    ) -> Laid {
        let mut stream = Vec::new();
        for column in 0..KEY_COLUMNS {
            stream.extend(ids(rows.iter().map(|(key, _)| key[column]), width));
        }
        stream.extend(ids(rows.iter().map(|(_, value)| *value), Width::Narrow));
        let slots = index.len();
        stream.extend(ids(index.into_iter(), Width::Wide));
        let (blocks, filter) = if segment {
            filter_of(rows)
        } else {
            (0, Vec::new())
        };
        stream.extend(filter);
        stream.extend((0..rows.len()).map(|row| u8::from(dead.contains(&row))));
        Laid {
            plan: PartPlan {
                path: "-".to_owned(),
                rows: rows.len(),
                width,
                value_width: Width::Narrow,
                slots,
                labels,
                blocks,
            },
            stream,
        }
    }

    fn standing(parts: &[Laid]) -> Standing {
        Standing::new(
            parts
                .iter()
                .enumerate()
                .map(|(number, part)| {
                    Part::read(&part.plan, number > 0, part.stream.as_slice())
                        .expect("a laid part reads")
                })
                .collect(),
        )
    }

    /// A refill of `rows` under the identity maps over `labels` labels and `outcomes` outcomes, as its plan and its stream in blocks of `block_rows`.
    fn refill(
        rows: &[Row],
        labels: usize,
        outcomes: usize,
        block_rows: usize,
        width: Width,
    ) -> (Plan, Vec<u8>) {
        let identity = |count: usize| {
            (0..count)
                .map(|id| Some(u32::try_from(id).expect("a test table is small")))
                .collect()
        };
        let mut stream = Vec::new();
        for block in rows.chunks(block_rows) {
            for column in 0..KEY_COLUMNS {
                stream.extend(ids(block.iter().map(|(key, _)| key[column]), width));
            }
            stream.extend(ids(block.iter().map(|(_, value)| *value), Width::Narrow));
        }
        (
            Plan {
                rows: rows.len(),
                width,
                value_width: Width::Narrow,
                block_rows,
                labels: identity(labels),
                outcomes: identity(outcomes),
                parts: Vec::new(),
            },
            stream,
        )
    }

    fn compared(standing: &Standing, plan: &Plan, stream: &[u8]) -> Flags {
        match compare(standing, plan, stream).expect("the streams read") {
            Answer::Compared(flags) => flags,
            Answer::Unreadable(unreadable) => panic!("the memo reads: {unreadable}"),
        }
    }

    fn key(seed: u32) -> [u32; KEY_COLUMNS] {
        [
            seed % 7,
            seed % 5,
            seed % 3,
            (seed / 3) % 7,
            seed % 2,
            seed / 7 % 7,
        ]
    }

    /// Forty distinct windows over seven labels, each settled to one of four outcomes.
    fn windows() -> Vec<Row> {
        let mut rows: Vec<Row> = Vec::new();
        let mut seed = 0;
        while rows.len() < 40 {
            let candidate = key(seed);
            if rows.iter().all(|(held, _)| *held != candidate) {
                rows.push((candidate, seed % 4));
            }
            seed += 1;
        }
        rows
    }

    #[test]
    fn a_refill_that_settles_every_window_alike_takes_and_names_nothing() {
        let rows = windows();
        for width in [Width::Narrow, Width::Wide] {
            let memo = standing(&[laid(&rows, &[], 7, false, width)]);
            let mut shuffled = rows.clone();
            shuffled.reverse();
            for block_rows in [1, 7, 40, 64] {
                let (plan, stream) = refill(&shuffled, 7, 4, block_rows, width);
                let flags = compared(&memo, &plan, &stream);
                assert_eq!(flags.taken, vec![0; 40]);
                assert_eq!(flags.named, vec![0; 40]);
            }
        }
    }

    #[test]
    fn a_changed_a_dropped_and_a_new_window_are_taken_and_named() {
        let rows = windows();
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow)]);
        let mut next = rows.clone();
        next[3].1 = (next[3].1 + 1) % 4;
        next.remove(10);
        next.push(([6, 6, 6, 6, 6, 6], 2));
        assert!(rows.iter().all(|(held, _)| *held != [6; KEY_COLUMNS]));
        let (plan, stream) = refill(&next, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut taken = vec![0u8; 40];
        taken[3] = 1;
        taken[39] = 1;
        let mut named = vec![0u8; 40];
        named[3] = 1;
        named[10] = 1;
        assert_eq!(flags.taken, taken);
        assert_eq!(flags.named, named);
    }

    #[test]
    fn a_dead_row_is_neither_found_nor_named() {
        let rows = windows();
        let memo = standing(&[laid(&rows, &[5], 7, false, Width::Narrow)]);
        let (plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut taken = vec![0u8; 40];
        taken[5] = 1;
        assert_eq!(flags.taken, taken);
        assert_eq!(flags.named, vec![0; 40]);
    }

    #[test]
    fn the_newest_live_row_at_a_window_answers_for_it() {
        let rows = windows();
        let mut restated = rows[8];
        restated.1 = (restated.1 + 1) % 4;
        let segment = [restated, ([6; KEY_COLUMNS], 1)];
        let memo = standing(&[
            laid(&rows, &[8], 7, false, Width::Narrow),
            laid(&segment, &[], 7, true, Width::Wide),
        ]);
        let mut next = rows.clone();
        next[8] = restated;
        next.push(([6; KEY_COLUMNS], 1));
        let (plan, stream) = refill(&next, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        assert_eq!(flags.taken, vec![0; 41]);
        assert_eq!(flags.named, vec![0; 42]);
        let (plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut taken = vec![0u8; 40];
        taken[8] = 1;
        let mut named = vec![0u8; 42];
        named[40] = 1;
        named[41] = 1;
        assert_eq!(flags.taken, taken);
        assert_eq!(flags.named, named);
    }

    #[test]
    fn an_older_live_row_at_a_window_a_newer_one_holds_is_named() {
        let rows = windows();
        let segment = [rows[8]];
        let memo = standing(&[
            laid(&rows, &[], 7, false, Width::Narrow),
            laid(&segment, &[], 7, true, Width::Narrow),
        ]);
        let (plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut named = vec![0u8; 41];
        named[8] = 1;
        assert_eq!(flags.taken, vec![0; 40]);
        assert_eq!(flags.named, named);
    }

    #[test]
    fn a_window_the_refill_repeats_keeps_its_row_until_one_settles_it_otherwise() {
        let rows = windows();
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow)]);
        let other = (rows[2].1 + 1) % 4;
        let next = [rows[2], rows[2], (rows[2].0, other), rows[2]];
        let (plan, stream) = refill(&next, 7, 4, 3, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        assert_eq!(flags.taken, vec![0, 0, 1, 1]);
        assert_eq!(flags.named, vec![1; 40]);
    }

    #[test]
    fn a_label_or_an_outcome_the_standing_tables_lack_takes_its_row() {
        let rows = windows();
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow)]);
        let (mut plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        plan.labels[6] = None;
        plan.outcomes[3] = None;
        let flags = compared(&memo, &plan, &stream);
        for (row, (window, value)) in rows.iter().enumerate() {
            let lacking = window.contains(&6) || *value == 3;
            assert_eq!(flags.taken[row], u8::from(lacking), "row {row}");
            assert_eq!(flags.named[row], u8::from(lacking), "row {row}");
        }
    }

    #[test]
    fn the_maps_move_a_refill_into_the_standing_id_space() {
        let rows = windows();
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow)]);
        let moved: Vec<Row> = rows
            .iter()
            .map(|(window, value)| (window.map(|id| 6 - id), 3 - value))
            .collect();
        let (mut plan, stream) = refill(&moved, 7, 4, 16, Width::Narrow);
        plan.labels.reverse();
        plan.outcomes.reverse();
        let flags = compared(&memo, &plan, &stream);
        assert_eq!(flags.taken, vec![0; 40]);
        assert_eq!(flags.named, vec![0; 40]);
    }

    #[test]
    fn a_part_listing_fewer_labels_than_a_key_names_is_not_probed() {
        let rows: Vec<Row> = windows()
            .into_iter()
            .filter(|(window, _)| !window.contains(&6))
            .collect();
        let corrupt = vec![1u32; (2 * rows.len()).next_power_of_two()];
        let memo = standing(&[laid_with(&rows, &[], 6, false, Width::Narrow, corrupt)]);
        let next = [([6; KEY_COLUMNS], 0)];
        let (plan, stream) = refill(&next, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        assert_eq!(flags.taken, vec![1]);
        assert_eq!(flags.named, vec![1; rows.len()]);
    }

    #[test]
    fn a_segment_whose_filter_rules_a_key_out_is_not_probed() {
        let rows = windows();
        let mut restated = rows[8];
        restated.1 = (restated.1 + 1) % 4;
        let mut segment = laid(&[restated], &[], 7, true, Width::Narrow);
        let start = segment.stream.len() - 1 - BLOOM_BLOCK_BYTES;
        segment.stream[start..start + BLOOM_BLOCK_BYTES].fill(0);
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow), segment]);
        let (plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut named = vec![0u8; 41];
        named[40] = 1;
        assert_eq!(flags.taken, vec![0; 40]);
        assert_eq!(flags.named, named);
    }

    #[test]
    fn a_segment_of_no_row_and_a_refill_of_none_read() {
        let rows = windows();
        let memo = standing(&[
            laid(&rows, &[1], 7, false, Width::Narrow),
            laid(&[], &[], 7, true, Width::Narrow),
        ]);
        let (plan, stream) = refill(&[], 7, 4, 16, Width::Narrow);
        let flags = compared(&memo, &plan, &stream);
        let mut named = vec![1u8; 40];
        named[1] = 0;
        assert_eq!(flags.taken, Vec::<u8>::new());
        assert_eq!(flags.named, named);
    }

    #[test]
    fn a_corrupt_index_or_an_id_past_its_map_is_unreadable() {
        let rows = windows();
        let absent = [([6; KEY_COLUMNS], 0)];
        let (plan, stream) = refill(&absent, 7, 4, 16, Width::Narrow);
        let full = vec![1u32; 128];
        let memo = standing(&[laid_with(&rows, &[], 7, false, Width::Narrow, full)]);
        assert_eq!(
            compare(&memo, &plan, stream.as_slice()),
            Ok(Answer::Unreadable(Unreadable::ChainPastRows))
        );
        let past = vec![41u32; 128];
        let memo = standing(&[laid_with(&rows, &[], 7, false, Width::Narrow, past)]);
        assert_eq!(
            compare(&memo, &plan, stream.as_slice()),
            Ok(Answer::Unreadable(Unreadable::RowPastColumns))
        );
        let memo = standing(&[laid(&rows, &[], 7, false, Width::Narrow)]);
        let (mut short, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        short.labels.truncate(6);
        assert_eq!(
            compare(&memo, &short, stream.as_slice()),
            Ok(Answer::Unreadable(Unreadable::IdPastMap))
        );
        let (mut short, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        short.outcomes.truncate(3);
        assert_eq!(
            compare(&memo, &short, stream.as_slice()),
            Ok(Answer::Unreadable(Unreadable::IdPastMap))
        );
    }

    #[test]
    fn a_stream_that_is_not_its_plans_length_is_an_error() {
        let rows = windows();
        let part = laid(&rows, &[], 7, false, Width::Narrow);
        let short = &part.stream[..part.stream.len() - 1];
        assert!(Part::read(&part.plan, false, short).is_err());
        let mut long = part.stream.clone();
        long.push(0);
        assert!(Part::read(&part.plan, false, long.as_slice()).is_err());
        let mut odd = part.plan.clone();
        odd.slots = 96;
        assert!(Part::read(&odd, false, part.stream.as_slice()).is_err());
        let mut tight = part.plan.clone();
        tight.slots = 64;
        assert!(Part::read(&tight, false, part.stream.as_slice()).is_err());
        let mut filtered = part.plan.clone();
        filtered.blocks = 1;
        assert!(Part::read(&filtered, false, part.stream.as_slice()).is_err());
        let memo = standing(&[part]);
        let (plan, stream) = refill(&rows, 7, 4, 16, Width::Narrow);
        assert!(compare(&memo, &plan, &stream[..stream.len() - 1]).is_err());
        let mut long = stream.clone();
        long.push(0);
        assert!(compare(&memo, &plan, long.as_slice()).is_err());
    }

    /// `rows`' six key columns as [`build_index`] takes them.
    fn columns_of(rows: &[Row], width: Width) -> [Vec<u8>; KEY_COLUMNS] {
        std::array::from_fn(|column| ids(rows.iter().map(|(key, _)| key[column]), width))
    }

    #[test]
    fn the_index_built_over_distinct_windows_is_the_one_a_reader_probes() {
        let rows = windows();
        for width in [Width::Narrow, Width::Wide] {
            for count in [0, 1, 2, 3, 31, 32, 33, 40] {
                let rows = &rows[..count];
                let built = build_index(&columns_of(rows, width), count, width).expect("it builds");
                assert_eq!(built.merged, Vec::new());
                assert_eq!(built.index, index_of(rows));
                assert_eq!(Some(built.index.len()), index_slots(count));
                let part = laid_with(rows, &[], 7, false, width, built.index);
                let memo = standing(&[part]);
                for (row, (window, _)) in rows.iter().enumerate() {
                    assert_eq!(memo.locate(window), Ok(Some((0, row))));
                }
                assert_eq!(memo.locate(&[6; KEY_COLUMNS]), Ok(None));
            }
        }
        assert_eq!(index_slots(0), Some(0));
        assert_eq!(index_slots(1), Some(2));
        assert_eq!(index_slots(2), Some(4));
        assert_eq!(index_slots(3), Some(8));
        assert_eq!(index_slots(4), Some(8));
        assert_eq!(index_slots(5), Some(16));
        assert_eq!(index_slots(usize::MAX), None);
    }

    #[test]
    fn a_repeated_window_takes_no_slot_and_the_index_numbers_the_rows_left() {
        let rows = windows();
        let mut repeating: Vec<Row> = rows[..10].to_vec();
        repeating.insert(4, rows[1]);
        repeating.insert(7, rows[1]);
        repeating.push(rows[0]);
        let count = repeating.len();
        let built = build_index(&columns_of(&repeating, Width::Narrow), count, Width::Narrow)
            .expect("it builds");
        assert_eq!(built.merged, vec![(4, 1), (7, 1), (12, 0)]);
        assert_eq!(Some(built.index.len()), index_slots(count));
        let shift = u64::BITS - built.index.len().trailing_zeros();
        let mut placed = vec![0u32; built.index.len()];
        for (row, (window, _)) in rows[..10].iter().enumerate() {
            let mut slot = (key_hash(window) >> shift) as usize;
            while placed[slot] != 0 {
                slot = (slot + 1) & (placed.len() - 1);
            }
            placed[slot] = row as u32 + 1;
        }
        assert_eq!(built.index, placed);
    }

    #[test]
    fn columns_that_are_not_their_row_count_do_not_index() {
        let rows = windows();
        let columns = columns_of(&rows, Width::Narrow);
        assert!(build_index(&columns, 39, Width::Narrow).is_err());
        assert!(build_index(&columns, 40, Width::Wide).is_err());
        let stream: Vec<u8> = columns.concat();
        assert_eq!(
            read_columns(stream.as_slice(), 40, Width::Narrow),
            Ok(columns.clone())
        );
        assert!(read_columns(&stream[..stream.len() - 1], 40, Width::Narrow).is_err());
        assert!(read_columns(stream.as_slice(), 39, Width::Narrow).is_err());
        assert!(read_columns(stream.as_slice(), 20, Width::Wide).is_ok());
        assert!(read_columns(stream.as_slice(), 21, Width::Wide).is_err());
    }

    #[test]
    fn a_plan_parses_to_its_lines_and_no_other_spelling_does() {
        let text = "# ams-memo-compare/1\nrefill\t3\t2\t4\t65536\nlabels\t0\t-1\t2\noutcomes\npart\t/dev/fd/5\t40\t2\t2\t128\t7\t0\npart\t/dev/fd/6\t1\t4\t2\t2\t9\t1\n";
        let plan = parse_plan(text).expect("the plan reads");
        assert_eq!(
            plan,
            Plan {
                rows: 3,
                width: Width::Narrow,
                value_width: Width::Wide,
                block_rows: 65536,
                labels: vec![Some(0), None, Some(2)],
                outcomes: Vec::new(),
                parts: vec![
                    PartPlan {
                        path: "/dev/fd/5".to_owned(),
                        rows: 40,
                        width: Width::Narrow,
                        value_width: Width::Narrow,
                        slots: 128,
                        labels: 7,
                        blocks: 0,
                    },
                    PartPlan {
                        path: "/dev/fd/6".to_owned(),
                        rows: 1,
                        width: Width::Wide,
                        value_width: Width::Narrow,
                        slots: 2,
                        labels: 9,
                        blocks: 1,
                    },
                ],
            }
        );
        for broken in [
            "",
            "# ams-memo-compare/2\nrefill\t3\t2\t4\t8\nlabels\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t3\t4\t8\nlabels\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t0\nlabels\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\nlabels\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\noutcomes\nlabels\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\nlabels\t-2\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\nlabels\t4294967296\noutcomes\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\nlabels\noutcomes\npart\t\t1\t2\t2\t2\t1\t0\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\nlabels\noutcomes\npart\tx\t1\t2\t2\t2\t1\n",
            "# ams-memo-compare/1\nrefill\t3\t2\t4\t8\nlabels\noutcomes\nrows\tx\n",
        ] {
            assert!(parse_plan(broken).is_err(), "{broken:?} is no plan");
        }
    }
}
