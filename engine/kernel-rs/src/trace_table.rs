//! The live trace memo's table: [`TraceTable`], a [`ShardedMap`] whose bucket is sixteen bytes, an eight-byte [`PackedKey`] beside an eight-byte [`PackedEntry`], where the [`TraceKey`] and [`TraceEntry`] it stands for take twenty and sixteen. The trace memo is the largest thing an enumeration holds (`kernel_exec.SCRATCH_PEAK_BYTES` has the readings), and a table held to a [`crate::engine::TraceCeiling`] costs its buckets whatever it holds, so the bucket's width sets the memo's size.
//!
//! The table takes and returns whole keys and entries: [`TraceTable::get`] and the inserts pack on the way in and unpack on the way out, so the engine, the snapshot ([`crate::memo::SnapshotEntries`]) and the tests read the same [`TraceKey`] and [`TraceEntry`] they always have, and only this module knows the packed form.
//!
//! A key packs without loss while each field fits its bits ([`PackedKey`] lists them), and [`PackedKey::of`] panics on a key that does not, naming it, because two windows packed alike would share one memo entry and settle one of them wrongly. An entry's delta and read-set ids, eight bytes of its sixteen, become one id into the table's own pool of the distinct pairs ([`EffectsPool`]): an engine that journals neither stores one pair for every window, and one that journals both stores far fewer pairs than windows.

use std::hash::{Hash, Hasher};
use std::num::NonZeroU16;

use crate::engine::{DeltaId, ReadsId, TraceEntry, TraceKey};
use crate::hash::{HashMap, ShardCeiling, ShardedMap};
use crate::types::{NotesId, PackedKinds, SettledId};

/// How many runes a packed key names: a letter slot's seven bits hold its rune's ordinal above the five codes of the other kinds.
pub(crate) const RUNES: u64 = 122;
/// How many stances a packed key names: seven bits, zero for none.
pub(crate) const STANCES: u64 = 127;
/// How many junction heights a packed key names: four bits, zero for none.
pub(crate) const JUNCTIONS: u64 = 15;

const SLOT_BITS: u32 = 7;
const SLOT_MASK: u64 = (1 << SLOT_BITS) - 1;
/// The three-bit code [`PackedKinds`] gives a letter, and the code it gives an unknown slot, which is also the highest code a slot that is no letter takes.
const LETTER: u64 = 4;
const UNKNOWN: u64 = 5;
const KIND_BITS: u32 = 3;
const KIND_MASK: u64 = (1 << KIND_BITS) - 1;

const SLOTS_SHIFT: u32 = SLOT_BITS;
const LEFT_KIND_SHIFT: u32 = SLOTS_SHIFT + 4 * SLOT_BITS;
const LEFT_RUNE_SHIFT: u32 = LEFT_KIND_SHIFT + KIND_BITS;
const LEFT_STANCE_SHIFT: u32 = LEFT_RUNE_SHIFT + 7;
const LEFT_JUNCTION_SHIFT: u32 = LEFT_STANCE_SHIFT + 7;
const LEFT_EXTENSION_SHIFT: u32 = LEFT_JUNCTION_SHIFT + 4;
const _: () = assert!(LEFT_EXTENSION_SHIFT + 8 == u64::BITS);

/// The second, third and fourth raw slots' bits, and those bits when all three are unknown: [`PackedKey::first_slot_only`].
const DEEP_SLOTS_MASK: u64 = ((1 << (3 * SLOT_BITS)) - 1) << (SLOTS_SHIFT + SLOT_BITS);
const DEEP_SLOTS_UNKNOWN: u64 =
    (UNKNOWN | (UNKNOWN << SLOT_BITS) | (UNKNOWN << (2 * SLOT_BITS))) << (SLOTS_SHIFT + SLOT_BITS);

/// A [`TraceKey`] in one word. From the low bit up: the input rune's ordinal in seven bits; the four raw slots in seven bits each, a letter as its rune's ordinal plus five and any other kind as its [`PackedKinds`] code, so a slot's kind and rune share one field; the left's kind in three bits, kept apart from its rune because a case line can give a boundary left a settled record; the left's rune and stance ordinals in seven bits each and its junction ordinal in four, zero for none; and the left's extension as a signed byte. So a key names at most [`RUNES`] runes, [`STANCES`] stances and [`JUNCTIONS`] junction heights, and an extension a signed byte holds.
///
/// Two keys pack alike exactly when they are equal, and the word hashes in one write where the key's own hash makes four. The word's order is not the key's, and nothing sorts by it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct PackedKey(u64);

impl Hash for PackedKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        state.write_u64(self.0);
    }
}

/// An optional ordinal as its integer, zero for none.
fn raw(ordinal: Option<NonZeroU16>) -> u64 {
    u64::from(ordinal.map_or(0, NonZeroU16::get))
}

/// The ordinal an integer names, none for zero.
fn ordinal(raw: u64) -> Option<NonZeroU16> {
    NonZeroU16::new(raw as u16)
}

impl PackedKey {
    /// The word for `key`. Panics, naming the key, when a field does not fit its bits or a slot's rune disagrees with its kind: a letter slot with no rune, or another kind with one.
    #[inline]
    pub(crate) fn of(key: &TraceKey) -> Self {
        let kinds = u64::from(key.kinds.word());
        let token = u64::from(key.token.get());
        let left_rune = raw(key.left_rune);
        let left_stance = raw(key.left_stance);
        let left_junction = raw(key.left_junction);
        let extension = key.left_extension as i8;
        let mut refused = token > 127
            || left_rune > 127
            || left_stance > STANCES
            || left_junction > JUNCTIONS
            || i16::from(extension) != key.left_extension;
        let mut word = token
            | ((kinds & KIND_MASK) << LEFT_KIND_SHIFT)
            | (left_rune << LEFT_RUNE_SHIFT)
            | (left_stance << LEFT_STANCE_SHIFT)
            | (left_junction << LEFT_JUNCTION_SHIFT)
            | (u64::from(extension as u8) << LEFT_EXTENSION_SHIFT);
        for (slot, rune) in key.runes.iter().enumerate() {
            let kind = (kinds >> (KIND_BITS * (slot as u32 + 1))) & KIND_MASK;
            let rune = raw(*rune);
            let code = if kind == LETTER {
                refused |= rune == 0 || rune > RUNES;
                rune + UNKNOWN
            } else {
                refused |= rune != 0 || kind > UNKNOWN;
                kind
            };
            word |= code << (SLOTS_SHIFT + SLOT_BITS * slot as u32);
        }
        assert!(
            !refused,
            "a trace memo key does not fit the packed key's fields ({RUNES} runes, {STANCES} stances, {JUNCTIONS} junction heights, an extension in a signed byte, a rune in each letter slot and in no other): {key:?}"
        );
        Self(word)
    }

    /// The key this word packs.
    pub(crate) fn key(self) -> TraceKey {
        let word = self.0;
        let mut kinds = (word >> LEFT_KIND_SHIFT) & KIND_MASK;
        let mut runes = [None; 4];
        for (slot, rune) in runes.iter_mut().enumerate() {
            let code = (word >> (SLOTS_SHIFT + SLOT_BITS * slot as u32)) & SLOT_MASK;
            let kind = if code > UNKNOWN {
                *rune = ordinal(code - UNKNOWN);
                LETTER
            } else {
                code
            };
            kinds |= kind << (KIND_BITS * (slot as u32 + 1));
        }
        TraceKey {
            left_rune: ordinal((word >> LEFT_RUNE_SHIFT) & 127),
            left_stance: ordinal((word >> LEFT_STANCE_SHIFT) & 127),
            left_junction: ordinal((word >> LEFT_JUNCTION_SHIFT) & 15),
            left_extension: i16::from((word >> LEFT_EXTENSION_SHIFT) as u8 as i8),
            token: ordinal(word & 127).expect("a packed key holds its input rune's ordinal"),
            runes,
            kinds: PackedKinds::from_word(kinds as u16),
        }
    }

    /// [`TraceKey::first_slot_only`] of the key this word packs, read off the word.
    #[inline]
    fn first_slot_only(&self) -> bool {
        self.0 & DEEP_SLOTS_MASK == DEEP_SLOTS_UNKNOWN
    }
}

const NOTES_SHIFT: u32 = 16;
const FLAGS_SHIFT: u32 = 32;
/// The bits of [`TraceEntry::packed`] an entry uses: the prospect, the joint flag and a stage ordinal of at most six.
const FLAGS_BITS: u32 = 5;
const EFFECTS_SHIFT: u32 = FLAGS_SHIFT + FLAGS_BITS;
/// How many distinct pairs of a delta and a read set one table's entries name.
const EFFECTS: usize = 1 << (u64::BITS - EFFECTS_SHIFT);

/// A [`TraceEntry`] in one word. From the low bit up: the settled id and the notes id in sixteen bits each, the entry's packed byte in five, and in the top twenty-seven the index of its delta and read-set ids in the table's [`EffectsPool`].
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct PackedEntry(u64);

impl PackedEntry {
    fn of(entry: TraceEntry, effects: u32) -> Self {
        assert!(
            entry.packed >> FLAGS_BITS == 0,
            "a trace entry's packed byte holds a prospect, a joint flag and one of seven stages"
        );
        Self(
            u64::from(entry.settled.code())
                | (u64::from(entry.notes.code()) << NOTES_SHIFT)
                | (u64::from(entry.packed) << FLAGS_SHIFT)
                | (u64::from(effects) << EFFECTS_SHIFT),
        )
    }

    fn effects(self) -> usize {
        (self.0 >> EFFECTS_SHIFT) as usize
    }

    fn entry(self, effects: &[(DeltaId, ReadsId)]) -> TraceEntry {
        let (delta, reads) = effects[self.effects()];
        TraceEntry {
            settled: SettledId::of_code(self.0 as u16).expect("a packed entry holds a settled id"),
            notes: NotesId::of_code((self.0 >> NOTES_SHIFT) as u16),
            delta,
            reads,
            packed: ((self.0 >> FLAGS_SHIFT) as u8) & ((1 << FLAGS_BITS) - 1),
        }
    }
}

/// The distinct pairs of a fired-delta id and a read-set id one table's entries name, each once, in first-stored order. An engine that journals neither names one pair for every window, which `last` answers without a lookup, and an engine that journals both names about as many pairs as it holds distinct deltas, where it holds tens of windows a delta.
#[derive(Clone, Debug, Default)]
struct EffectsPool {
    ids: HashMap<(DeltaId, ReadsId), u32>,
    table: Vec<(DeltaId, ReadsId)>,
    last: Option<((DeltaId, ReadsId), u32)>,
}

impl EffectsPool {
    /// This pair's index, minted the first time the pair is stored. Panics past the pairs a packed entry can name.
    fn intern(&mut self, pair: (DeltaId, ReadsId)) -> u32 {
        if let Some((held, id)) = self.last
            && held == pair
        {
            return id;
        }
        let id = match self.ids.get(&pair) {
            Some(&id) => id,
            None => {
                assert!(
                    self.table.len() < EFFECTS,
                    "a trace memo names fewer than 2^27 distinct pairs of a fired delta and a read set"
                );
                let id = self.table.len() as u32;
                self.ids.insert(pair, id);
                self.table.push(pair);
                id
            }
        };
        self.last = Some((pair, id));
        id
    }
}

/// The trace memo's entries by window, packed sixteen bytes a bucket in sixteen shards. It reads as a map from [`TraceKey`] to [`TraceEntry`].
#[derive(Clone, Debug, Default)]
pub(crate) struct TraceTable {
    entries: ShardedMap<PackedKey, PackedEntry>,
    effects: EffectsPool,
}

impl TraceTable {
    /// The entry `key` maps to, if any.
    #[inline]
    pub(crate) fn get(&self, key: &TraceKey) -> Option<TraceEntry> {
        self.entries
            .get(&PackedKey::of(key))
            .map(|entry| entry.entry(&self.effects.table))
    }

    /// Whether `key` maps to an entry.
    #[cfg(test)]
    pub(crate) fn contains_key(&self, key: &TraceKey) -> bool {
        self.entries.contains_key(&PackedKey::of(key))
    }

    /// Map `key` to `entry`, growing the key's shard as it needs.
    pub(crate) fn insert(&mut self, key: &TraceKey, entry: TraceEntry) {
        let packed = self.pack(entry);
        self.entries.insert(PackedKey::of(key), packed);
    }

    /// Map `key` to `entry` without growing the key's shard past `ceiling`, and return whether the shard made room first ([`ShardedMap::insert_within`]). A shard that makes room keeps the windows whose first slot alone is known ([`TraceKey::first_slot_only`]).
    pub(crate) fn insert_within(
        &mut self,
        key: &TraceKey,
        entry: TraceEntry,
        ceiling: ShardCeiling,
    ) -> bool {
        let packed = self.pack(entry);
        self.entries.insert_within(
            PackedKey::of(key),
            packed,
            ceiling,
            PackedKey::first_slot_only,
        )
    }

    fn pack(&mut self, entry: TraceEntry) -> PackedEntry {
        PackedEntry::of(entry, self.effects.intern((entry.delta, entry.reads)))
    }

    /// How many windows the table holds.
    pub(crate) fn len(&self) -> usize {
        self.entries.len()
    }

    /// Whether the table holds no window.
    #[cfg(test)]
    pub(crate) fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// How many windows the shards' tables hold before one of them doubles.
    pub(crate) fn capacity(&self) -> usize {
        self.entries.capacity()
    }

    /// Every record, unpacked, drained one shard at a time, each shard's table freed once its entries have moved, so the records stand beside only the shards not yet drained.
    pub(crate) fn into_records(self) -> Vec<(TraceKey, TraceEntry)> {
        let effects = self.effects.table;
        let mut records = Vec::with_capacity(self.entries.len());
        for shard in self.entries.into_shards() {
            records.extend(
                shard
                    .into_iter()
                    .map(|(key, entry)| (key.key(), entry.entry(&effects))),
            );
        }
        records
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{DecidedStage, TokenKind};

    fn at(raw: u16) -> Option<NonZeroU16> {
        NonZeroU16::new(raw)
    }

    /// A key over the given left fields and slots, each slot a kind and the rune a letter carries.
    fn key(
        left: (TokenKind, u16, u16, u16, i16),
        token: u16,
        slots: [(TokenKind, u16); 4],
    ) -> TraceKey {
        TraceKey {
            left_rune: at(left.1),
            left_stance: at(left.2),
            left_junction: at(left.3),
            left_extension: left.4,
            token: at(token).expect("an input rune"),
            runes: slots.map(|(_, rune)| at(rune)),
            kinds: PackedKinds::of(&[left.0, slots[0].0, slots[1].0, slots[2].0, slots[3].0]),
        }
    }

    fn entry_at(at: usize) -> TraceEntry {
        TraceEntry::new(
            SettledId::of_code(1 + (at % 60_000) as u16).expect("a nonzero code"),
            NotesId::at(at % 50_000),
            DeltaId::at(at % 7),
            ReadsId::at(at % 5),
            (at % 2) as i64,
            at.is_multiple_of(3),
            DecidedStage::from_ordinal((at % 7) as u8).expect("one of seven stages"),
        )
    }

    const UNKNOWN_SLOT: (TokenKind, u16) = (TokenKind::Unknown, 0);

    /// Keys that differ in one field at a time, at each field's lowest and highest value.
    fn keys() -> Vec<TraceKey> {
        let lefts = [
            (TokenKind::Edge, 0, 0, 0, 0),
            (TokenKind::Space, 0, 0, 0, 0),
            (TokenKind::Space, 3, 2, 1, 0),
            (TokenKind::Letter, 1, 1, 1, 0),
            (TokenKind::Letter, 127, 1, 1, 0),
            (TokenKind::Letter, 1, 127, 1, 0),
            (TokenKind::Letter, 1, 1, 15, 0),
            (TokenKind::Letter, 1, 1, 0, -128),
            (TokenKind::Letter, 1, 1, 0, 127),
            (TokenKind::Letter, 127, 127, 15, -1),
        ];
        let slots = [
            (TokenKind::Edge, 0),
            (TokenKind::Space, 0),
            (TokenKind::Zwnj, 0),
            (TokenKind::NamerDot, 0),
            UNKNOWN_SLOT,
            (TokenKind::Letter, 1),
            (TokenKind::Letter, 122),
        ];
        let mut keys = Vec::new();
        for left in lefts {
            for token in [1, 127] {
                for position in 0..4 {
                    for slot in slots {
                        let mut all = [UNKNOWN_SLOT; 4];
                        all[position] = slot;
                        keys.push(key(left, token, all));
                    }
                }
                keys.push(key(left, token, [(TokenKind::Letter, 122); 4]));
            }
        }
        keys.sort();
        keys.dedup();
        keys
    }

    #[test]
    fn a_bucket_is_sixteen_bytes() {
        assert_eq!(std::mem::size_of::<(PackedKey, PackedEntry)>(), 16);
        assert_eq!(std::mem::size_of::<(TraceKey, TraceEntry)>(), 36);
    }

    #[test]
    fn a_key_packs_to_a_word_of_its_own_and_back() {
        let keys = keys();
        assert!(keys.len() > 500);
        let mut words: Vec<u64> = keys.iter().map(|key| PackedKey::of(key).0).collect();
        for key in &keys {
            let packed = PackedKey::of(key);
            assert_eq!(packed.key(), *key);
            assert_eq!(packed.first_slot_only(), key.first_slot_only(), "{key:?}");
        }
        words.sort_unstable();
        words.dedup();
        assert_eq!(words.len(), keys.len(), "two keys share a word");
    }

    #[test]
    fn a_key_past_a_field_is_refused() {
        let left = (TokenKind::Letter, 1, 1, 1, 0);
        let fine = [
            (TokenKind::Letter, 1),
            UNKNOWN_SLOT,
            UNKNOWN_SLOT,
            UNKNOWN_SLOT,
        ];
        let refused = [
            key((TokenKind::Letter, 128, 1, 1, 0), 1, fine),
            key((TokenKind::Letter, 1, 128, 1, 0), 1, fine),
            key((TokenKind::Letter, 1, 1, 16, 0), 1, fine),
            key((TokenKind::Letter, 1, 1, 1, 128), 1, fine),
            key((TokenKind::Letter, 1, 1, 1, -129), 1, fine),
            key(left, 128, fine),
            key(
                left,
                1,
                [
                    (TokenKind::Letter, 123),
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                ],
            ),
            key(
                left,
                1,
                [
                    (TokenKind::Letter, 0),
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                ],
            ),
            key(
                left,
                1,
                [
                    (TokenKind::Edge, 1),
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                ],
            ),
            key(
                left,
                1,
                [
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                    UNKNOWN_SLOT,
                    (TokenKind::Unknown, 9),
                ],
            ),
        ];
        PackedKey::of(&key(left, 1, fine));
        for key in refused {
            let packed = std::panic::catch_unwind(|| PackedKey::of(&key));
            assert!(packed.is_err(), "packed {key:?}");
        }
    }

    #[test]
    fn a_table_answers_the_entries_it_was_given() {
        let keys = keys();
        let mut table = TraceTable::default();
        assert!(table.is_empty());
        for (at, key) in keys.iter().enumerate() {
            assert_eq!(table.get(key), None);
            table.insert(key, entry_at(at));
        }
        assert_eq!(table.len(), keys.len());
        assert!(table.capacity() >= keys.len());
        for (at, key) in keys.iter().enumerate() {
            assert!(table.contains_key(key));
            assert_eq!(table.get(key), Some(entry_at(at)));
        }
        assert_eq!(
            table.effects.table.len(),
            35,
            "seven deltas by five read sets"
        );
        table.insert(&keys[0], entry_at(3));
        assert_eq!(table.len(), keys.len());
        assert_eq!(table.get(&keys[0]), Some(entry_at(3)));
        let mut records = table.clone().into_records();
        records.sort_by_key(|(key, _)| *key);
        assert_eq!(records.len(), keys.len());
        for (at, (key, entry)) in records.into_iter().enumerate().skip(1) {
            assert_eq!((key, entry), (keys[at], entry_at(at)));
        }
    }

    #[test]
    fn a_table_at_its_ceiling_keeps_the_first_slot_tier() {
        const BUCKETS: usize = 8 << 4;
        let ceiling = ShardCeiling::new(BUCKETS);
        let left = (TokenKind::Letter, 1, 1, 1, 0);
        let pinned = key(
            left,
            1,
            [
                (TokenKind::Letter, 7),
                UNKNOWN_SLOT,
                UNKNOWN_SLOT,
                UNKNOWN_SLOT,
            ],
        );
        let mut table = TraceTable::default();
        table.insert_within(&pinned, entry_at(0), ceiling);
        let mut cleared = 0;
        for token in 1..=127 {
            for rune in 1..=122 {
                let key = key(
                    left,
                    token,
                    [
                        (TokenKind::Letter, rune),
                        (TokenKind::Edge, 0),
                        UNKNOWN_SLOT,
                        UNKNOWN_SLOT,
                    ],
                );
                cleared += usize::from(table.insert_within(&key, entry_at(rune as usize), ceiling));
            }
        }
        assert!(cleared > 0);
        assert!(table.capacity() <= ShardCeiling::entries(BUCKETS));
        assert_eq!(table.get(&pinned), Some(entry_at(0)));
    }
}
