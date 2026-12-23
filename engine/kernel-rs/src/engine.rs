//! The settlement engine: condition matching, the capability reads that decide what a stance can offer, refusals, candidate enumeration, the refusal-aware lookahead closure, and the lexicographic ranking (absolute prefers, the window join count, yielding prefers, the runes' declared order, then the final tiebreak), followed by the adjustments and the commit that turn the winner into a settled cell. This crate is the only implementation of settlement.
//!
//! Each ranking stage narrows the survivor list the next stage reads, so the order of the stages determines the result, and `decided_stage` names the stage that narrowed the list to one. The two prefer stages can raise instead of choosing: prefer records gathered at one position that demand different outcomes at non-nested specificity raise E-AMBIGUOUS, and prefer records gathered at the two positions, the letter's own and its follower's, that demand different outcomes raise E-INCOMPARABLE whatever their specificity. A doubled letter's records are gathered at both positions ([`Position`]). The E-INCOMPARABLE message ends in a paste-ready `resolve:` stub that the author copies into the rune's YAML, so its wording must stay as it is.
//!
//! An engine is one (spec, feature configuration) pair. It borrows the spec as a [`SpecIndex`], so the guard's engines for every feature combination and every replay share one index and one string pool. Everything the engine holds is cache, because the table build's fixpoint asks the same questions about the same windows many times. An engine can also read another engine's finished trace memo: the memo leaves as a [`crate::memo::MemoSnapshot`] and is passed to another engine as a shared memo, behind an exclusion naming the runes and classes the two engines do not settle alike ([`Engine::attach_shared_memos`]). That is how a configuration enumerates as a delta over `default`. Per-stance caches are ordinary maps with no size cap, because a [`StanceId`] is a stable index pair that is never reused.
//!
//! The fired-provenance journal must be exact. `fired` is the set of authored records that fired under this configuration, and the dead-policy check reads it, so a memo hit must not lose the firings its first evaluation performed. Every cache entry stores the delta its computation journaled, and every hit replays that delta into whatever capture is open. A hit adds the delta to the set itself only when the set may not hold it yet, which is a shared memo entry's delta on its first hit: an own entry's pointers entered the set when the entry was recorded. This makes each entry's delta independent of evaluation order and a warm engine's `fired` equal to a cold one's. So an own entry's delta reaches `fired` only through another engine, a delta enumeration that replays the entry from this engine's snapshot, or through a verdict this engine publishes; an engine with neither journals no deltas ([`Engine::set_delta_journal`]), its entries store the empty delta, and its `fired` holds the same pointers. The journal runs only in trace-memo mode, the only mode that asks for a per-evaluation delta. Outside it there is no journal, and [`Engine::candidates`] skips its cache, since an entry could not carry a delta to replay.
//!
//! A [`Pointer`] is a provenance's `file:path` pair, kept as two symbols so it is `Copy` and hashes on two integers. The string is built only where one is written out.
//!
//! Condition matching raises three spec defects: a left condition carrying `then:`, a right condition carrying a left-only axis, and an unresolvable class name (raised by [`SpecIndex::class_members`]). Enumeration reports every other rejection as an elimination: an unavailable entry, a forbidden pairing, an exit the closure rules out, and a refusal. A window with no candidates at all is reported by [`Engine::transition_trace`].

use std::hash::{Hash, Hasher};
use std::rc::Rc;

use crate::error::SettleError;
use crate::every_set;
use crate::hash::{HashMap, HashSet, ShardCeiling};
use crate::index::{Ordinal, Read, SpecIndex, StanceId};
use crate::memo::{
    MemoSnapshot, SharedMemo, SnapshotEntries, SnapshotPacking, SnapshotVerdicts, StoreReader,
};
use crate::model::{
    Condition, PolicyRecord, Provenance, Rune, Stance, SurfaceRow, Sym, Table, When,
};
use crate::specificity;
use crate::token::{Lead, Question, Recorded, Role};
use crate::trace_table::TraceTable;
use crate::types::{
    AdjustmentToken, Candidate, CandidateOrdinals, CellId, DecidedStage, EDGE, Elimination,
    EliminationStage, LeftContext, NotesId, NotesPool, PackedKinds, RankedCandidate, RightToken,
    Settled, SettledId, SettledPool, Side, TokenKind, TraceRanking, TransitionTrace, UNKNOWN,
    Vocab, boundary_settled, cell_label, provenance_pointer, word_position,
};

/// Where a candidate enumeration's eliminations go, and whether their descriptions are formatted. The table fixpoint needs each elimination's stage and pointer, because a row's notes are built from them, but not the text.
struct EliminationSink<'a> {
    list: Option<&'a mut Vec<Elimination>>,
    describe: bool,
}

/// Where a window's notes go: the trace's list, or nowhere for a trace only its settled record is read from ([`TraceKept::SettledOnly`]). Each note is built by a closure, so a note that goes nowhere is never formatted.
struct NoteSink<'a> {
    list: Option<&'a mut Vec<String>>,
}

impl NoteSink<'_> {
    /// Add the note.
    fn push(&mut self, note: impl FnOnce() -> String) {
        if let Some(list) = self.list.as_deref_mut() {
            list.push(note());
        }
    }

    /// Add the note `text` lends unless the list already holds it, copying it only when it is added.
    fn push_text_once<'t>(&mut self, text: impl FnOnce() -> &'t str) {
        if let Some(list) = self.list.as_deref_mut() {
            let text = text();
            if !list.iter().any(|held| held == text) {
                list.push(text.to_owned());
            }
        }
    }

    /// Add the note unless the list already holds it.
    fn push_once(&mut self, note: impl FnOnce() -> String) {
        if let Some(list) = self.list.as_deref_mut() {
            let note = note();
            if !list.contains(&note) {
                list.push(note);
            }
        }
    }
}

/// What the caller of [`Engine::transition_trace_uncached`] keeps of the trace it builds. A whole trace enters the trace memo or goes back to the caller, so it carries its notes, and its ranking when the engine records rankings. [`Engine::with_settled_unrecorded`]'s miss reads the settled record and drops the rest, so it asks for no eliminations, no notes and no ranking. Each call states it, rather than the engine, because the windows settled beneath that miss are recorded whole as usual.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum TraceKept {
    Whole,
    SettledOnly,
}

/// What [`Engine::settled_from_memo`] found for one window: the read applied to a memo's settled record, a miss in the own memo and every shared memo under the key it carries, or no lookup at all, for a non-letter token or an engine with no trace memo.
enum MemoRead<T> {
    Hit(T),
    Missed(TraceKey),
    Unkeyed,
}

/// Whether the fourth-slot prospect probe groups the tokens it sweeps ([`crate::liveness`]): not at all, by the transcripts its recording asks leave, or by them with every match checked against the full ask. A table fixpoint groups unless told otherwise ([`crate::fixpoint::MemoAccess`]); `build-tables --no-grouped-sweeps` sets the first and `--check-grouped-sweeps` the third.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum GroupedSweeps {
    #[default]
    Off,
    On,
    Check,
}

/// What a grouped sweep did, for the cache stats: the asks it was given, the ones a transcript answered and the transcripts it kept, each split by how the transcript's ask took its value ([`Lead`]: from a simulated trace, or from the estimate), the ones it ran in full, the full runs a rune accessor or a comparison poisoned (by accessor, in [`crate::token::Accessor`] order), that a memo answered at their own level, whose own prospect computed no value, and that raised, the prospect memo entries the engine inserted, the asks run in full because a capture was open, the most transcripts one probe held and questions one transcript held, and the probes that found their slot live after a transcript had answered one of their asks.
#[derive(Clone, Copy, Debug, Default)]
struct SweepStats {
    asks: u64,
    matched: u64,
    matched_estimate: u64,
    full: u64,
    kept: u64,
    kept_estimate: u64,
    poisoned: [u64; 5],
    answered_from_memo: u64,
    unled: u64,
    raised: u64,
    prospect_inserts: u64,
    capture_open: u64,
    max_transcripts: usize,
    max_questions: usize,
    live_after_match: u64,
}

/// One recording ask's transcript in a grouped sweep: the token it was asked of, the questions it put to that token, and its result, which any token answering every question alike shares ([`Engine::grouped_probe_prospect`]).
#[derive(Debug)]
pub(crate) struct Transcript {
    token: RightToken,
    questions: Vec<Question>,
    result: i64,
    lead: Lead,
}

#[cfg(test)]
impl Transcript {
    /// A transcript with no questions, which every letter answers alike, standing for `token` with `result`: how a test feeds check mode a match that may be wrong.
    pub(crate) fn forged(token: RightToken, result: i64) -> Self {
        Self {
            token,
            questions: Vec::new(),
            result,
            lead: Lead::Simulated,
        }
    }
}

/// One authored record's YAML pointer: `model.Provenance`'s file and path, kept apart so the value is `Copy` and hashes on two integers. [`Pointer::text`] builds the `file:path` string the corpus and the notes carry.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Pointer {
    pub file: Sym,
    pub path: Sym,
}

impl Pointer {
    /// The pointer one authored record's provenance names.
    pub fn of(provenance: &Provenance) -> Self {
        Self {
            file: provenance.file,
            path: provenance.path,
        }
    }

    /// The `file:path` string, the only form that reaches an output.
    pub fn text(self, index: &SpecIndex) -> String {
        provenance_pointer(
            index,
            &Provenance {
                file: self.file,
                path: self.path,
            },
        )
    }
}

/// One collection's length and capacity, as the `--cache-stats` diagnostic reports it. Capacity beside length shows whether a table is large or mostly empty slack, which decides whether shrinking it would save memory.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CacheSize {
    pub name: &'static str,
    pub len: usize,
    pub capacity: usize,
}

impl CacheSize {
    /// One named collection's pair.
    pub fn of(name: &'static str, len: usize, capacity: usize) -> Self {
        Self {
            name,
            len,
            capacity,
        }
    }

    /// The line the cache stats write for it.
    pub fn line(&self, config: &str) -> String {
        format!(
            "[c] {config} {} len={} cap={}",
            self.name, self.len, self.capacity
        )
    }
}

/// The four raw lookahead slots one window is read against. A caller that knows only two slots uses [`Slots::pair`], which sets the other two to `UNKNOWN` explicitly.
///
/// Every slot past a boundary holds the edge, whatever the text has there: a space, a ZWNJ and a namer dot each end what a record can read, as the end of the text does. [`Slots::new`] writes it, and every window the engine settles comes from there, so no `then:` hop reads a letter past a boundary, and two texts alike up to a boundary settle alike before it. A window's key can therefore leave those slots out, as the settled-window walk's ([`crate::walk`]) and the tables' do.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Slots {
    pub right1: RightToken,
    pub right2: RightToken,
    pub right3: RightToken,
    pub right4: RightToken,
}

impl Slots {
    /// The four slots given, each one past a boundary replaced by the edge.
    pub fn new(
        right1: RightToken,
        right2: RightToken,
        right3: RightToken,
        right4: RightToken,
    ) -> Self {
        let mut slots = Self {
            right1,
            right2,
            right3,
            right4,
        };
        if right1.kind().is_boundary() {
            (slots.right2, slots.right3, slots.right4) = (EDGE, EDGE, EDGE);
        } else if right2.kind().is_boundary() {
            (slots.right3, slots.right4) = (EDGE, EDGE);
        } else if right3.kind().is_boundary() {
            slots.right4 = EDGE;
        }
        slots
    }

    /// These slots with each swept letter replaced by `with` ([`RightToken::sweep_to`]).
    pub(crate) fn sweep_to(self, with: RightToken) -> Self {
        Self::new(
            self.right1.sweep_to(with),
            self.right2.sweep_to(with),
            self.right3.sweep_to(with),
            self.right4.sweep_to(with),
        )
    }

    /// The two-slot window every capability and refusal read is evaluated against, with the deeper two slots `UNKNOWN`.
    pub fn pair(right1: RightToken, right2: RightToken) -> Self {
        Self::new(right1, right2, UNKNOWN, UNKNOWN)
    }

    /// The slots as the token run a right condition walks, one raw token per `then:` hop.
    pub fn as_array(self) -> [RightToken; 4] {
        [self.right1, self.right2, self.right3, self.right4]
    }
}

/// One slot as a message to a rune's author names it: a letter by its rune, a boundary in words.
fn slot_in_words(index: &SpecIndex, token: RightToken) -> &str {
    match token.rune() {
        Some(rune) => index.resolve(rune),
        None => match token.kind() {
            TokenKind::Edge => "the end of the text",
            TokenKind::Space => "a space",
            TokenKind::Zwnj => "a ZWNJ",
            TokenKind::NamerDot => "a namer dot",
            other => other.as_str(),
        },
    }
}

/// The tail [`Engine::cond_matches_right`] walks once a `then:` chain runs past the supplied slots.
const UNKNOWN_TAIL: [RightToken; 1] = [UNKNOWN];

/// The ceilings on an engine's prospect memo and candidate memo, each the bucket count its hash table may reach, a power of two of at least eight. A table of that many buckets holds seven eighths as many entries before it doubles, so a memo holding that many is cleared in place before its next insert, keeping its table, and fills again. Both memos are pure caches: a miss after a clear derives again what the clear dropped, journaling the same fired delta and read set at the ids they already hold, so no trace, fired set or table changes, and the cost is the second derivation.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct MemoCeilings {
    prospect_buckets: usize,
    candidates_buckets: usize,
}

impl MemoCeilings {
    /// Ceilings of `prospect_buckets` and `candidates_buckets` buckets, or `None` unless each is a power of two of at least eight.
    pub const fn new(prospect_buckets: usize, candidates_buckets: usize) -> Option<Self> {
        if !Self::is_bucket_count(prospect_buckets) || !Self::is_bucket_count(candidates_buckets) {
            return None;
        }
        Some(Self {
            prospect_buckets,
            candidates_buckets,
        })
    }

    /// The prospect memo's ceiling in buckets.
    pub const fn prospect_buckets(self) -> usize {
        self.prospect_buckets
    }

    /// The candidate memo's ceiling in buckets.
    pub const fn candidates_buckets(self) -> usize {
        self.candidates_buckets
    }

    /// Whether `buckets` is a bucket count hashbrown gives a table, at a size where its capacity is seven eighths of it.
    const fn is_bucket_count(buckets: usize) -> bool {
        buckets.is_power_of_two() && buckets >= 8
    }

    /// The most entries a table of `buckets` buckets holds before it doubles.
    const fn entries(buckets: usize) -> usize {
        buckets / 8 * 7
    }
}

/// The ceiling on an engine's trace memo: the buckets its sixteen shards' tables may reach together, a power of two that gives each shard at least eight ([`ShardCeiling::accepts`]), at which a shard whose next insert would double its table clears itself first ([`ShardCeiling`]); and whether the memo leaves out the windows with a concrete third slot and a known fourth ([`TraceKey::concrete_deep_slots`]). A shard keeps the windows whose first slot alone is known ([`TraceKey::first_slot_only`]) through every eviction while they fill less than half its table. The memo stays a pure cache: a window it forgot or never stored is settled again, firing the pointers and journaling the delta it fired the first time, so no trace, fired set or table changes, and the cost is the second settlement.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct TraceCeiling {
    buckets: usize,
    skip_concrete_deep: bool,
}

impl TraceCeiling {
    /// A ceiling of `buckets` buckets, leaving out the windows with concrete deep slots when `skip_concrete_deep` is set, or `None` unless [`ShardCeiling::accepts`] the bucket count.
    pub const fn new(buckets: usize, skip_concrete_deep: bool) -> Option<Self> {
        if !ShardCeiling::accepts(buckets) {
            return None;
        }
        Some(Self {
            buckets,
            skip_concrete_deep,
        })
    }

    /// The ceiling in buckets, over all the shards.
    pub const fn buckets(self) -> usize {
        self.buckets
    }

    /// Whether the memo leaves out the windows with a concrete third slot and a known fourth.
    pub const fn skip_concrete_deep(self) -> bool {
        self.skip_concrete_deep
    }
}

/// The modes an engine is built with. The crate reads no environment, so the caller passes them. [`Default`] gives the default modes.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct EngineModes {
    /// The follower prefer's slots past `right1` when `follower_prefer_slots` is off. `UNKNOWN` is the optimistic comparison state. The late-formation guard's engines set it to `EDGE`, so a follower prefer that needs a letter past the guard's two raw slots never fires there, and one the text edge satisfies, such as an `is: boundary` hop, fires definitely.
    pub follower_prefer_deep_slot: RightToken,
    /// Whether the third join-count term is the follower's simulated transition (the default) or the optimistic candidacy estimate.
    pub simulated_prospect: bool,
    /// Whether a follower prefer reads the window's slots shifted by one, or reads `follower_prefer_deep_slot` for everything past its own `right1`.
    pub follower_prefer_slots: bool,
    /// Whether the engine memoizes whole windows and journals a fired delta per memoized evaluation. On only in the table fixpoint, the `settle-cases` subcommand, and the string replay.
    pub trace_memo: bool,
    /// Whether a trace carries its ranking: every ranked survivor with its scores, the eliminations with their descriptions, and the runner-up. On wherever a person reads a trace (the explain report, the review corpus, the probe). Off in the table fixpoint, whose rows read only the settled triple, the prospect, the joint tiebreak and the notes, and in the string replay, which reads only the settled record. Formatting rankings nobody reads is the largest avoidable allocation in either.
    pub explain_ranking: bool,
    /// The ceilings on the prospect and candidate memos, or `None` for neither. Only the table fixpoint sets them ([`crate::fixpoint::TABLE_MEMO_CEILINGS`]); every other engine keeps both unbounded, among them the case replay's, which the explain report and the probe settle through, and the string replay's.
    pub memo_ceilings: Option<MemoCeilings>,
    /// The ceiling on the trace memo, or `None` for a memo that keeps every window it settles. Only the table fixpoint sets it ([`crate::fixpoint::TABLE_TRACE_CEILING`]), and only on an enumeration whose memo no other enumeration reads, since a shared memo that forgot a window would lose its reader that hit ([`crate::fixpoint::MemoAccess`]). Without `trace_memo` it does nothing.
    pub trace_ceiling: Option<TraceCeiling>,
}

impl Default for EngineModes {
    fn default() -> Self {
        Self {
            follower_prefer_deep_slot: UNKNOWN,
            simulated_prospect: true,
            follower_prefer_slots: true,
            trace_memo: false,
            explain_ranking: true,
            memo_ceilings: None,
            trace_ceiling: None,
        }
    }
}

/// One exit a stance can offer: a declared row at its declaration index, or a row-less height an active unlock grants, at an index past the declared ones. The `Unlock` behind such a height is not stored because no caller reads it. Its only effect is the provenance the enumeration fires, which the cache replays.
#[derive(Clone, Copy, Debug)]
struct ExitSource<'i> {
    height: Sym,
    row: Option<&'i SurfaceRow>,
    index: usize,
}

/// One stance's pairing rules as sets of (entry, exit) pairs, cached per [`StanceId`] with no size cap.
#[derive(Clone, Debug)]
struct PairingSets {
    never: HashSet<(Sym, Sym)>,
    only: Option<HashSet<(Sym, Sym)>>,
}

/// The index of one distinct candidate list in the candidate memo's list pool, stored in a memo entry in place of the list. An instrumented run (issue #167) measured under half a million entries per configuration sharing a few dozen distinct lists, so four bytes per entry replace a vector that thousands of other entries repeat. [`CandidateListId::at`] and [`CandidateListId::index`] are the only conversions.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
struct CandidateListId(u32);

impl CandidateListId {
    /// The id for the pool's `index`-th list.
    fn at(index: usize) -> Self {
        Self(
            u32::try_from(index)
                .expect("a configuration enumerates fewer than 2^32 distinct candidate lists"),
        )
    }

    /// The id as the pool's index.
    fn index(self) -> usize {
        self.0 as usize
    }
}

/// The table the candidate memo stores its candidate lists in, shaped like [`NotesPool`]: each distinct list once, in first-seen order, with its id. A hit clones the list out of the table.
#[derive(Clone, Debug, Default)]
struct CandidateListPool {
    ids: HashMap<Vec<Candidate>, CandidateListId>,
    table: Vec<Vec<Candidate>>,
}

impl CandidateListPool {
    /// This list's id, minted the first time the list is seen. The list is passed owned: a miss keeps the allocation and a hit drops it.
    fn intern(&mut self, candidates: Vec<Candidate>) -> CandidateListId {
        if let Some(&id) = self.ids.get(candidates.as_slice()) {
            return id;
        }
        let id = CandidateListId::at(self.table.len());
        self.ids.insert(candidates.clone(), id);
        self.table.push(candidates);
        id
    }

    /// The list one id names.
    fn get(&self, id: CandidateListId) -> &[Candidate] {
        &self.table[id.index()]
    }

    /// How many distinct lists have been interned.
    fn len(&self) -> usize {
        self.table.len()
    }

    /// The table's capacity, which the cache stats report beside the length.
    fn capacity(&self) -> usize {
        self.table.capacity()
    }
}

/// The index of one distinct elimination list in the candidate memo's elimination pool, stored in a memo entry in place of the list. The pool is keyed on the whole list (each elimination's stage, description and provenance), so explain mode, where descriptions are filled in, stays exact. In fixpoint mode the descriptions are empty, so the lists repeat across entries: issue #167's instrumented run measured a few dozen per configuration.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
struct EliminationListId(u32);

impl EliminationListId {
    /// The id for the pool's `index`-th list.
    fn at(index: usize) -> Self {
        Self(
            u32::try_from(index)
                .expect("a configuration enumerates fewer than 2^32 distinct elimination lists"),
        )
    }

    /// The id as the pool's index.
    fn index(self) -> usize {
        self.0 as usize
    }
}

/// The table the candidate memo stores its elimination lists in, shaped like [`CandidateListPool`].
#[derive(Clone, Debug, Default)]
struct EliminationListPool {
    ids: HashMap<Vec<Elimination>, EliminationListId>,
    table: Vec<Vec<Elimination>>,
}

impl EliminationListPool {
    /// This list's id, minted the first time the list is seen. The list is passed owned: a miss keeps the allocation and a hit drops it without copying a description.
    fn intern(&mut self, eliminations: Vec<Elimination>) -> EliminationListId {
        if let Some(&id) = self.ids.get(eliminations.as_slice()) {
            return id;
        }
        let id = EliminationListId::at(self.table.len());
        self.ids.insert(eliminations.clone(), id);
        self.table.push(eliminations);
        id
    }

    /// The list one id names.
    fn get(&self, id: EliminationListId) -> &[Elimination] {
        &self.table[id.index()]
    }

    /// Every distinct list once, in id order. [`Engine::elimination_text_bytes`] measures these, since a list is held once however many entries name it.
    fn lists(&self) -> &[Vec<Elimination>] {
        &self.table
    }

    /// How many distinct lists have been interned.
    fn len(&self) -> usize {
        self.table.len()
    }

    /// The table's capacity, which the cache stats report beside the length.
    fn capacity(&self) -> usize {
        self.table.capacity()
    }
}

/// What the candidate memo holds per window: ids for the candidate list, the elimination list, the fired delta and the read set, sixteen bytes with no heap. An instrumented run of an earlier layout, which kept the lists and the delta on the heap per entry, measured fewer than half a million entries per configuration sharing a few dozen distinct candidate lists, a few dozen distinct elimination lists and a few thousand distinct deltas (issue #167). The delta lets a hit replay the records the enumeration fired. Without it, a window that hits this key would leave those records looking dead.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct CandidatesEntry {
    candidates: CandidateListId,
    eliminations: EliminationListId,
    delta: DeltaId,
    reads: ReadsId,
}

/// The candidate memo and its two list pools, released together because an id means nothing without the table it indexes. The delta id resolves through [`Engine::deltas`], which every memo shares, so each distinct delta is held once.
#[derive(Clone, Debug, Default)]
struct CandidatesMemo {
    entries: HashMap<CandidatesKey, CandidatesEntry>,
    candidates: CandidateListPool,
    eliminations: EliminationListPool,
}

/// The candidate memo's key. The left is reduced to its kind and the settled cell's rune, stance and junction. The left's entry, adjustments and extension are left out because enumeration reads none of them, so two lefts differing only there share one entry. The trace memo's key keeps the extension, because the commit's same-junction suppression reads it.
///
/// It is packed to fourteen bytes like [`TraceKey`]: each rune, stance and junction is its field's [`Ordinal`], each slot is its rune's ordinal beside its kind, and the left's kind and the two slot kinds share one [`PackedKinds`] word. Each token has exactly one encoding, so two windows share a key exactly when their slots are equal. A key is only compared and hashed, never resolved.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct CandidatesKey {
    left_rune: Option<Ordinal>,
    left_stance: Option<Ordinal>,
    left_junction: Option<Ordinal>,
    rune: Ordinal,
    runes: [Option<Ordinal>; 2],
    /// The left's kind at slot zero, then the two slots' kinds.
    kinds: PackedKinds,
}

/// The left's rune, stance and junction and the input rune in one word, the two slots' runes in a second, then the kinds word: three writes, packed as [`TraceKey`]'s are.
impl Hash for CandidatesKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        state.write_u64(
            packed(self.left_rune)
                | (packed(self.left_stance) << 16)
                | (packed(self.left_junction) << 32)
                | (u64::from(self.rune.get()) << 48),
        );
        state.write_u64(packed(self.runes[0]) | (packed(self.runes[1]) << 16));
        self.kinds.hash(state);
    }
}

/// The lookahead closure's key: the proposed candidate, the follower, and the raw slot past it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
struct ClosureKey {
    rune: Sym,
    stance: Sym,
    entry: Option<Sym>,
    junction: Option<Sym>,
    right1: Sym,
    right2: RightToken,
}

/// The trace memo's key: the reduced left with its extension, the input rune, and all four raw slots. The kernel reads the left only through these fields, so lefts differing only in their cell's entry or adjustments share one entry.
///
/// It is packed to twenty bytes because the memo holds one per window, over a million windows per configuration, as measured in issues #165 and #266. Each rune, stance and junction field is its field's [`Ordinal`]: two bytes naming one of the few symbols the spec offers for that position, where a `Sym` into the whole pool takes four. Each slot is its rune's ordinal beside its kind, which is what a [`RightToken`] is: a letter is its kind with a rune, and every other kind has no rune, so each token has one encoding and two windows share a key exactly when their slots are equal. The left's kind and the four slot kinds share one [`PackedKinds`] word, and the extension is an `i16` count of connector pixels. Eight ordinals, the word and the count sit at alignment two with no padding. A key is compared, hashed and sorted, and its ordinals are never resolved back to names.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) struct TraceKey {
    pub(crate) left_rune: Option<Ordinal>,
    pub(crate) left_stance: Option<Ordinal>,
    pub(crate) left_junction: Option<Ordinal>,
    pub(crate) left_extension: i16,
    pub(crate) token: Ordinal,
    pub(crate) runes: [Option<Ordinal>; 4],
    /// The left's kind at slot zero, then the four raw slots' kinds.
    pub(crate) kinds: PackedKinds,
}

impl TraceKey {
    /// Every rune this key names, as rune-field ordinals: the left cell's, the input's, and each letter slot's. [`crate::memo::Exclusion::names`] tests these, and the exclusion also tests the entry's read set.
    pub(crate) fn runes_named(&self) -> impl Iterator<Item = Ordinal> + '_ {
        self.left_rune
            .into_iter()
            .chain(std::iter::once(self.token))
            .chain(self.runes.iter().flatten().copied())
    }

    /// Whether only the first slot is known, the other three `UNKNOWN`: the `[a, U, U, U]` tier, which a probe's top window asks at its third level and every window at its fourth, so the whole walk reads it. A memo at its ceiling keeps it ([`TraceCeiling`]).
    #[cfg(test)]
    pub(crate) fn first_slot_only(&self) -> bool {
        (2..=4).all(|slot| self.kinds.get(slot) == TokenKind::Unknown)
    }

    /// Whether the third slot is a letter or a boundary other than the edge and the fourth is known: windows that take a large share of a configuration's memo and serve few of its repeat reads (`var/keep/ram-inventory/design-disk-backed.md`). A memo at its ceiling does not store them ([`TraceCeiling`]).
    pub(crate) fn concrete_deep_slots(&self) -> bool {
        !matches!(self.kinds.get(3), TokenKind::Edge | TokenKind::Unknown)
            && self.kinds.get(4) != TokenKind::Unknown
    }

    /// The left's kind.
    #[cfg(test)]
    pub(crate) fn left_kind(&self) -> TokenKind {
        self.kinds.get(0)
    }

    /// The kind of raw slot `slot`, zero through three.
    #[cfg(test)]
    pub(crate) fn slot_kind(&self, slot: usize) -> TokenKind {
        self.kinds.get(slot + 1)
    }

    /// A key over a boundary left and the given slots, for a test that wants one without an engine.
    #[cfg(test)]
    pub(crate) fn for_test(index: &SpecIndex, token: Sym, runes: [Option<Sym>; 4]) -> Self {
        let ordinal = |rune: Sym| {
            index
                .rune_ordinal(rune)
                .expect("a test key names modeled runes")
        };
        let kinds = runes.map(|rune| rune.map_or(TokenKind::Edge, |_| TokenKind::Letter));
        Self {
            left_rune: None,
            left_stance: None,
            left_junction: None,
            left_extension: 0,
            token: ordinal(token),
            runes: runes.map(|rune| rune.map(ordinal)),
            kinds: PackedKinds::of(&[TokenKind::Edge, kinds[0], kinds[1], kinds[2], kinds[3]]),
        }
    }
}

/// An optional ordinal as the sixteen bits a packed key hash gives it: zero for `None`, which no [`Ordinal`] takes, so two fields pack alike only when they are equal.
fn packed(ordinal: Option<Ordinal>) -> u64 {
    u64::from(ordinal.map_or(0, Ordinal::get))
}

/// The left's rune, stance, junction and extension in one word, the token and the first three slots' runes in a second, the last slot's rune in a third, then the kinds word: four writes, where a derived `Hash` writes once or twice per field and once more for the array's length. Two keys write alike only when they are equal. The live trace memo and the shared snapshot ([`crate::memo::SnapshotEntries`]) both hash a key this way.
impl Hash for TraceKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        state.write_u64(
            packed(self.left_rune)
                | (packed(self.left_stance) << 16)
                | (packed(self.left_junction) << 32)
                | (u64::from(self.left_extension as u16) << 48),
        );
        state.write_u64(
            u64::from(self.token.get())
                | (packed(self.runes[0]) << 16)
                | (packed(self.runes[1]) << 32)
                | (packed(self.runes[2]) << 48),
        );
        state.write_u64(packed(self.runes[3]));
        self.kinds.hash(state);
    }
}

/// The prospect memo's key, with one shape per prospect mode. An engine's mode is fixed at construction, so one engine only ever uses one shape. The candidacy key ends at `right2`'s rune because the estimate reads nothing past the follower's right. The simulated key carries the three slots from `right2` on because the follower's replayed settlement reads them.
///
/// Each field is its [`Ordinal`], as in [`TraceKey`] (issues #166 and #266), and the simulated key's three slots are their runes' ordinals beside one [`PackedKinds`] word of their kinds, so two asks share a key exactly when their slots are equal. The larger variant is eight ordinals and the word, eighteen bytes. The enum discriminant is stored in the unused zero value of a bare `Ordinal` field. An `Option<Ordinal>` field cannot hold it, because its `None` already uses that zero. A key is only compared and hashed, never resolved.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ProspectKey {
    Candidacy {
        rune: Ordinal,
        stance: Ordinal,
        entry: Option<Ordinal>,
        junction: Option<Ordinal>,
        right1: Ordinal,
        right2: Ordinal,
    },
    Simulated {
        rune: Ordinal,
        stance: Ordinal,
        entry: Option<Ordinal>,
        junction: Option<Ordinal>,
        right1: Ordinal,
        runes: [Option<Ordinal>; 3],
        kinds: PackedKinds,
    },
}

/// The proposed rune, stance, entry and junction in one word, then the follower and what follows it: `right1` and `right2` in a second word for a candidacy key, `right1` and the three slots' runes in a second word and the kinds word for a simulated one. That is two or three writes, packed as [`TraceKey`]'s are. No write names the variant: an engine uses one shape, so its memo never holds both, and keys of different shapes are unequal whatever they hash to.
impl Hash for ProspectKey {
    fn hash<H: Hasher>(&self, state: &mut H) {
        let head = |rune: Ordinal, stance: Ordinal, entry, junction| {
            u64::from(rune.get())
                | (u64::from(stance.get()) << 16)
                | (packed(entry) << 32)
                | (packed(junction) << 48)
        };
        match *self {
            Self::Candidacy {
                rune,
                stance,
                entry,
                junction,
                right1,
                right2,
            } => {
                state.write_u64(head(rune, stance, entry, junction));
                state.write_u64(u64::from(right1.get()) | (u64::from(right2.get()) << 16));
            }
            Self::Simulated {
                rune,
                stance,
                entry,
                junction,
                right1,
                runes,
                kinds,
            } => {
                state.write_u64(head(rune, stance, entry, junction));
                state.write_u64(
                    u64::from(right1.get())
                        | (packed(runes[0]) << 16)
                        | (packed(runes[1]) << 32)
                        | (packed(runes[2]) << 48),
                );
                kinds.hash(state);
            }
        }
    }
}

/// How one prospect ask was computed, which [`Engine::prospect`] reads to decide whether to store an entry (issue #166). A term read from the follower's simulated trace left that trace in the trace memo, when there is one, and the next ask reads it there. A term from the candidacy estimate, because the mode asks for it or because the follower's replayed settlement raised and fell back, left nothing a later ask could read, so the prospect memo keeps it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ProspectTerm {
    Simulated,
    Estimated,
}

/// Which of a rune's two adjustment lists an adjustment is picked from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum AdjustmentKind {
    Extend,
    Contract,
}

/// Which junction position gathered a prefer record: the letter being settled, whose records target its own cell, or its follower, whose records are evaluated one position over. At a doubled letter both positions gather the same rune's records, so every decision that tells the two sets apart reads the position, never the rune that owns the record.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Position {
    Current,
    Follower,
}

/// One policy record with the rune that owns it and the position that gathered it. The prefer stage gathers records from both junction positions this way and passes the two colliding ones to the resolution and the error message.
#[derive(Clone, Copy, Debug)]
struct OwnedRecord<'i> {
    owner: Sym,
    record: &'i PolicyRecord,
    at: Position,
}

/// What one window's two prefer stages share about its follower: the follower's rune, read when a stage first gathers records, and the follower's candidate list under each survivor, fetched the first time a follower prefer reads it and stored in `cells` at the span `lists` gives. A window has a handful of survivors, so `lists` is searched in place.
#[derive(Debug, Default)]
struct FollowerReads<'i> {
    rune: Option<Option<&'i Rune>>,
    cells: Vec<Candidate>,
    lists: Vec<(Candidate, usize, usize)>,
}

impl FollowerReads<'_> {
    /// Forget the window, keeping the buffers.
    fn clear(&mut self) {
        self.rune = None;
        self.cells.clear();
        self.lists.clear();
    }
}

/// One gathered prefer record that applies to this window: it is relevant, it favors something, and what it favors is a strict subset of the survivor list. `favored` holds each candidate the record does not refuse: the ones it favors, and the ones that a record limited by `over:` or `stance:` does not rank. `supports` holds only the ones it favors. Both hold a candidate once, in survivor order, and are searched in place, because a window has a handful of survivors and the narrowing only tests membership.
struct Applicable<'i> {
    owner: Sym,
    record: &'i PolicyRecord,
    at: Position,
    favored: Vec<Candidate>,
    supports: Vec<Candidate>,
}

impl<'i> Applicable<'i> {
    fn owned(&self) -> OwnedRecord<'i> {
        OwnedRecord {
            owner: self.owner,
            record: self.record,
            at: self.at,
        }
    }

    /// Whether the record favors some candidate of `cells`. One it does not rank is not enough.
    fn meets(&self, cells: &[Candidate]) -> bool {
        self.supports
            .iter()
            .any(|candidate| cells.contains(candidate))
    }
}

/// The window a prefer stage runs over, as its errors describe it: the letter and the candidates it chose among when the stage began.
struct PreferWindow<'w> {
    rune_name: Sym,
    survivors: &'w [Candidate],
    left: &'w LeftContext,
    slots: Slots,
}

/// Append to `resolves` each record of `found` it does not hold.
fn add_missing<'i>(resolves: &mut Vec<&'i PolicyRecord>, found: &[&'i PolicyRecord]) {
    for &resolve in found {
        if !resolves.iter().any(|&known| std::ptr::eq(known, resolve)) {
            resolves.push(resolve);
        }
    }
}

/// Whether some cell of `open` is favored by every record of `among`.
fn share_a_cell(applicable: &[Applicable<'_>], among: &[usize], open: &[Candidate]) -> bool {
    open.iter().any(|candidate| {
        among
            .iter()
            .all(|&position| applicable[position].favored.contains(candidate))
    })
}

/// The records of `among` that take part in a clash: none when some cell of `open` is favored by all of them, and otherwise every record that belongs to some smallest set of them leaving no cell. A record belongs to one exactly when it refuses some open cell and shares no cell with the records that favor that one, taken together: those and it leave nothing, and without it they leave that cell.
fn clashing(applicable: &[Applicable<'_>], among: &[usize], open: &[Candidate]) -> Vec<usize> {
    if share_a_cell(applicable, among, open) {
        return Vec::new();
    }
    among
        .iter()
        .copied()
        .filter(|&position| {
            open.iter().any(|cell| {
                if applicable[position].favored.contains(cell) {
                    return false;
                }
                let mut others: Vec<usize> = among
                    .iter()
                    .copied()
                    .filter(|&other| applicable[other].favored.contains(cell))
                    .collect();
                others.push(position);
                !share_a_cell(applicable, &others, open)
            })
        })
        .collect()
}

/// The index of one distinct fired delta in the engine's delta pool, stored in a memoized window, enumeration, prospect or closure entry in place of the delta. A configuration's memoized windows far outnumber the distinct deltas they journal (issue #165), so four bytes per entry replace a boxed slice that many other entries repeat. [`DeltaId::at`] and [`DeltaId::index`] are the only conversions.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub(crate) struct DeltaId(u32);

impl DeltaId {
    /// The id for the pool's `index`-th delta.
    pub(crate) fn at(index: usize) -> Self {
        Self(
            u32::try_from(index)
                .expect("a configuration journals fewer than 2^32 distinct fired deltas"),
        )
    }

    /// The id as the pool's index.
    pub(crate) fn index(self) -> usize {
        self.0 as usize
    }
}

/// The table every memoized fired delta is stored in, shaped like [`NotesPool`]: each distinct delta once, in first-journaled order, with its id. A replay reads the delta from the table.
#[derive(Clone, Debug, Default)]
struct DeltaPool {
    ids: HashMap<Box<[Pointer]>, DeltaId>,
    table: Vec<Box<[Pointer]>>,
    /// The empty delta's id once it has been interned, so a replay can tell it apart without reading the table.
    empty: Option<DeltaId>,
}

impl DeltaPool {
    /// This delta's id, minted the first time the delta is journaled. The delta is passed borrowed, so only a miss allocates.
    fn intern(&mut self, delta: &[Pointer]) -> DeltaId {
        if let Some(&id) = self.ids.get(delta) {
            return id;
        }
        let id = DeltaId::at(self.table.len());
        if delta.is_empty() {
            self.empty = Some(id);
        }
        let delta: Box<[Pointer]> = delta.into();
        self.ids.insert(delta.clone(), id);
        self.table.push(delta);
        id
    }

    /// The delta one id names.
    fn get(&self, id: DeltaId) -> &[Pointer] {
        &self.table[id.index()]
    }

    /// Whether the id names the empty delta.
    fn names_nothing(&self, id: DeltaId) -> bool {
        self.empty == Some(id)
    }

    /// How many distinct deltas have been interned.
    fn len(&self) -> usize {
        self.table.len()
    }

    /// The table's capacity, which the cache stats report beside the length.
    fn capacity(&self) -> usize {
        self.table.capacity()
    }
}

/// The index of one distinct read set in the engine's reads pool, stored in every memoized evaluation in place of the runes and classes it read (issue #184). A configuration's memoized evaluations share a few tens of thousands of distinct sets, so each set is stored once, like a delta. [`ReadsId::at`] and [`ReadsId::index`] are the only conversions.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub(crate) struct ReadsId(u32);

impl ReadsId {
    pub(crate) fn at(index: usize) -> Self {
        Self(
            u32::try_from(index)
                .expect("a configuration journals fewer than 2^32 distinct read sets"),
        )
    }

    pub(crate) fn index(self) -> usize {
        self.0 as usize
    }
}

/// The table every memoized read set is stored in, shaped like [`DeltaPool`].
#[derive(Clone, Debug, Default)]
struct ReadsPool {
    ids: HashMap<Box<[Read]>, ReadsId>,
    table: Vec<Box<[Read]>>,
    empty: Option<ReadsId>,
}

impl ReadsPool {
    fn intern(&mut self, reads: &[Read]) -> ReadsId {
        if let Some(&id) = self.ids.get(reads) {
            return id;
        }
        let id = ReadsId::at(self.table.len());
        if reads.is_empty() {
            self.empty = Some(id);
        }
        let reads: Box<[Read]> = reads.into();
        self.ids.insert(reads.clone(), id);
        self.table.push(reads);
        id
    }

    fn get(&self, id: ReadsId) -> &[Read] {
        &self.table[id.index()]
    }

    fn names_nothing(&self, id: ReadsId) -> bool {
        self.empty == Some(id)
    }

    fn len(&self) -> usize {
        self.table.len()
    }

    fn capacity(&self) -> usize {
        self.table.capacity()
    }
}

/// Which probe a [`VerdictKey`] names: the prospect, follower prefer and input replay probes, at the third slot and at the fourth.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub(crate) enum VerdictKind {
    Prospect3,
    FollowerPrefer3,
    Replay3,
    Prospect4,
    FollowerPrefer4,
    Replay4,
}

/// One probe as `default` publishes it and a delta looks it up: the kind, the family it ran for, the probe shape (absent for an input replay, which runs over every representative left), and the letter slots. Each field is its [`Ordinal`], as in a trace key, so the key is fourteen bytes.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub(crate) struct VerdictKey {
    pub(crate) kind: VerdictKind,
    pub(crate) family: Ordinal,
    pub(crate) stance: Option<Ordinal>,
    pub(crate) junction: Option<Ordinal>,
    pub(crate) right1: Ordinal,
    pub(crate) right2: Ordinal,
    pub(crate) right3: Option<Ordinal>,
}

const _: () = assert!(std::mem::size_of::<VerdictKey>() == 14);

impl VerdictKey {
    /// Every rune this key names, as rune-field ordinals: the family and each letter slot. [`Engine::begin_verdict`] publishes a verdict for no group whose runes these include, as a shared memo refuses a window whose key names an excluded rune.
    pub(crate) fn runes_named(&self) -> impl Iterator<Item = Ordinal> {
        [
            Some(self.family),
            Some(self.right1),
            Some(self.right2),
            self.right3,
        ]
        .into_iter()
        .flatten()
    }
}

/// What a published liveness verdict holds beside its [`VerdictKey`]: the step its probe stopped at, and where its slots start in the snapshot's slot array ([`crate::memo::SnapshotVerdicts`]). A probe stops only at a variance, which is a live verdict, or at its end, [`VerdictEntry::RAN_OUT`], which is a dead one, so the step is the verdict too. Eight bytes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct VerdictEntry {
    pub(crate) stop: u32,
    pub(crate) slots: u32,
}

impl VerdictEntry {
    /// The stop of a probe that ran through every step without a variance.
    pub(crate) const RAN_OUT: u32 = u32::MAX;
}

/// The verdicts an engine publishes ([`Engine::publish_verdicts`]), and the probe whose capture is open.
#[derive(Debug)]
struct Publication {
    /// The unlocking-rune sets the verdicts are published for.
    groups: Vec<HashSet<Sym>>,
    /// Per rune-field ordinal, one bit per group whose set holds that rune.
    marks: Box<[u32]>,
    /// Every rune some group's set holds, sorted, beside its groups' bits, for the reads a probe journaled.
    read_marks: Box<[(Sym, u32)]>,
    records: HashMap<VerdictKey, VerdictEntry>,
    /// One slot per group per record, in group order: the fired delta of the probe's asks that name none of the group's runes, or `None` where the verdict is not published for the group.
    slots: Vec<Option<DeltaId>>,
    /// The bytes of the fired deltas the verdicts added to the engine's delta pool, as its table holds them.
    pooled: usize,
    open: Option<OpenVerdict>,
}

impl Publication {
    /// The bits of the groups whose sets hold any of these runes.
    fn marked(&self, ordinals: impl Iterator<Item = Ordinal>) -> u32 {
        ordinals.fold(0, |bits, ordinal| {
            bits | self
                .marks
                .get(usize::from(ordinal.get()))
                .copied()
                .unwrap_or(0)
        })
    }

    /// The bits of the groups whose sets hold the rune one journaled read is of; none for a class.
    fn read_marked(&self, read: Read) -> u32 {
        let Read::Rune(rune) = read else {
            return 0;
        };
        self.read_marks
            .binary_search_by_key(&rune, |(held, _)| *held)
            .map_or(0, |at| self.read_marks[at].1)
    }
}

/// The capture around one published probe: where it began in the fired log and the read journal, the groups its key leaves it published for, and the asks it ran that name a rune of one of those groups.
#[derive(Debug)]
struct OpenVerdict {
    log: usize,
    journal: usize,
    published: u32,
    asks: Vec<MarkedAsk>,
}

/// One ask a published probe ran that names a rune of some group: the groups' bits, and the spans of the fired log and the read journal the ask wrote.
#[derive(Clone, Copy, Debug)]
struct MarkedAsk {
    groups: u32,
    log: (usize, usize),
    journal: (usize, usize),
}

/// The pointers `all` holds from `start` on outside the fired-log spans of the asks marked for `bit`, each recorded delta expanded, sorted with repeats collapsed. A run of one pointer is collapsed as it is copied, so the sort sees fewer.
fn kept_outside(
    all: &[Logged],
    deltas: &DeltaPool,
    start: usize,
    asks: &[MarkedAsk],
    bit: u32,
) -> Vec<Pointer> {
    let mut kept: Vec<Pointer> = Vec::new();
    let mut keep = |items: &[Logged]| {
        for item in items {
            match *item {
                Logged::Fired(pointer) => {
                    if kept.last() != Some(&pointer) {
                        kept.push(pointer);
                    }
                }
                Logged::Delta(id) => kept.extend_from_slice(deltas.get(id)),
                Logged::Reads(_) => {}
            }
        }
    };
    let mut at = start;
    for ask in asks.iter().filter(|ask| ask.groups & bit != 0) {
        keep(&all[at..ask.log.0]);
        at = ask.log.1;
    }
    keep(&all[at..]);
    kept.sort_unstable();
    kept.dedup();
    kept
}

/// Where a delta's engine reads published verdicts: the shared memo that carries them, the group its exclusion matches, and the runes that group marks, as flags by rune-field ordinal.
#[derive(Debug)]
struct VerdictSource {
    memo: usize,
    group: usize,
    marked: Rc<[bool]>,
}

/// A published verdict a shared memo admits for a probe: the step `default`'s probe stopped at, the runes whose asks the delta runs itself, and the fired delta of every other ask.
pub(crate) struct ServedVerdict {
    pub(crate) stop: u32,
    pub(crate) marked: Rc<[bool]>,
    delta: DeltaId,
}

/// What one closed capture returns: the ids of the pointers the evaluation fired, in first-fired order, and of the set of runes and classes it read, both interned in the engine's pools. The read set is the empty set's id in an engine that journals no reads ([`Engine::set_read_journal`]), and the delta is the empty delta's id in an engine that journals no deltas ([`Engine::set_delta_journal`]).
struct Captured {
    delta: DeltaId,
    reads: ReadsId,
}

/// One item of the fired log: a pointer that fired, or a recorded delta or read set taken whole by id, which a memo hit or a closed inner capture journals in place of its members. [`Engine::end_capture`] expands the ids, so a capture's delta and read set are what journaling every member would have given.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Logged {
    Fired(Pointer),
    Delta(DeltaId),
    Reads(ReadsId),
}

/// The buffers [`Engine::end_capture`] expands a closing capture's log into, kept on the engine and cleared on each use so a close allocates nothing once they have grown to one evaluation's size. A capture's delta measures a few dozen pointers and its log a few distinct recorded sets at most, so the delta itself and a list of the expanded ids are searched in place of hash sets.
#[derive(Debug, Default)]
struct CaptureScratch {
    expanded: Vec<u32>,
    delta: Vec<Pointer>,
    reads: Vec<Read>,
}

/// What the trace memo holds per window: two-byte indexes into the memo's settled and notes pools, four-byte indexes into [`Engine::deltas`] and the engine's reads pool, and one byte packing the prospect, the joint flag and the stage. That is sixteen bytes at four-byte alignment, with no heap. Packing the three fields into a byte saves nothing alone, because the alignment pads it. The two-byte indexes are what take the entry from twenty bytes to sixteen. An instrumented run of an earlier layout (issue #165), which held the whole [`TransitionTrace`] and a boxed delta per entry, measured over a million entries per configuration naming a couple of hundred distinct settled records, about a hundred distinct notes lists and a few tens of thousands of distinct deltas. The ranking is stored separately in [`TraceMemo::rankings`], because only an engine built with [`EngineModes::explain_ranking`] has one, and neither the fixpoint nor the string replay is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct TraceEntry {
    pub(crate) settled: SettledId,
    pub(crate) notes: NotesId,
    pub(crate) delta: DeltaId,
    pub(crate) reads: ReadsId,
    /// The prospect bit at the bottom (the term is a junction count of zero or one), the joint flag above it, and the stage's ordinal, at most six, from bit two up. [`TraceEntry::prospect`], [`TraceEntry::joint_tiebreak`] and [`TraceEntry::decided_stage`] read them back, and a packed snapshot codes the byte as it is ([`crate::memo::SnapshotEntries`]).
    pub(crate) packed: u8,
}

impl TraceEntry {
    /// One entry over its four ids and the three packed fields. The prospect is passed as the `i64` the ranking sums, and a value outside zero or one panics.
    pub(crate) fn new(
        settled: SettledId,
        notes: NotesId,
        delta: DeltaId,
        reads: ReadsId,
        prospect: i64,
        joint_tiebreak: bool,
        decided_stage: DecidedStage,
    ) -> Self {
        let prospect = u8::try_from(prospect)
            .ok()
            .filter(|term| *term <= 1)
            .expect("a prospect is a junction count, zero or one");
        Self {
            settled,
            notes,
            delta,
            reads,
            packed: prospect | (u8::from(joint_tiebreak) << 1) | (decided_stage.ordinal() << 2),
        }
    }

    /// The prospect the ranking summed for this window, zero or one.
    pub(crate) fn prospect(self) -> i8 {
        (self.packed & 1) as i8
    }

    /// Whether the final tiebreak decided between a joining and a non-joining candidate.
    pub(crate) fn joint_tiebreak(self) -> bool {
        self.packed & 2 != 0
    }

    /// The stage that decided the window.
    pub(crate) fn decided_stage(self) -> DecidedStage {
        DecidedStage::from_ordinal(self.packed >> 2)
            .expect("a packed entry holds one of the seven stages")
    }
}

/// The window memo and its fired journal, with the settled and notes pools its entries index. The delta is an id in the entry, not a second map on the same twenty-byte key, which would cost the key and its hash-table slack again for a value only read with its trace. It resolves through [`Engine::deltas`] because the candidate, closure and prospect memos store their deltas in the same table (issue #167). The pools belong to the memo, not to a fixpoint, because the memo lives no longer than a fixpoint and is released as one piece. The entries are a [`ShardedMap`], because a configuration's memo grows to tens of millions of windows and one table's doubling near the end of an enumeration would hold the whole old table beside the new one; a memo held to a [`TraceCeiling`] keeps each shard's table at the ceiling's share and forgets windows to stay there. `rankings` uses the same key and is filled only when the engine records rankings, so a fixpoint's memo has no ranking slot per entry, and an explain-mode hit returns the ranking its miss recorded.
#[derive(Clone, Debug, Default)]
struct TraceMemo {
    entries: TraceTable,
    settled: SettledPool,
    notes: NotesPool,
    rankings: HashMap<TraceKey, Box<TraceRanking>>,
    /// What holds the entries to a [`TraceCeiling`], or `None` for a memo that keeps every window.
    bound: Option<TraceBound>,
}

/// A trace memo's [`TraceCeiling`] at work: the shards' bookkeeping, and whether the windows with concrete deep slots are left out.
#[derive(Clone, Debug)]
struct TraceBound {
    shards: ShardCeiling,
    skip_concrete_deep: bool,
}

impl TraceMemo {
    /// An empty memo, held to `ceiling` when there is one.
    fn within(ceiling: Option<TraceCeiling>) -> Self {
        Self {
            bound: ceiling.map(|ceiling| TraceBound {
                shards: ShardCeiling::new(ceiling.buckets),
                skip_concrete_deep: ceiling.skip_concrete_deep,
            }),
            ..Self::default()
        }
    }

    /// Record one settled window: the trace's settled record and notes stored in the pools, the ranking stored separately when the trace has one, and the ids of the delta and read set the capture journaled. A memo held to a ceiling stores nothing for a window its ceiling leaves out, and returns whether a shard made room for the entry.
    fn insert(
        &mut self,
        key: TraceKey,
        trace: &TransitionTrace,
        delta: DeltaId,
        reads: ReadsId,
    ) -> bool {
        if self
            .bound
            .as_ref()
            .is_some_and(|bound| bound.skip_concrete_deep && key.concrete_deep_slots())
        {
            return false;
        }
        let entry = TraceEntry::new(
            self.settled.intern(&trace.settled),
            self.notes.intern_slice(&trace.notes),
            delta,
            reads,
            trace.prospect,
            trace.joint_tiebreak,
            trace.decided_stage,
        );
        if let Some(ranking) = &trace.ranking {
            self.rankings.insert(key, ranking.clone());
        }
        match self.bound.as_ref() {
            Some(bound) => self.entries.insert_within(&key, entry, bound.shards),
            None => {
                self.entries.insert(&key, entry);
                false
            }
        }
    }

    /// The trace one entry stands for, rebuilt from the pools as its miss returned it: the settled record and the notes cloned out, the prospect widened back to `i64`, and the ranking read from the side map when one was recorded.
    fn trace(&self, key: &TraceKey, entry: TraceEntry) -> TransitionTrace {
        TransitionTrace {
            settled: self.settled.get(entry.settled).clone(),
            joint_tiebreak: entry.joint_tiebreak(),
            prospect: i64::from(entry.prospect()),
            decided_stage: entry.decided_stage(),
            notes: self.notes.get(entry.notes).to_vec(),
            ranking: self.rankings.get(key).cloned(),
        }
    }
}

/// One settlement engine per (spec, feature configuration).
pub struct Engine<'i> {
    index: &'i SpecIndex,
    features: HashSet<Sym>,
    follower_prefer_deep_slot: RightToken,
    simulated_prospect: bool,
    follower_prefer_slots: bool,
    simulated_prospect_fallbacks: u64,
    /// Whether the window being settled lies beneath a simulated prospect's replay, whose fallback discards whatever the replay raises unread ([`Engine::prospect_uncached`]). An E-UNACCEPTED-EXIT raised there carries no text, because the left's cell label is the costliest part of a message nothing would read. It is set only for the replay's call and restored as the call returns, so a window settled anywhere else formats its message whole.
    replay_errors_discarded: bool,
    fired: HashSet<Pointer>,
    fired_log: Option<Vec<Logged>>,
    capture_starts: Vec<usize>,
    capture_scratch: CaptureScratch,
    /// Spare candidate and score lists that a window's ranking and a follower prefer borrow and give back, about one of each per level of the recursion through the prospect's replay, so a settled window allocates no list once they have grown.
    cell_buffers: Vec<Vec<Candidate>>,
    ranked_buffers: Vec<Vec<RankedCandidate>>,
    /// The buffers a window's prefer stages read the follower through ([`FollowerReads`]), lent to one window at a time.
    follower_reads: FollowerReads<'i>,
    /// Each eliminating record's `file:path` text, formatted the first time a window's notes name it. One entry per authored record that eliminates a candidate.
    pointer_texts: HashMap<Pointer, String>,
    /// The table every memoized fired delta is stored in, whichever memo journaled it. The trace, candidate, prospect and closure memos all hold [`DeltaId`]s into it, so a delta journaled by several memos is held once. It belongs to the engine because the closure and prospect memos store entries in every mode. Outside trace-memo mode nothing is journaled and there is no trace memo, and those two memos store the empty delta here, so the pool never grows past that one delta (issue #167). An engine that journals no deltas ([`Engine::set_delta_journal`]) holds the empty delta alone. [`Engine::release_memos`] resets the pool with every memo that indexes it, so no id outlives its table.
    deltas: DeltaPool,
    /// The table every memoized read set is stored in (issue #184): the runes and classes an evaluation read from the spec, journaled by the index's accessors while the capture was open ([`crate::index`]), so a memo entry records which runes and classes its result depends on. Released with the delta pool, and detached into a snapshot with it. An engine that journals no reads ([`Engine::set_read_journal`]) holds the empty set alone.
    reads: ReadsPool,
    /// Where the read journal stood when each open capture began, one per open capture beside [`Engine::capture_starts`], while the engine journals reads.
    read_starts: Vec<usize>,
    /// Whether a capture journals what its evaluation read ([`Engine::set_read_journal`]). On by default; the table fixpoint turns it off for an engine whose memo no other engine reads and which publishes no verdicts, since nothing reads its read sets, and every memo entry then records the empty set.
    read_journal: bool,
    /// Whether a capture journals the pointers its evaluation fired as a delta ([`Engine::set_delta_journal`]). On by default; the table fixpoint turns it off with the read journal, since an own entry's delta reaches only the deltas of enclosing captures, never [`Engine::fired`], whose pointers [`Engine::record_pointer`] inserts as they fire. Off, every memo entry records the empty delta and no firing enters the fired log.
    delta_journal: bool,
    /// Each small memo stores its fired delta beside its verdict, as an id into [`Engine::deltas`], instead of in a second map on the same key: the delta is only read with its verdict, and a second table would pay for the key and its hash-table slack twice.
    closure_cache: HashMap<ClosureKey, (bool, DeltaId, ReadsId)>,
    candidates_cache: CandidatesMemo,
    /// The prospect memo: the term as an `i8`, since it is zero or one, beside the ids of its fired delta and read set (issue #166). With a trace memo in simulated-prospect mode it holds only the asks whose replayed settlement raised. A settling ask's answer is one field of a window the trace memo holds, so [`Engine::prospect`] skips the entry and reads the trace memo on the next ask. A probe's ask, whose window the trace memo also skips (issue #168), settles the window again, which the probes' own memos make rare.
    prospect_cache: HashMap<ProspectKey, (i8, DeltaId, ReadsId)>,
    /// How many entries the prospect memo and the candidate memo each hold before they are cleared ([`MemoCeilings`]), `usize::MAX` without a ceiling, and how many times each has been cleared, for the cache stats.
    prospect_ceiling: usize,
    candidates_ceiling: usize,
    prospect_clears: u64,
    candidates_clears: u64,
    exit_sources_cache: HashMap<StanceId, Vec<ExitSource<'i>>>,
    pairing_sets: HashMap<StanceId, PairingSets>,
    /// Each prefer record's match set as the ranking has expanded it, keyed by the record's address in the spec and its owner. A match set is a pure function of the two, and the spec outlives the engine, so the table holds at most one set per authored prefer record.
    match_sets: HashMap<(usize, Sym), specificity::MatchSet>,
    explain_ranking: bool,
    /// The window memo, present only in trace-memo mode. It is the engine's largest collection and sets the enumeration's peak memory, which is why its entries are ids into the [`TraceMemo`] pools instead of whole traces (issue #165). A hit rebuilds the trace from the pools, and the caller sees the same trace a stored one would give.
    trace_cache: Option<TraceMemo>,
    /// The ceiling the trace memo is held to, which the empty memo [`Engine::release_memos`] and [`Engine::take_memo`] leave in its place is held to as well, and how many times a shard has made room, for the cache stats.
    trace_ceiling: Option<TraceCeiling>,
    trace_evictions: u64,
    /// Finished memos of other enumerations this engine may read, in lookup order, each behind an exclusion that says which keys it may not supply ([`crate::memo`]). A window the engine's own memo misses is looked up here before it is settled. A hit is returned, with its delta replayed, as an own hit is, but is not copied into the own memo: the shared memos are read-only across a whole fan-out, and copying each hit would rebuild the memory the sharing saves.
    shared_memos: Vec<SharedMemo>,
    /// Per shared memo, which of its delta ids this engine has already added to its fired set, so a second hit on the same shared delta skips the set.
    shared_memo_fired: Vec<Vec<bool>>,
    /// How many windows each shared memo supplied, in lookup order, for the cache stats.
    shared_memo_hits: Vec<u64>,
    /// Per shared memo, this engine's cache of its decoded blocks and the counts of its gets ([`crate::memo::StoreReader`]), in lookup order.
    shared_memo_stores: Vec<StoreReader>,
    /// The liveness verdicts this engine publishes, present only while it publishes them ([`Engine::publish_verdicts`]). Their delta ids index this engine's delta pool, so they leave with the trace memo's snapshot.
    publication: Option<Publication>,
    /// Where this engine is served published verdicts, when a shared memo carries them for its exclusion.
    verdict_source: Option<VerdictSource>,
    /// How many probes a published verdict answered, how many it was served for but disagreed with on a rerun ask, how many the shared memo held a verdict for but not for this engine's group, and how many it held none for, for the cache stats.
    shared_verdict_hits: u64,
    shared_verdict_divergences: u64,
    shared_verdict_refusals: u64,
    shared_verdict_misses: u64,
    /// Whether the fourth-slot prospect probe groups its sweep, and what the grouping did.
    grouped_sweeps: GroupedSweeps,
    sweep_stats: SweepStats,
    /// Whether a grouped sweep's recording ask is running, the only time a swept token exists outside a memo key, so a call checks its arguments for one only then.
    recording: bool,
}

impl<'i> Engine<'i> {
    /// An engine over one spec and one feature configuration, in the default modes: `simulated_prospect` and `follower_prefer_slots` on, the follower prefer's deep slot `UNKNOWN`, and no trace memo.
    pub fn new(index: &'i SpecIndex, features: impl IntoIterator<Item = Sym>) -> Self {
        Self::with_modes(index, features, EngineModes::default())
    }

    /// An engine with explicit modes.
    pub fn with_modes(
        index: &'i SpecIndex,
        features: impl IntoIterator<Item = Sym>,
        modes: EngineModes,
    ) -> Self {
        Self {
            index,
            features: features.into_iter().collect(),
            follower_prefer_deep_slot: modes.follower_prefer_deep_slot,
            simulated_prospect: modes.simulated_prospect,
            follower_prefer_slots: modes.follower_prefer_slots,
            simulated_prospect_fallbacks: 0,
            replay_errors_discarded: false,
            fired: HashSet::default(),
            fired_log: modes.trace_memo.then(Vec::new),
            capture_starts: Vec::new(),
            capture_scratch: CaptureScratch::default(),
            cell_buffers: Vec::new(),
            ranked_buffers: Vec::new(),
            follower_reads: FollowerReads::default(),
            pointer_texts: HashMap::default(),
            deltas: DeltaPool::default(),
            reads: ReadsPool::default(),
            read_starts: Vec::new(),
            read_journal: true,
            delta_journal: true,
            closure_cache: HashMap::default(),
            candidates_cache: CandidatesMemo::default(),
            prospect_cache: HashMap::default(),
            prospect_ceiling: modes.memo_ceilings.map_or(usize::MAX, |ceilings| {
                MemoCeilings::entries(ceilings.prospect_buckets)
            }),
            candidates_ceiling: modes.memo_ceilings.map_or(usize::MAX, |ceilings| {
                MemoCeilings::entries(ceilings.candidates_buckets)
            }),
            prospect_clears: 0,
            candidates_clears: 0,
            exit_sources_cache: HashMap::default(),
            pairing_sets: HashMap::default(),
            match_sets: HashMap::default(),
            explain_ranking: modes.explain_ranking,
            trace_cache: modes
                .trace_memo
                .then(|| TraceMemo::within(modes.trace_ceiling)),
            trace_ceiling: modes.trace_ceiling,
            trace_evictions: 0,
            shared_memos: Vec::new(),
            shared_memo_fired: Vec::new(),
            shared_memo_hits: Vec::new(),
            shared_memo_stores: Vec::new(),
            publication: None,
            verdict_source: None,
            shared_verdict_hits: 0,
            shared_verdict_divergences: 0,
            shared_verdict_refusals: 0,
            shared_verdict_misses: 0,
            grouped_sweeps: GroupedSweeps::Off,
            sweep_stats: SweepStats::default(),
            recording: false,
        }
    }

    /// Give this engine the finished memos it may read windows from, in lookup order, with a cache of `cache_blocks` decoded blocks for each ([`crate::memo::SNAPSHOT_CACHE_BLOCKS`] in a table build unless the caller sets another). Only a trace-memo engine reads them, because only it journals and so can replay a shared memo hit's delta. Attaching them to any other engine panics.
    pub fn attach_shared_memos(&mut self, memos: Vec<SharedMemo>, cache_blocks: usize) {
        assert!(
            self.trace_cache.is_some(),
            "a shared memo can only answer an engine that journals, which is the trace-memo engine"
        );
        self.shared_memo_fired = memos
            .iter()
            .map(|shared| vec![false; shared.memo.deltas.len()])
            .collect();
        self.shared_memo_hits = vec![0; memos.len()];
        self.shared_memo_stores = memos
            .iter()
            .map(|shared| StoreReader::new(cache_blocks, shared.memo.entries.block_records()))
            .collect();
        self.verdict_source = memos.iter().enumerate().find_map(|(memo, shared)| {
            if !shared.excluded.classes().is_empty() {
                return None;
            }
            let group = shared
                .memo
                .verdicts
                .groups
                .iter()
                .position(|group| group == shared.excluded.runes())?;
            Some(VerdictSource {
                memo,
                group,
                marked: Rc::from(shared.excluded.named()),
            })
        });
        self.shared_memos = memos;
    }

    /// How many windows the shared memos supplied so far.
    pub fn shared_memo_hits(&self) -> u64 {
        self.shared_memo_hits.iter().sum()
    }

    /// How many windows each shared memo supplied, in lookup order, since they were attached.
    pub fn shared_memo_hits_by_id(&self) -> &[u64] {
        &self.shared_memo_hits
    }

    /// Each shared memo's store as this engine reads it, in lookup order, since they were attached: its cache's size and its gets' counts, which the cache stats' `shared_memo_store` lines report.
    pub(crate) fn shared_memo_stores(&self) -> &[StoreReader] {
        &self.shared_memo_stores
    }

    /// Detach this engine's trace memo: the entries packed under `packing` ([`crate::memo::SnapshotEntries`]), with the tables their ids index and every fired delta and read set the engine stored, and the liveness verdicts it published, compacted into their own tables. The candidate, closure and prospect memos are released before the packing, as [`Engine::release_memos`] releases them, because they index the delta table that leaves with the snapshot. The live trace map is drained one shard at a time into an array, each shard's table freed once its entries have moved; the array is sorted in place and coded block by block, and dropped once the blocks are coded. The engine stops publishing verdicts here, since a verdict captured later could read windows the snapshot lacks. Returns `None` for an engine without a trace memo, and the packing's refusal for a key it cannot code. Panics on an engine that journals no reads ([`Engine::set_read_journal`]), because every entry would carry the empty read set, which a reader's exclusion admits whatever the evaluation read, and on an engine that journals no deltas ([`Engine::set_delta_journal`]), because a reader replays each entry's delta into its own fired set in place of what the evaluation fired. The shared memos are not included: a snapshot holds only what this engine settled, and a caller that wants the union reads the shared memos beside it.
    pub fn take_memo(&mut self, packing: SnapshotPacking) -> Result<Option<MemoSnapshot>, String> {
        let Some(memo) = self.trace_cache.take() else {
            return Ok(None);
        };
        assert!(
            self.read_journal,
            "a snapshot's reader refuses entries by what they read, which only an engine that journals reads records"
        );
        assert!(
            self.delta_journal,
            "a snapshot's reader replays each entry's fired delta into its fired set, which only an engine that journals deltas records"
        );
        let deltas = std::mem::take(&mut self.deltas);
        let reads = std::mem::take(&mut self.reads);
        self.trace_cache = Some(TraceMemo::within(self.trace_ceiling));
        self.candidates_cache = CandidatesMemo::default();
        self.prospect_cache = HashMap::default();
        self.closure_cache = HashMap::default();
        let (verdicts, verdict_pooled) = self.publication.take().map_or_else(
            || (SnapshotVerdicts::default(), 0),
            |publication| {
                let mut records = publication.records;
                records.shrink_to_fit();
                let verdicts = SnapshotVerdicts {
                    groups: publication.groups,
                    records,
                    slots: publication.slots.into_boxed_slice(),
                };
                (verdicts, publication.pooled)
            },
        );
        Ok(Some(MemoSnapshot {
            entries: SnapshotEntries::release(memo.entries, packing)?,
            settled: memo.settled.into_table(),
            notes: memo.notes.into_table(),
            deltas: deltas.table,
            reads: reads.table,
            verdicts,
            verdict_pooled,
        }))
    }

    /// The indexed spec this engine settles against.
    pub fn index(&self) -> &'i SpecIndex {
        self.index
    }

    /// The stylistic sets active in this configuration.
    pub fn features(&self) -> &HashSet<Sym> {
        &self.features
    }

    /// Whether the third join-count term is the follower's simulated transition or the candidacy estimate.
    pub fn simulated_prospect(&self) -> bool {
        self.simulated_prospect
    }

    /// Whether follower prefers read the window's slots shifted by one.
    pub fn follower_prefer_slots(&self) -> bool {
        self.follower_prefer_slots
    }

    /// The pin a follower prefer's beyond-`right1` slots take when [`Engine::follower_prefer_slots`] is off.
    pub fn follower_prefer_deep_slot(&self) -> RightToken {
        self.follower_prefer_deep_slot
    }

    /// How often a simulated prospect's replayed settlement raised and fell back to the candidacy estimate. Diagnostic only.
    pub fn simulated_prospect_fallbacks(&self) -> u64 {
        self.simulated_prospect_fallbacks
    }

    /// Whether this engine memoizes whole windows and journals a delta per memoized evaluation.
    pub fn trace_memo(&self) -> bool {
        self.trace_cache.is_some()
    }

    /// How many times the prospect memo has been cleared at its ceiling.
    pub fn prospect_memo_clears(&self) -> u64 {
        self.prospect_clears
    }

    /// How many times the candidate memo has been cleared at its ceiling.
    pub fn candidates_memo_clears(&self) -> u64 {
        self.candidates_clears
    }

    /// How many times a shard of the trace memo has made room at its ceiling, by a clear.
    pub fn trace_memo_evictions(&self) -> u64 {
        self.trace_evictions
    }

    /// Drop every memo this engine holds, keeping the fired set and the small per-stance tables. After a fixpoint's last trace comes a drain and sort of the whole product, and keeping the window memos alive through it would set the enumeration's peak memory.
    ///
    /// Every memo is a pure cache: each entry replays the pointers its computation fired, so after a release the next evaluation fires them again, and no later result changes. A caller that reports the fired set, such as the table fixpoint, reads [`Engine::fired`] before releasing, so evaluations after the release are left out of the report. Each memo's pools go with its entries, since an id means nothing without its table, and the delta and reads pools go with every memo that indexes them.
    pub fn release_memos(&mut self) {
        self.trace_cache = self
            .trace_cache
            .as_ref()
            .map(|_| TraceMemo::within(self.trace_ceiling));
        self.candidates_cache = CandidatesMemo::default();
        self.prospect_cache = HashMap::default();
        self.closure_cache = HashMap::default();
        self.deltas = DeltaPool::default();
        self.reads = ReadsPool::default();
        self.publication = None;
    }

    /// Every authored record that fired under this configuration: refusals that removed a candidate, unlocks that granted a capability, row scopes that admitted a side, and the adjustments, prefers and resolves that shaped a committed cell. The dead-policy check reads this. Iteration order never reaches an output, so a hash set is enough.
    pub fn fired(&self) -> &HashSet<Pointer> {
        &self.fired
    }

    /// The fired-pointer delta this engine journaled while settling one window, in first-fired order, or `None` when this engine's memo does not hold the window: it was never traced through this engine, or a memo held to a [`TraceCeiling`] forgot it or never stored it. The corpus carries this per-window delta beside its result. It exists only in trace-memo mode, and it is the empty delta for every window an engine that journals no deltas holds ([`Engine::set_delta_journal`]).
    pub fn trace_delta(
        &self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
    ) -> Option<&[Pointer]> {
        let memo = self.trace_cache.as_ref()?;
        let entry = memo
            .entries
            .get(&Self::trace_key(left, token.key_ordinal()?, slots))?;
        Some(self.deltas.get(entry.delta))
    }

    /// The runes and classes this engine read while settling one window, as the set its capture journaled, or `None` when this engine's memo does not hold the window: it was never traced through this engine, or a memo held to a [`TraceCeiling`] forgot it or never stored it. An engine that journals no reads ([`Engine::set_read_journal`]) returns the empty set for every window it holds.
    pub fn trace_reads(
        &self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
    ) -> Option<&[Read]> {
        let memo = self.trace_cache.as_ref()?;
        let entry = memo
            .entries
            .get(&Self::trace_key(left, token.key_ordinal()?, slots))?;
        Some(self.reads.get(entry.reads))
    }

    /// Every memo this engine holds, as `--cache-stats` reports them: each one's length and capacity, the trace memo's capacity being the windows its shards hold before one of them doubles ([`TraceTable::capacity`]). The rows follow the fields' declaration order, each memo's pools after its entries, so two runs' cache stats line up row for row.
    pub fn cache_stats(&self) -> Vec<CacheSize> {
        let mut out = vec![
            CacheSize::of("fired", self.fired.len(), self.fired.capacity()),
            CacheSize::of("deltas", self.deltas.len(), self.deltas.capacity()),
            CacheSize::of("reads", self.reads.len(), self.reads.capacity()),
            CacheSize::of(
                "closure_cache",
                self.closure_cache.len(),
                self.closure_cache.capacity(),
            ),
            CacheSize::of(
                "candidates_cache",
                self.candidates_cache.entries.len(),
                self.candidates_cache.entries.capacity(),
            ),
            CacheSize::of(
                "candidate_lists",
                self.candidates_cache.candidates.len(),
                self.candidates_cache.candidates.capacity(),
            ),
            CacheSize::of(
                "elimination_lists",
                self.candidates_cache.eliminations.len(),
                self.candidates_cache.eliminations.capacity(),
            ),
            CacheSize::of(
                "prospect_cache",
                self.prospect_cache.len(),
                self.prospect_cache.capacity(),
            ),
            CacheSize::of(
                "exit_sources_cache",
                self.exit_sources_cache.len(),
                self.exit_sources_cache.capacity(),
            ),
            CacheSize::of(
                "pairing_sets",
                self.pairing_sets.len(),
                self.pairing_sets.capacity(),
            ),
        ];
        if let Some(publication) = self.publication.as_ref() {
            out.push(CacheSize::of(
                "verdicts",
                publication.records.len(),
                publication.records.capacity(),
            ));
            out.push(CacheSize::of(
                "verdict_slots",
                publication.slots.len(),
                publication.slots.capacity(),
            ));
        }
        if let Some(memo) = self.trace_cache.as_ref() {
            out.push(CacheSize::of(
                "trace_cache",
                memo.entries.len(),
                memo.entries.capacity(),
            ));
            out.push(CacheSize::of(
                "trace_settled",
                memo.settled.len(),
                memo.settled.capacity(),
            ));
            out.push(CacheSize::of(
                "trace_notes",
                memo.notes.len(),
                memo.notes.capacity(),
            ));
            out.push(CacheSize::of(
                "trace_rankings",
                memo.rankings.len(),
                memo.rankings.capacity(),
            ));
        }
        out
    }

    /// How many bytes of elimination description the candidate and trace memos hold: explain-only text that a run which never reads a ranking still stores. It is counted, not estimated, because it decides whether formatting the descriptions is worth the memory. The candidate memo's part counts each distinct list in its elimination pool once, however many entries name it, because that is what is held (issue #167).
    pub fn elimination_text_bytes(&self) -> usize {
        let cached: usize = self
            .candidates_cache
            .eliminations
            .lists()
            .iter()
            .flatten()
            .map(|elimination| elimination.description.len())
            .sum();
        let traced: usize = self
            .trace_cache
            .iter()
            .flat_map(|memo| memo.rankings.values())
            .flat_map(|ranking| ranking.eliminations.iter())
            .map(|elimination| elimination.description.len())
            .sum();
        cached + traced
    }

    // --- the fired journal ---------------------------------------------------

    fn record_pointer(&mut self, pointer: Pointer) {
        if self.delta_journal
            && !self.capture_starts.is_empty()
            && let Some(log) = self.fired_log.as_mut()
        {
            log.push(Logged::Fired(pointer));
        }
        self.fired.insert(pointer);
    }

    fn record_fired(&mut self, provenance: Option<&Provenance>) {
        if let Some(provenance) = provenance {
            self.record_pointer(Pointer::of(provenance));
        }
    }

    fn begin_capture(&mut self) {
        let log = self
            .fired_log
            .as_ref()
            .expect("captures only open in trace-memo mode");
        self.capture_starts.push(log.len());
        if self.read_journal {
            self.read_starts.push(crate::index::journal_len());
            crate::index::journal_arm(true);
        }
    }

    /// Close the innermost capture and return what fired inside it, deduplicated keeping each pointer's first firing, with the set of runes and classes read inside it, both interned. A capture made of one recorded delta or read set returns its id without expanding it. When an enclosing capture stays open, the closed capture's slice of both journals is replaced by the two ids, which the enclosing capture expands to the same pointers in the same first-fired order and the same reads. When the outermost capture closes, both journals are emptied, so neither grows past one top-level evaluation. An engine that journals no reads ([`Engine::set_read_journal`]) takes no slice of the read journal, which its captures never switch on, and returns the empty set's id as the read set; an engine that journals no deltas ([`Engine::set_delta_journal`]) logs no firing and returns the empty delta's id.
    fn end_capture(&mut self) -> Captured {
        let start = self
            .capture_starts
            .pop()
            .expect("every end_capture closes a begin_capture");
        let read_start = self.read_journal.then(|| {
            self.read_starts
                .pop()
                .expect("every end_capture closes a begin_capture")
        });
        let log = self
            .fired_log
            .as_mut()
            .expect("captures only open in trace-memo mode");
        let logged = &log[start..];
        let delta = if self.delta_journal {
            close_delta(logged, &mut self.deltas, &mut self.capture_scratch)
        } else {
            match self.deltas.empty {
                Some(empty) => empty,
                None => self.deltas.intern(&[]),
            }
        };
        let reads = match read_start {
            Some(read_start) => close_reads(
                logged,
                read_start,
                &mut self.reads,
                &mut self.capture_scratch,
            ),
            None => match self.reads.empty {
                Some(empty) => empty,
                None => self.reads.intern(&[]),
            },
        };
        if self.capture_starts.is_empty() {
            log.clear();
            if read_start.is_some() {
                crate::index::journal_clear();
                crate::index::journal_arm(false);
            }
        } else {
            log.truncate(start);
            if let Some(read_start) = read_start {
                crate::index::journal_truncate(read_start);
            }
            if !self.deltas.names_nothing(delta) {
                log.push(Logged::Delta(delta));
            }
            if !self.reads.names_nothing(reads) {
                log.push(Logged::Reads(reads));
            }
        }
        Captured { delta, reads }
    }

    /// Abandon the innermost capture. A raising evaluation records no delta, since it is never cached, but its firings stay journaled for any enclosing capture, because they fired during that evaluation and a fresh evaluation would fire them again. A simulated prospect whose replayed settlement succeeds also discards its capture instead of closing it (issue #166): everything it journaled belongs to the follower's window, which the trace memo holds under its own delta, so the enclosing window's delta is unchanged.
    fn abort_capture(&mut self) {
        self.capture_starts.pop();
        self.read_starts.pop();
        if self.capture_starts.is_empty() {
            self.fired_log
                .as_mut()
                .expect("captures only open in trace-memo mode")
                .clear();
            if self.read_journal {
                crate::index::journal_clear();
                crate::index::journal_arm(false);
            }
        }
    }

    // --- published liveness verdicts -----------------------------------------------

    /// Capture every liveness verdict this engine's probes compute from here on, for the snapshot [`Engine::take_memo`] returns, published for each of `groups`: the unlocking-rune sets of the deltas that will read it, each named once. The table build sets this on `default` when some delta reads its memo ([`crate::liveness`]). Only a trace-memo engine journals, so only it can publish; setting it on any other engine panics, and so do more than thirty-two groups and an engine that journals no reads ([`Engine::set_read_journal`]) or no deltas ([`Engine::set_delta_journal`]), since [`Engine::end_verdict`] reads what each ask read and fired.
    pub fn publish_verdicts(&mut self, groups: Vec<HashSet<Sym>>) {
        assert!(
            self.trace_cache.is_some(),
            "a verdict is published with what it fired, which only the trace-memo engine journals"
        );
        assert!(
            groups.len() <= 32,
            "a verdict's groups fit one word of bits"
        );
        assert!(
            self.read_journal,
            "a published verdict reads what its asks read, which only an engine that journals reads records"
        );
        assert!(
            self.delta_journal,
            "a published verdict carries what its asks fired, which only an engine that journals deltas records"
        );
        let index = self.index;
        let mut marks: Vec<u32> = Vec::new();
        let mut read_marks: Vec<(Sym, u32)> = Vec::new();
        for (bit, group) in groups.iter().enumerate() {
            for rune in group {
                if let Some(ordinal) = index.rune_ordinal(*rune) {
                    let at = usize::from(ordinal.get());
                    if marks.len() <= at {
                        marks.resize(at + 1, 0);
                    }
                    marks[at] |= 1 << bit;
                }
                match read_marks.iter_mut().find(|(held, _)| held == rune) {
                    Some((_, bits)) => *bits |= 1 << bit,
                    None => read_marks.push((*rune, 1 << bit)),
                }
            }
        }
        read_marks.sort_unstable();
        self.publication = Some(Publication {
            groups,
            marks: marks.into_boxed_slice(),
            read_marks: read_marks.into_boxed_slice(),
            records: HashMap::default(),
            slots: Vec::new(),
            pooled: 0,
            open: None,
        });
    }

    /// How many bytes the verdicts this engine publishes hold, as the snapshot [`Engine::take_memo`] returns will hold them: the record table's buckets, each a record and a control byte, at the power of two its capacity of seven eighths of them implies, the slot array, and the fired deltas the verdicts added to the delta pool. `None` while it publishes none.
    pub fn published_verdict_bytes(&self) -> Option<usize> {
        let publication = self.publication.as_ref()?;
        let buckets = (publication.records.capacity() * 8 / 7).next_power_of_two();
        Some(
            buckets * (size_of::<(VerdictKey, VerdictEntry)>() + 1)
                + publication.slots.len() * size_of::<Option<DeltaId>>()
                + publication.pooled,
        )
    }

    /// Whether this engine captures the verdicts its probes compute.
    pub(crate) fn publishes_verdicts(&self) -> bool {
        self.publication.is_some()
    }

    /// Whether some shared memo serves this engine published verdicts.
    pub(crate) fn reads_verdicts(&self) -> bool {
        self.verdict_source.is_some()
    }

    /// Open the capture around one probe this engine publishes under `key`, and return true; or return false and open nothing when the key names a rune of every group, since no delta that reads the verdict could be served it. The capture nests like any other, so the windows the probe settles record their own deltas as before. A probe never runs inside another.
    pub(crate) fn begin_verdict(&mut self, key: &VerdictKey) -> bool {
        let publication = self
            .publication
            .as_ref()
            .expect("a verdict is captured only while this engine publishes");
        assert!(
            publication.open.is_none(),
            "a probe runs inside no other probe"
        );
        if publication.groups.is_empty() {
            return false;
        }
        let every = u32::MAX >> (32 - publication.groups.len());
        let published = every & !publication.marked(key.runes_named());
        if published == 0 {
            return false;
        }
        self.begin_capture();
        let log = *self.capture_starts.last().expect("the capture just opened");
        let journal = *self.read_starts.last().expect("the capture just opened");
        self.publication.as_mut().expect("checked above").open = Some(OpenVerdict {
            log,
            journal,
            published,
            asks: Vec::new(),
        });
        true
    }

    /// Run one ask of a probe, whose varying runes, the swept token and the representative left, are `names`. While a published probe's capture is open, an ask naming a rune of some group it is published for is marked with the spans it wrote, so [`Engine::end_verdict`] leaves it out of that group's slot. Otherwise the ask just runs.
    pub(crate) fn probe_ask<T>(
        &mut self,
        names: [Option<Ordinal>; 2],
        ask: impl FnOnce(&mut Self) -> T,
    ) -> T {
        let groups = match self.publication.as_ref() {
            Some(publication) => match publication.open.as_ref() {
                Some(open) => open.published & publication.marked(names.into_iter().flatten()),
                None => 0,
            },
            None => 0,
        };
        if groups == 0 {
            return ask(self);
        }
        let log = self.fired_log.as_ref().map_or(0, Vec::len);
        let journal = crate::index::journal_len();
        let answer = ask(self);
        let marked = MarkedAsk {
            groups,
            log: (log, self.fired_log.as_ref().map_or(0, Vec::len)),
            journal: (journal, crate::index::journal_len()),
        };
        self.publication
            .as_mut()
            .and_then(|publication| publication.open.as_mut())
            .expect("the capture is still open")
            .asks
            .push(marked);
        answer
    }

    /// Close the capture [`Engine::begin_verdict`] opened and publish the verdict under `key`, with the step the probe stopped at. A group's slot holds what the probe fired outside the asks naming one of the group's runes: what a delta in that group would fire running the asks it does not run itself. The slot is left empty where the key names one of those runes, or where those other asks read one, since a delta in that group would then settle some of their windows itself ([`crate::memo::Exclusion::names`], [`crate::memo::Exclusion::admits_reads`]). The fired delta is stored sorted, because a served verdict is replayed only into the fired set, which has no order, and sorted deltas intern to far fewer distinct entries.
    pub(crate) fn end_verdict(&mut self, key: VerdictKey, stop: u32) {
        let publication = self
            .publication
            .as_mut()
            .expect("a verdict is captured only while this engine publishes");
        let open = publication
            .open
            .take()
            .expect("begin_verdict opened the capture");
        let publication = self.publication.as_ref().expect("checked above");
        let every = u32::MAX >> (32 - publication.groups.len());
        let mut published = open.published;
        let log = self
            .fired_log
            .as_ref()
            .expect("captures only open in trace-memo mode");
        let reads = &self.reads;
        crate::index::journal_view(|journal| {
            let mut read = |span: &[Read], logged: &[Logged], counted: u32| {
                let recorded = logged.iter().filter_map(|item| match *item {
                    Logged::Reads(id) => Some(reads.get(id)),
                    _ => None,
                });
                for span in std::iter::once(span).chain(recorded) {
                    let mut last = None;
                    for &item in span {
                        if last != Some(item) {
                            last = Some(item);
                            published &= !(publication.read_marked(item) & counted);
                        }
                    }
                }
            };
            let (mut at, mut logged_at) = (open.journal, open.log);
            for ask in &open.asks {
                read(
                    &journal[at..ask.journal.0],
                    &log[logged_at..ask.log.0],
                    every,
                );
                read(
                    &journal[ask.journal.0..ask.journal.1],
                    &log[ask.log.0..ask.log.1],
                    !ask.groups,
                );
                (at, logged_at) = (ask.journal.1, ask.log.1);
            }
            read(&journal[at..], &log[logged_at..], every);
        });
        let count = publication.groups.len();
        let first = u32::try_from(publication.slots.len())
            .expect("a configuration publishes fewer than 2^32 verdict slots");
        let deltas = &mut self.deltas;
        let mut pooled = 0;
        let mut unmarked: Option<DeltaId> = None;
        let slots: Vec<Option<DeltaId>> = (0..count)
            .map(|group| {
                let bit = 1 << group;
                if published & bit == 0 {
                    return None;
                }
                let marked = open.asks.iter().any(|ask| ask.groups & bit != 0);
                if !marked && unmarked.is_some() {
                    return unmarked;
                }
                let held = deltas.len();
                let delta = kept_outside(log, deltas, open.log, &open.asks, bit);
                let bytes = size_of_val::<[Pointer]>(&delta) + size_of::<Box<[Pointer]>>();
                let id = deltas.intern(&delta);
                if deltas.len() > held {
                    pooled += bytes;
                }
                if !marked {
                    unmarked = Some(id);
                }
                Some(id)
            })
            .collect();
        let publication = self.publication.as_mut().expect("checked above");
        publication.pooled += pooled;
        if slots.iter().any(Option::is_some) {
            publication.slots.extend(slots);
            publication
                .records
                .insert(key, VerdictEntry { stop, slots: first });
        }
        self.abort_capture();
    }

    /// Abandon the capture [`Engine::begin_verdict`] opened, for a probe that raised. Nothing is published, as a raising window is never memoized.
    pub(crate) fn abort_verdict(&mut self) {
        if let Some(publication) = self.publication.as_mut() {
            publication.open = None;
        }
        self.abort_capture();
    }

    /// The verdict a shared memo published for this probe under the group this engine's exclusion matches, when it holds one and published it for that group: the key names none of the group's runes, and the asks naming none of them read none. `None` means the caller runs the probe, and so does a probe asked inside a capture, which a served verdict could not journal what it read into.
    pub(crate) fn shared_verdict(&mut self, key: &VerdictKey) -> Option<ServedVerdict> {
        let source = self.verdict_source.as_ref()?;
        if !self.capture_starts.is_empty() {
            return None;
        }
        let verdicts = &self.shared_memos[source.memo].memo.verdicts;
        let Some(entry) = verdicts.records.get(key).copied() else {
            self.shared_verdict_misses += 1;
            return None;
        };
        let Some(delta) = verdicts.slots[entry.slots as usize + source.group] else {
            self.shared_verdict_refusals += 1;
            return None;
        };
        Some(ServedVerdict {
            stop: entry.stop,
            marked: Rc::clone(&source.marked),
            delta,
        })
    }

    /// Take a served verdict whose rerun asks agreed with the probe that published it: replay what its other asks fired, as a shared window hit replays its entry.
    pub(crate) fn serve_verdict(&mut self, served: &ServedVerdict) {
        let source = self
            .verdict_source
            .as_ref()
            .expect("a verdict is served only from its source");
        let shared = &self.shared_memos[source.memo];
        replay_shared(
            &mut self.fired,
            &mut self.fired_log,
            &self.capture_starts,
            &mut self.shared_memo_fired[source.memo],
            served.delta,
            &shared.memo.deltas[served.delta.index()],
        );
        self.shared_verdict_hits += 1;
    }

    /// Count a served verdict one of whose rerun asks disagreed, so the caller ran the whole probe.
    pub(crate) fn diverged_from_verdict(&mut self) {
        self.shared_verdict_divergences += 1;
    }

    /// How many probes a published verdict answered.
    pub fn shared_verdict_hits(&self) -> u64 {
        self.shared_verdict_hits
    }

    /// How many probes ran whole because a rerun ask disagreed with the published verdict.
    pub fn shared_verdict_divergences(&self) -> u64 {
        self.shared_verdict_divergences
    }

    /// How many probes ran because the shared memo held their verdict but did not publish it for this engine's group.
    pub fn shared_verdict_refusals(&self) -> u64 {
        self.shared_verdict_refusals
    }

    /// How many probes ran because the shared memo held no verdict for them.
    pub fn shared_verdict_misses(&self) -> u64 {
        self.shared_verdict_misses
    }

    // --- condition matching ---------------------------------------------------

    fn left_exit_stroke(&self, left: &LeftContext) -> Option<Sym> {
        if left.kind != TokenKind::Letter {
            return None;
        }
        let settled = left.settled.as_ref()?;
        let junction = settled.junction?;
        let cell = &settled.cell;
        let index = self.index();
        index.rune(cell.rune)?;
        let id = index.stance_id(cell.rune, cell.stance).unwrap_or_else(|| {
            panic!(
                "{} declares no stance {}, exactly as rune.stances[…] raises KeyError",
                index.resolve(cell.rune),
                index.resolve(cell.stance)
            )
        });
        index.exit_row(id, junction).and_then(|(_, row)| row.stroke)
    }

    /// Whether a condition matches the resolved left neighbor. `junction` is the height of the join being decided between the left and this position — the candidate's entry, or `None` when unentered — which is what `joined_at:` and a from-scope condition read.
    pub fn cond_matches_left(
        &self,
        owner: Option<Sym>,
        cond: &Condition,
        left: &LeftContext,
        junction: Option<Sym>,
    ) -> Result<bool, SettleError> {
        let index = self.index();
        let vocab = index.vocab();
        if let Some(token) = cond.is_token {
            if token == vocab.boundary {
                if left.kind == TokenKind::Letter {
                    return Ok(false);
                }
            } else if vocab.kind(left.kind) != token {
                return Ok(false);
            }
        }
        let needs_letter = !cond.family.is_empty()
            || !cond.klass.is_empty()
            || !cond.stance.is_empty()
            || cond.joined_at.is_some()
            || cond.stroke.is_some();
        if needs_letter {
            if left.kind != TokenKind::Letter {
                return Ok(false);
            }
            let Some(settled) = left.settled.as_ref() else {
                return Ok(false);
            };
            let cell = &settled.cell;
            if !cond.family.is_empty() && !cond.family.contains(&cell.rune) {
                return Ok(false);
            }
            for klass in &cond.klass {
                if !index.class_members(*klass, owner)?.contains(&cell.rune) {
                    return Ok(false);
                }
            }
            if !cond.stance.is_empty() && !cond.stance.contains(&cell.stance) {
                return Ok(false);
            }
            if let Some(joined_at) = cond.joined_at
                && joined_at != vocab.height_state(junction)
            {
                return Ok(false);
            }
            if cond.stroke.is_some() && self.left_exit_stroke(left) != cond.stroke {
                return Ok(false);
            }
        }
        if cond.then.is_some() {
            return Err(SettleError::Plain(
                "left conditions cannot carry then: (only a right condition chains, up to the window depth)".to_owned(),
            ));
        }
        for excepted in &cond.except_ {
            if self.cond_matches_left(owner, excepted, left, junction)? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// Whether a condition matches the raw slots to the right. `tokens[0]` is the slot this condition tests. A `then:` hop recurses on the tail, and an `except:` entry tests the same slot with its own hops walking the same tail, so a chain reads one raw token per hop, the edge at every hop past a boundary ([`Slots`]), and `UNKNOWN` past the supplied window. `None` means the verdict depends on a slot outside the evaluated window. Refusals, unlocks and the closure all resolve `None` in the permissive direction, so none of them rules out a candidate because of a slot outside the window.
    pub fn cond_matches_right(
        &self,
        owner: Option<Sym>,
        cond: &Condition,
        tokens: &[RightToken],
    ) -> Result<Option<bool>, SettleError> {
        let index = self.index();
        let vocab = index.vocab();
        let token = tokens[0];
        let tail: &[RightToken] = if tokens.len() > 1 {
            &tokens[1..]
        } else {
            &UNKNOWN_TAIL
        };
        let mut unknown = false;
        if let Some(wanted) = cond.is_token {
            if token.kind() == TokenKind::Unknown {
                unknown = true;
            } else if wanted == vocab.boundary {
                if token.kind() == TokenKind::Letter {
                    return Ok(Some(false));
                }
            } else if vocab.kind(token.kind()) != wanted {
                return Ok(Some(false));
            }
        }
        if !cond.stance.is_empty() || cond.joined_at.is_some() {
            return Err(SettleError::Plain(
                "right conditions are raw: stance/joined_at are left-only axes, so only a left condition may name them"
                    .to_owned(),
            ));
        }
        let needs_letter =
            !cond.family.is_empty() || !cond.klass.is_empty() || cond.stroke.is_some();
        if needs_letter {
            if token.kind() == TokenKind::Unknown {
                unknown = true;
            } else if token.kind() != TokenKind::Letter {
                return Ok(Some(false));
            } else {
                if !cond.family.is_empty() && !token.in_family(&cond.family) {
                    return Ok(Some(false));
                }
                for klass in &cond.klass {
                    if !token.in_class(*klass, owner, index.class_members(*klass, owner)?) {
                        return Ok(Some(false));
                    }
                }
                if let Some(stroke) = cond.stroke
                    && !token.has_entry_stroke(index, stroke)
                {
                    return Ok(Some(false));
                }
            }
        }
        for excepted in &cond.except_ {
            match self.cond_matches_right(owner, excepted, tokens)? {
                Some(true) => return Ok(Some(false)),
                None => unknown = true,
                Some(false) => {}
            }
        }
        if let Some(then) = cond.then.as_deref() {
            match self.cond_matches_right(owner, then, tail)? {
                Some(false) => return Ok(Some(false)),
                None => unknown = true,
                Some(true) => {}
            }
        }
        Ok(if unknown { None } else { Some(true) })
    }

    /// Whether a `when:` gate holds for this window. `None` means the verdict depends on a slot outside the evaluated window. A definite `false` on any axis makes the verdict `false`, but an unknown on one axis makes the whole verdict unknown even when every other axis matched.
    pub fn when_matches(
        &self,
        owner: Option<Sym>,
        when: &When,
        left: &LeftContext,
        entry: Option<Sym>,
        junction: Option<Sym>,
        slots: Slots,
    ) -> Result<Option<bool>, SettleError> {
        let vocab = self.index().vocab();
        if let Some(feature) = when.feature
            && !self.features.contains(&feature)
        {
            return Ok(Some(false));
        }
        if let Some(state) = when.self_entry
            && state != vocab.liveness_state(entry)
        {
            return Ok(Some(false));
        }
        if let Some(state) = when.self_exit
            && state != vocab.liveness_state(junction)
        {
            return Ok(Some(false));
        }
        let mut unknown = false;
        if let Some(wanted) = when.word {
            match word_position(left.kind, slots.right1.kind()) {
                None => unknown = true,
                Some(position) if vocab.word(position) != wanted => return Ok(Some(false)),
                Some(_) => {}
            }
        }
        if let Some(cond) = when.left.as_ref()
            && !self.cond_matches_left(owner, cond, left, entry)?
        {
            return Ok(Some(false));
        }
        if let Some(cond) = when.right.as_ref() {
            match self.cond_matches_right(owner, cond, &slots.as_array())? {
                Some(false) => return Ok(Some(false)),
                None => unknown = true,
                Some(true) => {}
            }
        }
        Ok(if unknown { None } else { Some(true) })
    }

    // --- capability -------------------------------------------------------------

    /// Whether this stance offers a live entry at `height` against the left, and the note the commit carries when it does. A selectable declared row grants it when it has no from-scope or its from-scope admits the left. So does any unlock naming the height whose feature is active and whose `when:` does not definitely refuse the window. Treating an unknown verdict as a grant matches the closure.
    fn entry_available(
        &mut self,
        rune: &'i Rune,
        stance: &'i Stance,
        height: Sym,
        left: &LeftContext,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<(bool, Option<String>), SettleError> {
        let index = self.index();
        let id = index
            .stance_id(rune.name, stance.name)
            .expect("the stance was reached through its own rune");
        if let Some((_, row)) = index.entry_row(id, height)
            && row.selectable
        {
            if row.scope.is_empty() {
                return Ok((true, None));
            }
            // This loop stops at the first match, so a later from-scope condition that would raise is never evaluated. The toward-scope loop in `candidates_uncached` evaluates every condition first. Keep both as they are: changing either changes which specs raise.
            let mut admitted = false;
            for cond in &row.scope {
                if self.cond_matches_left(Some(rune.name), cond, left, Some(height))? {
                    admitted = true;
                    break;
                }
            }
            if admitted {
                self.record_fired(row.provenance.as_ref());
                return Ok((true, None));
            }
        }
        for unlock in &stance.surface.unlocks {
            if unlock.entry != Some(height) || !self.features.contains(&unlock.feature) {
                continue;
            }
            let granted = match unlock.when.as_ref() {
                None => true,
                Some(when) => {
                    self.when_matches(
                        Some(rune.name),
                        when,
                        left,
                        Some(height),
                        None,
                        Slots::pair(right1, right2),
                    )? != Some(false)
                }
            };
            if granted {
                self.record_fired(unlock.provenance.as_ref());
                return Ok((
                    true,
                    Some(format!("unlocked by {}", index.resolve(unlock.feature))),
                ));
            }
        }
        Ok((false, None))
    }

    /// Whether an active exit unlock grants this stance its exit at `height` in this window, as `entry_available` reads an entry unlock: an unlock naming the height whose feature is active and whose `when:` does not definitely refuse the window, read with this candidate's entry and that exit. At a height the stance declares, such an unlock admits a right neighbor the row's toward-scope does not; at a height only an unlock grants (`exit_sources`), it is what admits any neighbor at all. Treating an unknown verdict as a grant matches the closure. The unlock that grants fires.
    #[allow(clippy::too_many_arguments)]
    fn exit_unlocked(
        &mut self,
        rune: &'i Rune,
        stance: &'i Stance,
        height: Sym,
        left: &LeftContext,
        entry: Option<Sym>,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<bool, SettleError> {
        for unlock in &stance.surface.unlocks {
            if unlock.exit != Some(height) || !self.features.contains(&unlock.feature) {
                continue;
            }
            let granted = match unlock.when.as_ref() {
                None => true,
                Some(when) => {
                    self.when_matches(
                        Some(rune.name),
                        when,
                        left,
                        entry,
                        Some(height),
                        Slots::pair(right1, right2),
                    )? != Some(false)
                }
            };
            if granted {
                self.record_fired(unlock.provenance.as_ref());
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// Every exit this stance can offer: the declared rows in declaration order at their own indexes, then the heights an active unlock grants that no declared row already declares, at indexes past the declared ones. Whether an unlock admits a given right neighbor is decided per window (`exit_unlocked`), and the unlock that does fires there.
    fn exit_sources(&mut self, id: StanceId) -> Vec<ExitSource<'i>> {
        if let Some(sources) = self.exit_sources_cache.get(&id) {
            return sources.clone();
        }
        let sources = self.exit_sources_uncached(id);
        self.exit_sources_cache.insert(id, sources.clone());
        sources
    }

    fn exit_sources_uncached(&self, id: StanceId) -> Vec<ExitSource<'i>> {
        let index = self.index();
        let stance = index.stance(id);
        let mut sources: Vec<ExitSource<'i>> = stance
            .surface
            .exits
            .iter()
            .enumerate()
            .map(|(position, (height, row))| ExitSource {
                height: *height,
                row: Some(row),
                index: position,
            })
            .collect();
        let mut offset = sources.len();
        for unlock in &stance.surface.unlocks {
            if let Some(exit) = unlock.exit
                && !index.declares_exit(id, exit)
                && self.features.contains(&unlock.feature)
            {
                sources.push(ExitSource {
                    height: exit,
                    row: None,
                    index: offset,
                });
                offset += 1;
            }
        }
        sources
    }

    /// The (entry-state, exit-state) pairs an active unlock admits in this window. An unlock with no `when:` is unconditional, and one whose `when:` is unknown still counts, as on the entry side.
    fn active_pairing_unlocks(
        &mut self,
        rune: &'i Rune,
        stance: &'i Stance,
        left: &LeftContext,
        entry: Option<Sym>,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<Vec<(Sym, Sym)>, SettleError> {
        let mut active: Vec<(Sym, Sym)> = Vec::new();
        for unlock in &stance.surface.unlocks {
            let Some(pairing) = unlock.pairing.as_ref() else {
                continue;
            };
            if !self.features.contains(&unlock.feature) {
                continue;
            }
            if let Some(when) = unlock.when.as_ref()
                && self.when_matches(
                    Some(rune.name),
                    when,
                    left,
                    entry,
                    None,
                    Slots::pair(right1, right2),
                )? == Some(false)
            {
                continue;
            }
            self.record_fired(unlock.provenance.as_ref());
            active.push((pairing.entry, pairing.exit));
        }
        Ok(active)
    }

    /// Whether a stance admits this (entry-state, exit-state) combination: an unlocked pair is admitted outright, a `never:` pair is refused, and an `only:` list closes the set to itself.
    fn pairing_allowed(
        &mut self,
        id: StanceId,
        entry_state: Sym,
        exit_state: Sym,
        unlocked: &[(Sym, Sym)],
    ) -> bool {
        let pair = (entry_state, exit_state);
        if unlocked.contains(&pair) {
            return true;
        }
        let index = self.index();
        let sets = self.pairing_sets.entry(id).or_insert_with(|| {
            let pairings = &index.stance(id).surface.pairings;
            PairingSets {
                never: pairings
                    .never
                    .iter()
                    .map(|rule| (rule.entry, rule.exit))
                    .collect(),
                only: pairings.only.as_ref().map(|only| {
                    only.iter()
                        .map(|rule| (rule.entry, rule.exit))
                        .collect::<HashSet<(Sym, Sym)>>()
                }),
            }
        });
        if sets.never.contains(&pair) {
            return false;
        }
        match sets.only.as_ref() {
            Some(only) => only.contains(&pair),
            None => true,
        }
    }

    // --- refusals ----------------------------------------------------------------

    /// The first refuse record on this rune that removes the candidate. A record targets the whole join (no target fields, which removes only joining candidates), a stance, or a surface row. Only a definite verdict removes a candidate. An unknown one does not fire, so a refusal never fires because of a slot outside the window.
    fn refusal_hit(
        &mut self,
        rune: &'i Rune,
        candidate: &Candidate,
        left: &LeftContext,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<Option<&'i PolicyRecord>, SettleError> {
        for record in &rune.policy.refuse {
            if record.stance.is_some() && record.stance != Some(candidate.stance) {
                continue;
            }
            if record.entry.is_some() && record.entry != candidate.entry {
                continue;
            }
            if record.exit.is_some() && record.exit != candidate.junction {
                continue;
            }
            if record.stance.is_none()
                && record.entry.is_none()
                && record.exit.is_none()
                && candidate.junction.is_none()
            {
                continue;
            }
            let verdict = self.when_matches(
                Some(rune.name),
                &record.when,
                left,
                candidate.entry,
                candidate.junction,
                Slots::pair(right1, right2),
            )?;
            if verdict == Some(true) {
                self.record_fired(record.provenance.as_ref());
                return Ok(Some(record));
            }
        }
        Ok(None)
    }

    // --- candidate enumeration -----------------------------------------------------

    /// Every pair candidate this rune offers in this window (a cell of the rune with the junction state it offers toward the next position), appending each eliminated candidate's reason to `eliminations` when that is given.
    ///
    /// The memo runs only in trace-memo mode: outside it there is no journal, so an entry could carry no delta to replay and a hit would lose the firings of its first evaluation. An entry holds four ids (issue #167), so a hit clones the candidate list out of the memo's pool, extends the caller's eliminations from the pool, and replays the delta and the read set.
    pub fn candidates(
        &mut self,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
        eliminations: Option<&mut Vec<Elimination>>,
    ) -> Result<Vec<Candidate>, SettleError> {
        if self.fired_log.is_none() {
            return self.candidates_uncached(left, rune_name, right1, right2, eliminations);
        }
        let entry = self.candidates_entry(left, rune_name, right1, right2)?;
        let memo = &self.candidates_cache;
        if let Some(list) = eliminations {
            list.extend(memo.eliminations.get(entry.eliminations).iter().cloned());
        }
        Ok(memo.candidates.get(entry.candidates).to_vec())
    }

    /// [`Engine::candidates`] without eliminations, lent to `read` where the memo's pool holds the list instead of copied out of it.
    fn candidates_read<T>(
        &mut self,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
        read: impl FnOnce(&[Candidate]) -> T,
    ) -> Result<T, SettleError> {
        if self.fired_log.is_none() {
            let cells = self.candidates_uncached(left, rune_name, right1, right2, None)?;
            return Ok(read(&cells));
        }
        let entry = self.candidates_entry(left, rune_name, right1, right2)?;
        Ok(read(self.candidates_cache.candidates.get(entry.candidates)))
    }

    /// A spare candidate list, empty, for [`Engine::give_cells`] to take back.
    fn take_cells(&mut self) -> Vec<Candidate> {
        self.cell_buffers.pop().unwrap_or_default()
    }

    /// Keep a candidate list for the next [`Engine::take_cells`].
    fn give_cells(&mut self, mut cells: Vec<Candidate>) {
        cells.clear();
        self.cell_buffers.push(cells);
    }

    /// The candidate memo's entry for this window in trace-memo mode, settled and stored first on a miss, with its delta and read set replayed on a hit. [`Engine::candidates`] copies the lists out of the memo's pools. [`Engine::transition_trace_uncached`] reads the eliminations where they sit when it needs them only for its notes, since they are read before anything else can enter the memo.
    fn candidates_entry(
        &mut self,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<CandidatesEntry, SettleError> {
        if !self.recording || crate::token::enter(&[right1, right2], false) != Role::Nested {
            return self.candidates_entry_inner(left, rune_name, right1, right2);
        }
        let result = self.candidates_entry_inner(left, rune_name, right1, right2);
        crate::token::leave(Question::Candidates {
            left: left.clone(),
            rune: rune_name,
            right1,
            right2,
            answer: Self::entry_answer(&result),
        });
        result
    }

    /// A candidate memo entry as a nested question's answer: its candidate list and elimination list, an error as its kind.
    fn entry_answer(
        result: &Result<CandidatesEntry, SettleError>,
    ) -> Result<(usize, usize), crate::error::SettleErrorKind> {
        match result {
            Ok(entry) => Ok((entry.candidates.index(), entry.eliminations.index())),
            Err(error) => Err(error.kind()),
        }
    }

    fn candidates_entry_inner(
        &mut self,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<CandidatesEntry, SettleError> {
        let key = Self::candidates_key(self.index, left, rune_name, right1, right2);
        match self.candidates_cache.entries.get(&key) {
            Some(&cached) => {
                replay_own(
                    &mut self.fired_log,
                    &self.capture_starts,
                    (&self.deltas, &self.reads),
                    cached.delta,
                    cached.reads,
                );
                Ok(cached)
            }
            None => {
                let mut local: Vec<Elimination> = Vec::new();
                self.begin_capture();
                let out = match self.candidates_uncached(
                    left,
                    rune_name,
                    right1,
                    right2,
                    Some(&mut local),
                ) {
                    Ok(out) => out,
                    Err(error) => {
                        self.abort_capture();
                        return Err(error);
                    }
                };
                let Captured { delta, reads } = self.end_capture();
                let memo = &mut self.candidates_cache;
                let entry = CandidatesEntry {
                    candidates: memo.candidates.intern(out),
                    eliminations: memo.eliminations.intern(local),
                    delta,
                    reads,
                };
                self.candidates_clears +=
                    u64::from(clear_at_ceiling(&mut memo.entries, self.candidates_ceiling));
                memo.entries.insert(key, entry);
                Ok(entry)
            }
        }
    }

    /// The candidate memo's key. The rune's ordinal is the only lookup here. The rune field has an ordinal for every registered family, so this panics only for a name the registry has no family for. A registered but unmodeled rune panics in the enumeration itself.
    fn candidates_key(
        index: &SpecIndex,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
    ) -> CandidatesKey {
        let rune = index.rune_ordinal(rune_name).unwrap_or_else(|| {
            panic!(
                "{} is no registered family, so it has no ordinal in the memo's rune field",
                index.resolve(rune_name)
            )
        });
        CandidatesKey {
            left_rune: left.ordinals.rune,
            left_stance: left.ordinals.stance,
            left_junction: left.ordinals.junction,
            rune,
            runes: [right1.key_ordinal(), right2.key_ordinal()],
            kinds: PackedKinds::of(&[left.kind, right1.kind(), right2.kind()]),
        }
    }

    fn candidates_uncached(
        &mut self,
        left: &LeftContext,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
        eliminations: Option<&mut Vec<Elimination>>,
    ) -> Result<Vec<Candidate>, SettleError> {
        let mut eliminations = EliminationSink {
            list: eliminations,
            describe: self.explain_ranking,
        };
        let index = self.index();
        let vocab = index.vocab();
        let position = index.rune_position(rune_name).unwrap_or_else(|| {
            panic!(
                "{} is not a modeled rune, exactly as spec.runes[…] raises KeyError",
                index.resolve(rune_name)
            )
        });
        let rune = index.rune_at(position);
        let committed = if left.kind == TokenKind::Letter {
            left.settled.as_ref().and_then(|settled| settled.junction)
        } else {
            None
        };
        let mut out: Vec<Candidate> = Vec::new();
        for (stance_position, (stance_name, stance)) in rune.stances.iter().enumerate() {
            let id = StanceId::new(
                position,
                u32::try_from(stance_position)
                    .expect("a rune declares far fewer than four billion stances"),
            );
            let order_index = index.order_index(id);
            let mut entry: Option<Sym> = None;
            if let Some(committed) = committed {
                let (available, _note) =
                    self.entry_available(rune, stance, committed, left, right1, right2)?;
                if !available {
                    record_elimination(
                        &mut eliminations,
                        EliminationStage::EntryBinding,
                        || {
                            format!(
                                "{}.{}: no available entry row at {} against the committed junction",
                                index.resolve(rune_name),
                                index.resolve(*stance_name),
                                index.resolve(committed)
                            )
                        },
                        None,
                    );
                    continue;
                }
                entry = Some(committed);
            }
            if stance.surface.require.contains(&vocab.entry) && entry.is_none() {
                record_elimination(
                    &mut eliminations,
                    EliminationStage::Require,
                    || {
                        format!(
                            "{}.{}: requires a live entry",
                            index.resolve(rune_name),
                            index.resolve(*stance_name)
                        )
                    },
                    None,
                );
                continue;
            }
            let unlocked =
                self.active_pairing_unlocks(rune, stance, left, entry, right1, right2)?;
            let entry_state = vocab.height_state(entry);
            if right1.kind() == TokenKind::Letter {
                for source in self.exit_sources(id) {
                    let height = source.height;
                    let candidate = Candidate::joining(
                        index,
                        rune_name,
                        *stance_name,
                        entry,
                        height,
                        order_index,
                        source.index,
                    );
                    if !self.pairing_allowed(id, entry_state, height, &unlocked) {
                        record_elimination(
                            &mut eliminations,
                            EliminationStage::Pairings,
                            || {
                                format!(
                                    "{}.{}: pairing ({}, {}) not allowed",
                                    index.resolve(rune_name),
                                    index.resolve(*stance_name),
                                    index.resolve(entry_state),
                                    index.resolve(height)
                                )
                            },
                            None,
                        );
                        continue;
                    }
                    let admitted = match source.row {
                        Some(row) if !row.scope.is_empty() => {
                            // Every scope condition is evaluated before the verdicts are read, so a later condition that raises still raises after an earlier one has matched.
                            let mut verdicts: Vec<Option<bool>> =
                                Vec::with_capacity(row.scope.len());
                            for cond in &row.scope {
                                verdicts.push(self.cond_matches_right(
                                    Some(rune_name),
                                    cond,
                                    &Slots::pair(right1, right2).as_array(),
                                )?);
                            }
                            if verdicts.contains(&Some(true)) {
                                self.record_fired(row.provenance.as_ref());
                            }
                            verdicts.iter().any(|verdict| *verdict != Some(false))
                        }
                        Some(_) => true,
                        None => false,
                    };
                    if !admitted
                        && !self.exit_unlocked(rune, stance, height, left, entry, right1, right2)?
                    {
                        let declared = source.row.is_some();
                        record_elimination(
                            &mut eliminations,
                            EliminationStage::RowScope,
                            || {
                                format!(
                                    "{}.{}: exit {} {} does not admit {}",
                                    index.resolve(rune_name),
                                    index.resolve(*stance_name),
                                    index.resolve(height),
                                    if declared { "toward-scope" } else { "unlock" },
                                    index.resolve(right1.letter())
                                )
                            },
                            source.row.and_then(|row| row.provenance.as_ref()),
                        );
                        continue;
                    }
                    if !self.acceptor_exists(&candidate, rune_name, right1, right2)? {
                        record_elimination(
                            &mut eliminations,
                            EliminationStage::LookaheadClosure,
                            || {
                                format!(
                                    "{}.{}: exit {} has no refusal-aware acceptor cell on {}",
                                    index.resolve(rune_name),
                                    index.resolve(*stance_name),
                                    index.resolve(height),
                                    index.resolve(right1.letter())
                                )
                            },
                            None,
                        );
                        continue;
                    }
                    if let Some(record) =
                        self.refusal_hit(rune, &candidate, left, right1, right2)?
                    {
                        record_elimination(
                            &mut eliminations,
                            EliminationStage::Refuse,
                            || {
                                let mut description = format!(
                                    "{}.{}: exit {} refused",
                                    index.resolve(rune_name),
                                    index.resolve(*stance_name),
                                    index.resolve(height)
                                );
                                if let Some(why) = record.why.as_ref()
                                    && !why.is_empty()
                                {
                                    description.push_str(&format!(" \u{2014} {why}"));
                                }
                                description
                            },
                            record.provenance.as_ref(),
                        );
                        continue;
                    }
                    out.push(candidate);
                }
            }
            if stance.surface.require.contains(&vocab.exit) {
                continue;
            }
            let non_joining =
                Candidate::non_joining(index, rune_name, *stance_name, entry, order_index);
            if !self.pairing_allowed(id, entry_state, vocab.none, &unlocked) {
                record_elimination(
                    &mut eliminations,
                    EliminationStage::Pairings,
                    || {
                        format!(
                            "{}.{}: pairing ({}, none) not allowed",
                            index.resolve(rune_name),
                            index.resolve(*stance_name),
                            index.resolve(entry_state)
                        )
                    },
                    None,
                );
                continue;
            }
            if let Some(record) = self.refusal_hit(rune, &non_joining, left, right1, right2)? {
                record_elimination(
                    &mut eliminations,
                    EliminationStage::Refuse,
                    || {
                        format!(
                            "{}.{}: non-joining cell refused",
                            index.resolve(rune_name),
                            index.resolve(*stance_name)
                        )
                    },
                    record.provenance.as_ref(),
                );
                continue;
            }
            out.push(non_joining);
        }
        Ok(out)
    }

    /// The left a follower would settle against if this candidate won: the candidate's cell with no adjustments and no extension, which is everything the follower's enumeration reads. It is built on every call, not memoized: construction moves two arguments, creates an empty `Vec` without allocating, and reuses the candidate's ordinals, so a memo lookup on code that runs this often would cost more than it saves.
    fn synthetic_left(rune_name: Sym, candidate: Candidate) -> LeftContext {
        LeftContext::with_ordinals(
            Settled {
                cell: CellId {
                    rune: rune_name,
                    stance: candidate.stance,
                    entry: candidate.entry,
                    exit: candidate.junction,
                    adjustments: Vec::new(),
                },
                junction: candidate.junction,
                extension: 0,
            },
            candidate.ordinals.as_left(),
        )
    }

    /// The lookahead closure, the second step of settling a position: whether some cell of the follower survives its own pairings, require, unlocks, row scopes and every window-decidable refusal, with this candidate as the follower's resolved left and the raw slot past it as the follower's right. An exit with no refusal-aware acceptor is never a candidate, and slots past the window are treated optimistically.
    fn acceptor_exists(
        &mut self,
        candidate: &Candidate,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<bool, SettleError> {
        if !self.recording || crate::token::enter(&[right1, right2], false) != Role::Nested {
            return self.acceptor_exists_inner(candidate, rune_name, right1, right2);
        }
        let result = self.acceptor_exists_inner(candidate, rune_name, right1, right2);
        crate::token::leave(Question::Acceptor {
            candidate: *candidate,
            rune: rune_name,
            right1,
            right2,
            answer: result.as_ref().copied().map_err(SettleError::kind),
        });
        result
    }

    fn acceptor_exists_inner(
        &mut self,
        candidate: &Candidate,
        rune_name: Sym,
        right1: RightToken,
        right2: RightToken,
    ) -> Result<bool, SettleError> {
        let Some(follower) = right1.rune() else {
            return Ok(false);
        };
        if !self.index().is_modeled(follower) {
            return Ok(false);
        }
        let key = ClosureKey {
            rune: rune_name,
            stance: candidate.stance,
            entry: candidate.entry,
            junction: candidate.junction,
            right1: follower,
            right2,
        };
        if let Some(&(cached, delta, reads)) = self.closure_cache.get(&key) {
            replay_own(
                &mut self.fired_log,
                &self.capture_starts,
                (&self.deltas, &self.reads),
                delta,
                reads,
            );
            return Ok(cached);
        }
        let synthetic_left = Self::synthetic_left(rune_name, *candidate);
        if self.fired_log.is_none() {
            let result = !self
                .candidates(&synthetic_left, follower, right2, UNKNOWN, None)?
                .is_empty();
            let delta = self.deltas.intern(&[]);
            let reads = self.reads.intern(&[]);
            self.closure_cache.insert(key, (result, delta, reads));
            return Ok(result);
        }
        self.begin_capture();
        let result =
            match self.candidates_read(&synthetic_left, follower, right2, UNKNOWN, |cells| {
                !cells.is_empty()
            }) {
                Ok(result) => result,
                Err(error) => {
                    self.abort_capture();
                    return Err(error);
                }
            };
        let Captured { delta, reads } = self.end_capture();
        self.closure_cache.insert(key, (result, delta, reads));
        Ok(result)
    }

    /// The trace memo's key. `token` is the input rune's ordinal, not the whole token, because a non-letter input returns the boundary trace before any key is built. Nothing is looked up: the left carries its ordinals and each letter token its rune's.
    #[inline]
    fn trace_key(left: &LeftContext, token: Ordinal, slots: Slots) -> TraceKey {
        let tokens = slots.as_array();
        TraceKey {
            left_rune: left.ordinals.rune,
            left_stance: left.ordinals.stance,
            left_junction: left.ordinals.junction,
            left_extension: i16::try_from(
                left.settled.as_ref().map_or(0, |settled| settled.extension),
            )
            .expect("an extension is a count of connector pixels"),
            token,
            runes: tokens.map(RightToken::key_ordinal),
            kinds: PackedKinds::of(&[
                left.kind,
                tokens[0].kind(),
                tokens[1].kind(),
                tokens[2].kind(),
                tokens[3].kind(),
            ]),
        }
    }

    // --- the prospect term -----------------------------------------------------------

    /// What the junction past this one is worth given this candidate: the join count's third term, in either of its modes.
    ///
    /// With `simulated_prospect` on (the default), the term is the follower's simulated transition: the follower's full settlement run one position over, with this candidate as the follower's left and the window shifted right. It scores 1 when the simulated winner has a junction. The recursion only moves right, over strictly fewer slots, and stops at the window edge, where a non-letter slot scores 0, so text past the window stays unknown. With the mode off (the late-formation guard's setting and the comparison state), the term is the optimistic candidacy estimate: 1 when any junction-bearing follower cell survives enumeration. That estimate respects refusals but ignores the follower's prefers and ordering.
    ///
    /// A replayed settlement can raise where real settlement never would, for example on a prefer conflict in a window whose candidate never wins. A raising replay falls back to the candidacy estimate and counts in [`Engine::simulated_prospect_fallbacks`]. The fallback catches every [`SettleError`], including the unresolvable-class spec defect, which `spec_load` rejects long before settlement. It reads none of them, so the replay runs with [`Engine::replay_errors_discarded`] set.
    ///
    /// The memo stores a term beside the id of its fired delta, and with a trace memo in simulated mode it holds only the asks whose replayed settlement raised (issue #166). A settling replay's delta equals the trace memo's delta for the follower's window: the synthetic left journals nothing, and deduplicating what [`Engine::with_settled`] journaled (a replayed trace delta, or the capture of a missed window, which closes into that same delta) gives that delta again. The trace memo already holds that entry, under a key without this candidate's entry, so the capture is discarded instead of stored ([`Engine::abort_capture`]). In simulated mode the trace memo is read before this memo, so the next ask with this key finds the follower's window there and replays the same first-fired sequence into the same enclosing capture at the same point, and a window the trace memo and every shared memo miss is settled under the key that lookup built, without a second lookup. A raising replay is never stored in the trace memo, so its fallback is what this memo is for. Candidacy mode runs no replay and memoizes every ask, and so does simulated mode without a trace memo, where nothing else can answer the next ask.
    ///
    /// `recorded` says whether the follower's window may enter the trace memo. The ranking asks with it on, from inside a trace. [`Engine::probe_prospect`], a liveness probe's ask, passes it off, so its follower window is settled through [`Engine::with_settled_unrecorded`]: read from the trace memo when the memo holds it, and not added when it does not (issue #168). The probes memoize their verdicts above this call on their own keys, so the window is asked for again only by a row whose ranking reaches the same shifted window. An instrumented run over the whole alphabet measured how rarely that happens: the probes' replays wrote well over a third of the trace memo's entries and nearly all were never read, and the fourth-slot probes' windows (a letter third and an unknown fourth, which a row reaches only past a live fourth slot) almost never. In that run, recording them pushed the memo's bucket table past a power-of-two doubling, and leaving them out kept it under. The replays that a probe's replay runs in turn are recorded as usual, since every ranking shares those windows.
    fn prospect(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        recorded: bool,
    ) -> Result<i64, SettleError> {
        if !self.recording {
            return self.prospect_inner(rune_name, candidate, slots, recorded, false);
        }
        match crate::token::enter(&slots.as_array(), true) {
            Role::Plain => self.prospect_inner(rune_name, candidate, slots, recorded, false),
            Role::Ask => self.prospect_inner(rune_name, candidate, slots, recorded, true),
            Role::Nested => {
                let result = self.prospect_inner(rune_name, candidate, slots, recorded, false);
                crate::token::leave(Question::Prospect {
                    rune: rune_name,
                    candidate,
                    slots,
                    recorded,
                    answer: result.as_ref().copied().map_err(SettleError::kind),
                });
                result
            }
        }
    }

    /// [`Engine::prospect`] itself. `ask` is set for a recording ask's own prospect, which notes for the recorder whether a memo answered it and how it computed the value it returned otherwise ([`crate::token::end_recording`]).
    fn prospect_inner(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        recorded: bool,
        ask: bool,
    ) -> Result<i64, SettleError> {
        let Some(follower) = slots.right1.rune() else {
            return Ok(0);
        };
        if slots.right2.kind() != TokenKind::Letter {
            return Ok(0);
        }
        let CandidateOrdinals {
            rune,
            stance,
            entry,
            junction,
        } = candidate.ordinals;
        let right1 = slots
            .right1
            .key_ordinal()
            .expect("a letter token carries its rune's ordinal");
        let key = if self.simulated_prospect {
            let deep = [slots.right2, slots.right3, slots.right4];
            ProspectKey::Simulated {
                rune,
                stance,
                entry,
                junction,
                right1,
                runes: deep.map(RightToken::key_ordinal),
                kinds: PackedKinds::of(&[deep[0].kind(), deep[1].kind(), deep[2].kind()]),
            }
        } else {
            ProspectKey::Candidacy {
                rune,
                stance,
                entry,
                junction,
                right1,
                right2: slots
                    .right2
                    .key_ordinal()
                    .expect("a letter token carries its rune's ordinal"),
            }
        };
        let read_junction = |settled: &Settled| i64::from(settled.junction.is_some());
        let missed = if self.simulated_prospect {
            let synthetic_left = Self::synthetic_left(rune_name, candidate);
            let shifted = Slots::new(slots.right2, slots.right3, slots.right4, UNKNOWN);
            match self.settled_from_memo(&synthetic_left, slots.right1, shifted, read_junction) {
                MemoRead::Hit(junction_bearing) => {
                    if ask {
                        crate::token::note_answered_from_memo();
                    }
                    return Ok(junction_bearing);
                }
                MemoRead::Missed(key) => Some(key),
                MemoRead::Unkeyed => None,
            }
        } else {
            None
        };
        if let Some(&(cached, delta_id, reads)) = self.prospect_cache.get(&key) {
            if ask {
                crate::token::note_answered_from_memo();
            }
            replay_own(
                &mut self.fired_log,
                &self.capture_starts,
                (&self.deltas, &self.reads),
                delta_id,
                reads,
            );
            return Ok(i64::from(cached));
        }
        let capturing = self.fired_log.is_some();
        if capturing {
            self.begin_capture();
        }
        let settled_here = missed.is_some();
        let (result, term) =
            match self.prospect_uncached(rune_name, candidate, slots, follower, recorded, missed) {
                Ok(answer) => answer,
                Err(error) => {
                    if capturing {
                        self.abort_capture();
                    }
                    return Err(error);
                }
            };
        if capturing && term == ProspectTerm::Simulated {
            self.abort_capture();
            if ask && settled_here {
                crate::token::note_lead(Lead::Simulated);
            }
            return Ok(result);
        }
        let (delta_id, reads) = if capturing {
            let Captured { delta, reads } = self.end_capture();
            (delta, reads)
        } else {
            (self.deltas.intern(&[]), self.reads.intern(&[]))
        };
        if ask && term == ProspectTerm::Estimated {
            crate::token::note_lead(Lead::Estimate);
        }
        let prospect = i8::try_from(result).expect("a prospect is a junction count, zero or one");
        self.sweep_stats.prospect_inserts += 1;
        self.prospect_clears += u64::from(clear_at_ceiling(
            &mut self.prospect_cache,
            self.prospect_ceiling,
        ));
        self.prospect_cache.insert(key, (prospect, delta_id, reads));
        Ok(result)
    }

    /// The term computed from scratch, with how it was computed: from the follower's simulated trace, or by the candidacy estimate, either as the mode's own term or as the fallback after a raising replay. `recorded` says whether the follower's window may enter the trace memo. [`Engine::prospect`] withholds that for a probe's ask. `missed` is the follower window's key when [`Engine::prospect`] has already found it in no trace memo, so the window is settled without being looked up again.
    fn prospect_uncached(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        follower: Sym,
        recorded: bool,
        missed: Option<TraceKey>,
    ) -> Result<(i64, ProspectTerm), SettleError> {
        let synthetic_left = Self::synthetic_left(rune_name, candidate);
        if !self.simulated_prospect {
            let estimate =
                self.junction_bearing_follower_exists(&synthetic_left, follower, slots.right2)?;
            return Ok((estimate, ProspectTerm::Estimated));
        }
        let shifted = Slots::new(slots.right2, slots.right3, slots.right4, UNKNOWN);
        let read_junction = |settled: &Settled| i64::from(settled.junction.is_some());
        let enclosing = std::mem::replace(&mut self.replay_errors_discarded, true);
        let simulated = match (missed, recorded) {
            (Some(key), true) => self
                .settle_missed(&synthetic_left, slots.right1, shifted, key)
                .map(|trace| read_junction(&trace.settled)),
            (Some(_), false) => self
                .transition_trace_uncached(
                    &synthetic_left,
                    slots.right1,
                    TraceKept::SettledOnly,
                    shifted,
                )
                .map(|trace| read_junction(&trace.settled)),
            (None, true) => {
                self.with_settled(&synthetic_left, slots.right1, shifted, read_junction)
            }
            (None, false) => {
                self.with_settled_unrecorded(&synthetic_left, slots.right1, shifted, read_junction)
            }
        };
        self.replay_errors_discarded = enclosing;
        match simulated {
            Ok(junction_bearing) => Ok((junction_bearing, ProspectTerm::Simulated)),
            Err(_) => {
                self.simulated_prospect_fallbacks += 1;
                let estimate =
                    self.junction_bearing_follower_exists(&synthetic_left, follower, slots.right2)?;
                Ok((estimate, ProspectTerm::Estimated))
            }
        }
    }

    /// The candidacy estimate: whether any follower cell that survives enumeration offers a junction onward.
    fn junction_bearing_follower_exists(
        &mut self,
        synthetic_left: &LeftContext,
        follower: Sym,
        right2: RightToken,
    ) -> Result<i64, SettleError> {
        self.candidates_read(synthetic_left, follower, right2, UNKNOWN, |cells| {
            i64::from(cells.iter().any(|cell| cell.junction.is_some()))
        })
    }

    // --- prefers ---------------------------------------------------------------------

    /// Whether one prefer record favors this candidate. `None` means the record has nothing to say about this candidate: its `when:` refuses it, it lies outside the stance of a record that names a stance and a cell, it matches neither the record's cell nor its `over:`, or, for a follower prefer, no continuation under it is relevant. [`Engine::apply_prefers`] keeps a `None` candidate, without counting it as support, when the record has a cell and names a stance or an `over:`, and otherwise drops it as it drops `Some(false)`.
    ///
    /// `at` is the position that gathered the record, and it chooses the branch, so a doubled letter's records are read once each way. A record gathered at the current position is `rune_name`'s and targets the candidate's stance or cell directly, reading the window's deep slots as they are. A record with a cell compares cells only within its stance when it names one, and ranks its cell only above the cells its `over:` matches when it names one: each limits where the preference applies, the same with or without the other, and neither is itself the demand. A record gathered at the follower's position is the `right1` rune's and is instead a follower prefer: it favors the candidates under which its own preferred continuation is admissible, evaluated one position over with `joined_at` bound to the candidate's junction, and it skips a continuation that lies outside a cell record's stance or matches neither that record's cell nor its `over:`. With `follower_prefer_slots` on, the follower prefer reads the window's slots shifted by one, so a chained condition resolves inside the window. With it off, everything past the follower prefer's own `right1` is `follower_prefer_deep_slot`, and unknown verdicts there count as firing, so a deep-chained condition has to be repeated on every possible left rune instead of written once on the rune that owns it.
    fn prefer_favors(
        &mut self,
        at: Position,
        record: &PolicyRecord,
        rune_name: Sym,
        candidate: Candidate,
        left: &LeftContext,
        slots: Slots,
    ) -> Result<Option<bool>, SettleError> {
        let vocab = self.index().vocab();
        if at == Position::Current {
            let verdict = self.when_matches(
                Some(rune_name),
                &record.when,
                left,
                candidate.entry,
                candidate.junction,
                slots,
            )?;
            if verdict == Some(false) {
                return Ok(None);
            }
            if let Some(stance) = record.stance {
                if record.cell.is_none() {
                    return Ok(Some(candidate.stance == stance));
                }
                if candidate.stance != stance {
                    return Ok(None);
                }
            }
            if let Some(pattern) = record.cell.as_ref() {
                let favored = cell_pattern_matches(vocab, pattern, &candidate);
                if let Some(over) = record.over.as_ref()
                    && !favored
                    && !cell_pattern_matches(vocab, over, &candidate)
                {
                    return Ok(None);
                }
                return Ok(Some(favored));
            }
            return Ok(None);
        }
        let Some(owner) = slots.right1.rune() else {
            return Ok(None);
        };
        let (synthetic_left, follower_prefer_right2, shifted_slots) =
            self.follower_frame(rune_name, candidate, slots);
        let mut follower_cells = self.take_cells();
        self.candidates_read(
            &synthetic_left,
            owner,
            slots.right2,
            follower_prefer_right2,
            |cells| follower_cells.extend_from_slice(cells),
        )?;
        let favors = self.follower_cells_favor(
            record,
            owner,
            &follower_cells,
            &synthetic_left,
            shifted_slots,
        );
        self.give_cells(follower_cells);
        favors
    }

    /// Where a follower prefer reads the follower under one candidate: the candidate as the follower's left, the slot past the follower that enumerates its cells, and the window's slots shifted by one as the follower's own window.
    fn follower_frame(
        &self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
    ) -> (LeftContext, RightToken, Slots) {
        let synthetic_left = Self::synthetic_left(rune_name, candidate);
        let (follower_prefer_right2, follower_prefer_right3) = if self.follower_prefer_slots {
            (slots.right3, slots.right4)
        } else {
            (
                self.follower_prefer_deep_slot,
                self.follower_prefer_deep_slot,
            )
        };
        let shifted_slots = Slots::new(
            slots.right2,
            follower_prefer_right2,
            follower_prefer_right3,
            if self.follower_prefer_slots {
                UNKNOWN
            } else {
                self.follower_prefer_deep_slot
            },
        );
        (synthetic_left, follower_prefer_right2, shifted_slots)
    }

    /// [`Engine::prefer_favors`] for a record gathered at the follower's position, with the follower's candidate list under `candidate` fetched once per window into `follower` and read from there by every later follower prefer. A repeated fetch would return the same list and replay the same delta and read set into the same captures, so skipping it changes no capture's delta or read set.
    fn follower_prefer_favors(
        &mut self,
        record: &PolicyRecord,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        follower: &mut FollowerReads<'i>,
    ) -> Result<Option<bool>, SettleError> {
        let Some(owner) = slots.right1.rune() else {
            return Ok(None);
        };
        let (synthetic_left, follower_prefer_right2, shifted_slots) =
            self.follower_frame(rune_name, candidate, slots);
        let (start, end) = match follower.lists.iter().find(|(held, ..)| *held == candidate) {
            Some(&(_, start, end)) => (start, end),
            None => {
                let start = follower.cells.len();
                let cells = &mut follower.cells;
                self.candidates_read(
                    &synthetic_left,
                    owner,
                    slots.right2,
                    follower_prefer_right2,
                    |found| cells.extend_from_slice(found),
                )?;
                let end = follower.cells.len();
                follower.lists.push((candidate, start, end));
                (start, end)
            }
        };
        self.follower_cells_favor(
            record,
            owner,
            &follower.cells[start..end],
            &synthetic_left,
            shifted_slots,
        )
    }

    /// The follower prefer's verdict over the follower's cells under one candidate, [`Engine::prefer_favors`]'s last step.
    fn follower_cells_favor(
        &mut self,
        record: &PolicyRecord,
        owner: Sym,
        follower_cells: &[Candidate],
        synthetic_left: &LeftContext,
        shifted_slots: Slots,
    ) -> Result<Option<bool>, SettleError> {
        let vocab = self.index().vocab();
        let mut relevant = false;
        for cell in follower_cells {
            if record.cell.is_some() && record.stance.is_some_and(|stance| cell.stance != stance) {
                continue;
            }
            let verdict = self.when_matches(
                Some(owner),
                &record.when,
                synthetic_left,
                cell.entry,
                cell.junction,
                shifted_slots,
            )?;
            if verdict == Some(false) {
                continue;
            }
            if let Some(pattern) = record.cell.as_ref()
                && !cell_pattern_matches(vocab, pattern, cell)
                && record
                    .over
                    .as_ref()
                    .is_some_and(|over| !cell_pattern_matches(vocab, over, cell))
            {
                continue;
            }
            relevant = true;
            if let Some(stance) = record.stance
                && record.cell.is_none()
                && cell.stance == stance
            {
                return Ok(Some(true));
            }
            if let Some(pattern) = record.cell.as_ref()
                && cell_pattern_matches(vocab, pattern, cell)
            {
                return Ok(Some(true));
            }
        }
        Ok(if relevant { Some(false) } else { None })
    }

    // --- the probe surface -------------------------------------------------------------

    /// [`Engine::prospect`], exposed to the deep-slot liveness probes.
    ///
    /// The probes read an internal ranking term, and these two wrappers keep that access visible without widening the settlement API. The probes are the only callers, and the wrappers only delegate. The candidate a probe passes is [`crate::liveness`]'s probe candidate (no entry, order index 0, and the `NO_EXIT_INDEX` sentinel), not one the enumeration produced.
    pub(crate) fn probe_prospect(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
    ) -> Result<i64, SettleError> {
        self.prospect(rune_name, candidate, slots, false)
    }

    /// Whether and how the fourth-slot prospect probe groups its sweep.
    pub fn grouped_sweeps(&self) -> GroupedSweeps {
        self.grouped_sweeps
    }

    /// Set whether and how the fourth-slot prospect probe groups its sweep. An engine starts at [`GroupedSweeps::Off`], and the table fixpoint sets it from its memo access.
    pub fn set_grouped_sweeps(&mut self, grouped: GroupedSweeps) {
        self.grouped_sweeps = grouped;
    }

    /// Set whether a capture journals the runes and classes its evaluation read. Only another engine's exclusion ([`crate::memo::Exclusion::admits_reads`]) and a published verdict ([`Engine::end_verdict`]) read a read set, so the table fixpoint turns it off for an engine whose memo is not kept for a delta and which publishes no verdicts. The fired deltas have a switch of their own ([`Engine::set_delta_journal`]). Set before the first capture opens.
    pub fn set_read_journal(&mut self, on: bool) {
        assert!(
            self.capture_starts.is_empty(),
            "the read journal is set before any capture opens"
        );
        self.read_journal = on;
    }

    /// Set whether a capture journals the pointers its evaluation fired. [`Engine::fired`] takes every pointer as it fires, and an own memo hit replays its entry's delta only into the enclosing capture, so an own delta is read only by a snapshot's reader ([`Engine::take_memo`]), which replays it into its own fired set, and by a published verdict ([`Engine::end_verdict`]). The table fixpoint turns it off with the read journal. Set before the first capture opens.
    pub fn set_delta_journal(&mut self, on: bool) {
        assert!(
            self.capture_starts.is_empty(),
            "the delta journal is set before any capture opens"
        );
        self.delta_journal = on;
    }

    /// The `--cache-stats` line for the grouped sweeps, when they are on.
    pub(crate) fn sweep_stats_line(&self, config: &str) -> Option<String> {
        if self.grouped_sweeps == GroupedSweeps::Off {
            return None;
        }
        let stats = &self.sweep_stats;
        Some(format!(
            "[c] {config} grouped_sweeps asks={} matched_simulated={} matched_estimate={} full={} kept_simulated={} kept_estimate={} poisoned_rune={} poisoned_letter={} poisoned_ordinal={} poisoned_letter_ordinal={} poisoned_compare={} answered_from_memo={} unled={} raised={} capture_open={} max_transcripts={} max_questions={} live_after_match={} prospect_inserts={}",
            stats.asks,
            stats.matched - stats.matched_estimate,
            stats.matched_estimate,
            stats.full,
            stats.kept - stats.kept_estimate,
            stats.kept_estimate,
            stats.poisoned[0],
            stats.poisoned[1],
            stats.poisoned[2],
            stats.poisoned[3],
            stats.poisoned[4],
            stats.answered_from_memo,
            stats.unled,
            stats.raised,
            stats.capture_open,
            stats.max_transcripts,
            stats.max_questions,
            stats.live_after_match,
            stats.prospect_inserts
        ))
    }

    /// How many asks a transcript has answered so far.
    pub(crate) fn sweep_matches(&self) -> u64 {
        self.sweep_stats.matched
    }

    /// Count a grouped probe that found its slot live after a transcript answered one of its asks.
    pub(crate) fn note_live_after_match(&mut self) {
        self.sweep_stats.live_after_match += 1;
    }

    /// One ask of a grouped fourth-slot prospect sweep: [`Engine::probe_prospect`] for `slots`, whose fourth slot is the swept token, answered by the first of the probe's `transcripts` whose every question the token answers alike, or else asked in full with the token swept and recorded, its transcript kept when it may stand for other tokens: when it returns a value its own prospect computed, from the simulated trace it settled or from the candidacy estimate after a replay raised, with no memo answering it and no rune accessor or comparison reading its token at its own level.
    ///
    /// An ask whose evaluation learns about its token only through recorded questions takes the same path, returns the same result and fires the same pointers outside those questions for every token that answers them alike ([`crate::liveness`]). Answering a transcript makes each nested question's call again for the token, through the memos, so what it fires and inserts is what the full ask's would; the questions asked before a mismatch are ones the full ask asks next. The skipped ask's own window is settled unrecorded, so it inserts no trace entry. Its prospect is memoized only when it takes the estimate, with the delta and read set of what it fired; answered, it stores no prospect entry and interns nothing for one, so the prospect memo holds fewer entries than an ungrouped build's and the delta and read-set pools can too, and the same prospect asked again later is computed again. Its other lookups are ones the probe's earlier asks made. Answering moves a question's lookups ahead of the ask's own work, so where a memo is cleared at its ceiling between them, an entry can be inserted again or not, and a memo's length at its last clear can differ by those entries; the tables never do. Only an ask with no capture open is grouped, since a skipped ask journals nothing into one. Under [`GroupedSweeps::Check`] every match also runs the full ask and raises when its result differs or it fires a pointer [`Engine::fired`] lacks; that run stores the prospect entry the full ask stores, so a checked build's memos are closer to an ungrouped build's than to a grouped one's.
    pub(crate) fn grouped_probe_prospect(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        transcripts: &mut Vec<Transcript>,
    ) -> Result<i64, SettleError> {
        self.sweep_stats.asks += 1;
        let token = slots.right4;
        if !self.capture_starts.is_empty() {
            self.sweep_stats.capture_open += 1;
        }
        if token.kind() != TokenKind::Letter
            || self.fired_log.is_none()
            || !self.capture_starts.is_empty()
        {
            self.sweep_stats.full += 1;
            return self.probe_prospect(rune_name, candidate, slots);
        }
        for transcript in transcripts.iter() {
            if self.answers(&transcript.questions, token) {
                self.sweep_stats.matched += 1;
                if transcript.lead == Lead::Estimate {
                    self.sweep_stats.matched_estimate += 1;
                }
                if self.grouped_sweeps == GroupedSweeps::Check {
                    self.check_match(rune_name, candidate, slots, transcript)?;
                }
                return Ok(transcript.result);
            }
        }
        self.sweep_stats.full += 1;
        crate::token::begin_recording();
        self.recording = true;
        let swept = Slots::new(slots.right1, slots.right2, slots.right3, token.swept());
        let result = self.probe_prospect(rune_name, candidate, swept);
        self.recording = false;
        match (crate::token::end_recording(), &result) {
            (Recorded::Transcript(questions, lead), Ok(value)) => {
                self.sweep_stats.kept += 1;
                if lead == Lead::Estimate {
                    self.sweep_stats.kept_estimate += 1;
                }
                self.sweep_stats.max_questions =
                    self.sweep_stats.max_questions.max(questions.len());
                transcripts.push(Transcript {
                    token,
                    questions,
                    result: *value,
                    lead,
                });
                self.sweep_stats.max_transcripts =
                    self.sweep_stats.max_transcripts.max(transcripts.len());
            }
            (_, Err(_)) => self.sweep_stats.raised += 1,
            (Recorded::Poisoned(accessor), _) => self.sweep_stats.poisoned[accessor as usize] += 1,
            (Recorded::AnsweredFromMemo, _) => self.sweep_stats.answered_from_memo += 1,
            (Recorded::Unled, _) => self.sweep_stats.unled += 1,
        }
        result
    }

    /// Whether `token` answers every question of a transcript as the transcript's token did, in order, stopping at the first that differs or raises. A nested question is asked by making its call again with `token` in the swept positions, through the memos, with replay errors discarded as they are inside the probe's own prospect.
    fn answers(&mut self, questions: &[Question], token: RightToken) -> bool {
        let enclosing = std::mem::replace(&mut self.replay_errors_discarded, true);
        let index = self.index();
        let matched = questions.iter().all(|question| match question {
            Question::Family(families, answer) => token.in_family(families) == *answer,
            Question::Class(klass, owner, answer) => index
                .class_members(*klass, *owner)
                .is_ok_and(|members| token.in_class(*klass, *owner, members) == *answer),
            Question::Stroke(stroke, answer) => token.has_entry_stroke(index, *stroke) == *answer,
            Question::Prospect {
                rune,
                candidate,
                slots,
                recorded,
                answer,
            } => {
                self.prospect(*rune, *candidate, slots.sweep_to(token), *recorded)
                    .map_err(|error| error.kind())
                    == *answer
            }
            Question::Candidates {
                left,
                rune,
                right1,
                right2,
                answer,
            } => {
                let result = self.candidates_entry(
                    left,
                    *rune,
                    right1.sweep_to(token),
                    right2.sweep_to(token),
                );
                Self::entry_answer(&result) == *answer
            }
            Question::Acceptor {
                candidate,
                rune,
                right1,
                right2,
                answer,
            } => {
                self.acceptor_exists(
                    candidate,
                    *rune,
                    right1.sweep_to(token),
                    right2.sweep_to(token),
                )
                .map_err(|error| error.kind())
                    == *answer
            }
        });
        self.replay_errors_discarded = enclosing;
        matched
    }

    /// Under [`GroupedSweeps::Check`], run the ask a transcript answered in full and raise when its result differs from the transcript's or it fires a pointer [`Engine::fired`] lacks.
    fn check_match(
        &mut self,
        rune_name: Sym,
        candidate: Candidate,
        slots: Slots,
        transcript: &Transcript,
    ) -> Result<(), SettleError> {
        let fired = self.fired.len();
        let full = self.probe_prospect(rune_name, candidate, slots);
        if full == Ok(transcript.result) && self.fired.len() == fired {
            return Ok(());
        }
        let index = self.index();
        let name = |token: RightToken| match token.rune() {
            Some(rune) => index.resolve(rune).to_owned(),
            None => token.kind().as_str().to_owned(),
        };
        Err(SettleError::Plain(format!(
            "E-GROUPED-SWEEP: the fourth-slot prospect probe of {} (stance {}, exit {}) at ({}, {}, {}) answered {} with {}'s result {}, but the full ask returned {:?} and fired {} pointer(s) the build had not",
            index.resolve(rune_name),
            index.resolve(candidate.stance),
            candidate
                .junction
                .map_or("none", |junction| index.resolve(junction)),
            name(slots.right1),
            name(slots.right2),
            name(slots.right3),
            name(slots.right4),
            name(transcript.token),
            transcript.result,
            full,
            self.fired.len() - fired
        )))
    }

    /// [`Engine::prefer_favors`] at the follower's position, exposed to the liveness probe's follower prefer branch, like [`Engine::probe_prospect`]. `record` is one of the `right1` rune's records, which is `rune_name` itself at a doubled letter.
    pub(crate) fn probe_prefer_favors(
        &mut self,
        record: &PolicyRecord,
        rune_name: Sym,
        candidate: Candidate,
        left: &LeftContext,
        slots: Slots,
    ) -> Result<Option<bool>, SettleError> {
        self.prefer_favors(
            Position::Follower,
            record,
            rune_name,
            candidate,
            left,
            slots,
        )
    }

    /// One prefer stage, absolute or yielding, over the records of both junction positions, narrowing `survivors` in place.
    ///
    /// Our own rune's records are gathered at the current position and the follower's at its position. At a doubled letter the follower is our own rune, and its records are gathered a second time at the follower's position, where [`Engine::prefer_favors`] evaluates them one position over as it does any follower's.
    ///
    /// The stage runs in rounds. Each round judges sets of records against the cells open when it begins, so the order records are written in decides no outcome, no refusal and no kind of error. The first round's open cells are the survivors.
    ///
    /// 1. A record is in play when no resolve has overridden it and it favors some open cell. A cell that an `over:` or a `stance:` leaves unranked is not one the record favors, though the record does not refuse it either: wherever these steps ask what records share, such a cell counts as one that suits the record.
    /// 2. Within one letter, from the narrowest on, a record in play is set aside when it and the narrower records in force of its letter share no open cell, whether one of them keeps it out or several do together. Every other record in play is in force. Where the records in force of one letter share no open cell, specificity leaves their order open and the window is E-AMBIGUOUS, in the round where it stands and before any resolve of that round applies.
    /// 3. Specificity never settles a conflict between two positions, because their records compare their conditions in different frames, the follower's one position over. Two records in force, one of each letter, disagree when they share no open cell. Every such pair needs a `resolve:` that names it ([`Engine::apply_resolution`]), and one pair without one makes the window E-INCOMPARABLE.
    /// 4. Where no pair disagrees and the records in force still share no open cell, every resolve that names a pair of the records taking part ([`clashing`]) applies, and the window is E-INCOMPARABLE when there is none.
    ///
    /// The resolves of a round override the records of the pairs they settle, for good, and the cells all their picks admit are the ones open in the next round, where a record comes back into force when what set it aside was overridden. An overridden record, or one that favors none of the open cells, has no further say. Resolves that pick differently for one pair, a pick that names no survivor, and picks that leave no open cell raise E-INCOMPARABLE. Every round overrides at least two records, so the rounds end, on the open cells that every record in force favors.
    ///
    /// A record counts as fired when it had a say in the outcome: it refused a cell open in the last round, it set another record aside, it is one of the two a resolve settled, or it took part in a clash that only several records make together and a resolve settled. Every resolve that matches a pair counts. A stage that is refused has no outcome, so none of its records count; what the stage before it counted stays.
    #[allow(clippy::too_many_arguments)]
    fn apply_prefers(
        &mut self,
        mode_absolute: bool,
        own: &'i Rune,
        follower: &mut FollowerReads<'i>,
        survivors: &mut Vec<Candidate>,
        left: &LeftContext,
        slots: Slots,
        notes: &mut NoteSink<'_>,
    ) -> Result<(), SettleError> {
        if survivors.len() <= 1 {
            return Ok(());
        }
        let index = self.index();
        let vocab = index.vocab();
        let rune_name = own.name;
        let follower_rune = *follower
            .rune
            .get_or_insert_with(|| slots.right1.rune().and_then(|rune| index.rune(rune)));
        let mut gathered: Vec<OwnedRecord<'i>> = Vec::new();
        let positions = [
            (Some(own), Position::Current),
            (follower_rune, Position::Follower),
        ];
        for (rune, at) in positions {
            let Some(rune) = rune else {
                continue;
            };
            let owner = rune.name;
            for record in &rune.policy.prefer {
                if (record.mode == Some(vocab.absolute)) != mode_absolute {
                    continue;
                }
                gathered.push(OwnedRecord { owner, record, at });
            }
        }
        if gathered.is_empty() {
            return Ok(());
        }
        let mut applicable: Vec<Applicable<'i>> = Vec::new();
        for OwnedRecord { owner, record, at } in gathered {
            let mut favored = self.take_cells();
            let mut supports = self.take_cells();
            for candidate in survivors.iter() {
                let favors = if at == Position::Follower {
                    self.follower_prefer_favors(record, rune_name, *candidate, slots, follower)?
                } else {
                    self.prefer_favors(at, record, rune_name, *candidate, left, slots)?
                };
                let Some(favors) = favors else {
                    if record.cell.is_some()
                        && (record.stance.is_some() || record.over.is_some())
                        && !favored.contains(candidate)
                    {
                        favored.push(*candidate);
                    }
                    continue;
                };
                if favors {
                    if !supports.contains(candidate) {
                        supports.push(*candidate);
                    }
                    if !favored.contains(candidate) {
                        favored.push(*candidate);
                    }
                }
            }
            if !supports.is_empty() && favored.len() < survivors.len() {
                applicable.push(Applicable {
                    owner,
                    record,
                    at,
                    favored,
                    supports,
                });
            } else {
                self.give_cells(favored);
                self.give_cells(supports);
            }
        }
        if applicable.is_empty() {
            return Ok(());
        }
        // Comparing precomputed match sets gives the same result as `specificity::outranks` on each pair, without re-expanding each record's `when:` per pair.
        let set_key =
            |entry: &Applicable<'i>| (std::ptr::from_ref(entry.record) as usize, entry.owner);
        for entry in &applicable {
            let key = set_key(entry);
            if self.match_sets.contains_key(&key) {
                continue;
            }
            let set = specificity::match_set(index, &entry.record.when, Some(entry.owner))?;
            self.match_sets.insert(key, set);
        }
        let sets: Vec<&specificity::MatchSet> = applicable
            .iter()
            .map(|entry| &self.match_sets[&set_key(entry)])
            .collect();
        let mut outranked_by: Vec<usize> = Vec::with_capacity(applicable.len());
        // For each record, the narrower records of its own letter.
        let mut narrower: Vec<Vec<usize>> = Vec::with_capacity(applicable.len());
        for (position, own) in sets.iter().enumerate() {
            let mut beaten = 0;
            let mut within = Vec::new();
            for (other_position, other) in sets.iter().enumerate() {
                if other_position != position
                    && specificity::compare_match_sets(other, own)
                        == specificity::Ordering::AOutranks
                {
                    beaten += 1;
                    if applicable[other_position].at == applicable[position].at {
                        within.push(other_position);
                    }
                }
            }
            outranked_by.push(beaten);
            narrower.push(within);
        }
        // Every record comes after the ones narrower than it, because whatever outranks those outranks it too.
        let mut ordered: Vec<usize> = (0..applicable.len()).collect();
        ordered.sort_by_key(|position| outranked_by[*position]);

        let window = PreferWindow {
            rune_name,
            survivors,
            left,
            slots,
        };
        let mut open = self.take_cells();
        open.extend_from_slice(survivors);
        let mut overridden = vec![false; applicable.len()];
        let mut resolves: Vec<&'i PolicyRecord> = Vec::new();
        // The records that had a say, written to the fired set only once the stage has an outcome.
        let mut counted: Vec<&'i PolicyRecord> = Vec::new();
        let in_force = loop {
            let mut in_force: Vec<usize> = Vec::with_capacity(ordered.len());
            // Each record set aside this round, last in the list of the records in force it was weighed with.
            let mut kept_out: Vec<Vec<usize>> = Vec::new();
            for &position in &ordered {
                if overridden[position] || !applicable[position].meets(&open) {
                    continue;
                }
                let mut keepers: Vec<usize> = in_force
                    .iter()
                    .copied()
                    .filter(|other| narrower[position].contains(other))
                    .collect();
                if !keepers.is_empty() {
                    keepers.push(position);
                    if !share_a_cell(&applicable, &keepers, &open) {
                        kept_out.push(keepers);
                        continue;
                    }
                }
                in_force.push(position);
            }
            for at in [Position::Current, Position::Follower] {
                let one_letter: Vec<usize> = in_force
                    .iter()
                    .copied()
                    .filter(|&position| applicable[position].at == at)
                    .collect();
                let clash = clashing(&applicable, &one_letter, &open);
                if !clash.is_empty() {
                    let mut records: Vec<usize> = clash;
                    records.sort_unstable();
                    let records: Vec<OwnedRecord<'i>> = records
                        .into_iter()
                        .map(|position| applicable[position].owned())
                        .collect();
                    return Err(self.ambiguous(&records, &window));
                }
            }
            let across = |among: &[usize], disagreeing: bool| {
                let mut pairs: Vec<(usize, usize)> = Vec::new();
                for &own in among {
                    for &theirs in among {
                        if applicable[own].at == Position::Current
                            && applicable[theirs].at == Position::Follower
                            && !(disagreeing && share_a_cell(&applicable, &[own, theirs], &open))
                        {
                            pairs.push((own, theirs));
                        }
                    }
                }
                pairs.sort_unstable();
                pairs
            };
            let mut pairs = across(&in_force, true);
            let jointly = pairs.is_empty();
            let mut together: Vec<usize> = Vec::new();
            if jointly {
                let clash = clashing(&applicable, &in_force, &open);
                if clash.is_empty() {
                    break in_force;
                }
                pairs = across(&clash, false);
                together = clash;
            }
            let mut unresolved: Vec<(OwnedRecord<'i>, OwnedRecord<'i>)> = Vec::new();
            let mut settled: Vec<(usize, usize, Vec<&'i PolicyRecord>)> = Vec::new();
            for (own, theirs) in pairs {
                let (a, b) = (applicable[own].owned(), applicable[theirs].owned());
                let found = self.apply_resolution(a, b, left, slots)?;
                if found.is_empty() {
                    unresolved.push((a, b));
                } else {
                    settled.push((own, theirs, found));
                }
            }
            if settled.is_empty() || (!jointly && !unresolved.is_empty()) {
                return Err(SettleError::Incomparable(self.incomparable_message(
                    &unresolved,
                    jointly,
                    &window,
                )));
            }
            // The checks run over the whole round before any resolve applies, so which one fails does not hang on the order of the pairs.
            let mut disputed: Vec<&'i PolicyRecord> = Vec::new();
            for (_, _, found) in &settled {
                let agreed: HashSet<_> = found
                    .iter()
                    .filter_map(|resolve| resolve.pick.as_ref())
                    .map(|pick| sorted_pick_items(index, pick))
                    .collect();
                if agreed.len() > 1 {
                    add_missing(&mut disputed, found);
                }
            }
            if !disputed.is_empty() {
                return Err(self.conflicting_resolves(&disputed, &window));
            }
            let newly = resolves.len();
            for (_, _, found) in &settled {
                add_missing(&mut resolves, found);
            }
            let empty: Vec<&'i PolicyRecord> = resolves[newly..]
                .iter()
                .copied()
                .filter(|resolve| {
                    !survivors
                        .iter()
                        .any(|candidate| resolve_admits(vocab, resolve, candidate))
                })
                .collect();
            if !empty.is_empty() {
                return Err(self.empty_picks(&empty, &window));
            }
            for (own, theirs, _) in settled {
                for position in [own, theirs] {
                    if !overridden[position] {
                        overridden[position] = true;
                        let held = applicable[position].owned();
                        counted.push(held.record);
                        notes.push(|| {
                            format!(
                                "prefer overridden: {}",
                                gathered_text(index, rune_name, held)
                            )
                        });
                    }
                }
            }
            counted.extend(together.iter().map(|&position| applicable[position].record));
            for mut weighed in kept_out {
                let clash = clashing(&applicable, &weighed, &open);
                weighed.pop();
                for keeper in weighed.into_iter().filter(|keeper| clash.contains(keeper)) {
                    counted.push(applicable[keeper].record);
                }
            }
            for &resolve in &resolves[newly..] {
                counted.push(resolve);
                notes.push(|| {
                    format!(
                        "resolve applied: {}",
                        provenance_text(index, resolve.provenance.as_ref())
                    )
                });
            }
            open.retain(|candidate| {
                resolves[newly..]
                    .iter()
                    .all(|resolve| resolve_admits(vocab, resolve, candidate))
            });
            if open.is_empty() {
                return Err(self.conflicting_resolves(&resolves, &window));
            }
        };
        let narrowing: Vec<usize> = in_force
            .into_iter()
            .filter(|&position| {
                let favored = &applicable[position].favored;
                open.iter().any(|candidate| !favored.contains(candidate))
            })
            .collect();
        for position in narrowing {
            let entry = &applicable[position];
            open.retain(|candidate| entry.favored.contains(candidate));
            let held = entry.owned();
            counted.push(held.record);
            notes.push(|| format!("prefer applied: {}", gathered_text(index, rune_name, held)));
        }
        for record in counted {
            self.record_fired(record.provenance.as_ref());
        }
        std::mem::swap(survivors, &mut open);
        self.give_cells(open);
        for entry in applicable {
            self.give_cells(entry.favored);
            self.give_cells(entry.supports);
        }
        Ok(())
    }

    /// The E-AMBIGUOUS error for the records of one letter that leave no cell between them.
    fn ambiguous(&self, records: &[OwnedRecord<'i>], window: &PreferWindow<'_>) -> SettleError {
        let index = self.index();
        let described: Vec<String> = records
            .iter()
            .map(|record| gathered_text(index, window.rune_name, *record))
            .collect();
        SettleError::Ambiguous(format!(
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: {}; example window: {}; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one",
            described.join(" vs "),
            self.example_window(window)
        ))
    }

    /// The error for resolves that cannot all hold: two that settle one pair of prefers with different picks, or several whose picks leave no candidate between them.
    fn conflicting_resolves(
        &self,
        resolves: &[&PolicyRecord],
        window: &PreferWindow<'_>,
    ) -> SettleError {
        let index = self.index();
        let described: Vec<String> = resolves
            .iter()
            .map(|resolve| provenance_text(index, resolve.provenance.as_ref()))
            .collect();
        SettleError::Incomparable(format!(
            "E-INCOMPARABLE: conflicting resolve records match one window: {}.\n  example window: {}\n  candidates on {}: {}\n  their picks must leave one of these in common, and two resolves for one pair of prefers must pick alike: narrow one resolve's when:, or change a pick:",
            described.join("; "),
            self.example_window(window),
            index.resolve(index.bare(window.rune_name)),
            self.described_cells(window.survivors),
        ))
    }

    /// The error for resolves whose own picks name no candidate of the window.
    fn empty_picks(&self, resolves: &[&PolicyRecord], window: &PreferWindow<'_>) -> SettleError {
        let index = self.index();
        let described: Vec<String> = resolves
            .iter()
            .map(|resolve| provenance_text(index, resolve.provenance.as_ref()))
            .collect();
        SettleError::Incomparable(format!(
            "E-INCOMPARABLE: resolve {} matched but its pick admits no surviving candidate.\n  example window: {}\n  candidates on {}: {}\n  narrow the resolve's when:, or change its pick: to one of these",
            described.join(", and "),
            self.example_window(window),
            index.resolve(index.bare(window.rune_name)),
            self.described_cells(window.survivors),
        ))
    }

    /// Every resolve that settles the conflict between `own`, a prefer the current position gathered, and `theirs`, one the follower's position gathered: a `resolve:` on either record's rune that names the other record in `against:`, whose own `when:` does not definitely refuse this window. Unknown deep slots count as matching, as they do for refusals and unlocks. Every resolve's `when:` reads the current letter's window, with the junction the letter before committed as what a `left:` reads for `joined_at:`, and its `pick:` constrains the current letter's cell.
    ///
    /// At a doubled letter both records are one rune's, or, over the every-set spec, those of two copies of one letter, which its rune file writes as one rune's. Only the current position's holds the resolve then: its `against:` names its own letter and the record the follower's position gathered, so it never matches a record at its own position.
    fn apply_resolution(
        &self,
        own: OwnedRecord<'i>,
        theirs: OwnedRecord<'i>,
        left: &LeftContext,
        slots: Slots,
    ) -> Result<Vec<&'i PolicyRecord>, SettleError> {
        let index = self.index();
        let committed = left.settled.as_ref().and_then(|settled| settled.junction);
        let mut matches: Vec<&'i PolicyRecord> = Vec::new();
        for (holder, other) in [(own, theirs), (theirs, own)] {
            if index.bare(holder.owner) == index.bare(other.owner) && holder.at != Position::Current
            {
                continue;
            }
            let Some(holder_rune) = index.rune(holder.owner) else {
                continue;
            };
            for resolve in &holder_rune.policy.resolve {
                let (Some((target_name, target_id)), Some(_)) =
                    (resolve.against, resolve.pick.as_ref())
                else {
                    continue;
                };
                if target_name != other.owner
                    || (target_id.is_some() && target_id != other.record.id)
                {
                    continue;
                }
                let verdict = self.when_matches(
                    Some(holder.owner),
                    &resolve.when,
                    left,
                    committed,
                    None,
                    slots,
                )?;
                if verdict != Some(false) {
                    matches.push(resolve);
                }
            }
        }
        Ok(matches)
    }

    /// The letter before, the current letter and the two after it, written in rune names, and over the every-set spec the sets that are on after them ([`every_set::sets_note`]). A rune named `""` is left out instead of adding a space.
    fn example_window(&self, window: &PreferWindow<'_>) -> String {
        let index = self.index();
        let spelled = |rune: Sym| index.resolve(index.bare(rune));
        let mut names: Vec<&str> = Vec::new();
        if window.left.kind == TokenKind::Letter
            && let Some(settled) = window.left.settled.as_ref()
        {
            names.push(spelled(settled.cell.rune));
        }
        let mut raw = vec![window.rune_name];
        raw.extend(
            [window.slots.right1, window.slots.right2]
                .iter()
                .filter_map(|token| token.rune()),
        );
        names.extend(raw.iter().map(|rune| spelled(*rune)));
        names.retain(|name| !name.is_empty());
        let sets =
            every_set::sets_note(index, &raw).map_or_else(String::new, |note| format!(" ({note})"));
        format!("{}{sets}", names.join(" "))
    }

    /// The candidates as the prefer stage's errors list them. A height named `""` prints `none`.
    fn described_cells(&self, candidates: &[Candidate]) -> String {
        let index = self.index();
        let vocab = index.vocab();
        let height = |state: Option<Sym>| text_or(index.resolve(vocab.height_state(state)), "none");
        let cells: Vec<String> = candidates
            .iter()
            .map(|candidate| {
                format!(
                    "({}, entry {}, exit {})",
                    index.resolve(candidate.stance),
                    height(candidate.entry),
                    height(candidate.junction)
                )
            })
            .collect();
        cells.join(", ")
    }

    /// The E-INCOMPARABLE message for prefers of the two positions that disagree with no `resolve:` between them: each pair as [`gathered_text`] writes it, or, for records that leave no cell only together (`jointly`), all of them; an example window ([`Engine::example_window`]); the candidates they conflicted over; and a paste-ready `resolve:` for each pair, for the rune that owns the window, whose `against:` names the record the follower's position gathered (at a doubled letter, one of the window rune's own). One resolve covers every pair that shares that record, so each such record is printed once. Where two records' pointers can name one file, the header marks the follower's with its position. All of it, the stubs included, must stay as it is, because the author copies them into the rune's YAML. A record with no `id:`, or with an empty one, prints the instruction to give it one instead of an empty field.
    fn incomparable_message(
        &self,
        pairs: &[(OwnedRecord<'i>, OwnedRecord<'i>)],
        jointly: bool,
        window: &PreferWindow<'_>,
    ) -> String {
        let index = self.index();
        let spelled = |rune: Sym| index.resolve(index.bare(rune));
        let text = |record: OwnedRecord<'i>| gathered_text(index, window.rune_name, record);
        let mut when_clause = String::new();
        if let Some(follower) = window.slots.right1.rune() {
            let mut inner = format!("family: {}", spelled(follower));
            if let Some(second) = window.slots.right2.rune() {
                inner.push_str(&format!(", then: {{family: {}}}", spelled(second)));
            }
            when_clause = format!("    when: {{right: {{{inner}}}}}\n");
        }
        let rune_text = spelled(window.rune_name);
        let mut own: Vec<OwnedRecord<'i>> = Vec::new();
        let mut theirs: Vec<OwnedRecord<'i>> = Vec::new();
        for &(a, b) in pairs {
            for (side, record) in [(&mut own, a), (&mut theirs, b)] {
                if !side
                    .iter()
                    .any(|known| std::ptr::eq(known.record, record.record))
                {
                    side.push(record);
                }
            }
        }
        let demands = if jointly {
            let records: Vec<String> = own.iter().chain(&theirs).copied().map(text).collect();
            format!(
                "prefer records at two positions favor no cell in common, though any two of them do: {}",
                records.join(", ")
            )
        } else {
            let pairs: Vec<String> = pairs
                .iter()
                .map(|&(a, b)| format!("{} vs {}", text(a), text(b)))
                .collect();
            format!(
                "prefer records at two positions demand different outcomes: {}",
                pairs.join("; ")
            )
        };
        let stubs: Vec<String> = theirs
            .iter()
            .map(|other| {
                let id = text_or(
                    other.record.id.map_or("", |id| index.resolve(id)),
                    "<give that record an id: first>",
                );
                format!(
                    "  - against: {{rune: {}, id: {id}}}\n{when_clause}    pick: {{exit: <the winning cell>}}\n    why: <author rationale, mandatory>",
                    spelled(other.owner)
                )
            })
            .collect();
        let which = match (theirs.len() > 1, jointly) {
            (false, _) => "",
            (true, false) => ", every one of them",
            (true, true) => ", any one of them",
        };
        format!(
            "E-INCOMPARABLE: {demands}.\n  example window: {}\n  conflicted candidates on {rune_text}: {}\n  paste-ready resolve for glyph_data/runes/{rune_text}.yaml policy.resolve{which}:\n{}",
            self.example_window(window),
            self.described_cells(window.survivors),
            stubs.join("\n"),
        )
    }

    // --- extensions and the commit -----------------------------------------------------

    /// The extend or contract record that shapes one side of the winning cell: records naming this side's height and nothing on the other side, limited to the candidate's stance, whose `when:` holds definitely. An adjustment moves pixels, so an unknown slot is not enough. Several matches go to the specificity order (`specificity::pick_most_specific`), where tied records with the same demand collapse to one and tied records with different demands raise E-INCOMPARABLE.
    fn pick_adjustment(
        &mut self,
        kind: AdjustmentKind,
        rune: &'i Rune,
        candidate: &Candidate,
        side: Side,
        left: &LeftContext,
        right: Slots,
    ) -> Result<Option<&'i PolicyRecord>, SettleError> {
        let height = match side {
            Side::Entry => candidate.entry,
            Side::Exit => candidate.junction,
        }
        .expect("a side is only shaped once it is known to be live");
        let records = match kind {
            AdjustmentKind::Extend => &rune.policy.extend,
            AdjustmentKind::Contract => &rune.policy.contract,
        };
        let mut matching: Vec<&'i PolicyRecord> = Vec::new();
        for record in records {
            let (target_height, other_height) = match side {
                Side::Entry => (record.entry, record.exit),
                Side::Exit => (record.exit, record.entry),
            };
            if target_height != Some(height) || other_height.is_some() {
                continue;
            }
            if record.stance.is_some() && record.stance != Some(candidate.stance) {
                continue;
            }
            let verdict = self.when_matches(
                Some(rune.name),
                &record.when,
                left,
                candidate.entry,
                candidate.junction,
                right,
            )?;
            if verdict == Some(true) {
                matching.push(record);
            }
        }
        let chosen = match matching.len() {
            0 => return Ok(None),
            1 => matching[0],
            _ => {
                let owners = vec![Some(rune.name); matching.len()];
                specificity::pick_most_specific(self.index(), &matching, &owners)?
            }
        };
        self.record_fired(chosen.provenance.as_ref());
        Ok(Some(chosen))
    }

    /// The unjoined bindings a declined exit is drawn with. When a join does not happen mid-word the exit state is none, and each exit row that names an unjoined bitmap adds that drawing to the cell's identity as an `ex-bind-<bitmap>` token. An `unjoined: safe` row adds nothing, leaving the plain exit-none cell. A `cells:` composition for this (entry-state, unjoined-height) pair overrides the row's bitmap, and the last matching composition wins, because the scan does not stop early.
    fn unjoined_tokens(&self, stance: &Stance, entry: Option<Sym>) -> Vec<AdjustmentToken> {
        let index = self.index();
        let vocab = index.vocab();
        let entry_state = vocab.height_state(entry);
        let mut tokens: Vec<AdjustmentToken> = Vec::new();
        for (height, row) in stance.surface.exits.iter() {
            let Some(unjoined) = row.unjoined else {
                continue;
            };
            if unjoined == vocab.safe {
                continue;
            }
            let unjoined_exit = index.unjoined_state(*height);
            let mut bitmap = unjoined;
            for binding in &stance.surface.cells {
                if binding.entry == entry_state && Some(binding.exit) == unjoined_exit {
                    bitmap = binding.bitmap;
                }
            }
            tokens.push(AdjustmentToken::Bind(Side::Exit, bitmap));
        }
        tokens
    }

    /// The window join count: the junction behind us, the junction we offer, and what the junction past us is worth, which the caller asks [`Engine::prospect`] for once and passes in.
    fn score(candidate: Candidate, committed: Option<Sym>, prospect: i64) -> i64 {
        let left_term = i64::from(committed.is_some());
        let own_term = i64::from(candidate.junction.is_some());
        left_term + own_term + prospect
    }

    /// Turn the winning candidate into the cell it settles as: the ZWNJ lock first, then each live side's extend and contract, then the exit side's extension in pixels, then, for a declined join mid-word, the unjoined bindings.
    ///
    /// Same-junction extensions do not add up (the `one-extension-per-join` divergence class): a follower's entry extension is suppressed when the predecessor's exit already carries the junction's connector pixels, because both would otherwise draw them. The suppressed record still fires and is still noted as applied, because it matched and the dead-policy check should see it, and the suppression adds its own note.
    ///
    /// `right` is the two-slot window: the caller passes only `right1` and `right2`, with the deeper slots `UNKNOWN`, so an adjustment record whose condition reaches past the follower reads the window edge, and geometry never depends on a slot the emitted lookup cannot key on.
    fn commit(
        &mut self,
        rune: &'i Rune,
        winner: Candidate,
        locked: bool,
        left: &LeftContext,
        right: Slots,
        notes: &mut NoteSink<'_>,
    ) -> Result<Settled, SettleError> {
        let index = self.index();
        let id = index
            .stance_id(rune.name, winner.stance)
            .unwrap_or_else(|| {
                panic!(
                    "{} declares no stance {}, exactly as rune.stances[…] raises KeyError",
                    index.resolve(rune.name),
                    index.resolve(winner.stance)
                )
            });
        let stance = index.stance(id);
        let mut adjustments: Vec<AdjustmentToken> = Vec::new();
        if locked {
            adjustments.push(AdjustmentToken::Locked);
        }
        if let Some(entry) = winner.entry {
            let (available, unlock_note) =
                self.entry_available(rune, stance, entry, left, right.right1, right.right2)?;
            if available && let Some(note) = unlock_note {
                notes.push_once(|| note);
            }
            let mut extend = self.pick_adjustment(
                AdjustmentKind::Extend,
                rune,
                &winner,
                Side::Entry,
                left,
                right,
            )?;
            let contract = self.pick_adjustment(
                AdjustmentKind::Contract,
                rune,
                &winner,
                Side::Entry,
                left,
                right,
            )?;
            note_applied(index, notes, extend);
            note_applied(index, notes, contract);
            if extend.is_some()
                && left
                    .settled
                    .as_ref()
                    .is_some_and(|settled| settled.extension > 0)
            {
                notes.push(|| {
                    "entry extension suppressed: the predecessor's exit already carries the junction's connector pixels (same-junction non-summing)"
                        .to_owned()
                });
                extend = None;
            }
            adjustments.extend(adjustment_tokens(index, Side::Entry, extend, contract)?);
        }
        let mut extension = 0;
        if winner.junction.is_some() {
            let extend = self.pick_adjustment(
                AdjustmentKind::Extend,
                rune,
                &winner,
                Side::Exit,
                left,
                right,
            )?;
            let contract = self.pick_adjustment(
                AdjustmentKind::Contract,
                rune,
                &winner,
                Side::Exit,
                left,
                right,
            )?;
            note_applied(index, notes, extend);
            note_applied(index, notes, contract);
            if let Some(record) = extend
                && let Some(by) = record.by
                && by != 0
            {
                extension += by;
            }
            if let Some(record) = contract
                && let Some(by) = record.by
                && by != 0
                && record.bind.is_none()
                && record.trim.is_none()
            {
                extension -= by;
            }
            adjustments.extend(adjustment_tokens(index, Side::Exit, extend, contract)?);
        } else if right.right1.kind() == TokenKind::Letter {
            adjustments.extend(self.unjoined_tokens(stance, winner.entry));
        }
        Ok(Settled {
            cell: CellId {
                rune: rune.name,
                stance: winner.stance,
                entry: winner.entry,
                exit: winner.junction,
                adjustments,
            },
            junction: winner.junction,
            extension,
        })
    }

    // --- the kernel ---------------------------------------------------------------------

    /// Settle one window, returning the full trace the table builder and the explain CLI read.
    ///
    /// In trace-memo mode the result is memoized over the reduced left key. The kernel reads the left only through its kind and the settled cell's rune, stance, junction and extension: condition matching reads the rune and stance, the stroke axis the committed junction, the scoring the junction's presence, and the same-junction suppression the extension. It never reads the left cell's entry or adjustments, so two lefts differing only there share one entry. The memo holds ids, not traces, so a hit is rebuilt from the memo's pools, returns what its miss returned, and replays the miss's fired delta. A window the own memo misses is looked up in the shared memos next and answered from the first one that holds and admits it. Only then is it settled. Raising windows are never cached: the E-UNACCEPTED-EXIT message includes the left's full label, which the key does not, and the liveness probes that hit settlement errors memoize their own verdicts above this call.
    pub fn transition_trace(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
    ) -> Result<TransitionTrace, SettleError> {
        if token.kind() != TokenKind::Letter {
            return Ok(TransitionTrace {
                settled: boundary_settled(self.index().vocab(), token.kind()),
                joint_tiebreak: false,
                prospect: 0,
                decided_stage: DecidedStage::Boundary,
                notes: Vec::new(),
                ranking: None,
            });
        }
        if self.trace_cache.is_none() {
            return self.transition_trace_uncached(left, token, TraceKept::Whole, slots);
        }
        let key = Self::trace_key(
            left,
            token
                .key_ordinal()
                .expect("a letter token carries its rune's ordinal"),
            slots,
        );
        if let Some(memo) = self.trace_cache.as_ref()
            && let Some(entry) = memo.entries.get(&key)
        {
            let trace = memo.trace(&key, entry);
            replay_own(
                &mut self.fired_log,
                &self.capture_starts,
                (&self.deltas, &self.reads),
                entry.delta,
                entry.reads,
            );
            return Ok(trace);
        }
        if let Some((id, shared, entry)) =
            shared_memo_entry(&self.shared_memos, &mut self.shared_memo_stores, &key)
        {
            let trace = shared.memo.trace(entry);
            replay_shared(
                &mut self.fired,
                &mut self.fired_log,
                &self.capture_starts,
                &mut self.shared_memo_fired[id],
                entry.delta,
                shared.memo.delta(entry),
            );
            crate::index::journal_extend(shared.memo.reads(entry));
            self.shared_memo_hits[id] += 1;
            return Ok(trace);
        }
        self.settle_missed(left, token, slots, key)
    }

    /// Settle a letter window that the own trace memo and every shared memo were just asked for under `key` and do not hold, and record it, as [`Engine::transition_trace`] does after its lookups. A caller that has already looked the window up comes here so the window is not looked up twice.
    fn settle_missed(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
        key: TraceKey,
    ) -> Result<TransitionTrace, SettleError> {
        self.begin_capture();
        let trace = match self.transition_trace_uncached(left, token, TraceKept::Whole, slots) {
            Ok(trace) => trace,
            Err(error) => {
                self.abort_capture();
                return Err(error);
            }
        };
        let Captured { delta, reads } = self.end_capture();
        let made_room = self
            .trace_cache
            .as_mut()
            .expect("the memo is what brought us here")
            .insert(key, &trace, delta, reads);
        self.trace_evictions += u64::from(made_room);
        Ok(trace)
    }

    /// Read one or two fields from a window's settled record where the record sits in the memo, without copying it. [`Engine::transition_trace`] returns a whole owned trace, and the callers here want only a junction or a cell from the settled record, so a memo hit through it would clone the notes and the adjustment list to answer a question about one `Option`.
    ///
    /// A hit replays the fired delta as [`Engine::transition_trace`] does, because that keeps a warm engine's fired set equal to a cold one's.
    pub(crate) fn with_settled<T>(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
        read: impl Fn(&Settled) -> T,
    ) -> Result<T, SettleError> {
        let trace = match self.settled_from_memo(left, token, slots, &read) {
            MemoRead::Hit(answer) => return Ok(answer),
            MemoRead::Missed(key) => self.settle_missed(left, token, slots, key)?,
            MemoRead::Unkeyed => self.transition_trace(left, token, slots)?,
        };
        Ok(read(&trace.settled))
    }

    /// [`Engine::with_settled`] for a letter window not worth a memo entry: a hit is returned the same way, delta replayed, and a miss settles the window without recording it, and without the eliminations, notes and ranking only a whole trace carries ([`TraceKept::SettledOnly`]). The miss opens no capture of its own, so its firings go straight into the enclosing capture, which expands them to the pointers a recorded miss's delta would have added, and every window evaluated beneath it is memoized as usual. Its callers are [`Engine::prospect`]'s probe path, whose doc comment has the measurement that justifies skipping the entry, and the settled-window walk's windows that spell out their whole text, which no other text asks for ([`crate::walk::Walk::pins`]).
    pub(crate) fn with_settled_unrecorded<T>(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
        read: impl Fn(&Settled) -> T,
    ) -> Result<T, SettleError> {
        if let MemoRead::Hit(answer) = self.settled_from_memo(left, token, slots, &read) {
            return Ok(answer);
        }
        let trace = self.transition_trace_uncached(left, token, TraceKept::SettledOnly, slots)?;
        Ok(read(&trace.settled))
    }

    /// The memo's answer for one window, from the engine's own trace memo or a shared memo: the read applied to the settled record where it sits, with the entry's fired delta replayed, or what kind of miss it is ([`MemoRead`]).
    fn settled_from_memo<T>(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        slots: Slots,
        read: impl Fn(&Settled) -> T,
    ) -> MemoRead<T> {
        if token.kind() != TokenKind::Letter {
            return MemoRead::Unkeyed;
        }
        let Some(memo) = self.trace_cache.as_ref() else {
            return MemoRead::Unkeyed;
        };
        let key = Self::trace_key(
            left,
            token
                .key_ordinal()
                .expect("a letter token carries its rune's ordinal"),
            slots,
        );
        if let Some(entry) = memo.entries.get(&key) {
            let answer = read(memo.settled.get(entry.settled));
            replay_own(
                &mut self.fired_log,
                &self.capture_starts,
                (&self.deltas, &self.reads),
                entry.delta,
                entry.reads,
            );
            return MemoRead::Hit(answer);
        }
        let Some((id, shared, entry)) =
            shared_memo_entry(&self.shared_memos, &mut self.shared_memo_stores, &key)
        else {
            return MemoRead::Missed(key);
        };
        let answer = read(shared.memo.settled(entry));
        replay_shared(
            &mut self.fired,
            &mut self.fired_log,
            &self.capture_starts,
            &mut self.shared_memo_fired[id],
            entry.delta,
            shared.memo.delta(entry),
        );
        crate::index::journal_extend(shared.memo.reads(entry));
        self.shared_memo_hits[id] += 1;
        MemoRead::Hit(answer)
    }

    /// The E-UNACCEPTED-EXIT message for a window whose left committed an exit at `committed` that no cell of `rune_name` accepts.
    ///
    /// The lookahead closure let the left commit by reading one letter past this rune and nothing after it, so the message asks for this rune's candidates again with only that letter in view. Where some exist, the second letter past this rune is what closed the entry, whichever record reads it: an entry or pairing unlock's `then:`, or, for a stance that takes the entry only with an exit, an exit unlock's `then:` or the next rune's refusal. The message says so and gives the two edits that settle it. Where none exist, no rune file explains the window: its left is a hand-made one, or the tables or the closure are at fault, and the message says the closure should have stopped it.
    ///
    /// The second reading runs in an engine of its own with the read journal off, so it adds nothing to this engine's fired set, memos or read sets.
    fn unaccepted_exit_message(
        &self,
        left: &LeftContext,
        committed: Sym,
        rune_name: Sym,
        slots: Slots,
    ) -> String {
        let index = self.index();
        let settled = left
            .settled
            .as_ref()
            .expect("a committed junction comes from a settled left");
        let journaling = self.read_journal && !self.capture_starts.is_empty();
        if journaling {
            crate::index::journal_arm(false);
        }
        let in_view = Engine::new(index, self.features.iter().copied()).candidates(
            left,
            rune_name,
            slots.right1,
            UNKNOWN,
            None,
        );
        if journaling {
            crate::index::journal_arm(true);
        }
        let label = cell_label(index, &settled.cell);
        let height = index.resolve(committed);
        let rune = index.resolve(rune_name);
        if !in_view.is_ok_and(|cells| !cells.is_empty()) {
            return format!(
                "E-UNACCEPTED-EXIT: {label} committed an exit at {height} but {rune} has no acceptor cell (the lookahead closure should have prevented this commitment)"
            );
        }
        let before = index.resolve(settled.cell.rune);
        let next = slot_in_words(index, slots.right1);
        let second = slot_in_words(index, slots.right2);
        format!(
            "E-UNACCEPTED-EXIT: {label} joins {rune} at {height}, but no stance of {rune} takes that join when {next} and then {second} come after it. {before} makes the join because {rune} can take it before {next}, and that check does not reach {second}, which rules it out. Either have {before} stand down here, with a prefer whose mode: is absolute, for cell: {{exit: none}} over: {{exit: {height}}}, and whose right: reaches {second} through then:, or let {rune} take the join before {next} whatever comes after that"
        )
    }

    fn transition_trace_uncached(
        &mut self,
        left: &LeftContext,
        token: RightToken,
        kept: TraceKept,
        slots: Slots,
    ) -> Result<TransitionTrace, SettleError> {
        let index = self.index();
        let rune_name = token.letter();
        let Some(rune) = index.rune(rune_name) else {
            return Err(SettleError::Plain(format!(
                "{} is not a modeled rune",
                index.resolve(rune_name)
            )));
        };
        let committed = if left.kind == TokenKind::Letter {
            left.settled.as_ref().and_then(|settled| settled.junction)
        } else {
            None
        };
        let locked = left.kind == TokenKind::Zwnj && index.is_entry_bearing(rune_name);
        let whole = kept == TraceKept::Whole;
        // A whole trace reads the eliminations for its notes, and in explain mode for its ranking too. In trace-memo mode outside explain mode the notes are all it reads them for, so it reads them where the candidate memo's pool holds them instead of copying them out.
        let mut eliminations: Vec<Elimination> = Vec::new();
        let (mut survivors, pooled) = if !whole {
            let mut survivors = self.take_cells();
            self.candidates_read(left, rune_name, slots.right1, slots.right2, |cells| {
                survivors.extend_from_slice(cells);
            })?;
            (survivors, None)
        } else if self.explain_ranking || self.fired_log.is_none() {
            let cells = self.candidates(
                left,
                rune_name,
                slots.right1,
                slots.right2,
                Some(&mut eliminations),
            )?;
            let mut survivors = self.take_cells();
            survivors.extend_from_slice(&cells);
            (survivors, None)
        } else {
            let entry = self.candidates_entry(left, rune_name, slots.right1, slots.right2)?;
            let mut survivors = self.take_cells();
            survivors.extend_from_slice(self.candidates_cache.candidates.get(entry.candidates));
            (survivors, Some(entry.eliminations))
        };
        if survivors.is_empty() {
            if let Some(committed) = committed {
                if self.replay_errors_discarded {
                    return Err(SettleError::UnacceptedExit(String::new()));
                }
                return Err(SettleError::UnacceptedExit(
                    self.unaccepted_exit_message(left, committed, rune_name, slots),
                ));
            }
            return Err(SettleError::NoCandidate(format!(
                "{} has no candidate cells at all in this window",
                index.resolve(rune_name)
            )));
        }
        let mut notes: Vec<String> = Vec::new();
        let mut sink = NoteSink {
            list: whole.then_some(&mut notes),
        };
        // The pointer of every record that eliminated a candidate here goes into the notes, so the decision-rule TSVs and the emitted FEA carry per-rule provenance comments.
        let eliminated = match pooled {
            Some(id) => self.candidates_cache.eliminations.get(id),
            None => eliminations.as_slice(),
        };
        let texts = &mut self.pointer_texts;
        for elimination in eliminated {
            if let Some(provenance) = elimination.provenance.as_ref() {
                sink.push_text_once(|| {
                    texts
                        .entry(Pointer::of(provenance))
                        .or_insert_with(|| provenance_pointer(index, provenance))
                });
            }
        }

        // Each survivor's scores, in the order the survivors list them. A window has a handful of survivors, so a linear search finds one for less than hashing it into a table costs.
        let mut ranked = self.ranked_buffers.pop().unwrap_or_default();
        for candidate in &survivors {
            let prospect = self.prospect(rune_name, *candidate, slots, true)?;
            let join_count = Self::score(*candidate, committed, prospect);
            let scored = RankedCandidate {
                candidate: *candidate,
                join_count,
                prospect,
            };
            match ranked
                .iter_mut()
                .find(|entry| entry.candidate == *candidate)
            {
                Some(entry) => *entry = scored,
                None => ranked.push(scored),
            }
        }
        let scores = |candidate: &Candidate| -> RankedCandidate {
            *ranked
                .iter()
                .find(|entry| entry.candidate == *candidate)
                .expect("every survivor was ranked")
        };
        let mut decided_stage = DecidedStage::OnlyCandidate;
        let mut runner_up: Option<Candidate> = None;

        let mut follower = std::mem::take(&mut self.follower_reads);
        self.apply_prefers(
            true,
            rune,
            &mut follower,
            &mut survivors,
            left,
            slots,
            &mut sink,
        )?;
        if survivors.len() == 1 && ranked.len() > 1 {
            decided_stage = DecidedStage::AbsolutePrefer;
        }

        if survivors.len() > 1 {
            let best = survivors
                .iter()
                .map(|candidate| scores(candidate).join_count)
                .max()
                .expect("the survivor list is not empty");
            // Narrowed in place, in order, keeping the first survivor it drops as the runner-up.
            let mut first_dropped: Option<Candidate> = None;
            survivors.retain(|candidate| {
                let kept = scores(candidate).join_count == best;
                if !kept && first_dropped.is_none() {
                    first_dropped = Some(*candidate);
                }
                kept
            });
            if first_dropped.is_some() {
                runner_up = first_dropped;
                if survivors.len() == 1 {
                    decided_stage = DecidedStage::JoinCount;
                }
            }
        }

        if survivors.len() > 1 {
            let mut before = self.take_cells();
            before.extend_from_slice(&survivors);
            self.apply_prefers(
                false,
                rune,
                &mut follower,
                &mut survivors,
                left,
                slots,
                &mut sink,
            )?;
            if survivors.len() == 1 {
                decided_stage = DecidedStage::YieldingPrefer;
                runner_up = before
                    .iter()
                    .copied()
                    .find(|candidate| !survivors.contains(candidate));
            }
            self.give_cells(before);
        }
        follower.clear();
        self.follower_reads = follower;

        if survivors.len() > 1 {
            let best_order = survivors
                .iter()
                .map(|candidate| candidate.order_index)
                .min()
                .expect("the survivor list is not empty");
            let kept = survivors
                .iter()
                .filter(|candidate| candidate.order_index == best_order)
                .count();
            if kept == 1 {
                decided_stage = DecidedStage::Order;
                runner_up = survivors
                    .iter()
                    .copied()
                    .find(|candidate| candidate.order_index != best_order);
            }
            survivors.retain(|candidate| candidate.order_index == best_order);
        }

        let mut joint_tiebreak = false;
        if survivors.len() > 1 {
            survivors.sort_by_key(|candidate| tiebreak_key(index, candidate));
            decided_stage = DecidedStage::Tiebreak;
            runner_up = Some(survivors[1]);
            joint_tiebreak = survivors[0].junction.is_none() != survivors[1].junction.is_none();
        }

        let winner = survivors[0];
        self.give_cells(survivors);
        let settled = self.commit(
            rune,
            winner,
            locked,
            left,
            Slots::pair(slots.right1, slots.right2),
            &mut sink,
        )?;
        let prospect = scores(&winner).prospect;
        let ranking = (whole && self.explain_ranking).then(|| {
            let mut scored = ranked.clone();
            scored.sort_by_key(|entry| {
                (
                    -entry.join_count,
                    entry.candidate.order_index,
                    entry.candidate.exit_index,
                )
            });
            Box::new(TraceRanking {
                ranked: scored,
                eliminations,
                runner_up,
            })
        });
        ranked.clear();
        self.ranked_buffers.push(ranked);
        Ok(TransitionTrace {
            settled,
            joint_tiebreak,
            prospect,
            decided_stage,
            notes,
            ranking,
        })
    }
}

/// Append one candidate's elimination when the caller asked for eliminations. The description is built lazily because the closure and the prospect enumerate with eliminations off, and formatting unread text is avoidable cost in the enumeration's inner loop. For the same reason, a sink that is not building a ranking stores an empty description and keeps only the stage and the pointer the notes are built from.
fn record_elimination(
    sink: &mut EliminationSink<'_>,
    stage: EliminationStage,
    description: impl FnOnce() -> String,
    provenance: Option<&Provenance>,
) {
    let describe = sink.describe;
    if let Some(list) = sink.list.as_deref_mut() {
        list.push(Elimination {
            stage,
            description: if describe {
                description()
            } else {
                String::new()
            },
            provenance: provenance.cloned(),
        });
    }
}

/// The first shared memo that holds `key` and admits it, with its index among the shared memos and the entry. A shared memo whose exclusion covers the key's runes or the entry's reads is skipped, because that entry was settled under runes or classes this engine does not share. The key's runes are tested before the memo is read, since that test needs no entry and refuses most of the keys an exclusion refuses, so a memo's store counts only the gets that test leaves it. Each memo is read through this engine's store reader for it, `stores` holding one per shared memo in the same order.
fn shared_memo_entry<'b>(
    shared_memos: &'b [SharedMemo],
    stores: &mut [StoreReader],
    key: &TraceKey,
) -> Option<(usize, &'b SharedMemo, TraceEntry)> {
    shared_memos
        .iter()
        .zip(stores)
        .enumerate()
        .find_map(|(id, (shared, store))| {
            if shared.excluded.names(key) {
                return None;
            }
            shared
                .memo
                .entries
                .get(key, store)
                .filter(|entry| shared.excluded.admits_reads(shared.memo.reads(*entry)))
                .map(|entry| (id, shared, entry))
        })
}

/// Replay one own-memo entry's fired delta and read set into the open capture, each journaled as its id rather than copied member by member, and the empty set not at all. The empty set is told apart by its id, because reading the set from its table would cost a cache miss per hit in a table of hundreds of thousands of sets. It takes only the fields it touches, not the whole engine, so a hit can replay the entry while the memo is borrowed: the memo, the pools and the journal are disjoint fields. The fired set is not touched, because an own entry's pointers entered it when the entry was recorded (the journal inserts every pointer it logs). An open capture still needs the delta, because the enclosing window's delta must include what its evaluation would have fired. A configuration's windows hit their own memo tens of millions of times, and a hash insert per pointer per hit measured as most of a hit's cost.
fn replay_own(
    fired_log: &mut Option<Vec<Logged>>,
    capture_starts: &[usize],
    pools: (&DeltaPool, &ReadsPool),
    delta: DeltaId,
    reads: ReadsId,
) {
    if capture_starts.is_empty() {
        return;
    }
    let log = fired_log
        .as_mut()
        .expect("a capture is only ever open while the journal exists");
    if !pools.0.names_nothing(delta) {
        log.push(Logged::Delta(delta));
    }
    if !pools.1.names_nothing(reads) {
        log.push(Logged::Reads(reads));
    }
}

/// Replay a delta held outside this engine's pool into the open capture, pointer by pointer.
fn replay_into(fired_log: &mut Option<Vec<Logged>>, capture_starts: &[usize], delta: &[Pointer]) {
    if delta.is_empty() || capture_starts.is_empty() {
        return;
    }
    let log = fired_log
        .as_mut()
        .expect("a capture is only ever open while the journal exists");
    log.extend(delta.iter().copied().map(Logged::Fired));
}

/// A closing capture's delta: its slice of the fired log with each recorded delta expanded, deduplicated keeping each pointer's first firing, and interned. A recorded delta already expanded in this slice adds nothing new, so it is skipped whole. A slice whose firings are one recorded delta, journaled once or more, is that delta.
fn close_delta(logged: &[Logged], deltas: &mut DeltaPool, scratch: &mut CaptureScratch) -> DeltaId {
    let mut only = None;
    let mut whole = true;
    for item in logged {
        match *item {
            Logged::Fired(_) => whole = false,
            Logged::Delta(id) => match only {
                None => only = Some(id),
                Some(held) if held == id => {}
                Some(_) => whole = false,
            },
            Logged::Reads(_) => {}
        }
    }
    if whole && let Some(id) = only {
        return id;
    }
    let CaptureScratch {
        expanded, delta, ..
    } = scratch;
    expanded.clear();
    delta.clear();
    for item in logged {
        match *item {
            Logged::Fired(pointer) => {
                if !delta.contains(&pointer) {
                    delta.push(pointer);
                }
            }
            Logged::Delta(id) => {
                if !expanded.contains(&id.0) {
                    expanded.push(id.0);
                    for &pointer in deltas.get(id) {
                        if !delta.contains(&pointer) {
                            delta.push(pointer);
                        }
                    }
                }
            }
            Logged::Reads(_) => {}
        }
    }
    deltas.intern(delta)
}

/// A closing capture's read set: the reads journaled since `read_start` with the members of each recorded read set in its slice of the fired log, sorted with repeats collapsed, and interned. A capture that journaled no read of its own and one recorded read set, once or more, read that set.
fn close_reads(
    logged: &[Logged],
    read_start: usize,
    reads: &mut ReadsPool,
    scratch: &mut CaptureScratch,
) -> ReadsId {
    let CaptureScratch {
        expanded,
        reads: gathered,
        ..
    } = scratch;
    gathered.clear();
    crate::index::journal_view(|journal| gathered.extend_from_slice(&journal[read_start..]));
    let mut only = None;
    let mut whole = gathered.is_empty();
    for item in logged {
        if let Logged::Reads(id) = *item {
            match only {
                None => only = Some(id),
                Some(held) if held == id => {}
                Some(_) => whole = false,
            }
        }
    }
    if whole && let Some(id) = only {
        return id;
    }
    expanded.clear();
    for item in logged {
        if let Logged::Reads(id) = *item
            && !expanded.contains(&id.0)
        {
            expanded.push(id.0);
            gathered.extend_from_slice(reads.get(id));
        }
    }
    gathered.sort_unstable();
    gathered.dedup();
    reads.intern(gathered)
}

/// Empty `memo` in place, keeping its table, when it holds `ceiling` entries, so the insert that follows fills the table again instead of doubling it ([`MemoCeilings`]). Returns whether it emptied the memo.
fn clear_at_ceiling<K, V>(memo: &mut HashMap<K, V>, ceiling: usize) -> bool {
    if memo.len() < ceiling {
        return false;
    }
    memo.clear();
    true
}

/// Replay a shared memo entry's fired delta pointer by pointer, since its id indexes another engine's pool. The shared memo's pointers were journaled by that engine, so the fired set holds them only after this engine has replayed that delta id once. `replayed` has one flag per delta id of the shared memo.
fn replay_shared(
    fired: &mut HashSet<Pointer>,
    fired_log: &mut Option<Vec<Logged>>,
    capture_starts: &[usize],
    replayed: &mut [bool],
    id: DeltaId,
    delta: &[Pointer],
) {
    if delta.is_empty() {
        return;
    }
    if !replayed[id.index()] {
        fired.extend(delta.iter().copied());
        replayed[id.index()] = true;
    }
    replay_into(fired_log, capture_starts, delta);
}

/// One authored value from a `cell:`, `over:` or `pick:` mapping. The model keeps these as ordered lists of two or three keys, so a linear scan is the lookup.
fn pattern_value(pattern: &Table<Sym>, key: Sym) -> Option<Sym> {
    pattern
        .iter()
        .find(|(field, _)| *field == key)
        .map(|(_, value)| *value)
}

/// Whether a cell pattern describes this candidate. The pattern names states rather than live heights, so an absent side is the `none` state and matches a pattern that asks for it.
fn cell_pattern_matches(vocab: &Vocab, pattern: &Table<Sym>, candidate: &Candidate) -> bool {
    if let Some(wanted) = pattern_value(pattern, vocab.entry)
        && wanted != vocab.height_state(candidate.entry)
    {
        return false;
    }
    if let Some(wanted) = pattern_value(pattern, vocab.exit)
        && wanted != vocab.height_state(candidate.junction)
    {
        return false;
    }
    true
}

/// [`resolve_pick_matches`] on a resolve record's own pick. A resolve without one admits nothing, and never applies ([`Engine::apply_resolution`]).
fn resolve_admits(vocab: &Vocab, resolve: &PolicyRecord, candidate: &Candidate) -> bool {
    resolve
        .pick
        .as_ref()
        .is_some_and(|pick| resolve_pick_matches(vocab, pick, candidate))
}

/// Whether a resolve's `pick:` admits this candidate: the stance when one is named, and the entry and exit keys read as a cell pattern. A pick that names only a stance imposes no cell pattern at all.
fn resolve_pick_matches(vocab: &Vocab, pick: &Table<Sym>, candidate: &Candidate) -> bool {
    if let Some(wanted) = pattern_value(pick, vocab.stance)
        && candidate.stance != wanted
    {
        return false;
    }
    let names_a_side =
        pattern_value(pick, vocab.entry).is_some() || pattern_value(pick, vocab.exit).is_some();
    !names_a_side || cell_pattern_matches(vocab, pick, candidate)
}

/// A `pick:` as its (key, value) text pairs, sorted: the form in which two resolves' picks are compared for agreement.
fn sorted_pick_items<'a>(index: &'a SpecIndex, pick: &Table<Sym>) -> Vec<(&'a str, &'a str)> {
    let mut items: Vec<(&str, &str)> = pick
        .iter()
        .map(|(key, value)| (index.resolve(*key), index.resolve(*value)))
        .collect();
    items.sort();
    items
}

/// `text`, or `fallback` when `text` is empty. An empty value is possible: `id: ""` and a registry height named `""` both survive `kernel_io`'s reader, so a test for absence alone would print an empty field. Only the message-formatting sites use this. The `when:` clause beside them writes its family names as they are, empty or not.
fn text_or<'a>(text: &'a str, fallback: &'a str) -> &'a str {
    if text.is_empty() { fallback } else { text }
}

/// A provenance as the notes and the error messages write it. A record with no provenance prints `None`, which also shows that it was authored without a pointer.
pub(crate) fn provenance_text(index: &SpecIndex, provenance: Option<&Provenance>) -> String {
    match provenance {
        Some(provenance) => provenance_pointer(index, provenance),
        None => "None".to_owned(),
    }
}

/// A gathered prefer record as the prefer stage's notes and errors write it: its pointer, followed by its position when the follower's position gathered it from a file that also holds one of `rune_name`'s prefers. The file alone cannot tell the two positions apart there. At a doubled letter both positions gather one rune's records, and a ligature's copies of its last letter's exit-side records keep that letter's file, so the file repeats across a junction between a ligature and its last letter, or between two ligatures that end in one letter, in either order.
fn gathered_text(index: &SpecIndex, rune_name: Sym, entry: OwnedRecord<'_>) -> String {
    let pointer = provenance_text(index, entry.record.provenance.as_ref());
    let file = |record: &PolicyRecord| record.provenance.as_ref().map(|provenance| provenance.file);
    let shares_current_file = || {
        index.rune(rune_name).is_some_and(|rune| {
            rune.policy
                .prefer
                .iter()
                .any(|record| file(record) == file(entry.record))
        })
    };
    if entry.at == Position::Follower && shares_current_file() {
        format!("{pointer} (at the follower's position)")
    } else {
        pointer
    }
}

/// Note one applied adjustment record on the trace, once. A record with no provenance notes nothing, because there is no pointer for the TSV to carry.
fn note_applied(index: &SpecIndex, notes: &mut NoteSink<'_>, record: Option<&PolicyRecord>) {
    if let Some(provenance) = record.and_then(|record| record.provenance.as_ref()) {
        notes.push_once(|| provenance_pointer(index, provenance));
    }
}

/// The adjustment tokens one side's chosen extend and contract produce. Both records apply, so their pixels add up on the side. The tokens come in grammar order: the side's binding, then the extension, then the contract's trim and, only when the contract has neither a binding nor a trim, its plain contraction. The order only spells the cell's label. Geometry (`engine/build-rs/src/geometry.rs`) applies a cell's bindings before its other tokens wherever they stand, so that the connector arithmetic lengthens or shortens the bound drawing, whichever record names the binding and whichever side it is on. A side is drawn only one way, so two records that bind it to different drawings raise E-INCOMPARABLE, and two that bind the same drawing write it once. An extend of zero pixels produces no extension token, while a contract of zero pixels still produces its token: the extension is read for a nonzero value and the contraction for presence.
fn adjustment_tokens(
    index: &SpecIndex,
    side: Side,
    extend: Option<&PolicyRecord>,
    contract: Option<&PolicyRecord>,
) -> Result<Vec<AdjustmentToken>, SettleError> {
    if let (Some(extend_record), Some(contract_record)) = (extend, contract)
        && let (Some(extend_bind), Some(contract_bind)) = (extend_record.bind, contract_record.bind)
        && extend_bind != contract_bind
    {
        let described = |record: &PolicyRecord| match &record.provenance {
            Some(provenance) => provenance_pointer(index, provenance),
            None => index.resolve(record.kind).to_owned(),
        };
        let side_name = match side {
            Side::Entry => "entry",
            Side::Exit => "exit",
        };
        return Err(SettleError::Incomparable(format!(
            "E-INCOMPARABLE: an extend record and a contract record bind the {side_name} side to different drawings: {} binds {}; {} binds {}. A side is drawn only one way, so settle it by editing the records: bind the same drawing, drop one record's bind:, or narrow one record's when: so the two no longer co-match.",
            described(extend_record),
            index.resolve(extend_bind),
            described(contract_record),
            index.resolve(contract_bind),
        )));
    }
    let mut tokens: Vec<AdjustmentToken> = Vec::new();
    if let Some(bind) = extend
        .and_then(|record| record.bind)
        .or_else(|| contract.and_then(|record| record.bind))
    {
        tokens.push(AdjustmentToken::Bind(side, bind));
    }
    if let Some(record) = extend
        && let Some(by) = record.by
        && by != 0
    {
        tokens.push(AdjustmentToken::Extend(side, by));
    }
    if let Some(record) = contract {
        if let Some(trim) = record.trim {
            tokens.push(AdjustmentToken::Trim(side, trim));
        }
        if let Some(by) = record.by
            && record.bind.is_none()
            && record.trim.is_none()
        {
            tokens.push(AdjustmentToken::Contract(side, by));
        }
    }
    Ok(tokens)
}

/// The final tiebreak's sort key: realizing the junction beats declining it, a lower junction beats a higher one, and the exit row's declaration index decides the rest. Realizing the left junction is the same for every candidate, because entry binding is bilateral, so it is not part of the key.
fn tiebreak_key(index: &SpecIndex, candidate: &Candidate) -> (usize, i64, usize) {
    match candidate.junction {
        Some(junction) => (
            0,
            index.y_of(junction).expect(
                "a candidate's junction is registry-declared, as registry.heights[…] assumes",
            ),
            candidate.exit_index,
        ),
        None => (1, 1_000_000, candidate.exit_index),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::SettleErrorKind;
    use crate::index::fixtures;
    use crate::types::{NO_EXIT_INDEX, SPACE};

    /// A JSON object over already-built pieces, for mappings whose keys the fixtures build.
    fn object(entries: &[(String, String)]) -> String {
        let pairs: Vec<String> = entries
            .iter()
            .map(|(key, value)| format!("\"{key}\":{value}"))
            .collect();
        format!("{{{}}}", pairs.join(","))
    }

    fn row(height: &str, overrides: &[(&str, &str)]) -> (String, String) {
        (height.to_owned(), fixtures::row(height, overrides))
    }

    fn surface(entries: &str, exits: &str, extra: &[(&str, &str)]) -> String {
        let mut fields = vec![("entries", entries), ("exits", exits)];
        fields.extend_from_slice(extra);
        fixtures::surface(&fields)
    }

    fn stance(name: &str, surface: &str) -> (String, String) {
        (
            name.to_owned(),
            fixtures::stance(name, &[("surface", surface)]),
        )
    }

    fn letter(name: &str, stances: &[(String, String)], policy: &str) -> (String, String) {
        let stances = object(stances);
        (
            name.to_owned(),
            fixtures::rune(name, &[("stances", stances.as_str()), ("policy", policy)]),
        )
    }

    fn spec_of(runes: &[(String, String)]) -> SpecIndex {
        fixtures::index_of(&fixtures::dump(
            &object(runes),
            &fixtures::four_family_registry(),
        ))
    }

    fn plain_policy() -> String {
        fixtures::policy(&[])
    }

    /// The small alphabet most of these tests enumerate over.
    ///
    /// `qsPea` is the rune under enumeration: `half` enters at the baseline and exits at both heights, and `full` has no entry surface and exits only at the baseline. `qsTea` accepts a baseline entry and offers no exit, so it accepts at the baseline and not at the x-height, which rules out `qsPea`'s x-height exit. `qsMay` accepts a baseline entry only through an `ss03` unlock, and `qsIt` has no surface at all, so nothing reaches it.
    fn alphabet() -> SpecIndex {
        let pea = letter(
            "qsPea",
            &[
                stance(
                    "half",
                    &surface(
                        &object(&[row("baseline", &[])]),
                        &object(&[row("baseline", &[]), row("x-height", &[])]),
                        &[],
                    ),
                ),
                stance(
                    "full",
                    &surface("{}", &object(&[row("baseline", &[])]), &[]),
                ),
            ],
            &plain_policy(),
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "plain",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        let may = letter(
            "qsMay",
            &[stance(
                "alt",
                &surface(
                    &object(&[row("baseline", &[("selectable", "false")])]),
                    "{}",
                    &[(
                        "unlocks",
                        &fixtures::seq(&[
                            r#"{"feature":"ss03","entry":"baseline","exit":null,"pairing":null,"when":null,"why":null,"provenance":["qsMay.yaml","stances.alt.unlocks[0]"]}"#,
                        ]),
                    )],
                ),
            )],
            &plain_policy(),
        );
        let it = letter(
            "qsIt",
            &[stance("solo", &surface("{}", "{}", &[]))],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may, it])
    }

    fn no_features() -> Vec<Sym> {
        Vec::new()
    }

    fn letter_token(index: &SpecIndex, name: &str) -> RightToken {
        fixtures::letter(index, name)
    }

    /// A settled letter left carrying `junction`, built from a real (rune, stance) pair, since [`LeftContext::letter`] panics on any other.
    fn settled_left(
        index: &SpecIndex,
        rune: &str,
        stance: &str,
        junction: Option<&str>,
    ) -> LeftContext {
        let junction = junction.map(|height| fixtures::sym(index, height));
        LeftContext::letter(
            index,
            Settled {
                cell: CellId {
                    rune: fixtures::sym(index, rune),
                    stance: fixtures::sym(index, stance),
                    entry: None,
                    exit: junction,
                    adjustments: Vec::new(),
                },
                junction,
                extension: 0,
            },
        )
    }

    fn descriptions(eliminations: &[Elimination]) -> Vec<&str> {
        eliminations
            .iter()
            .map(|elimination| elimination.description.as_str())
            .collect()
    }

    #[test]
    fn enumeration_offers_every_stance_and_every_exit_row_the_closure_admits() {
        let index = alphabet();
        let mut engine = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        let half = fixtures::sym(&index, "half");
        let full = fixtures::sym(&index, "full");
        let baseline = fixtures::sym(&index, "baseline");
        assert_eq!(
            out,
            vec![
                Candidate::joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    half,
                    None,
                    baseline,
                    0,
                    0
                ),
                Candidate::non_joining(&index, fixtures::sym(&index, "qsPea"), half, None, 0),
                Candidate::joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    full,
                    None,
                    baseline,
                    1,
                    0
                ),
                Candidate::non_joining(&index, fixtures::sym(&index, "qsPea"), full, None, 1),
            ]
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: exit x-height has no refusal-aware acceptor cell on qsTea"],
            "qsTea accepts nothing at the x-height, so that exit is never a candidate"
        );
        assert_eq!(eliminations[0].stage, EliminationStage::LookaheadClosure);
    }

    #[test]
    fn a_committed_junction_binds_the_entry_or_eliminates_the_stance() {
        let index = alphabet();
        let mut engine = Engine::new(&index, no_features());
        let baseline = fixtures::sym(&index, "baseline");
        let tea = fixtures::sym(&index, "qsTea");
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &settled_left(&index, "qsPea", "half", Some("baseline")),
                tea,
                EDGE,
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::non_joining(
                &index,
                tea,
                fixtures::sym(&index, "plain"),
                Some(baseline),
                0
            )]
        );
        assert!(eliminations.is_empty());

        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &settled_left(&index, "qsPea", "half", Some("x-height")),
                tea,
                EDGE,
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert!(out.is_empty());
        assert_eq!(
            descriptions(&eliminations),
            ["qsTea.plain: no available entry row at x-height against the committed junction"]
        );
        assert_eq!(eliminations[0].stage, EliminationStage::EntryBinding);
    }

    #[test]
    fn an_unlock_grants_the_entry_its_feature_names_and_fires_saying_so() {
        let index = alphabet();
        let may = fixtures::sym(&index, "qsMay");
        let left = settled_left(&index, "qsPea", "half", Some("baseline"));

        let mut locked = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = locked
            .candidates(&left, may, EDGE, EDGE, Some(&mut eliminations))
            .expect("the fixture raises nothing");
        assert!(out.is_empty());
        assert_eq!(
            descriptions(&eliminations),
            ["qsMay.alt: no available entry row at baseline against the committed junction"]
        );
        assert!(locked.fired().is_empty());

        let mut unlocked = Engine::new(&index, [fixtures::sym(&index, "ss03")]);
        let out = unlocked
            .candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::non_joining(
                &index,
                may,
                fixtures::sym(&index, "alt"),
                Some(fixtures::sym(&index, "baseline")),
                0
            )]
        );
        let pointers: Vec<String> = unlocked
            .fired()
            .iter()
            .map(|pointer| pointer.text(&index))
            .collect();
        assert_eq!(pointers, ["qsMay.yaml:stances.alt.unlocks[0]"]);
    }

    #[test]
    fn an_entry_unlock_names_its_feature_in_the_note_the_commit_carries() {
        let index = alphabet();
        let ss03 = fixtures::sym(&index, "ss03");
        let mut engine = Engine::new(&index, [ss03]);
        let rune = index
            .rune(fixtures::sym(&index, "qsMay"))
            .expect("qsMay is modeled");
        let stance = index.stance(
            index
                .stance_id(rune.name, fixtures::sym(&index, "alt"))
                .expect("qsMay declares alt"),
        );
        let (available, note) = engine
            .entry_available(
                rune,
                stance,
                fixtures::sym(&index, "baseline"),
                &LeftContext::boundary(TokenKind::Edge),
                EDGE,
                EDGE,
            )
            .expect("the fixture raises nothing");
        assert!(available);
        assert_eq!(note.as_deref(), Some("unlocked by ss03"));
    }

    /// `qsPea.half` enters at the baseline, exits at both heights, and carries the caller's `pairings`. `qsTea` enters at either height, so only the pairing rule can remove a candidate.
    fn pairing_spec(pairings: &str) -> SpecIndex {
        let pea = letter(
            "qsPea",
            &[stance(
                "half",
                &surface(
                    &object(&[row("baseline", &[])]),
                    &object(&[row("baseline", &[]), row("x-height", &[])]),
                    &[("pairings", pairings)],
                ),
            )],
            &plain_policy(),
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "plain",
                &surface(
                    &object(&[row("baseline", &[]), row("x-height", &[])]),
                    "{}",
                    &[],
                ),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea])
    }

    #[test]
    fn a_never_pairing_kills_only_the_combination_it_names() {
        let index =
            pairing_spec(r#"{"never":[{"entry":"baseline","exit":"x-height"}],"only":null}"#);
        let mut engine = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &settled_left(&index, "qsPea", "half", Some("baseline")),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        let half = fixtures::sym(&index, "half");
        let baseline = fixtures::sym(&index, "baseline");
        assert_eq!(
            out,
            vec![
                Candidate::joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    half,
                    Some(baseline),
                    baseline,
                    0,
                    0
                ),
                Candidate::non_joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    half,
                    Some(baseline),
                    0
                ),
            ]
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: pairing (baseline, x-height) not allowed"]
        );
        assert_eq!(eliminations[0].stage, EliminationStage::Pairings);
    }

    #[test]
    fn an_only_list_closes_the_set_and_can_withdraw_the_non_joining_cell() {
        let index = pairing_spec(r#"{"never":[],"only":[{"entry":"baseline","exit":"baseline"}]}"#);
        let mut engine = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &settled_left(&index, "qsPea", "half", Some("baseline")),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::joining(
                &index,
                fixtures::sym(&index, "qsPea"),
                fixtures::sym(&index, "half"),
                Some(fixtures::sym(&index, "baseline")),
                fixtures::sym(&index, "baseline"),
                0,
                0
            )]
        );
        assert_eq!(
            descriptions(&eliminations),
            [
                "qsPea.half: pairing (baseline, x-height) not allowed",
                "qsPea.half: pairing (baseline, none) not allowed",
            ]
        );
    }

    /// `qsPea` refuses to join any letter except `qsTea`. Both followers enter at the baseline, so the closure admits either one and only the refusal tells them apart.
    fn refusal_spec() -> SpecIndex {
        let carve = fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]);
        let right = fixtures::condition(&[
            ("is_token", "\"letter\""),
            ("except_", &fixtures::seq(&[carve.as_str()])),
        ]);
        let refuse = fixtures::record(&[
            ("kind", "\"refuse\""),
            ("when", &fixtures::when(&[("right", right.as_str())])),
            ("why", "\"the reach is unsupported\""),
            (
                "provenance",
                &fixtures::names(&["qsPea.yaml", "policy.refuse[0]"]),
            ),
        ]);
        let pea = letter(
            "qsPea",
            &[stance(
                "half",
                &surface("{}", &object(&[row("baseline", &[])]), &[]),
            )],
            &fixtures::policy(&[("refuse", &fixtures::seq(&[refuse.as_str()]))]),
        );
        let acceptor = |name: &str, stance_name: &str| {
            letter(
                name,
                &[stance(
                    stance_name,
                    &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                )],
                &plain_policy(),
            )
        };
        spec_of(&[pea, acceptor("qsTea", "plain"), acceptor("qsIt", "solo")])
    }

    #[test]
    fn a_refusal_kills_the_joining_cell_and_its_except_carve_out_spares_it() {
        let index = refusal_spec();
        let mut engine = Engine::new(&index, no_features());
        let pea = fixtures::sym(&index, "qsPea");
        let half = fixtures::sym(&index, "half");
        let baseline = fixtures::sym(&index, "baseline");

        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                letter_token(&index, "qsIt"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::non_joining(&index, pea, half, None, 0)],
            "a whole-join refusal never speaks to the non-joining cell"
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: exit baseline refused \u{2014} the reach is unsupported"]
        );
        assert_eq!(eliminations[0].stage, EliminationStage::Refuse);
        assert_eq!(
            eliminations[0]
                .provenance
                .as_ref()
                .map(|provenance| Pointer::of(provenance).text(&index)),
            Some("qsPea.yaml:policy.refuse[0]".to_owned())
        );
        assert!(engine.fired().contains(&Pointer {
            file: fixtures::sym(&index, "qsPea.yaml"),
            path: fixtures::sym(&index, "policy.refuse[0]"),
        }));

        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![
                Candidate::joining(&index, pea, half, None, baseline, 0, 0),
                Candidate::non_joining(&index, pea, half, None, 0),
            ]
        );
        assert!(eliminations.is_empty());
    }

    /// `qsPea.half`'s baseline exit is scoped toward `qsTea` only, and carries provenance so a test can check whether it fired.
    fn row_scope_spec() -> SpecIndex {
        let scope = fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]);
        let exit = row(
            "baseline",
            &[
                ("scope", &fixtures::seq(&[scope.as_str()])),
                (
                    "provenance",
                    &fixtures::names(&["qsPea.yaml", "stances.half.exits.baseline"]),
                ),
            ],
        );
        let pea = letter(
            "qsPea",
            &[stance("half", &surface("{}", &object(&[exit]), &[]))],
            &plain_policy(),
        );
        let acceptor = |name: &str, stance_name: &str| {
            letter(
                name,
                &[stance(
                    stance_name,
                    &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                )],
                &plain_policy(),
            )
        };
        spec_of(&[pea, acceptor("qsTea", "plain"), acceptor("qsIt", "solo")])
    }

    /// `qsPea.half` declares a baseline exit scoped toward `qsTea` and an `ss03` exit unlock at that height whose `when:` names `qsIt` on the right; `qsTea`, `qsIt` and `qsDay` each accept a baseline join. With `undeclared`, the stance declares no exit and the unlock grants the x-height instead, where the three accept too.
    fn exit_unlock_spec(undeclared: bool) -> SpecIndex {
        let toward_tea = fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]);
        let right_it = fixtures::condition(&[("family", &fixtures::names(&["qsIt"]))]);
        let when = fixtures::when(&[("right", right_it.as_str())]);
        let height = if undeclared { "x-height" } else { "baseline" };
        let unlock = format!(
            r#"{{"feature":"ss03","entry":null,"exit":"{height}","pairing":null,"when":{when},"why":null,"provenance":["qsPea.yaml","stances.half.unlocks[0]"]}}"#
        );
        let exits = if undeclared {
            "{}".to_owned()
        } else {
            object(&[row(
                "baseline",
                &[
                    ("scope", &fixtures::seq(&[toward_tea.as_str()])),
                    (
                        "provenance",
                        &fixtures::names(&["qsPea.yaml", "stances.half.exits.baseline"]),
                    ),
                ],
            )])
        };
        let pea = letter(
            "qsPea",
            &[stance(
                "half",
                &surface(
                    "{}",
                    &exits,
                    &[("unlocks", &fixtures::seq(&[unlock.as_str()]))],
                ),
            )],
            &plain_policy(),
        );
        let acceptor = |name: &str| {
            letter(
                name,
                &[stance(
                    "plain",
                    &surface(&object(&[row(height, &[])]), "{}", &[]),
                )],
                &plain_policy(),
            )
        };
        spec_of(&[pea, acceptor("qsTea"), acceptor("qsIt"), acceptor("qsDay")])
    }

    /// The joining heights `qsPea.half` offers before `follower` under `features`.
    fn exit_unlock_joins(
        index: &SpecIndex,
        features: Vec<Sym>,
        follower: &str,
    ) -> Vec<Option<Sym>> {
        let mut engine = Engine::new(index, features);
        engine
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                fixtures::sym(index, "qsPea"),
                letter_token(index, follower),
                EDGE,
                None,
            )
            .expect("the fixture raises nothing")
            .iter()
            .filter_map(|candidate| candidate.junction)
            .map(Some)
            .collect()
    }

    #[test]
    fn an_exit_unlock_at_a_declared_height_widens_its_toward_scope_as_far_as_its_when() {
        let index = exit_unlock_spec(false);
        let baseline = fixtures::sym(&index, "baseline");
        let ss03 = || vec![fixtures::sym(&index, "ss03")];
        assert_eq!(
            exit_unlock_joins(&index, no_features(), "qsTea"),
            vec![Some(baseline)]
        );
        assert_eq!(
            exit_unlock_joins(&index, no_features(), "qsIt"),
            Vec::<Option<Sym>>::new(),
            "without its feature the unlock admits nothing the row's scope refuses"
        );
        assert_eq!(
            exit_unlock_joins(&index, ss03(), "qsTea"),
            vec![Some(baseline)]
        );
        assert_eq!(
            exit_unlock_joins(&index, ss03(), "qsIt"),
            vec![Some(baseline)],
            "under its feature the unlock admits the neighbor its when: names"
        );
        assert_eq!(
            exit_unlock_joins(&index, ss03(), "qsDay"),
            Vec::<Option<Sym>>::new(),
            "and no neighbor its when: refuses"
        );
    }

    #[test]
    fn an_exit_unlock_at_an_undeclared_height_admits_only_what_its_when_admits() {
        let index = exit_unlock_spec(true);
        let x_height = fixtures::sym(&index, "x-height");
        let ss03 = || vec![fixtures::sym(&index, "ss03")];
        assert_eq!(
            exit_unlock_joins(&index, no_features(), "qsIt"),
            Vec::<Option<Sym>>::new()
        );
        assert_eq!(
            exit_unlock_joins(&index, ss03(), "qsIt"),
            vec![Some(x_height)]
        );
        assert_eq!(
            exit_unlock_joins(&index, ss03(), "qsTea"),
            Vec::<Option<Sym>>::new()
        );
    }

    #[test]
    fn an_exit_unlock_at_an_undeclared_height_fires_only_where_it_admits_a_letter() {
        let index = exit_unlock_spec(true);
        let fires_before = |follower: &str| {
            let mut engine = Engine::new(&index, vec![fixtures::sym(&index, "ss03")]);
            engine
                .candidates(
                    &LeftContext::boundary(TokenKind::Edge),
                    fixtures::sym(&index, "qsPea"),
                    letter_token(&index, follower),
                    EDGE,
                    None,
                )
                .expect("the fixture raises nothing");
            engine.fired().contains(&Pointer {
                file: fixtures::sym(&index, "qsPea.yaml"),
                path: fixtures::sym(&index, "stances.half.unlocks[0]"),
            })
        };
        assert!(fires_before("qsIt"));
        assert!(!fires_before("qsTea"));
    }

    #[test]
    fn a_toward_scope_admits_only_the_followers_it_names() {
        let index = row_scope_spec();
        let pea = fixtures::sym(&index, "qsPea");
        let pointer = Pointer {
            file: fixtures::sym(&index, "qsPea.yaml"),
            path: fixtures::sym(&index, "stances.half.exits.baseline"),
        };

        let mut refused = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = refused
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                letter_token(&index, "qsIt"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::non_joining(
                &index,
                pea,
                fixtures::sym(&index, "half"),
                None,
                0
            )]
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: exit baseline toward-scope does not admit qsIt"]
        );
        assert_eq!(eliminations[0].stage, EliminationStage::RowScope);
        assert!(
            !refused.fired().contains(&pointer),
            "a scope that admitted nothing did not fire"
        );

        let mut admitted = Engine::new(&index, no_features());
        admitted
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                letter_token(&index, "qsTea"),
                EDGE,
                None,
            )
            .expect("the fixture raises nothing");
        assert!(admitted.fired().contains(&pointer));
    }

    #[test]
    fn require_withholds_the_side_the_stance_says_it_cannot_do_without() {
        let index = spec_of(&[
            letter(
                "qsPea",
                &[
                    stance(
                        "half",
                        &surface(
                            &object(&[row("baseline", &[])]),
                            &object(&[row("baseline", &[])]),
                            &[("require", &fixtures::names(&["entry"]))],
                        ),
                    ),
                    stance(
                        "full",
                        &surface(
                            "{}",
                            &object(&[row("baseline", &[])]),
                            &[("require", &fixtures::names(&["exit"]))],
                        ),
                    ),
                ],
                &plain_policy(),
            ),
            letter(
                "qsTea",
                &[stance(
                    "plain",
                    &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                )],
                &plain_policy(),
            ),
        ]);
        let mut engine = Engine::new(&index, no_features());
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![Candidate::joining(
                &index,
                fixtures::sym(&index, "qsPea"),
                fixtures::sym(&index, "full"),
                None,
                fixtures::sym(&index, "baseline"),
                1,
                0
            )],
            "half needs an entry it cannot have at the run edge, and full may not stand unjoined"
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: requires a live entry"]
        );
        assert_eq!(eliminations[0].stage, EliminationStage::Require);
    }

    #[test]
    fn an_unlock_exit_is_placed_past_the_declared_rows_and_never_shadows_one() {
        let index = spec_of(&[
            letter(
                "qsPea",
                &[stance(
                    "half",
                    &surface(
                        "{}",
                        &object(&[row("baseline", &[])]),
                        &[(
                            "unlocks",
                            &fixtures::seq(&[
                                r#"{"feature":"ss03","entry":null,"exit":"x-height","pairing":null,"when":null,"why":null,"provenance":["qsPea.yaml","stances.half.unlocks[0]"]}"#,
                                r#"{"feature":"ss03","entry":null,"exit":"baseline","pairing":null,"when":null,"why":null,"provenance":["qsPea.yaml","stances.half.unlocks[1]"]}"#,
                            ]),
                        )],
                    ),
                )],
                &plain_policy(),
            ),
            letter(
                "qsTea",
                &[stance(
                    "plain",
                    &surface(
                        &object(&[row("baseline", &[]), row("x-height", &[])]),
                        "{}",
                        &[],
                    ),
                )],
                &plain_policy(),
            ),
        ]);
        let pea = fixtures::sym(&index, "qsPea");
        let half = fixtures::sym(&index, "half");
        let baseline = fixtures::sym(&index, "baseline");
        let x_height = fixtures::sym(&index, "x-height");
        let tea = letter_token(&index, "qsTea");

        let mut locked = Engine::new(&index, no_features());
        let out = locked
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                tea,
                EDGE,
                None,
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![
                Candidate::joining(&index, pea, half, None, baseline, 0, 0),
                Candidate::non_joining(&index, pea, half, None, 0),
            ]
        );

        let mut unlocked = Engine::new(&index, [fixtures::sym(&index, "ss03")]);
        let out = unlocked
            .candidates(
                &LeftContext::boundary(TokenKind::Edge),
                pea,
                tea,
                EDGE,
                None,
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![
                Candidate::joining(&index, pea, half, None, baseline, 0, 0),
                Candidate::joining(&index, pea, half, None, x_height, 0, 1),
                Candidate::non_joining(&index, pea, half, None, 0),
            ],
            "the granted x-height sits past the declared row; the baseline unlock is shadowed"
        );
        let pointers: Vec<String> = {
            let mut texts: Vec<String> = unlocked
                .fired()
                .iter()
                .map(|pointer| pointer.text(&index))
                .collect();
            texts.sort();
            texts
        };
        assert_eq!(pointers, ["qsPea.yaml:stances.half.unlocks[0]"]);
    }

    #[test]
    fn a_left_condition_carrying_then_is_a_spec_defect_with_pythons_sentence() {
        let index = alphabet();
        let engine = Engine::new(&index, no_features());
        let text = fixtures::condition(&[("then", &fixtures::condition(&[]))]);
        let spec = fixtures::index_of(&fixtures::dump(
            &object(&[letter(
                "qsPea",
                &[stance("half", &surface("{}", "{}", &[]))],
                &fixtures::policy(&[(
                    "refuse",
                    &fixtures::seq(&[&fixtures::record(&[(
                        "when",
                        &fixtures::when(&[("left", text.as_str())]),
                    )])]),
                )]),
            )]),
            &fixtures::four_family_registry(),
        ));
        let cond = spec
            .rune(fixtures::sym(&spec, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse[0]
            .when
            .left
            .as_ref()
            .expect("the fixture spells a left condition");
        let error = engine
            .cond_matches_left(None, cond, &LeftContext::boundary(TokenKind::Edge), None)
            .expect_err("a left condition may not reach into the window");
        assert_eq!(
            error.message(),
            "left conditions cannot carry then: (only a right condition chains, up to the window depth)"
        );
    }

    #[test]
    fn a_right_condition_carrying_a_left_only_axis_is_a_spec_defect() {
        let spec = fixtures::index_of(&fixtures::dump(
            &object(&[letter(
                "qsPea",
                &[stance("half", &surface("{}", "{}", &[]))],
                &fixtures::policy(&[(
                    "refuse",
                    &fixtures::seq(&[&fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "right",
                            &fixtures::condition(&[("stance", &fixtures::names(&["half"]))]),
                        )]),
                    )])]),
                )]),
            )]),
            &fixtures::four_family_registry(),
        ));
        let engine = Engine::new(&spec, no_features());
        let cond = spec
            .rune(fixtures::sym(&spec, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse[0]
            .when
            .right
            .as_ref()
            .expect("the fixture spells a right condition");
        let error = engine
            .cond_matches_right(None, cond, &[EDGE, EDGE])
            .expect_err("stance is a left-only axis");
        assert_eq!(
            error.message(),
            "right conditions are raw: stance/joined_at are left-only axes, so only a left condition may name them"
        );
    }

    /// Four conditions placed on refuse records so a test can read them as parsed `Condition`s. `qsPea` has a horizontal entry and a rising exit, and `qsTea`'s only entry row is unselectable.
    ///
    /// No rune condition uses `stroke:`, or `is:` with a value other than `boundary`, so no sweep over the live alphabet reaches these branches. These tests are their only coverage.
    fn axis_spec() -> SpecIndex {
        let pea = letter(
            "qsPea",
            &[stance(
                "half",
                &surface(
                    &object(&[row("baseline", &[("stroke", "\"horizontal\"")])]),
                    &object(&[row("baseline", &[("stroke", "\"rising\"")])]),
                    &[],
                ),
            )],
            &fixtures::policy(&[(
                "refuse",
                &fixtures::seq(&[
                    &fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "left",
                            &fixtures::condition(&[("stroke", "\"rising\"")]),
                        )]),
                    )]),
                    &fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "right",
                            &fixtures::condition(&[("stroke", "\"horizontal\"")]),
                        )]),
                    )]),
                    &fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "left",
                            &fixtures::condition(&[("is_token", "\"zwnj\"")]),
                        )]),
                    )]),
                    &fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "right",
                            &fixtures::condition(&[("is_token", "\"boundary\"")]),
                        )]),
                    )]),
                ]),
            )]),
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "plain",
                &surface(
                    &object(&[row(
                        "baseline",
                        &[("stroke", "\"falling\""), ("selectable", "false")],
                    )]),
                    "{}",
                    &[],
                ),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea])
    }

    #[test]
    fn a_stroke_axis_reads_the_lefts_committed_exit_row_and_the_rights_selectable_entries() {
        let index = axis_spec();
        let engine = Engine::new(&index, no_features());
        let refusals = &index
            .rune(fixtures::sym(&index, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse;
        let baseline = fixtures::sym(&index, "baseline");
        let on_left = refusals[0].when.left.as_ref().expect("a left condition");
        let on_right = refusals[1].when.right.as_ref().expect("a right condition");

        assert_eq!(
            engine.cond_matches_left(
                None,
                on_left,
                &settled_left(&index, "qsPea", "half", Some("baseline")),
                Some(baseline)
            ),
            Ok(true)
        );
        assert_eq!(
            engine.cond_matches_left(
                None,
                on_left,
                &settled_left(&index, "qsTea", "plain", Some("baseline")),
                Some(baseline)
            ),
            Ok(false),
            "qsTea.plain declares no exit row, so it has no exit stroke to match"
        );
        assert_eq!(
            engine.cond_matches_left(
                None,
                on_left,
                &settled_left(&index, "qsPea", "half", None),
                None
            ),
            Ok(false),
            "an unjoined left committed no junction and so exits at no stroke"
        );

        assert_eq!(
            engine.cond_matches_right(None, on_right, &[letter_token(&index, "qsPea")]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, on_right, &[letter_token(&index, "qsTea")]),
            Ok(Some(false)),
            "an unselectable entry row offers no stroke"
        );
        assert_eq!(
            engine.cond_matches_right(None, on_right, &[EDGE]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, on_right, &[UNKNOWN]),
            Ok(None)
        );
    }

    #[test]
    fn an_is_axis_names_one_kind_or_expands_to_every_boundary() {
        let index = axis_spec();
        let engine = Engine::new(&index, no_features());
        let refusals = &index
            .rune(fixtures::sym(&index, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse;
        let named = refusals[2].when.left.as_ref().expect("a left condition");
        let boundary = refusals[3].when.right.as_ref().expect("a right condition");

        assert_eq!(
            engine.cond_matches_left(None, named, &LeftContext::boundary(TokenKind::Zwnj), None),
            Ok(true)
        );
        assert_eq!(
            engine.cond_matches_left(None, named, &LeftContext::boundary(TokenKind::Space), None),
            Ok(false)
        );
        assert_eq!(
            engine.cond_matches_left(
                None,
                named,
                &settled_left(&index, "qsPea", "half", None),
                None
            ),
            Ok(false)
        );

        for kind in [
            TokenKind::Edge,
            TokenKind::Space,
            TokenKind::Zwnj,
            TokenKind::NamerDot,
        ] {
            let token = RightToken::of_kind(kind).expect("a boundary token");
            assert_eq!(
                engine.cond_matches_right(None, boundary, &[token]),
                Ok(Some(true)),
                "is: boundary expands to every boundary kind"
            );
        }
        assert_eq!(
            engine.cond_matches_right(None, boundary, &[letter_token(&index, "qsPea")]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, boundary, &[UNKNOWN]),
            Ok(None),
            "a slot outside the window is neither a boundary nor a letter yet"
        );
    }

    #[test]
    fn a_right_chain_reads_one_raw_slot_per_hop_and_exhausts_to_unknown() {
        let spec = fixtures::index_of(&fixtures::dump(
            &object(&[letter(
                "qsPea",
                &[stance("half", &surface("{}", "{}", &[]))],
                &fixtures::policy(&[(
                    "refuse",
                    &fixtures::seq(&[&fixtures::record(&[(
                        "when",
                        &fixtures::when(&[(
                            "right",
                            &fixtures::condition(&[
                                ("is_token", "\"letter\""),
                                ("then", &fixtures::condition(&[("is_token", "\"letter\"")])),
                            ]),
                        )]),
                    )])]),
                )]),
            )]),
            &fixtures::four_family_registry(),
        ));
        let engine = Engine::new(&spec, no_features());
        let cond = spec
            .rune(fixtures::sym(&spec, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse[0]
            .when
            .right
            .as_ref()
            .expect("the fixture spells a right condition");
        let pea = letter_token(&spec, "qsPea");
        assert_eq!(
            engine.cond_matches_right(None, cond, &[pea, pea]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[pea, SPACE]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[pea]),
            Ok(None),
            "the hop past the supplied window exhausts to UNKNOWN and the verdict is unknown"
        );
        assert_eq!(engine.cond_matches_right(None, cond, &[UNKNOWN]), Ok(None));
    }

    #[test]
    fn a_when_answers_false_definitely_and_unknown_only_where_the_window_ends() {
        let spec = fixtures::index_of(&fixtures::dump(
            &object(&[letter(
                "qsPea",
                &[stance("half", &surface("{}", "{}", &[]))],
                &fixtures::policy(&[(
                    "refuse",
                    &fixtures::seq(&[
                        &fixtures::record(&[("when", &fixtures::when(&[("feature", "\"ss03\"")]))]),
                        &fixtures::record(&[(
                            "when",
                            &fixtures::when(&[("self_entry", "\"live\"")]),
                        )]),
                        &fixtures::record(&[("when", &fixtures::when(&[("word", "\"initial\"")]))]),
                    ]),
                )]),
            )]),
            &fixtures::four_family_registry(),
        ));
        let refusals = &spec
            .rune(fixtures::sym(&spec, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse;
        let edge = LeftContext::boundary(TokenKind::Edge);
        let baseline = fixtures::sym(&spec, "baseline");
        let pea = letter_token(&spec, "qsPea");

        let plain = Engine::new(&spec, no_features());
        let featured = Engine::new(&spec, [fixtures::sym(&spec, "ss03")]);
        let gate = |engine: &Engine<'_>, position: usize, entry: Option<Sym>, slots: Slots| {
            engine
                .when_matches(None, &refusals[position].when, &edge, entry, None, slots)
                .expect("the fixture raises nothing")
        };
        assert_eq!(gate(&plain, 0, None, Slots::pair(EDGE, EDGE)), Some(false));
        assert_eq!(
            gate(&featured, 0, None, Slots::pair(EDGE, EDGE)),
            Some(true)
        );
        assert_eq!(gate(&plain, 1, None, Slots::pair(EDGE, EDGE)), Some(false));
        assert_eq!(
            gate(&plain, 1, Some(baseline), Slots::pair(EDGE, EDGE)),
            Some(true)
        );
        assert_eq!(gate(&plain, 2, None, Slots::pair(pea, EDGE)), Some(true));
        assert_eq!(gate(&plain, 2, None, Slots::pair(EDGE, EDGE)), Some(false));
        assert_eq!(
            gate(&plain, 2, None, Slots::pair(UNKNOWN, EDGE)),
            None,
            "word position is undecidable while the slot past us is outside the window"
        );
    }

    /// Four refusals over a three-hop and a four-hop family chain. Refusals 0 and 2 put the chain on the condition itself, and refusals 1 and 3 put it inside an `except_` entry. `qsPea`'s surface is empty because no test here settles a window: each reads a condition off the policy and matches it against slots it builds by hand.
    fn deep_chain_spec() -> SpecIndex {
        let tea = fixtures::names(&["qsTea"]);
        let may = fixtures::names(&["qsMay"]);
        let it = fixtures::names(&["qsIt"]);
        let tea_or_it = fixtures::names(&["qsTea", "qsIt"]);
        let three_hop = fixtures::condition(&[
            ("family", tea.as_str()),
            (
                "then",
                &fixtures::condition(&[
                    ("family", may.as_str()),
                    ("then", &fixtures::condition(&[("family", it.as_str())])),
                ]),
            ),
        ]);
        let four_hop = fixtures::condition(&[
            ("family", tea.as_str()),
            (
                "then",
                &fixtures::condition(&[
                    ("family", may.as_str()),
                    (
                        "then",
                        &fixtures::condition(&[
                            ("family", it.as_str()),
                            ("then", &fixtures::condition(&[("family", tea.as_str())])),
                        ]),
                    ),
                ]),
            ),
        ]);
        let carved = |chain: &str| {
            fixtures::condition(&[
                ("family", tea_or_it.as_str()),
                ("except_", &fixtures::seq(&[chain])),
            ])
        };
        let refusals = fixtures::seq(&[
            &fixtures::record(&[("when", &fixtures::when(&[("right", three_hop.as_str())]))]),
            &fixtures::record(&[(
                "when",
                &fixtures::when(&[("right", carved(&three_hop).as_str())]),
            )]),
            &fixtures::record(&[("when", &fixtures::when(&[("right", four_hop.as_str())]))]),
            &fixtures::record(&[(
                "when",
                &fixtures::when(&[("right", carved(&four_hop).as_str())]),
            )]),
        ]);
        spec_of(&[letter(
            "qsPea",
            &[stance("half", &surface("{}", "{}", &[]))],
            &fixtures::policy(&[("refuse", refusals.as_str())]),
        )])
    }

    /// The `when:` of one [`deep_chain_spec`] refusal.
    fn chain_when(index: &SpecIndex, position: usize) -> &When {
        &index
            .rune(fixtures::sym(index, "qsPea"))
            .expect("qsPea is modeled")
            .policy
            .refuse[position]
            .when
    }

    /// The right condition of one [`deep_chain_spec`] refusal.
    fn chain_condition(index: &SpecIndex, position: usize) -> &Condition {
        chain_when(index, position)
            .right
            .as_ref()
            .expect("every deep-chain refusal spells a right condition")
    }

    #[test]
    fn a_three_hop_chain_reads_three_raw_slots_and_exhausts_to_unknown() {
        let index = deep_chain_spec();
        let engine = Engine::new(&index, no_features());
        let cond = chain_condition(&index, 0);
        let tea = letter_token(&index, "qsTea");
        let may = letter_token(&index, "qsMay");
        let it = letter_token(&index, "qsIt");
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, tea]),
            Ok(Some(false)),
            "the last hop is refuted inside the window, so the verdict is definite"
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, it, it]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[may, may, it]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, UNKNOWN]),
            Ok(None)
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may]),
            Ok(None),
            "a hop past the supplied slots reads the window's edge, not a mismatch"
        );
        assert_eq!(engine.cond_matches_right(None, cond, &[tea]), Ok(None));
    }

    #[test]
    fn an_except_entry_carrying_a_chain_walks_the_same_tail() {
        let index = deep_chain_spec();
        let engine = Engine::new(&index, no_features());
        let cond = chain_condition(&index, 1);
        let tea = letter_token(&index, "qsTea");
        let may = letter_token(&index, "qsMay");
        let it = letter_token(&index, "qsIt");
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it]),
            Ok(Some(false)),
            "the carve-out's own chain matches, so the condition it hangs off does not"
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, tea]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, tea, it]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[it, may, it]),
            Ok(Some(true)),
            "the carve-out tests its parent's slot too, and qsIt is not the family it names"
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[may, may, it]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, UNKNOWN]),
            Ok(None)
        );
        assert_eq!(engine.cond_matches_right(None, cond, &[tea]), Ok(None));
    }

    #[test]
    fn a_four_hop_chain_reads_four_raw_slots() {
        let index = deep_chain_spec();
        let engine = Engine::new(&index, no_features());
        let cond = chain_condition(&index, 2);
        let tea = letter_token(&index, "qsTea");
        let may = letter_token(&index, "qsMay");
        let it = letter_token(&index, "qsIt");
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, tea]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, may]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, tea, tea]),
            Ok(Some(false)),
            "a hop refuted mid-chain answers false without reading the slots behind it"
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, UNKNOWN]),
            Ok(None)
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it]),
            Ok(None)
        );
    }

    #[test]
    fn an_except_entry_carrying_a_four_hop_chain_walks_the_same_tail() {
        let index = deep_chain_spec();
        let engine = Engine::new(&index, no_features());
        let cond = chain_condition(&index, 3);
        let tea = letter_token(&index, "qsTea");
        let may = letter_token(&index, "qsMay");
        let it = letter_token(&index, "qsIt");
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, tea]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, may]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, tea, tea]),
            Ok(Some(true))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[may, may, it, tea]),
            Ok(Some(false))
        );
        assert_eq!(
            engine.cond_matches_right(None, cond, &[tea, may, it, UNKNOWN]),
            Ok(None)
        );
    }

    #[test]
    fn a_when_gate_carries_a_deep_chains_unknown_out_of_the_window() {
        let index = deep_chain_spec();
        let engine = Engine::new(&index, no_features());
        let edge = LeftContext::boundary(TokenKind::Edge);
        let tea = letter_token(&index, "qsTea");
        let may = letter_token(&index, "qsMay");
        let it = letter_token(&index, "qsIt");
        let gate = |position: usize, slots: Slots| {
            engine
                .when_matches(None, chain_when(&index, position), &edge, None, None, slots)
                .expect("the fixture raises nothing")
        };
        assert_eq!(gate(0, Slots::new(tea, may, it, UNKNOWN)), Some(true));
        assert_eq!(gate(0, Slots::new(tea, may, tea, UNKNOWN)), Some(false));
        assert_eq!(
            gate(0, Slots::pair(tea, may)),
            None,
            "the third hop reads the deep slot the two-slot window leaves at UNKNOWN"
        );
        assert_eq!(gate(2, Slots::new(tea, may, it, tea)), Some(true));
        assert_eq!(gate(2, Slots::new(tea, may, it, may)), Some(false));
        assert_eq!(
            gate(2, Slots::new(tea, may, it, UNKNOWN)),
            None,
            "the fourth hop runs past the window's end, and the gate carries that out"
        );
    }

    #[test]
    fn the_journal_dedups_on_first_firing_and_empties_when_the_outermost_capture_closes() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let file = fixtures::sym(&index, "qsPea");
        let one = Pointer {
            file,
            path: fixtures::sym(&index, "half"),
        };
        let two = Pointer {
            file,
            path: fixtures::sym(&index, "full"),
        };
        let three = Pointer {
            file,
            path: fixtures::sym(&index, "baseline"),
        };

        engine.record_pointer(one);
        assert!(
            engine
                .fired_log
                .as_ref()
                .expect("trace-memo journals")
                .is_empty(),
            "a firing outside every capture is remembered but not journaled"
        );
        assert!(engine.fired().contains(&one));

        engine.begin_capture();
        engine.record_pointer(one);
        engine.begin_capture();
        engine.record_pointer(two);
        engine.record_pointer(one);
        let inner = engine.end_capture();
        assert_eq!(engine.deltas.get(inner.delta), [two, one]);
        engine.record_pointer(three);
        let outer = engine.end_capture();
        assert_eq!(engine.deltas.get(outer.delta), [one, two, three]);
        assert!(
            engine
                .fired_log
                .as_ref()
                .expect("trace-memo journals")
                .is_empty()
        );
    }

    #[test]
    fn an_aborted_capture_records_nothing_but_leaves_its_firings_to_the_enclosing_one() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let file = fixtures::sym(&index, "qsPea");
        let one = Pointer {
            file,
            path: fixtures::sym(&index, "half"),
        };
        let two = Pointer {
            file,
            path: fixtures::sym(&index, "full"),
        };
        engine.begin_capture();
        engine.record_pointer(one);
        engine.begin_capture();
        engine.record_pointer(two);
        engine.abort_capture();
        let closed = engine.end_capture();
        assert_eq!(engine.deltas.get(closed.delta), [one, two]);
    }

    #[test]
    fn a_capture_expands_the_recorded_deltas_of_its_closed_captures_in_first_fired_order() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let file = fixtures::sym(&index, "qsPea");
        let one = Pointer {
            file,
            path: fixtures::sym(&index, "half"),
        };
        let two = Pointer {
            file,
            path: fixtures::sym(&index, "full"),
        };
        let three = Pointer {
            file,
            path: fixtures::sym(&index, "baseline"),
        };
        engine.begin_capture();
        engine.record_pointer(three);
        engine.begin_capture();
        engine.record_pointer(one);
        engine.record_pointer(two);
        let first = engine.end_capture();
        engine.begin_capture();
        engine.record_pointer(one);
        engine.record_pointer(two);
        let again = engine.end_capture();
        assert_eq!(first.delta, again.delta);
        engine.begin_capture();
        engine.record_pointer(two);
        engine.record_pointer(three);
        let last = engine.end_capture();
        assert_eq!(engine.deltas.get(last.delta), [two, three]);
        engine.record_pointer(one);
        let outer = engine.end_capture();
        assert_eq!(engine.deltas.get(outer.delta), [three, one, two]);
        assert!(
            engine
                .fired_log
                .as_ref()
                .expect("trace-memo journals")
                .is_empty()
        );
    }

    #[test]
    fn only_a_trace_memo_engine_memoizes_an_enumeration_and_a_hit_replays_its_delta() {
        let index = alphabet();
        let may = fixtures::sym(&index, "qsMay");
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsPea", "half", Some("baseline"));
        let unlock = Pointer {
            file: fixtures::sym(&index, "qsMay.yaml"),
            path: fixtures::sym(&index, "stances.alt.unlocks[0]"),
        };

        let mut plain = Engine::new(&index, [ss03]);
        plain
            .candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");
        assert!(
            plain.candidates_cache.entries.is_empty(),
            "outside trace-memo mode there is no journal, so an entry could carry no delta to replay"
        );

        let mut memoized = Engine::with_modes(
            &index,
            [ss03],
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let first = memoized
            .candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");
        assert_eq!(memoized.candidates_cache.entries.len(), 1);
        let entry = *memoized
            .candidates_cache
            .entries
            .get(&Engine::candidates_key(&index, &left, may, EDGE, EDGE))
            .expect("the window this test enumerated is memoized");
        assert_eq!(memoized.deltas.get(entry.delta), [unlock]);
        assert!(
            memoized.fired().contains(&unlock),
            "the first evaluation journaled the unlock into the set"
        );
        memoized.begin_capture();
        let again = memoized
            .candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");
        assert_eq!(again, first);
        let closed = memoized.end_capture();
        assert_eq!(
            memoized.deltas.get(closed.delta),
            [unlock],
            "the hit replayed the delta its first evaluation journaled into the open capture"
        );
    }

    /// One stance in which every capability check fires: a scoped entry row, a pairing unlock, an exit unlock, and a scoped exit row. Each carries provenance so a test can read the order of the journal.
    fn firing_spec() -> SpecIndex {
        let toward_tea = fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]);
        let entry = row(
            "baseline",
            &[
                ("scope", &fixtures::seq(&[toward_tea.as_str()])),
                (
                    "provenance",
                    &fixtures::names(&["qsPea.yaml", "stances.half.entries.baseline"]),
                ),
            ],
        );
        let exit = row(
            "baseline",
            &[
                ("scope", &fixtures::seq(&[toward_tea.as_str()])),
                (
                    "provenance",
                    &fixtures::names(&["qsPea.yaml", "stances.half.exits.baseline"]),
                ),
            ],
        );
        let pea = letter(
            "qsPea",
            &[stance(
                "half",
                &surface(
                    &object(&[entry]),
                    &object(&[exit]),
                    &[
                        (
                            "pairings",
                            r#"{"never":[],"only":[{"entry":"baseline","exit":"baseline"}]}"#,
                        ),
                        (
                            "unlocks",
                            &fixtures::seq(&[
                                r#"{"feature":"ss03","entry":null,"exit":null,"pairing":{"entry":"baseline","exit":"x-height"},"when":null,"why":null,"provenance":["qsPea.yaml","stances.half.unlocks[0]"]}"#,
                                r#"{"feature":"ss03","entry":null,"exit":"x-height","pairing":null,"when":null,"why":null,"provenance":["qsPea.yaml","stances.half.unlocks[1]"]}"#,
                            ]),
                        ),
                    ],
                ),
            )],
            &plain_policy(),
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "plain",
                &surface(
                    &object(&[row("baseline", &[]), row("x-height", &[])]),
                    "{}",
                    &[],
                ),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea])
    }

    #[test]
    fn the_journaled_delta_keeps_the_order_the_enumeration_fired_in() {
        let index = firing_spec();
        let mut engine = Engine::with_modes(
            &index,
            [fixtures::sym(&index, "ss03")],
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let half = fixtures::sym(&index, "half");
        let baseline = fixtures::sym(&index, "baseline");
        let x_height = fixtures::sym(&index, "x-height");
        let mut eliminations = Vec::new();
        let out = engine
            .candidates(
                &settled_left(&index, "qsTea", "plain", Some("baseline")),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                Some(&mut eliminations),
            )
            .expect("the fixture raises nothing");
        assert_eq!(
            out,
            vec![
                Candidate::joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    half,
                    Some(baseline),
                    baseline,
                    0,
                    0
                ),
                Candidate::joining(
                    &index,
                    fixtures::sym(&index, "qsPea"),
                    half,
                    Some(baseline),
                    x_height,
                    0,
                    1
                ),
            ]
        );
        assert_eq!(
            descriptions(&eliminations),
            ["qsPea.half: pairing (baseline, none) not allowed"]
        );
        let entry = *engine
            .candidates_cache
            .entries
            .get(&Engine::candidates_key(
                &index,
                &settled_left(&index, "qsTea", "plain", Some("baseline")),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
            ))
            .expect("the window this test enumerated is memoized");
        let delta: Vec<String> = engine
            .deltas
            .get(entry.delta)
            .iter()
            .map(|pointer| pointer.text(&index))
            .collect();
        assert_eq!(
            delta,
            [
                "qsPea.yaml:stances.half.entries.baseline",
                "qsPea.yaml:stances.half.unlocks[0]",
                "qsPea.yaml:stances.half.exits.baseline",
                "qsPea.yaml:stances.half.unlocks[1]",
            ],
            "the entry's from-scope, the pairing unlock, the exit's toward-scope, and the exit unlock, in the order the enumeration consults them"
        );
    }

    #[test]
    fn a_warm_engine_fires_exactly_what_a_cold_one_fires() {
        let index = alphabet();
        let ss03 = fixtures::sym(&index, "ss03");
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let pea = fixtures::sym(&index, "qsPea");
        let may = fixtures::sym(&index, "qsMay");
        let tea = letter_token(&index, "qsTea");
        let left = settled_left(&index, "qsPea", "half", Some("baseline"));

        let mut cold = Engine::with_modes(&index, [ss03], modes);
        cold.candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");

        let mut warm = Engine::with_modes(&index, [ss03], modes);
        warm.candidates(
            &LeftContext::boundary(TokenKind::Edge),
            pea,
            tea,
            EDGE,
            None,
        )
        .expect("the fixture raises nothing");
        warm.fired.clear();
        warm.candidates(&left, may, EDGE, EDGE, None)
            .expect("the fixture raises nothing");
        assert_eq!(warm.fired(), cold.fired());
    }

    #[test]
    fn a_trace_delta_is_absent_until_a_window_has_been_traced() {
        let index = alphabet();
        let engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        assert!(engine.trace_memo());
        assert_eq!(
            engine.trace_delta(
                &LeftContext::boundary(TokenKind::Edge),
                letter_token(&index, "qsPea"),
                Slots::pair(EDGE, EDGE)
            ),
            None
        );
        assert_eq!(
            engine.trace_delta(
                &LeftContext::boundary(TokenKind::Edge),
                SPACE,
                Slots::pair(EDGE, EDGE)
            ),
            None,
            "a non-letter input never reaches the memo, so it has no delta rather than a bad key"
        );
        assert!(!Engine::new(&index, no_features()).trace_memo());
    }

    /// A trace memo entry is two two-byte indexes, two four-byte indexes, and one byte packing the prospect, the joint flag, and the stage: sixteen bytes with no heap allocation. Its key is twenty bytes. [`TraceEntry`] and [`TraceKey`] say why the sizes matter.
    #[test]
    fn a_memoized_window_is_sixteen_bytes_under_a_twenty_byte_key() {
        assert_eq!(std::mem::size_of::<TraceEntry>(), 16);
        assert_eq!(std::mem::size_of::<TraceKey>(), 20);
    }

    /// The packed byte reads back every combination of prospect, joint flag, and stage.
    #[test]
    fn a_packed_entry_reads_back_every_prospect_joint_flag_and_stage() {
        for prospect in [0i64, 1] {
            for joint_tiebreak in [false, true] {
                for stage in DecidedStage::ALL {
                    let entry = TraceEntry::new(
                        SettledId::at(3),
                        NotesId::at(5),
                        DeltaId::at(7),
                        ReadsId::at(11),
                        prospect,
                        joint_tiebreak,
                        stage,
                    );
                    assert_eq!(
                        (
                            entry.settled.index(),
                            entry.notes.index(),
                            i64::from(entry.prospect()),
                            entry.joint_tiebreak(),
                            entry.decided_stage()
                        ),
                        (3, 5, prospect, joint_tiebreak, stage)
                    );
                }
            }
        }
    }

    /// `TraceEntry::new` panics on a prospect other than zero or one instead of truncating it into the bit.
    #[test]
    #[should_panic(expected = "a prospect is a junction count, zero or one")]
    fn a_prospect_past_one_raises_at_the_entry() {
        let _ = TraceEntry::new(
            SettledId::at(0),
            NotesId::at(0),
            DeltaId::at(0),
            ReadsId::at(0),
            2,
            false,
            DecidedStage::Order,
        );
    }

    /// A candidate memo entry is four ids in sixteen bytes with no heap allocation, under a fourteen-byte key. A closure memo value is its result and two ids in twelve bytes.
    #[test]
    fn a_memoized_enumeration_is_sixteen_bytes_under_a_fourteen_byte_key() {
        assert_eq!(std::mem::size_of::<CandidatesEntry>(), 16);
        assert_eq!(std::mem::size_of::<CandidatesKey>(), 14);
        assert_eq!(std::mem::size_of::<(bool, DeltaId, ReadsId)>(), 12);
    }

    /// Two trace keys with the same ordinals that differ only in one slot's kind, or only in the left's kind, compare unequal and hash differently.
    #[test]
    fn two_keys_differing_in_one_packed_kind_stay_distinct_and_hash_apart() {
        use std::hash::BuildHasher as _;
        let index = fixtures::mini();
        let pea = fixtures::sym(&index, "qsPea");
        let tea = fixtures::sym(&index, "qsTea");
        let hasher = std::hash::BuildHasherDefault::<crate::hash::FastHasher>::default();
        let base = TraceKey::for_test(&index, pea, [Some(tea), None, None, None]);
        let mut third_space = base;
        third_space.kinds = PackedKinds::of(&[
            TokenKind::Edge,
            TokenKind::Letter,
            TokenKind::Edge,
            TokenKind::Space,
            TokenKind::Edge,
        ]);
        let mut left_space = base;
        left_space.kinds = PackedKinds::of(&[
            TokenKind::Space,
            TokenKind::Letter,
            TokenKind::Edge,
            TokenKind::Edge,
            TokenKind::Edge,
        ]);
        assert_eq!(base.left_kind(), TokenKind::Edge);
        assert_eq!(base.slot_kind(0), TokenKind::Letter);
        assert_eq!(third_space.slot_kind(2), TokenKind::Space);
        assert_eq!(left_space.left_kind(), TokenKind::Space);
        assert_ne!(base, third_space);
        assert_ne!(base, left_space);
        assert_ne!(third_space, left_space);
        assert_ne!(hasher.hash_one(base), hasher.hash_one(third_space));
        assert_ne!(hasher.hash_one(base), hasher.hash_one(left_space));
        assert_eq!(base.runes_named().count(), 2);
    }

    /// The trace, candidate and prospect keys hash their fields packed into words. Over every combination of two or three values per field, where each ordinal and the extension take one value with all sixteen bits set, distinct keys hash apart, so no field is left out of its key's hash and no two fields' bits overlap.
    #[test]
    fn distinct_memo_keys_hash_apart_over_every_combination_of_field_values() {
        use std::hash::BuildHasher as _;
        let hasher = std::hash::BuildHasherDefault::<crate::hash::FastHasher>::default();
        let optional = [None, Ordinal::new(1), Ordinal::new(u16::MAX)];
        let bare = |choice: usize| optional[choice + 1].expect("a test ordinal is nonzero");
        let kinds = [
            PackedKinds::of(&[TokenKind::Edge, TokenKind::Letter]),
            PackedKinds::of(&[TokenKind::Space, TokenKind::Letter]),
        ];
        let combinations = |widths: &[usize]| -> Vec<Vec<usize>> {
            widths.iter().fold(vec![Vec::new()], |partial, &width| {
                partial
                    .into_iter()
                    .flat_map(|prefix| {
                        (0..width).map(move |choice| {
                            let mut next = prefix.clone();
                            next.push(choice);
                            next
                        })
                    })
                    .collect()
            })
        };
        let assert_apart = |hashes: Vec<u64>| {
            let unique: HashSet<u64> = hashes.iter().copied().collect();
            assert_eq!(unique.len(), hashes.len());
        };
        assert_apart(
            combinations(&[3, 3, 3, 3, 2, 3, 3, 3, 3, 2])
                .iter()
                .map(|c| {
                    hasher.hash_one(TraceKey {
                        left_rune: optional[c[0]],
                        left_stance: optional[c[1]],
                        left_junction: optional[c[2]],
                        left_extension: c[3] as i16 - 1,
                        token: bare(c[4]),
                        runes: [
                            optional[c[5]],
                            optional[c[6]],
                            optional[c[7]],
                            optional[c[8]],
                        ],
                        kinds: kinds[c[9]],
                    })
                })
                .collect(),
        );
        assert_apart(
            combinations(&[3, 3, 3, 2, 3, 3, 2])
                .iter()
                .map(|c| {
                    hasher.hash_one(CandidatesKey {
                        left_rune: optional[c[0]],
                        left_stance: optional[c[1]],
                        left_junction: optional[c[2]],
                        rune: bare(c[3]),
                        runes: [optional[c[4]], optional[c[5]]],
                        kinds: kinds[c[6]],
                    })
                })
                .collect(),
        );
        assert_apart(
            combinations(&[2, 2, 3, 3, 2, 2])
                .iter()
                .map(|c| {
                    hasher.hash_one(ProspectKey::Candidacy {
                        rune: bare(c[0]),
                        stance: bare(c[1]),
                        entry: optional[c[2]],
                        junction: optional[c[3]],
                        right1: bare(c[4]),
                        right2: bare(c[5]),
                    })
                })
                .collect(),
        );
        assert_apart(
            combinations(&[2, 2, 3, 3, 2, 3, 3, 3, 2])
                .iter()
                .map(|c| {
                    hasher.hash_one(ProspectKey::Simulated {
                        rune: bare(c[0]),
                        stance: bare(c[1]),
                        entry: optional[c[2]],
                        junction: optional[c[3]],
                        right1: bare(c[4]),
                        runes: [optional[c[5]], optional[c[6]], optional[c[7]]],
                        kinds: kinds[c[8]],
                    })
                })
                .collect(),
        );
    }

    /// A traced window's entry records the runes its evaluation read: at least the input's and the follower's, and none the window does not name. A hit replays those reads into an open capture, as it replays its delta.
    #[test]
    fn a_trace_journals_the_runes_it_read_and_a_hit_replays_them() {
        let index = firing_spec();
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let ss03 = fixtures::sym(&index, "ss03");
        let pea = fixtures::sym(&index, "qsPea");
        let tea = fixtures::sym(&index, "qsTea");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        let mut engine = Engine::with_modes(&index, [ss03], modes);
        engine
            .transition_trace(&left, token, slots)
            .expect("the fixture settles");
        let reads = engine
            .trace_reads(&left, token, slots)
            .expect("the window was traced")
            .to_vec();
        assert!(reads.contains(&Read::Rune(pea)), "{reads:?}");
        assert!(reads.contains(&Read::Rune(tea)), "{reads:?}");
        for read in &reads {
            if let Read::Rune(rune) = read {
                assert!([pea, tea].contains(rune), "{reads:?}");
            }
        }
        engine.begin_capture();
        engine
            .transition_trace(&left, token, slots)
            .expect("the fixture settles");
        let replayed = engine.end_capture().reads;
        assert_eq!(engine.reads.get(replayed), reads.as_slice());
    }

    /// An engine that journals no reads settles a window, misses and hits alike, to the trace a journaling engine settles it to, and its captures close the same delta ids over the same pointers, since a read set never enters a delta. Its captures leave the index's read journal off, so while one is open neither the journal nor the fired log holds a read, and every entry and every closed capture holds the empty read set, the only set its pool holds.
    #[test]
    fn an_engine_that_journals_no_reads_closes_the_same_deltas_and_the_empty_read_set() {
        let index = firing_spec();
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        let run = |engine: &mut Engine<'_>| {
            engine.begin_capture();
            let missed = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            let open_reads = crate::index::journal_view(|journal| journal.len())
                + engine.fired_log.as_ref().map_or(0, |log| {
                    log.iter()
                        .filter(|item| matches!(item, Logged::Reads(_)))
                        .count()
                });
            let first = engine.end_capture();
            engine.begin_capture();
            let hit = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            let again = engine.end_capture();
            assert_eq!(missed, hit, "a hit returns the trace its miss settled");
            let stored = engine
                .trace_reads(&left, token, slots)
                .expect("the window was traced")
                .to_vec();
            (missed, open_reads, first, again, stored)
        };
        let mut journaling = Engine::with_modes(&index, [ss03], modes);
        let mut silent = Engine::with_modes(&index, [ss03], modes);
        silent.set_read_journal(false);
        let (trace, open, first, again, stored) = run(&mut journaling);
        let (silent_trace, silent_open, silent_first, silent_again, silent_stored) =
            run(&mut silent);
        assert!(
            open > 0 && !stored.is_empty() && !journaling.reads.names_nothing(first.reads),
            "the journaling engine records reads"
        );
        assert_eq!(silent_trace, trace);
        assert_eq!(
            (silent_first.delta, silent_again.delta),
            (first.delta, again.delta)
        );
        assert_eq!(
            silent.deltas.get(silent_first.delta),
            journaling.deltas.get(first.delta)
        );
        assert_eq!(silent_open, 0, "no capture switches the journal on");
        assert!(silent_stored.is_empty());
        assert!(silent.reads.names_nothing(silent_first.reads));
        assert!(silent.reads.names_nothing(silent_again.reads));
        assert_eq!(silent.reads.len(), 1, "the empty set alone");
    }

    /// A snapshot's reader refuses an entry by what its evaluation read, so an engine that journals no reads, whose every entry would carry the empty set, refuses to detach its memo as a snapshot.
    #[test]
    #[should_panic(expected = "a snapshot's reader refuses entries by what they read")]
    fn an_engine_that_journals_no_reads_detaches_no_snapshot() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        engine.set_read_journal(false);
        let _ = engine.take_memo(SnapshotPacking::default());
    }

    /// A published verdict reads what each of its probe's asks read, so an engine that journals no reads refuses to publish verdicts.
    #[test]
    #[should_panic(expected = "a published verdict reads what its asks read")]
    fn an_engine_that_journals_no_reads_publishes_no_verdicts() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        engine.set_read_journal(false);
        engine.publish_verdicts(Vec::new());
    }

    /// An engine that journals no deltas settles a window, misses and hits alike, to the trace a journaling engine settles it to, and fires the same pointers into its fired set, because every firing inserts its pointer as it happens and an own entry's delta reaches only enclosing captures. Its fired log holds no firing and no delta while a capture is open, and every closed capture and every entry holds the empty delta, the only one its pool holds.
    #[test]
    fn an_engine_that_journals_no_deltas_fires_the_same_set_and_closes_the_empty_delta() {
        let index = firing_spec();
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        let run = |engine: &mut Engine<'_>| {
            engine.begin_capture();
            let missed = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            let open_log = engine.fired_log.as_ref().map_or(0, |log| {
                log.iter()
                    .filter(|item| matches!(item, Logged::Fired(_) | Logged::Delta(_)))
                    .count()
            });
            let first = engine.end_capture();
            engine.begin_capture();
            let hit = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            let again = engine.end_capture();
            assert_eq!(missed, hit, "a hit returns the trace its miss settled");
            let stored = engine
                .trace_delta(&left, token, slots)
                .expect("the window was traced")
                .to_vec();
            (missed, open_log, first, again, stored)
        };
        let mut journaling = Engine::with_modes(&index, [ss03], modes);
        let mut silent = Engine::with_modes(&index, [ss03], modes);
        silent.set_delta_journal(false);
        let (trace, open, first, again, stored) = run(&mut journaling);
        let (silent_trace, silent_open, silent_first, silent_again, silent_stored) =
            run(&mut silent);
        assert!(
            open > 0 && !stored.is_empty() && !journaling.deltas.names_nothing(first.delta),
            "the journaling engine records what the window fired"
        );
        assert!(journaling.deltas.get(again.delta) == journaling.deltas.get(first.delta));
        assert_eq!(silent_trace, trace);
        assert_eq!(silent.fired(), journaling.fired());
        assert_eq!(silent_open, 0, "no firing or delta enters the fired log");
        assert!(silent_stored.is_empty());
        assert!(silent.deltas.names_nothing(silent_first.delta));
        assert!(silent.deltas.names_nothing(silent_again.delta));
        assert_eq!(silent.deltas.len(), 1, "the empty delta alone");
    }

    /// A snapshot's reader replays each entry's fired delta into its own fired set, so an engine that journals no deltas, whose every entry would carry the empty delta, refuses to detach its memo as a snapshot.
    #[test]
    #[should_panic(expected = "a snapshot's reader replays each entry's fired delta")]
    fn an_engine_that_journals_no_deltas_detaches_no_snapshot() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        engine.set_delta_journal(false);
        let _ = engine.take_memo(SnapshotPacking::default());
    }

    /// A published verdict carries what the asks outside each group fired, so an engine that journals no deltas refuses to publish verdicts.
    #[test]
    #[should_panic(expected = "a published verdict carries what its asks fired")]
    fn an_engine_that_journals_no_deltas_publishes_no_verdicts() {
        let index = alphabet();
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        engine.set_delta_journal(false);
        engine.publish_verdicts(Vec::new());
    }

    #[test]
    fn shared_memo_hit_stats_track_trace_and_settled_reads_by_id() {
        let index = firing_spec();
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let windows = [
            Slots::pair(letter_token(&index, "qsTea"), EDGE),
            Slots::pair(letter_token(&index, "qsTea"), UNKNOWN),
        ];
        let shared: Vec<_> = windows
            .iter()
            .map(|&slots| {
                let mut source = Engine::with_modes(&index, [ss03], modes);
                source
                    .transition_trace(&left, token, slots)
                    .expect("the source window settles");
                let key = Engine::trace_key(&left, token.letter_ordinal(), slots);
                let mut memo = source
                    .take_memo(SnapshotPacking::default())
                    .expect("the records pack")
                    .expect("the source journals");
                let entry = memo.entries.lookup(&key).expect("the source window");
                memo.entries =
                    SnapshotEntries::pack(vec![(key, entry)], SnapshotPacking::default())
                        .expect("one record packs");
                assert_eq!(memo.len(), 1);
                SharedMemo {
                    memo: std::sync::Arc::new(memo),
                    excluded: crate::memo::Exclusion::none(),
                }
            })
            .collect();
        let mut engine = Engine::with_modes(&index, [ss03], modes);
        engine.attach_shared_memos(shared.clone(), 2);
        assert_eq!(engine.shared_memo_hits_by_id(), &[0, 0]);
        for slots in windows {
            engine
                .transition_trace(&left, token, slots)
                .expect("the shared memo answers the trace");
        }
        assert_eq!(engine.shared_memo_hits_by_id(), &[1, 1]);
        for slots in windows {
            assert!(matches!(
                engine.settled_from_memo(&left, token, slots, |_| ()),
                MemoRead::Hit(())
            ));
        }
        assert_eq!(engine.shared_memo_hits_by_id(), &[2, 2]);
        assert_eq!(engine.shared_memo_hits(), 4);
        assert_eq!(
            engine.shared_memo_hits(),
            engine.shared_memo_hits_by_id().iter().sum::<u64>()
        );
        engine
            .take_memo(SnapshotPacking::default())
            .expect("the records pack")
            .expect("the reader journals");
        engine.release_memos();
        assert_eq!(engine.shared_memo_hits_by_id(), &[2, 2]);
        engine
            .transition_trace(&left, token, windows[1])
            .expect("retained shared memos still answer after releasing own memos");
        assert_eq!(engine.shared_memo_hits_by_id(), &[2, 3]);
        engine.attach_shared_memos(shared, 2);
        assert_eq!(engine.shared_memo_hits_by_id(), &[0, 0]);
        assert_eq!(engine.shared_memo_hits(), 0);
        engine.attach_shared_memos(Vec::new(), 2);
        assert!(engine.shared_memo_hits_by_id().is_empty());
        assert_eq!(engine.shared_memo_hits(), 0);
    }

    /// Two windows that enumerate the same lists share one id in each pool, and an entry's lists read back from the pools as its miss returned them, descriptions included. `elimination_text_bytes` counts each description the pool holds once, not once per entry that names it.
    #[test]
    fn windows_with_the_same_lists_share_one_id_in_each_pool() {
        let index = firing_spec();
        let mut engine = Engine::with_modes(
            &index,
            [fixtures::sym(&index, "ss03")],
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let pea = fixtures::sym(&index, "qsPea");
        let tea = letter_token(&index, "qsTea");
        let mut narrow = Vec::new();
        let first = engine
            .candidates(&left, pea, tea, EDGE, Some(&mut narrow))
            .expect("the fixture raises nothing");
        let mut wide = Vec::new();
        let second = engine
            .candidates(&left, pea, tea, UNKNOWN, Some(&mut wide))
            .expect("the fixture raises nothing");
        assert_eq!(first, second);
        assert_eq!(narrow, wide);
        assert!(!narrow.is_empty());
        let memo = &engine.candidates_cache;
        let entry = |right2| {
            *memo
                .entries
                .get(&Engine::candidates_key(&index, &left, pea, tea, right2))
                .expect("the window this test enumerated is memoized")
        };
        let (narrow_entry, wide_entry) = (entry(EDGE), entry(UNKNOWN));
        assert_eq!(narrow_entry.candidates, wide_entry.candidates);
        assert_eq!(narrow_entry.eliminations, wide_entry.eliminations);
        assert_eq!(memo.candidates.get(wide_entry.candidates), first);
        assert_eq!(memo.eliminations.get(wide_entry.eliminations), narrow);
        let per_entry: usize = memo
            .entries
            .values()
            .flat_map(|entry| memo.eliminations.get(entry.eliminations))
            .map(|elimination| elimination.description.len())
            .sum();
        assert!(engine.elimination_text_bytes() < per_entry);
    }

    /// An engine without trace-memo mode journals nothing, so every closure memo value holds the id of the empty delta and the delta pool holds only that one delta.
    #[test]
    fn a_journal_less_engine_interns_only_the_empty_delta() {
        let index = firing_spec();
        let mut engine = Engine::new(&index, [fixtures::sym(&index, "ss03")]);
        engine
            .candidates(
                &settled_left(&index, "qsTea", "plain", Some("baseline")),
                fixtures::sym(&index, "qsPea"),
                letter_token(&index, "qsTea"),
                EDGE,
                None,
            )
            .expect("the fixture raises nothing");
        assert!(!engine.closure_cache.is_empty());
        assert_eq!(engine.deltas.len(), 1);
        for &(_, delta, _) in engine.closure_cache.values() {
            assert!(engine.deltas.get(delta).is_empty());
        }
        engine.release_memos();
        assert_eq!(engine.deltas.len(), 0);
    }

    /// The trace memo keeps rankings in a separate map. An engine built without `explain_ranking` records none, and with it a hit returns the ranking its miss recorded.
    #[test]
    fn a_hit_reads_its_ranking_back_only_where_its_miss_recorded_one() {
        let index = firing_spec();
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        for explain_ranking in [false, true] {
            let mut engine = Engine::with_modes(
                &index,
                [ss03],
                EngineModes {
                    trace_memo: true,
                    explain_ranking,
                    ..EngineModes::default()
                },
            );
            let miss = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            let hit = engine
                .transition_trace(&left, token, slots)
                .expect("the fixture settles");
            assert_eq!(miss.ranking.is_some(), explain_ranking);
            assert_eq!(hit, miss);
            let memo = engine.trace_cache.as_ref().expect("trace-memo memoizes");
            assert!(!memo.entries.is_empty());
            assert_eq!(
                memo.rankings.len(),
                if explain_ranking {
                    memo.entries.len()
                } else {
                    0
                }
            );
        }
    }

    /// A trace gives back as many spare candidate lists as it takes, so an engine that never memoizes holds the same spares however many windows it settles.
    #[test]
    fn a_trace_leaves_the_spare_candidate_lists_as_many_as_it_found() {
        let index = firing_spec();
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        for explain_ranking in [false, true] {
            let mut engine = Engine::with_modes(
                &index,
                [ss03],
                EngineModes {
                    trace_memo: false,
                    explain_ranking,
                    ..EngineModes::default()
                },
            );
            let trace = |engine: &mut Engine| {
                engine
                    .transition_trace(&left, token, slots)
                    .expect("the fixture settles");
                engine.cell_buffers.len()
            };
            trace(&mut engine);
            let spares = trace(&mut engine);
            for _ in 0..8 {
                assert_eq!(trace(&mut engine), spares);
            }
        }
    }

    /// Recording the ranking does not change settlement. Two trace-memo engines, one recording rankings and one not, settle the same windows to the same trace once the ranking is removed, on the miss and on the hit. The windows cover boundary and settled lefts, two and four slots, and letters and boundaries on the right. The string replay and the table fixpoint build their engines without the ranking because of this.
    #[test]
    fn the_ranking_moves_no_settled_window() {
        let index = firing_spec();
        let ss03 = fixtures::sym(&index, "ss03");
        let pea = letter_token(&index, "qsPea");
        let tea = letter_token(&index, "qsTea");
        let windows = [
            (
                settled_left(&index, "qsTea", "plain", Some("baseline")),
                pea,
                Slots::pair(tea, EDGE),
            ),
            (
                settled_left(&index, "qsTea", "plain", Some("baseline")),
                pea,
                Slots::new(tea, pea, tea, EDGE),
            ),
            (
                settled_left(&index, "qsTea", "plain", Some("baseline")),
                pea,
                Slots::pair(tea, SPACE),
            ),
            (
                settled_left(&index, "qsPea", "half", Some("baseline")),
                tea,
                Slots::pair(pea, EDGE),
            ),
            (
                settled_left(&index, "qsPea", "half", Some("x-height")),
                tea,
                Slots::new(SPACE, UNKNOWN, UNKNOWN, UNKNOWN),
            ),
            (
                settled_left(&index, "qsPea", "half", Some("baseline")),
                tea,
                Slots::pair(EDGE, UNKNOWN),
            ),
            (
                LeftContext::boundary(TokenKind::Edge),
                tea,
                Slots::pair(pea, tea),
            ),
            (
                LeftContext::boundary(TokenKind::Space),
                tea,
                Slots::new(pea, tea, pea, EDGE),
            ),
            (
                LeftContext::boundary(TokenKind::Zwnj),
                tea,
                Slots::pair(EDGE, UNKNOWN),
            ),
        ];
        let engine = |explain_ranking| {
            Engine::with_modes(
                &index,
                [ss03],
                EngineModes {
                    trace_memo: true,
                    explain_ranking,
                    ..EngineModes::default()
                },
            )
        };
        let mut without = engine(false);
        let mut with = engine(true);
        for pass in ["miss", "hit"] {
            for (at, (left, token, slots)) in windows.iter().enumerate() {
                let settle = |engine: &mut Engine<'_>| {
                    engine
                        .transition_trace(left, *token, *slots)
                        .unwrap_or_else(|error| panic!("window {at} settles: {error:?}"))
                };
                let bare = settle(&mut without);
                let mut explained = settle(&mut with);
                assert!(bare.ranking.is_none(), "window {at} on the {pass}");
                assert!(
                    explained.ranking.take().is_some(),
                    "window {at} on the {pass}"
                );
                assert_eq!(bare, explained, "window {at} on the {pass}");
            }
        }
    }

    /// The windows the memo ceiling tests settle over the mini spec under `ss03`, in order: every input letter after the edge, a space and each left the edge's windows settle to, before every pair of letters and boundaries, with a letter, a boundary or an unknown third, and the edge fourth.
    fn ceiling_windows(index: &SpecIndex, ss03: Sym) -> Vec<(LeftContext, RightToken, Slots)> {
        let letters: Vec<RightToken> = index
            .runes()
            .iter()
            .filter_map(|(name, _)| index.letter(*name))
            .collect();
        let rights: Vec<RightToken> = letters.iter().copied().chain([EDGE, SPACE]).collect();
        let mut lefts = vec![
            LeftContext::boundary(TokenKind::Edge),
            LeftContext::boundary(TokenKind::Space),
        ];
        let mut scout = Engine::new(index, [ss03]);
        for &token in &letters {
            for &right1 in &rights {
                let edge = LeftContext::boundary(TokenKind::Edge);
                if let Ok(trace) = scout.transition_trace(&edge, token, Slots::pair(right1, EDGE)) {
                    let left = LeftContext::letter(index, trace.settled);
                    if !lefts.contains(&left) {
                        lefts.push(left);
                    }
                }
            }
        }
        assert!(lefts.len() > 2, "the edge's windows settle to letter lefts");
        let mut windows = Vec::new();
        for left in &lefts {
            for &token in &letters {
                for &right1 in &rights {
                    for &right2 in &rights {
                        for right3 in rights.iter().copied().chain([UNKNOWN]) {
                            windows.push((
                                left.clone(),
                                token,
                                Slots::new(right1, right2, right3, EDGE),
                            ));
                        }
                    }
                }
            }
        }
        windows
    }

    /// A memo ceiling clears the prospect and candidate memos without moving a window. In each prospect mode, two trace-memo engines over the mini spec, one holding both memos to eight buckets and one holding neither, settle the same windows ([`ceiling_windows`]) in the same order to the same result, fired delta and read set, and end with the same fired set, while neither of the capped engine's two tables passes the seven entries eight buckets hold. The capped engine clears its candidate memo in both modes. Its prospect memo is cleared in the candidacy mode, which memoizes every ask. The simulated mode holds only the asks whose replayed settlement raised, and whether any of these windows raises is a fact about the fixture rather than the ceiling, so that mode's prospect clears go unchecked.
    #[test]
    fn a_memo_ceiling_clears_the_prospect_and_candidate_memos_and_moves_no_window() {
        let index = fixtures::mini();
        let ss03 = fixtures::sym(&index, "ss03");
        let windows = ceiling_windows(&index, ss03);
        for simulated_prospect in [true, false] {
            let engine = |memo_ceilings| {
                Engine::with_modes(
                    &index,
                    [ss03],
                    EngineModes {
                        simulated_prospect,
                        trace_memo: true,
                        explain_ranking: false,
                        memo_ceilings,
                        ..EngineModes::default()
                    },
                )
            };
            let mut capped = engine(Some(
                MemoCeilings::new(8, 8).expect("eight buckets is a ceiling"),
            ));
            let mut unbounded = engine(None);
            for (left, token, slots) in &windows {
                let (token, slots) = (*token, *slots);
                let window = format!("{simulated_prospect} {left:?} {token:?} {slots:?}");
                let ours = capped.transition_trace(left, token, slots);
                assert_eq!(
                    ours,
                    unbounded.transition_trace(left, token, slots),
                    "{window}"
                );
                if ours.is_ok() {
                    assert_eq!(
                        capped.trace_delta(left, token, slots),
                        unbounded.trace_delta(left, token, slots),
                        "{window}"
                    );
                    assert_eq!(
                        capped.trace_reads(left, token, slots),
                        unbounded.trace_reads(left, token, slots),
                        "{window}"
                    );
                }
            }
            assert_eq!(capped.fired(), unbounded.fired(), "{simulated_prospect}");
            assert!(capped.candidates_memo_clears() > 0, "{simulated_prospect}");
            if !simulated_prospect {
                assert!(capped.prospect_memo_clears() > 0);
            }
            assert_eq!(unbounded.prospect_memo_clears(), 0);
            assert_eq!(unbounded.candidates_memo_clears(), 0);
            assert!(capped.prospect_cache.capacity() <= 7);
            assert!(capped.candidates_cache.entries.capacity() <= 7);
        }
    }

    /// A trace ceiling forgets windows without moving one. A trace-memo engine over the mini spec whose trace memo is held to 2^10 buckets, 56 entries a shard, and one whose memo keeps every window settle the same windows in the same order: first every left, input and first slot of [`ceiling_windows`] with the other three slots unknown, then those windows themselves. Both give every window the same trace, the capped engine's fired delta and read set are the other's wherever its memo still holds the window, and both end with the same fired set. The capped engine makes room and its tables never pass the entries the ceiling holds; it holds none of the windows with a concrete third slot and a known fourth, and still holds every window whose first slot alone is known, a tier that fills less than half of each shard here.
    #[test]
    fn a_trace_ceiling_forgets_windows_and_moves_none() {
        const TRACE_BUCKETS: usize = 1 << 10;
        let index = fixtures::mini();
        let ss03 = fixtures::sym(&index, "ss03");
        let mut windows: Vec<(LeftContext, RightToken, Slots)> = Vec::new();
        let deep = ceiling_windows(&index, ss03);
        for (left, token, slots) in &deep {
            let first = (
                left.clone(),
                *token,
                Slots::new(slots.right1, UNKNOWN, UNKNOWN, UNKNOWN),
            );
            if !windows.contains(&first) {
                windows.push(first);
            }
        }
        windows.extend(deep);
        let engine = |trace_ceiling| {
            Engine::with_modes(
                &index,
                [ss03],
                EngineModes {
                    trace_memo: true,
                    explain_ranking: false,
                    trace_ceiling,
                    ..EngineModes::default()
                },
            )
        };
        let mut capped = engine(Some(
            TraceCeiling::new(TRACE_BUCKETS, true).expect("a ceiling"),
        ));
        let mut unbounded = engine(None);
        for (left, token, slots) in &windows {
            let (token, slots) = (*token, *slots);
            let window = format!("{left:?} {token:?} {slots:?}");
            let ours = capped.transition_trace(left, token, slots);
            assert_eq!(
                ours,
                unbounded.transition_trace(left, token, slots),
                "{window}"
            );
            if ours.is_ok()
                && let Some(delta) = capped.trace_delta(left, token, slots)
            {
                assert_eq!(
                    Some(delta),
                    unbounded.trace_delta(left, token, slots),
                    "{window}"
                );
                assert_eq!(
                    capped.trace_reads(left, token, slots),
                    unbounded.trace_reads(left, token, slots),
                    "{window}"
                );
            }
        }
        assert_eq!(capped.fired(), unbounded.fired());
        assert_eq!(unbounded.trace_memo_evictions(), 0);
        let held = capped.trace_cache.as_ref().expect("a trace memo");
        let every = unbounded.trace_cache.as_ref().expect("a trace memo");
        let keys: Vec<TraceKey> = every
            .entries
            .clone()
            .into_records()
            .into_iter()
            .map(|(key, _)| key)
            .collect();
        assert!(capped.trace_memo_evictions() > 0);
        assert!(held.entries.capacity() <= ShardCeiling::entries(TRACE_BUCKETS));
        let pinned = keys.iter().filter(|key| key.first_slot_only());
        let deep = keys.iter().filter(|key| key.concrete_deep_slots());
        assert!(pinned.clone().count() > 0 && deep.clone().count() > 0);
        for key in pinned {
            assert!(held.entries.contains_key(key), "kept {key:?}");
        }
        for key in deep {
            assert!(!held.entries.contains_key(key), "left out {key:?}");
        }
    }

    /// The ranking test spec: `engine/pipeline/fixtures.py`'s `synthetic_spec` written with this crate's four-family registry.
    ///
    /// `qsPea` declares `stroke`, which exits at the x-height, and then `flourish`, which has no surface. `qsTea` enters at the x-height and exits at the baseline but forbids pairing the two, so an entered `qsTea` has no exit. `qsMay` enters at the baseline. Whichever way the qsPea·qsTea junction goes, the window makes one join, so the join count ties and the later stages decide.
    fn ranking_spec(pea_policy: &str, tea_policy: &str) -> SpecIndex {
        let pea = letter(
            "qsPea",
            &[
                stance(
                    "stroke",
                    &surface(
                        "{}",
                        &object(&[row("x-height", &[("unjoined", "\"safe\"")])]),
                        &[],
                    ),
                ),
                stance("flourish", &surface("{}", "{}", &[])),
            ],
            pea_policy,
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(
                    &object(&[row("x-height", &[])]),
                    &object(&[row("baseline", &[("unjoined", "\"safe\"")])]),
                    &[(
                        "pairings",
                        r#"{"never":[{"entry":"x-height","exit":"baseline"}],"only":null}"#,
                    )],
                ),
            )],
            tea_policy,
        );
        let may = letter(
            "qsMay",
            &[stance(
                "base",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may])
    }

    /// One policy record with a provenance pointer, so notes and error messages have a name to print.
    fn pointed_record(
        kind: &str,
        rune: &str,
        position: usize,
        overrides: &[(&str, &str)],
    ) -> String {
        let quoted = quoted(kind);
        let pointer = fixtures::names(&[
            &format!("{rune}.yaml"),
            &format!("policy.{kind}[{position}]"),
        ]);
        let mut fields: Vec<(&str, &str)> =
            vec![("kind", quoted.as_str()), ("provenance", pointer.as_str())];
        fields.extend_from_slice(overrides);
        fixtures::record(&fields)
    }

    fn quoted(value: &str) -> String {
        fixtures::quote(value)
    }

    /// A prefer record for `qsPea`'s `flourish` stance, which has no surface, in the mode the caller passes. Most of the stage tests use it.
    fn flourish_policy(mode: &str) -> String {
        fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[&pointed_record(
                "prefer",
                "qsPea",
                0,
                &[("stance", "\"flourish\""), ("mode", mode)],
            )]),
        )])
    }

    /// Settles `qsPea` with the run edge on its left and the given slots on its right.
    fn settle_pea(engine: &mut Engine<'_>, slots: Slots) -> Result<TransitionTrace, SettleError> {
        let token = letter_token(engine.index(), "qsPea");
        engine.transition_trace(&LeftContext::boundary(TokenKind::Edge), token, slots)
    }

    /// A `qsPea.stroke` left that committed the x-height junction with `extension` connector pixels.
    fn committed_left(index: &SpecIndex, extension: i64) -> LeftContext {
        let x_height = fixtures::sym(index, "x-height");
        LeftContext::letter(
            index,
            Settled {
                cell: CellId {
                    rune: fixtures::sym(index, "qsPea"),
                    stance: fixtures::sym(index, "stroke"),
                    entry: None,
                    exit: Some(x_height),
                    adjustments: Vec::new(),
                },
                junction: Some(x_height),
                extension,
            },
        )
    }

    #[test]
    fn a_boundary_input_settles_without_ranking_anything() {
        let index = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = engine
            .transition_trace(
                &LeftContext::boundary(TokenKind::Edge),
                SPACE,
                Slots::pair(EDGE, EDGE),
            )
            .expect("a boundary settles into itself");
        assert_eq!(trace.decided_stage, DecidedStage::Boundary);
        assert_eq!(
            trace.settled,
            boundary_settled(index.vocab(), TokenKind::Space)
        );
        assert_eq!(trace.prospect, 0);
        assert!(!trace.joint_tiebreak);
        assert!(trace.ranking().ranked.is_empty());
        assert!(trace.ranking().eliminations.is_empty());
        assert!(trace.notes.is_empty());
        assert_eq!(trace.ranking().runner_up, None);
    }

    #[test]
    fn the_final_tiebreak_breaks_a_realization_tie_toward_the_join_and_flags_it_joint() {
        let index = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), letter_token(&index, "qsMay")),
        )
        .expect("the fixture settles");
        let stroke = fixtures::sym(&index, "stroke");
        let flourish = fixtures::sym(&index, "flourish");
        let x_height = fixtures::sym(&index, "x-height");
        assert_eq!(trace.decided_stage, DecidedStage::Tiebreak);
        assert!(
            trace.joint_tiebreak,
            "the final tiebreak chose between realizing the junction and declining it"
        );
        assert_eq!(trace.settled.cell.stance, stroke);
        assert_eq!(trace.settled.cell.exit, Some(x_height));
        assert_eq!(trace.settled.junction, Some(x_height));
        assert_eq!(
            trace.ranking().runner_up,
            Some(Candidate::non_joining(
                &index,
                fixtures::sym(&index, "qsPea"),
                stroke,
                None,
                0
            ))
        );
        assert_eq!(trace.prospect, 0);
        assert_eq!(
            trace
                .ranking()
                .ranked
                .iter()
                .map(|entry| (entry.candidate, entry.join_count))
                .collect::<Vec<_>>(),
            [
                (
                    Candidate::joining(
                        &index,
                        fixtures::sym(&index, "qsPea"),
                        stroke,
                        None,
                        x_height,
                        0,
                        0
                    ),
                    1
                ),
                (
                    Candidate::non_joining(&index, fixtures::sym(&index, "qsPea"), stroke, None, 0),
                    1
                ),
                (
                    Candidate::non_joining(
                        &index,
                        fixtures::sym(&index, "qsPea"),
                        flourish,
                        None,
                        1
                    ),
                    1
                ),
            ],
            "every candidate is worth one join, so the ranked list falls back to declared order"
        );
    }

    #[test]
    fn the_join_count_decides_before_a_yielding_prefer_and_after_an_absolute_one() {
        let stroke_of = |index: &SpecIndex| fixtures::sym(index, "stroke");
        let plain = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&plain, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&plain, "qsTea"), EDGE),
        )
        .expect("the fixture settles");
        assert_eq!(trace.decided_stage, DecidedStage::JoinCount);
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&plain, "x-height"))
        );
        assert_eq!(
            trace.ranking().runner_up,
            Some(Candidate::non_joining(
                &plain,
                fixtures::sym(&plain, "qsPea"),
                stroke_of(&plain),
                None,
                0
            ))
        );

        let yielding = ranking_spec(&flourish_policy("null"), &plain_policy());
        let mut engine = Engine::new(&yielding, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&yielding, "qsTea"), EDGE),
        )
        .expect("the fixture settles");
        assert_eq!(trace.decided_stage, DecidedStage::JoinCount);
        assert_eq!(trace.settled.cell.stance, stroke_of(&yielding));
        assert!(
            trace.notes.is_empty(),
            "the join count decided, so the yielding stage never ran and nothing was applied"
        );

        let absolute = ranking_spec(&flourish_policy("\"absolute\""), &plain_policy());
        let mut engine = Engine::new(&absolute, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&absolute, "qsTea"), EDGE),
        )
        .expect("the fixture settles");
        assert_eq!(trace.decided_stage, DecidedStage::AbsolutePrefer);
        assert_eq!(
            trace.settled.cell.stance,
            fixtures::sym(&absolute, "flourish")
        );
        assert_eq!(trace.settled.junction, None);
        assert_eq!(trace.notes, ["prefer applied: qsPea.yaml:policy.prefer[0]"]);
    }

    #[test]
    fn a_yielding_prefer_decides_a_join_count_tie_and_names_the_loser_it_displaced() {
        let index = ranking_spec(&flourish_policy("null"), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), letter_token(&index, "qsMay")),
        )
        .expect("the fixture settles");
        assert_eq!(trace.decided_stage, DecidedStage::YieldingPrefer);
        assert_eq!(trace.settled.cell.stance, fixtures::sym(&index, "flourish"));
        assert_eq!(
            trace.ranking().runner_up,
            Some(Candidate::joining(
                &index,
                fixtures::sym(&index, "qsPea"),
                fixtures::sym(&index, "stroke"),
                None,
                fixtures::sym(&index, "x-height"),
                0,
                0
            )),
            "the runner-up is the first candidate the stage displaced, in the order it read them"
        );
        assert_eq!(trace.notes, ["prefer applied: qsPea.yaml:policy.prefer[0]"]);
    }

    #[test]
    fn per_stance_cell_preferences_do_not_choose_a_stance_or_conflict_with_each_other() {
        let records: Vec<String> = ["full", "half"]
            .into_iter()
            .enumerate()
            .map(|(position, name)| {
                pointed_record(
                    "prefer",
                    "qsPea",
                    position,
                    &[
                        ("stance", &quoted(name)),
                        ("cell", r#"{"exit":"none"}"#),
                        ("over", r#"{"exit":"baseline"}"#),
                        ("mode", "\"absolute\""),
                    ],
                )
            })
            .collect();
        let policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&records.iter().map(String::as_str).collect::<Vec<_>>()),
        )]);
        let outgoing = surface(
            "{}",
            &object(&[row("baseline", &[("unjoined", "\"safe\"")])]),
            &[],
        );
        for has_unmapped_stance in [false, true] {
            let mut stances = vec![stance("full", &outgoing), stance("half", &outgoing)];
            if has_unmapped_stance {
                stances.push(stance("unmapped", &outgoing));
            }
            let index = spec_of(&[
                letter("qsPea", &stances, &policy),
                letter(
                    "qsTea",
                    &[stance(
                        "hook",
                        &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                    )],
                    &plain_policy(),
                ),
            ]);
            let mut engine = Engine::new(&index, no_features());
            let trace = settle_pea(
                &mut engine,
                Slots::pair(letter_token(&index, "qsTea"), EDGE),
            )
            .expect("each record narrows only the cells of its mapped stance");
            assert_eq!(
                trace.settled.cell.stance,
                fixtures::sym(
                    &index,
                    if has_unmapped_stance {
                        "unmapped"
                    } else {
                        "full"
                    }
                )
            );
            assert_eq!(
                trace.settled.junction,
                has_unmapped_stance.then(|| fixtures::sym(&index, "baseline")),
                "the unmapped stance keeps its join; mapped stances both yield without selecting between them"
            );
            assert_eq!(
                trace.notes,
                [
                    "prefer applied: qsPea.yaml:policy.prefer[0]",
                    "prefer applied: qsPea.yaml:policy.prefer[1]"
                ]
            );
        }
    }

    #[test]
    fn a_follower_cell_preference_reads_only_its_mapped_stance() {
        let tea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[&pointed_record(
                "prefer",
                "qsTea",
                0,
                &[
                    ("stance", "\"full\""),
                    ("cell", r#"{"exit":"baseline"}"#),
                    ("over", r#"{"exit":"none"}"#),
                ],
            )]),
        )]);
        let incoming = object(&[row("x-height", &[])]);
        let outgoing = object(&[row("baseline", &[("unjoined", "\"safe\"")])]);
        let index = spec_of(&[
            letter(
                "qsPea",
                &[stance(
                    "stroke",
                    &surface(
                        "{}",
                        &object(&[row("x-height", &[("unjoined", "\"safe\"")])]),
                        &[],
                    ),
                )],
                &plain_policy(),
            ),
            letter(
                "qsTea",
                &[
                    stance(
                        "full",
                        &surface(
                            &incoming,
                            &outgoing,
                            &[(
                                "pairings",
                                r#"{"never":[{"entry":"x-height","exit":"baseline"}],"only":null}"#,
                            )],
                        ),
                    ),
                    stance("half", &surface(&incoming, &outgoing, &[])),
                ],
                &tea_policy,
            ),
            letter(
                "qsMay",
                &[stance(
                    "base",
                    &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                )],
                &plain_policy(),
            ),
        ]);
        let pea = fixtures::sym(&index, "qsPea");
        let tea = fixtures::sym(&index, "qsTea");
        let record = &index.rune(tea).expect("qsTea is modeled").policy.prefer[0];
        let stroke = fixtures::sym(&index, "stroke");
        let mut engine = Engine::new(&index, no_features());
        for (candidate, expected) in [
            (Candidate::non_joining(&index, pea, stroke, None, 0), true),
            (
                Candidate::joining(
                    &index,
                    pea,
                    stroke,
                    None,
                    fixtures::sym(&index, "x-height"),
                    0,
                    0,
                ),
                false,
            ),
        ] {
            assert_eq!(
                engine.prefer_favors(
                    Position::Follower,
                    record,
                    pea,
                    candidate,
                    &LeftContext::boundary(TokenKind::Edge),
                    Slots::pair(letter_token(&index, "qsTea"), letter_token(&index, "qsMay")),
                ),
                Ok(Some(expected)),
                "an entered full stance cannot exit; the half stance's available exit is not one this record favors"
            );
        }
    }

    #[test]
    fn over_leaves_a_candidate_matching_neither_pattern_neutral_with_or_without_a_stance() {
        let safe = |height: &str| row(height, &[("unjoined", "\"safe\"")]);
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(
                    &object(&[row("x-height", &[]), row("baseline", &[])]),
                    "{}",
                    &[],
                ),
            )],
            &plain_policy(),
        );
        for names_a_stance in [false, true] {
            let mut fields = vec![
                ("cell", r#"{"exit":"none"}"#),
                ("over", r#"{"exit":"baseline"}"#),
                ("mode", "\"absolute\""),
            ];
            if names_a_stance {
                fields.push(("stance", "\"stroke\""));
            }
            let policy = fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record("prefer", "qsPea", 0, &fields)]),
            )]);
            let index = spec_of(&[
                letter(
                    "qsPea",
                    &[stance(
                        "stroke",
                        &surface("{}", &object(&[safe("x-height"), safe("baseline")]), &[]),
                    )],
                    &policy,
                ),
                tea.clone(),
            ]);
            let mut engine = Engine::new(&index, no_features());
            let trace = settle_pea(
                &mut engine,
                Slots::pair(letter_token(&index, "qsTea"), EDGE),
            )
            .expect("the fixture settles");
            assert_eq!(
                trace.settled.junction,
                Some(fixtures::sym(&index, "x-height")),
                "the record demotes only the baseline exit, so the x-height exit, which matches neither pattern, survives it and wins on join count"
            );
            assert_eq!(trace.decided_stage, DecidedStage::JoinCount);
            assert_eq!(trace.notes, ["prefer applied: qsPea.yaml:policy.prefer[0]"]);
        }
    }

    #[test]
    fn follower_over_skips_a_continuation_matching_neither_pattern_with_or_without_a_stance() {
        let safe = |height: &str| row(height, &[("unjoined", "\"safe\"")]);
        let pea = letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface("{}", &object(&[safe("x-height"), safe("baseline")]), &[]),
            )],
            &plain_policy(),
        );
        for names_a_stance in [false, true] {
            let mut fields = vec![
                ("cell", r#"{"entry":"none"}"#),
                ("over", r#"{"entry":"baseline"}"#),
                ("mode", "\"absolute\""),
            ];
            if names_a_stance {
                fields.push(("stance", "\"hook\""));
            }
            let tea_policy = fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record("prefer", "qsTea", 0, &fields)]),
            )]);
            let index = spec_of(&[
                pea.clone(),
                letter(
                    "qsTea",
                    &[stance(
                        "hook",
                        &surface(
                            &object(&[row("x-height", &[]), row("baseline", &[])]),
                            "{}",
                            &[],
                        ),
                    )],
                    &tea_policy,
                ),
            ]);
            let pea_name = fixtures::sym(&index, "qsPea");
            let tea_name = fixtures::sym(&index, "qsTea");
            let stroke = fixtures::sym(&index, "stroke");
            let record = &index
                .rune(tea_name)
                .expect("qsTea is modeled")
                .policy
                .prefer[0];
            let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
            let mut engine = Engine::new(&index, no_features());
            for (candidate, expected) in [
                (
                    Candidate::non_joining(&index, pea_name, stroke, None, 0),
                    Some(true),
                ),
                (
                    Candidate::joining(
                        &index,
                        pea_name,
                        stroke,
                        None,
                        fixtures::sym(&index, "baseline"),
                        0,
                        1,
                    ),
                    Some(false),
                ),
                (
                    Candidate::joining(
                        &index,
                        pea_name,
                        stroke,
                        None,
                        fixtures::sym(&index, "x-height"),
                        0,
                        0,
                    ),
                    None,
                ),
            ] {
                assert_eq!(
                    engine.prefer_favors(
                        Position::Follower,
                        record,
                        pea_name,
                        candidate,
                        &LeftContext::boundary(TokenKind::Edge),
                        slots
                    ),
                    Ok(expected),
                    "an unentered qsTea matches the cell, one entered at the baseline matches over, and one entered at the x-height matches neither"
                );
            }
            let trace = settle_pea(&mut engine, slots).expect("the fixture settles");
            assert_eq!(
                trace.settled.junction,
                Some(fixtures::sym(&index, "x-height")),
                "the follower's record demotes only the baseline join, so the x-height join survives it and wins on join count"
            );
            assert_eq!(trace.decided_stage, DecidedStage::JoinCount);
            assert_eq!(trace.notes, ["prefer applied: qsTea.yaml:policy.prefer[0]"]);
        }
    }

    #[test]
    fn over_leaves_a_candidate_its_when_excludes_neutral_with_or_without_a_stance() {
        let safe = |height: &str| row(height, &[("unjoined", "\"safe\"")]);
        let pea = letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface("{}", &object(&[safe("x-height"), safe("baseline")]), &[]),
            )],
            &plain_policy(),
        );
        let joined_at_x_height = fixtures::when(&[(
            "left",
            &fixtures::condition(&[("joined_at", "\"x-height\"")]),
        )]);
        for names_a_stance in [false, true] {
            let mut fields = vec![
                ("cell", r#"{"entry":"x-height"}"#),
                ("over", r#"{"entry":"baseline"}"#),
                ("mode", "\"absolute\""),
                ("when", joined_at_x_height.as_str()),
            ];
            if names_a_stance {
                fields.push(("stance", "\"hook\""));
            }
            let tea_policy = fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record("prefer", "qsTea", 0, &fields)]),
            )]);
            let index = spec_of(&[
                pea.clone(),
                letter(
                    "qsTea",
                    &[stance(
                        "hook",
                        &surface(
                            &object(&[row("x-height", &[]), row("baseline", &[])]),
                            "{}",
                            &[],
                        ),
                    )],
                    &tea_policy,
                ),
            ]);
            let mut engine = Engine::new(&index, no_features());
            let trace = settle_pea(
                &mut engine,
                Slots::pair(letter_token(&index, "qsTea"), EDGE),
            )
            .expect("the fixture settles");
            assert_eq!(
                trace.settled.junction,
                Some(fixtures::sym(&index, "baseline")),
                "the `when:` excludes every candidate the over: pattern could match, so the record decides nothing and the final tiebreak takes the lower junction"
            );
            assert_eq!(trace.decided_stage, DecidedStage::Tiebreak);
            assert!(trace.notes.is_empty(), "the record never applies");
        }
    }

    #[test]
    fn the_declared_order_decides_when_nothing_can_join() {
        let index = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(&mut engine, Slots::pair(EDGE, EDGE)).expect("the fixture settles");
        assert_eq!(trace.decided_stage, DecidedStage::Order);
        assert_eq!(trace.settled.cell.stance, fixtures::sym(&index, "stroke"));
        assert_eq!(
            trace.ranking().runner_up,
            Some(Candidate::non_joining(
                &index,
                fixtures::sym(&index, "qsPea"),
                fixtures::sym(&index, "flourish"),
                None,
                1
            ))
        );
        assert!(
            trace.settled.cell.adjustments.is_empty(),
            "at a boundary the exit was never declined, so the base drawing stands"
        );
    }

    /// Two records gathered at one position that demand different outcomes at equal specificity are E-AMBIGUOUS, at the current position and at the follower's alike. At qsPea·qsPea, `qsPea`'s two records after `qsPea` refuse at the current position, whose left is the run edge, and both apply at the follower's position, one favoring the cells that leave the follower free to be `flourish` and the other the cell it can enter at the baseline. Both are `qsPea`'s, gathered at one position, so no resolve is consulted.
    #[test]
    fn two_prefers_at_one_position_demanding_different_outcomes_are_ambiguous() {
        let pea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[
                &pointed_record("prefer", "qsPea", 0, &[("stance", "\"stroke\"")]),
                &pointed_record("prefer", "qsPea", 1, &[("stance", "\"flourish\"")]),
            ]),
        )]);
        let index = ranking_spec(&pea_policy, &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let error = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), letter_token(&index, "qsMay")),
        )
        .expect_err("equal records demanding disjoint stances cannot both be honored");
        assert_eq!(error.kind(), SettleErrorKind::Ambiguous);
        assert_eq!(
            error.message(),
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsPea.yaml:policy.prefer[0] vs qsPea.yaml:policy.prefer[1]; example window: qsPea qsTea qsMay; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
        );

        let doubled = doubled_pea_index(
            &[
                &absolute_prefer(
                    "qsPea",
                    0,
                    &[("stance", "\"flourish\""), ("when", &pea_on("left"))],
                ),
                &absolute_prefer(
                    "qsPea",
                    1,
                    &[
                        ("cell", &fixtures::map(&[("entry", "\"baseline\"")])),
                        ("when", &pea_on("left")),
                    ],
                ),
            ],
            &[],
        );
        let mut engine = Engine::new(&doubled, no_features());
        let error = settle_pea(&mut engine, doubled_slots(&doubled))
            .expect_err("the follower's position holds both records");
        assert_eq!(error.kind(), SettleErrorKind::Ambiguous);
        assert_eq!(
            error.message(),
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsPea.yaml:policy.prefer[0] (at the follower's position) vs qsPea.yaml:policy.prefer[1] (at the follower's position); example window: qsPea qsPea; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
        );
    }

    /// [`ranking_spec`] with two chained prefers for the follower prefer tests. `qsPea`'s record favors its `stroke` stance when the slots after `qsPea` are qsTea·qsMay·qsPea. `qsTea`'s record favors its `hook` stance when the slots after `qsTea` are qsMay·qsPea. Its chain is one hop shorter because a follower's record is evaluated one position to the right.
    fn follower_prefer_slot_spec() -> SpecIndex {
        let pea_chain = fixtures::condition(&[
            ("family", &fixtures::names(&["qsTea"])),
            (
                "then",
                &fixtures::condition(&[
                    ("family", &fixtures::names(&["qsMay"])),
                    (
                        "then",
                        &fixtures::condition(&[("family", &fixtures::names(&["qsPea"]))]),
                    ),
                ]),
            ),
        ]);
        let tea_chain = fixtures::condition(&[
            ("family", &fixtures::names(&["qsMay"])),
            (
                "then",
                &fixtures::condition(&[("family", &fixtures::names(&["qsPea"]))]),
            ),
        ]);
        let pea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[&pointed_record(
                "prefer",
                "qsPea",
                0,
                &[
                    ("stance", "\"stroke\""),
                    ("when", &fixtures::when(&[("right", pea_chain.as_str())])),
                ],
            )]),
        )]);
        let tea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[&pointed_record(
                "prefer",
                "qsTea",
                0,
                &[
                    ("stance", "\"hook\""),
                    ("when", &fixtures::when(&[("right", tea_chain.as_str())])),
                ],
            )]),
        )]);
        ranking_spec(&pea_policy, &tea_policy)
    }

    #[test]
    fn the_prefer_branches_read_their_own_deep_slots_and_the_follower_prefer_reads_them_shifted() {
        let index = follower_prefer_slot_spec();
        let pea = fixtures::sym(&index, "qsPea");
        let tea = fixtures::sym(&index, "qsTea");
        let own = &index.rune(pea).expect("qsPea is modeled").policy.prefer[0];
        let follower = &index.rune(tea).expect("qsTea is modeled").policy.prefer[0];
        let candidate = Candidate::joining(
            &index,
            pea,
            fixtures::sym(&index, "stroke"),
            None,
            fixtures::sym(&index, "x-height"),
            0,
            NO_EXIT_INDEX,
        );
        let edge = LeftContext::boundary(TokenKind::Edge);
        let pea_token = letter_token(&index, "qsPea");
        let tea_token = letter_token(&index, "qsTea");
        let may_token = letter_token(&index, "qsMay");
        let pinned = EngineModes {
            follower_prefer_slots: false,
            ..EngineModes::default()
        };

        for modes in [EngineModes::default(), pinned] {
            let mut engine = Engine::with_modes(&index, no_features(), modes);
            assert_eq!(
                engine.prefer_favors(
                    Position::Current,
                    own,
                    pea,
                    candidate,
                    &edge,
                    Slots::new(tea_token, may_token, pea_token, UNKNOWN)
                ),
                Ok(Some(true)),
                "our own rune's record reads the window's raw deep slots whatever the follower prefer's mode"
            );
            assert_eq!(
                engine.prefer_favors(
                    Position::Current,
                    own,
                    pea,
                    candidate,
                    &edge,
                    Slots::new(tea_token, may_token, may_token, UNKNOWN)
                ),
                Ok(None),
                "the third slot refutes the chain, so the record has nothing to say about this window"
            );
        }

        let follower_prefer = |engine: &mut Engine<'_>, slots: Slots| {
            engine
                .prefer_favors(Position::Follower, follower, pea, candidate, &edge, slots)
                .expect("the fixture raises nothing")
        };
        let mut pinned_engine = Engine::with_modes(&index, no_features(), pinned);
        assert_eq!(
            follower_prefer(&mut pinned_engine, Slots::pair(tea_token, may_token)),
            Some(true),
            "everything past the follower prefer's own right1 is pinned, so the chain's tail is unknown and the follower prefer fires optimistically"
        );
        assert_eq!(
            follower_prefer(
                &mut pinned_engine,
                Slots::new(tea_token, may_token, pea_token, pea_token)
            ),
            Some(true)
        );
        assert_eq!(
            follower_prefer(
                &mut pinned_engine,
                Slots::new(tea_token, may_token, may_token, may_token)
            ),
            Some(true),
            "the pinned follower prefer answers the same whatever the window's deep slots hold"
        );

        let mut shifted = Engine::new(&index, no_features());
        assert_eq!(
            follower_prefer(
                &mut shifted,
                Slots::new(tea_token, may_token, pea_token, UNKNOWN)
            ),
            Some(true),
            "shifted once, the follower prefer's chain resolves inside the window and fires"
        );
        assert_eq!(
            follower_prefer(
                &mut shifted,
                Slots::new(tea_token, may_token, may_token, UNKNOWN)
            ),
            None,
            "the same slots refute it definitively, and an irrelevant record does not count against the candidate"
        );
        assert_eq!(
            follower_prefer(&mut shifted, Slots::pair(tea_token, may_token)),
            Some(true),
            "where the window really does end, the shifted reading also treats an unknown slot as a match"
        );
    }

    /// Two prefers from different runes with equal specificity and conflicting demands, the case a `resolve` record settles. `qsPea` prefers a cell that uses its x-height exit, and `qsTea`'s follower prefer favors whichever `qsPea` cell leaves its own baseline exit usable. The caller passes `qsPea`'s `resolve` list.
    fn conflicting_prefers_spec(pea_resolve: &str) -> SpecIndex {
        conflicting_prefers_with(pea_resolve, "[]")
    }

    /// [`conflicting_prefers_spec`] with each rune's `resolve` list.
    fn conflicting_prefers_with(pea_resolve: &str, tea_resolve: &str) -> SpecIndex {
        let pea_policy = fixtures::policy(&[
            (
                "prefer",
                &fixtures::seq(&[&pointed_record(
                    "prefer",
                    "qsPea",
                    0,
                    &[("cell", &fixtures::map(&[("exit", "\"x-height\"")]))],
                )]),
            ),
            ("resolve", pea_resolve),
        ]);
        let tea_policy = fixtures::policy(&[
            (
                "prefer",
                &fixtures::seq(&[&pointed_record(
                    "prefer",
                    "qsTea",
                    0,
                    &[("cell", &fixtures::map(&[("exit", "\"baseline\"")]))],
                )]),
            ),
            ("resolve", tea_resolve),
        ]);
        ranking_spec(&pea_policy, &tea_policy)
    }

    fn conflicting_prefers_slots(index: &SpecIndex) -> Slots {
        Slots::pair(letter_token(index, "qsTea"), letter_token(index, "qsMay"))
    }

    #[test]
    fn a_conflict_between_two_runes_prefers_prints_the_resolve_that_would_settle_it() {
        let index = conflicting_prefers_spec("[]");
        let mut engine = Engine::new(&index, no_features());
        let error = settle_pea(&mut engine, conflicting_prefers_slots(&index))
            .expect_err("neither rune's prefer contains the other's");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert_eq!(
            error.message(),
            concat!(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[0].\n",
                "  example window: qsPea qsTea qsMay\n",
                "  conflicted candidates on qsPea: (stroke, entry none, exit x-height), (stroke, entry none, exit none), (flourish, entry none, exit none)\n",
                "  paste-ready resolve for glyph_data/runes/qsPea.yaml policy.resolve:\n",
                "  - against: {rune: qsTea, id: <give that record an id: first>}\n",
                "    when: {right: {family: qsTea, then: {family: qsMay}}}\n",
                "    pick: {exit: <the winning cell>}\n",
                "    why: <author rationale, mandatory>"
            )
        );
    }

    /// A spec with an empty string in each place the E-INCOMPARABLE message falls back on a default: a rune named `""`, whose provenance is `.yaml:…`, a registry height named `""`, and a prefer record whose `id:` is `""`. The empty rune name and the empty height are the same interned symbol.
    fn empty_spelling_spec() -> SpecIndex {
        let registry = fixtures::registry(&[
            ("heights", &fixtures::map(&[("", "0"), ("x-height", "5")])),
            (
                "families",
                &fixtures::map(&[
                    ("qsPea", r#"{"codepoint":58960,"sequence":null}"#),
                    ("", r#"{"codepoint":58962,"sequence":null}"#),
                ]),
            ),
        ]);
        let prefer_of = |rune: &str, id: &str| {
            fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record(
                    "prefer",
                    rune,
                    0,
                    &[("id", &fixtures::quote(id))],
                )]),
            )])
        };
        let pea = letter(
            "qsPea",
            &[stance("bare", &surface("{}", "{}", &[]))],
            &prefer_of("qsPea", "pea-x"),
        );
        let nameless = letter(
            "",
            &[stance("bare", &surface("{}", "{}", &[]))],
            &prefer_of("", ""),
        );
        fixtures::index_of(&fixtures::dump(&object(&[pea, nameless]), &registry))
    }

    /// Three fields of this message treat an empty authored string as absent: the example window leaves out the nameless rune instead of printing an extra space, the candidate that entered at the empty height prints `entry none`, and the empty `id:` prints the instruction to give the record one. The `when:` clause is the control. It prints family names as they are, so the nameless follower appears there as `family: ` in the expected text.
    #[test]
    fn the_incomparable_sentence_reads_every_empty_spelling_as_absent() {
        let index = empty_spelling_spec();
        let engine = Engine::new(&index, no_features());
        let pea = fixtures::sym(&index, "qsPea");
        let empty = fixtures::sym(&index, "");
        let bare = fixtures::sym(&index, "bare");
        let prefer_of = |owner: Sym, at: Position| OwnedRecord {
            owner,
            record: &index
                .rune(owner)
                .expect("the fixture models both runes")
                .policy
                .prefer[0],
            at,
        };
        let survivors = [
            Candidate::non_joining(&index, pea, bare, Some(empty), 0),
            Candidate::joining(
                &index,
                pea,
                bare,
                None,
                fixtures::sym(&index, "x-height"),
                0,
                0,
            ),
        ];
        let left = LeftContext::letter(
            &index,
            Settled {
                cell: CellId {
                    rune: empty,
                    stance: bare,
                    entry: None,
                    exit: None,
                    adjustments: Vec::new(),
                },
                junction: None,
                extension: 0,
            },
        );
        let message = engine.incomparable_message(
            &[(
                prefer_of(pea, Position::Current),
                prefer_of(empty, Position::Follower),
            )],
            false,
            &PreferWindow {
                rune_name: pea,
                survivors: &survivors,
                left: &left,
                slots: Slots::pair(
                    letter_token(&index, "qsPea"),
                    index
                        .letter(empty)
                        .expect("the fixture models the empty rune"),
                ),
            },
        );
        assert_eq!(
            message,
            concat!(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[0] vs .yaml:policy.prefer[0].\n",
                "  example window: qsPea qsPea\n",
                "  conflicted candidates on qsPea: (bare, entry none, exit none), (bare, entry none, exit x-height)\n",
                "  paste-ready resolve for glyph_data/runes/qsPea.yaml policy.resolve:\n",
                "  - against: {rune: , id: <give that record an id: first>}\n",
                "    when: {right: {family: qsPea, then: {family: }}}\n",
                "    pick: {exit: <the winning cell>}\n",
                "    why: <author rationale, mandatory>"
            )
        );
    }

    #[test]
    fn a_resolve_naming_the_other_rune_picks_the_winner_and_says_so_in_the_notes() {
        let resolve = fixtures::seq(&[&pointed_record(
            "resolve",
            "qsPea",
            0,
            &[
                ("against", &fixtures::seq(&["\"qsTea\"", "null"])),
                ("pick", &fixtures::map(&[("exit", "\"x-height\"")])),
            ],
        )]);
        let index = conflicting_prefers_spec(&resolve);
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(&mut engine, conflicting_prefers_slots(&index))
            .expect("the resolve settles the conflict");
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&index, "x-height"))
        );
        assert_eq!(trace.decided_stage, DecidedStage::YieldingPrefer);
        assert_eq!(
            trace.notes,
            [
                "prefer overridden: qsPea.yaml:policy.prefer[0]",
                "prefer overridden: qsTea.yaml:policy.prefer[0]",
                "resolve applied: qsPea.yaml:policy.resolve[0]",
            ]
        );
        assert!(engine.fired().contains(&Pointer {
            file: fixtures::sym(&index, "qsPea.yaml"),
            path: fixtures::sym(&index, "policy.resolve[0]"),
        }));
    }

    /// A resolve narrows the cell of the letter whose follower its `right:` reads, whichever of the two runes holds it. At `·Pea ·Tea` one on `qsTea` against `qsPea` picks `qsPea`'s exit, joined or not, when its `right:` admits `qsTea`, its own rune, and does not apply when it admits `qsPea`, the rune it is against, alone; one on `qsPea` is the other way about. `refuse_unseen_conditions` (`engine/spec-rs/src/resolve.rs`) tells by this whether a ligature's resolve can narrow the ligature's own cell.
    #[test]
    fn a_resolve_picks_a_cell_of_the_letter_before_the_one_its_right_admits() {
        for (holder, against) in [("qsTea", "qsPea"), ("qsPea", "qsTea")] {
            for next in ["qsTea", "qsPea"] {
                for exit in ["none", "x-height"] {
                    let resolve = fixtures::seq(&[&pointed_record(
                        "resolve",
                        holder,
                        0,
                        &[
                            (
                                "against",
                                &fixtures::seq(&[&format!("\"{against}\""), "null"]),
                            ),
                            ("pick", &fixtures::map(&[("exit", &format!("\"{exit}\""))])),
                            (
                                "when",
                                &fixtures::when(&[(
                                    "right",
                                    &fixtures::condition(&[(
                                        "family",
                                        &fixtures::seq(&[&format!("\"{next}\"")]),
                                    )]),
                                )]),
                            ),
                        ],
                    )]);
                    let index = if holder == "qsPea" {
                        conflicting_prefers_with(&resolve, "[]")
                    } else {
                        conflicting_prefers_with("[]", &resolve)
                    };
                    let mut engine = Engine::new(&index, no_features());
                    let settled = settle_pea(&mut engine, conflicting_prefers_slots(&index));
                    if next == "qsTea" {
                        let cell = settled
                            .expect("the resolve settles the conflict")
                            .settled
                            .cell;
                        assert_eq!(cell.rune, fixtures::sym(&index, "qsPea"));
                        let picked = (exit != "none").then(|| fixtures::sym(&index, exit));
                        assert_eq!(cell.exit, picked, "{holder}");
                    } else {
                        assert!(
                            matches!(settled, Err(SettleError::Incomparable(_))),
                            "{holder}"
                        );
                    }
                }
            }
        }
    }

    fn absolute_prefer(rune: &str, position: usize, fields: &[(&str, &str)]) -> String {
        let mut all: Vec<(&str, &str)> = vec![("mode", "\"absolute\"")];
        all.extend_from_slice(fields);
        pointed_record("prefer", rune, position, &all)
    }

    /// `qsPea`'s record favors `flourish` before `qsTea`, and `qsTea`'s favors a continuation entered at the x-height everywhere, so `qsPea`'s nests inside `qsTea`'s. Nesting settles nothing between two positions: the pair raises E-INCOMPARABLE until a `resolve:` names it. When `qsPea`'s record keeps `qsTea`'s file, as a ligature's copy of its last letter's exit-side record does, both pointers name `qsTea.yaml`, and the header marks the follower position's record with its position. A doubled letter is no exception. At qsPea·qsPea, `qsPea`'s baseline-exit record before `qsPea` nests inside its unconditional `flourish` record, which it outranks and keeps out at the current position without an error, but the copy of the `flourish` record that the follower's position gathers still collides with it.
    #[test]
    fn a_nested_conflict_between_two_positions_prefers_still_needs_a_resolve() {
        let before_tea = fixtures::when(&[(
            "right",
            &fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]),
        )]);
        let flourish_before_tea = |file_rune: &str, position: usize| {
            fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&absolute_prefer(
                    file_rune,
                    position,
                    &[("stance", "\"flourish\""), ("when", &before_tea)],
                )]),
            )])
        };
        let pea_policy = flourish_before_tea("qsPea", 0);
        let tea_prefer = absolute_prefer("qsTea", 0, &[("cell", r#"{"entry":"x-height"}"#)]);
        let tea_resolve = pointed_record(
            "resolve",
            "qsTea",
            0,
            &[
                ("against", &fixtures::seq(&["\"qsPea\"", "null"])),
                ("pick", &fixtures::map(&[("exit", "\"x-height\"")])),
            ],
        );
        let unresolved = ranking_spec(
            &pea_policy,
            &fixtures::policy(&[("prefer", &fixtures::seq(&[&tea_prefer]))]),
        );
        let mut engine = Engine::new(&unresolved, no_features());
        let error = settle_pea(&mut engine, conflicting_prefers_slots(&unresolved))
            .expect_err("the nested pair belongs to two runes");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert!(
            error.message().starts_with(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[0].\n"
            ),
            "{}",
            error.message()
        );

        let copied = ranking_spec(
            &flourish_before_tea("qsTea", 4),
            &fixtures::policy(&[("prefer", &fixtures::seq(&[&tea_prefer]))]),
        );
        let mut engine = Engine::new(&copied, no_features());
        let error = settle_pea(&mut engine, conflicting_prefers_slots(&copied))
            .expect_err("the copied record still sits at the other position");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert!(
            error.message().starts_with(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsTea.yaml:policy.prefer[4] vs qsTea.yaml:policy.prefer[0] (at the follower's position).\n"
            ),
            "{}",
            error.message()
        );

        let resolved = ranking_spec(
            &pea_policy,
            &fixtures::policy(&[
                ("prefer", &fixtures::seq(&[&tea_prefer])),
                ("resolve", &fixtures::seq(&[&tea_resolve])),
            ]),
        );
        let mut engine = Engine::new(&resolved, no_features());
        let trace = settle_pea(&mut engine, conflicting_prefers_slots(&resolved))
            .expect("the resolve settles the pair");
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&resolved, "x-height"))
        );
        assert_eq!(
            trace.notes,
            [
                "prefer overridden: qsPea.yaml:policy.prefer[0]",
                "prefer overridden: qsTea.yaml:policy.prefer[0]",
                "resolve applied: qsTea.yaml:policy.resolve[0]",
            ]
        );

        let doubled = doubled_pea_index(
            &[
                &absolute_prefer("qsPea", 0, &[("stance", "\"flourish\"")]),
                &absolute_prefer(
                    "qsPea",
                    1,
                    &[
                        ("cell", &fixtures::map(&[("exit", "\"baseline\"")])),
                        ("when", &pea_on("right")),
                    ],
                ),
            ],
            &[],
        );
        let mut engine = Engine::new(&doubled, no_features());
        let error = settle_pea(&mut engine, doubled_slots(&doubled))
            .expect_err("the nested pair sits at two positions");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert!(
            error.message().starts_with(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[1] vs qsPea.yaml:policy.prefer[0] (at the follower's position).\n"
            ),
            "{}",
            error.message()
        );
    }

    /// `qsPea`'s unconditional `flourish` record is held. `qsPea`'s `stroke` record before `qsTea` nests inside it and favors none of what it favors, so it keeps it out, and `qsPea` settles that within one rune. `qsTea`'s record after `qsPea`, favoring the continuations that exit at the baseline, also nests inside it but favors `flourish` too, so it takes no part, and nothing needs a resolve.
    #[test]
    fn a_record_of_the_other_rune_that_favors_what_the_held_record_does_needs_no_resolve() {
        let pea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[
                &absolute_prefer("qsPea", 0, &[("stance", "\"flourish\"")]),
                &absolute_prefer(
                    "qsPea",
                    1,
                    &[
                        ("stance", "\"stroke\""),
                        (
                            "when",
                            &fixtures::when(&[(
                                "right",
                                &fixtures::condition(&[("family", &fixtures::names(&["qsTea"]))]),
                            )]),
                        ),
                    ],
                ),
            ]),
        )]);
        let tea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[&absolute_prefer(
                "qsTea",
                0,
                &[
                    ("cell", &fixtures::map(&[("exit", "\"baseline\"")])),
                    (
                        "when",
                        &fixtures::when(&[(
                            "left",
                            &fixtures::condition(&[("family", &fixtures::names(&["qsPea"]))]),
                        )]),
                    ),
                ],
            )]),
        )]);
        let index = ranking_spec(&pea_policy, &tea_policy);
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(&mut engine, conflicting_prefers_slots(&index))
            .expect("only qsPea's own record keeps flourish out");
        assert_eq!(index.resolve(trace.settled.cell.stance), "stroke");
        assert_eq!(trace.settled.junction, None);
    }

    /// `qsPea` with the given stances, each exiting at the given heights, under `order`, `prefers` and `resolves`, beside a `qsTea` that enters at both heights and carries `tea_prefers`, and a plain `qsMay`.
    fn stances_spec(
        stances: &[(&str, &[&str])],
        order: &str,
        [prefers, tea_prefers, resolves]: [&[&str]; 3],
    ) -> SpecIndex {
        let stances: Vec<(String, String)> = stances
            .iter()
            .map(|(name, heights)| {
                let exits: Vec<(String, String)> =
                    heights.iter().map(|height| row(height, &[])).collect();
                stance(name, &surface("{}", &object(&exits), &[]))
            })
            .collect();
        let pea = letter(
            "qsPea",
            &stances,
            &fixtures::policy(&[
                ("order", &fixtures::names(&[order])),
                ("prefer", &fixtures::seq(prefers)),
                ("resolve", &fixtures::seq(resolves)),
            ]),
        );
        let both = object(&[row("baseline", &[]), row("x-height", &[])]);
        let tea = letter(
            "qsTea",
            &[stance("hook", &surface(&both, "{}", &[]))],
            &fixtures::policy(&[("prefer", &fixtures::seq(tea_prefers))]),
        );
        let may = letter(
            "qsMay",
            &[stance("base", &surface(&both, "{}", &[]))],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may])
    }

    /// Settles `qsPea` before `qsTea` under every order of `prefers`, and returns the outcome they all give: the stance and the exit, or the error's kind.
    fn settled_in_any_order(
        prefers: &[&str],
        spec: &dyn Fn(&[&str]) -> SpecIndex,
    ) -> Result<(String, Option<String>), SettleErrorKind> {
        let mut outcomes = Vec::new();
        for turn in 0..prefers.len() {
            let mut turned = prefers.to_vec();
            turned.rotate_left(turn);
            for _ in 0..2 {
                turned.reverse();
                let index = spec(&turned);
                let mut engine = Engine::new(&index, no_features());
                let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
                outcomes.push(match settle_pea(&mut engine, slots) {
                    Ok(trace) => Ok((
                        index.resolve(trace.settled.cell.stance).to_owned(),
                        trace
                            .settled
                            .junction
                            .map(|height| index.resolve(height).to_owned()),
                    )),
                    Err(error) => Err(error.kind()),
                });
            }
        }
        assert!(
            outcomes.windows(2).all(|pair| pair[0] == pair[1]),
            "the order of the records decides: {outcomes:?}"
        );
        outcomes.swap_remove(0)
    }

    fn before(families: &[&str]) -> String {
        fixtures::when(&[(
            "right",
            &fixtures::condition(&[("family", &fixtures::names(families))]),
        )])
    }

    /// A record keeps out only a record it disagrees with. `a` outranks `b`, and the record for the x-height exit agrees with both, so it is no party to their conflict, whether it is `qsPea`'s own or `qsTea`'s.
    #[test]
    fn a_record_that_agrees_with_a_skipped_one_does_not_collide_with_it() {
        let wide = before(&["qsTea", "qsMay"]);
        let narrow = before(&["qsTea"]);
        let a = absolute_prefer("qsPea", 0, &[("stance", "\"a\""), ("when", &narrow)]);
        let b = absolute_prefer("qsPea", 1, &[("stance", "\"b\""), ("when", &wide)]);
        let high = fixtures::map(&[("exit", "\"x-height\"")]);
        let own = absolute_prefer("qsPea", 2, &[("cell", &high), ("when", &wide)]);
        let entered = fixtures::map(&[("entry", "\"x-height\"")]);
        let theirs = absolute_prefer("qsTea", 0, &[("cell", &entered)]);
        let stances: [(&str, &[&str]); 3] =
            [("c", &[]), ("a", &["x-height"]), ("b", &["x-height"])];
        let expected = Ok(("a".to_owned(), Some("x-height".to_owned())));
        assert_eq!(
            settled_in_any_order(&[&own, &a, &b], &|prefers| stances_spec(
                &stances,
                "c",
                [prefers, &[], &[]]
            )),
            expected
        );
        assert_eq!(
            settled_in_any_order(&[&a, &b], &|prefers| stances_spec(
                &stances,
                "c",
                [prefers, &[&theirs], &[]]
            )),
            expected
        );
    }

    /// A record that a narrower one keeps out loses to it, and collides with no broad record that agrees with the narrower one.
    #[test]
    fn a_record_a_narrower_one_keeps_out_is_not_ambiguous_with_a_broad_one() {
        let wide = before(&["qsTea", "qsMay"]);
        let narrow = before(&["qsTea"]);
        let record = |at: usize, name: &str, when: &str| {
            absolute_prefer("qsPea", at, &[("stance", &quoted(name)), ("when", when)])
        };
        assert_eq!(
            settled_in_any_order(
                &[
                    &record(0, "a", &narrow),
                    &record(1, "a", &wide),
                    &record(2, "b", &wide)
                ],
                &|prefers| stances_spec(&[("b", &[]), ("a", &[])], "b", [prefers, &[], &[]])
            ),
            Ok(("a".to_owned(), None))
        );
    }

    /// `qsTea`'s record for the baseline and the resolve that lets it win over `qsPea`'s for the x-height, with the pick given.
    fn baseline_wins(pick: &str) -> [String; 2] {
        let theirs = absolute_prefer(
            "qsTea",
            0,
            &[("cell", &fixtures::map(&[("entry", "\"baseline\"")]))],
        );
        let resolve = pointed_record(
            "resolve",
            "qsPea",
            0,
            &[
                ("against", &fixtures::seq(&["\"qsTea\"", "null"])),
                ("pick", pick),
            ],
        );
        [theirs, resolve]
    }

    /// A resolve overrides the two records that collided. The record for `half` is no party to the collision and `half` has the exit the pick names, so `half` still wins over the stance `order` puts first.
    #[test]
    fn a_resolve_leaves_the_other_records_standing() {
        let when = before(&["qsTea"]);
        let half = absolute_prefer("qsPea", 0, &[("stance", "\"half\""), ("when", &when)]);
        let high = fixtures::map(&[("exit", "\"x-height\"")]);
        let high = absolute_prefer("qsPea", 1, &[("cell", &high), ("when", &when)]);
        let [theirs, resolve] = baseline_wins(&fixtures::map(&[("exit", "\"baseline\"")]));
        let both: &[&str] = &["baseline", "x-height"];
        let stances = [("full", both), ("half", both)];
        assert_eq!(
            settled_in_any_order(&[&half, &high], &|prefers| stances_spec(
                &stances,
                "full",
                [prefers, &[&theirs], &[&resolve]]
            )),
            Ok(("half".to_owned(), Some("baseline".to_owned())))
        );
    }

    /// Where each of two agreeing records of `qsPea` collides with each of two of `qsTea`, every resolve overrides its pair for good, so the stage ends, on the pick the resolves share.
    #[test]
    fn a_resolve_for_each_of_several_agreeing_records_settles_once() {
        let when = before(&["qsTea"]);
        let own = |at: usize| {
            let high = fixtures::map(&[("exit", "\"x-height\"")]);
            absolute_prefer("qsPea", at, &[("cell", &high), ("when", &when)])
        };
        let theirs = |at: usize, id: &str| {
            let low = fixtures::map(&[("entry", "\"baseline\"")]);
            absolute_prefer("qsTea", at, &[("id", &quoted(id)), ("cell", &low)])
        };
        let resolve = |at: usize, id: &str, stance: &str| {
            let against = fixtures::seq(&["\"qsTea\"", &quoted(id)]);
            let pick = fixtures::map(&[("stance", &quoted(stance))]);
            let fields = [("against", against.as_str()), ("pick", pick.as_str())];
            pointed_record("resolve", "qsPea", at, &fields)
        };
        let both: &[&str] = &["baseline", "x-height"];
        let settled = |second: &str| {
            settled_in_any_order(&[&own(0), &own(1)], &|prefers| {
                stances_spec(
                    &[("full", both), ("half", both)],
                    "full",
                    [
                        prefers,
                        &[&theirs(0, "one"), &theirs(1, "two")],
                        &[&resolve(0, "one", "half"), &resolve(1, "two", second)],
                    ],
                )
            })
        };
        assert_eq!(
            settled("half"),
            Ok(("half".to_owned(), Some("baseline".to_owned())))
        );
        assert_eq!(settled("full"), Err(SettleErrorKind::Incomparable));
    }

    /// Two records of `qsPea` that demand different stances are ambiguous even where a resolve of the pair one of them makes with `qsTea`'s record would take that one out and its pick admits what the other favors: the ambiguity is raised in the round where it stands, before that round's resolves apply.
    #[test]
    fn a_resolve_does_not_hide_an_ambiguity_between_one_letter_s_records() {
        let boundary = fixtures::condition(&[("is_token", "\"boundary\"")]);
        let families = fixtures::condition(&[("family", &fixtures::names(&["qsTea", "qsMay"]))]);
        let none = fixtures::map(&[("exit", "\"none\"")]);
        let record = |at: usize, fields: &[(&str, &str)]| absolute_prefer("qsPea", at, fields);
        let low = record(0, &[("stance", "\"low\""), ("when", &before(&["qsTea"]))]);
        let bare_when = fixtures::when(&[("left", &boundary)]);
        let bare = record(1, &[("stance", "\"bare\""), ("when", &bare_when)]);
        let first_when = fixtures::when(&[("left", &boundary), ("right", &families)]);
        let first = record(2, &[("cell", &none), ("when", &first_when)]);
        let entered = fixtures::map(&[("entry", "\"baseline\"")]);
        let theirs = absolute_prefer("qsTea", 0, &[("cell", &entered), ("when", &pea_on("left"))]);
        let [_, resolve] = baseline_wins(&none);
        let stances: [(&str, &[&str]); 3] = [
            ("low", &["x-height"]),
            ("bare", &[]),
            ("third", &["baseline"]),
        ];
        assert_eq!(
            settled_in_any_order(&[&low, &bare, &first], &|prefers| stances_spec(
                &stances,
                "low",
                [prefers, &[&theirs], &[&resolve]]
            )),
            Err(SettleErrorKind::Ambiguous)
        );
    }

    /// `qsPea`'s absolute prefer number `at` for a stance, or for an exit at a height.
    fn favoring(at: usize, stance: Option<&str>, exit: Option<&str>, when: &str) -> String {
        let stance = stance.map(quoted);
        let cell = exit.map(|height| fixtures::map(&[("exit", &quoted(height))]));
        let mut fields = vec![("when", when)];
        fields.extend(stance.as_deref().map(|stance| ("stance", stance)));
        fields.extend(cell.as_deref().map(|cell| ("cell", cell)));
        absolute_prefer("qsPea", at, &fields)
    }

    /// `qsTea`'s absolute prefer number `at` for being entered at a height: after any letter, or, narrower, after `qsPea`.
    fn entered_at(at: usize, height: &str, after_pea: bool) -> String {
        let cell = fixtures::map(&[("entry", &quoted(height))]);
        let id = quoted(&format!("t{at}"));
        let when = if after_pea {
            pea_on("left")
        } else {
            fixtures::when(&[])
        };
        let fields = [("id", id.as_str()), ("cell", &cell), ("when", &when)];
        absolute_prefer("qsTea", at, &fields)
    }

    /// `qsPea`'s resolve number `at` against the prefer of `qsTea`'s [`entered_at`] numbers `against`.
    fn resolving(at: usize, against: usize, pick: &[(&str, &str)]) -> String {
        let pick: Vec<(&str, String)> = pick
            .iter()
            .map(|&(field, value)| (field, quoted(value)))
            .collect();
        let pick: Vec<(&str, &str)> = pick
            .iter()
            .map(|(field, value)| (*field, value.as_str()))
            .collect();
        let against = fixtures::seq(&["\"qsTea\"", &quoted(&format!("t{against}"))]);
        pointed_record(
            "resolve",
            "qsPea",
            at,
            &[("against", &against), ("pick", &fixtures::map(&pick))],
        )
    }

    const BOTH: &[&str] = &["baseline", "x-height"];

    fn cell(stance: &str, exit: Option<&str>) -> Result<(String, Option<String>), SettleErrorKind> {
        Ok((stance.to_owned(), exit.map(str::to_owned)))
    }

    /// The error of `qsPea` before `qsTea` in a [`stances_spec`].
    fn refusal_of(index: &SpecIndex) -> SettleError {
        let mut engine = Engine::new(index, no_features());
        settle_pea(&mut engine, Slots::pair(letter_token(index, "qsTea"), EDGE))
            .expect_err("the window is refused")
    }

    /// The narrow record sets aside the one for the x-height. The resolve overrides it, and its pick leaves nothing the record for the x-height favors, so that one has no say when it comes back, and the record for `b` chooses the stance. The order the file has them in decides nothing.
    #[test]
    fn a_record_the_pick_leaves_nothing_for_has_no_say_when_it_comes_back() {
        let wide = before(&["qsTea", "qsMay"]);
        let narrow = {
            let low = fixtures::map(&[("exit", "\"baseline\"")]);
            let when = before(&["qsTea"]);
            absolute_prefer(
                "qsPea",
                2,
                &[("stance", "\"b\""), ("cell", &low), ("when", &when)],
            )
        };
        let prefers = [
            favoring(0, Some("b"), None, &wide),
            favoring(1, None, Some("x-height"), &wide),
            narrow,
            favoring(3, Some("b"), None, &before(&["qsTea"])),
        ];
        let prefers = prefers.each_ref().map(String::as_str);
        assert_eq!(
            settled_in_any_order(&prefers, &|prefers| stances_spec(
                &[("a", &["baseline"]), ("b", BOTH)],
                "a",
                [
                    prefers,
                    &[&entered_at(0, "x-height", false)],
                    &[&resolving(0, 0, &[("exit", "baseline")])],
                ]
            )),
            cell("b", Some("baseline"))
        );
    }

    /// Two broad records agree and two narrow ones agree, and only the narrow ones together keep the last broad one out: it is set aside, whichever broad record is written first, and clashes with nothing.
    #[test]
    fn narrower_records_that_keep_one_out_together_set_it_aside() {
        let wide = before(&["qsTea", "qsMay"]);
        let narrow = before(&["qsTea"]);
        let none = fixtures::map(&[("exit", "\"none\"")]);
        let unjoined = absolute_prefer(
            "qsPea",
            3,
            &[("stance", "\"a\""), ("cell", &none), ("when", &wide)],
        );
        let prefers = [
            favoring(0, Some("a"), None, &narrow),
            favoring(1, None, Some("baseline"), &narrow),
            favoring(2, Some("a"), None, &wide),
            unjoined,
        ];
        let prefers = prefers.each_ref().map(String::as_str);
        assert_eq!(
            settled_in_any_order(&prefers, &|prefers| stances_spec(
                &[("b", BOTH), ("a", BOTH)],
                "b",
                [prefers, &[], &[]]
            )),
            cell("a", Some("baseline"))
        );
    }

    /// A record its own letter's narrower one sets aside takes no part in a conflict with the other letter: `qsTea`'s exception agrees with `qsPea`, so nothing needs a resolve. The same holds with the two letters' parts exchanged. Where a resolve overrides the exception, the record it had set aside chooses among the cells the pick leaves.
    #[test]
    fn a_set_aside_record_needs_no_resolve_and_comes_back_when_its_exception_is_overridden() {
        let wide = before(&["qsTea", "qsMay"]);
        let narrow = before(&["qsTea"]);
        let stances = [("full", BOTH), ("half", BOTH)];
        let settle = |prefers: &[&str], theirs: &[&str], resolves: &[&str]| {
            settled_in_any_order(prefers, &|prefers| {
                stances_spec(&stances, "full", [prefers, theirs, resolves])
            })
        };
        let general = entered_at(0, "x-height", false);
        let exception = entered_at(1, "baseline", true);
        let low = favoring(0, None, Some("baseline"), &wide);
        let high = favoring(1, None, Some("x-height"), &narrow);
        assert_eq!(
            settle(&[&low], &[&general, &exception], &[]),
            cell("full", Some("baseline"))
        );
        assert_eq!(
            settle(&[&low, &high], &[&general], &[]),
            cell("full", Some("x-height"))
        );
        let half = resolving(0, 1, &[("stance", "half")]);
        assert_eq!(
            settle(&[&high], &[&general, &exception], &[&half]),
            cell("half", Some("x-height"))
        );
        let bare = resolving(0, 1, &[("exit", "none")]);
        assert_eq!(
            settle(&[&high], &[&general, &exception], &[&bare]),
            cell("full", None),
            "the pick has settled the junction, so the record that comes back asks for nothing"
        );
    }

    /// Whether `qsPea` before `qsTea` is refused, and which of the two runes' policy records of a kind counted as fired, as `qsPea[0]`.
    fn counted(index: &SpecIndex, kind: &str) -> (bool, Vec<String>) {
        let mut engine = Engine::new(index, no_features());
        let slots = Slots::pair(letter_token(index, "qsTea"), EDGE);
        let refused = settle_pea(&mut engine, slots).is_err();
        let mut fired: Vec<String> = engine
            .fired()
            .iter()
            .map(|pointer| (index.resolve(pointer.file), index.resolve(pointer.path)))
            .filter_map(|(file, path)| {
                let at = path.strip_prefix("policy.")?.strip_prefix(kind)?;
                Some(format!("{}{at}", file.strip_suffix(".yaml")?))
            })
            .collect();
        fired.sort_unstable();
        (refused, fired)
    }

    /// Two resolves that match one pair and pick alike both count as fired, and an error over their pick names both, whichever is written first.
    #[test]
    fn resolves_that_pick_alike_for_one_pair_are_all_counted_and_named() {
        let when = before(&["qsTea"]);
        let high = favoring(0, None, Some("x-height"), &when);
        let low = entered_at(0, "baseline", false);
        let index = |resolves: &[&str]| {
            stances_spec(&[("sole", BOTH)], "sole", [&[&high], &[&low], resolves])
        };
        let resolves = |pick: &str| [0, 1].map(|at| resolving(at, 0, &[("exit", pick)]));
        let [one, two] = resolves("baseline");
        let [one_top, two_top] = resolves("top");
        for (settling, empty) in [
            ([&one, &two], [&one_top, &two_top]),
            ([&two, &one], [&two_top, &one_top]),
        ] {
            assert_eq!(
                counted(&index(&settling.map(String::as_str)), "resolve"),
                (false, vec!["qsPea[0]".to_owned(), "qsPea[1]".to_owned()])
            );
            let message = refusal_of(&index(&empty.map(String::as_str)))
                .message()
                .to_owned();
            assert!(
                message.contains("admits no surviving candidate"),
                "{message}"
            );
            for at in [0, 1] {
                let name = format!("qsPea.yaml:policy.resolve[{at}]");
                assert!(message.contains(&name), "{message}");
            }
        }
    }

    /// A prefer limited by `over:` favors the x-height exit over the baseline one and ranks no other. Where a resolve's pick rules the x-height exit out, the prefer has no say in whether the letter joins at the baseline, although it does not refuse the unjoined cell that is left.
    #[test]
    fn a_limited_record_whose_favorite_is_gone_has_no_say() {
        let when = before(&["qsTea"]);
        let limited = absolute_prefer(
            "qsPea",
            1,
            &[
                ("cell", &fixtures::map(&[("exit", "\"x-height\"")])),
                ("over", &fixtures::map(&[("exit", "\"baseline\"")])),
                ("when", &when),
            ],
        );
        let after_half = fixtures::condition(&[("stance", &fixtures::names(&["half"]))]);
        let theirs = absolute_prefer(
            "qsTea",
            0,
            &[
                ("id", "\"t0\""),
                ("stance", "\"hook\""),
                ("when", &fixtures::when(&[("left", &after_half)])),
            ],
        );
        let full = favoring(0, Some("full"), None, &when);
        let index = |own: &[&str]| {
            stances_spec(
                &[("full", &["x-height"]), ("half", &["baseline"])],
                "full",
                [own, &[&theirs], &[&resolving(0, 0, &[("stance", "half")])]],
            )
        };
        assert_eq!(
            settled_in_any_order(&[&full, &limited], &index),
            cell("half", Some("baseline"))
        );
        assert_eq!(
            counted(&index(&[&full, &limited]), "prefer"),
            (false, vec!["qsPea[0]".to_owned(), "qsTea[0]".to_owned()])
        );
    }

    /// A stage refused in its second round counts nothing, not even the pair its first round settled. The pick leaves every cell open; the record `t0` that only the overridden `t1` had set aside then disagrees with `half`, and no resolve names that pair.
    #[test]
    fn a_stage_refused_after_a_resolve_counts_none_of_its_records() {
        let when = before(&["qsTea"]);
        let half = favoring(0, Some("half"), None, &when);
        let bare = favoring(1, None, Some("none"), &when);
        let theirs = [
            entered_at(0, "x-height", false),
            entered_at(1, "baseline", true),
        ];
        let index = stances_spec(
            &[("full", BOTH), ("half", &["baseline"])],
            "full",
            [
                &[&half, &bare],
                &theirs.each_ref().map(String::as_str),
                &[&resolving(0, 1, &[("entry", "none")])],
            ],
        );
        let message = refusal_of(&index).message().to_owned();
        assert!(
            message.contains("qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[0].\n"),
            "{message}"
        );
        for kind in ["prefer", "resolve"] {
            assert_eq!(counted(&index, kind), (true, Vec::new()));
        }
    }

    /// The prefers that count as fired are the ones that had a say: the two a resolve settled, a record that set another aside even where the pick then leaves it nothing to refuse, and a record that chooses among the cells the pick leaves. A record that was set aside and comes back to a pick that settles its question does not count, nor does one that agrees with a pick and set nothing aside. A refused stage counts none.
    #[test]
    fn a_prefer_fires_where_it_had_a_say_in_the_outcome() {
        let fired = |prefers: &[&str], theirs: &[&str], resolves: &[&str]| {
            let stances = [("full", BOTH), ("half", BOTH)];
            counted(
                &stances_spec(&stances, "full", [prefers, theirs, resolves]),
                "prefer",
            )
        };
        let names = |records: &[&str]| {
            let records: Vec<String> = records.iter().map(|&name| name.to_owned()).collect();
            records
        };
        let narrow = before(&["qsTea"]);
        let wide = before(&["qsTea", "qsMay"]);
        let high = favoring(1, None, Some("x-height"), &narrow);
        let general = entered_at(0, "x-height", false);
        let exception = entered_at(1, "baseline", true);
        let theirs: [&str; 2] = [&general, &exception];
        let settled = |pick: &[(&str, &str)]| fired(&[&high], &theirs, &[&resolving(0, 1, pick)]);
        assert_eq!(
            settled(&[("stance", "half")]),
            (false, names(&["qsPea[1]", "qsTea[0]", "qsTea[1]"]))
        );
        assert_eq!(
            settled(&[("exit", "none")]),
            (false, names(&["qsPea[1]", "qsTea[1]"]))
        );
        assert_eq!(fired(&[&high], &theirs, &[]), (true, names(&[])));

        let half = favoring(0, Some("half"), None, &wide);
        let full = favoring(1, Some("full"), None, &narrow);
        let low = favoring(2, None, Some("baseline"), &narrow);
        let pick = resolving(0, 0, &[("stance", "full"), ("exit", "none")]);
        assert_eq!(
            fired(&[&half, &full, &low], &[&general], &[&pick]),
            (false, names(&["qsPea[1]", "qsPea[2]", "qsTea[0]"]))
        );
        assert_eq!(
            fired(&[&full, &low], &[&general], &[&pick]),
            (false, names(&["qsPea[2]", "qsTea[0]"]))
        );
    }

    /// The two records a resolve settles have no say in what its pick leaves open: with a pick that leaves both exits, the choice is the same whichever of the two letters wants which.
    #[test]
    fn an_overridden_record_stays_out_for_good() {
        let when = before(&["qsTea"]);
        let half = resolving(0, 0, &[("stance", "half")]);
        let settled = |own: &str, theirs: &str| {
            settled_in_any_order(&[&favoring(0, None, Some(own), &when)], &|prefers| {
                stances_spec(
                    &[("full", BOTH), ("half", BOTH)],
                    "full",
                    [prefers, &[&entered_at(0, theirs, false)], &[&half]],
                )
            })
        };
        let one_way = settled("baseline", "x-height");
        assert_eq!(one_way, settled("x-height", "baseline"));
        assert_eq!(one_way.expect("it settles").0, "half");
    }

    /// Every pair of records that disagree needs its own resolve. With one of two resolved the window is refused, and the message names the pair that is left and prints its resolve alone; with neither, it names both and prints both.
    #[test]
    fn each_conflicting_pair_needs_a_resolve_and_the_refusal_prints_the_missing_ones() {
        let when = before(&["qsTea"]);
        let high = favoring(0, None, Some("x-height"), &when);
        let theirs = [
            entered_at(0, "baseline", false),
            entered_at(1, "baseline", false),
        ];
        let refusal = |resolves: &[&str]| {
            let theirs = theirs.each_ref().map(String::as_str);
            let index = stances_spec(&[("sole", BOTH)], "sole", [&[&high], &theirs, resolves]);
            let error = refusal_of(&index);
            assert_eq!(error.kind(), SettleErrorKind::Incomparable);
            error.message().to_owned()
        };
        let stub = |id: &str| {
            format!(
                "  - against: {{rune: qsTea, id: {id}}}\n    when: {{right: {{family: qsTea}}}}\n    pick: {{exit: <the winning cell>}}\n    why: <author rationale, mandatory>"
            )
        };
        let window = "  example window: qsPea qsTea\n  conflicted candidates on qsPea: (sole, entry none, exit baseline), (sole, entry none, exit x-height), (sole, entry none, exit none)\n";
        assert_eq!(
            refusal(&[&resolving(0, 0, &[("exit", "baseline")])]),
            format!(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[1].\n{window}  paste-ready resolve for glyph_data/runes/qsPea.yaml policy.resolve:\n{}",
                stub("t1")
            )
        );
        assert_eq!(
            refusal(&[]),
            format!(
                "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[0]; qsPea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[1].\n{window}  paste-ready resolve for glyph_data/runes/qsPea.yaml policy.resolve, every one of them:\n{}\n{}",
                stub("t0"),
                stub("t1")
            )
        );
    }

    /// Three records of one letter, any two of which favor a cell in common while the three do not, are ambiguous, and the message names the three. The fourth agrees with all of them, so it is not named. The same three, one of them `qsTea`'s, need a resolve instead, and any one that names a pair of them settles it.
    #[test]
    fn records_that_disagree_only_together_are_all_named() {
        let when = before(&["qsTea"]);
        let stances = [("a", BOTH), ("b", BOTH)];
        let low = fixtures::map(&[("exit", "\"baseline\"")]);
        let low_a = absolute_prefer(
            "qsPea",
            2,
            &[("stance", "\"a\""), ("cell", &low), ("when", &when)],
        );
        let joined = absolute_prefer(
            "qsPea",
            3,
            &[
                ("cell", &fixtures::map(&[("exit", "\"x-height\"")])),
                ("over", &fixtures::map(&[("exit", "\"none\"")])),
                ("when", &when),
            ],
        );
        let a = favoring(0, Some("a"), None, &when);
        let high = favoring(1, None, Some("x-height"), &when);
        let own = [&a, &high, &low_a, &joined].map(String::as_str);
        assert_eq!(
            settled_in_any_order(&own, &|own| stances_spec(&stances, "a", [own, &[], &[]])),
            Err(SettleErrorKind::Ambiguous)
        );
        assert_eq!(
            refusal_of(&stances_spec(&stances, "a", [&own, &[], &[]])).message(),
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsPea.yaml:policy.prefer[0] vs qsPea.yaml:policy.prefer[1] vs qsPea.yaml:policy.prefer[2]; example window: qsPea qsTea; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
        );
        let crossing = |resolves: &[&str]| {
            stances_spec(
                &stances,
                "a",
                [
                    &[&a, &low_a, &joined],
                    &[&entered_at(0, "x-height", false)],
                    resolves,
                ],
            )
        };
        let error = refusal_of(&crossing(&[]));
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert!(
            error.message().starts_with(
                "E-INCOMPARABLE: prefer records at two positions favor no cell in common, though any two of them do: qsPea.yaml:policy.prefer[0], qsPea.yaml:policy.prefer[2], qsTea.yaml:policy.prefer[0].\n"
            ),
            "{}",
            error.message()
        );
        let index = crossing(&[&resolving(0, 0, &[("stance", "a")])]);
        let mut engine = Engine::new(&index, no_features());
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        let trace = settle_pea(&mut engine, slots).expect("the resolve settles it");
        assert_eq!(index.resolve(trace.settled.cell.stance), "a");
    }

    /// Where one record of `qsPea` and two of `qsTea` disagree only together, a resolve of either pair is enough: it takes its two records out and leaves the cell it picks, which the third favors or has no say over. All three count as fired, because without any one of them there is no clash.
    #[test]
    fn one_resolve_settles_records_that_disagree_only_together() {
        let yielding = |rune: &str, at: usize, side: &str, wanted: &str, given_up: &str| {
            let id = quoted(&format!("t{at}"));
            let [cell, over] =
                [wanted, given_up].map(|state| fixtures::map(&[(side, &quoted(state))]));
            absolute_prefer(rune, at, &[("id", &id), ("cell", &cell), ("over", &over)])
        };
        let own = yielding("qsPea", 0, "exit", "none", "x-height");
        let theirs = [
            yielding("qsTea", 0, "entry", "x-height", "baseline"),
            yielding("qsTea", 1, "entry", "x-height", "none"),
        ];
        let index = |resolves: &[&str]| {
            stances_spec(
                &[("a", BOTH)],
                "a",
                [&[&own], &[&theirs[0], &theirs[1]], resolves],
            )
        };
        assert_eq!(
            refusal_of(&index(&[])).kind(),
            SettleErrorKind::Incomparable
        );
        for against in [0, 1] {
            let index = index(&[&resolving(0, against, &[("exit", "baseline")])]);
            let mut engine = Engine::new(&index, no_features());
            let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
            let trace = settle_pea(&mut engine, slots).expect("the resolve settles it");
            assert_eq!(
                trace.settled.cell.exit,
                Some(fixtures::sym(&index, "baseline")),
                "t{against}"
            );
            let all = ["qsPea[0]", "qsTea[0]", "qsTea[1]"].map(str::to_owned);
            assert_eq!(counted(&index, "prefer"), (false, all.to_vec()));
        }
    }

    /// A resolve's `left: joined_at:` reads the junction the letter before committed, and a class it names is one of its own rune's groups, whichever of the two runes holds it: `qsMay` is in the `near` of `qsTea`, which holds the resolve, and not in the one of `qsPea`.
    #[test]
    fn a_resolve_reads_the_junction_before_it_and_its_own_rune_s_groups() {
        let ends = |exit: bool| {
            let low = object(&[row("baseline", &[("unjoined", "\"safe\"")])]);
            let exits = if exit { low.as_str() } else { "{}" };
            surface(&low, exits, &[])
        };
        let before_tea = before(&["qsTea"]);
        let resolve = |joined_at: &str, exit: &str| {
            let left = fixtures::condition(&[
                ("joined_at", &quoted(joined_at)),
                ("klass", &fixtures::names(&["near"])),
            ]);
            pointed_record(
                "resolve",
                "qsTea",
                0,
                &[
                    ("against", &fixtures::seq(&["\"qsPea\"", "null"])),
                    ("pick", &fixtures::map(&[("exit", &quoted(exit))])),
                    ("when", &fixtures::when(&[("left", &left)])),
                ],
            )
        };
        let tea_policy = fixtures::policy(&[
            (
                "prefer",
                &fixtures::seq(&[&entered_at(0, "baseline", false)]),
            ),
            (
                "resolve",
                &fixtures::seq(&[&resolve("baseline", "baseline"), &resolve("none", "none")]),
            ),
            (
                "groups",
                &fixtures::map(&[("near", &fixtures::names(&["qsMay"]))]),
            ),
        ]);
        let pea_policy = fixtures::policy(&[
            (
                "prefer",
                &fixtures::seq(&[&favoring(0, None, Some("none"), &before_tea)]),
            ),
            (
                "groups",
                &fixtures::map(&[("near", &fixtures::names(&["qsTea"]))]),
            ),
        ]);
        let index = spec_of(&[
            letter("qsPea", &[stance("stroke", &ends(true))], &pea_policy),
            letter("qsTea", &[stance("hook", &ends(false))], &tea_policy),
            letter("qsMay", &[stance("base", &ends(true))], &plain_policy()),
        ]);
        let low = fixtures::sym(&index, "baseline");
        for junction in [Some(low), None] {
            let may = Settled {
                cell: CellId {
                    rune: fixtures::sym(&index, "qsMay"),
                    stance: fixtures::sym(&index, "base"),
                    entry: None,
                    exit: junction,
                    adjustments: Vec::new(),
                },
                junction,
                extension: 0,
            };
            let mut engine = Engine::new(&index, no_features());
            let trace = engine
                .transition_trace(
                    &LeftContext::letter(&index, may),
                    letter_token(&index, "qsPea"),
                    Slots::pair(letter_token(&index, "qsTea"), EDGE),
                )
                .expect("one of the resolves reads the window");
            assert_eq!(trace.settled.junction, junction);
        }
    }

    /// The doubled-letter spec: `qsPea`, with a `stroke` stance that enters at the baseline and may exit there and a `flourish` stance with no surface, carrying `prefers` and `resolves`, beside a plain `qsMay`. In [`doubled_slots`]'s window the first `qsPea` joins the second only through `stroke`'s baseline exit, and the second can be `flourish` only when the first declines it.
    fn doubled_pea_index(prefers: &[&str], resolves: &[&str]) -> SpecIndex {
        let pea = letter(
            "qsPea",
            &[
                stance(
                    "stroke",
                    &surface(
                        &object(&[row("baseline", &[])]),
                        &object(&[row("baseline", &[("unjoined", "\"safe\"")])]),
                        &[],
                    ),
                ),
                stance("flourish", &surface("{}", "{}", &[])),
            ],
            &fixtures::policy(&[
                ("prefer", &fixtures::seq(prefers)),
                ("resolve", &fixtures::seq(resolves)),
            ]),
        );
        let may = letter(
            "qsMay",
            &[stance(
                "base",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, may])
    }

    /// qsPea·qsPea with the run edge after it.
    fn doubled_slots(index: &SpecIndex) -> Slots {
        Slots::new(letter_token(index, "qsPea"), EDGE, EDGE, EDGE)
    }

    /// A `when:` that holds where `qsPea` is the neighbor on `side`.
    fn pea_on(side: &str) -> String {
        fixtures::when(&[(
            side,
            &fixtures::condition(&[("family", &fixtures::names(&["qsPea"]))]),
        )])
    }

    /// At qsPea·qsPea, `qsPea`'s record favoring `flourish` after `qsPea` refuses at the current position, whose left is the run edge. The follower's position gathers it a second time and reads it one position over, where the left is the current `qsPea`, so it favors the cells that leave the follower free to be `flourish`, and the current `qsPea` declines the baseline join the window join count would otherwise take.
    #[test]
    fn a_doubled_letters_record_at_the_follower_position_is_read_one_position_over() {
        let index = doubled_pea_index(
            &[&absolute_prefer(
                "qsPea",
                0,
                &[("stance", "\"flourish\""), ("when", &pea_on("left"))],
            )],
            &[],
        );
        let mut engine = Engine::new(&index, no_features());
        let trace =
            settle_pea(&mut engine, doubled_slots(&index)).expect("the doubled window settles");
        assert_eq!(index.resolve(trace.settled.cell.stance), "stroke");
        assert_eq!(trace.settled.junction, None);
        assert_eq!(
            trace.notes,
            ["prefer applied: qsPea.yaml:policy.prefer[0] (at the follower's position)"]
        );
    }

    /// At qsPea·qsPea, `qsPea`'s `baseline-exit` record favors the baseline exit at the current position, and its `after-pea` record, gathered again at the follower's position, favors the cells that leave the follower free to be `flourish`. The two positions demand different outcomes, so the window raises E-INCOMPARABLE, and the stub names the follower position's record against `qsPea` itself, whichever of the two applied first. Written before `qsPea`, `baseline-exit` is incomparable with `after-pea` and applies first, because the current position's records are gathered first. Written unconditionally, it is outranked by `after-pea`, which applies first. `resolve[0]` names `baseline-exit`, the record at the resolve's own position, so it never matches: alone it settles nothing, and beside `resolve[1]` it adds no second pick to disagree with. `resolve[1]` names `after-pea`, reads its `when:` in the current letter's window, where `qsPea` follows, and its pick settles the collision.
    #[test]
    fn a_doubled_letter_collides_with_itself_until_its_resolve_names_the_follower_record() {
        let after_pea = absolute_prefer(
            "qsPea",
            0,
            &[
                ("id", &fixtures::quote("after-pea")),
                ("stance", "\"flourish\""),
                ("when", &pea_on("left")),
            ],
        );
        let baseline_exit_id = fixtures::quote("baseline-exit");
        let baseline_exit = fixtures::map(&[("exit", "\"baseline\"")]);
        let before_pea = absolute_prefer(
            "qsPea",
            1,
            &[
                ("id", &baseline_exit_id),
                ("cell", &baseline_exit),
                ("when", &pea_on("right")),
            ],
        );
        let anywhere = absolute_prefer(
            "qsPea",
            1,
            &[("id", &baseline_exit_id), ("cell", &baseline_exit)],
        );
        let resolve = |position: usize, against: &str, pick: &str| {
            pointed_record(
                "resolve",
                "qsPea",
                position,
                &[
                    (
                        "against",
                        &fixtures::seq(&["\"qsPea\"", &fixtures::quote(against)]),
                    ),
                    ("when", &pea_on("right")),
                    ("pick", pick),
                ],
            )
        };
        let own_position = resolve(0, "baseline-exit", &baseline_exit);
        let follower_position = resolve(
            1,
            "after-pea",
            &fixtures::map(&[("stance", "\"flourish\"")]),
        );
        let tail = concat!(
            "  example window: qsPea qsPea\n",
            "  conflicted candidates on qsPea: (stroke, entry none, exit baseline), (stroke, entry none, exit none), (flourish, entry none, exit none)\n",
            "  paste-ready resolve for glyph_data/runes/qsPea.yaml policy.resolve:\n",
            "  - against: {rune: qsPea, id: after-pea}\n",
            "    when: {right: {family: qsPea}}\n",
            "    pick: {exit: <the winning cell>}\n",
            "    why: <author rationale, mandatory>"
        );
        let unresolved_message = format!(
            "E-INCOMPARABLE: prefer records at two positions demand different outcomes: qsPea.yaml:policy.prefer[1] vs qsPea.yaml:policy.prefer[0] (at the follower's position).\n{tail}"
        );
        for current_record in [before_pea.as_str(), anywhere.as_str()] {
            for resolves in [vec![], vec![own_position.as_str()]] {
                let index = doubled_pea_index(&[after_pea.as_str(), current_record], &resolves);
                let mut engine = Engine::new(&index, no_features());
                let error = settle_pea(&mut engine, doubled_slots(&index))
                    .expect_err("no resolve names the follower position's record");
                assert_eq!(error.kind(), SettleErrorKind::Incomparable);
                assert_eq!(error.message(), unresolved_message);
            }

            let index = doubled_pea_index(
                &[after_pea.as_str(), current_record],
                &[&own_position, &follower_position],
            );
            let mut engine = Engine::new(&index, no_features());
            let trace = settle_pea(&mut engine, doubled_slots(&index))
                .expect("the resolve naming after-pea settles the collision");
            assert_eq!(index.resolve(trace.settled.cell.stance), "flourish");
            assert_eq!(
                trace.notes,
                [
                    "prefer overridden: qsPea.yaml:policy.prefer[1]",
                    "prefer overridden: qsPea.yaml:policy.prefer[0] (at the follower's position)",
                    "resolve applied: qsPea.yaml:policy.resolve[1]"
                ]
            );
        }
    }

    /// Over the every-set spec a letter can stand before another copy of itself, and its resolve against itself settles that pair as it settles the doubled letter: the resolve that names the current position's record matches nothing there, so it is no second pick.
    #[test]
    fn a_doubled_letter_s_resolve_settles_two_copies_of_the_letter() {
        let pea_beside = |side: &str| {
            fixtures::when(&[(
                side,
                &fixtures::condition(&[("family", &fixtures::names(&["qsPea"]))]),
            )])
        };
        let prefers = [
            absolute_prefer(
                "qsPea",
                0,
                &[
                    ("id", "\"after-pea\""),
                    ("stance", "\"flourish\""),
                    ("when", &pea_beside("left")),
                ],
            ),
            absolute_prefer(
                "qsPea",
                1,
                &[
                    ("id", "\"baseline-exit\""),
                    ("cell", &fixtures::map(&[("exit", "\"baseline\"")])),
                    ("when", &pea_beside("right")),
                ],
            ),
        ];
        let resolve = |position: usize, against: &str, stance: &str| {
            pointed_record(
                "resolve",
                "qsPea",
                position,
                &[
                    ("against", &fixtures::seq(&["\"qsPea\"", &quoted(against)])),
                    ("when", &pea_beside("right")),
                    ("pick", &fixtures::map(&[("stance", &quoted(stance))])),
                ],
            )
        };
        let resolves = [
            resolve(0, "baseline-exit", "stroke"),
            resolve(1, "after-pea", "flourish"),
        ];
        let unlock = r#"{"feature":"ss03","entry":"x-height","exit":null,"pairing":null,"when":null,"why":null,"provenance":["qsPea.yaml","stances.flourish.unlocks[0]"]}"#;
        let baseline = object(&[row("baseline", &[])]);
        let pea = letter(
            "qsPea",
            &[
                stance("stroke", &surface(&baseline, &baseline, &[])),
                stance(
                    "flourish",
                    &surface("{}", "{}", &[("unlocks", &fixtures::seq(&[unlock]))]),
                ),
            ],
            &fixtures::policy(&[
                (
                    "prefer",
                    &fixtures::seq(&prefers.each_ref().map(String::as_str)),
                ),
                (
                    "resolve",
                    &fixtures::seq(&resolves.each_ref().map(String::as_str)),
                ),
            ]),
        );
        let written = spec_of(&[pea]);
        let index = written.every_set().expect("the spec derives");
        for (first, second) in [
            ("qsPea", "qsPea"),
            ("qsPea", "qsPea@ss03"),
            ("qsPea@ss03", "qsPea"),
        ] {
            let trace = Engine::new(&index, no_features())
                .transition_trace(
                    &LeftContext::boundary(TokenKind::Edge),
                    letter_token(&index, first),
                    Slots::pair(letter_token(&index, second), EDGE),
                )
                .unwrap_or_else(|error| panic!("{first} {second}: {error}"));
            assert_eq!(index.resolve(trace.settled.cell.stance), "flourish");
        }
    }

    #[test]
    fn a_resolve_whose_pick_admits_nothing_and_two_resolves_that_disagree_stay_hard_errors() {
        let empty_pick = fixtures::seq(&[&pointed_record(
            "resolve",
            "qsPea",
            0,
            &[
                ("against", &fixtures::seq(&["\"qsTea\"", "null"])),
                ("pick", &fixtures::map(&[("stance", "\"ghost\"")])),
            ],
        )]);
        let index = conflicting_prefers_spec(&empty_pick);
        let mut engine = Engine::new(&index, no_features());
        let error = settle_pea(&mut engine, conflicting_prefers_slots(&index))
            .expect_err("a pick naming no stance of this rune admits no survivor");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert_eq!(
            error.message(),
            "E-INCOMPARABLE: resolve qsPea.yaml:policy.resolve[0] matched but its pick admits no surviving candidate.\n  example window: qsPea qsTea qsMay\n  candidates on qsPea: (stroke, entry none, exit x-height), (stroke, entry none, exit none), (flourish, entry none, exit none)\n  narrow the resolve's when:, or change its pick: to one of these"
        );

        let disagreeing = fixtures::seq(&[
            &pointed_record(
                "resolve",
                "qsPea",
                0,
                &[
                    ("against", &fixtures::seq(&["\"qsTea\"", "null"])),
                    ("pick", &fixtures::map(&[("exit", "\"x-height\"")])),
                ],
            ),
            &pointed_record(
                "resolve",
                "qsPea",
                1,
                &[
                    ("against", &fixtures::seq(&["\"qsTea\"", "null"])),
                    ("pick", &fixtures::map(&[("exit", "\"none\"")])),
                ],
            ),
        ]);
        let index = conflicting_prefers_spec(&disagreeing);
        let mut engine = Engine::new(&index, no_features());
        let error = settle_pea(&mut engine, conflicting_prefers_slots(&index))
            .expect_err("two resolves cannot both name the winner");
        assert_eq!(
            error.message(),
            "E-INCOMPARABLE: conflicting resolve records match one window: qsPea.yaml:policy.resolve[0]; qsPea.yaml:policy.resolve[1].\n  example window: qsPea qsTea qsMay\n  candidates on qsPea: (stroke, entry none, exit x-height), (stroke, entry none, exit none), (flourish, entry none, exit none)\n  their picks must leave one of these in common, and two resolves for one pair of prefers must pick alike: narrow one resolve's when:, or change a pick:"
        );
    }

    #[test]
    fn an_entry_extension_is_suppressed_when_the_predecessor_already_carries_the_junction() {
        let tea_policy = fixtures::policy(&[(
            "extend",
            &fixtures::seq(&[&pointed_record(
                "extend",
                "qsTea",
                0,
                &[("entry", "\"x-height\""), ("by", "1")],
            )]),
        )]);
        let index = ranking_spec(&plain_policy(), &tea_policy);
        let mut engine = Engine::new(&index, no_features());
        let token = letter_token(&index, "qsTea");
        let slots = Slots::pair(letter_token(&index, "qsMay"), EDGE);

        let trace = engine
            .transition_trace(&committed_left(&index, 0), token, slots)
            .expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.adjustments,
            [AdjustmentToken::Extend(Side::Entry, 1)]
        );
        assert_eq!(trace.notes, ["qsTea.yaml:policy.extend[0]"]);

        let trace = engine
            .transition_trace(&committed_left(&index, 1), token, slots)
            .expect("the fixture settles");
        assert!(
            trace.settled.cell.adjustments.is_empty(),
            "the predecessor's exit already drew the connector pixels"
        );
        assert_eq!(
            trace.notes,
            [
                "qsTea.yaml:policy.extend[0]",
                "entry extension suppressed: the predecessor's exit already carries the junction's connector pixels (same-junction non-summing)",
            ],
            "the suppressed record still matched and still fired, and the suppression says so"
        );
    }

    /// `adjustment_tokens` and `Engine::commit` treat a zero `by` differently. The token list includes an extend only for a nonzero `by` and a contract whenever `by` is present, so a zero-pixel extend adds no token while a zero-pixel contract adds `ex-con-0` and stays visible in the cell's identity. The extension arithmetic in `commit` skips a zero `by` for both, so neither moves the extension. Both records matched and fired regardless of `by`, and the notes list both.
    #[test]
    fn a_zero_pixel_extend_spells_nothing_while_a_zero_pixel_contract_spells_itself() {
        let pea_policy = fixtures::policy(&[
            (
                "extend",
                &fixtures::seq(&[&pointed_record(
                    "extend",
                    "qsPea",
                    0,
                    &[("exit", "\"x-height\""), ("by", "0")],
                )]),
            ),
            (
                "contract",
                &fixtures::seq(&[&pointed_record(
                    "contract",
                    "qsPea",
                    0,
                    &[("exit", "\"x-height\""), ("by", "0")],
                )]),
            ),
        ]);
        let index = ranking_spec(&pea_policy, &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), EDGE),
        )
        .expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&index, "x-height")),
            "the junction the two records shape has to be the one that won"
        );
        assert_eq!(
            trace.settled.cell.adjustments,
            [AdjustmentToken::Contract(Side::Exit, 0)]
        );
        assert_eq!(trace.settled.extension, 0);
        assert_eq!(
            trace.notes,
            [
                "qsPea.yaml:policy.extend[0]",
                "qsPea.yaml:policy.contract[0]"
            ]
        );
    }

    /// An extend with a `bind:` writes the binding token before the extension token, so geometry swaps in the drawing before it lengthens the connector. The pixels still count toward the junction's extension.
    #[test]
    fn a_bound_extend_spells_its_binding_before_its_extension() {
        let pea_policy = fixtures::policy(&[(
            "extend",
            &fixtures::seq(&[&pointed_record(
                "extend",
                "qsPea",
                0,
                &[
                    ("exit", "\"x-height\""),
                    ("by", "1"),
                    ("bind", "\"reaching\""),
                ],
            )]),
        )]);
        let index = ranking_spec(&pea_policy, &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let trace = settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), EDGE),
        )
        .expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.adjustments,
            [
                AdjustmentToken::Bind(Side::Exit, fixtures::sym(&index, "reaching")),
                AdjustmentToken::Extend(Side::Exit, 1),
            ]
        );
        assert_eq!(trace.settled.extension, 1);
        assert_eq!(trace.notes, ["qsPea.yaml:policy.extend[0]"]);
    }

    /// `qsPea`'s policy with one extend and one contract on its x-height exit, each carrying the caller's fields.
    fn extend_and_contract_policy(extend: &[(&str, &str)], contract: &[(&str, &str)]) -> String {
        let mut extend_fields = vec![("exit", "\"x-height\"")];
        extend_fields.extend_from_slice(extend);
        let mut contract_fields = vec![("exit", "\"x-height\"")];
        contract_fields.extend_from_slice(contract);
        fixtures::policy(&[
            (
                "extend",
                &fixtures::seq(&[&pointed_record("extend", "qsPea", 0, &extend_fields)]),
            ),
            (
                "contract",
                &fixtures::seq(&[&pointed_record("contract", "qsPea", 0, &contract_fields)]),
            ),
        ])
    }

    fn settle_before_tea(pea_policy: &str) -> Result<Settled, SettleError> {
        let index = ranking_spec(pea_policy, &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        settle_pea(
            &mut engine,
            Slots::pair(letter_token(&index, "qsTea"), EDGE),
        )
        .map(|trace| trace.settled)
    }

    #[test]
    fn an_extend_and_a_contract_on_one_side_both_apply() {
        let policy = extend_and_contract_policy(&[("by", "2")], &[("by", "1")]);
        let settled = settle_before_tea(&policy).expect("the fixture settles");
        assert_eq!(
            settled.cell.adjustments,
            [
                AdjustmentToken::Extend(Side::Exit, 2),
                AdjustmentToken::Contract(Side::Exit, 1),
            ]
        );
        assert_eq!(settled.extension, 1);
    }

    /// The contract's binding is written before the extend's extension, so the extend lengthens the drawing the contract binds instead of being replaced by it.
    #[test]
    fn a_bound_contract_spells_its_binding_before_the_extension() {
        let policy = extend_and_contract_policy(&[("by", "1")], &[("bind", "\"raked\"")]);
        let index = ranking_spec(&policy, &plain_policy());
        let settled = settle_before_tea(&policy).expect("the fixture settles");
        assert_eq!(
            settled.cell.adjustments,
            [
                AdjustmentToken::Bind(Side::Exit, fixtures::sym(&index, "raked")),
                AdjustmentToken::Extend(Side::Exit, 1),
            ]
        );
        assert_eq!(settled.extension, 1);
    }

    #[test]
    fn two_bindings_of_one_side_agree_or_raise() {
        let same = extend_and_contract_policy(
            &[("bind", "\"reaching\""), ("by", "1")],
            &[("bind", "\"reaching\"")],
        );
        let index = ranking_spec(&same, &plain_policy());
        let settled = settle_before_tea(&same).expect("one drawing twice is one binding");
        assert_eq!(
            settled.cell.adjustments,
            [
                AdjustmentToken::Bind(Side::Exit, fixtures::sym(&index, "reaching")),
                AdjustmentToken::Extend(Side::Exit, 1),
            ]
        );
        let different =
            extend_and_contract_policy(&[("bind", "\"reaching\"")], &[("bind", "\"raked\"")]);
        let error = settle_before_tea(&different).expect_err("a side is drawn only one way");
        assert_eq!(error.kind(), SettleErrorKind::Incomparable);
        assert_eq!(
            error.message(),
            "E-INCOMPARABLE: an extend record and a contract record bind the exit side to different drawings: qsPea.yaml:policy.extend[0] binds reaching; qsPea.yaml:policy.contract[0] binds raked. A side is drawn only one way, so settle it by editing the records: bind the same drawing, drop one record's bind:, or narrow one record's when: so the two no longer co-match."
        );
    }

    /// [`ranking_spec`] without `qsPea`'s `flourish` stance and with no policy records. `qsTea`'s baseline exit binds the `pulled-back` drawing when unjoined instead of `safe`, and `qsTea.hook` carries the caller's `cells:` list.
    fn unjoined_spec(cells: &str) -> SpecIndex {
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(
                    &object(&[row("x-height", &[])]),
                    &object(&[row("baseline", &[("unjoined", "\"pulled-back\"")])]),
                    &[
                        (
                            "pairings",
                            r#"{"never":[{"entry":"x-height","exit":"baseline"}],"only":null}"#,
                        ),
                        ("cells", cells),
                    ],
                ),
            )],
            &plain_policy(),
        );
        let pea = letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface(
                    "{}",
                    &object(&[row("x-height", &[("unjoined", "\"safe\"")])]),
                    &[],
                ),
            )],
            &plain_policy(),
        );
        let may = letter(
            "qsMay",
            &[stance(
                "base",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may])
    }

    #[test]
    fn a_declined_exit_binds_its_unjoined_drawing_and_an_explicit_cell_overrides_it() {
        let index = unjoined_spec("[]");
        let mut engine = Engine::new(&index, no_features());
        let trace = engine
            .transition_trace(
                &committed_left(&index, 0),
                letter_token(&index, "qsTea"),
                Slots::pair(letter_token(&index, "qsMay"), EDGE),
            )
            .expect("the fixture settles");
        assert_eq!(
            cell_label(&index, &trace.settled.cell),
            "qsTea.hook.en-y5.ex-bind-pulled-back"
        );

        let index = unjoined_spec(
            r#"[{"entry":"x-height","exit":"baseline-unjoined","bitmap":"hook-after-pea","entry_x":null,"exit_x":null,"provenance":null}]"#,
        );
        let mut engine = Engine::new(&index, no_features());
        let trace = engine
            .transition_trace(
                &committed_left(&index, 0),
                letter_token(&index, "qsTea"),
                Slots::pair(letter_token(&index, "qsMay"), EDGE),
            )
            .expect("the fixture settles");
        assert_eq!(
            cell_label(&index, &trace.settled.cell),
            "qsTea.hook.en-y5.ex-bind-hook-after-pea",
            "an explicit cells: composition for the unjoined pair overrides the row's binding"
        );
    }

    /// A spec whose one adjustment record reads `depth` raw slots to the right. `qsTea` enters at the x-height, has no exit, and extends its entry by one pixel when the slots after it are `qsMay` and then `depth - 1` `qsIt`s. `qsMay` and `qsIt` are modeled so that every slot of the deep window names a rune the prospect can settle.
    fn deep_adjustment_spec(depth: usize) -> SpecIndex {
        let mut condition = fixtures::condition(&[("family", &fixtures::names(&["qsIt"]))]);
        for _ in 2..depth {
            condition = fixtures::condition(&[
                ("family", &fixtures::names(&["qsIt"])),
                ("then", &condition),
            ]);
        }
        let chain = fixtures::condition(&[
            ("family", &fixtures::names(&["qsMay"])),
            ("then", &condition),
        ]);
        let entering = |name: &str, stance_name: &str| {
            letter(
                name,
                &[stance(
                    stance_name,
                    &surface(&object(&[row("baseline", &[])]), "{}", &[]),
                )],
                &plain_policy(),
            )
        };
        let pea = letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface(
                    "{}",
                    &object(&[row("x-height", &[("unjoined", "\"safe\"")])]),
                    &[],
                ),
            )],
            &plain_policy(),
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(&object(&[row("x-height", &[])]), "{}", &[]),
            )],
            &fixtures::policy(&[(
                "extend",
                &fixtures::seq(&[&pointed_record(
                    "extend",
                    "qsTea",
                    0,
                    &[
                        ("entry", "\"x-height\""),
                        ("by", "1"),
                        ("when", &fixtures::when(&[("right", &chain)])),
                    ],
                )]),
            )]),
        );
        spec_of(&[
            pea,
            tea,
            entering("qsMay", "base"),
            entering("qsIt", "base"),
        ])
    }

    #[test]
    fn an_adjustment_reads_two_raw_slots_and_never_the_deeper_window() {
        let deep_window = |index: &SpecIndex| {
            let it = letter_token(index, "qsIt");
            Slots::new(letter_token(index, "qsMay"), it, it, EDGE)
        };

        let index = deep_adjustment_spec(2);
        let mut engine = Engine::new(&index, no_features());
        let trace = engine
            .transition_trace(
                &committed_left(&index, 0),
                letter_token(&index, "qsTea"),
                deep_window(&index),
            )
            .expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.adjustments,
            [AdjustmentToken::Extend(Side::Entry, 1)],
            "a chain reaching only the follower and the slot past it decides inside the commit's window"
        );

        let index = deep_adjustment_spec(3);
        let mut engine = Engine::new(&index, no_features());
        let trace = engine
            .transition_trace(
                &committed_left(&index, 0),
                letter_token(&index, "qsTea"),
                deep_window(&index),
            )
            .expect("the fixture settles");
        assert!(
            trace.settled.cell.adjustments.is_empty(),
            "the third slot is UNKNOWN to the commit however the real window reads, so the record never fires definitively"
        );
    }

    /// The issue-28 shape, as in `engine/pipeline/fixtures.py`'s `prospect_spec`. `qsPea` exits at both heights and prefers the x-height as a yielding tie-break. `qsTea` enters at both heights, has no exit when entered at the x-height, and prefers to decline its baseline exit before qsMay·qsIt. An entered `qsMay` has no exit, so `qsTea` joining `qsMay` prevents the qsMay·qsIt join, and `qsTea` declining allows it. The candidacy estimate therefore scores `qsPea`'s baseline exit as if `qsTea`'s onward join will happen, and the simulated prospect sees `qsTea` decline it one position later.
    fn prospect_spec() -> SpecIndex {
        let safe = |height: &str| row(height, &[("unjoined", "\"safe\"")]);
        let pea = letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface("{}", &object(&[safe("x-height"), safe("baseline")]), &[]),
            )],
            &fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record(
                    "prefer",
                    "qsPea",
                    0,
                    &[
                        ("cell", &fixtures::map(&[("exit", "\"x-height\"")])),
                        ("over", &fixtures::map(&[("exit", "\"baseline\"")])),
                    ],
                )]),
            )]),
        );
        let toward_may_then_it = fixtures::condition(&[
            ("family", &fixtures::names(&["qsMay"])),
            (
                "then",
                &fixtures::condition(&[("family", &fixtures::names(&["qsIt"]))]),
            ),
        ]);
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(
                    &object(&[row("x-height", &[]), row("baseline", &[])]),
                    &object(&[safe("baseline")]),
                    &[(
                        "pairings",
                        r#"{"never":[{"entry":"x-height","exit":"baseline"}],"only":null}"#,
                    )],
                ),
            )],
            &fixtures::policy(&[(
                "prefer",
                &fixtures::seq(&[&pointed_record(
                    "prefer",
                    "qsTea",
                    0,
                    &[
                        ("when", &fixtures::when(&[("right", &toward_may_then_it)])),
                        ("cell", &fixtures::map(&[("exit", "\"none\"")])),
                        ("over", &fixtures::map(&[("exit", "\"baseline\"")])),
                    ],
                )]),
            )]),
        );
        let may = letter(
            "qsMay",
            &[stance(
                "base",
                &surface(
                    &object(&[row("baseline", &[])]),
                    &object(&[safe("baseline")]),
                    &[(
                        "pairings",
                        r#"{"never":[{"entry":"baseline","exit":"baseline"}],"only":null}"#,
                    )],
                ),
            )],
            &plain_policy(),
        );
        let it = letter(
            "qsIt",
            &[stance(
                "base",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may, it])
    }

    #[test]
    fn the_simulated_prospect_sees_the_follower_yield_the_join_the_estimate_promised() {
        let index = prospect_spec();
        let slots = Slots::new(
            letter_token(&index, "qsTea"),
            letter_token(&index, "qsMay"),
            letter_token(&index, "qsIt"),
            EDGE,
        );
        let candidacy = EngineModes {
            simulated_prospect: false,
            ..EngineModes::default()
        };

        let mut estimating = Engine::with_modes(&index, no_features(), candidacy);
        let trace = settle_pea(&mut estimating, slots).expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&index, "baseline")),
            "the estimate scores the baseline exit as if qsTea's onward join will happen"
        );
        assert_eq!(trace.decided_stage, DecidedStage::JoinCount);

        let mut simulating = Engine::new(&index, no_features());
        let trace = settle_pea(&mut simulating, slots).expect("the fixture settles");
        assert_eq!(
            trace.settled.cell.exit,
            Some(fixtures::sym(&index, "x-height")),
            "the simulated term sees qsTea yield that join, so the two exits tie and the prefer decides"
        );
        assert_eq!(trace.decided_stage, DecidedStage::YieldingPrefer);
        assert_eq!(simulating.simulated_prospect_fallbacks(), 0);
    }

    #[test]
    fn the_prospect_bottoms_out_at_the_window_edge_where_both_modes_agree() {
        let index = prospect_spec();
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);
        let mut estimating = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                simulated_prospect: false,
                ..EngineModes::default()
            },
        );
        let mut simulating = Engine::new(&index, no_features());
        let estimated = settle_pea(&mut estimating, slots).expect("the fixture settles");
        let simulated = settle_pea(&mut simulating, slots).expect("the fixture settles");
        assert_eq!(estimated, simulated);
        assert_eq!(
            estimated
                .ranking()
                .ranked
                .iter()
                .map(|entry| entry.prospect)
                .collect::<Vec<_>>(),
            [0, 0, 0],
            "a non-letter second slot is as unknowable as it looks, in either mode"
        );
    }

    /// A window in which the follower's replayed settlement raises. `qsTea` exits toward `qsPea`, whose two entry-only stances tie at every score and whose two prefer records each demand one of them. The simulated prospect's settlement of `qsPea` is therefore E-AMBIGUOUS, although `qsTea`'s own window settles. The live alphabet reaches the fallback this way too: qsEight's `policy.prefer[0]` and `policy.prefer[1]` have disjoint match sets but both apply in a replayed ·Eight·Tea·It whose next slot is unknown, so the replay raises E-AMBIGUOUS.
    fn raising_follower_spec() -> SpecIndex {
        let conflicting = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[
                &pointed_record("prefer", "qsPea", 0, &[("stance", "\"stroke\"")]),
                &pointed_record("prefer", "qsPea", 1, &[("stance", "\"flourish\"")]),
            ]),
        )]);
        let entries = || object(&[row("baseline", &[])]);
        let pea = letter(
            "qsPea",
            &[
                stance("stroke", &surface(&entries(), "{}", &[])),
                stance("flourish", &surface(&entries(), "{}", &[])),
            ],
            &conflicting,
        );
        let tea = letter(
            "qsTea",
            &[stance(
                "hook",
                &surface(
                    "{}",
                    &object(&[row("baseline", &[("unjoined", "\"safe\"")])]),
                    &[],
                ),
            )],
            &plain_policy(),
        );
        let may = letter(
            "qsMay",
            &[stance(
                "base",
                &surface(&object(&[row("baseline", &[])]), "{}", &[]),
            )],
            &plain_policy(),
        );
        spec_of(&[pea, tea, may])
    }

    #[test]
    fn a_counterfactual_cascade_that_raises_falls_back_to_the_candidacy_estimate() {
        let index = raising_follower_spec();
        let token = letter_token(&index, "qsTea");
        let slots = Slots::pair(letter_token(&index, "qsPea"), letter_token(&index, "qsMay"));
        let edge = LeftContext::boundary(TokenKind::Edge);
        let baseline = fixtures::sym(&index, "baseline");

        let mut simulating = Engine::new(&index, no_features());
        let trace = simulating
            .transition_trace(&edge, token, slots)
            .expect("the window qsTea settles is not the window that raised");
        assert_eq!(trace.settled.junction, Some(baseline));
        assert_eq!(trace.decided_stage, DecidedStage::JoinCount);
        assert_eq!(
            simulating.simulated_prospect_fallbacks(),
            2,
            "both of qsTea's candidates opened a cascade that raised, and both fell back"
        );
        assert!(
            !simulating.replay_errors_discarded,
            "each replay put the flag back as it returned"
        );

        let mut estimating = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                simulated_prospect: false,
                ..EngineModes::default()
            },
        );
        let estimated = estimating
            .transition_trace(&edge, token, slots)
            .expect("the estimate never opens a cascade at all");
        assert_eq!(estimated, trace, "the fallback is the estimate, exactly");
        assert_eq!(estimating.simulated_prospect_fallbacks(), 0);
    }

    /// A prospect memo key is eighteen bytes: the simulated key's slots are ordinals beside one packed word of kinds.
    #[test]
    fn a_memoized_prospect_is_eight_bytes_under_an_eighteen_byte_key() {
        assert_eq!(std::mem::size_of::<ProspectKey>(), 18);
        assert_eq!(std::mem::size_of::<(i8, DeltaId)>(), 8);
    }

    /// Under a trace memo, when the follower's replayed settlement succeeds, the trace memo keeps the follower's window and the prospect memo keeps no entry. A second window asking the same prospects reads them through the trace memo and journals the same delta as the first. When the replayed settlement raises, the prospect memo keeps the fallback estimate, and the second window's asks hit that entry instead of settling the follower again.
    #[test]
    fn a_prospect_keeps_its_entry_only_where_its_cascade_raised() {
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let edge = LeftContext::boundary(TokenKind::Edge);
        let space = LeftContext::boundary(TokenKind::Space);

        let index = prospect_spec();
        let token = letter_token(&index, "qsPea");
        let slots = Slots::new(
            letter_token(&index, "qsTea"),
            letter_token(&index, "qsMay"),
            letter_token(&index, "qsIt"),
            EDGE,
        );
        let mut settling = Engine::with_modes(&index, no_features(), modes);
        settling
            .transition_trace(&edge, token, slots)
            .expect("the fixture settles");
        assert_eq!(settling.simulated_prospect_fallbacks(), 0);
        assert!(
            settling.prospect_cache.is_empty(),
            "every cascade settled, so every prospect is the trace memo's to answer"
        );
        let windows = settling
            .trace_cache
            .as_ref()
            .expect("trace-memo memoizes")
            .entries
            .len();
        settling
            .transition_trace(&space, token, slots)
            .expect("the fixture settles");
        assert!(settling.prospect_cache.is_empty());
        assert_eq!(
            settling
                .trace_cache
                .as_ref()
                .expect("trace-memo memoizes")
                .entries
                .len(),
            windows + 1,
            "the second window added itself and nothing else: its prospects were read off windows already there"
        );
        assert_eq!(
            settling.trace_delta(&edge, token, slots),
            settling.trace_delta(&space, token, slots),
            "a prospect read through the trace memo replays what its own entry would have"
        );

        let index = raising_follower_spec();
        let token = letter_token(&index, "qsTea");
        let slots = Slots::pair(letter_token(&index, "qsPea"), letter_token(&index, "qsMay"));
        let mut raising = Engine::with_modes(&index, no_features(), modes);
        raising
            .transition_trace(&edge, token, slots)
            .expect("the window qsTea settles is not the window that raised");
        assert_eq!(raising.simulated_prospect_fallbacks(), 2);
        assert_eq!(
            raising.prospect_cache.len(),
            2,
            "both cascades raised, and a raising window is the one the trace memo cannot hold"
        );
        raising
            .transition_trace(&space, token, slots)
            .expect("the window qsTea settles is not the window that raised");
        assert_eq!(
            raising.simulated_prospect_fallbacks(),
            2,
            "the second window's asks hit the memo instead of re-running the cascade that raised"
        );
        assert_eq!(
            raising.trace_delta(&edge, token, slots),
            raising.trace_delta(&space, token, slots)
        );
    }

    /// Without a trace memo, or in candidacy mode, no trace memo entry can answer the next ask, so the prospect memo keeps every ask. Outside trace-memo mode each entry holds the id of the empty delta, because nothing was journaled.
    #[test]
    fn a_prospect_with_no_trace_memo_behind_it_is_memoized_however_it_was_answered() {
        let index = prospect_spec();
        let slots = Slots::new(
            letter_token(&index, "qsTea"),
            letter_token(&index, "qsMay"),
            letter_token(&index, "qsIt"),
            EDGE,
        );
        let mut simulating = Engine::new(&index, no_features());
        settle_pea(&mut simulating, slots).expect("the fixture settles");
        assert!(!simulating.prospect_cache.is_empty());
        assert!(
            simulating
                .prospect_cache
                .values()
                .all(|&(_, id, _)| simulating.deltas.get(id).is_empty())
        );
        let mut estimating = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                simulated_prospect: false,
                ..EngineModes::default()
            },
        );
        settle_pea(&mut estimating, slots).expect("the fixture settles");
        assert!(
            !estimating.prospect_cache.is_empty(),
            "the estimate runs no cascade, so no trace memo could answer its next ask"
        );
    }

    /// The ranking asks each surviving candidate's prospect once: a shared memo that holds every follower window but not the ranked window itself supplies one window per ranked candidate. The memo is packed a record a block and read through a cache of two blocks, so its filter answers the ranked window absent and each follower's get searches the fences and decodes its block, the third evicting one.
    #[test]
    fn the_ranking_asks_each_candidates_prospect_once() {
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let edge = LeftContext::boundary(TokenKind::Edge);
        let index = prospect_spec();
        let token = letter_token(&index, "qsPea");
        let slots = Slots::new(
            letter_token(&index, "qsTea"),
            letter_token(&index, "qsMay"),
            letter_token(&index, "qsIt"),
            EDGE,
        );
        let mut source = Engine::with_modes(&index, no_features(), modes);
        source
            .transition_trace(&edge, token, slots)
            .expect("the fixture settles");
        let ranked_key = Engine::trace_key(&edge, token.letter_ordinal(), slots);
        let mut memo = source
            .take_memo(SnapshotPacking::default())
            .expect("the records pack")
            .expect("the source journals");
        let kept: Vec<_> = memo
            .entries
            .records()
            .into_iter()
            .filter(|(key, _)| *key != ranked_key)
            .collect();
        memo.entries = SnapshotEntries::pack(kept, SnapshotPacking::for_test(1, true, 64))
            .expect("the records pack");
        let mut engine = Engine::with_modes(&index, no_features(), modes);
        engine.attach_shared_memos(
            vec![SharedMemo {
                memo: std::sync::Arc::new(memo),
                excluded: crate::memo::Exclusion::none(),
            }],
            2,
        );
        let trace = engine
            .transition_trace(&edge, token, slots)
            .expect("the fixture settles");
        let ranked = trace.ranking().ranked.len();
        assert!(ranked > 1, "the fixture ranks several candidates");
        assert_eq!(engine.shared_memo_hits(), ranked as u64);
        let [gets, filtered, _, decoded] = engine.shared_memo_stores()[0].counts();
        assert_eq!(gets, ranked as u64 + 1);
        assert_eq!(filtered, 1, "the filter answers the ranked window absent");
        assert!(
            decoded > 2,
            "each follower's block is decoded, one evicted: {decoded}"
        );
    }

    #[test]
    fn a_raising_window_is_never_memoized_and_leaves_no_capture_open() {
        let pea_policy = fixtures::policy(&[(
            "prefer",
            &fixtures::seq(&[
                &pointed_record("prefer", "qsPea", 0, &[("stance", "\"stroke\"")]),
                &pointed_record("prefer", "qsPea", 1, &[("stance", "\"flourish\"")]),
            ]),
        )]);
        let index = ranking_spec(&pea_policy, &plain_policy());
        let mut engine = Engine::with_modes(
            &index,
            no_features(),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let slots = Slots::pair(letter_token(&index, "qsTea"), letter_token(&index, "qsMay"));
        let first = settle_pea(&mut engine, slots).expect_err("the window is ambiguous");
        assert!(engine.capture_starts.is_empty());
        assert!(
            engine
                .fired_log
                .as_ref()
                .expect("trace-memo journals")
                .is_empty(),
            "the aborted capture was the outermost one, so the journal emptied"
        );
        let key = Engine::trace_key(
            &LeftContext::boundary(TokenKind::Edge),
            fixtures::letter(&index, "qsPea").letter_ordinal(),
            slots,
        );
        assert!(
            !engine
                .trace_cache
                .as_ref()
                .expect("trace-memo memoizes")
                .entries
                .contains_key(&key),
            "the raising window itself is not cached, though the simulated windows it opened are"
        );
        assert!(
            engine
                .trace_cache
                .as_ref()
                .is_none_or(|memo| !memo.entries.contains_key(&key))
        );
        let again = settle_pea(&mut engine, slots).expect_err("the window is still ambiguous");
        assert_eq!(first, again);
    }

    #[test]
    fn a_warm_trace_replays_exactly_what_a_cold_one_fired() {
        let index = firing_spec();
        let modes = EngineModes {
            trace_memo: true,
            ..EngineModes::default()
        };
        let ss03 = fixtures::sym(&index, "ss03");
        let left = settled_left(&index, "qsTea", "plain", Some("baseline"));
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsTea"), EDGE);

        let mut cold = Engine::with_modes(&index, [ss03], modes);
        let first = cold
            .transition_trace(&left, token, slots)
            .expect("the fixture settles");
        let cold_delta: Vec<Pointer> = cold
            .trace_delta(&left, token, slots)
            .expect("the window was traced")
            .to_vec();
        assert_eq!(
            cold_delta
                .iter()
                .map(|pointer| pointer.text(&index))
                .collect::<Vec<_>>(),
            [
                "qsPea.yaml:stances.half.entries.baseline",
                "qsPea.yaml:stances.half.unlocks[0]",
                "qsPea.yaml:stances.half.exits.baseline",
                "qsPea.yaml:stances.half.unlocks[1]",
            ]
        );

        let mut warm = Engine::with_modes(&index, [ss03], modes);
        warm.transition_trace(&left, token, slots)
            .expect("the fixture settles");
        warm.begin_capture();
        let again = warm
            .transition_trace(&left, token, slots)
            .expect("the fixture settles");
        assert_eq!(again, first);
        let closed = warm.end_capture();
        assert_eq!(
            warm.deltas.get(closed.delta),
            cold_delta.as_slice(),
            "the hit replayed the cold delta into the open capture"
        );
        assert_eq!(warm.fired(), cold.fired());
        assert_eq!(
            warm.trace_delta(&left, token, slots)
                .map(<[Pointer]>::to_vec),
            Some(cold_delta),
            "the memo's delta is order-independent, so a hit fires what the computation did"
        );
    }

    #[test]
    fn a_left_that_committed_a_junction_nothing_accepts_is_an_unaccepted_exit() {
        let index = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let error = engine
            .transition_trace(
                &committed_left(&index, 0),
                letter_token(&index, "qsMay"),
                Slots::pair(EDGE, EDGE),
            )
            .expect_err("qsMay enters at the baseline alone");
        assert_eq!(error.kind(), SettleErrorKind::UnacceptedExit);
        assert_eq!(
            error.message(),
            "E-UNACCEPTED-EXIT: qsPea.stroke.ex-y5 committed an exit at x-height but qsMay has no acceptor cell (the lookahead closure should have prevented this commitment)"
        );
    }

    /// `qsPea` exits at the x-height into `qsIt`, which takes that join before `qsTea` or not by what comes after `qsTea`: `it` is `qsIt`'s surface and `tea` is `qsTea`'s policy. With `stands_down`, `qsPea` has the prefer the message asks for, whose `then:` chain ends in that condition.
    fn second_letter_spec(it: &str, tea: &str, stands_down: Option<&str>) -> SpecIndex {
        let row_at = |height: &str| object(&[row(height, &[("unjoined", "\"safe\"")])]);
        let prefer = |last: &str| {
            let tea =
                fixtures::condition(&[("family", &fixtures::names(&["qsTea"])), ("then", last)]);
            let it =
                fixtures::condition(&[("family", &fixtures::names(&["qsIt"])), ("then", &tea)]);
            pointed_record(
                "prefer",
                "qsPea",
                0,
                &[
                    ("mode", "\"absolute\""),
                    ("cell", r#"{"exit":"none"}"#),
                    ("over", r#"{"exit":"x-height"}"#),
                    ("when", &fixtures::when(&[("right", &it)])),
                ],
            )
        };
        let policy = stands_down.map_or_else(plain_policy, |last| {
            fixtures::policy(&[("prefer", &fixtures::seq(&[&prefer(last)]))])
        });
        spec_of(&[
            letter(
                "qsPea",
                &[stance("stroke", &surface("{}", &row_at("x-height"), &[]))],
                &policy,
            ),
            letter("qsIt", &[stance("solo", it)], &plain_policy()),
            letter(
                "qsTea",
                &[stance("hook", &surface(&row_at("baseline"), "{}", &[]))],
                tea,
            ),
            letter(
                "qsMay",
                &[stance("base", &surface("{}", "{}", &[]))],
                &plain_policy(),
            ),
        ])
    }

    /// Settles `text` one letter at a time under `ss03` where the spec has it, each letter after the one before it as that settled, and returns every letter's junction.
    fn junctions_of(index: &SpecIndex, text: &[&str]) -> Result<Vec<Option<Sym>>, SettleError> {
        let mut engine = Engine::with_modes(
            index,
            index.sym_of("ss03"),
            EngineModes {
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        let at = |position: usize| {
            text.get(position)
                .map_or(EDGE, |name| letter_token(index, name))
        };
        let mut left = LeftContext::boundary(TokenKind::Edge);
        let mut junctions = Vec::new();
        for position in 0..text.len() {
            let slots = Slots::new(
                at(position + 1),
                at(position + 2),
                at(position + 3),
                at(position + 4),
            );
            let settled = engine.transition_trace(&left, at(position), slots)?.settled;
            junctions.push(settled.junction);
            left = LeftContext::letter(index, settled);
        }
        Ok(junctions)
    }

    /// Each way the second letter past a rune can close the entry the letter before it committed to: an entry unlock's `then:`, a pairing unlock's, an exit unlock's on a stance that takes the entry only with an exit, and the next rune's refusal under such a stance. The message names the two letters, or the end of the text where that is what rules the join out, and the prefer it asks for settles the window with no join.
    #[test]
    fn an_exit_the_second_letter_closes_names_that_letter_and_the_prefer_that_settles_it() {
        let family = |name: &str| fixtures::condition(&[("family", &fixtures::names(&[name]))]);
        let except = |name: &str| {
            fixtures::condition(&[("except_", &fixtures::seq(&[family(name).as_str()]))])
        };
        let unlock = |capability: &str| {
            let right = fixtures::condition(&[
                ("family", &fixtures::names(&["qsTea"])),
                ("then", &family("qsMay")),
            ]);
            let when = fixtures::when(&[("right", &right)]);
            let field = |name: &str| match capability.strip_prefix(name) {
                Some(value) => value.trim_start_matches(':').to_owned(),
                None => "null".to_owned(),
            };
            fixtures::seq(&[&format!(
                r#"{{"feature":"ss03","entry":{},"exit":{},"pairing":{},"when":{when},"why":null,"provenance":["qsIt.yaml","stances.solo.unlocks[0]"]}}"#,
                field("entry"),
                field("exit"),
                field("pairing"),
            )])
        };
        let high = object(&[row("x-height", &[])]);
        let low = object(&[row("baseline", &[("unjoined", "\"safe\"")])]);
        let needs_exit = r#"{"never":[{"entry":"x-height","exit":"none"}],"only":null}"#;
        let refusal = fixtures::policy(&[(
            "refuse",
            &fixtures::seq(&[&pointed_record(
                "refuse",
                "qsTea",
                0,
                &[
                    ("entry", "\"baseline\""),
                    ("when", &fixtures::when(&[("right", &family("qsMay"))])),
                ],
            )]),
        )]);
        let unlocked = [
            surface("{}", "{}", &[("unlocks", &unlock("entry:\"x-height\""))]),
            surface(
                &high,
                "{}",
                &[
                    ("pairings", needs_exit),
                    (
                        "unlocks",
                        &unlock(r#"pairing:{"entry":"x-height","exit":"none"}"#),
                    ),
                ],
            ),
            surface(
                &high,
                "{}",
                &[
                    ("pairings", needs_exit),
                    ("unlocks", &unlock("exit:\"baseline\"")),
                ],
            ),
        ];
        let exit_only = surface(&high, &low, &[("pairings", needs_exit)]);
        let shut = ["qsPea", "qsIt", "qsTea"];
        let open = ["qsPea", "qsIt", "qsTea", "qsMay"];
        let cases = unlocked
            .iter()
            .map(|it| {
                (
                    it.as_str(),
                    plain_policy(),
                    except("qsMay"),
                    &shut[..],
                    &open[..],
                    "the end of the text",
                )
            })
            .chain([(
                exit_only.as_str(),
                refusal,
                family("qsMay"),
                &open[..],
                &shut[..],
                "qsMay",
            )]);
        for (it, tea, last, refused, joined, second) in cases {
            let index = second_letter_spec(it, &tea, None);
            let x_height = Some(fixtures::sym(&index, "x-height"));
            let error = junctions_of(&index, refused).expect_err("qsIt cannot take the join");
            assert_eq!(error.kind(), SettleErrorKind::UnacceptedExit);
            assert_eq!(
                error.message(),
                format!(
                    "E-UNACCEPTED-EXIT: qsPea.stroke.ex-y5 joins qsIt at x-height, but no stance of qsIt takes that join when qsTea and then {second} come after it. qsPea makes the join because qsIt can take it before qsTea, and that check does not reach {second}, which rules it out. Either have qsPea stand down here, with a prefer whose mode: is absolute, for cell: {{exit: none}} over: {{exit: x-height}}, and whose right: reaches {second} through then:, or let qsIt take the join before qsTea whatever comes after that"
                )
            );
            assert_eq!(
                junctions_of(&index, joined).expect("it settles")[0],
                x_height
            );
            let index = second_letter_spec(it, &tea, Some(&last));
            assert_eq!(junctions_of(&index, refused).expect("it settles")[0], None);
            assert_eq!(
                junctions_of(&index, joined).expect("it settles")[0],
                x_height
            );
        }
    }

    /// Beneath a simulated prospect's replay, whose fallback reads no error, the same window raises the same kind with no text, and once the flag is down again it carries its whole message.
    #[test]
    fn an_unaccepted_exit_beneath_a_discarding_replay_carries_no_text() {
        let index = ranking_spec(&plain_policy(), &plain_policy());
        let mut engine = Engine::new(&index, no_features());
        let left = committed_left(&index, 0);
        let may = letter_token(&index, "qsMay");
        engine.replay_errors_discarded = true;
        let error = engine
            .transition_trace(&left, may, Slots::pair(EDGE, EDGE))
            .expect_err("qsMay enters at the baseline alone");
        assert_eq!(error.kind(), SettleErrorKind::UnacceptedExit);
        assert_eq!(error.message(), "");
        engine.replay_errors_discarded = false;
        let error = engine
            .transition_trace(&left, may, Slots::pair(EDGE, EDGE))
            .expect_err("qsMay enters at the baseline alone");
        assert_eq!(
            error.message(),
            "E-UNACCEPTED-EXIT: qsPea.stroke.ex-y5 committed an exit at x-height but qsMay has no acceptor cell (the lookahead closure should have prevented this commitment)"
        );
    }

    /// A trace-memo engine outside explain mode reads a window's eliminations where the candidate memo's pool holds them, an engine without a memo has them written into its own list, and an explain engine copies them for its ranking: each notes the same refusal. A settled-only trace of the same window settles it the same way and fires the same records, with no notes and no ranking.
    #[test]
    fn every_way_of_reading_the_eliminations_notes_the_same_refusal() {
        let index = refusal_spec();
        let edge = LeftContext::boundary(TokenKind::Edge);
        let token = letter_token(&index, "qsPea");
        let slots = Slots::pair(letter_token(&index, "qsIt"), EDGE);
        for (trace_memo, explain_ranking) in
            [(true, false), (false, false), (true, true), (false, true)]
        {
            let modes = EngineModes {
                trace_memo,
                explain_ranking,
                ..EngineModes::default()
            };
            let context = format!("trace memo {trace_memo}, explain {explain_ranking}");
            let mut engine = Engine::with_modes(&index, no_features(), modes);
            let trace = engine
                .transition_trace(&edge, token, slots)
                .expect("the fixture settles");
            assert_eq!(trace.notes, ["qsPea.yaml:policy.refuse[0]"], "{context}");
            assert_eq!(
                trace
                    .ranking
                    .as_ref()
                    .map(|ranking| ranking.eliminations.len()),
                explain_ranking.then_some(1),
                "{context}"
            );

            let mut settled_only = Engine::with_modes(&index, no_features(), modes);
            let bare = settled_only
                .transition_trace_uncached(&edge, token, TraceKept::SettledOnly, slots)
                .expect("the fixture settles");
            assert_eq!(bare.settled, trace.settled, "{context}");
            assert_eq!(bare.prospect, trace.prospect, "{context}");
            assert_eq!(bare.decided_stage, trace.decided_stage, "{context}");
            assert!(bare.notes.is_empty(), "{context}");
            assert!(bare.ranking.is_none(), "{context}");
            assert_eq!(settled_only.fired(), engine.fired(), "{context}");
        }
    }

    #[test]
    fn a_window_with_no_candidates_and_an_unmodeled_input_raise_settle_errors() {
        let index = spec_of(&[letter(
            "qsPea",
            &[stance(
                "stroke",
                &surface("{}", "{}", &[("require", &fixtures::names(&["entry"]))]),
            )],
            &plain_policy(),
        )]);
        let mut engine = Engine::new(&index, no_features());
        let error = settle_pea(&mut engine, Slots::pair(EDGE, EDGE))
            .expect_err("the only stance requires an entry the run edge cannot give it");
        assert_eq!(error.kind(), SettleErrorKind::NoCandidate);
        assert_eq!(
            error.message(),
            "qsPea has no candidate cells at all in this window"
        );

        let error = engine
            .transition_trace(
                &LeftContext::boundary(TokenKind::Edge),
                letter_token(&index, "qsIt"),
                Slots::pair(EDGE, EDGE),
            )
            .expect_err("the registry knows qsIt, but this spec does not model it");
        assert_eq!(error.kind(), SettleErrorKind::Plain);
        assert_eq!(error.message(), "qsIt is not a modeled rune");
    }
}
