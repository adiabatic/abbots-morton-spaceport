//! The engine-facing view over a parsed [`Spec`]: every lookup settlement performs, resolved once, so that the kernel never scans a [`Table`] to find a rune, a stance, or a surface row.
//!
//! The model's [`Table`] keeps insertion order but offers no lookup, and this module adds the lookups. Each accessor returns what the corresponding Python read (`spec.runes[name]`, `stance.surface.entries.get(height)`, `spec.registry.heights[height]`) returns, except that a few return `None` or `false` where Python raises `KeyError`; those accessors say so.
//!
//! The index also keeps the read journal: a thread-local log of every rune whose content, and every predicate class whose membership, an accessor returned while the engine had a capture open. A memo entry another configuration reads is refused by what its evaluation read, and every such read passes through these accessors, so the journal is kept here. A rune's stances, rows, order, strokes, entry-bearing flag and groups journal the rune. A predicate class's membership journals the class. The rune list, the registry's heights and tokens, the ordinals, and a symbol's text journal nothing, because every configuration of a build reads the same structure through one index. The log is per thread because the index is shared across a fan-out's threads and holds nothing mutable. Each engine runs on one thread, and the captures of an engine that journals reads switch the log on and clear it ([`crate::engine`]). A table enumeration whose memo no other enumeration reads and which publishes no verdicts journals none ([`crate::engine::Engine::set_read_journal`]), so its captures leave the log off and the accessors log nothing. A read equal to the one just journaled is dropped unless a capture or a probe's ask recorded its position in between, so the log holds fewer repeats and every recorded span still holds the same set of reads.
//!
//! Three pure functions of the spec are computed once when the index is built, instead of in each engine: the stance order index ([`SpecIndex::order_index`]), `is_entry_bearing`, and the per-rune entry-stroke set. The last two are feature-blind reads of the surface.
//!
//! The index owns the [`Spec`]. That keeps a spec lifetime out of the engine, the guard, and the caches, and it lets the build intern [`Vocab`] and the unjoined-state symbols into the spec's own pool. Adding symbols to the pool does not change emission, which walks the tree and never the pool.

use std::borrow::Cow;
use std::cell::RefCell;
use std::collections::BTreeSet;
use std::num::NonZeroU16;

use crate::error::SettleError;
use crate::every_set::{self, Copy, Derived};
use crate::hash::HashMap;
use crate::model::{
    BoundaryToken, Condition, ResolvedSpec, Rune, ScriptRegistry, Spec, Stance, SurfaceRow, Sym,
    Table, When,
};
use crate::types::{RightToken, Settled, TokenKind, UNJOINED_SUFFIX, Vocab};

/// One memo-key field's value: a symbol's position, counted from one, in the table this index builds for that field. The rune field's table is the modeled runes in declaration order, then the registry's other families. The stance field's table is every stance name in first-declaration order. The entry and junction fields' tables are every height the spec can put in that field. Each field holds one of a handful of symbols, so two bytes are enough where a [`Sym`] takes four, and `NonZeroU16` keeps zero free so that `Option<Ordinal>` is also two bytes. An ordinal is meaningful only with the index that minted it, and the `*_at_ordinal` methods map it back to the symbol. Each table covers its own field alone, so a stance ordinal does not depend on the rune beside it, and a case can pair a left of one rune with another rune's stance, as a forged case does.
pub type Ordinal = NonZeroU16;

/// The ordinal for a table's `index`-th entry: `index + 1`, which keeps zero free for the niche. The conversion to `u16` is checked.
fn ordinal_at(index: usize) -> Ordinal {
    let raw = u16::try_from(index)
        .ok()
        .and_then(|index| index.checked_add(1))
        .expect("a memo key field names at most 65,535 distinct symbols");
    Ordinal::new(raw).expect("an index's successor is never zero")
}

/// A height's ordinal in one of the two height tables. A linear scan, because the table holds only a few heights and a few comparisons cost less than one hash.
fn height_ordinal(table: &[Sym], height: Sym) -> Option<Ordinal> {
    table
        .iter()
        .position(|held| *held == height)
        .map(ordinal_at)
}

/// Append to `table` every height the surface names on the entry side, or on the exit side when `entry` is false, that the registry did not declare, in declaration order, so the table holds every symbol the field can ever carry.
fn gather_heights(table: &mut Vec<Sym>, runes: &Table<Rune>, entry: bool) {
    for (_, rune) in runes.iter() {
        for (_, stance) in rune.stances.iter() {
            let rows = if entry {
                &stance.surface.entries
            } else {
                &stance.surface.exits
            };
            let unlocked = stance
                .surface
                .unlocks
                .iter()
                .filter_map(|unlock| if entry { unlock.entry } else { unlock.exit });
            for height in rows.iter().map(|(height, _)| *height).chain(unlocked) {
                if !table.contains(&height) {
                    table.push(height);
                }
            }
        }
    }
}

/// One stance's identity within a spec: the rune's declaration position and the stance's position inside it. The engine's exit-sources and pairing-set caches key on it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct StanceId {
    pub rune: u32,
    pub stance: u32,
}

impl StanceId {
    /// The identity of the stance at position `stance` inside the rune at position `rune`, both in declaration order, as a caller iterating `rune.stances` has them.
    pub fn new(rune: u32, stance: u32) -> Self {
        Self { rune, stance }
    }
}

struct StanceIndex {
    entries: HashMap<Sym, usize>,
    exits: HashMap<Sym, usize>,
}

struct RuneIndex {
    stances: HashMap<Sym, u32>,
    rows: Vec<StanceIndex>,
    order_index: Vec<usize>,
    groups: HashMap<Sym, BTreeSet<Sym>>,
    entry_strokes: BTreeSet<Sym>,
    entry_bearing: bool,
}

/// One thing a settlement's evaluation read of the spec, at the grain an [`crate::memo::Exclusion`] refuses a shared memo entry at: a rune's resolved content, or a predicate class's membership. The module doc says which accessors journal which.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Read {
    Rune(Sym),
    Class(Sym),
}

/// This thread's read journal: whether it is on, the reads it holds, and the floor below which a repeated read is still journaled. Every position a capture or a probe's ask records is read through [`journal_len`], which raises the floor to it, so a read equal to the one before it is dropped only when no position was recorded between the two, and every recorded span holds the same set of reads it would hold with the repeat.
struct Journal {
    armed: bool,
    reads: Vec<Read>,
    floor: usize,
}

thread_local! {
    // One thread-local holds the flag and the log, so an accessor pays one thread-local lookup whether or not a capture is journaling.
    static JOURNAL: RefCell<Journal> = const {
        RefCell::new(Journal {
            armed: false,
            reads: Vec::new(),
            floor: 0,
        })
    };
}

/// Switch this thread's read journal on or off. Off, the accessors cost a flag test and log nothing.
pub(crate) fn journal_arm(armed: bool) {
    JOURNAL.with(|journal| journal.borrow_mut().armed = armed);
}

/// How many reads the journal holds, which is what a capture records on opening so it can take its own slice on closing, and a probe's ask on either side of it. The floor rises to it, so no read journaled after this point is dropped as a repeat of one before it.
pub(crate) fn journal_len() -> usize {
    JOURNAL.with(|journal| {
        let mut journal = journal.borrow_mut();
        journal.floor = journal.reads.len();
        journal.floor
    })
}

/// Drop every read journaled from `start` on, which a closing inner capture does once it has taken its slice as one set and journaled that set's id in the engine's fired log instead. The floor drops to `start`, the position the capture recorded on opening.
pub(crate) fn journal_truncate(start: usize) {
    JOURNAL.with(|journal| {
        let mut journal = journal.borrow_mut();
        journal.reads.truncate(start);
        journal.floor = start;
    });
}

/// Lend the whole journal to `read`: a closing capture takes its slice from it, and a published probe's capture takes its slice apart ([`crate::engine::Engine::end_verdict`]).
pub(crate) fn journal_view<R>(read: impl FnOnce(&[Read]) -> R) -> R {
    JOURNAL.with(|journal| read(&journal.borrow().reads))
}

/// A shared memo hit's recorded reads replayed into the journal, so an open capture's own slice carries what the hit's evaluation read; a no-op while the journal is off. An own memo hit journals its read set's id in the engine's fired log instead.
pub(crate) fn journal_extend(reads: &[Read]) {
    JOURNAL.with(|journal| {
        let mut journal = journal.borrow_mut();
        if journal.armed {
            journal.reads.extend_from_slice(reads);
        }
    });
}

/// Empty the journal, which the engine does when its outermost capture closes or is abandoned.
pub(crate) fn journal_clear() {
    JOURNAL.with(|journal| {
        let mut journal = journal.borrow_mut();
        journal.reads.clear();
        journal.floor = 0;
    });
}

fn journal(read: Read) {
    JOURNAL.with(|journal| {
        let mut journal = journal.borrow_mut();
        if journal.armed
            && !(journal.reads.len() > journal.floor && journal.reads.last() == Some(&read))
        {
            journal.reads.push(read);
        }
    });
}

/// The indexed view over one parsed dump. Nothing on it is mutable, so every engine and thread shares one.
pub struct SpecIndex {
    spec: Spec,
    ids: HashMap<String, Sym>,
    vocab: Vocab,
    runes: HashMap<Sym, u32>,
    rune_index: Vec<RuneIndex>,
    heights: HashMap<Sym, i64>,
    unjoined: HashMap<Sym, Sym>,
    families: BTreeSet<Sym>,
    predicate_classes: HashMap<Sym, BTreeSet<Sym>>,
    group_owner: HashMap<Sym, u32>,
    boundary_tokens: HashMap<Sym, u32>,
    empty: BTreeSet<Sym>,
    /// The rune-field ordinal table: the modeled runes in declaration order, so a modeled rune's ordinal is its position counted from one, then every registry family the spec does not model, in registry order. The unmodeled families are included because a slot may name a registered letter the spec does not model yet, and the engine reads that slot as an unmodeled family. [`SpecIndex::rune_ordinals`] maps each name to its ordinal.
    rune_field: Vec<Sym>,
    rune_ordinals: HashMap<Sym, Ordinal>,
    /// The stance-field ordinal table: every stance name some rune declares, in the order the runes first declare them. [`SpecIndex::stance_ordinals`] is the mint over it.
    #[cfg(test)]
    stance_field: Vec<Sym>,
    stance_ordinals: HashMap<Sym, Ordinal>,
    /// The entry-field ordinal table: the registry's heights in declaration order, then any entry row or entry unlock height the registry left undeclared. [`SpecIndex::entry_ordinal`] scans it.
    entry_heights: Vec<Sym>,
    /// The junction-field ordinal table, over the exit side the same way.
    junction_heights: Vec<Sym>,
    /// What an index of the every-set spec knows of the spec it was derived from, and nothing for any other index.
    derivation: Option<Derivation>,
}

/// The original spec's index beside the copies the derived spec holds ([`crate::every_set`]). The two specs share symbols: every name of the original has the same [`Sym`] in both.
struct Derivation {
    original: Box<SpecIndex>,
    copies: HashMap<Sym, Copy>,
}

impl SpecIndex {
    /// Index one parsed dump, interning the closed vocabulary and the unjoined exit states into its pool on the way.
    pub fn new(spec: Spec) -> Self {
        Self::build(spec, None)
    }

    /// The index of the every-set spec derived from this one ([`every_set::derive`]), which keeps an index of the original beside it: the late-formation guard and [`SpecIndex::is_entry_bearing`] are answered from that one.
    pub fn every_set(&self) -> Result<Self, SettleError> {
        let Derived { spec, copies } = every_set::derive(self)?;
        let original = Box::new(Self::new(self.spec.clone()));
        Ok(Self::build(spec, Some(Derivation { original, copies })))
    }

    fn build(mut spec: Spec, derivation: Option<Derivation>) -> Self {
        let vocab = Vocab::build(|text| spec.symbols.intern(text));
        let declared_heights: Vec<Sym> = spec
            .root
            .registry
            .heights
            .iter()
            .map(|(height, _)| *height)
            .collect();
        let mut unjoined =
            HashMap::with_capacity_and_hasher(declared_heights.len(), Default::default());
        for height in declared_heights {
            let composed = format!("{}{UNJOINED_SUFFIX}", spec.symbols.resolve(height));
            unjoined.insert(height, spec.symbols.intern(&composed));
        }
        let mut ids = HashMap::with_capacity_and_hasher(spec.symbols.len(), Default::default());
        for (symbol, text) in spec.symbols.iter() {
            ids.insert(text.to_owned(), symbol);
        }
        let mut runes =
            HashMap::with_capacity_and_hasher(spec.root.runes.len(), Default::default());
        let mut rune_index = Vec::with_capacity(spec.root.runes.len());
        let mut group_owner: HashMap<Sym, u32> = HashMap::default();
        for (position, (name, rune)) in spec.root.runes.iter().enumerate() {
            let position = u32::try_from(position)
                .expect("a spec dump models far fewer than four billion runes");
            runes.insert(*name, position);
            let mut groups =
                HashMap::with_capacity_and_hasher(rune.policy.groups.len(), Default::default());
            for (group, members) in rune.policy.groups.iter() {
                groups.insert(*group, members.iter().copied().collect());
                group_owner.entry(*group).or_insert(position);
            }
            rune_index.push(RuneIndex {
                stances: rune
                    .stances
                    .iter()
                    .enumerate()
                    .map(|(stance_position, (stance_name, _))| {
                        (
                            *stance_name,
                            u32::try_from(stance_position)
                                .expect("a rune declares far fewer than four billion stances"),
                        )
                    })
                    .collect(),
                rows: rune
                    .stances
                    .iter()
                    .map(|(_, stance)| row_index(stance))
                    .collect(),
                order_index: order_indices(rune),
                groups,
                entry_strokes: entry_strokes_of(rune),
                entry_bearing: entry_bearing_of(
                    derivation
                        .as_ref()
                        .and_then(|derivation| {
                            let copy = derivation.copies.get(name)?;
                            derivation.original.rune(copy.bare)
                        })
                        .unwrap_or(rune),
                ),
            });
        }
        let registry = &spec.root.registry;
        let mut rune_field: Vec<Sym> = spec.root.runes.iter().map(|(name, _)| *name).collect();
        for (family, _) in registry.families.iter() {
            if !runes.contains_key(family) {
                rune_field.push(*family);
            }
        }
        let rune_ordinals: HashMap<Sym, Ordinal> = rune_field
            .iter()
            .enumerate()
            .map(|(position, name)| (*name, ordinal_at(position)))
            .collect();
        let mut stance_field: Vec<Sym> = Vec::new();
        for (_, rune) in spec.root.runes.iter() {
            for (stance, _) in rune.stances.iter() {
                if !stance_field.contains(stance) {
                    stance_field.push(*stance);
                }
            }
        }
        let stance_ordinals: HashMap<Sym, Ordinal> = stance_field
            .iter()
            .enumerate()
            .map(|(position, name)| (*name, ordinal_at(position)))
            .collect();
        let declared: Vec<Sym> = registry.heights.iter().map(|(height, _)| *height).collect();
        let mut entry_heights = declared.clone();
        gather_heights(&mut entry_heights, &spec.root.runes, true);
        let mut junction_heights = declared;
        gather_heights(&mut junction_heights, &spec.root.runes, false);
        Self {
            ids,
            vocab,
            runes,
            rune_index,
            rune_field,
            rune_ordinals,
            #[cfg(test)]
            stance_field,
            stance_ordinals,
            entry_heights,
            junction_heights,
            heights: registry
                .heights
                .iter()
                .map(|(height, y)| (*height, *y))
                .collect(),
            unjoined,
            families: registry
                .families
                .iter()
                .map(|(family, _)| *family)
                .collect(),
            predicate_classes: registry
                .predicate_classes
                .iter()
                .map(|(name, members)| (*name, members.iter().copied().collect()))
                .collect(),
            group_owner,
            derivation,
            boundary_tokens: registry
                .boundary_tokens
                .iter()
                .enumerate()
                .map(|(position, (name, _))| {
                    (
                        *name,
                        u32::try_from(position)
                            .expect("a registry declares far fewer than four billion tokens"),
                    )
                })
                .collect(),
            empty: BTreeSet::new(),
            spec,
        }
    }

    /// The dump this index was built over, for the emitter and for anything that wants the model directly.
    pub fn spec(&self) -> &Spec {
        &self.spec
    }

    /// The resolved spec, the Rust form of `spec_load`'s output.
    pub fn root(&self) -> &ResolvedSpec {
        &self.spec.root
    }

    /// The index of the spec the letters are written in: for the every-set spec's index the one it was derived from, and for any other index itself.
    pub fn original(&self) -> &SpecIndex {
        self.derivation
            .as_ref()
            .map_or(self, |derivation| &derivation.original)
    }

    /// Whether this is the index of a spec [`SpecIndex::every_set`] derived.
    pub fn is_every_set(&self) -> bool {
        self.derivation.is_some()
    }

    /// The copy a rune's name stands for, or `None` for a rune no set renames, which is every rune outside the every-set spec.
    pub fn copy(&self, rune: Sym) -> Option<&Copy> {
        self.derivation.as_ref()?.copies.get(&rune)
    }

    /// The letter a rune's name stands for: for a marker copy the rune it copies, and any other rune itself.
    pub fn bare(&self, rune: Sym) -> Sym {
        self.copy(rune).map_or(rune, |copy| copy.bare)
    }

    /// Every rune whose bare rune is `rune`, in declaration order: `rune` itself alone when no set renames it.
    pub fn copies(&self, rune: Sym) -> Vec<Sym> {
        if self.derivation.is_none() {
            return vec![rune];
        }
        self.runes()
            .iter()
            .map(|(name, _)| *name)
            .filter(|name| self.bare(*name) == rune)
            .collect()
    }

    /// A settled record as the font holds it: a settled glyph's name keeps no set, so a marker copy's cell is its bare rune's. Every condition on a left slot names all of a letter's copies or none ([`crate::every_set`]), so the window after it settles the same from either.
    pub fn collapsed<'s>(&self, settled: &'s Settled) -> Cow<'s, Settled> {
        let bare = self.bare(settled.cell.rune);
        if bare == settled.cell.rune {
            return Cow::Borrowed(settled);
        }
        let mut settled = settled.clone();
        settled.cell.rune = bare;
        Cow::Owned(settled)
    }

    /// The script-wide vocabulary the runes are read against.
    pub fn registry(&self) -> &ScriptRegistry {
        &self.spec.root.registry
    }

    /// The closed vocabulary interned against this spec's pool.
    pub fn vocab(&self) -> &Vocab {
        &self.vocab
    }

    /// The text a symbol stands for.
    pub fn resolve(&self, symbol: Sym) -> &str {
        self.spec.symbols.resolve(symbol)
    }

    /// The symbol some text interns to, or `None` when this spec never mentioned it. A name absent from the pool cannot equal any authored value, so `None` also means the spec does not know the name.
    pub fn sym_of(&self, text: &str) -> Option<Sym> {
        self.ids.get(text).copied()
    }

    /// The modeled runes in declaration order.
    pub fn runes(&self) -> &Table<Rune> {
        &self.spec.root.runes
    }

    /// How many runes this spec models.
    pub fn rune_count(&self) -> usize {
        self.rune_index.len()
    }

    /// A rune's declaration position, or `None` when the name is not modeled.
    pub fn rune_position(&self, name: Sym) -> Option<u32> {
        self.runes.get(&name).copied()
    }

    /// One rune by name — `spec.runes.get(name)`.
    pub fn rune(&self, name: Sym) -> Option<&Rune> {
        self.rune_position(name)
            .map(|position| self.rune_at(position))
    }

    /// One rune by declaration position.
    pub fn rune_at(&self, position: u32) -> &Rune {
        let (name, rune) = self.rune_entry(position);
        journal(Read::Rune(*name));
        rune
    }

    /// One rune's name by declaration position.
    pub fn rune_name_at(&self, position: u32) -> Sym {
        self.rune_entry(position).0
    }

    /// Whether this spec models the rune: `name in spec.runes`, the check that guards every letter-token read.
    pub fn is_modeled(&self, name: Sym) -> bool {
        self.runes.contains_key(&name)
    }

    /// Whether a record or an entry scope can settle this rune one way after one kind of boundary and another way after another: a left condition that names the edge of the text, the space or the namer dot, itself or under an `except`, or a `word:`, since a namer dot breaks no word. Two kinds of record read the token on the rune's left when it settles: its own, and a `resolve:` that another rune holds against one of its prefers, since a resolve's `when:` reads the first letter of the two whichever holds it (`Engine::apply_resolution`). So where this is false the raw letter settles alike after all three. The ZWNJ is left out, because a raw letter never follows one: its lock output does.
    pub fn tells_left_boundaries_apart(&self, name: Sym) -> bool {
        let kinds = [TokenKind::Edge, TokenKind::Space, TokenKind::NamerDot]
            .map(|kind| self.vocab.kind(kind));
        fn names(condition: &Condition, kinds: &[Sym; 3]) -> bool {
            condition
                .is_token
                .is_some_and(|token| kinds.contains(&token))
                || condition.except_.iter().any(|under| names(under, kinds))
        }
        let tells = |when: &When| {
            when.word.is_some() || when.left.as_ref().is_some_and(|left| names(left, &kinds))
        };
        let Some(rune) = self.rune(name) else {
            return false;
        };
        let policy = &rune.policy;
        [
            &policy.refuse,
            &policy.prefer,
            &policy.extend,
            &policy.contract,
            &policy.resolve,
        ]
        .into_iter()
        .flatten()
        .any(|record| tells(&record.when))
            || rune.stances.iter().any(|(_, stance)| {
                let surface = &stance.surface;
                surface
                    .entries
                    .iter()
                    .flat_map(|(_, row)| &row.scope)
                    .any(|scope| names(scope, &kinds))
                    || surface
                        .unlocks
                        .iter()
                        .filter_map(|unlock| unlock.when.as_ref())
                        .any(tells)
            })
            || self.runes().iter().any(|(holder, other)| {
                self.bare(*holder) != self.bare(name)
                    && other.policy.resolve.iter().any(|record| {
                        record.against.is_some_and(|(target, _)| target == name)
                            && tells(&record.when)
                    })
            })
    }

    /// A rune's ordinal in the rune field of a memo key — a modeled rune's declaration position counted from one, an unmodeled family's position past the modeled runes — or `None` for a name the registry knows no family by.
    pub fn rune_ordinal(&self, name: Sym) -> Option<Ordinal> {
        self.rune_ordinals.get(&name).copied()
    }

    /// The family name one rune-field ordinal stands for.
    pub fn rune_at_ordinal(&self, ordinal: Ordinal) -> Sym {
        self.rune_field[usize::from(ordinal.get()) - 1]
    }

    /// The letter token for a registered family, carrying its rune-field ordinal, or `None` for a name that is no family. Outside tests, this is the only place a letter token is created, and every memo key stores the ordinal it carries.
    pub fn letter(&self, name: Sym) -> Option<RightToken> {
        self.rune_ordinal(name)
            .map(|ordinal| RightToken::of_letter(name, ordinal))
    }

    /// A stance name's ordinal in the stance field of a memo key, or `None` for a name no rune declares a stance by. Nothing is journaled, because the set of stance names is spec structure and not one rune's content.
    pub fn stance_ordinal(&self, stance: Sym) -> Option<Ordinal> {
        self.stance_ordinals.get(&stance).copied()
    }

    /// The stance name one stance-field ordinal stands for.
    #[cfg(test)]
    pub fn stance_at_ordinal(&self, ordinal: Ordinal) -> Sym {
        self.stance_field[usize::from(ordinal.get()) - 1]
    }

    /// A height's ordinal in the entry field of a memo key, or `None` for a symbol no entry field ever holds.
    pub fn entry_ordinal(&self, height: Sym) -> Option<Ordinal> {
        height_ordinal(&self.entry_heights, height)
    }

    /// The height one entry-field ordinal stands for.
    #[cfg(test)]
    pub fn entry_at_ordinal(&self, ordinal: Ordinal) -> Sym {
        self.entry_heights[usize::from(ordinal.get()) - 1]
    }

    /// A height's ordinal in the junction field of a memo key, or `None` for a symbol no junction field ever holds.
    pub fn junction_ordinal(&self, height: Sym) -> Option<Ordinal> {
        height_ordinal(&self.junction_heights, height)
    }

    /// The height one junction-field ordinal stands for.
    #[cfg(test)]
    pub fn junction_at_ordinal(&self, ordinal: Ordinal) -> Sym {
        self.junction_heights[usize::from(ordinal.get()) - 1]
    }

    /// One stance's identity, or `None` when the rune or the stance is absent.
    pub fn stance_id(&self, rune: Sym, stance: Sym) -> Option<StanceId> {
        let position = self.rune_position(rune)?;
        journal(Read::Rune(rune));
        let stance_position = *self.rune_index[position as usize].stances.get(&stance)?;
        Some(StanceId::new(position, stance_position))
    }

    /// One stance by identity.
    pub fn stance(&self, id: StanceId) -> &Stance {
        journal(Read::Rune(self.rune_name_at(id.rune)));
        &self.stance_entry(id).1
    }

    /// One stance's name by identity.
    pub fn stance_name(&self, id: StanceId) -> Sym {
        journal(Read::Rune(self.rune_name_at(id.rune)));
        self.stance_entry(id).0
    }

    /// How many stances a rune declares.
    pub fn stance_count(&self, position: u32) -> usize {
        journal(Read::Rune(self.rune_name_at(position)));
        self.rune_index[position as usize].order_index.len()
    }

    /// The stance's rank in its rune's declared order, which the `Order` ranking stage reads after the yielding prefers. Computed when the index is built.
    ///
    /// The order list is `policy.order` when it is non-empty and declaration order otherwise, then every stance the list omits is appended in declaration order, and each stance's index is its first position in that list. A name in `policy.order` that is not a stance still takes a position, so each stance after it gets an index one higher than a count of stances alone would give.
    pub fn order_index(&self, id: StanceId) -> usize {
        journal(Read::Rune(self.rune_name_at(id.rune)));
        self.rune_index[id.rune as usize].order_index[id.stance as usize]
    }

    /// The stance a rune defaults to, `model.Rune.default_stance`: the first name in `policy.order`, or the first declared stance when there is no order. Like the Python property, it returns `policy.order[0]` even when that name is not a stance.
    pub fn default_stance(&self, rune: Sym) -> Option<Sym> {
        let rune = self.rune(rune)?;
        rune.policy
            .order
            .first()
            .copied()
            .or_else(|| rune.stances.iter().next().map(|(name, _)| *name))
    }

    /// One entry row with its declaration position — `stance.surface.entries.get(height)`, plus the index the enumeration numbers rows by.
    pub fn entry_row(&self, id: StanceId, height: Sym) -> Option<(usize, &SurfaceRow)> {
        let position = *self.rows(id).entries.get(&height)?;
        Some((position, row_at(&self.stance(id).surface.entries, position)))
    }

    /// One exit row with its declaration position — `stance.surface.exits.get(height)`, plus the exit index the final tiebreak reads last.
    pub fn exit_row(&self, id: StanceId, height: Sym) -> Option<(usize, &SurfaceRow)> {
        let position = *self.rows(id).exits.get(&height)?;
        Some((position, row_at(&self.stance(id).surface.exits, position)))
    }

    /// Whether the stance declares an exit at this height: `height in stance.surface.exits`. An unlock exit counts only at a height the stance does not declare.
    pub fn declares_exit(&self, id: StanceId, height: Sym) -> bool {
        journal(Read::Rune(self.rune_name_at(id.rune)));
        self.rows(id).exits.contains_key(&height)
    }

    /// A height's glyph-space y, `registry.y_of`. `None` for a height the registry does not declare, where Python raises `KeyError`.
    pub fn y_of(&self, height: Sym) -> Option<i64> {
        self.heights.get(&height).copied()
    }

    /// The state symbol a `cells:` row uses for this height's unjoined exit: the height's text plus [`UNJOINED_SUFFIX`]. Every registry height has one interned at build time. For any other height this looks the text up in the pool, and `None` then means no authored row names it.
    pub fn unjoined_state(&self, height: Sym) -> Option<Sym> {
        if let Some(state) = self.unjoined.get(&height) {
            return Some(*state);
        }
        self.sym_of(&format!("{}{UNJOINED_SUFFIX}", self.resolve(height)))
    }

    /// Every family the registry declares, modeled or not. The specificity order subtracts a family-only `except:` from this set when its condition has no family axis of its own.
    pub fn families(&self) -> &BTreeSet<Sym> {
        &self.families
    }

    /// One boundary token's registry record.
    pub fn boundary_token(&self, name: Sym) -> Option<&BoundaryToken> {
        let position = *self.boundary_tokens.get(&name)?;
        self.registry()
            .boundary_tokens
            .iter()
            .nth(position as usize)
            .map(|(_, token)| token)
    }

    /// One registry predicate class's resolved membership.
    pub fn predicate_class(&self, name: Sym) -> Option<&BTreeSet<Sym>> {
        let members = self.predicate_classes.get(&name)?;
        journal(Read::Class(name));
        Some(members)
    }

    /// One rune's local group membership.
    pub fn rune_group(&self, rune: Sym, name: Sym) -> Option<&BTreeSet<Sym>> {
        let position = self.rune_position(rune)?;
        journal(Read::Rune(rune));
        self.rune_index[position as usize].groups.get(&name)
    }

    /// Resolve a `class:` reference to family names: registry predicate classes first, then the owning rune's local groups, then the group of that name on the first rune in declaration order that declares one.
    ///
    /// An unresolvable name is a spec defect, not a settlement outcome. `spec_load` rejects a dangling class reference, so this cannot happen on a spec the pipeline built. It is returned as [`SettleError::Plain`] because the kernel's callers already handle that variant.
    pub fn class_members(
        &self,
        name: Sym,
        owner: Option<Sym>,
    ) -> Result<&BTreeSet<Sym>, SettleError> {
        if let Some(members) = self.predicate_classes.get(&name) {
            journal(Read::Class(name));
            return Ok(members);
        }
        if let Some(owner) = owner
            && let Some(position) = self.rune_position(owner)
            && let Some(members) = self.rune_index[position as usize].groups.get(&name)
        {
            journal(Read::Rune(owner));
            return Ok(members);
        }
        if let Some(position) = self.group_owner.get(&name) {
            journal(Read::Rune(self.rune_name_at(*position)));
            return Ok(&self.rune_index[*position as usize].groups[&name]);
        }
        Err(SettleError::Plain(format!(
            "unknown class or group: '{}'",
            self.resolve(name)
        )))
    }

    /// Every stroke a rune offers on a selectable entry row, across its stances — the set a right-side `stroke:` condition tests membership in. An unmodeled rune has none rather than raising, because a condition may name one.
    pub fn entry_strokes(&self, rune: Sym) -> &BTreeSet<Sym> {
        match self.rune_position(rune) {
            Some(position) => {
                journal(Read::Rune(rune));
                &self.rune_index[position as usize].entry_strokes
            }
            None => &self.empty,
        }
    }

    /// Whether a cell of this rune settled after a ZWNJ carries the `locked` adjustment, which removes its entry: some stance has a selectable declared entry row, or some stance has an entry unlock. Feature-blind. The ZWNJ lock itself replaces every rune after a ZWNJ, with or without an entry, and a rune with no entry settles from its lock output to its ordinary cells. An unmodeled rune returns `false`; every call site checks first.
    pub fn is_entry_bearing(&self, rune: Sym) -> bool {
        self.rune_position(rune).is_some_and(|position| {
            journal(Read::Rune(rune));
            self.rune_index[position as usize].entry_bearing
        })
    }

    fn rune_entry(&self, position: u32) -> &(Sym, Rune) {
        self.spec
            .root
            .runes
            .iter()
            .nth(position as usize)
            .expect("a rune position comes from this index and is in range")
    }

    fn stance_entry(&self, id: StanceId) -> &(Sym, Stance) {
        self.rune_at(id.rune)
            .stances
            .iter()
            .nth(id.stance as usize)
            .expect("a stance position comes from this index and is in range")
    }

    fn rows(&self, id: StanceId) -> &StanceIndex {
        &self.rune_index[id.rune as usize].rows[id.stance as usize]
    }
}

fn row_at(rows: &Table<SurfaceRow>, position: usize) -> &SurfaceRow {
    rows.iter()
        .nth(position)
        .map(|(_, row)| row)
        .expect("a row position comes from this index and is in range")
}

fn row_index(stance: &Stance) -> StanceIndex {
    StanceIndex {
        entries: stance
            .surface
            .entries
            .iter()
            .enumerate()
            .map(|(position, (height, _))| (*height, position))
            .collect(),
        exits: stance
            .surface
            .exits
            .iter()
            .enumerate()
            .map(|(position, (height, _))| (*height, position))
            .collect(),
    }
}

fn order_indices(rune: &Rune) -> Vec<usize> {
    let mut order: Vec<Sym> = if rune.policy.order.is_empty() {
        rune.stances.iter().map(|(name, _)| *name).collect()
    } else {
        rune.policy.order.clone()
    };
    for (name, _) in rune.stances.iter() {
        if !order.contains(name) {
            order.push(*name);
        }
    }
    rune.stances
        .iter()
        .map(|(name, _)| {
            order
                .iter()
                .position(|held| held == name)
                .expect("every stance is either named in the order or appended to it")
        })
        .collect()
}

fn entry_strokes_of(rune: &Rune) -> BTreeSet<Sym> {
    let mut strokes = BTreeSet::new();
    for (_, stance) in rune.stances.iter() {
        for (_, row) in stance.surface.entries.iter() {
            if row.selectable
                && let Some(stroke) = row.stroke
            {
                strokes.insert(stroke);
            }
        }
    }
    strokes
}

fn entry_bearing_of(rune: &Rune) -> bool {
    rune.stances.iter().any(|(_, stance)| {
        stance.surface.entries.iter().any(|(_, row)| row.selectable)
            || stance
                .surface
                .unlocks
                .iter()
                .any(|unlock| unlock.entry.is_some())
    })
}

/// Hand-authored `ams-spec/1` dumps for the settlement modules' tests, and the two specs they share.
///
/// Ingest is strict, so a test dump must write every field `model.py` declares. The builders here start from each record with every field at its default and take only the fields a test sets. The other modules' tests reach them as `crate::index::fixtures`.
///
/// The integration tests in `tests/` link the library without `cfg(test)`, so they reach these builders through the `fixtures` feature. Only this crate's dev-dependency on itself enables that feature, so a release build compiles none of it.
#[cfg(any(test, feature = "fixtures"))]
#[doc(hidden)]
pub mod fixtures {
    use super::SpecIndex;
    use crate::model::{PolicyRecord, Sym};
    use crate::parse::parse_spec;

    const EMPTY_WHEN: &str = r#"{"left":null,"right":null,"self_entry":null,"self_exit":null,"word":null,"feature":null}"#;
    const EMPTY_POLICY: &str = r#"{"order":[],"refuse":[],"prefer":[],"extend":[],"contract":[],"resolve":[],"groups":{}}"#;
    const EMPTY_SURFACE: &str = r#"{"entries":{},"exits":{},"pairings":{"never":[],"only":null},"cells":[],"unlocks":[],"require":[]}"#;
    const EMPTY_BITMAP: &str = r#"{"rows":[],"y_offset":0}"#;

    const CONDITION: &[(&str, &str)] = &[
        ("family", "[]"),
        ("klass", "[]"),
        ("stance", "[]"),
        ("joined_at", "null"),
        ("stroke", "null"),
        ("is_token", "null"),
        ("except_", "[]"),
        ("then", "null"),
    ];
    const WHEN: &[(&str, &str)] = &[
        ("left", "null"),
        ("right", "null"),
        ("self_entry", "null"),
        ("self_exit", "null"),
        ("word", "null"),
        ("feature", "null"),
    ];
    const RECORD: &[(&str, &str)] = &[
        ("kind", "\"extend\""),
        ("when", EMPTY_WHEN),
        ("id", "null"),
        ("stance", "null"),
        ("entry", "null"),
        ("exit", "null"),
        ("cell", "null"),
        ("over", "null"),
        ("mode", "null"),
        ("by", "null"),
        ("ok", "null"),
        ("bind", "null"),
        ("trim", "null"),
        ("split", "null"),
        ("against", "null"),
        ("pick", "null"),
        ("why", "null"),
        ("provenance", "null"),
    ];
    const POLICY: &[(&str, &str)] = &[
        ("order", "[]"),
        ("refuse", "[]"),
        ("prefer", "[]"),
        ("extend", "[]"),
        ("contract", "[]"),
        ("resolve", "[]"),
        ("groups", "{}"),
    ];
    const ROW: &[(&str, &str)] = &[
        ("height", "\"baseline\""),
        ("x", "0"),
        ("stroke", "null"),
        ("joined", "null"),
        ("joined_x", "null"),
        ("unjoined", "null"),
        ("stub", "null"),
        ("scope", "[]"),
        ("selectable", "true"),
        ("ink_y", "null"),
        ("x_off_convention", "false"),
        ("provenance", "null"),
    ];
    const SURFACE: &[(&str, &str)] = &[
        ("entries", "{}"),
        ("exits", "{}"),
        ("pairings", r#"{"never":[],"only":null}"#),
        ("cells", "[]"),
        ("unlocks", "[]"),
        ("require", "[]"),
    ];
    const STANCE: &[(&str, &str)] = &[
        ("name", "\"half\""),
        ("motion", "\"flat\""),
        ("traits", "[]"),
        ("bitmap", EMPTY_BITMAP),
        ("bitmaps", "{}"),
        ("surface", EMPTY_SURFACE),
    ];
    const RUNE: &[(&str, &str)] = &[
        ("name", "\"qsX\""),
        ("codepoint", "null"),
        ("sequence", "null"),
        ("ductus", "{}"),
        ("notes", "null"),
        ("mono", "null"),
        ("stances", "{}"),
        ("policy", EMPTY_POLICY),
    ];
    const REGISTRY: &[(&str, &str)] = &[
        ("heights", "{}"),
        ("boundary_tokens", "{}"),
        ("features", "{}"),
        ("interactions", "[]"),
        ("predicate_classes", "{}"),
        ("families", "{}"),
    ];

    /// One record's JSON: every field its dataclass declares, in declaration order, with the first override of a field winning. An override naming an undeclared field panics, so a typo in a test does not produce a dump the parser rejects for an unrelated reason.
    fn object(declared: &[(&str, &str)], overrides: &[(&str, &str)]) -> String {
        for (key, _) in overrides {
            assert!(
                declared.iter().any(|(field, _)| field == key),
                "no such field: {key}"
            );
        }
        let mut out = String::from("{");
        for (field, default) in declared {
            if out.len() > 1 {
                out.push(',');
            }
            let value = overrides
                .iter()
                .find(|(key, _)| key == field)
                .map_or(*default, |(_, value)| *value);
            out.push_str(&format!("\"{field}\":{value}"));
        }
        out.push('}');
        out
    }

    pub fn condition(overrides: &[(&str, &str)]) -> String {
        object(CONDITION, overrides)
    }

    pub fn when(overrides: &[(&str, &str)]) -> String {
        object(WHEN, overrides)
    }

    pub fn record(overrides: &[(&str, &str)]) -> String {
        object(RECORD, overrides)
    }

    pub fn policy(overrides: &[(&str, &str)]) -> String {
        object(POLICY, overrides)
    }

    pub fn row(height: &str, overrides: &[(&str, &str)]) -> String {
        let named = quote(height);
        let mut fields = vec![("height", named.as_str())];
        fields.extend_from_slice(overrides);
        object(ROW, &fields)
    }

    pub fn surface(overrides: &[(&str, &str)]) -> String {
        object(SURFACE, overrides)
    }

    pub fn stance(name: &str, overrides: &[(&str, &str)]) -> String {
        let named = quote(name);
        let mut fields = vec![("name", named.as_str())];
        fields.extend_from_slice(overrides);
        object(STANCE, &fields)
    }

    pub fn rune(name: &str, overrides: &[(&str, &str)]) -> String {
        let named = quote(name);
        let mut fields = vec![("name", named.as_str())];
        fields.extend_from_slice(overrides);
        object(RUNE, &fields)
    }

    pub fn registry(overrides: &[(&str, &str)]) -> String {
        object(REGISTRY, overrides)
    }

    /// A whole dump around a runes mapping and a registry.
    pub fn dump(runes: &str, registry: &str) -> String {
        format!(r#"{{"format":"ams-spec/1","runes":{runes},"registry":{registry}}}"#)
    }

    /// A JSON object with the given keys and raw values.
    pub fn map(entries: &[(&str, &str)]) -> String {
        let fields: Vec<String> = entries
            .iter()
            .map(|(key, value)| format!("\"{key}\":{value}"))
            .collect();
        format!("{{{}}}", fields.join(","))
    }

    /// A JSON array over raw values.
    pub fn seq(items: &[&str]) -> String {
        format!("[{}]", items.join(","))
    }

    /// A JSON array of strings.
    pub fn names(items: &[&str]) -> String {
        let quoted: Vec<String> = items.iter().map(|item| quote(item)).collect();
        format!("[{}]", quoted.join(","))
    }

    /// One JSON string. The fixtures use only plain names, so they need no escaping beyond the quotes.
    pub fn quote(value: &str) -> String {
        format!("\"{value}\"")
    }

    /// The index one dump builds. Panics if the parser rejects the dump, since that means the test itself is broken.
    pub fn index_of(text: &str) -> SpecIndex {
        SpecIndex::new(parse_spec(text).expect("a fixture dump parses"))
    }

    /// One name's symbol, panicking when the fixture never mentioned it.
    pub fn sym(index: &SpecIndex, text: &str) -> Sym {
        index
            .sym_of(text)
            .unwrap_or_else(|| panic!("the fixture mentions {text}"))
    }

    /// One modeled rune's letter token, panicking when the fixture does not model it.
    pub fn letter(index: &SpecIndex, text: &str) -> crate::types::RightToken {
        index
            .letter(sym(index, text))
            .unwrap_or_else(|| panic!("the fixture models {text}"))
    }

    /// The `extend` record a fixture gave this id, panicking when there is none.
    pub fn extend<'a>(index: &'a SpecIndex, rune: &str, id: &str) -> &'a PolicyRecord {
        by_id(index, rune, id, |policy| &policy.extend)
    }

    /// The `contract` record a fixture gave this id.
    pub fn contract<'a>(index: &'a SpecIndex, rune: &str, id: &str) -> &'a PolicyRecord {
        by_id(index, rune, id, |policy| &policy.contract)
    }

    fn by_id<'a>(
        index: &'a SpecIndex,
        rune: &str,
        id: &str,
        list: impl Fn(&'a crate::model::Policy) -> &'a [PolicyRecord],
    ) -> &'a PolicyRecord {
        let wanted = sym(index, id);
        let rune = index
            .rune(sym(index, rune))
            .expect("the fixture models the rune");
        list(&rune.policy)
            .iter()
            .find(|record| record.id == Some(wanted))
            .unwrap_or_else(|| panic!("the fixture declares a record with id {id}"))
    }

    /// The small four-family spec the vocabulary and lookup tests read.
    ///
    /// `qsPea` is the plain case: one stance, a selectable baseline entry, an x-height exit. `qsTea` has two stances declared `half` then `full` under a `policy.order` of `["ghost", "full"]`, so the order index must count the position of a name that is not a stance. Its entry rows have one selectable stroke and one unselectable one, and it declares a `pulled-back` sibling bitmap and a refusal with provenance. `qsMay` is entry-bearing only through an unlock. `qsIt` has no entry at all and declares the two local groups the class resolution order is tested against, one of which has the same name as a registry predicate class.
    pub fn mini() -> SpecIndex {
        index_of(&mini_dump())
    }

    /// [`mini`] as the dump text it is built from, for the tests that need a spec on disk rather than an index in hand.
    pub fn mini_dump() -> String {
        let pea_stance = stance(
            "half",
            &[(
                "surface",
                &surface(&[
                    ("entries", &map(&[("baseline", &row("baseline", &[]))])),
                    ("exits", &map(&[("x-height", &row("x-height", &[]))])),
                ]),
            )],
        );
        let tea_half = stance(
            "half",
            &[
                ("bitmaps", &map(&[("pulled-back", EMPTY_BITMAP)])),
                (
                    "surface",
                    &surface(&[
                        (
                            "entries",
                            &map(&[
                                (
                                    "baseline",
                                    &row("baseline", &[("stroke", "\"horizontal\"")]),
                                ),
                                (
                                    "x-height",
                                    &row(
                                        "x-height",
                                        &[("stroke", "\"rising\""), ("selectable", "false")],
                                    ),
                                ),
                            ]),
                        ),
                        (
                            "exits",
                            &map(&[
                                ("x-height", &row("x-height", &[])),
                                (
                                    "baseline",
                                    &row("baseline", &[("unjoined", "\"pulled-back\"")]),
                                ),
                            ]),
                        ),
                    ]),
                ),
            ],
        );
        let tea_full = stance("full", &[]);
        let may_bare = stance(
            "bare",
            &[(
                "surface",
                &surface(&[("exits", &map(&[("baseline", &row("baseline", &[]))]))]),
            )],
        );
        let may_alt = stance(
            "alt",
            &[(
                "surface",
                &surface(&[
                    (
                        "entries",
                        &map(&[("x-height", &row("x-height", &[("selectable", "false")]))]),
                    ),
                    (
                        "unlocks",
                        &seq(&[
                            r#"{"feature":"ss03","entry":"x-height","exit":null,"pairing":null,"when":null,"why":null,"provenance":["qsMay.yaml","stances.alt.unlocks[0]"]}"#,
                        ]),
                    ),
                ]),
            )],
        );
        let it_solo = stance("solo", &[]);
        let runes = map(&[
            (
                "qsPea",
                &rune("qsPea", &[("stances", &map(&[("half", &pea_stance)]))]),
            ),
            (
                "qsTea",
                &rune(
                    "qsTea",
                    &[
                        ("stances", &map(&[("half", &tea_half), ("full", &tea_full)])),
                        (
                            "policy",
                            &policy(&[
                                ("order", &names(&["ghost", "full"])),
                                (
                                    "refuse",
                                    &seq(&[&record(&[
                                        ("kind", "\"refuse\""),
                                        ("provenance", &names(&["qsTea.yaml", "policy.refuse[0]"])),
                                    ])]),
                                ),
                            ]),
                        ),
                    ],
                ),
            ),
            (
                "qsMay",
                &rune(
                    "qsMay",
                    &[("stances", &map(&[("bare", &may_bare), ("alt", &may_alt)]))],
                ),
            ),
            (
                "qsIt",
                &rune(
                    "qsIt",
                    &[
                        ("stances", &map(&[("solo", &it_solo)])),
                        (
                            "policy",
                            &policy(&[(
                                "groups",
                                &map(&[
                                    (
                                        "utter-both-sides-baseline-vetoes",
                                        &names(&["qsMay", "qsPea"]),
                                    ),
                                    ("halves-that-exit-at-x-height", &names(&["qsMay"])),
                                ]),
                            )]),
                        ),
                    ],
                ),
            ),
        ]);
        dump(&runes, &four_family_registry())
    }

    /// The spec the kern stage's break collection is tested over ([`crate::kern_breaks`]): three letters with code points in this order, `qsIt` (one stance, `sole`), `qsNo` (`loop`) and `qsTea` (`full`), a registry with the space, the ZWNJ and the namer dot as boundary tokens, the `ss03` capability set and two sets the registry marks as isolated overlays, `ss12` and `ss10` in that order, and the predicate class `shorts` holding `qsIt` alone. With `codepoints` false the runes carry none, so no letter can settle beside a ZWNJ.
    pub fn kern_dump(codepoints: bool) -> String {
        let letter = |name: &str, codepoint: &str, stance_name: &str| {
            rune(
                name,
                &[
                    ("codepoint", if codepoints { codepoint } else { "null" }),
                    ("stances", &map(&[(stance_name, &stance(stance_name, &[]))])),
                ],
            )
        };
        let runes = map(&[
            ("qsIt", &letter("qsIt", "58992", "sole")),
            ("qsNo", &letter("qsNo", "58982", "loop")),
            ("qsTea", &letter("qsTea", "58962", "full")),
        ]);
        let registry = registry(&[
            ("heights", &map(&[("baseline", "0"), ("x-height", "5")])),
            (
                "boundary_tokens",
                &map(&[
                    ("space", r#"{"codepoint":32,"splits_runs":true}"#),
                    ("zwnj", r#"{"codepoint":8204,"splits_runs":false}"#),
                    ("namer-dot", r#"{"codepoint":183,"splits_runs":false}"#),
                ]),
            ),
            (
                "features",
                &map(&[
                    (
                        "ss03",
                        r#"{"kind":"capability","description":"","overlay":null}"#,
                    ),
                    (
                        "ss12",
                        r#"{"kind":"taste","description":"","overlay":"isolated"}"#,
                    ),
                    (
                        "ss10",
                        r#"{"kind":"taste","description":"","overlay":"isolated"}"#,
                    ),
                ]),
            ),
            ("predicate_classes", &map(&[("shorts", &names(&["qsIt"]))])),
            (
                "families",
                &map(&[
                    ("qsIt", r#"{"codepoint":58992,"sequence":null}"#),
                    ("qsNo", r#"{"codepoint":58982,"sequence":null}"#),
                    ("qsTea", r#"{"codepoint":58962,"sequence":null}"#),
                ]),
            ),
        ]);
        dump(&runes, &registry)
    }

    /// The letters the fixture registries share, in registry form.
    const FOUR_FAMILIES: &[(&str, &str)] = &[
        ("qsPea", r#"{"codepoint":58960,"sequence":null}"#),
        ("qsTea", r#"{"codepoint":58962,"sequence":null}"#),
        ("qsMay", r#"{"codepoint":58981,"sequence":null}"#),
        ("qsIt", r#"{"codepoint":58992,"sequence":null}"#),
    ];

    /// The registry the fixture specs share: two heights, the four families, and the predicate class the specificity tests expand.
    pub fn four_family_registry() -> String {
        registry_over(FOUR_FAMILIES)
    }

    /// [`four_family_registry`] plus one ligature family, `qsPea_qsTea`, which has a sequence where a letter has a code point, and is an ordinary name everywhere an axis reads one.
    pub fn ligature_family_registry() -> String {
        let mut families = FOUR_FAMILIES.to_vec();
        families.push((
            "qsPea_qsTea",
            r#"{"codepoint":null,"sequence":["qsPea","qsTea"]}"#,
        ));
        registry_over(&families)
    }

    fn registry_over(families: &[(&str, &str)]) -> String {
        registry(&[
            ("heights", &map(&[("baseline", "0"), ("x-height", "5")])),
            (
                "boundary_tokens",
                &map(&[
                    ("space", r#"{"codepoint":32,"splits_runs":true}"#),
                    ("zwnj", r#"{"codepoint":8204,"splits_runs":false}"#),
                ]),
            ),
            (
                "predicate_classes",
                &map(&[("halves-that-exit-at-x-height", &names(&["qsPea", "qsTea"]))]),
            ),
            ("families", &map(families)),
        ])
    }

    /// The spec the ligature outgoing check is tested over ([`crate::ligature_outgoing`]), the crate's counterpart of `engine/test_ligature_outgoing_check.py`'s scenario: `qsPea`'s `stroke` exits at the x-height; `qsTea`, the trailing component, has one stance, `hook` ([`outgoing_tea_stance`] over `tea_surface`, its exit rows and unlocks), with the policy `tea_policy`; `qsMay`'s `bare` enters at the baseline; `qsIt`'s `both` enters at the baseline and the x-height; and the ligature `qsPea_qsTea` has the stances `ligature_stances` and the policy `ligature_policy`. The registry is [`ligature_family_registry`] with the capability set `ss03`.
    pub fn outgoing_dump(
        tea_surface: &[(&str, &str)],
        tea_policy: &str,
        ligature_stances: &str,
        ligature_policy: &str,
    ) -> String {
        let hook = outgoing_tea_stance("hook", tea_surface);
        outgoing_dump_over(
            &map(&[("hook", &hook)]),
            tea_policy,
            ligature_stances,
            ligature_policy,
        )
    }

    /// One stance of [`outgoing_dump`]'s `qsTea`: named `name`, entering at the x-height, with the other surface fields `tea_surface` gives.
    pub fn outgoing_tea_stance(name: &str, tea_surface: &[(&str, &str)]) -> String {
        let entries = map(&[("x-height", &row("x-height", &[]))]);
        let mut fields = vec![("entries", entries.as_str())];
        fields.extend_from_slice(tea_surface);
        stance(name, &[("surface", &surface(&fields))])
    }

    /// [`outgoing_dump`] with `qsTea`'s stances `tea_stances`, in their order.
    pub fn outgoing_dump_over(
        tea_stances: &str,
        tea_policy: &str,
        ligature_stances: &str,
        ligature_policy: &str,
    ) -> String {
        let pea = stance(
            "stroke",
            &[(
                "surface",
                &surface(&[("exits", &map(&[("x-height", &row("x-height", &[]))]))]),
            )],
        );
        let bare = stance(
            "bare",
            &[(
                "surface",
                &surface(&[("entries", &map(&[("baseline", &row("baseline", &[]))]))]),
            )],
        );
        let both = stance(
            "both",
            &[(
                "surface",
                &surface(&[(
                    "entries",
                    &map(&[
                        ("baseline", &row("baseline", &[])),
                        ("x-height", &row("x-height", &[])),
                    ]),
                )]),
            )],
        );
        let runes = map(&[
            (
                "qsPea",
                &rune("qsPea", &[("stances", &map(&[("stroke", &pea)]))]),
            ),
            (
                "qsTea",
                &rune("qsTea", &[("stances", tea_stances), ("policy", tea_policy)]),
            ),
            (
                "qsMay",
                &rune("qsMay", &[("stances", &map(&[("bare", &bare)]))]),
            ),
            (
                "qsIt",
                &rune("qsIt", &[("stances", &map(&[("both", &both)]))]),
            ),
            (
                "qsPea_qsTea",
                &rune(
                    "qsPea_qsTea",
                    &[
                        ("sequence", &names(&["qsPea", "qsTea"])),
                        ("stances", ligature_stances),
                        ("policy", ligature_policy),
                    ],
                ),
            ),
        ]);
        let registry = ligature_family_registry().replace(
            "\"features\":{}",
            r#""features":{"ss03":{"kind":"capability","description":"","overlay":null}}"#,
        );
        dump(&runes, &registry)
    }

    /// A spec in which one window is refused: `qsIt` has two stances, `solo` and `wide`, each exiting at the baseline, and two prefers with one condition, a following `qsMay`, demand one each, so `qsIt` before `qsMay`, which enters at the baseline, joins it either way and is E-AMBIGUOUS. The registry is [`four_family_registry`], which leaves `qsPea` and `qsTea` registered and unmodeled. With `ligature`, the spec also models `qsMay_qsIt`, the ligature of `qsMay` and `qsIt`, with one plain stance: `qsIt` offers the late-formation guard a junction toward a following `qsMay`, so the guard settles its trail, `qsIt`, before `qsMay`, and whether the ligature forms there is a question the guard cannot answer.
    pub fn ambiguous_dump(ligature: bool) -> String {
        let before_may = when(&[("right", &condition(&[("family", &names(&["qsMay"]))]))]);
        let prefer = |stance: &str, position: usize| {
            record(&[
                ("kind", "\"prefer\""),
                ("stance", &quote(stance)),
                ("when", &before_may),
                (
                    "provenance",
                    &names(&["qsIt.yaml", &format!("policy.prefer[{position}]")]),
                ),
            ])
        };
        let baseline = map(&[("baseline", &row("baseline", &[]))]);
        let exiting = |name: &str| stance(name, &[("surface", &surface(&[("exits", &baseline)]))]);
        let it = rune(
            "qsIt",
            &[
                (
                    "stances",
                    &map(&[("solo", &exiting("solo")), ("wide", &exiting("wide"))]),
                ),
                (
                    "policy",
                    &policy(&[("prefer", &seq(&[&prefer("solo", 0), &prefer("wide", 1)]))]),
                ),
            ],
        );
        let bare = stance("bare", &[("surface", &surface(&[("entries", &baseline)]))]);
        let may = rune("qsMay", &[("stances", &map(&[("bare", &bare)]))]);
        let joined = rune(
            "qsMay_qsIt",
            &[
                ("sequence", &names(&["qsMay", "qsIt"])),
                ("stances", &map(&[("joined", &stance("joined", &[]))])),
            ],
        );
        let mut runes = vec![("qsIt", it.as_str()), ("qsMay", may.as_str())];
        if ligature {
            runes.push(("qsMay_qsIt", joined.as_str()));
        }
        dump(&map(&runes), &four_family_registry())
    }

    /// A spec whose folded table holds a deep class at the third and at the fourth right slot. `qsTea` prefers its `full` stance where `qsMay qsMay` is followed by `qsIt` or `qsPea`, and where `qsMay qsMay qsMay` is, so the fixpoint mints the class of `qsIt` and `qsPea` at both slots and the class of `qsMay` and `qsTea` at the fourth, and the fold writes a `look3` rule and a `look4` rule over the first class's two members. The stances are plain ones over the mini fixture's families: `qsPea` enters at the baseline and exits at the x-height, `qsTea`'s `half` enters at the baseline and exits at either height and its `full` neither enters nor exits, `qsMay` exits at the baseline, and `qsIt` neither enters nor exits. The registry is [`four_family_registry`], so a walk's alphabet holds the space and the ZWNJ beside the four letters.
    pub fn deep_classes() -> SpecIndex {
        let side = |heights: &[&str]| -> String {
            let rows: Vec<String> = heights.iter().map(|height| row(height, &[])).collect();
            let entries: Vec<(&str, &str)> = heights
                .iter()
                .zip(&rows)
                .map(|(height, text)| (*height, text.as_str()))
                .collect();
            map(&entries)
        };
        let plain = |name: &str, entries: &[&str], exits: &[&str]| -> String {
            stance(
                name,
                &[(
                    "surface",
                    &surface(&[("entries", &side(entries)), ("exits", &side(exits))]),
                )],
            )
        };
        let prefer_full = |hops: &[&[&str]]| -> String {
            let chain = hops.iter().rev().fold(String::new(), |then, families| {
                let family = names(families);
                if then.is_empty() {
                    condition(&[("family", &family)])
                } else {
                    condition(&[("family", &family), ("then", &then)])
                }
            });
            record(&[
                ("kind", "\"prefer\""),
                ("stance", "\"full\""),
                ("when", &when(&[("right", &chain)])),
            ])
        };
        let (may, pair): (&[&str], &[&str]) = (&["qsMay"], &["qsIt", "qsPea"]);
        let third = prefer_full(&[may, may, pair]);
        let fourth = prefer_full(&[may, may, may, pair]);
        let runes = map(&[
            (
                "qsPea",
                &rune(
                    "qsPea",
                    &[(
                        "stances",
                        &map(&[("half", &plain("half", &["baseline"], &["x-height"]))]),
                    )],
                ),
            ),
            (
                "qsTea",
                &rune(
                    "qsTea",
                    &[
                        (
                            "stances",
                            &map(&[
                                (
                                    "half",
                                    &plain("half", &["baseline"], &["x-height", "baseline"]),
                                ),
                                ("full", &plain("full", &[], &[])),
                            ]),
                        ),
                        ("policy", &policy(&[("prefer", &seq(&[&third, &fourth]))])),
                    ],
                ),
            ),
            (
                "qsMay",
                &rune(
                    "qsMay",
                    &[(
                        "stances",
                        &map(&[("bare", &plain("bare", &[], &["baseline"]))]),
                    )],
                ),
            ),
            (
                "qsIt",
                &rune(
                    "qsIt",
                    &[("stances", &map(&[("solo", &plain("solo", &[], &[]))]))],
                ),
            ),
        ]);
        index_of(&dump(&runes, &four_family_registry()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{NONE_STATE, UNJOINED_SUFFIX};

    /// Which records and entry scopes tell the boundaries on a letter's left apart: a kind named on the left, itself or under an `except`, or a `word:`, in each kind of record, in an unlock, in an entry's scope and in a resolve another rune holds against the letter, and neither `is: boundary`, nor the ZWNJ, nor anything a right condition names.
    #[test]
    fn a_kind_named_on_the_left_or_a_word_tells_left_boundaries_apart() {
        let is = |kind: &str| fixtures::condition(&[("is_token", &format!("\"{kind}\""))]);
        let except = |inner: &str| fixtures::condition(&[("except_", &fixtures::seq(&[inner]))]);
        let conditions = [
            (is("namer-dot"), true),
            (is("space"), true),
            (is("edge"), true),
            (except(&is("namer-dot")), true),
            (except(&except(&is("space"))), true),
            (is("boundary"), false),
            (is("letter"), false),
            (is("zwnj"), false),
            (except(&is("boundary")), false),
        ];
        let mut whens = vec![
            (fixtures::when(&[]), false),
            (fixtures::when(&[("word", "\"initial\"")]), true),
            (fixtures::when(&[("right", &is("namer-dot"))]), false),
        ];
        for (condition, tells) in &conditions {
            whens.push((fixtures::when(&[("left", condition)]), *tells));
        }
        let tells = |policy: &str, surface: &[(&str, &str)]| {
            let stance = fixtures::stance("half", &[("surface", &fixtures::surface(surface))]);
            let stances = fixtures::map(&[("half", &stance)]);
            let pea = fixtures::rune("qsPea", &[("stances", &stances), ("policy", policy)]);
            let index = fixtures::index_of(&fixtures::dump(
                &fixtures::map(&[("qsPea", &pea)]),
                &fixtures::four_family_registry(),
            ));
            index.tells_left_boundaries_apart(fixtures::sym(&index, "qsPea"))
        };
        let plain = fixtures::policy(&[]);
        for (when, wanted) in &whens {
            for kind in ["refuse", "prefer", "extend", "contract", "resolve"] {
                let record = fixtures::record(&[("kind", &format!("\"{kind}\"")), ("when", when)]);
                let policy = fixtures::policy(&[(kind, &fixtures::seq(&[&record]))]);
                assert_eq!(tells(&policy, &[]), *wanted, "{kind}: {when}");
            }
            let unlock = format!(
                r#"{{"feature":"ss03","entry":null,"exit":"baseline","pairing":null,"when":{when},"why":null,"provenance":null}}"#
            );
            let unlocks = fixtures::seq(&[&unlock]);
            assert_eq!(tells(&plain, &[("unlocks", &unlocks)]), *wanted, "{when}");
        }
        for (condition, wanted) in &conditions {
            let scope = fixtures::seq(&[condition]);
            let row = fixtures::row("baseline", &[("scope", &scope)]);
            let rows = fixtures::map(&[("baseline", &row)]);
            let entries = tells(&plain, &[("entries", &rows)]);
            assert_eq!(entries, *wanted, "{condition}");
            assert!(!tells(&plain, &[("exits", &rows)]), "{condition}");
        }
        for (when, wanted) in &whens {
            let resolve = fixtures::record(&[
                ("kind", "\"resolve\""),
                ("against", r#"["qsPea",null]"#),
                ("when", when),
            ]);
            let policy = fixtures::policy(&[("resolve", &fixtures::seq(&[&resolve]))]);
            let index = fixtures::index_of(&fixtures::dump(
                &fixtures::map(&[
                    ("qsPea", &fixtures::rune("qsPea", &[])),
                    ("qsTea", &fixtures::rune("qsTea", &[("policy", &policy)])),
                    ("qsMay", &fixtures::rune("qsMay", &[])),
                ]),
                &fixtures::four_family_registry(),
            ));
            let of = |name: &str| index.tells_left_boundaries_apart(fixtures::sym(&index, name));
            assert_eq!(of("qsPea"), *wanted, "against qsPea: {when}");
            assert!(!of("qsMay"), "{when}");
        }
    }

    #[test]
    fn the_journal_drops_a_repeated_read_only_inside_a_recorded_span() {
        let index = fixtures::mini();
        let tea = Read::Rune(fixtures::sym(&index, "qsTea"));
        let pea = Read::Rune(fixtures::sym(&index, "qsPea"));
        journal_arm(true);
        journal(tea);
        journal(tea);
        let start = journal_len();
        journal(tea);
        journal(tea);
        journal(pea);
        journal(tea);
        journal_view(|reads| {
            assert_eq!(reads[..start], [tea]);
            assert_eq!(reads[start..], [tea, pea, tea]);
        });
        journal_truncate(start);
        journal(tea);
        journal_view(|reads| assert_eq!(reads[start..], [tea]));
        journal_clear();
        journal_arm(false);
        journal(tea);
        journal_view(|reads| assert!(reads.is_empty()));
    }

    #[test]
    fn a_rune_and_its_stances_are_found_by_name_in_declaration_order() {
        let index = fixtures::mini();
        let tea = fixtures::sym(&index, "qsTea");
        assert!(index.is_modeled(tea));
        assert_eq!(index.rune_count(), 4);
        assert_eq!(index.rune(tea).expect("qsTea is modeled").name, tea);
        let position = index.rune_position(tea).expect("qsTea has a position");
        assert_eq!(index.rune_name_at(position), tea);
        assert_eq!(index.stance_count(position), 2);
        let names: Vec<&str> = index
            .rune_at(position)
            .stances
            .iter()
            .map(|(name, _)| index.resolve(*name))
            .collect();
        assert_eq!(names, ["half", "full"]);
        let half = index
            .stance_id(tea, fixtures::sym(&index, "half"))
            .expect("qsTea declares half");
        assert_eq!(half, StanceId::new(position, 0));
        assert_eq!(index.resolve(index.stance_name(half)), "half");
        assert_eq!(index.resolve(index.stance(half).motion), "flat");
        assert_eq!(index.stance_id(tea, fixtures::sym(&index, "solo")), None);
        assert_eq!(index.rune(fixtures::sym(&index, "boundary")), None);
    }

    #[test]
    fn a_surface_row_carries_the_position_the_enumeration_numbers_it_by() {
        let index = fixtures::mini();
        let tea = fixtures::sym(&index, "qsTea");
        let half = index
            .stance_id(tea, fixtures::sym(&index, "half"))
            .expect("qsTea declares half");
        let baseline = fixtures::sym(&index, "baseline");
        let x_height = fixtures::sym(&index, "x-height");
        let (position, row) = index
            .entry_row(half, baseline)
            .expect("half enters at the baseline");
        assert_eq!(position, 0);
        assert!(row.selectable);
        assert_eq!(
            index.resolve(row.stroke.expect("the row names a stroke")),
            "horizontal"
        );
        let (position, row) = index
            .entry_row(half, x_height)
            .expect("half enters at the x-height too");
        assert_eq!(position, 1);
        assert!(!row.selectable);
        assert_eq!(
            index.exit_row(half, x_height).map(|(position, _)| position),
            Some(0)
        );
        assert_eq!(
            index.exit_row(half, baseline).map(|(position, _)| position),
            Some(1)
        );
        assert!(index.declares_exit(half, baseline));
        let top = index.sym_of("top");
        assert_eq!(top, None);
        let full = index
            .stance_id(tea, fixtures::sym(&index, "full"))
            .expect("qsTea declares full");
        assert_eq!(index.entry_row(full, baseline), None);
        assert!(!index.declares_exit(full, baseline));
    }

    #[test]
    fn the_order_index_keeps_the_position_a_name_that_is_not_a_stance_occupies() {
        let index = fixtures::mini();
        let tea = fixtures::sym(&index, "qsTea");
        let position = index.rune_position(tea).expect("qsTea has a position");
        // policy.order is ["ghost", "full"]: ghost takes position 0 without being a stance, full takes 1, and half is appended.
        assert_eq!(index.order_index(StanceId::new(position, 1)), 1);
        assert_eq!(index.order_index(StanceId::new(position, 0)), 2);
        assert_eq!(
            index.resolve(index.default_stance(tea).expect("qsTea has an order")),
            "ghost"
        );
    }

    #[test]
    fn a_rune_with_no_declared_order_ranks_its_stances_in_declaration_order() {
        let index = fixtures::mini();
        let may = fixtures::sym(&index, "qsMay");
        let position = index.rune_position(may).expect("qsMay has a position");
        assert_eq!(index.order_index(StanceId::new(position, 0)), 0);
        assert_eq!(index.order_index(StanceId::new(position, 1)), 1);
        assert_eq!(
            index.resolve(index.default_stance(may).expect("qsMay has stances")),
            "bare"
        );
    }

    #[test]
    fn a_class_resolves_registry_first_then_the_owner_then_any_rune() {
        let index = fixtures::mini();
        let halves = fixtures::sym(&index, "halves-that-exit-at-x-height");
        let vetoes = fixtures::sym(&index, "utter-both-sides-baseline-vetoes");
        let it = fixtures::sym(&index, "qsIt");
        let tea = fixtures::sym(&index, "qsTea");
        let pea = fixtures::sym(&index, "qsPea");
        let may = fixtures::sym(&index, "qsMay");
        // qsIt declares a group with the predicate class's own name; the registry still wins.
        let registry_members = index
            .class_members(halves, Some(it))
            .expect("the registry declares the class");
        assert_eq!(registry_members, &BTreeSet::from([pea, tea]));
        assert_eq!(
            index.rune_group(it, halves),
            Some(&BTreeSet::from([may])),
            "the shadowed group is still readable on its own rune"
        );
        // A group the owner declares resolves through the owner.
        assert_eq!(
            index
                .class_members(vetoes, Some(it))
                .expect("qsIt declares the group"),
            &BTreeSet::from([may, pea])
        );
        // And with no owner, or an owner that does not declare it, the scan over every rune finds it.
        assert_eq!(
            index
                .class_members(vetoes, None)
                .expect("some rune declares it"),
            &BTreeSet::from([may, pea])
        );
        assert_eq!(
            index
                .class_members(vetoes, Some(tea))
                .expect("some rune declares it"),
            &BTreeSet::from([may, pea])
        );
        assert_eq!(
            index.predicate_class(vetoes),
            None,
            "a rune-local group is not a registry class"
        );
    }

    #[test]
    fn an_unresolvable_class_names_itself_in_the_error() {
        let index = fixtures::mini();
        let stray = fixtures::sym(&index, "half");
        let error = index
            .class_members(stray, None)
            .expect_err("half is a stance, not a class");
        assert_eq!(error.message(), "unknown class or group: 'half'");
    }

    #[test]
    fn the_registry_answers_heights_families_and_boundary_tokens() {
        let index = fixtures::mini();
        let baseline = fixtures::sym(&index, "baseline");
        let x_height = fixtures::sym(&index, "x-height");
        assert_eq!(index.y_of(baseline), Some(0));
        assert_eq!(index.y_of(x_height), Some(5));
        assert_eq!(index.y_of(fixtures::sym(&index, "half")), None);
        let families: Vec<&str> = index
            .families()
            .iter()
            .map(|name| index.resolve(*name))
            .collect();
        assert_eq!(families.len(), 4);
        assert!(families.contains(&"qsMay"));
        let space = index
            .boundary_token(index.vocab().space)
            .expect("the registry declares a space");
        assert_eq!(space.codepoint, 32);
        assert!(space.splits_runs);
        let zwnj = index
            .boundary_token(index.vocab().zwnj)
            .expect("the registry declares a zwnj");
        assert!(!zwnj.splits_runs);
        assert_eq!(index.boundary_token(index.vocab().edge), None);
    }

    #[test]
    fn an_unjoined_state_is_the_height_plus_the_suffix() {
        let index = fixtures::mini();
        let baseline = fixtures::sym(&index, "baseline");
        let state = index
            .unjoined_state(baseline)
            .expect("every registry height has an unjoined state");
        assert_eq!(index.resolve(state), "baseline-unjoined");
        assert_eq!(
            index.resolve(state),
            format!("{}{UNJOINED_SUFFIX}", index.resolve(baseline))
        );
        assert_eq!(index.unjoined_state(fixtures::sym(&index, "half")), None);
    }

    #[test]
    fn the_vocabulary_is_interned_against_the_specs_own_pool() {
        let index = fixtures::mini();
        let vocab = index.vocab();
        // The dump mentions "space" and "zwnj" as boundary tokens, so the vocabulary must resolve to those same symbols instead of interning new ones.
        assert_eq!(Some(vocab.space), index.sym_of("space"));
        assert_eq!(Some(vocab.zwnj), index.sym_of("zwnj"));
        // Nothing in the dump says "live", and the vocabulary interned it anyway.
        assert_eq!(Some(vocab.live), index.sym_of("live"));
        assert_eq!(index.resolve(vocab.none), NONE_STATE);
        assert_eq!(index.sym_of("qsOoze"), None);
    }

    #[test]
    fn entry_bearing_reads_selectable_rows_and_entry_unlocks() {
        let index = fixtures::mini();
        assert!(
            index.is_entry_bearing(fixtures::sym(&index, "qsPea")),
            "a selectable declared entry bears an entry"
        );
        assert!(
            index.is_entry_bearing(fixtures::sym(&index, "qsMay")),
            "an entry unlock bears one even though no declared row is selectable"
        );
        assert!(
            !index.is_entry_bearing(fixtures::sym(&index, "qsIt")),
            "a rune with no entry surface at all bears none"
        );
        assert!(!index.is_entry_bearing(fixtures::sym(&index, "half")));
    }

    #[test]
    fn entry_strokes_gather_only_the_selectable_rows() {
        let index = fixtures::mini();
        let tea = fixtures::sym(&index, "qsTea");
        let strokes: Vec<&str> = index
            .entry_strokes(tea)
            .iter()
            .map(|stroke| index.resolve(*stroke))
            .collect();
        assert_eq!(
            strokes,
            ["horizontal"],
            "the unselectable rising row is not offered"
        );
        assert!(
            index
                .entry_strokes(fixtures::sym(&index, "qsIt"))
                .is_empty()
        );
        assert!(
            index
                .entry_strokes(fixtures::sym(&index, "half"))
                .is_empty()
        );
    }

    /// Each memo-key field's ordinals are injective over every symbol the field can hold (every registered family, every stance name a rune declares, every height the registry declares and the surfaces name), every ordinal maps back to its symbol, and a symbol outside the field's table has none.
    #[test]
    fn each_key_field_mints_an_injective_ordinal_that_reads_back() {
        let index = fixtures::mini();
        let mut rune_ordinals = BTreeSet::new();
        for (position, (name, _)) in index.runes().iter().enumerate() {
            let ordinal = index
                .rune_ordinal(*name)
                .expect("a modeled rune has an ordinal");
            assert_eq!(usize::from(ordinal.get()), position + 1);
            assert_eq!(index.rune_at_ordinal(ordinal), *name);
            assert_eq!(
                index.letter(*name),
                Some(RightToken::of_letter(*name, ordinal))
            );
            assert!(rune_ordinals.insert(ordinal));
        }
        assert_eq!(rune_ordinals.len(), index.rune_count());
        let mut stance_names = BTreeSet::new();
        let mut stance_ordinals = BTreeSet::new();
        for (_, rune) in index.runes() {
            for (stance, _) in rune.stances.iter() {
                let stance_ordinal = index
                    .stance_ordinal(*stance)
                    .expect("a declared stance has an ordinal");
                assert_eq!(index.stance_at_ordinal(stance_ordinal), *stance);
                stance_names.insert(*stance);
                stance_ordinals.insert(stance_ordinal);
            }
        }
        assert_eq!(stance_ordinals.len(), stance_names.len());
        assert!(
            stance_ordinals.len()
                < index
                    .runes()
                    .iter()
                    .map(|(_, rune)| rune.stances.len())
                    .sum()
        );
        let mut heights: Vec<Sym> = index
            .registry()
            .heights
            .iter()
            .map(|(height, _)| *height)
            .collect();
        for (_, rune) in index.runes() {
            for (_, stance) in rune.stances.iter() {
                heights.extend(stance.surface.entries.iter().map(|(height, _)| *height));
                heights.extend(stance.surface.exits.iter().map(|(height, _)| *height));
                for unlock in &stance.surface.unlocks {
                    heights.extend(unlock.entry.into_iter().chain(unlock.exit));
                }
            }
        }
        let mut entry_ordinals = BTreeSet::new();
        let mut junction_ordinals = BTreeSet::new();
        for height in &heights {
            let entry = index
                .entry_ordinal(*height)
                .expect("every height has an entry ordinal");
            let junction = index
                .junction_ordinal(*height)
                .expect("every height has a junction ordinal");
            assert_eq!(index.entry_at_ordinal(entry), *height);
            assert_eq!(index.junction_at_ordinal(junction), *height);
            entry_ordinals.insert(entry);
            junction_ordinals.insert(junction);
        }
        let distinct: BTreeSet<Sym> = heights.iter().copied().collect();
        assert_eq!(entry_ordinals.len(), distinct.len());
        assert_eq!(junction_ordinals.len(), distinct.len());
        let half = fixtures::sym(&index, "half");
        let tea = fixtures::sym(&index, "qsTea");
        assert_eq!(index.rune_ordinal(half), None);
        assert_eq!(index.letter(half), None);
        let pea_alone = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsPea", &fixtures::rune("qsPea", &[]))]),
            &fixtures::four_family_registry(),
        ));
        let tea_there = fixtures::sym(&pea_alone, "qsTea");
        let tea_ordinal = pea_alone
            .rune_ordinal(tea_there)
            .expect("a registered family the spec does not model has an ordinal");
        assert!(usize::from(tea_ordinal.get()) > pea_alone.rune_count());
        assert_eq!(pea_alone.rune_at_ordinal(tea_ordinal), tea_there);
        assert_eq!(
            pea_alone.letter(tea_there),
            Some(RightToken::of_letter(tea_there, tea_ordinal))
        );
        assert_eq!(pea_alone.stance_ordinal(tea_there), None);
        let registered: BTreeSet<Ordinal> = pea_alone
            .families()
            .iter()
            .map(|family| pea_alone.rune_ordinal(*family).expect("every family"))
            .collect();
        assert_eq!(registered.len(), pea_alone.families().len());
        assert_eq!(index.stance_ordinal(tea), None);
        assert!(index.stance_ordinal(half).is_some());
        assert_eq!(index.entry_ordinal(half), None);
        assert_eq!(index.junction_ordinal(tea), None);
    }

    #[test]
    fn the_index_hands_back_the_spec_it_was_built_over() {
        let index = fixtures::mini();
        assert_eq!(index.root().runes.len(), 4);
        assert_eq!(index.registry().heights.len(), 2);
        assert_eq!(index.runes().len(), 4);
        assert_eq!(
            crate::emit::emit_spec(index.spec()),
            crate::emit::emit_spec(index.spec()),
            "emission reads the tree, so the interned vocabulary cannot disturb it"
        );
    }
}
