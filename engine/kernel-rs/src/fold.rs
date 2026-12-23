//! The table build's fold, run in the crate on the product the worklist just produced: the class-grain rows expanded to label grain, the prospect-divergence flag pass over that expansion, the per-input rule fold ([`crate::rulefold`]), the join fold, and the assertions the build checks its tables against.
//!
//! This is the only implementation of the fold. `engine/pipeline/table.py` keeps the data model, the artifact readers and the digests. Three independent checks cover the fold. A refactor of it is checked by byte identity of the artifacts [`crate::artifacts`] writes against a build from before the change, which catches a change in rule order, the shipped GSUB order. `engine/test_table.py` replays these rules against these rows on the mini fixture with its own first-match-wins implementation. `gate:conform` shapes the compiled font with HarfBuzz on every cycle and compares the result with this crate's per-window settlement.
//!
//! Expansion is where the fold's memory goes, because a class row expands to its full member product at right3 × right4. An expanded row ([`FoldRow`]) therefore holds only the index of its class row, its two deep labels as ids in the product's label pool, and its joint flag. Everything else about it (the input, the left, the two near slots, the outcome, the settled cells, the prospect and the provenance) is read from the class row through that index, which keeps the fold's working set small beside the enumeration's.
//!
//! Expansion order is `table.Window.key` order, reached without a global sort. The product's rows are already in key order, so rows sharing an (input, left, right1, right2) prefix are contiguous, and sorting each such run by its two deep labels leaves the whole vector in key order. The per-run sort is stable, so rows that tie on the full key keep their class-row order.
//!
//! A build of several configurations runs the same steps through [`Prepared`]: the expansion, the prospect pass and the row chains once, then the rule fold, again for each input that takes in windows another configuration keeps live ([`crate::crossconfig`]), then the checks and the certificates over the configuration's own rows and the imported ones ([`Prepared::finish`]). From its first rule fold on the product is parked ([`Parked`]): its class rows coded against the previous row in blocks, one joint bit a label-grain row and its row chains as stretches, so that every configuration's product waits compact beside the deltas still enumerating, and the exchange and the finish read that compact form in place, a block or an input at a time ([`ParkedLabelRows`], [`Parked::fold_inputs`], [`Parked::finish`]). An imported row reaches [`crate::rulefold`] through a [`MergedRows`] view beside the own rows; the prospect pass, the join fold, the reachable-cells check, the row chains, the windows and the digest read only the own rows.
//!
//! The replay that checks the outcome partition also records, for each rule, up to [`crate::certificate::ROW_CAP`] of the replayed rows that first-match it, preferring the rows with the shortest row chains. [`crate::certificate`] completes the chain of one of those rows into a string the rule first-matches at the row's own position. These certificates, one per rule, are written into the windows head beside the rules, and the witness stage settles each one to show that every rule is reachable.

use std::cell::RefCell;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};
use std::convert::Infallible;
use std::ops::Range;
use std::rc::Rc;
use std::time::{Duration, Instant};

use crate::certificate;
use crate::crossconfig::{ImportedRow, Imports, Spellings, TAG_SEPARATOR};
use crate::every_set::{self, LetterCombinations};
use crate::fanout::claim_positions;
use crate::fixpoint::deep_label;
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::options::WindowOptions;
use crate::rulefold::{RuleFold, rules_for_input};
use crate::stream::{
    FixpointProduct, Label, LabelPool, TransitionRow, cell_key, cell_key_repr, key_repr,
    python_repr, python_tuple,
};
use crate::types::{AdjustmentToken, CellId, NotesId, SettledId, Side};

type FoldReporter<'a> = dyn FnMut(&str, Duration) + 'a;

/// The label for a slot the window does not carry, `table.NA_LABEL`.
pub const NA_LABEL: &str = "#NA";

/// The lookahead class of a boundary-outcome rule, `table.BOUNDARY_LOOKAHEAD_CLASS`. Its order is fixed here and is not sorted. Where the boundaries settle apart, each of their rules carries the glyphs from its front up to the last one it answers ([`crate::rulefold`]), so `uni200C`, the first, is in every one.
pub const BOUNDARY_LOOKAHEAD_CLASS: [&str; 3] = ["uni200C", "space", "periodcentered"];

/// The ZWNJ's label, one of the three boundaries [`boundary_cells`] reads at a row's left slot and its first right slot.
pub const ZWNJ_LABEL: &str = "uni200C";

/// The namer dot's label, another of them. The third is the run edge, [`crate::fixpoint::EDGE_LABEL`].
pub const NAMER_DOT_LABEL: &str = "periodcentered";

/// Every label a window slot can carry that is not a letter, `table.BOUNDARYISH`. A deep-class id is never one.
pub fn boundaryish(label: &str) -> bool {
    matches!(
        label,
        "#EDGE" | "#NA" | "space" | "uni200C" | "periodcentered"
    )
}

/// The first right slot (2 to 5 in key order) a key leaves open after a letter, where `#NA` stands for every label; `None` when the key carries every slot up to a boundary or its end. A `#NA` after a boundary stands for nothing, since no window reads past a boundary.
pub fn open_slot(key: &[&str; 6]) -> Option<usize> {
    (2..=5).find(|&slot| key[slot] == NA_LABEL && (slot == 2 || !boundaryish(key[slot - 1])))
}

/// One ordered settlement rule, `table.Rule`: the input it rewrites, the four lookahead slots and the backtrack slot as positive classes or `None` for "unconstrained", the outcome, the authored pointers that produced it, and the joint flag.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rule {
    pub input_glyph: Rc<str>,
    pub backtrack: Option<Vec<Rc<str>>>,
    pub look1: Option<Vec<Rc<str>>>,
    pub look2: Option<Vec<Rc<str>>>,
    pub look3: Option<Vec<Rc<str>>>,
    pub look4: Option<Vec<Rc<str>>>,
    pub outcome: Rc<str>,
    pub provenance: Vec<String>,
    pub joint: bool,
}

/// The records a rule cites, by pointer. A rule can cite one that did not fire: a stance's exit row whose `toward:` keeps the stance out before some letter is why the letter takes another stance there, and it fires only where it lets a neighbor in.
fn cited_records(rule: &Rule) -> impl Iterator<Item = &str> {
    rule.provenance
        .iter()
        .flat_map(|note| note.split_whitespace())
        .filter(|word| word.contains(".yaml:"))
}

impl Rule {
    /// The five constrained slots in the order a replay tests them.
    fn slots(&self) -> [&Option<Vec<Rc<str>>>; 5] {
        [
            &self.backtrack,
            &self.look1,
            &self.look2,
            &self.look3,
            &self.look4,
        ]
    }
}

/// One join row, `table.JoinRow`: the two settled cells a junction joins, the height it joins at (or `break`), and the connector pixels the junction carries.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct JoinRow {
    pub left: Rc<str>,
    pub right: Rc<str>,
    pub junction: String,
    pub extension: i64,
}

#[derive(Debug)]
/// One configuration's decision table, `table.DecisionTable` as the fold produces it: the class-grain rows with the fold's joint flags, the ordered rules, and the head fields the windows artifact and its readers use.
///
/// The decision table keeps the product's label pool and settled-id outcome table, through which windows and digests resolve a row's six labels and its outcome. Settled records and provenance lists are needed only while folding, so they are not kept.
pub struct DecisionTable {
    pub config: String,
    pub transitions: Transitions,
    pub labels: LabelPool,
    pub outcomes: Vec<Label>,
    pub rules: Vec<Rule>,
    pub identity_guard_rules: i64,
    /// The pointers of the records that fired while the table was built ([`crate::engine::Engine::fired`]) and of those its rules cite.
    pub cited_provenance: Vec<String>,
    pub deep_classes: Vec<(String, Vec<String>)>,
    pub cells: Vec<CellId>,
    /// One certificate per rule, in rule order: a token stream of rune names and the three boundary glyph labels, which [`crate::certificate`] builds so the rule first-matches at its row's position. The windows head carries them beside the rules.
    pub certificates: Vec<Vec<String>>,
    /// The windows the table imported from other configurations ([`crate::crossconfig`]), in key order, each as its six labels, its outcome, and the token of the configuration it is live in. The windows head carries them.
    pub imports: Vec<[String; 8]>,
    /// The build's configurations in [`Spellings::rank`] order and each rule's [`crate::crossconfig::bucket`] in rule order: where the exchange expects the emitter to ship the rules, which the windows head carries for the emission to check (`fold` in engine/build-rs/src/emit_gsub.rs). Both are empty for a fold outside a table build.
    pub fold_order: Vec<String>,
    pub buckets: Vec<u8>,
    /// The cells that settle immediately before a ZWNJ and the cells that settle immediately after one, each sorted ([`boundary_cells`]). No join row crosses a boundary, so these are the only record of the pairs a ZWNJ separates, which the kern stage (`engine/pipeline/kern.py`) reads from the windows head as breaks.
    pub zwnj_before: Vec<String>,
    pub zwnj_after: Vec<String>,
    /// The same two sets beside the run edge. The font settles a letter beside a glyph it has no class for, a full stop or a bracket, as it settles one at the edge, so these are the cells such a glyph stands beside, and the kern stage reads them as its breaks with the non-letter glyphs it kerns.
    pub edge_before: Vec<String>,
    pub edge_after: Vec<String>,
    /// The same two sets beside the namer dot.
    pub namer_dot_before: Vec<String>,
    pub namer_dot_after: Vec<String>,
    /// For the table `every-set`, how many windows the enumeration passed over ([`FixpointProduct::passed_over`]), which the windows head carries as `passed_over`; `None` for a configuration.
    pub passed_over: Option<usize>,
}

impl DecisionTable {
    pub fn outcome(&self, row: &TransitionRow) -> &Rc<str> {
        self.labels.text(self.outcomes[row.settled.index()])
    }
}

/// A decision table's class-grain rows in key order: the coded blocks a fold parked them in ([`Parked`]), which a reader decodes a row at a time, or a plain vector, for a table built from one.
pub struct Transitions(Held);

enum Held {
    Rows(Vec<TransitionRow>),
    Parked(ParkedRows),
}

impl Transitions {
    pub fn len(&self) -> usize {
        match &self.0 {
            Held::Rows(rows) => rows.len(),
            Held::Parked(parked) => parked.rows,
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// The rows in key order.
    pub fn iter(&self) -> TransitionRows<'_> {
        TransitionRows(match &self.0 {
            Held::Rows(rows) => HeldRows::Rows(rows.iter()),
            Held::Parked(parked) => HeldRows::Parked(parked.iter()),
        })
    }
}

impl From<Vec<TransitionRow>> for Transitions {
    fn from(rows: Vec<TransitionRow>) -> Self {
        Self(Held::Rows(rows))
    }
}

impl std::fmt::Debug for Transitions {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(out, "Transitions({} rows)", self.len())
    }
}

impl<'a> IntoIterator for &'a Transitions {
    type Item = TransitionRow;
    type IntoIter = TransitionRows<'a>;

    fn into_iter(self) -> TransitionRows<'a> {
        self.iter()
    }
}

/// [`Transitions::iter`]'s rows.
pub struct TransitionRows<'a>(HeldRows<'a>);

enum HeldRows<'a> {
    Rows(std::slice::Iter<'a, TransitionRow>),
    Parked(ClassRows<'a>),
}

impl Iterator for TransitionRows<'_> {
    type Item = TransitionRow;

    fn next(&mut self) -> Option<TransitionRow> {
        match &mut self.0 {
            HeldRows::Rows(rows) => rows.next().copied(),
            HeldRows::Parked(rows) => rows.next(),
        }
    }
}

/// One configuration's join table, `table.JoinTable`.
#[derive(Debug)]
pub struct JoinTable {
    pub config: String,
    pub rows: Vec<JoinRow>,
}

/// What one configuration's fold produced: its two tables, and the lefts the reduced replay covered.
///
/// The lefts are returned so that a caller that perturbs the rules can re-run the replay the build ran and check whether the reduced replay still notices. A whole-table replay would check a different statement.
#[derive(Debug)]
pub struct Folded {
    pub decision: DecisionTable,
    pub joins: JoinTable,
    pub replay_lefts: ReplayLefts,
    /// How many threads the outcome-partition replay ran on.
    pub replay_threads: usize,
}

/// The lefts a first-match-wins replay has to cover, per input glyph.
pub type ReplayLefts = HashMap<Rc<str>, HashSet<Rc<str>>>;

/// One label-grain row: the index of the class row it expanded from, its two deep labels as ids in the product's label pool, and the joint flag the prospect pass sets. Everything else about the row is read from the class row. A configuration's expansion runs to tens of millions of rows and is held whole from the expansion until the product parks, so the row holds pool ids, not shared strings, and the flag takes the class row index's top bit: eight bytes, where a flag of its own would pad the row to twelve.
#[derive(Clone, Copy)]
pub struct FoldRow {
    /// The class row's index, with [`FoldRow::JOINT`] set on a joint row.
    packed: u32,
    pub right3: Label,
    pub right4: Label,
}

impl FoldRow {
    const JOINT: u32 = 1 << 31;

    /// How many class rows an expansion can name: the indexes the bits below the joint flag hold.
    pub const CLASS_ROWS: usize = Self::JOINT as usize;

    /// The row expanded from class row `class_row` at these deep labels. Panics on an index past [`FoldRow::CLASS_ROWS`].
    pub fn new(class_row: usize, right3: Label, right4: Label, joint: bool) -> Self {
        assert!(
            class_row < Self::CLASS_ROWS,
            "class row {class_row} is past the 2^31 class rows a label-grain row names"
        );
        Self {
            packed: class_row as u32 | if joint { Self::JOINT } else { 0 },
            right3,
            right4,
        }
    }

    /// The index of the class row this row expanded from.
    #[inline]
    pub fn class_row(&self) -> u32 {
        self.packed & !Self::JOINT
    }

    /// Whether the row is joint.
    #[inline]
    pub fn joint(&self) -> bool {
        self.packed & Self::JOINT != 0
    }

    /// Set or clear the joint flag.
    #[inline]
    pub fn set_joint(&mut self, joint: bool) {
        self.packed = self.class_row() | if joint { Self::JOINT } else { 0 };
    }
}

/// The label-grain stream the fold and the rule fold read: expanded rows that reference their product's class rows, label pool, outcomes and provenance. [`rules_for_input`] receives one input's slice.
#[derive(Clone, Copy)]
pub struct LabelRows<'a> {
    product: &'a FixpointProduct,
    transitions: &'a [TransitionRow],
    fold: &'a [FoldRow],
}

impl<'a> LabelRows<'a> {
    pub fn new(product: &'a FixpointProduct, fold: &'a [FoldRow]) -> Self {
        Self::over(product, &product.transitions, fold)
    }

    /// The expanded rows `fold` over the class rows `transitions`, which each names by its index there, read through `product`'s label pool, outcomes and provenance: the form for class rows the product itself does not hold, as a parked product's decoded input is ([`Parked::fold_inputs`]).
    pub(crate) fn over(
        product: &'a FixpointProduct,
        transitions: &'a [TransitionRow],
        fold: &'a [FoldRow],
    ) -> Self {
        Self {
            product,
            transitions,
            fold,
        }
    }

    /// The expanded rows `start..end`, over the same class rows.
    pub fn slice(&self, start: usize, end: usize) -> Self {
        Self {
            product: self.product,
            transitions: self.transitions,
            fold: &self.fold[start..end],
        }
    }

    #[inline]
    pub fn len(&self) -> usize {
        self.fold.len()
    }

    pub fn is_empty(&self) -> bool {
        self.fold.is_empty()
    }

    #[inline]
    pub fn base(&self, row: usize) -> &'a TransitionRow {
        &self.transitions[self.fold[row].class_row() as usize]
    }

    #[inline]
    pub fn input_glyph(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.base(row).input_glyph)
    }

    #[inline]
    pub fn left(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.base(row).left)
    }

    #[inline]
    pub fn right1(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.base(row).right1)
    }

    #[inline]
    pub fn right2(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.base(row).right2)
    }

    #[inline]
    pub fn right3(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.fold[row].right3)
    }

    #[inline]
    pub fn right4(&self, row: usize) -> &'a Rc<str> {
        self.product.labels.text(self.fold[row].right4)
    }

    #[inline]
    pub fn outcome(&self, row: usize) -> &'a Rc<str> {
        self.product.outcome(self.base(row))
    }

    /// The outcome's label id in the product's pool.
    #[inline]
    pub(crate) fn outcome_id(&self, row: usize) -> Label {
        self.product.outcomes[self.base(row).settled.index()]
    }

    #[inline]
    pub fn joint(&self, row: usize) -> bool {
        self.fold[row].joint()
    }

    pub fn provenance(&self, row: usize) -> &'a [String] {
        &self.product.notes[self.base(row).provenance.index()]
    }

    /// The six labels one row is keyed by, in `table.Window.key` order.
    #[inline]
    pub fn key(&self, row: usize) -> [&'a str; 6] {
        let base = self.base(row);
        [
            self.product.labels.text(base.input_glyph),
            self.product.labels.text(base.left),
            self.product.labels.text(base.right1),
            self.product.labels.text(base.right2),
            self.product.labels.text(self.fold[row].right3),
            self.product.labels.text(self.fold[row].right4),
        ]
    }

    /// The product whose label pool, outcomes and provenance the rows are read through.
    pub(crate) fn product(&self) -> &'a FixpointProduct {
        self.product
    }

    /// The class rows the expanded rows name by index.
    pub(crate) fn class_rows(&self) -> &'a [TransitionRow] {
        self.transitions
    }

    /// The index of the class row one expanded row came from.
    pub(crate) fn class_row(&self, row: usize) -> u32 {
        self.fold[row].class_row()
    }
}

/// What [`crate::rulefold`] reads of one input's rows: a view in `table.Window.key` order that gives each row's labels, outcome, joint flag and provenance. [`LabelRows`] is a configuration's own rows; [`MergedRows`] adds the rows another configuration keeps live that this one imports ([`crate::crossconfig`]).
pub trait RowSource: Copy {
    fn len(&self) -> usize;
    fn is_empty(&self) -> bool {
        self.len() == 0
    }
    fn left(&self, row: usize) -> &Rc<str>;
    fn right1(&self, row: usize) -> &Rc<str>;
    fn right2(&self, row: usize) -> &Rc<str>;
    fn right3(&self, row: usize) -> &Rc<str>;
    fn right4(&self, row: usize) -> &Rc<str>;
    fn outcome(&self, row: usize) -> &Rc<str>;
    fn joint(&self, row: usize) -> bool;
    fn provenance(&self, row: usize) -> &[String];
    /// Whether the row is one of this configuration's own rows rather than an imported one.
    fn own(&self, row: usize) -> bool;
}

impl RowSource for LabelRows<'_> {
    fn len(&self) -> usize {
        LabelRows::len(self)
    }
    fn left(&self, row: usize) -> &Rc<str> {
        LabelRows::left(self, row)
    }
    fn right1(&self, row: usize) -> &Rc<str> {
        LabelRows::right1(self, row)
    }
    fn right2(&self, row: usize) -> &Rc<str> {
        LabelRows::right2(self, row)
    }
    fn right3(&self, row: usize) -> &Rc<str> {
        LabelRows::right3(self, row)
    }
    fn right4(&self, row: usize) -> &Rc<str> {
        LabelRows::right4(self, row)
    }
    fn outcome(&self, row: usize) -> &Rc<str> {
        LabelRows::outcome(self, row)
    }
    fn joint(&self, row: usize) -> bool {
        LabelRows::joint(self, row)
    }
    fn provenance(&self, row: usize) -> &[String] {
        LabelRows::provenance(self, row)
    }
    fn own(&self, _row: usize) -> bool {
        true
    }
}

/// One configuration's own label-grain rows in `table.Window.key` order, as the exchange, the replay and the certificates read them: by row index, and by key through a search of the order. [`LabelRows`] holds the rows whole; [`ParkedLabelRows`] reads them from a parked product's blocks. A row's labels are ids of the one pool `pool` returns, and every text handed out lives as long as the product does, not as long as the reader.
pub trait KeyedRows<'a>: Copy {
    fn len(&self) -> usize;
    fn is_empty(&self) -> bool {
        self.len() == 0
    }
    fn pool(&self) -> &'a LabelPool;
    /// One row's six labels, in key order.
    fn ids(&self, row: usize) -> [Label; 6];
    fn key(&self, row: usize) -> [&'a str; 6] {
        self.pool().spelled(&self.ids(row))
    }
    fn input_glyph(&self, row: usize) -> &'a Rc<str>;
    fn left(&self, row: usize) -> &'a Rc<str>;
    fn outcome(&self, row: usize) -> &'a Rc<str>;
    fn joint(&self, row: usize) -> bool;
    fn provenance(&self, row: usize) -> &'a [String];
    /// The first row of `start..end` whose key's first `wanted.len()` labels are not below `wanted`, or `end`.
    fn lower_bound(&self, start: usize, end: usize, wanted: &[&str]) -> usize {
        search(start, end, |row| self.key(row)[..wanted.len()] < *wanted)
    }
    /// The first row of `start..end` whose key's first `wanted.len()` labels are above `wanted`, or `end`.
    fn upper_bound(&self, start: usize, end: usize, wanted: &[&str]) -> usize {
        search(start, end, |row| self.key(row)[..wanted.len()] <= *wanted)
    }
}

/// The first index of `low..high` for which `before` is false, or `high`; `before` holds for a prefix of the range.
pub(crate) fn search(mut low: usize, mut high: usize, before: impl Fn(usize) -> bool) -> usize {
    while low < high {
        let mid = low + (high - low) / 2;
        if before(mid) {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    low
}

impl<'a> KeyedRows<'a> for LabelRows<'a> {
    fn len(&self) -> usize {
        LabelRows::len(self)
    }
    fn pool(&self) -> &'a LabelPool {
        &self.product.labels
    }
    fn ids(&self, row: usize) -> [Label; 6] {
        let base = self.base(row);
        let deep = &self.fold[row];
        [
            base.input_glyph,
            base.left,
            base.right1,
            base.right2,
            deep.right3,
            deep.right4,
        ]
    }
    fn input_glyph(&self, row: usize) -> &'a Rc<str> {
        LabelRows::input_glyph(self, row)
    }
    fn left(&self, row: usize) -> &'a Rc<str> {
        LabelRows::left(self, row)
    }
    fn outcome(&self, row: usize) -> &'a Rc<str> {
        LabelRows::outcome(self, row)
    }
    fn joint(&self, row: usize) -> bool {
        LabelRows::joint(self, row)
    }
    fn provenance(&self, row: usize) -> &'a [String] {
        LabelRows::provenance(self, row)
    }
}

/// One row of a [`MergedRows`] view: an index into the configuration's own rows, or, with [`MergedRows::FOREIGN`] set, into its imported rows.
pub type RowRef = u32;

/// One input's own rows merged with the rows it imports, in `table.Window.key` order. No imported row has an own row's key, because [`crate::crossconfig::Imports`] drops a covered key instead of importing it.
#[derive(Clone, Copy)]
pub struct MergedRows<'a> {
    own: LabelRows<'a>,
    imported: &'a [ImportedRow],
    order: &'a [RowRef],
}

impl<'a> MergedRows<'a> {
    /// The flag that marks a [`RowRef`] as an imported row.
    pub const FOREIGN: RowRef = 1 << 31;

    /// Merges one input's own rows `own` with its imported rows `imported`, both in key order, into the reference list a [`MergedRows`] reads.
    pub fn order(own: &LabelRows<'_>, imported: &[ImportedRow]) -> Vec<RowRef> {
        let mut order: Vec<RowRef> = Vec::with_capacity(own.len() + imported.len());
        let (mut at, mut next) = (0usize, 0usize);
        while at < own.len() || next < imported.len() {
            let take_own = next >= imported.len()
                || (at < own.len() && own.key(at) < imported[next].key_text());
            if take_own {
                order.push(at as RowRef);
                at += 1;
            } else {
                order.push(next as RowRef | Self::FOREIGN);
                next += 1;
            }
        }
        order
    }

    pub fn new(own: LabelRows<'a>, imported: &'a [ImportedRow], order: &'a [RowRef]) -> Self {
        Self {
            own,
            imported,
            order,
        }
    }

    fn resolve(&self, row: usize) -> Result<usize, &'a ImportedRow> {
        let reference = self.order[row];
        if reference & Self::FOREIGN == 0 {
            Ok(reference as usize)
        } else {
            Err(&self.imported[(reference & !Self::FOREIGN) as usize])
        }
    }
}

impl RowSource for MergedRows<'_> {
    fn len(&self) -> usize {
        self.order.len()
    }
    fn left(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.left(own),
            Err(imported) => &imported.key[1],
        }
    }
    fn right1(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.right1(own),
            Err(imported) => &imported.key[2],
        }
    }
    fn right2(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.right2(own),
            Err(imported) => &imported.key[3],
        }
    }
    fn right3(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.right3(own),
            Err(imported) => &imported.key[4],
        }
    }
    fn right4(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.right4(own),
            Err(imported) => &imported.key[5],
        }
    }
    fn outcome(&self, row: usize) -> &Rc<str> {
        match self.resolve(row) {
            Ok(own) => self.own.outcome(own),
            Err(imported) => &imported.outcome,
        }
    }
    fn joint(&self, row: usize) -> bool {
        match self.resolve(row) {
            Ok(own) => self.own.joint(own),
            Err(imported) => imported.joint,
        }
    }
    fn provenance(&self, row: usize) -> &[String] {
        match self.resolve(row) {
            Ok(own) => self.own.provenance(own),
            Err(imported) => &imported.provenance,
        }
    }
    fn own(&self, row: usize) -> bool {
        self.resolve(row).is_ok()
    }
}

/// [`fold_with`] over a fresh [`WindowOptions`], for a caller that has none.
pub fn fold_product(index: &SpecIndex, product: FixpointProduct) -> Result<Folded, String> {
    let mut options = WindowOptions::new(index).map_err(|error| error.to_string())?;
    fold_with(index, product, &mut options)
}

/// One configuration's two tables, folded from the product the worklist produced and nothing else. The steps run in this order: the key-order check, the expansion and the prospect pass, the row-chain search, the rule fold, the parking, the reachable-cells cross-check, the join fold, the reduced first-match-wins replay, and last the certificates. Each check returns an error where its invariant does not hold. A build of several configurations runs the same steps through [`Prepared`] and [`Parked`], with the rows the others keep live imported between the rule fold and the rest ([`crate::crossconfig`]).
///
/// `options` is the enumeration's own, so the certificates read the formation guard's verdicts from the memo the worklist already filled instead of sweeping them again.
pub fn fold_with(
    index: &SpecIndex,
    product: FixpointProduct,
    options: &mut WindowOptions<'_>,
) -> Result<Folded, String> {
    let prepared = Prepared::new(product, None)?;
    let imports = Imports::default();
    let mut folds = prepared.unfolded();
    prepared.fold_inputs(index, &imports, None, &mut folds)?;
    let prepared = match index.is_every_set() {
        true => prepared.held(index)?,
        false => prepared,
    };
    prepared
        .park()?
        .finish(index, options, folds, &imports, None, &|| 1, None)
}

/// One configuration's rows ready to fold: the product after the key-order check, its label-grain expansion with the prospect pass's joint flags written back to the class rows, each input's run of the expansion, and every row's shortest row chain, held as stretches from the search on ([`certificate::ParkedChains`]). Everything here depends on the configuration's own rows only, so it is computed once, before any rows are imported.
pub struct Prepared {
    product: FixpointProduct,
    fold_rows: Vec<FoldRow>,
    members: DeepMembers,
    runs: Vec<(usize, usize)>,
    chains: certificate::ParkedChains,
}

impl Prepared {
    /// The key-order check, the expansion, the prospect pass, and the row-chain search, which `report` times as `prefixes`.
    pub fn new(
        mut product: FixpointProduct,
        report: Option<&mut FoldReporter<'_>>,
    ) -> Result<Self, String> {
        assert_key_sorted(&product)?;
        let (mut fold_rows, members) = expand_with(&mut product);
        flag_prospect_joints(&product, &mut fold_rows);
        let mut class_joint: Vec<bool> = product.transitions.iter().map(|row| row.joint).collect();
        for row in &fold_rows {
            if row.joint() {
                class_joint[row.class_row() as usize] = true;
            }
        }
        for (row, joint) in product.transitions.iter_mut().zip(&class_joint) {
            row.joint = *joint;
        }
        let rows = LabelRows::new(&product, &fold_rows);
        let runs = input_runs(&rows);
        let started = report.is_some().then(Instant::now);
        let chains = certificate::ParkedChains::over(&rows)?;
        if let (Some(report), Some(started)) = (report, started) {
            report("prefixes", started.elapsed());
        }
        Ok(Self {
            product,
            fold_rows,
            members,
            runs,
            chains,
        })
    }

    /// The product of the table `every-set` with only the rows a text reaches, whose rules were folded over all of them. The enumeration visits windows whose letters disagree on a set, or whose left cell only another combination of the sets settles; the fold reads their rows, because without them the letters of one block part and the rules of a table double, and nothing after it does. One chain search, which follows each combination of the sets through the rows whose letters stand under it ([`LetterCombinations`], [`certificate::ParkedChains::over_each`]), finds what a text reaches: a row no combination reaches is dropped, and a class row keeps the members of its deep slots that are left, as several rows where they are not all left beside each other.
    ///
    /// A window the enumeration passed over ([`FixpointProduct::passed_over`]) has no row to settle a text by. One whose letters stand together under some combination is refused here, so no table is written that leaves a text's window to a rule's default.
    pub fn held(self, index: &SpecIndex) -> Result<Self, String> {
        let Self {
            mut product,
            mut fold_rows,
            ..
        } = self;
        let combinations = LetterCombinations::new(index);
        let stands = combinations.of_labels(index, &product.labels);
        let under = |ids: &[Label; 6]| {
            let raw = [ids[0], ids[2], ids[3], ids[4], ids[5]];
            raw.iter().fold(combinations.every(), |bits, label| {
                bits & stands[label.0 as usize]
            })
        };
        if let Some(window) = product.passed_over.iter().find(|ids| under(ids) != 0) {
            return Err(format!(
                "the window {} was passed over and has no row, and a text can hold it",
                certificate::window_text(&product.labels.spelled(window))
            ));
        }
        let rows = LabelRows::new(&product, &fold_rows);
        let mut held = vec![0u64; rows.len().div_ceil(64)];
        let chains = certificate::ParkedChains::over_each(&rows, under)?;
        for row in chains.reached(rows.len()).flatten() {
            held[row / 64] |= 1 << (row % 64);
        }
        let is_held = |row: usize| held[row / 64] >> (row % 64) & 1 == 1;
        let mut before: Vec<u32> = Vec::with_capacity(held.len() + 1);
        let mut kept = 0;
        for word in &held {
            before.push(kept);
            kept += word.count_ones();
        }
        before.push(kept);
        let place = |row: usize| {
            let below = held
                .get(row / 64)
                .map_or(0, |word| word & ((1 << (row % 64)) - 1));
            before[row / 64] + below.count_ones()
        };
        let chains = chains.renumbered(&place);

        let class = std::mem::take(&mut product.transitions);
        let mut deep = DeepNames::default();
        let mut transitions: Vec<TransitionRow> = Vec::with_capacity(class.len());
        // The rows that are kept move to the front, over rows of runs already read.
        let mut moved = 0;
        let mut start = 0;
        while start < fold_rows.len() {
            let near = |at: usize| near_slots(&class[fold_rows[at].class_row() as usize]);
            let mut end = start + 1;
            while end < fold_rows.len() && near(end) == near(start) {
                end += 1;
            }
            let run: Vec<FoldRow> = (start..end)
                .filter(|&row| is_held(row))
                .map(|row| fold_rows[row])
                .collect();
            start = end;
            let mut by_class: BTreeMap<u32, Vec<FoldRow>> = BTreeMap::new();
            for row in &run {
                by_class.entry(row.class_row()).or_default().push(*row);
            }
            let mut split: Vec<(TransitionRow, Vec<Label>, Vec<Label>)> = Vec::new();
            for (at, members) in by_class {
                // The members come in the order of their third letters and then of their fourth.
                let mut thirds: Vec<(Label, Vec<Label>, bool)> = Vec::new();
                for row in &members {
                    match thirds.last_mut().filter(|(third, ..)| *third == row.right3) {
                        Some((_, fourths, joint)) => {
                            fourths.push(row.right4);
                            *joint |= row.joint();
                        }
                        None => thirds.push((row.right3, vec![row.right4], row.joint())),
                    }
                }
                let mut parts: Vec<(Vec<Label>, Vec<Label>, bool)> = Vec::new();
                for (third, fourths, joint) in thirds {
                    match parts.iter_mut().find(|(_, held, _)| *held == fourths) {
                        Some((thirds, _, any)) => {
                            thirds.push(third);
                            *any |= joint;
                        }
                        None => parts.push((vec![third], fourths, joint)),
                    }
                }
                for (thirds, fourths, joint) in parts {
                    let mut row = class[at as usize];
                    row.right3 = deep.label(&mut product.labels, &thirds);
                    row.right4 = deep.label(&mut product.labels, &fourths);
                    row.joint = joint;
                    split.push((row, thirds, fourths));
                }
            }
            split.sort_by(|(left, ..), (right, ..)| {
                left.key(&product.labels).cmp(&right.key(&product.labels))
            });
            let mut named: HashMap<[Label; 2], usize> = HashMap::default();
            for (row, thirds, fourths) in split {
                for third in &thirds {
                    for fourth in &fourths {
                        named.insert([*third, *fourth], transitions.len());
                    }
                }
                transitions.push(row);
            }
            for row in run {
                let class_row = named[&[row.right3, row.right4]];
                fold_rows[moved] = FoldRow::new(class_row, row.right3, row.right4, row.joint());
                moved += 1;
            }
        }
        drop((class, held, before));
        fold_rows.truncate(moved);
        fold_rows.shrink_to_fit();
        transitions.shrink_to_fit();
        product.transitions = transitions;
        product.deep_classes = deep.classes;
        let mut settled_into = vec![false; product.settled_records.len()];
        for row in &product.transitions {
            settled_into[row.settled.index()] = true;
        }
        let reached: HashSet<&CellId> = product
            .settled_records
            .iter()
            .zip(&settled_into)
            .filter(|(_, into)| **into)
            .map(|(settled, _)| &settled.cell)
            .collect();
        product.cells = std::mem::take(&mut product.cells)
            .into_iter()
            .filter(|cell| reached.contains(cell))
            .collect();
        assert_key_sorted(&product)?;
        let members = DeepMembers::interning(&mut product);
        let runs = input_runs(&LabelRows::new(&product, &fold_rows));
        Ok(Self {
            product,
            fold_rows,
            members,
            runs,
            chains,
        })
    }

    /// The configuration's own label-grain rows.
    pub fn rows(&self) -> LabelRows<'_> {
        LabelRows::new(&self.product, &self.fold_rows)
    }

    pub fn chains(&self) -> &certificate::ParkedChains {
        &self.chains
    }

    pub fn product(&self) -> &FixpointProduct {
        &self.product
    }

    /// One empty slot per input, for [`Prepared::fold_inputs`] to fill.
    pub fn unfolded(&self) -> Vec<Option<RuleFold>> {
        self.runs.iter().map(|_| None).collect()
    }

    /// Folds the rules of every input `inputs` names, or of every input when it is `None`, into that input's slot of `folds`, reading the input's own rows merged with what `imports` holds for it. Inputs fold in key order, so the first error is the first input's.
    pub fn fold_inputs(
        &self,
        index: &SpecIndex,
        imports: &Imports,
        inputs: Option<&HashSet<Rc<str>>>,
        folds: &mut [Option<RuleFold>],
    ) -> Result<(), String> {
        let rows = self.rows();
        for (slot, (start, end)) in folds.iter_mut().zip(&self.runs) {
            let slice = rows.slice(*start, *end);
            let input_glyph = Rc::clone(slice.input_glyph(0));
            if inputs.is_some_and(|wanted| !wanted.contains(&input_glyph)) {
                continue;
            }
            *slot = Some(fold_input(index, imports, &input_glyph, slice)?);
        }
        Ok(())
    }

    /// The rules of every input in table order, from the slots [`Prepared::fold_inputs`] filled.
    pub fn rules(folds: &[Option<RuleFold>]) -> Vec<Rule> {
        folds
            .iter()
            .flatten()
            .flat_map(|fold| fold.rules.iter().cloned())
            .collect()
    }
}

/// One input's rule fold: `slice` is the input's own label-grain rows, read merged with what `imports` holds for the input. An input whose rune the spec does not model is refused.
fn fold_input(
    index: &SpecIndex,
    imports: &Imports,
    input_glyph: &Rc<str>,
    slice: LabelRows<'_>,
) -> Result<RuleFold, String> {
    let rune = input_glyph.split('.').next().unwrap_or(input_glyph);
    let Some(name) = index.sym_of(rune).filter(|name| index.is_modeled(*name)) else {
        return Err(format!(
            "{input_glyph}: the spec models no rune {}",
            python_repr(rune)
        ));
    };
    let told_apart = || index.tells_left_boundaries_apart(name);
    let imported = imports.for_input(input_glyph);
    if imported.is_empty() {
        rules_for_input(input_glyph, &slice, told_apart)
    } else {
        let order = MergedRows::order(&slice, imported);
        let merged = MergedRows::new(slice, imported, &order);
        rules_for_input(input_glyph, &merged, told_apart)
    }
}

/// How many coded bytes a parked block of class rows reaches before it ends at the next near-slot run boundary. The longest run is a few dozen class rows, so a block passes this by little, and its 27-byte index entry costs a few hundredths of a byte a class row.
const PARKED_BLOCK_BYTES: usize = 4 << 10;

/// The size of the chunks a parked product's coded class rows are held in.
const PARKED_CHUNK_BYTES: usize = 1 << 20;

/// How many blocks a parked product keeps decoded at label grain for its readers ([`Parked::row`]), the most recently read first. A scan reads one block at a time and a search two, so the rest serve the rows a certificate's candidates and an export's boundary kin come back to.
const OPEN_BLOCKS: usize = 16;

impl Prepared {
    /// The product parked ([`Parked`]): the class rows coded in blocks, one joint bit a label-grain row, and the first row of each input and left pair, each vector dropped once it is coded, beside the row chains, which the preparation already holds as stretches ([`certificate::ParkedChains`]). An id, a dictionary index or a row index past what its code holds is refused, naming the field.
    pub fn park(self) -> Result<Parked, String> {
        self.park_in(PARKED_BLOCK_BYTES, PARKED_CHUNK_BYTES)
    }

    fn park_in(self, block_bytes: usize, chunk_bytes: usize) -> Result<Parked, String> {
        let Self {
            mut product,
            fold_rows,
            members,
            runs,
            chains,
        } = self;
        let transitions = std::mem::take(&mut product.transitions);
        let pairs = pair_spans(&transitions, &fold_rows)?;
        let rows = ParkedRows::code(&transitions, &product, &fold_rows, block_bytes, chunk_bytes)?;
        drop(transitions);
        let joints = JointBits::of(&fold_rows);
        drop(fold_rows);
        Ok(Parked {
            product,
            runs,
            rows,
            members,
            pairs,
            joints,
            chains,
            open: RefCell::default(),
        })
    }
}

/// A [`Prepared`] product from its first rule fold on, parked inside its slot so that every configuration's product waits compact beside the deltas still enumerating, and read in that form by the cross-configuration exchange and the finish. Its class rows, its label-grain expansion and its row chains are coded ([`ParkedRows`], [`JointBits`], [`certificate::ParkedChains`]); the rest of the product stays as it is: its label pool, whose texts are `Rc`s, its outcome, settled and provenance tables, its deep classes and cells, each input's run of the expansion, and the first label-grain row of each input and left pair ([`PairSpan`]).
///
/// Nothing reads the product back whole. A reader of the label-grain rows ([`ParkedLabelRows`]) decodes the block that holds a row and expands it, keeping the last [`OPEN_BLOCKS`] blocks it read; a refold decodes one input ([`Parked::fold_inputs`]); and the finish's passes over every class row decode forward a row at a time ([`ParkedRows::iter`]).
pub struct Parked {
    product: FixpointProduct,
    runs: Vec<(usize, usize)>,
    rows: ParkedRows,
    members: DeepMembers,
    pairs: Vec<PairSpan>,
    joints: JointBits,
    chains: certificate::ParkedChains,
    open: RefCell<Vec<OpenBlock>>,
}

/// One block of a parked product read back at label grain: its class rows, and their expansion with each row's joint flag from its bit, each expanded row naming its class row by its index in the block. `first` is the product-wide index of the block's first label-grain row.
#[derive(Default)]
struct OpenBlock {
    first: usize,
    class_rows: Vec<TransitionRow>,
    fold: Vec<FoldRow>,
}

/// A parked product's class rows as coded, with the deep-class members and the joint bits their expansion reads ([`Parked::coded`]).
#[derive(Clone, Copy)]
struct Coded<'a> {
    rows: &'a ParkedRows,
    members: &'a DeepMembers,
    joints: &'a JointBits,
}

impl Coded<'_> {
    /// The block that holds label-grain row `row`: the last one whose first label-grain row is not past it, since a block none of whose class rows expands shares its first row with the block after it.
    fn block_of(&self, row: usize) -> usize {
        self.rows
            .blocks
            .partition_point(|block| u32::from_le_bytes(block.fold_row) as usize <= row)
            - 1
    }

    /// The first label-grain row of block `block`, or the row count for the block past the last.
    fn fold_start(&self, block: usize) -> usize {
        self.rows
            .blocks
            .get(block)
            .map_or(self.joints.rows, |entry| {
                u32::from_le_bytes(entry.fold_row) as usize
            })
    }

    /// Reads the blocks `blocks` back at label grain into `into`: their class rows, and the expansion [`expand`] gave them, each row's joint flag from its bit. A block starts and ends at near-slot run boundaries, so its expansion is the whole product's over its rows, and the expansion read back has as many rows as the blocks' index entries span.
    fn decode(&self, blocks: Range<usize>, into: &mut OpenBlock) {
        into.first = self.fold_start(blocks.start);
        into.class_rows.clear();
        into.fold.clear();
        let end = self.fold_start(blocks.end);
        for block in blocks {
            self.rows.block_into(block, &mut into.class_rows);
        }
        expand_into(
            &into.class_rows,
            self.members,
            &self.rows.ranks,
            &mut into.fold,
        );
        assert_eq!(
            into.first + into.fold.len(),
            end,
            "a parked block's expansion ends where the next block's first label-grain row starts"
        );
        for (at, row) in into.fold.iter_mut().enumerate() {
            row.set_joint(self.joints.get(into.first + at));
        }
    }
}

impl Parked {
    /// The configuration's own label-grain rows, read from the blocks.
    pub fn rows(&self) -> ParkedLabelRows<'_> {
        ParkedLabelRows { parked: self }
    }

    pub fn chains(&self) -> &certificate::ParkedChains {
        &self.chains
    }

    /// One empty slot per input, for [`Parked::fold_inputs`] to fill.
    pub fn unfolded(&self) -> Vec<Option<RuleFold>> {
        self.runs.iter().map(|_| None).collect()
    }

    /// [`Prepared::fold_inputs`] over the parked product: each input folded is decoded alone, its blocks' class rows and their expansion, and dropped once its rules are folded.
    pub fn fold_inputs(
        &self,
        index: &SpecIndex,
        imports: &Imports,
        inputs: Option<&HashSet<Rc<str>>>,
        folds: &mut [Option<RuleFold>],
    ) -> Result<(), String> {
        for (slot, (start, end)) in folds.iter_mut().zip(&self.runs) {
            let input_glyph = Rc::clone(self.rows().input_glyph(*start));
            if inputs.is_some_and(|wanted| !wanted.contains(&input_glyph)) {
                continue;
            }
            let coded = self.coded();
            let first = coded.block_of(*start);
            let mut decoded = OpenBlock::default();
            coded.decode(first..coded.block_of(*end - 1) + 1, &mut decoded);
            let from = *start - decoded.first;
            let slice = LabelRows::over(
                &self.product,
                &decoded.class_rows,
                &decoded.fold[from..from + (*end - *start)],
            );
            *slot = Some(fold_input(index, imports, &input_glyph, slice)?);
        }
        Ok(())
    }

    /// The coded class rows and what expands them, apart from the product's shared texts, so that threads can read them side by side.
    fn coded(&self) -> Coded<'_> {
        Coded {
            rows: &self.rows,
            members: &self.members,
            joints: &self.joints,
        }
    }

    /// Label-grain row `row`: the class row it expanded from and its own deep labels and joint flag, read from the block that holds it. The block is decoded unless it is one of the last [`OPEN_BLOCKS`] read, and becomes the most recently read.
    fn row(&self, row: usize) -> (TransitionRow, FoldRow) {
        let mut open = self.open.borrow_mut();
        let held = open
            .iter()
            .position(|block| (block.first..block.first + block.fold.len()).contains(&row));
        let at = match held {
            Some(at) => at,
            None => {
                let mut block = if open.len() == OPEN_BLOCKS {
                    open.pop().expect("a full list has a last")
                } else {
                    OpenBlock::default()
                };
                let coded = self.coded();
                let wanted = coded.block_of(row);
                coded.decode(wanted..wanted + 1, &mut block);
                open.push(block);
                open.len() - 1
            }
        };
        open[..=at].rotate_right(1);
        let block = &open[0];
        let fold = block.fold[row - block.first];
        (block.class_rows[fold.class_row() as usize], fold)
    }

    /// The input and left pair label-grain row `row` belongs to.
    fn pair_of(&self, row: usize) -> &PairSpan {
        &self.pairs[self
            .pairs
            .partition_point(|pair| pair.start as usize <= row)
            - 1]
    }

    /// The outcome-partition replay of the rows `lefts` covers: the rows kept for each rule, as [`first_match_rows_open`] returns them with the chain lengths as ranks, the rows whose open slots are still to be tried, and how many threads it ran on, at most `threads` and no more than there are input letters ([`replay_letters`]).
    fn first_rows(
        &self,
        rules: &[Rule],
        lefts: &ReplayLefts,
        threads: usize,
        every_set: Option<&SpecIndex>,
    ) -> Result<(FirstRows, usize), String> {
        let labels = &self.product.labels;
        let mut letters: Vec<Vec<Range<usize>>> = Vec::new();
        let mut last_input: Option<Label> = None;
        for (at, pair) in self.pairs.iter().enumerate() {
            if lefts
                .get(&**labels.text(pair.input))
                .is_some_and(|covered| covered.contains(&**labels.text(pair.left)))
            {
                let end = self
                    .pairs
                    .get(at + 1)
                    .map_or(self.joints.rows, |next| next.start as usize);
                if last_input.replace(pair.input) != Some(pair.input) {
                    letters.push(Vec::new());
                }
                letters
                    .last_mut()
                    .expect("the input's list was pushed")
                    .push(pair.start as usize..end);
            }
        }
        let threads = threads.clamp(1, letters.len().max(1));
        let first_rows = replay_letters(
            self.coded(),
            &self.product.outcomes,
            &self.chains.lengths(),
            &IndexedMatcher::new(labels, rules, every_set),
            &letters,
            threads,
        )
        .into_iter()
        .fold(
            Tally::over(0..rules.len(), certificate::ROW_CAP),
            Tally::and,
        )
        .first_rows(labels, rules)?;
        Ok((first_rows, threads))
    }

    /// Finishes the fold from the per-input rule folds: the reachable-cells cross-check, the join fold, the reduced first-match-wins replay over the own rows and every imported row, and the certificates, which `report` times as `partition` around the replay. `crossing` names the build's spellings and this configuration's position in them, which a guard rule's certificate needs; it is `None` when nothing is imported.
    ///
    /// An imported row must first-match a rule with its outcome, like an own row, and a rule an imported row first-matches is reached. A rule that only imported rows first-match is a guard rule, whose certificate is completed from one of those rows' chains in the configuration the row is live in ([`certificate::guard_certificate`]).
    ///
    /// The parked product is read as it stands. The reachable cells, the join fold and the ZWNJ cells come from one forward pass over the class rows: a class row with a label-grain row stands for each of them there, since the settled record, the left and the left's settled record are the class row's, and a class row whose deep class has no member has none. The replay walks only the spans of the lefts it covers, in row order, with each row's chain length from the stretches, one input letter at a time on as many threads as `threads` answers when the replay starts ([`replay_letters`]); and the certificates read the rows the replay kept and the pairs their chains pass through.
    #[allow(clippy::too_many_arguments)]
    pub fn finish(
        self,
        index: &SpecIndex,
        options: &mut WindowOptions<'_>,
        folds: Vec<Option<RuleFold>>,
        imports: &Imports,
        crossing: Option<(&Spellings, usize)>,
        threads: &dyn Fn() -> usize,
        report: Option<&mut FoldReporter<'_>>,
    ) -> Result<Folded, String> {
        let rows = self.rows();
        let product = &self.product;
        let labels = &product.labels;
        let mut rules: Vec<Rule> = Vec::new();
        let mut identity_guards: i64 = 0;
        let mut lefts: Vec<HashSet<Rc<str>>> = Vec::with_capacity(folds.len());
        let mut replay_lefts: ReplayLefts = HashMap::default();
        for fold in folds {
            let fold = fold.ok_or("an input's rules were never folded")?;
            identity_guards += fold.identity_guards;
            rules.extend(fold.rules);
            lefts.push(fold.replay_lefts);
        }
        if index.is_every_set() {
            // The rows a text reaches need not have the same keys at every left of a block, so no left speaks for another.
            for pair in &self.pairs {
                replay_lefts
                    .entry(Rc::clone(labels.text(pair.input)))
                    .or_default()
                    .insert(Rc::clone(labels.text(pair.left)));
            }
        } else {
            for ((start, _end), lefts) in self.runs.iter().zip(lefts) {
                replay_lefts.insert(Rc::clone(rows.input_glyph(*start)), lefts);
            }
        }

        let mut settled_into = vec![false; product.settled_records.len()];
        let mut beside = BoundarySides::new(labels);
        let mut junctions: HashSet<(Label, SettledId, SettledId)> = HashSet::default();
        let mut last_junction: Option<(Label, SettledId, SettledId)> = None;
        for row in self.rows.iter() {
            beside.take(&row, &product.outcomes);
            if self.members.width(row.right3) * self.members.width(row.right4) == 0 {
                continue;
            }
            settled_into[row.settled.index()] = true;
            if let Some(left_settled) = row.left_settled {
                let junction = (row.left, row.settled, left_settled);
                if last_junction != Some(junction) {
                    junctions.insert(junction);
                    last_junction = Some(junction);
                }
            }
        }
        assert_reachable_cells(
            index,
            product
                .settled_records
                .iter()
                .zip(&settled_into)
                .filter(|(_, reached)| **reached)
                .map(|(settled, _)| &settled.cell)
                .collect(),
            &product.cells,
        )?;

        let entry_extensions: HashMap<&CellId, i64> = product
            .cells
            .iter()
            .map(|cell| (cell, entry_extension(cell)))
            .collect();
        let beside = beside.cells(labels);
        let mut seen: HashSet<(Rc<str>, Rc<str>, String, i64)> = HashSet::default();
        for (left, settled, left_settled) in junctions {
            let outcome = labels.text(product.outcomes[settled.index()]);
            let left_settled = &product.settled_records[left_settled.index()];
            match left_settled.junction {
                None => {
                    seen.insert((
                        Rc::clone(labels.text(left)),
                        Rc::clone(outcome),
                        "break".to_owned(),
                        0,
                    ));
                }
                Some(junction) => {
                    seen.insert((
                        Rc::clone(labels.text(left)),
                        Rc::clone(outcome),
                        index.resolve(junction).to_owned(),
                        left_settled.extension
                            + entry_extensions[&product.settled_records[settled.index()].cell],
                    ));
                }
            }
        }
        // Sort on the whole row: two rows tying on (left, right, junction) would otherwise come out in hash-set order.
        let mut join_rows: Vec<JoinRow> = seen
            .into_iter()
            .map(|(left, right, junction, extension)| JoinRow {
                left,
                right,
                junction,
                extension,
            })
            .collect();
        join_rows.sort();

        let started = report.is_some().then(Instant::now);
        let every_set = index.is_every_set().then_some(index);
        let (replayed, replay_threads) =
            self.first_rows(&rules, &replay_lefts, threads(), every_set)?;
        let FirstRows {
            of_rules: mut first_rows,
            doubtful,
        } = replayed;
        if index.is_every_set() {
            // A rule that first-matches no row a text reaches answers nothing, and without it every other row keeps its first match.
            let answers: Vec<bool> = first_rows.iter().map(|rows| !rows.is_empty()).collect();
            let mut answered = answers.iter();
            rules.retain(|_| *answered.next().expect("one answer a rule"));
            first_rows.retain(|rows| !rows.is_empty());
            let guards = rules.iter().filter(|rule| rule.outcome == rule.input_glyph);
            identity_guards = guards.count() as i64;
        }
        if !doubtful.is_empty() {
            let matcher = IndexedMatcher::new(labels, &rules, every_set);
            assert_continuations(&matcher, &doubtful, |row| self.chains.reached_under(row))?;
        }
        drop(doubtful);
        let imported_first = imported_first_rows(&rules, imports, crossing)?;
        assert_reached(&rules, |rule| {
            !first_rows[rule].is_empty() || !imported_first[rule].is_empty()
        })?;
        if let (Some(report), Some(started)) = (report, started) {
            report("partition", started.elapsed());
        }
        let certificates = {
            let by_input = rules_by_input(&rules);
            certificate::certify(
                index,
                options,
                &self.chains,
                &rows,
                &rules,
                &first_rows,
                &mut |options, rule_index| {
                    let Some((spellings, receiver)) = crossing else {
                        return Err(format!(
                            "rule {rule_index} has no replayed row, and nothing is imported"
                        ));
                    };
                    for &at in &imported_first[rule_index] {
                        if let Some(certificate) = certificate::guard_certificate(
                            index,
                            options,
                            spellings,
                            receiver,
                            &by_input,
                            rule_index,
                            &imports.rows()[at],
                        )? {
                            return Ok(certificate);
                        }
                    }
                    let windows = &imported_first[rule_index];
                    let row = &imports.rows()[windows[0]];
                    if windows.iter().all(|&at| imports.rows()[at].chain.is_none()) {
                        return Err(certificate::unchained_guard_error(
                            rule_index,
                            &rules[rule_index],
                            &row.key_text(),
                            &spellings.tokens()[row.source],
                        ));
                    }
                    Err(certificate::untypable_guard_error(
                        rule_index,
                        &rules[rule_index],
                        windows.len(),
                        &row.key_text(),
                        &spellings.tokens()[row.source],
                    ))
                },
            )?
        };

        let Self {
            product,
            rows: class_rows,
            ..
        } = self;
        let config = product.config.clone();
        let buckets = crossing.map_or_else(Vec::new, |(spellings, own)| {
            crate::crossconfig::rule_buckets(spellings, own, &rules)
        });
        let mut cited_provenance = product.cited_provenance;
        let mut cited: HashSet<&str> = cited_provenance.iter().map(String::as_str).collect();
        let unfired: Vec<String> = rules
            .iter()
            .flat_map(cited_records)
            .filter(|record| cited.insert(record))
            .map(str::to_owned)
            .collect();
        cited_provenance.extend(unfired);
        let decision = DecisionTable {
            config: product.config,
            transitions: Transitions(Held::Parked(class_rows)),
            labels: product.labels,
            outcomes: product.outcomes,
            rules,
            identity_guard_rules: identity_guards,
            cited_provenance,
            deep_classes: product.deep_classes,
            cells: product.cells,
            certificates,
            imports: imports
                .rows()
                .iter()
                .map(|row| {
                    let key = row.key_text();
                    let live = crossing.map_or_else(String::new, |(spellings, _)| {
                        spellings.tokens()[row.source].clone()
                    });
                    [
                        key[0].to_owned(),
                        key[1].to_owned(),
                        key[2].to_owned(),
                        key[3].to_owned(),
                        key[4].to_owned(),
                        key[5].to_owned(),
                        row.outcome.to_string(),
                        live,
                    ]
                })
                .collect(),
            fold_order: crossing.map_or_else(Vec::new, |(spellings, _)| spellings.fold_order()),
            buckets,
            zwnj_before: beside.zwnj.0,
            zwnj_after: beside.zwnj.1,
            edge_before: beside.edge.0,
            edge_after: beside.edge.1,
            passed_over: (config == every_set::TOKEN).then_some(product.passed_over.len()),
            namer_dot_before: beside.namer_dot.0,
            namer_dot_after: beside.namer_dot.1,
        };
        Ok(Folded {
            decision,
            joins: JoinTable {
                config,
                rows: join_rows,
            },
            replay_lefts,
            replay_threads,
        })
    }

    /// The bytes the coded forms hold: the class rows' chunks, block index, pairs dictionary and rank tables, the joint bits, the pair spans and the chain stretches.
    pub fn bytes(&self) -> usize {
        self.rows.bytes()
            + self.joints.bytes()
            + self.pairs.capacity() * size_of::<PairSpan>()
            + self.chains.bytes()
    }

    pub fn class_rows(&self) -> usize {
        self.rows.rows
    }

    pub fn fold_rows(&self) -> usize {
        self.joints.rows
    }

    pub fn stretches(&self) -> usize {
        self.chains.len()
    }
}

/// A parked product's own label-grain rows ([`Parked::rows`]). A row's labels, outcome and provenance come from the block that holds it ([`Parked::row`]), its joint flag from its bit, and its input and left from the pair it belongs to, which reads no block. A search of the key order is two steps: the block index, whose entries hold each block's first class row in full, finds the block or two the answer lies in by their near slots, and the rows of those blocks are searched as the whole order would be.
#[derive(Clone, Copy)]
pub struct ParkedLabelRows<'a> {
    parked: &'a Parked,
}

impl<'a> ParkedLabelRows<'a> {
    /// The four near-slot labels of block `block`'s first class row.
    fn near(&self, block: &BlockEntry) -> [&'a str; 4] {
        let label = |at: usize| {
            &**self.parked.product.labels.text(Label(u16::from_le_bytes([
                block.first[2 * at],
                block.first[2 * at + 1],
            ])))
        };
        [label(0), label(1), label(2), label(3)]
    }
}

impl<'a> KeyedRows<'a> for ParkedLabelRows<'a> {
    fn len(&self) -> usize {
        self.parked.joints.rows
    }
    fn pool(&self) -> &'a LabelPool {
        &self.parked.product.labels
    }
    fn ids(&self, row: usize) -> [Label; 6] {
        let (base, deep) = self.parked.row(row);
        [
            base.input_glyph,
            base.left,
            base.right1,
            base.right2,
            deep.right3,
            deep.right4,
        ]
    }
    fn input_glyph(&self, row: usize) -> &'a Rc<str> {
        self.pool().text(self.parked.pair_of(row).input)
    }
    fn left(&self, row: usize) -> &'a Rc<str> {
        self.pool().text(self.parked.pair_of(row).left)
    }
    fn outcome(&self, row: usize) -> &'a Rc<str> {
        let (base, _) = self.parked.row(row);
        self.pool()
            .text(self.parked.product.outcomes[base.settled.index()])
    }
    fn joint(&self, row: usize) -> bool {
        self.parked.joints.get(row)
    }
    fn provenance(&self, row: usize) -> &'a [String] {
        let (base, _) = self.parked.row(row);
        &self.parked.product.notes[base.provenance.index()]
    }
    /// The blocks' near slots ascend strictly, since a near-slot run lies inside one block. So every row ahead of the block before the first block whose near slots are not below `wanted`'s is below `wanted`, and every row from the block after that one on is above it: the answer lies in those two blocks or at the end of the second.
    fn lower_bound(&self, start: usize, end: usize, wanted: &[&str]) -> usize {
        let near = wanted.len().min(4);
        let ahead = self
            .parked
            .rows
            .blocks
            .partition_point(|block| self.near(block)[..near] < wanted[..near]);
        let low = self
            .parked
            .coded()
            .fold_start(ahead.saturating_sub(1))
            .clamp(start, end);
        let high = self.parked.coded().fold_start(ahead + 1).clamp(start, end);
        search(low, high, |row| self.key(row)[..wanted.len()] < *wanted)
    }
    /// As [`ParkedLabelRows::lower_bound`], from the first block whose near slots are above `wanted`'s: every row from it on is above `wanted`, and every row ahead of the block before it is not, so the answer lies in that one block or at its end.
    fn upper_bound(&self, start: usize, end: usize, wanted: &[&str]) -> usize {
        let near = wanted.len().min(4);
        let ahead = self
            .parked
            .rows
            .blocks
            .partition_point(|block| self.near(block)[..near] <= wanted[..near]);
        let low = self
            .parked
            .coded()
            .fold_start(ahead.saturating_sub(1))
            .clamp(start, end);
        let high = self.parked.coded().fold_start(ahead).clamp(start, end);
        search(low, high, |row| self.key(row)[..wanted.len()] <= *wanted)
    }
}

/// One input and left pair of a parked product: its two labels and its first label-grain row, eight bytes. The pairs are in row order, so a pair's rows end where the next pair's start, and a row's input and left are those of the last pair that starts at or before it.
struct PairSpan {
    input: Label,
    left: Label,
    start: u32,
}

/// Every input and left pair of `fold_rows`, the expansion of `transitions`, in row order. A first row past what four bytes hold is refused, naming the field.
fn pair_spans(
    transitions: &[TransitionRow],
    fold_rows: &[FoldRow],
) -> Result<Vec<PairSpan>, String> {
    let pair = |row: &FoldRow| {
        let base = &transitions[row.class_row() as usize];
        (base.input_glyph, base.left)
    };
    let opens = |at: usize| at == 0 || pair(&fold_rows[at]) != pair(&fold_rows[at - 1]);
    let mut pairs: Vec<PairSpan> =
        Vec::with_capacity((0..fold_rows.len()).filter(|&at| opens(at)).count());
    for at in (0..fold_rows.len()).filter(|&at| opens(at)) {
        let (input, left) = pair(&fold_rows[at]);
        pairs.push(PairSpan {
            input,
            left,
            start: u32::try_from(at).map_err(|_| {
                format!("a parked pair's first label-grain row {at} is past what four bytes hold")
            })?,
        });
    }
    Ok(pairs)
}

/// The label-grain rows' joint flags, one bit a row in row order.
struct JointBits {
    words: Vec<u64>,
    rows: usize,
}

impl JointBits {
    fn of(fold_rows: &[FoldRow]) -> Self {
        let mut words = vec![0u64; fold_rows.len().div_ceil(64)];
        for (at, row) in fold_rows.iter().enumerate() {
            words[at / 64] |= u64::from(row.joint()) << (at % 64);
        }
        Self {
            words,
            rows: fold_rows.len(),
        }
    }

    fn get(&self, row: usize) -> bool {
        self.words[row / 64] >> (row % 64) & 1 == 1
    }

    fn bytes(&self) -> usize {
        self.words.capacity() * size_of::<u64>()
    }
}

/// The low three bits of a parked class row's header byte, which hold the depth of its first label that differs from the previous row's. The five bits above them are the header's flags, which [`ParkedRows`] describes in this order.
const DEPTH_BITS: u8 = 0b111;
const OUTCOME_CHANGED: u8 = 1 << 3;
const PROVENANCE_CHANGED: u8 = 1 << 4;
const PROSPECT: u8 = 1 << 5;
const JOINT: u8 = 1 << 6;
const SETTLED_UNIMPLIED: u8 = 1 << 7;

/// How many bytes a class row takes in full: its six labels, its settled record, its left_settled and its provenance as two-byte ids, and its prospect and joint flag in one byte.
const FULL_ROW_BYTES: usize = 19;

/// One parked block's index entry, 27 bytes with no padding: its first class row in full, its byte offset in the coded bytes, and the index of its first label-grain row.
struct BlockEntry {
    first: [u8; FULL_ROW_BYTES],
    offset: [u8; 4],
    fold_row: [u8; 4],
}

/// A product's class rows parked ([`Parked`]), coded against the previous row in key order, in blocks that end at near-slot run boundaries, and held in chunks, every one but the last of `chunk_bytes`, beside the label ranks the code reads a right2 through.
///
/// A row's code starts with a header byte. Its low three bits hold the depth of the first label that differs from the previous row's (six when none does); then come one bit each for an outcome that differs, a provenance that differs, the prospect and the joint flag, and a last bit for a settled record or a left_settled that differs where the labels do not say so. The labels from that depth follow: the input, the left and right1 as two-byte ids; right2 as a two-byte id when an earlier label differs and otherwise as a varint of how far its rank rose, one byte for nearly every row; right3 and right4 as their index into a dictionary of the pairs the product holds, one byte for each of the first 255 pairs and, past them, the byte 255 followed by the index in two bytes. Then come the settled record's id when the outcome bit or the last bit is set, the left_settled's id (zero for none) when the input or the left differs or the last bit is set, and the provenance's id when its bit is set. Every field that is not written is the previous row's, so no field is inferred from another. A label, provenance or pair id is its index and a settled record's is its index plus one. A label's, a settled record's and a provenance's id are two bytes as a row holds them, and a pair's index past what two bytes hold is refused.
///
/// Each block's index entry ([`BlockEntry`]) holds its first row in full, so a block decodes alone, and its first label-grain row starts a near-slot run, since the expansion sorts each run on its own.
struct ParkedRows {
    chunks: Vec<Vec<u8>>,
    chunk_bytes: usize,
    coded: usize,
    blocks: Vec<BlockEntry>,
    pairs: Vec<[Label; 2]>,
    ranks: Vec<u32>,
    by_rank: Vec<Label>,
    rows: usize,
}

impl ParkedRows {
    fn code(
        rows: &[TransitionRow],
        product: &FixpointProduct,
        fold_rows: &[FoldRow],
        block_bytes: usize,
        chunk_bytes: usize,
    ) -> Result<Self, String> {
        let ranks = product.labels.ranks();
        let mut by_rank: Vec<Label> = vec![Label(0); ranks.len()];
        for (id, &rank) in ranks.iter().enumerate() {
            by_rank[rank as usize] = Label(id as u16);
        }
        let mut out = ChunkWriter {
            chunks: Vec::new(),
            chunk_bytes,
            written: 0,
        };
        let mut blocks: Vec<BlockEntry> = Vec::new();
        let mut pairs = PairDictionary::default();
        let mut block_start = 0;
        for (at, row) in rows.iter().enumerate() {
            let opens_block = at.checked_sub(1).is_none_or(|before| {
                near_slots(&rows[before]) != near_slots(row)
                    && out.written - block_start >= block_bytes
            });
            if !opens_block {
                code_row(&mut out, &rows[at - 1], row, product, &ranks, &mut pairs)?;
                continue;
            }
            block_start = out.written;
            let fold_row = fold_rows.partition_point(|fold| (fold.class_row() as usize) < at);
            blocks.push(BlockEntry {
                first: full_row(row)?,
                offset: block_field(out.written, "offset")?,
                fold_row: block_field(fold_row, "first label-grain row")?,
            });
        }
        if let Some(last) = out.chunks.last_mut() {
            last.shrink_to_fit();
        }
        blocks.shrink_to_fit();
        Ok(Self {
            chunks: out.chunks,
            chunk_bytes,
            coded: out.written,
            blocks,
            pairs: pairs.pairs,
            ranks,
            by_rank,
            rows: rows.len(),
        })
    }

    /// Where block `block`'s codes end: the next block's offset, or the end of the coded bytes.
    fn block_end(&self, block: usize) -> usize {
        self.blocks
            .get(block + 1)
            .map_or(self.coded, |next| u32::from_le_bytes(next.offset) as usize)
    }

    /// Appends block `block`'s class rows to `out`, in key order: its first from the index entry, and each later one decoded against the row before it.
    fn block_into(&self, block: usize, out: &mut Vec<TransitionRow>) {
        let entry = &self.blocks[block];
        let end = self.block_end(block);
        let mut input = CodeReader::at(
            &self.chunks,
            self.chunk_bytes,
            u32::from_le_bytes(entry.offset) as usize,
        );
        let mut row = row_in_full(&entry.first);
        while input.read < end {
            let next = decode_row(&mut input, &row, &self.ranks, &self.by_rank, &self.pairs);
            out.push(std::mem::replace(&mut row, next));
        }
        out.push(row);
    }

    /// Every class row in key order, decoded as it is asked for.
    fn iter(&self) -> ClassRows<'_> {
        ClassRows {
            rows: self,
            input: CodeReader::at(&self.chunks, self.chunk_bytes, 0),
            block: 0,
            end: 0,
            last: None,
        }
    }

    fn bytes(&self) -> usize {
        self.chunks.iter().map(Vec::capacity).sum::<usize>()
            + self.chunks.capacity() * size_of::<Vec<u8>>()
            + self.blocks.capacity() * size_of::<BlockEntry>()
            + self.pairs.capacity() * size_of::<[Label; 2]>()
            + self.ranks.capacity() * size_of::<u32>()
            + self.by_rank.capacity() * size_of::<Label>()
    }
}

/// [`ParkedRows::iter`]'s rows: one forward decode of the coded bytes, which holds the row it last gave and nothing else. A block's codes end where the next block's start, so the reader is at each block's offset when it opens it.
struct ClassRows<'p> {
    rows: &'p ParkedRows,
    input: CodeReader<'p>,
    block: usize,
    end: usize,
    last: Option<TransitionRow>,
}

impl Iterator for ClassRows<'_> {
    type Item = TransitionRow;

    fn next(&mut self) -> Option<TransitionRow> {
        let row = match &self.last {
            Some(before) if self.input.read < self.end => decode_row(
                &mut self.input,
                before,
                &self.rows.ranks,
                &self.rows.by_rank,
                &self.rows.pairs,
            ),
            _ => {
                let entry = self.rows.blocks.get(self.block)?;
                debug_assert_eq!(self.input.read, u32::from_le_bytes(entry.offset) as usize);
                self.end = self.rows.block_end(self.block);
                self.block += 1;
                row_in_full(&entry.first)
            }
        };
        self.last = Some(row);
        Some(row)
    }
}

/// The byte that stands in a parked row's code for a right3 and right4 pair past the dictionary's first 255, followed by the pair's two-byte index.
const PAIR_ESCAPE: u8 = u8::MAX;

/// The right3 and right4 pairs a parked product's rows name, each at the index it was first given.
#[derive(Default)]
struct PairDictionary {
    ids: HashMap<[Label; 2], u16>,
    pairs: Vec<[Label; 2]>,
}

impl PairDictionary {
    fn id(&mut self, pair: [Label; 2]) -> Result<u16, String> {
        if let Some(&id) = self.ids.get(&pair) {
            return Ok(id);
        }
        let id = u16::try_from(self.pairs.len()).map_err(|_| {
            format!(
                "a parked class row's right3 and right4 pair id {} is past the 65,535 two bytes hold",
                self.pairs.len()
            )
        })?;
        self.ids.insert(pair, id);
        self.pairs.push(pair);
        Ok(id)
    }
}

/// Writes the coded bytes into chunks of `chunk_bytes`, starting a chunk when the last one is full.
struct ChunkWriter {
    chunks: Vec<Vec<u8>>,
    chunk_bytes: usize,
    written: usize,
}

impl ChunkWriter {
    fn byte(&mut self, byte: u8) {
        match self.chunks.last_mut() {
            Some(chunk) if chunk.len() < self.chunk_bytes => chunk.push(byte),
            _ => {
                let mut chunk = Vec::with_capacity(self.chunk_bytes);
                chunk.push(byte);
                self.chunks.push(chunk);
            }
        }
        self.written += 1;
    }

    fn short(&mut self, code: u16) {
        for byte in code.to_le_bytes() {
            self.byte(byte);
        }
    }

    fn varint(&mut self, mut value: u32) {
        while value >= 0x80 {
            self.byte((value & 0x7f) as u8 | 0x80);
            value >>= 7;
        }
        self.byte(value as u8);
    }

    fn pair(&mut self, id: u16) {
        match u8::try_from(id) {
            Ok(byte) if byte != PAIR_ESCAPE => self.byte(byte),
            _ => {
                self.byte(PAIR_ESCAPE);
                self.short(id);
            }
        }
    }
}

/// Reads the coded bytes in order from one offset on, a chunk at a time.
struct CodeReader<'c> {
    chunks: &'c [Vec<u8>],
    next: usize,
    current: &'c [u8],
    at: usize,
    read: usize,
}

impl<'c> CodeReader<'c> {
    /// A reader at byte `offset` of `chunks`, each but the last of which holds `chunk_bytes`.
    fn at(chunks: &'c [Vec<u8>], chunk_bytes: usize, offset: usize) -> Self {
        let chunk = offset / chunk_bytes;
        Self {
            chunks,
            next: chunk + 1,
            current: chunks.get(chunk).map_or(&[], Vec::as_slice),
            at: offset % chunk_bytes,
            read: offset,
        }
    }

    fn byte(&mut self) -> u8 {
        if self.at == self.current.len() {
            self.current = self
                .chunks
                .get(self.next)
                .expect("a parked row's code ends inside the coded bytes");
            self.next += 1;
            self.at = 0;
        }
        let byte = self.current[self.at];
        self.at += 1;
        self.read += 1;
        byte
    }

    fn short(&mut self) -> u16 {
        u16::from_le_bytes([self.byte(), self.byte()])
    }

    fn pair(&mut self) -> usize {
        match self.byte() {
            PAIR_ESCAPE => usize::from(self.short()),
            byte => usize::from(byte),
        }
    }

    fn varint(&mut self) -> u32 {
        let mut value = 0u32;
        let mut shift = 0;
        loop {
            let byte = self.byte();
            value |= u32::from(byte & 0x7f) << shift;
            if byte & 0x80 == 0 {
                return value;
            }
            shift += 7;
        }
    }
}

/// A block index entry's four-byte field, or the refusal naming the field whose value is past what four bytes hold.
fn block_field(value: usize, field: &str) -> Result<[u8; 4], String> {
    u32::try_from(value)
        .map(u32::to_le_bytes)
        .map_err(|_| format!("a parked block's {field} {value} is past what four bytes hold"))
}

/// A left_settled's two-byte code: the record's, or zero for none.
fn left_settled_code(id: Option<SettledId>) -> u16 {
    id.map_or(0, SettledId::code)
}

fn settled_of(code: u16) -> SettledId {
    SettledId::of_code(code).expect("a parked settled record's code is its index plus one")
}

/// The prospect's bit: a prospect is a junction count, zero or one, and any other value is refused.
fn prospect_bit(prospect: i8) -> Result<u8, String> {
    match prospect {
        0 => Ok(0),
        1 => Ok(PROSPECT),
        other => Err(format!(
            "a parked class row's prospect {other} is neither zero nor one"
        )),
    }
}

fn full_row(row: &TransitionRow) -> Result<[u8; FULL_ROW_BYTES], String> {
    let mut codes = [0u16; 9];
    for (slot, label) in row.labels().into_iter().enumerate() {
        codes[slot] = label.0;
    }
    codes[6] = row.settled.code();
    codes[7] = left_settled_code(row.left_settled);
    codes[8] = row.provenance.code();
    let mut full = [0u8; FULL_ROW_BYTES];
    for (at, code) in codes.into_iter().enumerate() {
        full[2 * at..2 * at + 2].copy_from_slice(&code.to_le_bytes());
    }
    full[FULL_ROW_BYTES - 1] = prospect_bit(row.prospect)? | if row.joint { JOINT } else { 0 };
    Ok(full)
}

fn row_in_full(full: &[u8; FULL_ROW_BYTES]) -> TransitionRow {
    let code = |at: usize| u16::from_le_bytes([full[2 * at], full[2 * at + 1]]);
    let label = |at: usize| Label(code(at));
    let flags = full[FULL_ROW_BYTES - 1];
    TransitionRow {
        input_glyph: label(0),
        left: label(1),
        right1: label(2),
        right2: label(3),
        right3: label(4),
        right4: label(5),
        settled: settled_of(code(6)),
        left_settled: SettledId::of_code(code(7)),
        provenance: NotesId::of_code(code(8)),
        prospect: i8::from(flags & PROSPECT != 0),
        joint: flags & JOINT != 0,
    }
}

/// Codes `row` against `before`, the row ahead of it in its block, as [`ParkedRows`] describes.
fn code_row(
    out: &mut ChunkWriter,
    before: &TransitionRow,
    row: &TransitionRow,
    product: &FixpointProduct,
    ranks: &[u32],
    pairs: &mut PairDictionary,
) -> Result<(), String> {
    let labels = row.labels();
    let depth = labels
        .iter()
        .zip(before.labels())
        .position(|(label, earlier)| *label != earlier)
        .unwrap_or(labels.len());
    let outcome_changed =
        product.outcomes[row.settled.index()] != product.outcomes[before.settled.index()];
    let left_written = depth <= 1;
    let unimplied = (row.settled != before.settled && !outcome_changed)
        || (row.left_settled != before.left_settled && !left_written);
    let provenance_changed = row.provenance != before.provenance;
    let mut header = depth as u8 | prospect_bit(row.prospect)?;
    for (set, bit) in [
        (outcome_changed, OUTCOME_CHANGED),
        (provenance_changed, PROVENANCE_CHANGED),
        (row.joint, JOINT),
        (unimplied, SETTLED_UNIMPLIED),
    ] {
        if set {
            header |= bit;
        }
    }
    out.byte(header);
    for label in labels.iter().take(3).skip(depth) {
        out.short(label.0);
    }
    match depth {
        0..=2 => out.short(row.right2.0),
        3 => out.varint(
            ranks[row.right2.0 as usize]
                .checked_sub(ranks[before.right2.0 as usize])
                .expect(
                    "the product's rows are in key order, so right2's rank rises inside a base",
                ),
        ),
        _ => {}
    }
    if depth <= 5 {
        out.pair(pairs.id([row.right3, row.right4])?);
    }
    if outcome_changed || unimplied {
        out.short(row.settled.code());
    }
    if left_written || unimplied {
        out.short(left_settled_code(row.left_settled));
    }
    if provenance_changed {
        out.short(row.provenance.code());
    }
    Ok(())
}

/// Reads back the row [`code_row`] coded against `before`.
fn decode_row(
    input: &mut CodeReader<'_>,
    before: &TransitionRow,
    ranks: &[u32],
    by_rank: &[Label],
    pairs: &[[Label; 2]],
) -> TransitionRow {
    let header = input.byte();
    let depth = usize::from(header & DEPTH_BITS);
    let mut labels = before.labels();
    for label in labels.iter_mut().take(3).skip(depth) {
        *label = Label(input.short());
    }
    match depth {
        0..=2 => labels[3] = Label(input.short()),
        3 => labels[3] = by_rank[(ranks[before.right2.0 as usize] + input.varint()) as usize],
        _ => {}
    }
    if depth <= 5 {
        [labels[4], labels[5]] = pairs[input.pair()];
    }
    let unimplied = header & SETTLED_UNIMPLIED != 0;
    let settled = if header & OUTCOME_CHANGED != 0 || unimplied {
        settled_of(input.short())
    } else {
        before.settled
    };
    let left_settled = if depth <= 1 || unimplied {
        SettledId::of_code(input.short())
    } else {
        before.left_settled
    };
    let provenance = if header & PROVENANCE_CHANGED != 0 {
        NotesId::of_code(input.short())
    } else {
        before.provenance
    };
    let [input_glyph, left, right1, right2, right3, right4] = labels;
    TransitionRow {
        input_glyph,
        left,
        right1,
        right2,
        right3,
        right4,
        settled,
        left_settled,
        provenance,
        prospect: i8::from(header & PROSPECT != 0),
        joint: header & JOINT != 0,
    }
}

/// For each rule, up to [`certificate::ROW_CAP`] of the imported rows that first-match it, in key order. An imported row whose first match gives another outcome is an error naming the configuration it is live in.
fn imported_first_rows(
    rules: &[Rule],
    imports: &Imports,
    crossing: Option<(&Spellings, usize)>,
) -> Result<Vec<Vec<usize>>, String> {
    let mut first: Vec<Vec<usize>> = vec![Vec::new(); rules.len()];
    if imports.is_empty() {
        return Ok(first);
    }
    let by_input = rules_by_input(rules);
    let mut failures: Vec<String> = Vec::new();
    let mut count = 0usize;
    for (at, row) in imports.rows().iter().enumerate() {
        let key = row.key_text();
        let matched = first_match(&by_input, key);
        let predicted: &str = matched.map_or(key[0], |position| &rules[position].outcome);
        if predicted != &*row.outcome {
            count += 1;
            if failures.len() < 5 {
                let live = crossing.map_or("another configuration", |(spellings, _)| {
                    &spellings.tokens()[row.source]
                });
                failures.push(format!(
                    "{}: live in {live}, which settles it to {}, rules say {predicted}",
                    key_repr(key),
                    row.outcome
                ));
            }
            continue;
        }
        if let Some(position) = matched
            && first[position].len() < certificate::ROW_CAP
        {
            first[position].push(at);
        }
    }
    if count > 0 {
        return Err(format!(
            "{count} first-match-wins replay mismatches on imported windows: {}",
            failures.join("; ")
        ));
    }
    Ok(first)
}

/// Checks the precondition the fold and [`expand`] rely on: the product's rows are in `table.Window.key` order, as [`FixpointProduct`] documents. That order makes an input's rows one contiguous run, a left's rows one contiguous run inside it, and the per-prefix expansion sort a global one. A product out of order would fold a left into duplicated blocks, so it is an error.
fn assert_key_sorted(product: &FixpointProduct) -> Result<(), String> {
    for pair in product.transitions.windows(2) {
        if pair[1].key(&product.labels) < pair[0].key(&product.labels) {
            return Err(format!(
                "the product's rows are not in key order: {} follows {}",
                key_repr(pair[1].key(&product.labels)),
                key_repr(pair[0].key(&product.labels))
            ));
        }
    }
    Ok(())
}

/// The label-grain expansion of one product, in `table.Window.key` order. The module doc says why sorting each prefix run is enough. Every deep class's members are interned into the product's label pool, which the rows' ids index, and the expansion is allocated at its exact length. It is public so a caller replaying a perturbed rule list can build the rows the fold checked.
pub fn expand(product: &mut FixpointProduct) -> Vec<FoldRow> {
    expand_with(product).0
}

/// [`expand`], with the deep classes' members it expanded the rows through.
fn expand_with(product: &mut FixpointProduct) -> (Vec<FoldRow>, DeepMembers) {
    let members = DeepMembers::interning(product);
    let ranks = product.labels.ranks();
    let rows = &product.transitions;
    let mut expanded: Vec<FoldRow> = Vec::with_capacity(
        rows.iter()
            .map(|row| members.width(row.right3) * members.width(row.right4))
            .sum(),
    );
    expand_into(rows, &members, &ranks, &mut expanded);
    (expanded, members)
}

/// Appends to `expanded` the label-grain expansion of `rows`, class rows in key order that start and end at near-slot run boundaries, each expanded row naming its class row by its index in `rows`. A run's rows sort by their two deep labels' ranks, which order as the texts do ([`LabelPool::ranks`]), and the sort is stable.
fn expand_into(
    rows: &[TransitionRow],
    members: &DeepMembers,
    ranks: &[u32],
    expanded: &mut Vec<FoldRow>,
) {
    let mut start = 0;
    while start < rows.len() {
        let mut end = start + 1;
        while end < rows.len() && near_slots(&rows[end]) == near_slots(&rows[start]) {
            end += 1;
        }
        let run = expanded.len();
        for (class_row, row) in rows.iter().enumerate().take(end).skip(start) {
            for &right3 in members.of(&row.right3) {
                for &right4 in members.of(&row.right4) {
                    expanded.push(FoldRow::new(class_row, right3, right4, row.joint));
                }
            }
        }
        expanded[run..]
            .sort_by_key(|row| (ranks[row.right3.0 as usize], ranks[row.right4.0 as usize]));
        start = end;
    }
}

/// The deep classes of a product being written, each named and listed the first time a row takes it ([`crate::fixpoint::deep_label`]).
#[derive(Default)]
struct DeepNames {
    classes: Vec<(String, Vec<String>)>,
    named: HashSet<String>,
    labels: HashMap<Vec<Label>, Label>,
}

impl DeepNames {
    /// The label of the deep slot whose members are `members`, in the order of their texts.
    fn label(&mut self, pool: &mut LabelPool, members: &[Label]) -> Label {
        if let [one] = members {
            return *one;
        }
        if let Some(label) = self.labels.get(members) {
            return *label;
        }
        let names = members.iter().map(|label| pool.text(*label).to_string());
        let name = deep_label(&mut self.classes, &mut self.named, names.collect());
        let label = pool.intern(&name);
        self.labels.insert(members.to_vec(), label);
        label
    }
}

/// The deep classes' members as label ids, by the class token's id: what a class row's right3 or right4 expands to. A label that names no deep class expands to itself.
struct DeepMembers {
    by_token: Vec<Option<Box<[Label]>>>,
}

impl DeepMembers {
    /// The members of every deep class of `product`, each token and member interned into its label pool.
    fn interning(product: &mut FixpointProduct) -> Self {
        let mut classes: Vec<(Label, Box<[Label]>)> = Vec::new();
        for (token, names) in &product.deep_classes {
            let token = product.labels.intern(token);
            let members = names
                .iter()
                .map(|name| product.labels.intern(name))
                .collect();
            classes.push((token, members));
        }
        let mut by_token: Vec<Option<Box<[Label]>>> = vec![None; product.labels.len()];
        for (token, members) in classes {
            by_token[token.0 as usize] = Some(members);
        }
        Self { by_token }
    }

    /// What `label` expands to: its class's members, or itself.
    fn of<'m>(&'m self, label: &'m Label) -> &'m [Label] {
        match self.by_token.get(label.0 as usize) {
            Some(Some(members)) => members,
            _ => std::slice::from_ref(label),
        }
    }

    /// How many labels `label` expands to.
    fn width(&self, label: Label) -> usize {
        match self.by_token.get(label.0 as usize) {
            Some(Some(members)) => members.len(),
            _ => 1,
        }
    }
}

/// The four labels a run of the product shares while its deep slots vary.
fn near_slots(row: &TransitionRow) -> [Label; 4] {
    [row.input_glyph, row.left, row.right1, row.right2]
}

/// Compares every row's optimistic prospect with the follower's actual settled choice and flags divergent rows joint.
///
/// A row's followers are the rows whose (left, input, right1) is the row's own (outcome, right1, right2). When the row carries a right3, only the followers whose right2 is that label count, and when it carries a right4, only those whose right3 is that label. The expansion is in key order, so the rows sharing an (input, left, right1) are one contiguous run, sorted by right2. The index maps each run to its range of the expansion. A row that carries a right3 narrows the range to that label's rows by binary search, and a row whose right3 is `#NA` walks the whole range. Either way, a carried right4 is checked against each follower's right3. The pass reads only the junction each follower settled (through the product's `settled_records` table), never a follower's joint flag, so the order the rows are visited in does not change the result, and the flags are applied together at the end.
fn flag_prospect_joints(product: &FixpointProduct, fold: &mut [FoldRow]) {
    let class = &product.transitions;
    let prefix_of = |row: &FoldRow| {
        let [input, left, right1, _] = near_slots(&class[row.class_row() as usize]);
        [left, input, right1]
    };
    let mut prefixes: HashMap<[Label; 3], Range<usize>> = HashMap::default();
    let mut start = 0;
    while start < fold.len() {
        let prefix = prefix_of(&fold[start]);
        let mut end = start + 1;
        while end < fold.len() && prefix_of(&fold[end]) == prefix {
            end += 1;
        }
        prefixes.insert(prefix, start..end);
        start = end;
    }
    let mut flagged: Vec<u32> = Vec::new();
    for (position, row) in fold.iter().enumerate() {
        if row.joint() {
            continue;
        }
        let base = &class[row.class_row() as usize];
        if boundaryish(product.labels.text(base.right1))
            || boundaryish(product.labels.text(base.right2))
        {
            continue;
        }
        let outcome = product.outcomes[base.settled.index()];
        let Some(prefix) = prefixes.get(&[outcome, base.right1, base.right2]) else {
            continue;
        };
        let mut followers = &fold[prefix.clone()];
        let right3 = &**product.labels.text(row.right3);
        if right3 != NA_LABEL {
            let right2 = |follower: &FoldRow| {
                &**product
                    .labels
                    .text(class[follower.class_row() as usize].right2)
            };
            let start = followers.partition_point(|follower| right2(follower) < right3);
            let end = followers.partition_point(|follower| right2(follower) <= right3);
            followers = &followers[start..end];
        }
        let carries_right4 = &**product.labels.text(row.right4) != NA_LABEL;
        let diverges = followers.iter().any(|follower| {
            if carries_right4 && follower.right3 != row.right4 {
                return false;
            }
            let followed = &class[follower.class_row() as usize];
            i8::from(
                product.settled_records[followed.settled.index()]
                    .junction
                    .is_some(),
            ) != base.prospect
        });
        if diverges {
            flagged.push(position as u32);
        }
    }
    for position in flagged {
        fold[position as usize].set_joint(true);
    }
}

/// The half-open range of the expansion that each input glyph occupies. The rows are key-sorted and the input is the key's first component, so each input's rows are one contiguous run and the runs come in sorted input order.
fn input_runs(rows: &LabelRows<'_>) -> Vec<(usize, usize)> {
    let mut runs: Vec<(usize, usize)> = Vec::new();
    let mut start = 0;
    while start < rows.len() {
        let mut end = start + 1;
        while end < rows.len() && rows.input_glyph(end) == rows.input_glyph(start) {
            end += 1;
        }
        runs.push((start, end));
        start = end;
    }
    runs
}

/// The cells one configuration settles immediately before each boundary [`BoundarySides`] reads (the outcomes of the rows whose first right slot is that boundary) and immediately after it (the outcomes of the rows whose left slot is), each sorted and without repeats. A row whose first right slot is a boundary reads nothing past it and a row whose left is one reads nothing before it, so every cell of a boundary's first set meets every cell of its second across that boundary in some text: for the ZWNJ their product is exactly the set of pairs a ZWNJ separates, which no join row records, and for the run edge and the namer dot the two sets are the cells a glyph standing there has beside it. The class rows are read, since the left and the first right slot are class-row fields.
pub fn boundary_cells(product: &FixpointProduct) -> BesideCells {
    let mut sides = BoundarySides::new(&product.labels);
    for row in &product.transitions {
        sides.take(row, &product.outcomes);
    }
    sides.cells(&product.labels)
}

/// [`boundary_cells`]' result: for the ZWNJ, the run edge and the namer dot, the cells settled immediately before it and immediately after it.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct BesideCells {
    pub zwnj: (Vec<String>, Vec<String>),
    pub edge: (Vec<String>, Vec<String>),
    pub namer_dot: (Vec<String>, Vec<String>),
}

/// One boundary's cells as [`BoundarySides`] gathers them. A pool that holds no such label has no such row.
struct BoundarySide {
    label: Option<Label>,
    before: HashSet<Label>,
    after: HashSet<Label>,
}

impl BoundarySide {
    fn new(labels: &LabelPool, label: &str) -> Self {
        Self {
            label: labels.find(label),
            before: HashSet::default(),
            after: HashSet::default(),
        }
    }

    fn take(&mut self, row: &TransitionRow, outcomes: &[Label]) {
        let Some(label) = self.label else {
            return;
        };
        if row.right1 == label {
            self.before.insert(outcomes[row.settled.index()]);
        }
        if row.left == label {
            self.after.insert(outcomes[row.settled.index()]);
        }
    }

    /// The two sides' outcomes as texts, each sorted.
    fn cells(self, labels: &LabelPool) -> (Vec<String>, Vec<String>) {
        let sorted = |side: HashSet<Label>| -> Vec<String> {
            let texts: BTreeSet<&str> = side
                .into_iter()
                .map(|label| &**labels.text(label))
                .collect();
            texts.into_iter().map(str::to_owned).collect()
        };
        (sorted(self.before), sorted(self.after))
    }
}

/// [`boundary_cells`] as it gathers them, a class row at a time.
struct BoundarySides {
    zwnj: BoundarySide,
    edge: BoundarySide,
    namer_dot: BoundarySide,
}

impl BoundarySides {
    fn new(labels: &LabelPool) -> Self {
        Self {
            zwnj: BoundarySide::new(labels, ZWNJ_LABEL),
            edge: BoundarySide::new(labels, crate::fixpoint::EDGE_LABEL),
            namer_dot: BoundarySide::new(labels, NAMER_DOT_LABEL),
        }
    }

    fn take(&mut self, row: &TransitionRow, outcomes: &[Label]) {
        self.zwnj.take(row, outcomes);
        self.edge.take(row, outcomes);
        self.namer_dot.take(row, outcomes);
    }

    fn cells(self, labels: &LabelPool) -> BesideCells {
        BesideCells {
            zwnj: self.zwnj.cells(labels),
            edge: self.edge.cells(labels),
            namer_dot: self.namer_dot.cells(labels),
        }
    }
}

/// How far one settled cell's own adjustments move its entry. The join fold adds this to the left's extension.
fn entry_extension(cell: &CellId) -> i64 {
    let mut total = 0;
    for token in &cell.adjustments {
        match *token {
            AdjustmentToken::Extend(Side::Entry, by) => total += by,
            AdjustmentToken::Contract(Side::Entry, by) => total -= by,
            _ => {}
        }
    }
    total
}

/// Checks that the two grains agree: `folded`, the set of cells the fold rows settle into, read through the product's settled table, equals the product's `cells`.
fn assert_reachable_cells(
    index: &SpecIndex,
    folded: HashSet<&CellId>,
    cells: &[CellId],
) -> Result<(), String> {
    let counted: HashSet<&CellId> = cells.iter().collect();
    if folded == counted {
        return Ok(());
    }
    let mut different: Vec<(crate::stream::CellKey, String)> = folded
        .symmetric_difference(&counted)
        .map(|cell| {
            let key = cell_key(index, cell);
            let repr = cell_key_repr(&key);
            (key, repr)
        })
        .collect();
    different.sort_by(|left, right| left.0.cmp(&right.0));
    let listed: Vec<&str> = different.iter().map(|(_, repr)| repr.as_str()).collect();
    Err(format!(
        "the product's reachable cells disagree with the fold rows': [{}]",
        listed.join(", ")
    ))
}

/// The outcome-partition invariant, a hard build invariant: replays the reachable rows against the ordered rules under first-match-wins and requires the rules to predict every outcome settlement enumerated.
///
/// A slot a row leaves open (`#NA` after a letter) says settlement gives the row's outcome whatever follows, so the replay reads the rules there with every label they name, and a rule of another outcome that matches some such text is a mismatch even though no rule names `#NA`.
///
/// `lefts` is the reduction the rule fold returns: one representative of every committed left block plus every member of the boundary block. `None` replays every row, which only a small fixture can afford.
///
/// The same pass records which rule each replayed row first-matches, and a rule that no replayed row reaches is an error just as an outcome mismatch is. Such a rule is dead GSUB, and the replay is where the fold learns which rule won each row. Recording it costs little, because the replay already stops at the first match.
///
/// The reduced replay checks the same statement as the whole-table replay, for two reasons. A committed block's rules carry the whole block in `backtrack`, so every member of the block matches the same slots as the representative and its rows first-match the same rule. Replaying one member therefore decides the block. And every rule reachable only from a boundary left (the default block's rules, which carry no backtrack) is replayed against every member of the boundary block, which the reduction keeps whole. So a rule unreachable under the reduction is unreachable over the whole table too. `engine/test_table.py`'s `replay` checks both claims on the mini fixture with its own first-match-wins implementation.
///
/// The fold runs this replay under the reduction (through [`first_match_rows`]), so `build-tables` fails on an unreachable rule as it folds, and a Python caller sees a `KernelRunError`.
pub fn assert_outcome_partition(
    rows: &LabelRows<'_>,
    rules: &[Rule],
    lefts: Option<&ReplayLefts>,
) -> Result<(), String> {
    first_match_rows(rows, rules, lefts, 1, None).map(|_| ())
}

/// The rules grouped by the input they rewrite, each with its index in the table, in table order.
pub fn rules_by_input(rules: &[Rule]) -> HashMap<&str, Vec<(usize, &Rule)>> {
    let mut by_input: HashMap<&str, Vec<(usize, &Rule)>> = HashMap::default();
    for (position, rule) in rules.iter().enumerate() {
        by_input
            .entry(&rule.input_glyph)
            .or_default()
            .push((position, rule));
    }
    by_input
}

/// First-match-wins over one window's six labels: the index of the input's first rule whose five constrained slots all admit the labels at them, or `None` when no rule matches and the input is left unchanged. This is the semantics the emitted lookup compiles to. The certificates and the shipped-order walk use this function. The fold's replay uses `IndexedMatcher`, which the tests check against it.
pub fn first_match(by_input: &HashMap<&str, Vec<(usize, &Rule)>>, key: [&str; 6]) -> Option<usize> {
    for (position, rule) in by_input.get(key[0]).map_or(&[][..], Vec::as_slice) {
        if rule
            .slots()
            .iter()
            .zip([key[1], key[2], key[3], key[4], key[5]])
            .any(|(slot, label)| {
                slot.as_ref()
                    .is_some_and(|members| !members.iter().any(|member| &**member == label))
            })
        {
            continue;
        }
        return Some(*position);
    }
    None
}

const LINEAR_CLASS_MAX: usize = 8;

struct IndexedRule {
    position: usize,
    outcome: u16,
    slots: [Option<Box<[u16]>>; 5],
    /// For each slot, what [`IndexedMatcher::stands`] holds for the labels of its class together.
    stands: [u32; 5],
}

struct IndexedMatcher {
    by_input: HashMap<u16, Vec<IndexedRule>>,
    /// The text of every label the ids name, as owned text, so the threads of the replay can share the matcher.
    labels: Vec<Box<str>>,
    /// The combinations of the sets under which a text of the rows' table can hold each label, a bit a combination. In a configuration's table there is one combination, and every label stands under it but a marker rune's glyph under other sets ([`TAG_SEPARATOR`]), which its texts never hold. In the table `every-set` a copy stands under those of [`LetterCombinations`].
    stands: Vec<u32>,
    na: u16,
    boundaries: Vec<u16>,
}

/// What the rules do to one row.
struct Matched<'m> {
    /// The rule that first-matches the row read literally, `#NA` being in no class.
    rule: Option<&'m IndexedRule>,
    /// Whether a rule ahead of it fits every slot the row carries, names, at each slot it reads past those, a label that can stand there, and has another outcome than the row settled to. Such a rule answers a continuation of the row wrongly unless one ahead of it answers that continuation right ([`IndexedMatcher::wrong_continuation`]).
    doubtful: bool,
}

impl IndexedMatcher {
    /// Compiles the ordered rules [`first_match`] reads into sorted classes of ids in `labels`, the pool of the rows the matcher is asked about. The cloned pool keeps every existing row ID, the expansion's deep labels included ([`expand`] interns them), and rule members that the pool lacks are interned after them. The IDs are used only to test membership, so the order they are minted in affects no result. `every_set` is the spec of the rows where they are the table `every-set`'s, and `None` for a configuration's.
    fn new(labels: &LabelPool, rules: &[Rule], every_set: Option<&SpecIndex>) -> Self {
        let mut labels = labels.clone();
        let mut by_input: HashMap<u16, Vec<IndexedRule>> = HashMap::default();
        for (position, rule) in rules.iter().enumerate() {
            let input = labels.intern(&rule.input_glyph).0;
            let outcome = labels.intern(&rule.outcome).0;
            let slots = rule.slots().map(|slot| {
                slot.as_ref().map(|members| {
                    let mut ids: Vec<u16> = members
                        .iter()
                        .map(|member| labels.intern(member).0)
                        .collect();
                    ids.sort_unstable();
                    ids.dedup();
                    ids.into_boxed_slice()
                })
            });
            by_input.entry(input).or_default().push(IndexedRule {
                position,
                outcome,
                slots,
                stands: [0; 5],
            });
        }
        let na = labels.intern(NA_LABEL).0;
        let boundaries = BOUNDARY_LOOKAHEAD_CLASS
            .iter()
            .chain([&crate::fixpoint::EDGE_LABEL])
            .map(|label| labels.intern(label).0)
            .collect();
        let stands: Vec<u32> = match every_set {
            Some(index) => LetterCombinations::new(index).of_labels(index, &labels),
            None => (0..labels.len())
                .map(|id| u32::from(!labels.text(Label(id as u16)).contains(TAG_SEPARATOR)))
                .collect(),
        };
        for rule in by_input.values_mut().flatten() {
            for (stand, class) in rule.stands.iter_mut().zip(&rule.slots) {
                *stand = class
                    .iter()
                    .flat_map(|class| class.iter())
                    .fold(0, |bits, label| bits | stands[usize::from(*label)]);
            }
        }
        Self {
            by_input,
            stands,
            labels: (0..labels.len())
                .map(|id| Box::from(&**labels.text(Label(id as u16))))
                .collect(),
            na,
            boundaries,
        }
    }

    /// The first of a rule's five slots that a row with these labels leaves open ([`open_slot`]), or 5.
    fn open(&self, slots: &[Label; 5]) -> usize {
        match slots.iter().position(|label| label.0 == self.na) {
            Some(open) if open == 1 || !self.boundaries.contains(&slots[open - 1].0) => open,
            _ => 5,
        }
    }

    /// The combinations of the sets all of a row's raw letters stand under together. The left is settled, and its label names no set.
    fn under(&self, key: [Label; 6]) -> u32 {
        let [input, _, rights @ ..] = key;
        let stands = |label: Label| self.stands[usize::from(label.0)];
        rights
            .iter()
            .fold(stands(input), |bits, label| bits & stands(*label))
    }

    /// [`first_match`] over one row's six labels, as ids of the pool the matcher was compiled for, with what the rules ahead of that match say of the row's open slots, given the label it `settled` to.
    fn first_match(&self, key: [Label; 6], settled: Label) -> Matched<'_> {
        let [input, slots @ ..] = key;
        let mut doubtful = false;
        for rule in self.by_input.get(&input.0).map_or(&[][..], Vec::as_slice) {
            let refusing = rule.slots.iter().zip(slots).position(|(class, label)| {
                class
                    .as_deref()
                    .is_some_and(|class| !admits(class, label.0))
            });
            let Some(refusing) = refusing else {
                return Matched {
                    rule: Some(rule),
                    doubtful,
                };
            };
            if slots[refusing].0 == self.na
                && rule.outcome != settled.0
                && !doubtful
                && self.open(&slots) <= refusing
            {
                let under = self.under(key);
                doubtful = (refusing..slots.len())
                    .all(|slot| rule.slots[slot].is_none() || rule.stands[slot] & under != 0);
            }
        }
        Matched {
            rule: None,
            doubtful,
        }
    }

    /// Labels for a row's open slots that make the rules give another outcome than the one the row `settled` to, and that outcome, or `None` when every continuation a text can hold after the row, under one of the combinations `under` of the sets, gets the right one. At each open slot it is enough to try the labels some rule still in play names there and one that none names, which only the rules open from that slot on can answer.
    fn wrong_continuation(
        &self,
        key: [Label; 6],
        settled: Label,
        under: u32,
    ) -> Option<(Vec<u16>, u16)> {
        let [input, slots @ ..] = key;
        let open = self.open(&slots);
        let fitting: Vec<&IndexedRule> = self
            .by_input
            .get(&input.0)?
            .iter()
            .filter(|rule| {
                rule.slots[..open].iter().zip(slots).all(|(class, label)| {
                    class.as_deref().is_none_or(|class| admits(class, label.0))
                })
            })
            .collect();
        let mut past = Vec::new();
        self.wrong_past(&fitting, open, (input.0, settled.0), under, &mut past)
            .map(|outcome| (past, outcome))
    }

    /// The part of [`IndexedMatcher::wrong_continuation`] from `slot` on, over the rules that admit the labels `past` puts in the open slots before it. On a wrong outcome, `past` is left holding the labels that give it.
    fn wrong_past(
        &self,
        rules: &[&IndexedRule],
        slot: usize,
        (input, settled): (u16, u16),
        under: u32,
        past: &mut Vec<u16>,
    ) -> Option<u16> {
        let reads = |rule: &IndexedRule| rule.slots[slot..].iter().any(Option::is_some);
        let answer = |rules: &mut dyn Iterator<Item = &&IndexedRule>| {
            let outcome = rules.next().map_or(input, |rule| rule.outcome);
            (outcome != settled).then_some(outcome)
        };
        if !rules.first().is_some_and(|rule| reads(rule)) {
            return answer(&mut rules.iter());
        }
        let mut named: Vec<u16> = rules
            .iter()
            .filter_map(|rule| rule.slots[slot].as_deref())
            .flatten()
            .copied()
            .filter(|&label| self.stands[usize::from(label)] & under != 0)
            .collect();
        named.sort_unstable();
        named.dedup();
        for label in named {
            let mut admitting = rules.iter().copied().filter(|rule| {
                rule.slots[slot]
                    .as_deref()
                    .is_none_or(|class| admits(class, label))
            });
            past.push(label);
            let wrong = if self.boundaries.contains(&label) {
                let ends = |rule: &&IndexedRule| rule.slots[slot + 1..].iter().all(Option::is_none);
                admitting
                    .find(ends)
                    .map_or(Some(input), |rule| Some(rule.outcome))
                    .filter(|outcome| *outcome != settled)
            } else {
                let admitting: Vec<&IndexedRule> = admitting.collect();
                let under = under & self.stands[usize::from(label)];
                self.wrong_past(&admitting, slot + 1, (input, settled), under, past)
            };
            if wrong.is_some() {
                return wrong;
            }
            past.pop();
        }
        answer(&mut rules.iter().filter(|rule| !reads(rule)))
    }

    /// The positions of input `input`'s rules in the table, which lie together, or an empty range at the front for an input with none.
    fn positions(&self, input: Label) -> Range<usize> {
        match self.by_input.get(&input.0).map(Vec::as_slice) {
            Some([first, .., last]) => first.position..last.position + 1,
            Some([only]) => only.position..only.position + 1,
            _ => 0..0,
        }
    }
}

fn admits(class: &[u16], label: u16) -> bool {
    if class.len() <= LINEAR_CLASS_MAX {
        class.contains(&label)
    } else {
        class.binary_search(&label).is_ok()
    }
}

#[cfg(test)]
fn first_match_rows_reference(
    rows: &LabelRows<'_>,
    rules: &[Rule],
    lefts: Option<&ReplayLefts>,
    keep: usize,
    dist: Option<&[u32]>,
) -> Result<Vec<Vec<usize>>, String> {
    let by_input = rules_by_input(rules);
    let mut failures: Vec<String> = Vec::new();
    let mut count = 0usize;
    let mut first_rows: Vec<Vec<usize>> = vec![Vec::new(); rules.len()];
    let mut ranks: Vec<Vec<u32>> = vec![Vec::new(); rules.len()];
    for row in 0..rows.len() {
        let key = rows.key(row);
        if let Some(lefts) = lefts
            && !lefts
                .get(key[0])
                .is_some_and(|covered| covered.contains(key[1]))
        {
            continue;
        }
        let mut predicted: &str = key[0];
        if let Some(position) = first_match(&by_input, key) {
            predicted = &rules[position].outcome;
            match dist {
                None => {
                    if first_rows[position].len() < keep {
                        first_rows[position].push(row);
                    }
                }
                Some(dist) => {
                    let rank = dist[row];
                    let kept = &mut first_rows[position];
                    let ranked = &mut ranks[position];
                    if kept.len() < keep || rank < *ranked.last().expect("a full list has a last") {
                        let at = ranked.partition_point(|held| *held <= rank);
                        ranked.insert(at, rank);
                        kept.insert(at, row);
                        if kept.len() > keep {
                            ranked.pop();
                            kept.pop();
                        }
                    }
                }
            }
        }
        let settled: &str = rows.outcome(row);
        if predicted != settled {
            count += 1;
            if failures.len() < 5 {
                failures.push(format!(
                    "{}: settlement says {settled}, rules say {predicted}",
                    key_repr(key)
                ));
            }
        }
    }
    if count > 0 {
        return Err(format!(
            "{count} first-match-wins replay mismatches: {}",
            failures.join("; ")
        ));
    }
    let unreachable: Vec<usize> = (0..rules.len())
        .filter(|position| first_rows[*position].is_empty())
        .collect();
    if unreachable.is_empty() {
        return Ok(first_rows);
    }
    let listed: Vec<String> = unreachable
        .iter()
        .take(5)
        .map(|position| rule_repr(&rules[*position]))
        .collect();
    Err(format!(
        "{} unreachable rule(s), which no replayed row first-matches: {}",
        unreachable.len(),
        listed.join("; ")
    ))
}

/// [`assert_outcome_partition`]'s replay, returning for every rule up to `keep` of the replayed rows that first-match it, as indices into `rows`. When `dist` ranks the rows by their chain lengths ([`crate::certificate::Chains::length`]), these are the rows with the shortest row chains, an unreached row ranking last. Otherwise they are the first rows in replay order. The errors are the assertion's: an outcome mismatch, or a rule no replayed row first-matches. The `IndexedMatcher` is built and dropped inside this call, so its build time and memory count toward the `partition` phase.
pub fn first_match_rows(
    rows: &LabelRows<'_>,
    rules: &[Rule],
    lefts: Option<&ReplayLefts>,
    keep: usize,
    dist: Option<&[u32]>,
) -> Result<Vec<Vec<usize>>, String> {
    let first_rows = first_match_rows_open(rows, rules, lefts, keep, dist)?;
    assert_reached(rules, |rule| !first_rows[rule].is_empty())?;
    Ok(first_rows)
}

/// The unreachable-rule error for the rules `reached` says no replayed row first-matches, or `Ok` when every rule is reached.
fn assert_reached(rules: &[Rule], reached: impl Fn(usize) -> bool) -> Result<(), String> {
    let unreachable: Vec<usize> = (0..rules.len()).filter(|&rule| !reached(rule)).collect();
    if unreachable.is_empty() {
        return Ok(());
    }
    let listed: Vec<String> = unreachable
        .iter()
        .take(5)
        .map(|position| rule_repr(&rules[*position]))
        .collect();
    Err(format!(
        "{} unreachable rule(s), which no replayed row first-matches: {}",
        unreachable.len(),
        listed.join("; ")
    ))
}

/// [`first_match_rows`] without its reachability check: a rule no replayed row first-matches gets an empty list. The replay returns, for every rule, up to `keep` of the replayed rows that first-match it, as indices into `rows`. When `dist` ranks the rows by their chain lengths ([`crate::certificate::Chains::length`]), these are the rows with the shortest row chains, an unreached row ranking last. Otherwise they are the first rows in replay order. The error is an outcome mismatch. The rows replayed are every row of each input and left pair `lefts` covers ([`replay`]).
pub fn first_match_rows_open(
    rows: &LabelRows<'_>,
    rules: &[Rule],
    lefts: Option<&ReplayLefts>,
    keep: usize,
    dist: Option<&[u32]>,
) -> Result<Vec<Vec<usize>>, String> {
    let mut covered: Vec<Range<usize>> = Vec::new();
    match lefts {
        None => covered.push(0..rows.len()),
        Some(lefts) => {
            let pair = |row: usize| (rows.base(row).input_glyph, rows.base(row).left);
            let mut start = 0;
            while start < rows.len() {
                let mut end = start + 1;
                while end < rows.len() && pair(end) == pair(start) {
                    end += 1;
                }
                if lefts
                    .get(&**rows.input_glyph(start))
                    .is_some_and(|covered| covered.contains(&**rows.left(start)))
                {
                    covered.push(start..end);
                }
                start = end;
            }
        }
    }
    replay(rows, rules, &covered, keep, dist)
}

/// What a first-match-wins replay found over some rows, taken in row order: for every rule of `rules`, a range of the table, up to `keep` of the rows that first-match it, those with the lowest rank, rows that tie keeping row order, each beside its rank; how many rows' first match gives another outcome than they settled to; the first [`NAMED_MISMATCHES`] of those; and the rows whose open slots are still to be tried ([`assert_continuations`]).
struct Tally {
    rules: Range<usize>,
    keep: usize,
    kept: Vec<Vec<(u32, usize)>>,
    mismatches: usize,
    named: Vec<Mismatch>,
    doubtful: Vec<DoubtfulRow>,
}

/// How many mismatched rows a failed replay names.
const NAMED_MISMATCHES: usize = 5;

/// A row whose first match, the rule at `rule` or none, gives another outcome than the row settled to.
struct Mismatch {
    key: [Label; 6],
    settled: Label,
    rule: Option<usize>,
}

/// A row the rules answer right as it stands, with a rule that may answer it wrong for some labels in its open slots ([`Matched::doubtful`]).
struct DoubtfulRow {
    row: usize,
    key: [Label; 6],
    settled: Label,
}

impl Tally {
    fn over(rules: Range<usize>, keep: usize) -> Self {
        Self {
            keep,
            kept: vec![Vec::new(); rules.len()],
            rules,
            mismatches: 0,
            named: Vec::new(),
            doubtful: Vec::new(),
        }
    }

    /// Matches one row and takes it into account. A row no rule matches keeps its input as its outcome.
    fn take(
        &mut self,
        matcher: &IndexedMatcher,
        row: usize,
        key: [Label; 6],
        settled: Label,
        rank: impl FnOnce() -> u32,
    ) {
        let Matched {
            rule: matched,
            doubtful,
        } = matcher.first_match(key, settled);
        if let Some(rule) = matched {
            let rank = rank();
            let kept = &mut self.kept[rule.position - self.rules.start];
            if kept.len() < self.keep || rank < kept.last().expect("a full list has a last").0 {
                let at = kept.partition_point(|(held, _)| *held <= rank);
                kept.insert(at, (rank, row));
                kept.truncate(self.keep);
            }
        }
        if matched.map_or(key[0].0, |rule| rule.outcome) != settled.0 {
            self.mismatches += 1;
            if self.named.len() < NAMED_MISMATCHES {
                self.named.push(Mismatch {
                    key,
                    settled,
                    rule: matched.map(|rule| rule.position),
                });
            }
        } else if doubtful {
            self.doubtful.push(DoubtfulRow { row, key, settled });
        }
    }

    /// This tally with that of `later`, rows all after this one's and rules of its own among this one's.
    fn and(mut self, later: Tally) -> Self {
        for (position, kept) in later.rules.zip(later.kept) {
            self.kept[position - self.rules.start] = kept;
        }
        self.mismatches += later.mismatches;
        self.named.extend(later.named);
        self.named.truncate(NAMED_MISMATCHES);
        self.doubtful.extend(later.doubtful);
        self
    }

    /// The rows kept for each rule and the doubtful ones, or an error naming the first mismatches.
    fn first_rows(self, labels: &LabelPool, rules: &[Rule]) -> Result<FirstRows, String> {
        if self.mismatches > 0 {
            let named: Vec<String> = self
                .named
                .iter()
                .map(|row| {
                    let key = key_repr(labels.spelled(&row.key));
                    let settled = labels.text(row.settled);
                    let predicted = row
                        .rule
                        .map_or(labels.text(row.key[0]), |rule| &rules[rule].outcome);
                    format!("{key}: settlement says {settled}, rules say {predicted}")
                })
                .collect();
            return Err(format!(
                "{} first-match-wins replay mismatches: {}",
                self.mismatches,
                named.join("; ")
            ));
        }
        let kept = self.kept.into_iter();
        Ok(FirstRows {
            of_rules: kept
                .map(|kept| kept.into_iter().map(|(_, row)| row).collect())
                .collect(),
            doubtful: self.doubtful,
        })
    }
}

/// A replay without a mismatch: the rows kept for each rule, as [`first_match_rows_open`] returns them, and the rows whose open slots are still to be tried ([`assert_continuations`]).
struct FirstRows {
    of_rules: Vec<Vec<usize>>,
    doubtful: Vec<DoubtfulRow>,
}

/// Requires the rules of `matcher` to give each of these rows its outcome whatever stands in its open slots ([`IndexedMatcher::wrong_continuation`]), under the combinations of the sets that reach the row (`reached`). It is apart from the replay because the table `every-set` loses, after the replay, the rules that answer no row a text reaches, and what counts is the rules it is written with.
fn assert_continuations(
    matcher: &IndexedMatcher,
    doubtful: &[DoubtfulRow],
    reached: impl Fn(usize) -> u32,
) -> Result<(), String> {
    let text = |id: u16| &*matcher.labels[usize::from(id)];
    let mut count = 0usize;
    let mut named: Vec<String> = Vec::new();
    for DoubtfulRow { row, key, settled } in doubtful {
        let under = matcher.under(*key) & reached(*row);
        let Some((past, outcome)) = matcher.wrong_continuation(*key, *settled, under) else {
            continue;
        };
        count += 1;
        if named.len() == NAMED_MISMATCHES {
            continue;
        }
        let past = if past.is_empty() {
            "a letter no rule names".to_owned()
        } else {
            past.into_iter().map(text).collect::<Vec<_>>().join(" ")
        };
        named.push(format!(
            "{}: settlement says {} whatever follows, rules say {} before {past} there",
            key_repr(key.map(|label| text(label.0))),
            text(settled.0),
            text(outcome)
        ));
    }
    if count > 0 {
        return Err(format!(
            "{count} first-match-wins replay mismatches: {}",
            named.join("; ")
        ));
    }
    Ok(())
}

/// The first-match-wins replay of the rows in `covered`, spans in row order, against the ordered rules: for every rule, up to `keep` of the replayed rows that first-match it, as indices into `rows`, those `dist` ranks lowest where it ranks the rows and otherwise the first, rows that tie keeping row order. A replayed row whose first match gives another outcome than it settled to is an error. A parked product's replay is [`replay_letters`].
fn replay(
    rows: &LabelRows<'_>,
    rules: &[Rule],
    covered: &[Range<usize>],
    keep: usize,
    dist: Option<&[u32]>,
) -> Result<Vec<Vec<usize>>, String> {
    let labels = rows.pool();
    let matcher = IndexedMatcher::new(labels, rules, None);
    let mut tally = Tally::over(0..rules.len(), keep);
    for row in covered.iter().cloned().flatten() {
        let settled = rows.product.outcomes[rows.base(row).settled.index()];
        let rank = || dist.map_or(0, |dist| dist[row]);
        tally.take(&matcher, row, rows.ids(row), settled, rank);
    }
    let first_rows = tally.first_rows(labels, rules)?;
    assert_continuations(&matcher, &first_rows.doubtful, |_| u32::MAX)?;
    Ok(first_rows.of_rules)
}

/// [`replay`] over a parked product, one input letter at a time, on `threads` threads: a tally for each of `letters`, in their order, each letter given as the spans of its rows the replay covers. A row's first match is one of its own input's rules, which lie together in the table, so the letters' tallies share no rule, and the whole replay's answer is theirs joined in order ([`Tally::and`]), whatever the threads.
///
/// The threads take the letters with the most rows first, so that none starts a long one last. Each holds the one block it is reading, decoded, a place in the chain stretches, and the rows its letters' rules keep, which the caller holds in the end; all of them read the same coded rows and the same matcher. One thread runs on the caller's own.
fn replay_letters(
    coded: Coded<'_>,
    outcomes: &[Label],
    lengths: &certificate::ChainLengths<'_>,
    matcher: &IndexedMatcher,
    letters: &[Vec<Range<usize>>],
    threads: usize,
) -> Vec<Tally> {
    let one = |spans: &Vec<Range<usize>>| {
        let mut lengths = lengths.clone();
        let mut block = OpenBlock::default();
        let mut tally: Option<Tally> = None;
        for row in spans.iter().cloned().flatten() {
            if !(block.first..block.first + block.fold.len()).contains(&row) {
                let at = coded.block_of(row);
                coded.decode(at..at + 1, &mut block);
            }
            let deep = &block.fold[row - block.first];
            let base = &block.class_rows[deep.class_row() as usize];
            let key = [
                base.input_glyph,
                base.left,
                base.right1,
                base.right2,
                deep.right3,
                deep.right4,
            ];
            let tally = tally.get_or_insert_with(|| {
                Tally::over(matcher.positions(base.input_glyph), certificate::ROW_CAP)
            });
            let settled = outcomes[base.settled.index()];
            tally.take(matcher, row, key, settled, || lengths.length(row));
        }
        tally.unwrap_or_else(|| Tally::over(0..0, certificate::ROW_CAP))
    };
    if threads <= 1 {
        return letters.iter().map(one).collect();
    }
    let mut work: Vec<(usize, &Vec<Range<usize>>)> = letters.iter().enumerate().collect();
    work.sort_by_key(|(_, spans)| Reverse(spans.iter().map(Range::len).sum::<usize>()));
    let mut tallies = claim_positions(&work, threads, |spans| Ok::<_, Infallible>(one(spans)))
        .unwrap_or_else(|never| match never {});
    tallies.sort_by_key(|(letter, _)| *letter);
    tallies.into_iter().map(|(_, tally)| tally).collect()
}

/// One rule as an error message names it: the input it rewrites, its five slots in replay order with `any` for an unconstrained one, the outcome it would write, and the first authored pointer that produced it.
pub(crate) fn rule_repr(rule: &Rule) -> String {
    let slots: Vec<String> = rule.slots().iter().map(|slot| slot_repr(slot)).collect();
    let provenance = match rule.provenance.first() {
        Some(line) => python_repr(line),
        None => "no provenance".to_owned(),
    };
    format!(
        "{} {} -> {}, from {provenance}",
        python_repr(&rule.input_glyph),
        python_tuple(&slots),
        python_repr(&rule.outcome)
    )
}

fn slot_repr(slot: &Option<Vec<Rc<str>>>) -> String {
    match slot {
        None => "any".to_owned(),
        Some(members) => {
            let names: Vec<&str> = members.iter().map(|member| &**member).collect();
            python_str_list(&names)
        }
    }
}

/// A list of strings in Python's repr, the form error messages use for a member set.
fn python_str_list(values: &[&str]) -> String {
    let quoted: Vec<String> = values.iter().map(|value| python_repr(value)).collect();
    format!("[{}]", quoted.join(", "))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::artifacts;
    use crate::crossconfig::{
        ForeignRow, SharedRules, Source, SourceRows, find_row, one_outcome_per_key,
    };
    use crate::fixpoint::{EnumerationModes, deep_class_id, enumerate_transitions};
    use crate::index::fixtures;
    use crate::types::{NotesId, Settled};

    /// The default modes, which the fixture is folded in.
    const DEFAULT_MODES: EnumerationModes = EnumerationModes {
        simulated_prospect: true,
        follower_prefer_slots: true,
        deep_classes: true,
    };

    #[test]
    fn an_open_slot_follows_a_letter_and_never_a_boundary() {
        assert_eq!(
            open_slot(&["qsSee", "L", "qsAt", "qsMay", "#NA", "#NA"]),
            Some(4)
        );
        assert_eq!(
            open_slot(&["qsSee", "L", "#EDGE", "#NA", "#NA", "#NA"]),
            None
        );
        assert_eq!(
            open_slot(&["qsSee", "L", "qsAt", "space", "#NA", "#NA"]),
            None
        );
        assert_eq!(open_slot(&["qsSee", "L", "a", "b", "c", "d"]), None);
    }

    /// The mini fixture's fixpoint and the tables it folds into.
    fn built() -> (SpecIndex, FixpointProduct, Folded) {
        let index = fixtures::mini();
        let product = enumerate_transitions(&index, &[], DEFAULT_MODES)
            .expect("the fixture's fixpoint closes and settles");
        let folded = fold_product(&index, product.clone()).expect("and folds");
        (index, product, folded)
    }

    #[test]
    fn the_fixtures_fixpoint_folds_into_rules_windows_and_join_rows() {
        let (_index, _product, folded) = built();
        assert!(!folded.decision.rules.is_empty());
        assert!(!folded.decision.transitions.is_empty());
        assert!(!folded.joins.rows.is_empty());
        assert!(!folded.decision.cited_provenance.is_empty());
    }

    /// A stance whose one exit goes `toward:` a letter outside the alphabet loses to the next stance, and the rule that says so cites the exit's row. The row never fires, and the table lists it among the records cited all the same.
    #[test]
    fn a_record_only_a_rule_cites_is_among_the_records_cited() {
        let row = |overrides: &[(&str, &str)]| {
            fixtures::map(&[("baseline", &fixtures::row("baseline", overrides))])
        };
        let toward = fixtures::condition(&[("family", &fixtures::names(&["qsOoze"]))]);
        let scoped = row(&[
            ("scope", &fixtures::seq(&[&toward])),
            ("provenance", r#"["qsPea.yaml","exits.baseline"]"#),
        ]);
        let stance = |name: &str, side: &str, rows: &str| {
            fixtures::stance(name, &[("surface", &fixtures::surface(&[(side, rows)]))])
        };
        let pea = fixtures::rune(
            "qsPea",
            &[(
                "stances",
                &fixtures::map(&[
                    ("scoped", &stance("scoped", "exits", &scoped)),
                    ("free", &stance("free", "exits", &row(&[]))),
                ]),
            )],
        );
        let tea = fixtures::rune(
            "qsTea",
            &[(
                "stances",
                &fixtures::map(&[("plain", &stance("plain", "entries", &row(&[])))]),
            )],
        );
        let index = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsPea", &pea), ("qsTea", &tea)]),
            &fixtures::four_family_registry(),
        ));
        let product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let record = "qsPea.yaml:exits.baseline".to_owned();
        assert!(
            !product.cited_provenance.contains(&record),
            "it never fires"
        );
        let decision = fold_product(&index, product).expect("and folds").decision;
        assert!(
            decision
                .rules
                .iter()
                .any(|rule| rule.provenance.contains(&record))
        );
        let named = decision
            .cited_provenance
            .iter()
            .filter(|cited| **cited == record);
        assert_eq!(named.count(), 1);
    }

    /// The ordered rules predict every row under the whole-table replay, which the fixture is small enough to afford, and under the reduced replay the build runs.
    #[test]
    fn every_enumerated_row_is_what_the_ordered_rules_predict() {
        let (_index, mut product, folded) = built();
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        assert_outcome_partition(&rows, &folded.decision.rules, None)
            .expect("first-match-wins over the whole table");
        assert_outcome_partition(&rows, &folded.decision.rules, Some(&folded.replay_lefts))
            .expect("and over the reduction the build replays");
    }

    #[test]
    fn production_proof_preserves_reference_row_chains_matches_rows_failures_and_certificates() {
        let (index, mut product, folded) = built();
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let rules = &folded.decision.rules;
        let by_input = rules_by_input(rules);
        let indexed = IndexedMatcher::new(rows.pool(), rules, None);
        for row in 0..rows.len() {
            assert_eq!(
                first_match(&by_input, rows.key(row)),
                indexed
                    .first_match(rows.ids(row), Label(0))
                    .rule
                    .map(|rule| rule.position),
                "{}",
                key_repr(rows.key(row))
            );
        }

        let reference_chains = certificate::RowChains::over_reference(&rows);
        let chains = certificate::RowChains::over(&rows);
        certificate::assert_same_chains(&reference_chains, &chains);
        let reference_rows = first_match_rows_reference(
            &rows,
            rules,
            Some(&folded.replay_lefts),
            certificate::ROW_CAP,
            Some(reference_chains.dist()),
        )
        .expect("the reference replay accepts the folded rules");
        let production_rows = first_match_rows(
            &rows,
            rules,
            Some(&folded.replay_lefts),
            certificate::ROW_CAP,
            Some(chains.dist()),
        )
        .expect("the production replay accepts the folded rules");
        assert_eq!(reference_rows, production_rows);
        let mut options = WindowOptions::new(&index).expect("the fixture has valid options");
        let reference_certificates = certificate::certify(
            &index,
            &mut options,
            &reference_chains,
            &rows,
            rules,
            &reference_rows,
            &mut certificate::no_guards,
        )
        .expect("the reference proof certifies the folded rules");
        assert_eq!(reference_certificates, folded.decision.certificates);

        let mut cases: Vec<Vec<Rule>> = vec![rules.clone()];
        let mut shadowed = rules.clone();
        shadowed.push(rules.last().expect("the fixture folds rules").clone());
        cases.push(shadowed);
        let mut outcome_mismatch = rules.clone();
        outcome_mismatch[0].outcome = Rc::from("qsWrong.outcome");
        cases.push(outcome_mismatch);
        let mut omitted = rules.clone();
        omitted.remove(0);
        cases.push(omitted);
        let mut reordered = rules.clone();
        reordered.swap(0, 1);
        cases.push(reordered);

        for (case, rules) in cases.iter().enumerate() {
            for lefts in [None, Some(&folded.replay_lefts)] {
                let reference = first_match_rows_reference(
                    &rows,
                    rules,
                    lefts,
                    certificate::ROW_CAP,
                    Some(chains.dist()),
                );
                let production = first_match_rows(
                    &rows,
                    rules,
                    lefts,
                    certificate::ROW_CAP,
                    Some(chains.dist()),
                );
                assert_eq!(
                    reference,
                    production,
                    "case {case}, reduced={}",
                    lefts.is_some()
                );
            }
        }
    }

    /// A rule no row reaches is dead GSUB, so the replay fails on it. A backtrack naming a left the fixture never enumerates matches nothing, so every prediction is unchanged and only the reachability check fails.
    #[test]
    fn a_rule_no_replayed_row_first_matches_is_refused() {
        let (_index, mut product, folded) = built();
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let input = Rc::clone(&folded.decision.rules[0].input_glyph);
        let mut rules = folded.decision.rules.clone();
        rules.push(Rule {
            input_glyph: Rc::clone(&input),
            backtrack: Some(vec![Rc::from("qsNever.loop")]),
            look1: None,
            look2: None,
            look3: None,
            look4: None,
            outcome: Rc::clone(&input),
            provenance: vec!["a dead rule".into()],
            joint: false,
        });
        let message = assert_outcome_partition(&rows, &rules, Some(&folded.replay_lefts))
            .expect_err("a rule no row reaches is refused");
        assert!(
            message.contains("1 unreachable rule(s), which no replayed row first-matches"),
            "{message}"
        );
        assert!(message.contains("qsNever.loop"), "{message}");
        assert!(message.contains("a dead rule"), "{message}");
    }

    /// A duplicate of the last rule matches the same rows as the original, which precedes it, so first-match-wins never reaches the duplicate and every prediction is unchanged.
    #[test]
    fn a_shadowed_duplicate_is_refused() {
        let (_index, mut product, folded) = built();
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let mut rules = folded.decision.rules.clone();
        let twin = rules.last().expect("the fixture folds rules").clone();
        rules.push(twin);
        let message = assert_outcome_partition(&rows, &rules, Some(&folded.replay_lefts))
            .expect_err("a shadowed duplicate is refused");
        assert!(
            message.contains("no replayed row first-matches"),
            "{message}"
        );
    }

    /// A parked product's replay keeps the same rows for each rule, and fails with the same words, on any number of threads as the replay of the whole rows does on one: over the table as folded, and over it with one rule or another dropped, swapped with the next of its input, or given another outcome, and over it with a rule of every input given another, whose failure names the first letters' rows whichever letter a thread took first.
    #[test]
    fn a_replay_split_by_letter_answers_as_the_whole_one_does() {
        let index = crate::every_set::fixture::index_of(&crate::every_set::fixture::busy_letters());
        let product = enumerate_transitions(&index, &[], DEFAULT_MODES).expect("it closes");
        let folded = fold_product(&index, product.clone()).expect("and folds");
        let whole = Prepared::new(product.clone(), None).expect("the product prepares");
        let parked = Prepared::new(product, None)
            .and_then(Prepared::park)
            .expect("the product parks");
        let rows = whole.rows();
        let dist: Vec<u32> = (0..rows.len())
            .map(|row| certificate::Chains::length(whole.chains(), row))
            .collect();
        let rules = &folded.decision.rules;
        let mut tables: Vec<Vec<Rule>> = vec![rules.clone()];
        for at in (0..rules.len()).step_by(rules.len() / 24) {
            let mut dropped = rules.clone();
            dropped.remove(at);
            tables.push(dropped);
            let mut wrong = rules.clone();
            wrong[at].outcome = Rc::from("qsNowhere");
            tables.push(wrong);
            if rules
                .get(at + 1)
                .is_some_and(|next| next.input_glyph == rules[at].input_glyph)
            {
                let mut swapped = rules.clone();
                swapped.swap(at, at + 1);
                tables.push(swapped);
            }
        }
        let mut every_letter = rules.clone();
        for at in 0..rules.len() {
            if at == 0 || rules[at - 1].input_glyph != rules[at].input_glyph {
                every_letter[at].outcome = Rc::from("qsNowhere");
            }
        }
        tables.push(every_letter);
        let lefts = &folded.replay_lefts;
        let (mut failed, mut widest) = (0, 0);
        for table in &tables {
            let expected =
                first_match_rows_open(&rows, table, Some(lefts), certificate::ROW_CAP, Some(&dist));
            failed += usize::from(expected.is_err());
            for threads in [0, 1, 2, 5, 64] {
                let split = parked.first_rows(table, lefts, threads, None);
                widest = widest.max(split.as_ref().map_or(0, |(_, threads)| *threads));
                assert_eq!(
                    split.map(|(first, _)| first.of_rules),
                    expected,
                    "{threads} threads"
                );
            }
        }
        assert!(failed > 24, "{failed} of {} tables fail", tables.len());
        assert!(
            (5..64).contains(&widest),
            "no more threads than letters: {widest}"
        );
    }

    /// A negative control for the reduction: every single-rule drop, adjacent swap and widened first-lookahead class that the whole-table replay catches, the reduced replay catches too. A perturbation that neither catches touches a redundant rule, which says something about the fold and nothing about the reduction.
    #[test]
    fn the_reduced_replay_catches_what_the_whole_table_replay_catches() {
        let (_index, mut product, folded) = built();
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let rules = &folded.decision.rules;
        let mut perturbations: Vec<Vec<Rule>> = Vec::new();
        for position in 0..rules.len() {
            let mut dropped = rules.clone();
            dropped.remove(position);
            perturbations.push(dropped);
        }
        for position in 0..rules.len() - 1 {
            let mut swapped = rules.clone();
            swapped.swap(position, position + 1);
            perturbations.push(swapped);
        }
        for position in 0..rules.len() {
            if rules[position].look1.is_none() {
                continue;
            }
            let mut widened = rules.clone();
            widened[position].look1 = None;
            perturbations.push(widened);
        }
        let mut noticed = 0;
        for perturbed in &perturbations {
            if assert_outcome_partition(&rows, perturbed, Some(&folded.replay_lefts)).is_err() {
                noticed += 1;
                continue;
            }
            assert!(
                assert_outcome_partition(&rows, perturbed, None).is_ok(),
                "a perturbation the whole-table replay catches slipped past the reduced one"
            );
        }
        assert!(
            noticed > 0,
            "{noticed} of {} perturbations noticed",
            perturbations.len()
        );
        let reduced = folded.replay_lefts.iter().any(|(input, lefts)| {
            let all: HashSet<&str> = folded
                .decision
                .transitions
                .iter()
                .filter(|row| folded.decision.labels.text(row.input_glyph) == input)
                .map(|row| &**folded.decision.labels.text(row.left))
                .collect();
            lefts.len() < all.len()
        });
        assert!(
            reduced,
            "the fixture stopped reducing, so the control proves nothing"
        );
    }

    /// The rule-ordering convention that `engine/test_table.py`'s `test_boundary_rows_lead_their_groups` also checks: within one (input, backtrack) group, the boundary-outcome rule with `uni200C` explicit in its class precedes every letter-lookahead rule, and the slot-dropped fallback comes last.
    #[test]
    fn a_boundary_rule_leads_its_group_and_the_slot_dropped_fallback_ends_it() {
        let (_index, _product, folded) = built();
        /// One (input, backtrack) group and the rules it holds, in emission order.
        type Group<'a> = (&'a str, &'a Option<Vec<Rc<str>>>, Vec<&'a Rule>);
        let mut groups: Vec<Group<'_>> = Vec::new();
        for rule in &folded.decision.rules {
            match groups.iter_mut().find(|(input, backtrack, _)| {
                *input == &*rule.input_glyph && *backtrack == &rule.backtrack
            }) {
                Some((_, _, held)) => held.push(rule),
                None => groups.push((&rule.input_glyph, &rule.backtrack, vec![rule])),
            }
        }
        let boundary: Vec<Rc<str>> = BOUNDARY_LOOKAHEAD_CLASS
            .iter()
            .map(|l| Rc::from(*l))
            .collect();
        let mut saw_boundary = false;
        for (_input, _backtrack, rules) in &groups {
            let leading: Vec<usize> = (0..rules.len())
                .filter(|position| {
                    rules[*position].look1.as_ref() == Some(&boundary)
                        && rules[*position].look2.is_none()
                })
                .collect();
            let lettered: Vec<usize> = (0..rules.len())
                .filter(|position| {
                    rules[*position]
                        .look1
                        .as_ref()
                        .is_some_and(|look| look != &boundary)
                })
                .collect();
            let fallback: Vec<usize> = (0..rules.len())
                .filter(|position| {
                    rules[*position].look1.is_none() && rules[*position].look2.is_none()
                })
                .collect();
            if let (Some(first), Some(letter)) = (leading.first(), lettered.first()) {
                saw_boundary = true;
                assert!(first < letter, "a boundary rule follows a letter rule");
            }
            if let Some(last) = fallback.last() {
                assert_eq!(
                    *last,
                    rules.len() - 1,
                    "the slot-dropped fallback is not last"
                );
            }
        }
        assert!(saw_boundary, "the fixture stopped emitting boundary rules");
    }

    /// The prospect pass never clears a joint flag the fixpoint set. The four-family fixture reaches no divergent window of its own, so this is all it can check. [`tests::a_prospect_the_follower_contradicts_flags_its_row_joint`] checks the flag itself over a hand-built product.
    #[test]
    fn the_prospect_pass_raises_joints_and_clears_none() {
        let (_index, product, folded) = built();
        let before: Vec<bool> = product.transitions.iter().map(|row| row.joint).collect();
        let after: Vec<bool> = folded
            .decision
            .transitions
            .iter()
            .map(|row| row.joint)
            .collect();
        assert_eq!(before.len(), after.len());
        assert!(before.iter().zip(&after).all(|(was, now)| *now || !*was));
    }

    /// The join rows are sorted and distinct, and at least one break row has extension 0.
    #[test]
    fn the_join_rows_are_sorted_and_distinct() {
        let (_index, _product, folded) = built();
        let rows = &folded.joins.rows;
        let mut sorted = rows.clone();
        sorted.sort();
        assert_eq!(rows, &sorted);
        sorted.dedup();
        assert_eq!(rows.len(), sorted.len());
        assert!(
            rows.iter()
                .any(|row| row.junction == "break" && row.extension == 0)
        );
    }

    /// The table's cells beside each boundary are the sorted outcomes of the rows whose first right slot is that boundary and of the rows whose left is: no cell before one has a live exit, no cell after one has a live entry, and a cell after a ZWNJ carries the lock exactly when its rune has an entry on some stance.
    #[test]
    fn the_boundary_cells_are_the_outcomes_beside_each_boundary() {
        let (index, product, folded) = built();
        let decision = &folded.decision;
        for (boundary, got_before, got_after) in [
            (ZWNJ_LABEL, &decision.zwnj_before, &decision.zwnj_after),
            (
                crate::fixpoint::EDGE_LABEL,
                &decision.edge_before,
                &decision.edge_after,
            ),
            (
                NAMER_DOT_LABEL,
                &decision.namer_dot_before,
                &decision.namer_dot_after,
            ),
        ] {
            let mut before: Vec<String> = Vec::new();
            let mut after: Vec<String> = Vec::new();
            for row in &product.transitions {
                let cell = &product.settled(row).cell;
                if &**product.labels.text(row.right1) == boundary {
                    assert!(
                        cell.exit.is_none(),
                        "a cell before {boundary} keeps no exit"
                    );
                    before.push(product.outcome(row).to_string());
                }
                if &**product.labels.text(row.left) == boundary {
                    assert!(
                        cell.entry.is_none(),
                        "a cell after {boundary} takes no entry"
                    );
                    if boundary == ZWNJ_LABEL {
                        assert_eq!(
                            cell.adjustments.contains(&AdjustmentToken::Locked),
                            index.is_entry_bearing(cell.rune),
                            "the ZWNJ lock is on exactly the cells of runes with an entry"
                        );
                    }
                    after.push(product.outcome(row).to_string());
                }
            }
            for cells in [&mut before, &mut after] {
                cells.sort();
                cells.dedup();
            }
            assert!(
                !before.is_empty() && !after.is_empty(),
                "the fixture enumerates windows beside {boundary}"
            );
            assert_eq!(got_before, &before);
            assert_eq!(got_after, &after);
        }
        let beside = boundary_cells(&product);
        assert_eq!(beside.zwnj.0, decision.zwnj_before);
        assert_eq!(beside.edge.1, decision.edge_after);
        assert_eq!(beside.namer_dot.0, decision.namer_dot_before);
    }

    /// Two folds of one product write the same bytes, and dropping a rule or a row changes the table digest.
    #[test]
    fn the_artifacts_are_diff_stable_and_the_digest_covers_them() {
        let (index, product, folded) = built();
        let twice = fold_product(&index, product).expect("the same product folds the same way");
        assert_eq!(
            artifacts::settlement_tsv(&folded.decision),
            artifacts::settlement_tsv(&twice.decision)
        );
        assert_eq!(
            artifacts::join_tsv(&folded.joins),
            artifacts::join_tsv(&twice.joins)
        );
        let whole = artifacts::table_digest(&index, &folded.decision, &folded.joins);
        assert_eq!(
            whole,
            artifacts::table_digest(&index, &twice.decision, &twice.joins)
        );
        let mut fewer_rules = twice.decision;
        fewer_rules.rules.pop();
        let mut fewer_rows = fold_product(&index, {
            let (_i, product, _f) = built();
            product
        })
        .expect("a third fold")
        .decision;
        let mut rows: Vec<TransitionRow> = fewer_rows.transitions.iter().collect();
        rows.pop();
        fewer_rows.transitions = rows.into();
        let digests: HashSet<String> = [
            whole,
            artifacts::table_digest(&index, &fewer_rules, &folded.joins),
            artifacts::table_digest(&index, &fewer_rows, &folded.joins),
        ]
        .into_iter()
        .collect();
        assert_eq!(digests.len(), 3);
    }

    /// Builds products by hand for what the four-family fixture is too small to reach: a divergent prospect, a deep-class row, a ZWNJ left beside a committed one, a lock output, and the fold's errors.
    ///
    /// **Every input glyph names a rune the fixture models**, because the fold returns an error for a name the spec models no rune for. The other slots' labels are synthetic, because nothing resolves them. Every row settles into the bench's one cell unless it is given another, so the reachable-cells cross-check passes unless a test breaks it.
    struct Bench {
        index: SpecIndex,
        cell: CellId,
        junction: crate::model::Sym,
        settled_records: RefCell<Vec<Settled>>,
        labels: RefCell<LabelPool>,
        outcomes: RefCell<Vec<Label>>,
    }

    impl Bench {
        fn new() -> Self {
            Self::over(fixtures::mini())
        }

        /// The bench over the same letters, where `qsPea` has a record that tells one kind of boundary on its left from another.
        fn telling_boundaries_apart() -> Self {
            let record = fixtures::record(&[
                ("kind", "\"prefer\""),
                ("mode", "\"absolute\""),
                ("cell", &fixtures::map(&[("exit", "\"none\"")])),
                ("when", &fixtures::when(&[("word", "\"initial\"")])),
            ]);
            let dump = fixtures::mini_dump();
            let index = fixtures::index_of(&dump.replacen(
                "\"prefer\":[]",
                &format!("\"prefer\":[{record}]"),
                1,
            ));
            assert!(index.tells_left_boundaries_apart(fixtures::sym(&index, "qsPea")));
            Self::over(index)
        }

        fn over(index: SpecIndex) -> Self {
            let cell = CellId {
                rune: fixtures::sym(&index, "qsPea"),
                stance: fixtures::sym(&index, "half"),
                entry: None,
                exit: Some(fixtures::sym(&index, "baseline")),
                adjustments: Vec::new(),
            };
            let junction = fixtures::sym(&index, "baseline");
            Self {
                index,
                cell,
                junction,
                settled_records: RefCell::new(Vec::new()),
                labels: RefCell::new(LabelPool::default()),
                outcomes: RefCell::new(Vec::new()),
            }
        }

        /// Appends a settled record and its outcome to the bench's tables, which every product the bench builds carries, and returns its index.
        fn push_settled(&self, settled: Settled, outcome: &str) -> SettledId {
            let mut settled_records = self.settled_records.borrow_mut();
            let id = SettledId::at(settled_records.len());
            settled_records.push(settled);
            self.outcomes
                .borrow_mut()
                .push(self.labels.borrow_mut().intern(outcome));
            id
        }

        /// One row from its six key labels and its outcome label, the prospect its trace claimed, and whether it committed a junction.
        fn row(&self, labels: [&str; 7], prospect: i8, joins: bool) -> TransitionRow {
            let [input_glyph, left, right1, right2, right3, right4, _] = {
                let mut pool = self.labels.borrow_mut();
                labels.map(|text| pool.intern(text))
            };
            TransitionRow {
                input_glyph,
                left,
                right1,
                right2,
                right3,
                right4,
                settled: self.push_settled(
                    Settled {
                        cell: self.cell.clone(),
                        junction: joins.then_some(self.junction),
                        extension: 0,
                    },
                    labels[6],
                ),
                left_settled: None,
                provenance: NotesId::at(0),
                prospect,
                joint: false,
            }
        }

        /// The rows a fixpoint enumerates beside a row whose lookahead reaches the end of the buffer: the same window with each boundary glyph in that slot, settling the same way. No GSUB lookup can see `#EDGE`, so the fold writes the boundary rule over [`BOUNDARY_LOOKAHEAD_CLASS`]. A hand-built product with only the `#EDGE` row would leave that rule unreached, and the fold would return an error for it.
        fn edge_kin(&self, labels: [&str; 7]) -> Vec<TransitionRow> {
            let slot = (2..6)
                .find(|slot| labels[*slot] == "#EDGE")
                .expect("the row reaches the edge of the buffer somewhere");
            BOUNDARY_LOOKAHEAD_CLASS
                .iter()
                .map(|glyph| {
                    let mut kin = labels;
                    kin[slot] = glyph;
                    self.row(kin, 0, false)
                })
                .collect()
        }

        /// A default block beside the committed blocks: every boundary left, the ZWNJ among them, with the same near lookahead and the same end-of-run row, which settles to the bare input. A fixpoint files a ZWNJ left's rows under the input's lock output and the other boundary lefts' under the raw input; to the fold a ZWNJ left is a boundary left wherever it stands, so the bench keeps the four together. A hand-built product needs the whole block, not only a `#EDGE` left, because the fold writes these rules over the boundary glyphs, and it returns an error for any of them that no replayed row reaches.
        fn boundary_block(&self, input: &str, near: &str, outcome: &str) -> Vec<TransitionRow> {
            let mut rows = Vec::new();
            for left in ["#EDGE", "space", "periodcentered", "uni200C"] {
                rows.push(self.row([input, left, near, "#NA", "#NA", "#NA", outcome], 0, false));
                rows.push(self.row([input, left, "#EDGE", "#NA", "#NA", "#NA", input], 0, false));
                rows.extend(self.edge_kin([input, left, "#EDGE", "#NA", "#NA", "#NA", input]));
            }
            rows
        }

        /// The bench cell with the given adjustments, so two rows under one left can have different entry extensions and produce two join rows that tie on (left, right, junction).
        fn adjusted(&self, adjustments: Vec<AdjustmentToken>) -> CellId {
            CellId {
                adjustments,
                ..self.cell.clone()
            }
        }

        /// One row whose left committed a junction. The join fold skips rows without `left_settled`, and [`Bench::row`] leaves it absent, so a product of those rows folds into no join rows.
        fn joined(&self, labels: [&str; 7], cell: CellId, left_extension: i64) -> TransitionRow {
            let mut row = self.row(labels, 0, false);
            row.settled = self.push_settled(
                Settled {
                    cell,
                    junction: None,
                    extension: 0,
                },
                labels[6],
            );
            row.left_settled = Some(self.push_settled(
                Settled {
                    cell: self.cell.clone(),
                    junction: Some(self.junction),
                    extension: left_extension,
                },
                labels[1],
            ));
            row
        }

        /// The rows as a product whose only cell is the bench cell, sorted into key order. No bench row has provenance, so the provenance table holds only the empty list.
        fn product(
            &self,
            rows: Vec<TransitionRow>,
            deep_classes: Vec<(String, Vec<String>)>,
        ) -> FixpointProduct {
            self.product_of(rows, deep_classes, vec![self.cell.clone()])
        }

        /// The same with an explicit cell list, for rows that settle into other cells. The reachable-cells cross-check compares the rows against this list, so it must include every cell a row uses.
        fn product_of(
            &self,
            mut rows: Vec<TransitionRow>,
            deep_classes: Vec<(String, Vec<String>)>,
            cells: Vec<CellId>,
        ) -> FixpointProduct {
            let labels = self.labels.borrow().clone();
            rows.sort_by(|left, right| left.key(&labels).cmp(&right.key(&labels)));
            FixpointProduct {
                config: "default".to_owned(),
                transitions: rows,
                deep_classes,
                cited_provenance: Vec::new(),
                cells,
                settled_records: self.settled_records.borrow().clone(),
                labels,
                outcomes: self.outcomes.borrow().clone(),
                notes: vec![Vec::new()],
                passed_over: Vec::new(),
            }
        }
    }

    /// A row whose optimistic prospect claims a junction that the follower's settled choice does not make is flagged joint, and the follower's row is not.
    #[test]
    fn a_prospect_the_follower_contradicts_flags_its_row_joint() {
        let bench = Bench::new();
        let product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", "#NA", "#NA", "qsIt.x"],
                    1,
                    true,
                ),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "#EDGE", "#NA", "#NA", "qsMay.y"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        let folded = fold_product(&bench.index, product).expect("the hand-built product folds");
        let flagged: Vec<(&str, bool)> = folded
            .decision
            .transitions
            .iter()
            .map(|row| (&**folded.decision.labels.text(row.input_glyph), row.joint))
            .collect();
        assert_eq!(flagged, [("qsIt", true), ("qsMay", false)]);
    }

    /// The same window with a prospect the follower's settled choice confirms is not flagged.
    #[test]
    fn a_prospect_the_follower_confirms_leaves_its_row_alone() {
        let bench = Bench::new();
        let product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", "#NA", "#NA", "qsIt.x"],
                    0,
                    true,
                ),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "#EDGE", "#NA", "#NA", "qsMay.y"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        let folded = fold_product(&bench.index, product).expect("the hand-built product folds");
        assert!(folded.decision.transitions.iter().all(|row| !row.joint));
    }

    /// A row that carries a right3 compares its prospect only with the followers whose right2 is that label, and a row whose right3 is `#NA` compares it with every follower.
    #[test]
    fn a_prospect_meets_only_the_followers_its_right3_admits() {
        let bench = Bench::new();
        let leader = |right3: &'static str| {
            bench.row(
                ["qsIt", "#EDGE", "qsMay", "C", right3, "#NA", "qsIt.x"],
                1,
                true,
            )
        };
        let mut product = bench.product(
            vec![
                leader("#NA"),
                leader("D"),
                leader("E"),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "D", "#NA", "#NA", "qsMay.y"],
                    0,
                    true,
                ),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "E", "#NA", "#NA", "qsMay.y"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        let mut rows = expand(&mut product);
        flag_prospect_joints(&product, &mut rows);
        let flagged: Vec<(&str, &str, &str, bool)> = rows
            .iter()
            .map(|row| {
                let base = &product.transitions[row.class_row() as usize];
                (
                    &**product.labels.text(base.input_glyph),
                    &**product.labels.text(base.right2),
                    &**product.labels.text(row.right3),
                    row.joint(),
                )
            })
            .collect();
        assert_eq!(
            flagged,
            [
                ("qsIt", "C", "#NA", true),
                ("qsIt", "C", "D", false),
                ("qsIt", "C", "E", true),
                ("qsMay", "D", "#NA", false),
                ("qsMay", "E", "#NA", false),
            ]
        );
    }

    /// A product with two deep classes at the third slot, each settling to its own outcome, plus the boundary rows the fold needs. Each class should compile to one look3 rule holding its whole member set. Returns the bench, the product, and the two class tokens.
    fn deep_bench() -> (Bench, FixpointProduct, [String; 2]) {
        let bench = Bench::new();
        let first = deep_class_id(&["D".to_owned(), "E".to_owned()]);
        let second = deep_class_id(&["F".to_owned(), "G".to_owned()]);
        let product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", &first, "#NA", "qsIt.x"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", &second, "#NA", "qsIt.y"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "#EDGE", "#NA", "#NA", "qsIt.z"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.b"],
                    0,
                    false,
                ),
            ]
            .into_iter()
            .chain(bench.edge_kin(["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.b"]))
            .chain(bench.edge_kin(["qsIt", "#EDGE", "qsMay", "#EDGE", "#NA", "#NA", "qsIt.z"]))
            .collect(),
            vec![
                (first.clone(), vec!["D".to_owned(), "E".to_owned()]),
                (second.clone(), vec!["F".to_owned(), "G".to_owned()]),
            ],
        );
        (bench, product, [first, second])
    }

    #[test]
    fn indexed_membership_preserves_overlap_guards_and_identity() {
        let bench = Bench::new();
        let third = deep_class_id(&["D".to_owned(), "E".to_owned()]);
        let fourth = deep_class_id(&["F".to_owned(), "G".to_owned()]);
        let mut product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", &third, &fourth, "same"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "uni200C", "qsMay", "C", &third, &fourth, "qsIt"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsTea", "Direct", "D", "F", "direct"],
                    0,
                    false,
                ),
            ],
            vec![
                (third, vec!["D".to_owned(), "E".to_owned()]),
                (fourth, vec!["F".to_owned(), "G".to_owned()]),
            ],
        );
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let wide_edge: Vec<Rc<str>> = [
            "#EDGE", "edge-a", "edge-b", "edge-c", "edge-d", "edge-e", "edge-f", "edge-g",
            "edge-h", "edge-i",
        ]
        .into_iter()
        .map(Rc::from)
        .collect();
        let rules = vec![
            Rule {
                input_glyph: Rc::from("qsIt"),
                backtrack: Some(wide_edge.clone()),
                look1: Some(vec![Rc::from("qsMay")]),
                look2: Some(vec![Rc::from("C")]),
                look3: Some(vec![Rc::from("D")]),
                look4: Some(vec![Rc::from("F"), Rc::from("G")]),
                outcome: Rc::from("same"),
                provenance: vec!["partial overlap first".to_owned()],
                joint: false,
            },
            Rule {
                input_glyph: Rc::from("qsIt"),
                backtrack: Some(wide_edge.clone()),
                look1: Some(vec![Rc::from("qsMay")]),
                look2: Some(vec![Rc::from("C")]),
                look3: Some(vec![Rc::from("D"), Rc::from("E")]),
                look4: Some(vec![Rc::from("G")]),
                outcome: Rc::from("same"),
                provenance: vec!["same outcome, distinct rule".to_owned()],
                joint: false,
            },
            Rule {
                input_glyph: Rc::from("qsIt"),
                backtrack: Some(vec![Rc::from("uni200C")]),
                look1: Some(vec![Rc::from("qsMay")]),
                look2: Some(vec![Rc::from("C")]),
                look3: Some(vec![Rc::from("D"), Rc::from("E")]),
                look4: Some(vec![Rc::from("F"), Rc::from("G")]),
                outcome: Rc::from("qsIt"),
                provenance: vec!["ZWNJ guard".to_owned()],
                joint: false,
            },
            Rule {
                input_glyph: Rc::from("qsIt"),
                backtrack: Some(wide_edge),
                look1: Some(vec![Rc::from("qsTea")]),
                look2: Some(
                    [
                        "Direct", "near-a", "near-b", "near-c", "near-d", "near-e", "near-f",
                        "near-g", "near-h", "near-i",
                    ]
                    .into_iter()
                    .map(Rc::from)
                    .collect(),
                ),
                look3: Some(vec![Rc::from("D")]),
                look4: Some(vec![Rc::from("F")]),
                outcome: Rc::from("direct"),
                provenance: vec!["direct deep labels".to_owned()],
                joint: false,
            },
        ];
        let by_input = rules_by_input(&rules);
        let indexed = IndexedMatcher::new(rows.pool(), &rules, None);
        let mut saw_identity = false;
        for row in 0..rows.len() {
            let key = rows.key(row);
            let reference = first_match(&by_input, key);
            assert_eq!(
                reference,
                indexed
                    .first_match(rows.ids(row), Label(0))
                    .rule
                    .map(|rule| rule.position),
                "{}",
                key_repr(key)
            );
            let expected = if key[1] == "uni200C" {
                Some(2)
            } else if key[2] == "qsTea" {
                Some(3)
            } else if key[4] == "D" {
                Some(0)
            } else if key[5] == "G" {
                Some(1)
            } else {
                saw_identity = true;
                None
            };
            assert_eq!(reference, expected, "{}", key_repr(key));
        }
        assert!(
            saw_identity,
            "the fixture stopped exercising input fallback"
        );
    }

    /// Over the table `every-set`, a row's open slots are tried with the copies its own letters agree with on the sets, and with those of a combination that reaches the row, each beside the copies put before it.
    #[test]
    fn an_open_slot_is_tried_with_the_copies_a_text_can_hold_there() {
        let every = every_set::fixture::index_of(&every_set::fixture::letters())
            .every_set()
            .expect("the spec derives");
        let mut labels = LabelPool::default();
        let settled = labels.intern("qsPea.right");
        let key = ["qsPea", "qsTea.sole", "qsTea@ss03", "#NA", "#NA", "#NA"];
        let row = DoubtfulRow {
            row: 0,
            key: key.map(|label| labels.intern(label)),
            settled,
        };
        let rule = |looks: &[&str], outcome: &str| {
            let look = |at: usize| looks.get(at).map(|label| vec![Rc::from(*label)]);
            Rule {
                input_glyph: Rc::from("qsPea"),
                backtrack: None,
                look1: look(0),
                look2: look(1),
                look3: look(2),
                look4: look(3),
                outcome: Rc::from(outcome),
                provenance: Vec::new(),
                joint: false,
            }
        };
        let tried = |past: &[&str], reached: u32| {
            let looks = [&["qsTea@ss03"], past].concat();
            let rules = [
                rule(&looks, "qsPea.wrong"),
                rule(&["qsTea@ss03"], "qsPea.right"),
            ];
            let matcher = IndexedMatcher::new(&labels, &rules, Some(&every));
            assert!(matcher.first_match(row.key, settled).rule.is_some());
            assert_continuations(&matcher, std::slice::from_ref(&row), |_| reached)
        };
        let wrong = |past: &str| {
            Err(format!(
                "1 first-match-wins replay mismatches: ('qsPea', 'qsTea.sole', 'qsTea@ss03', '#NA', '#NA', '#NA'): settlement says qsPea.right whatever follows, rules say qsPea.wrong before {past} there"
            ))
        };
        assert_eq!(tried(&["qsMay"], u32::MAX), wrong("qsMay"));
        assert_eq!(tried(&["qsTea@ss03"], u32::MAX), wrong("qsTea@ss03"));
        assert_eq!(tried(&["qsTea"], u32::MAX), Ok(()));
        assert_eq!(tried(&["qsTea@ss03_ss05"], u32::MAX), Ok(()));
        assert_eq!(tried(&["qsIt@ss04"], u32::MAX), wrong("qsIt@ss04"));
        assert_eq!(
            tried(&["qsMay", "qsIt@ss04"], u32::MAX),
            wrong("qsMay qsIt@ss04")
        );
        assert_eq!(tried(&["qsIt@ss04", "qsIt"], u32::MAX), Ok(()));
        let with_ss04 = LetterCombinations::new(&every)
            .of_labels(&every, &{
                let mut named = LabelPool::default();
                named.intern("qsIt@ss04");
                named
            })
            .remove(0);
        assert_eq!(tried(&["qsIt@ss04"], with_ss04), wrong("qsIt@ss04"));
        assert_eq!(tried(&["qsIt@ss04"], !with_ss04), Ok(()));
    }

    /// A row that leaves a slot open is replayed with each letter and boundary the rules name there: a rule ahead of the row's own answers some of them otherwise and stops the fold, unless a rule ahead of that one answers those right, or it names only a marker rune's glyph under other sets, which the row's configuration never spells.
    #[test]
    fn an_open_slot_is_replayed_with_every_label_the_rules_name_there() {
        let bench = Bench::new();
        let row = ["qsPea", "qsTea.y", "a", "b", "#NA", "#NA", "qsPea.y"];
        let product = || bench.product(vec![bench.row(row, 0, false)], Vec::new());
        let replayed = |rules: &[(&[&[&str]], &str)]| {
            let rules: Vec<Rule> = rules
                .iter()
                .map(|(looks, outcome)| {
                    let look = |at: usize| {
                        let members = looks.get(at)?;
                        Some(members.iter().map(|label| Rc::from(*label)).collect())
                    };
                    Rule {
                        input_glyph: Rc::from("qsPea"),
                        backtrack: None,
                        look1: look(0),
                        look2: look(1),
                        look3: look(2),
                        look4: look(3),
                        outcome: Rc::from(*outcome),
                        provenance: Vec::new(),
                        joint: false,
                    }
                })
                .collect();
            let mut product = product();
            let fold = expand(&mut product);
            first_match_rows_open(&LabelRows::new(&product, &fold), &rules, None, 1, None)
                .map(|_| ())
        };
        let own: (&[&[&str]], &str) = (&[&["a"], &["b"]], "qsPea.y");
        let before = |labels: &str| {
            Err(format!(
                "1 first-match-wins replay mismatches: ('qsPea', 'qsTea.y', 'a', 'b', '#NA', '#NA'): settlement says qsPea.y whatever follows, rules say qsPea.x before {labels} there"
            ))
        };
        assert_eq!(replayed(&[own]), Ok(()));
        assert_eq!(
            replayed(&[(&[&["a"], &["b"], &["a"]], "qsPea.x"), own]),
            before("a")
        );
        assert_eq!(
            replayed(&[own, (&[&["a"], &["b"], &["a"]], "qsPea.x")]),
            Ok(())
        );
        assert_eq!(
            replayed(&[(&[&["a"], &["b"], &["space"]], "qsPea.x"), own]),
            before("space")
        );
        assert_eq!(
            replayed(&[
                (&[&["a"], &["b"], &["a", "qsMay@"], &["b"]], "qsPea.x"),
                own
            ]),
            before("a b")
        );
        for foreign in [
            &[&["a"][..], &["b"], &["qsMay@"]][..],
            &[&["a"], &["b"], &["a"], &["qsMay@ss03", "qsMay.noentry@"]],
            &[&["a"], &["c"], &["a"]],
        ] {
            assert_eq!(
                replayed(&[(foreign, "qsPea.x"), own]),
                Ok(()),
                "{foreign:?}"
            );
        }
        let right: (&[&[&str]], &str) = (&[&["a"], &["b"], &["a"], &["b", "space"]], "qsPea.y");
        let deep: (&[&[&str]], &str) = (&[&["a"], &["b"], &["a"], &["b", "space"]], "qsPea.x");
        assert_eq!(replayed(&[right, deep, own]), Ok(()));
        let shallow: (&[&[&str]], &str) = (&[&["a"], &["b"], &["a"]], "qsPea.x");
        assert_eq!(replayed(&[right, shallow, own]), before("a"));
        let after_a_boundary: (&[&[&str]], &str) =
            (&[&["a"], &["b"], &["space"], &["a"]], "qsPea.x");
        assert_eq!(replayed(&[after_a_boundary, own]), Ok(()));
    }

    #[test]
    fn a_deep_class_row_compiles_to_a_look3_rule_over_its_whole_member_set() {
        let (bench, product, _tokens) = deep_bench();
        let folded = fold_product(&bench.index, product).expect("the class-grain product folds");
        let deep: Vec<(&str, Vec<&str>)> = folded
            .decision
            .rules
            .iter()
            .filter_map(|rule| {
                rule.look3
                    .as_ref()
                    .map(|look| (&*rule.outcome, look.iter().map(|m| &**m).collect()))
            })
            .collect();
        assert_eq!(
            deep,
            [("qsIt.x", vec!["D", "E"]), ("qsIt.y", vec!["F", "G"])]
        );
    }

    /// Under ss03 ·Tea exits at the x-height before a letter and a boundary, so ·Pea's windows there split by letters that `default` settles alike, and the rows the two configurations import from each other leave ss03 a rule whose third slot names ·Pea alone while a deep class of ss03 holds ·Pea and ·Tea. The tables build, and their rules answer every text of up to six letters as the engine settles it.
    #[test]
    fn a_rule_that_holds_part_of_a_deep_class_answers_every_member() {
        use crate::certificate::tests::small_letter;
        use crate::fanout::{
            Configuration, MemoSharing, ReplayRules, Report, Settlements, run_configs_replay,
            run_configs_tables,
        };
        let pea = small_letter(
            "qsPea",
            &[
                ("bare", &[], &[], ""),
                (
                    "tall",
                    &["x-height"],
                    &["x-height"],
                    r#"{"entry":"baseline","exit":"baseline"},{"entry":"x-height","exit":"baseline"},{"entry":"x-height","exit":"x-height"},{"entry":"none","exit":"baseline"}"#,
                ),
            ],
            "[]",
        );
        let boundary = fixtures::condition(&[("is_token", "\"boundary\"")]);
        let right = fixtures::condition(&[
            ("family", &fixtures::names(&["qsPea"])),
            ("then", &boundary),
        ]);
        let tea = small_letter(
            "qsTea",
            &[(
                "base",
                &["x-height"],
                &["x-height"],
                r#"{"entry":"x-height","exit":"x-height"}"#,
            )],
            &fixtures::seq(&[&fixtures::record(&[
                ("kind", "\"prefer\""),
                (
                    "when",
                    &fixtures::when(&[("right", &right), ("feature", "\"ss03\"")]),
                ),
                ("cell", r#"{"exit":"x-height"}"#),
                ("mode", "\"absolute\""),
            ])]),
        );
        let index = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsPea", &pea), ("qsTea", &tea)]),
            &fixtures::four_family_registry(),
        ));
        let ss03 = index.sym_of("ss03").expect("a record names the set");
        let configs = [
            Configuration {
                token: "default",
                features: Vec::new(),
            },
            Configuration {
                token: "ss03",
                features: vec![ss03],
            },
        ];
        let directory = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/part-of-a-deep-class");
        let _ = std::fs::remove_dir_all(&directory);
        let modes = EnumerationModes::default();
        run_configs_tables(
            &index,
            &configs,
            modes,
            &directory,
            "0123456789abcdef",
            1,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect("the tables build");
        let windows = std::fs::read_to_string(directory.join("windows-ss03.tsv"))
            .expect("the build wrote the windows");
        let head = windows.lines().next().expect("the windows have a head");
        assert!(
            head.contains(&format!(
                r#"["{}",["qsPea","qsTea"]]"#,
                deep_class_id(&["qsPea".to_owned(), "qsTea".to_owned()])
            )),
            "ss03 holds the two letters in one class"
        );
        let settlement = std::fs::read_to_string(directory.join("settlement-ss03.tsv"))
            .expect("the build wrote the rules");
        assert!(
            settlement
                .lines()
                .any(|line| line.split('\t').nth(4) == Some("qsPea")),
            "a rule of ss03 holds one of them:\n{settlement}"
        );
        for answer in run_configs_replay(
            &index,
            &configs,
            modes,
            Settlements {
                directory: &directory,
                sha256: &[],
            },
            ReplayRules::Own,
            crate::replay::TextSet::all(6),
            1,
            Report::timed(false),
        )
        .expect("the replay runs and the rules agree with the engine")
        {
            assert!(answer.report.texts > 0);
        }
    }

    /// The reachable-cells cross-check fails when the product lists a cell that no row settles into.
    #[test]
    fn a_product_whose_cells_disagree_with_its_rows_is_refused() {
        let bench = Bench::new();
        let mut product = bench.product(
            vec![bench.row(
                ["qsIt", "#EDGE", "qsMay", "C", "#NA", "#NA", "qsIt.x"],
                0,
                false,
            )],
            Vec::new(),
        );
        product.cells.push(CellId {
            rune: fixtures::sym(&bench.index, "qsTea"),
            stance: fixtures::sym(&bench.index, "full"),
            entry: None,
            exit: None,
            adjustments: Vec::new(),
        });
        let error =
            fold_product(&bench.index, product).expect_err("the extra cell is a disagreement");
        assert!(
            error.starts_with("the product's reachable cells disagree with the fold rows': [("),
            "{error}"
        );
        assert!(error.contains("'qsTea', 'full'"), "{error}");
    }

    /// The rule fold's first error: a ZWNJ left beside the other boundary lefts, settling apart from one of them. The input after a ZWNJ is its lock output, a label of its own, so no enumeration holds the two together, and every boundary class of a backtrack names the ZWNJ.
    #[test]
    fn a_zwnj_left_that_settles_apart_from_another_boundary_is_refused() {
        let bench = Bench::new();
        let product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "#NA", "#NA", "#NA", "qsIt.x"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "uni200C", "qsMay", "#NA", "#NA", "#NA", "qsIt.y"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        let error = fold_product(&bench.index, product).expect_err("two default blocks");
        assert_eq!(
            error,
            "qsIt: boundary left contexts split across outcome blocks: [('#EDGE',), ('uni200C',)] — a letter after a ZWNJ has a label of its own, so the fault is in the crate's listing of the rows, not in the rune files"
        );
    }

    /// The rows of `qsPea` after `left` that carry `before` and then a boundary: one for each of `at`, a boundary's label and its outcome.
    fn boundary_rows(
        bench: &Bench,
        left: &str,
        before: &[&str],
        at: &[(&str, &str)],
    ) -> Vec<TransitionRow> {
        at.iter()
            .map(|(boundary, outcome)| {
                let mut labels = ["qsPea", left, "#NA", "#NA", "#NA", "#NA", outcome];
                labels[2..2 + before.len()].copy_from_slice(before);
                labels[2 + before.len()] = boundary;
                bench.row(labels, 0, false)
            })
            .collect()
    }

    /// Boundaries that settle apart in one lookahead slot, at each of the four: a rule for each run of boundary glyphs with one outcome, each class naming the glyphs before the run too, and a fallback for the edge of the text where a row reaches it. An identity outcome keeps its rule where a rule behind it would answer its glyph and has none where nothing would. [`fold_product`]'s replay holds every rule to every row.
    #[test]
    fn boundaries_that_settle_apart_in_a_slot_have_a_rule_each() {
        let bench = Bench::new();
        let class = |end: usize| BOUNDARY_LOOKAHEAD_CLASS[..end].to_vec();
        type Case<'a> = (
            &'a [(&'a str, &'a str)],
            Vec<(Option<Vec<&'a str>>, &'a str)>,
        );
        let cases: [Case<'_>; 6] = [
            (
                &[
                    ("#EDGE", "a"),
                    ("space", "a"),
                    ("uni200C", "a"),
                    ("periodcentered", "b"),
                ],
                vec![(Some(class(2)), "a"), (Some(class(3)), "b"), (None, "a")],
            ),
            (
                &[
                    ("#EDGE", "a"),
                    ("space", "b"),
                    ("uni200C", "c"),
                    ("periodcentered", "a"),
                ],
                vec![
                    (Some(class(1)), "c"),
                    (Some(class(2)), "b"),
                    (Some(class(3)), "a"),
                    (None, "a"),
                ],
            ),
            (
                &[
                    ("#EDGE", "qsPea"),
                    ("space", "qsPea"),
                    ("uni200C", "qsPea"),
                    ("periodcentered", "b"),
                ],
                vec![(Some(class(2)), "qsPea"), (Some(class(3)), "b")],
            ),
            (
                &[
                    ("#EDGE", "a"),
                    ("space", "a"),
                    ("uni200C", "a"),
                    ("periodcentered", "qsPea"),
                ],
                vec![
                    (Some(class(2)), "a"),
                    (Some(class(3)), "qsPea"),
                    (None, "a"),
                ],
            ),
            (&[("periodcentered", "b")], vec![(Some(class(3)), "b")]),
            (
                &[("#EDGE", "a"), ("space", "a"), ("uni200C", "a")],
                vec![(Some(class(3)), "a"), (None, "a")],
            ),
        ];
        for depth in 0..4 {
            let before = &["a", "b", "c"][..depth];
            for (at, wanted) in &cases {
                let mut rows = boundary_rows(&bench, "qsMay.x", before, at);
                let mut letter = ["qsPea", "qsMay.x", "#NA", "#NA", "#NA", "#NA", "n"];
                letter[2..2 + depth].copy_from_slice(before);
                letter[2 + depth] = "d";
                rows.push(bench.row(letter, 0, false));
                rows.push(bench.row(
                    ["qsPea", "#EDGE", "z", "#NA", "#NA", "#NA", "far"],
                    0,
                    false,
                ));
                let folded = fold_product(&bench.index, bench.product(rows, Vec::new()))
                    .unwrap_or_else(|error| panic!("slot {depth}, {at:?}: {error}"));
                let got: Vec<(Option<Vec<&str>>, &str)> = folded
                    .decision
                    .rules
                    .iter()
                    .filter(|rule| rule.backtrack.is_some())
                    .map(|rule| {
                        let slot = rule.slots()[depth + 1].as_ref();
                        let slot = slot.map(|class| class.iter().map(|label| &**label).collect());
                        (slot, &*rule.outcome)
                    })
                    .filter(|(slot, _)| slot.as_deref() != Some(&["d"][..]))
                    .collect();
                assert_eq!(&got, wanted, "slot {depth}, {at:?}");
            }
        }
    }

    /// The rows of `qsPea` after one boundary: to `qsPea.e` at the end of the text and before a boundary glyph, and before `a` to `outcome`, whatever follows, or before `a` and each of `then` to its outcome.
    fn after_a_boundary(
        bench: &Bench,
        left: &str,
        outcome: &str,
        then: &[(&str, &str)],
    ) -> Vec<TransitionRow> {
        let edge = ["qsPea", left, "#EDGE", "#NA", "#NA", "#NA", "qsPea.e"];
        let mut rows = vec![bench.row(edge, 0, false)];
        rows.extend(bench.edge_kin(edge));
        if then.is_empty() {
            rows.push(bench.row(["qsPea", left, "a", "#NA", "#NA", "#NA", outcome], 0, false));
        }
        for (right2, outcome) in then {
            rows.push(bench.row(
                ["qsPea", left, "a", right2, "#NA", "#NA", outcome],
                0,
                false,
            ));
        }
        rows
    }

    /// A boundary left that settles apart from the edge of the text has rules of its own, whose backtrack names it and the ZWNJ, and the rules without a backtrack stay the edge's.
    #[test]
    fn a_boundary_left_that_settles_apart_from_the_edge_is_a_committed_block() {
        let bench = Bench::telling_boundaries_apart();
        let mut rows = after_a_boundary(&bench, "#EDGE", "qsPea.n", &[]);
        rows.extend(after_a_boundary(&bench, "space", "qsPea.n", &[]));
        rows.extend(after_a_boundary(&bench, "periodcentered", "qsPea.d", &[]));
        let folded = fold_product(&bench.index, bench.product(rows, Vec::new()))
            .unwrap_or_else(|error| panic!("{error}"));
        let answers = |left: &str| {
            let by_input = rules_by_input(&folded.decision.rules);
            let at = first_match(&by_input, ["qsPea", left, "a", "#NA", "#NA", "#NA"])
                .expect("a rule answers it");
            let rule = &folded.decision.rules[at];
            let backtrack = rule.backtrack.as_ref().map(|class| class.join(" "));
            (rule.outcome.to_string(), backtrack)
        };
        assert_eq!(answers("#EDGE"), ("qsPea.n".to_owned(), None));
        assert_eq!(answers("space"), ("qsPea.n".to_owned(), None));
        let dot = Some("periodcentered uni200C".to_owned());
        assert_eq!(answers("periodcentered"), ("qsPea.d".to_owned(), dot));
    }

    /// A product that has lost the rows of one letter after one kind of boundary and before one first right is refused where no record of the letter tells the boundaries on its left apart, though its records may tell those on its right apart, and the words lay the fault on the crate. A letter with such a record has rows that may part, so this check passes over its loss.
    #[test]
    fn rows_lost_after_one_kind_of_boundary_are_refused_where_no_record_tells_them_apart() {
        let cause = "no record of the letter tells one kind of boundary on its left from another, so the fault is in the crate's listing of the rows, not in the rune files";
        for (index, telling) in [
            (fixtures::mini(), &[][..]),
            (
                crate::liveness::tests::boundary_kinds_spec(),
                &["qsMay", "qsIt"][..],
            ),
        ] {
            let whole = enumerate_transitions(&index, &[], DEFAULT_MODES).expect("it closes");
            fold_product(&index, whole.clone()).expect("the whole product folds");
            let mut windows: Vec<[Label; 3]> = whole
                .transitions
                .iter()
                .map(|row| [row.input_glyph, row.left, row.right1])
                .filter(|window| {
                    ["space", "periodcentered"].contains(&&**whole.labels.text(window[1]))
                })
                .collect();
            windows.dedup();
            for window in &windows {
                let mut lost = whole.clone();
                lost.transitions
                    .retain(|row| [row.input_glyph, row.left, row.right1] != *window);
                let refused = fold_product(&index, lost).err().unwrap_or_default();
                let texts = window.map(|label| whole.labels.text(label).to_string());
                assert_eq!(
                    refused.ends_with(cause),
                    !telling.contains(&&*texts[0]),
                    "{texts:?}: {refused}"
                );
            }
            let letters: HashSet<Label> = windows.iter().map(|window| window[0]).collect();
            assert_eq!(letters.len(), 4, "every letter lost a row");
        }
    }

    /// Where the boundaries settle apart in the first slot, each boundary rule's joint flag is its own row's, and the fallback's is the edge's.
    #[test]
    fn a_first_slot_boundary_rule_takes_the_joint_flag_of_its_row() {
        let bench = Bench::new();
        for (edge_joint, dot_joint) in [(false, true), (true, false)] {
            let at = [
                ("#EDGE", "a"),
                ("space", "a"),
                ("uni200C", "a"),
                ("periodcentered", "b"),
            ];
            let mut rows = boundary_rows(&bench, "qsMay.x", &[], &at);
            for (row, (label, _)) in rows.iter_mut().zip(at) {
                row.joint = match label {
                    "periodcentered" => dot_joint,
                    _ => edge_joint,
                };
            }
            rows.push(bench.row(
                ["qsPea", "#EDGE", "z", "#NA", "#NA", "#NA", "far"],
                0,
                false,
            ));
            let folded = fold_product(&bench.index, bench.product(rows, Vec::new()))
                .unwrap_or_else(|error| panic!("{error}"));
            let got: Vec<(&str, bool)> = folded
                .decision
                .rules
                .iter()
                .filter(|rule| rule.backtrack.is_some())
                .map(|rule| (&*rule.outcome, rule.joint))
                .collect();
            assert_eq!(
                got,
                [("a", edge_joint), ("b", dot_joint), ("a", edge_joint)]
            );
        }
    }

    /// The rule fold's second error, for a boundary block with no slot-dropped row: there is no `(r1, #NA, #NA, #NA)` row to sample, so the disagreeing set is empty and the message writes it as Python's `set()`.
    #[test]
    fn a_boundary_block_with_no_slot_dropped_row_is_refused() {
        let bench = Bench::new();
        let product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "qsMay.x", "#EDGE", "qsTea", "#NA", "#NA", "qsIt.a"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "qsMay.x", "qsTea", "#NA", "#NA", "#NA", "qsIt.b"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.a"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        let error = fold_product(&bench.index, product).expect_err("nothing to sample");
        assert_eq!(error, "qsIt: boundary lookaheads disagree: set()");
    }

    /// The fold relies on key order: an input's rows form one contiguous run and a left's rows one run inside it, so a product whose rows are not key-sorted would fold a left into two blocks. The key-order check returns an error message instead of a panic at whichever `expect` the duplicate reaches first.
    #[test]
    fn a_product_whose_rows_are_not_key_sorted_is_refused() {
        let bench = Bench::new();
        let mut product = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsTea", "#NA", "#NA", "#NA", "qsIt.a"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "qsMay.x", "qsTea", "#NA", "#NA", "#NA", "qsIt.b"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.a"],
                    0,
                    false,
                ),
            ],
            Vec::new(),
        );
        product.transitions.swap(1, 2);
        let error = fold_product(&bench.index, product).expect_err("the rows are out of order");
        assert_eq!(
            error,
            "the product's rows are not in key order: ('qsIt', '#EDGE', 'qsTea', '#NA', '#NA', '#NA') follows ('qsIt', 'qsMay.x', 'qsTea', '#NA', '#NA', '#NA')"
        );
    }

    /// A parked product's readers give what the prepared product it parked holds: its class rows in order, every label-grain row's labels, input, left, outcome, joint flag and provenance, every row's chain length and parent, the same answer to every search of the key order, over the whole order and inside each row's own input and left pair, for each row's key cut at every length and for keys no row holds, the row a search for a key comes to, which is the one a binary search of the whole rows' keys probes first where several rows tie on the key, and the same rules for every input folded from its decoded rows. The label-grain rows are read in row order and then from the last row back and by alternating ends, so that blocks leave the reader's cache and come back. The products are every one the mini fixture enumerates, under no feature and under `ss03`, at class grain and at label grain, and a bench product that takes every path of a row's code the fixture does not: a first changed label at right3, at right4 and at none, a right2 whose rank rises past what one varint byte holds, a settled record and a left_settled that change where the labels do not say so, and a deep-class row whose label-grain rows' joint flags differ from its own, a second bench product whose rows name 300 right3 and right4 pairs, past the 255 a pair's one-byte index holds, and a third in which a deep class's rows and its members' own rows expand to the same keys. Each is parked in blocks of the shipped size and in blocks of a few rows held in chunks of seven bytes, so that blocks start mid-chunk and codes cross chunks.
    #[test]
    fn a_parked_product_reads_back_the_rows_and_chains_it_parked() {
        let index = fixtures::mini();
        let label_grain = EnumerationModes {
            deep_classes: false,
            ..DEFAULT_MODES
        };
        let mut products: Vec<FixpointProduct> = Vec::new();
        for modes in [DEFAULT_MODES, label_grain] {
            for features in [Vec::new(), vec![fixtures::sym(&index, "ss03")]] {
                products.push(
                    enumerate_transitions(&index, &features, modes)
                        .expect("the fixture's fixpoint closes and settles"),
                );
            }
        }
        let bench = Bench::new();
        for filler in 0..200 {
            bench.labels.borrow_mut().intern(&format!("Da{filler:03}"));
        }
        let class = deep_class_id(&["D".to_owned(), "E".to_owned()]);
        let mut coded = bench.product(
            vec![
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", &class, "#NA", "qsIt.x"],
                    1,
                    true,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", "F", "G", "qsIt.x"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", "F", "H", "qsIt.x"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsIt", "#EDGE", "qsMay", "C", "F", "H", "qsIt.y"],
                    0,
                    false,
                ),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "D", "#NA", "#NA", "qsMay.y"],
                    0,
                    true,
                ),
                bench.row(
                    ["qsMay", "qsIt.x", "C", "E", "#NA", "#NA", "qsMay.y"],
                    0,
                    false,
                ),
                bench.joined(
                    ["qsMay", "qsMay.y", "C", "#NA", "#NA", "#NA", "qsMay.z"],
                    bench.cell.clone(),
                    0,
                ),
                bench.joined(
                    ["qsMay", "qsMay.y", "D", "#NA", "#NA", "#NA", "qsMay.z"],
                    bench.cell.clone(),
                    1,
                ),
            ],
            vec![(class, vec!["D".to_owned(), "E".to_owned()])],
        );
        coded.notes.push(vec!["note".to_owned()]);
        coded.transitions[1].provenance = NotesId::at(1);
        products.push(coded);
        let paired = Bench::new();
        let rows: Vec<TransitionRow> = (0..300)
            .map(|member| {
                let right2 = if member < 150 { "C" } else { "D" };
                let right3 = format!("D{member:03}");
                paired.row(
                    ["qsIt", "#EDGE", "qsMay", right2, &right3, "#NA", "qsIt.x"],
                    0,
                    false,
                )
            })
            .collect();
        products.push(paired.product(rows, Vec::new()));
        let tied = Bench::new();
        let class = deep_class_id(&["D".to_owned(), "E".to_owned()]);
        let mut rows: Vec<TransitionRow> = [&class, "D", "E", "F"]
            .into_iter()
            .flat_map(|right3| {
                ["C", "G"].map(|right2| {
                    tied.row(
                        ["qsIt", "#EDGE", "qsMay", right2, right3, "#NA", "qsIt.x"],
                        0,
                        false,
                    )
                })
            })
            .collect();
        rows.sort_by(|left, right| {
            let labels = tied.labels.borrow();
            left.key(&labels).cmp(&right.key(&labels))
        });
        products.push(tied.product(rows, vec![(class, vec!["D".to_owned(), "E".to_owned()])]));
        // The search `find_row` stands for: a binary search of the rows' keys that returns the first probe to land on the key.
        let probed = |rows: &LabelRows<'_>, start: usize, end: usize, key: [&str; 6]| {
            let (mut low, mut high) = (start, end);
            while low < high {
                let mid = low + (high - low) / 2;
                match rows.key(mid).cmp(&key) {
                    std::cmp::Ordering::Less => low = mid + 1,
                    std::cmp::Ordering::Greater => high = mid,
                    std::cmp::Ordering::Equal => return Some(mid),
                }
            }
            None
        };
        let mut most_tied = 0;
        let index = Bench::new().index;
        let mut most_pairs = 0;
        let mut most_blocks = 0;
        for product in products {
            for (block_bytes, chunk_bytes) in [(PARKED_BLOCK_BYTES, PARKED_CHUNK_BYTES), (16, 7)] {
                let expected = Prepared::new(product.clone(), None).expect("the product prepares");
                let parked = Prepared::new(product.clone(), None)
                    .expect("the product prepares")
                    .park_in(block_bytes, chunk_bytes)
                    .expect("the product parks");
                if chunk_bytes == 7 {
                    assert!(parked.rows.blocks.len() > 1 && parked.rows.chunks.len() > 1);
                }
                most_pairs = most_pairs.max(parked.rows.pairs.len());
                most_blocks = most_blocks.max(parked.rows.blocks.len());
                let class_rows: Vec<TransitionRow> = parked.rows.iter().collect();
                assert_eq!(class_rows, expected.product.transitions);
                let whole = expected.rows();
                let read = parked.rows();
                assert_eq!(KeyedRows::len(&read), whole.len());
                let count = whole.len();
                let ends = (0..count).map(|at| {
                    if at % 2 == 0 {
                        at / 2
                    } else {
                        count - 1 - at / 2
                    }
                });
                for row in (0..count).chain((0..count).rev()).chain(ends) {
                    assert_eq!(read.ids(row), whole.ids(row), "row {row}");
                    assert_eq!(read.key(row), whole.key(row), "row {row}");
                    assert_eq!(KeyedRows::input_glyph(&read, row), whole.input_glyph(row));
                    assert_eq!(KeyedRows::left(&read, row), whole.left(row));
                    assert_eq!(KeyedRows::outcome(&read, row), whole.outcome(row));
                    assert_eq!(KeyedRows::joint(&read, row), whole.joint(row), "row {row}");
                    assert_eq!(KeyedRows::provenance(&read, row), whole.provenance(row));
                    assert_eq!(
                        certificate::Chains::length(parked.chains(), row),
                        certificate::Chains::length(expected.chains(), row),
                        "row {row}"
                    );
                    assert_eq!(
                        certificate::Chains::parent(parked.chains(), row),
                        certificate::Chains::parent(expected.chains(), row),
                        "row {row}"
                    );
                }
                let pair_of = |row: usize| {
                    let pair = [whole.key(row)[0], whole.key(row)[1]];
                    (
                        whole.lower_bound(0, count, &pair),
                        whole.upper_bound(0, count, &pair),
                    )
                };
                for row in 0..count {
                    let key = whole.key(row);
                    let (start, end) = pair_of(row);
                    let mut wanted: Vec<[&str; 6]> = vec![key];
                    for slot in 0..6 {
                        for other in ["", "D", "qsMay", "~"] {
                            let mut absent = key;
                            absent[slot] = other;
                            wanted.push(absent);
                        }
                    }
                    most_tied = most_tied
                        .max(whole.upper_bound(0, count, &key) - whole.lower_bound(0, count, &key));
                    for wanted in wanted {
                        for (low, high) in [(0, count), (start, end), (row, end), (start, row)] {
                            let found = probed(&whole, low, high, wanted);
                            assert_eq!(find_row(&whole, low, high, wanted), found);
                            assert_eq!(find_row(&read, low, high, wanted), found);
                        }
                        for width in 1..=6 {
                            for (low, high) in [(0, count), (start, end), (row, end), (start, row)]
                            {
                                assert_eq!(
                                    read.lower_bound(low, high, &wanted[..width]),
                                    whole.lower_bound(low, high, &wanted[..width]),
                                    "{wanted:?} cut at {width} in {low}..{high}"
                                );
                                assert_eq!(
                                    read.upper_bound(low, high, &wanted[..width]),
                                    whole.upper_bound(low, high, &wanted[..width]),
                                    "{wanted:?} cut at {width} in {low}..{high}"
                                );
                            }
                        }
                    }
                }
                let imports = Imports::default();
                let mut whole_folds = expected.unfolded();
                let whole_folded = expected
                    .fold_inputs(&index, &imports, None, &mut whole_folds)
                    .map(|()| Prepared::rules(&whole_folds));
                let mut read_folds = parked.unfolded();
                let read_folded = parked
                    .fold_inputs(&index, &imports, None, &mut read_folds)
                    .map(|()| Prepared::rules(&read_folds));
                assert_eq!(read_folded, whole_folded);
            }
        }
        assert!(
            most_pairs > usize::from(PAIR_ESCAPE),
            "a product's pairs pass the dictionary's one-byte indexes"
        );
        assert!(
            most_blocks > OPEN_BLOCKS,
            "a product's blocks pass what its reader keeps decoded"
        );
        assert!(most_tied > 1, "a product holds rows that tie on their key");
    }

    /// A product whose right3 and right4 pairs pass what two bytes index is refused when it parks, naming the field, instead of parking a code that wrapped. No label's, settled record's or provenance's id can pass two bytes, because its pool mints it in two.
    #[test]
    fn a_product_past_what_a_parked_row_codes_is_refused_naming_the_field() {
        let bench = Bench::new();
        let first = bench.row(
            ["qsIt", "#EDGE", "qsMay", "C", "D000", "E000", "qsIt.x"],
            0,
            false,
        );
        let mut rows: Vec<TransitionRow> = Vec::new();
        for third in 0..257 {
            for fourth in 0..257 {
                let mut labels = bench.labels.borrow_mut();
                rows.push(TransitionRow {
                    right3: labels.intern(&format!("D{third:03}")),
                    right4: labels.intern(&format!("E{fourth:03}")),
                    ..first
                });
            }
        }
        let product = bench.product(rows, Vec::new());
        let Err(refused) = Prepared::new(product, None)
            .expect("the product prepares")
            .park()
        else {
            panic!("a pair id past 65,535 is refused");
        };
        assert!(
            refused.contains("right3 and right4 pair id 65536"),
            "{refused}"
        );
    }

    /// An input names its rune before its first dot, and the fold returns an error for a name the spec models no rune for. A name the spec interned as something other than a rune, such as a stance, gets the same error as an unknown name.
    #[test]
    fn an_input_glyph_the_spec_models_no_rune_for_is_refused() {
        let bench = Bench::new();
        for (input, rune) in [("qsOoze", "qsOoze"), ("half.a", "half")] {
            let product = bench.product(
                vec![bench.row(
                    [input, "#EDGE", "qsTea", "#NA", "#NA", "#NA", "outcome"],
                    0,
                    false,
                )],
                Vec::new(),
            );
            let error =
                fold_product(&bench.index, product).expect_err("the spec models no such rune");
            assert_eq!(error, format!("{input}: the spec models no rune '{rune}'"));
        }
    }

    /// The rows the ZWNJ left test folds: one committed left with a split on the second slot and an end-of-run row, and a default block of boundary lefts, ZWNJ included, whose end-of-run row settles to the bare input.
    fn zwnj_lock(bench: &Bench, input: &str) -> FixpointProduct {
        let mut rows = zwnj_lock_committed(bench, input);
        rows.extend(bench.boundary_block(input, "qsTea", &format!("{input}.e")));
        bench.product(rows, Vec::new())
    }

    /// [`zwnj_lock`]'s committed left: a split on the second slot and an end-of-run row.
    fn zwnj_lock_committed(bench: &Bench, input: &str) -> Vec<TransitionRow> {
        let outcome = |suffix: &str| format!("{input}.{suffix}");
        let mut rows = vec![
            bench.row(
                [
                    input,
                    "qsMay.x",
                    "qsTea",
                    "qsMay",
                    "#NA",
                    "#NA",
                    &outcome("a"),
                ],
                0,
                false,
            ),
            bench.row(
                [
                    input,
                    "qsMay.x",
                    "qsTea",
                    "qsOy",
                    "#NA",
                    "#NA",
                    &outcome("b"),
                ],
                0,
                false,
            ),
            bench.row(
                [
                    input,
                    "qsMay.x",
                    "#EDGE",
                    "#NA",
                    "#NA",
                    "#NA",
                    &outcome("d"),
                ],
                0,
                false,
            ),
        ];
        rows.extend(bench.edge_kin([
            input,
            "qsMay.x",
            "#EDGE",
            "#NA",
            "#NA",
            "#NA",
            &outcome("d"),
        ]));
        rows
    }

    /// To the fold a ZWNJ left is a boundary left like the others: its rows join the default block, whose rules carry no backtrack, so no rule names `uni200C` in its backtrack and none is an identity guard, whether or not the input's rune has an entry.
    #[test]
    fn a_zwnj_left_folds_into_the_default_block_without_a_backtrack_rule() {
        let bench = Bench::new();
        let entry_bearing = |rune: &str| -> bool {
            bench
                .index
                .is_entry_bearing(fixtures::sym(&bench.index, rune))
        };
        assert!(
            !entry_bearing("qsIt") && entry_bearing("qsPea"),
            "the fixture stopped being the one this case needs"
        );
        let mut lengths = Vec::new();
        for input in ["qsIt", "qsPea"] {
            let folded =
                fold_product(&bench.index, zwnj_lock(&bench, input)).expect("the product folds");
            assert!(
                folded.decision.rules.iter().all(|rule| {
                    rule.backtrack
                        .as_ref()
                        .is_none_or(|members| members.iter().all(|member| &**member != "uni200C"))
                }),
                "{input}: a rule names the ZWNJ in its backtrack"
            );
            assert!(
                folded
                    .decision
                    .rules
                    .iter()
                    .any(|rule| rule.backtrack.is_some()),
                "{input}: the committed left stopped folding into a backtrack rule"
            );
            assert_eq!(folded.decision.identity_guard_rules, 0);
            lengths.push(folded.decision.rules.len());
        }
        assert_eq!(
            lengths[0], lengths[1],
            "an entry changes nothing in the fold"
        );
    }

    /// A lock output's rows have the ZWNJ as their only left, so its rules are the default block alone and none carries a backtrack. The emission (`assert_invariants` in engine/build-rs/src/emit_gsub.rs) requires that of every lock output, since a backtrack class there would be tried on the glyph before the ZWNJ.
    #[test]
    fn a_lock_output_s_rules_carry_no_backtrack() {
        let bench = Bench::new();
        for input in ["qsIt.noentry", "qsPea.noentry"] {
            let near = [input, "uni200C", "qsTea", "#NA", "#NA", "#NA", "qsIt.e"];
            let run_end = [input, "uni200C", "#EDGE", "#NA", "#NA", "#NA", "qsIt.f"];
            let mut rows = vec![bench.row(near, 0, false), bench.row(run_end, 0, false)];
            rows.extend(bench.edge_kin(run_end));
            let folded = fold_product(&bench.index, bench.product(rows, Vec::new()))
                .expect("the product folds with every rule reached");
            assert!(!folded.decision.rules.is_empty());
            assert!(
                folded
                    .decision
                    .rules
                    .iter()
                    .all(|rule| rule.backtrack.is_none()),
                "{input}: a lock output's rule carries a backtrack"
            );
        }
    }

    /// Two join rows that tie on (left, right, junction) are ordered by the whole row. No live join table has such a tie (every `joins-<config>.tsv` has as many distinct triples as rows), but a sort on the triple alone would leave a tied pair in hash-set order.
    #[test]
    fn join_rows_tying_on_the_triple_are_ordered_by_the_whole_row() {
        let bench = Bench::new();
        let extended = bench.adjusted(vec![AdjustmentToken::Extend(Side::Entry, 2)]);
        let contracted = bench.adjusted(vec![AdjustmentToken::Contract(Side::Entry, 3)]);
        let product = bench.product_of(
            vec![
                bench.joined(
                    ["qsIt", "qsMay.x", "qsTea", "qsMay", "#NA", "#NA", "qsIt.a"],
                    extended.clone(),
                    4,
                ),
                bench.joined(
                    ["qsIt", "qsMay.x", "qsTea", "qsOy", "#NA", "#NA", "qsIt.a"],
                    contracted.clone(),
                    4,
                ),
            ]
            .into_iter()
            .chain(bench.boundary_block("qsIt", "qsTea", "qsIt.a"))
            .collect(),
            Vec::new(),
            vec![bench.cell.clone(), extended, contracted],
        );
        let folded = fold_product(&bench.index, product).expect("the tied product folds");
        let rows: Vec<(&str, &str, &str, i64)> = folded
            .joins
            .rows
            .iter()
            .map(|row| {
                (
                    &*row.left,
                    &*row.right,
                    row.junction.as_str(),
                    row.extension,
                )
            })
            .collect();
        assert_eq!(
            rows,
            [
                ("qsMay.x", "qsIt.a", "baseline", 1),
                ("qsMay.x", "qsIt.a", "baseline", 6)
            ]
        );
    }

    /// A cell the product lists twice counts once in the digest, as in Python's `DecisionTable._cells` frozenset. The windows head deduplicates cells the same way (`artifacts::sorted_cells`).
    #[test]
    fn a_cell_counted_twice_is_spelled_once() {
        let bench = Bench::new();
        let mut rows = vec![
            bench.row(
                ["qsIt", "#EDGE", "qsTea", "#NA", "#NA", "#NA", "qsIt.a"],
                0,
                false,
            ),
            bench.row(
                ["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.a"],
                0,
                false,
            ),
        ];
        rows.extend(bench.edge_kin(["qsIt", "#EDGE", "#EDGE", "#NA", "#NA", "#NA", "qsIt.a"]));
        let once = fold_product(&bench.index, bench.product(rows.clone(), Vec::new()))
            .expect("the product folds");
        let twice = fold_product(
            &bench.index,
            bench.product_of(
                rows,
                Vec::new(),
                vec![bench.cell.clone(), bench.cell.clone()],
            ),
        )
        .expect("and so does the one counting its cell twice");
        assert_eq!(twice.decision.cells.len(), 2);
        assert_eq!(
            artifacts::table_digest(&bench.index, &once.decision, &once.joins),
            artifacts::table_digest(&bench.index, &twice.decision, &twice.joins)
        );
    }

    /// What one configuration of an exchange holds once it ends: its prepared rows, for a test to read whole, the parked product the exchange itself read, its imports, and its rule folds.
    struct Exchanged {
        prepared: Prepared,
        parked: Parked,
        imports: Imports,
        folds: Vec<Option<RuleFold>>,
    }

    impl Exchanged {
        fn rules(&self) -> Vec<Rule> {
            Prepared::rules(&self.folds)
        }
    }

    /// The exchange `fanout::run_configs_tables` runs across threads, run here on one: every configuration folds its own rows, publishes and parks, then in each round every configuration evaluates every configuration's rules over its own rows for the inputs refolded last, and every configuration takes in what it was sent and refolds, until a round moves nothing, one round over the keys two configurations publish with two outcomes included, and then there may be no such key. The products are each configuration's, in list order.
    fn exchange(
        index: &SpecIndex,
        spellings: &Spellings,
        products: Vec<FixpointProduct>,
    ) -> Result<Vec<Exchanged>, String> {
        let mut held: Vec<Exchanged> = Vec::new();
        for product in products {
            let prepared = Prepared::new(product.clone(), None)?;
            let mut folds = prepared.unfolded();
            prepared.fold_inputs(index, &Imports::default(), None, &mut folds)?;
            held.push(Exchanged {
                prepared,
                parked: Prepared::new(product, None)?.park()?,
                imports: Imports::default(),
                folds,
            });
        }
        let indexed: Vec<SourceRows> = held
            .iter()
            .map(|config| SourceRows::of(&config.prepared.rows()))
            .collect();
        let mut published: Vec<SharedRules> = held
            .iter()
            .enumerate()
            .map(|(at, config)| SharedRules::of(spellings, at, &config.rules()))
            .collect();
        let mut refolded: Option<HashSet<Box<str>>> = None;
        let mut splitting = false;
        for _round in 0..16 {
            let everyone: Vec<&SharedRules> = published.iter().collect();
            let mut mail: Vec<Vec<Vec<ForeignRow>>> = held
                .iter()
                .map(|_| held.iter().map(|_| Vec::new()).collect())
                .collect();
            for (source, config) in held.iter().enumerate() {
                let from = Source {
                    index,
                    spellings,
                    config: source,
                    rows: config.parked.rows(),
                    indexed: &indexed[source],
                    chains: config.parked.chains(),
                    published: &everyone,
                };
                for (receiver, rows) in
                    crate::crossconfig::exports(&from, refolded.as_ref(), splitting)
                        .into_iter()
                        .enumerate()
                {
                    mail[receiver][source] = rows;
                }
            }
            drop(everyone);
            let mut next: HashSet<Box<str>> = HashSet::default();
            for (receiver, batches) in mail.into_iter().enumerate() {
                let config = &mut held[receiver];
                let gained =
                    config
                        .imports
                        .absorb(spellings, receiver, &config.parked.rows(), batches)?;
                if gained.is_empty() {
                    continue;
                }
                next.extend(
                    gained
                        .iter()
                        .map(|input| Box::from(&*spellings.canonical(receiver, input))),
                );
                let wanted: HashSet<Rc<str>> = gained.into_iter().collect();
                config.parked.fold_inputs(
                    index,
                    &config.imports,
                    Some(&wanted),
                    &mut config.folds,
                )?;
                published[receiver] = SharedRules::of(spellings, receiver, &config.rules());
            }
            if next.is_empty() {
                let everyone: Vec<&SharedRules> = published.iter().collect();
                let contested = crate::crossconfig::contested(&everyone);
                if splitting || contested.is_empty() {
                    for config in 0..held.len() {
                        one_outcome_per_key(spellings, config, &everyone)?;
                    }
                    return Ok(held);
                }
                splitting = true;
                refolded = Some(contested);
                continue;
            }
            splitting = false;
            refolded = Some(next);
        }
        Err("the exchange did not end".to_owned())
    }

    /// The spellings of a `default` and an `ss03` configuration over the fixture, where `ss03` unlocks a `qsMay` entry, so `qsMay` is a marker rune the two spell differently.
    fn default_and_ss03(index: &SpecIndex) -> Spellings {
        let ss03 = [fixtures::sym(index, "ss03")];
        Spellings::new(index, [("default", &[][..]), ("ss03", &ss03[..])])
    }

    /// The rows of one left that settle the way the boundary lefts do for `qsPea` in [`a_left_one_configuration_reaches_only_before_some_letters`]: before the run edge or a boundary glyph to `qsPea.f`, before `a` to `qsPea.n`, and before each of `more` to its outcome.
    fn pea_rows(bench: &Bench, left: &str, more: &[(&str, &str)]) -> Vec<TransitionRow> {
        let mut rows = vec![
            bench.row(
                ["qsPea", left, "#EDGE", "#NA", "#NA", "#NA", "qsPea.f"],
                0,
                false,
            ),
            bench.row(
                ["qsPea", left, "a", "#NA", "#NA", "#NA", "qsPea.n"],
                0,
                false,
            ),
        ];
        rows.extend(bench.edge_kin(["qsPea", left, "#EDGE", "#NA", "#NA", "#NA", "qsPea.f"]));
        for (right, outcome) in more {
            rows.push(bench.row(
                ["qsPea", left, right, "#NA", "#NA", "#NA", outcome],
                0,
                false,
            ));
        }
        rows
    }

    /// `default`'s and `ss03`'s products for [`a_left_one_configuration_reaches_only_before_some_letters`].
    fn tea_left_products(bench: &Bench) -> Vec<FixpointProduct> {
        let mut default_rows: Vec<TransitionRow> = Vec::new();
        let mut ss03_rows: Vec<TransitionRow> = Vec::new();
        for left in ["#EDGE", "space", "periodcentered", "uni200C"] {
            default_rows.extend(pea_rows(bench, left, &[("qsMay", "qsPea.m")]));
            ss03_rows.extend(pea_rows(bench, left, &[("qsMay", "qsPea.k")]));
        }
        default_rows.extend(pea_rows(bench, "qsTea.y", &[("qsMay", "qsPea.m")]));
        ss03_rows.extend(pea_rows(bench, "qsTea.y", &[]));
        let mut ss03 = bench.product(ss03_rows, Vec::new());
        ss03.config = "ss03".to_owned();
        vec![bench.product(default_rows, Vec::new()), ss03]
    }

    /// `default`'s and `ss03`'s products over two lefts, `qsMay.x` and `qsTea.y`, before `a` and then `b` or `c`. `ss03` reaches both lefts before both letters, and so does `default` when `default_c` names the lefts it reaches before `c`.
    fn two_left_products(bench: &Bench, default_c: &[&str]) -> Vec<FixpointProduct> {
        let rows = |c_lefts: &[&str]| {
            let mut rows = bench.boundary_block("qsPea", "a", "qsPea.n");
            for left in ["qsMay.x", "qsTea.y"] {
                rows.push(bench.row(["qsPea", left, "a", "b", "#NA", "#NA", "qsPea.x"], 0, false));
                if c_lefts.contains(&left) {
                    rows.push(bench.row(
                        ["qsPea", left, "a", "c", "#NA", "#NA", "qsPea.y"],
                        0,
                        false,
                    ));
                }
            }
            rows
        };
        let mut ss03 = bench.product(rows(&["qsMay.x", "qsTea.y"]), Vec::new());
        ss03.config = "ss03".to_owned();
        vec![bench.product(rows(default_c), Vec::new()), ss03]
    }

    /// The live fault's shape (·Et·Tea·See·At·May under the widened `ss05`): `default` reaches the left `qsTea.y` before every right slot, so it sits in `default`'s default block, whose rules ship after every committed rule; `ss03` reaches it only before a boundary or `a`, so it is a committed block there, with a fallback. Folded alone, `ss03`'s fallback answers `default`'s window before `qsMay` with its own outcome, and it would ship first. The exchange sends that window to `ss03` with `qsMay` as a tag naming `default`'s spelling, `ss03` folds a rule for it, and the rule's provenance names `default`. Nothing else moves: `ss03`'s answer for its own spelling of `qsMay` is a marker-copy rule that ships ahead of `default`'s fallback, and `default`'s rules answer every `ss03` window right or after `ss03`'s own rule.
    #[test]
    fn a_left_one_configuration_reaches_only_before_some_letters() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let products = tea_left_products(&bench);
        let alone = fold_product(&bench.index, products[1].clone()).expect("ss03 folds alone");
        let window = ["qsPea", "qsTea.y", "qsMay@", "#NA", "#NA", "#NA"];
        let by_input = rules_by_input(&alone.decision.rules);
        let fired = first_match(&by_input, window).expect("the fallback matches");
        assert_eq!(&*alone.decision.rules[fired].outcome, "qsPea.f");

        let held = exchange(&bench.index, &spellings, products).expect("the exchange ends");
        assert!(held[0].imports.is_empty(), "default imports nothing");
        let imported: Vec<([&str; 6], &str, usize)> = held[1]
            .imports
            .rows()
            .iter()
            .map(|row| (row.key_text(), &*row.outcome, row.source))
            .collect();
        assert_eq!(imported, [(window, "qsPea.m", 0)]);
        let rules = held[1].rules();
        assert_overlaps_keep_their_order(&rules);
        let by_input = rules_by_input(&rules);
        let guard = &rules[first_match(&by_input, window).expect("a rule answers it")];
        assert_eq!(&*guard.outcome, "qsPea.m");
        assert_eq!(guard.backtrack.as_deref(), Some(&[Rc::from("qsTea.y")][..]));
        assert_eq!(guard.look1.as_deref(), Some(&[Rc::from("qsMay@")][..]));
        assert_eq!(
            guard.provenance.last().map(String::as_str),
            Some("window live in default")
        );
        let rows = held[1].prepared.rows();
        first_match_rows(&rows, &rules, None, 1, None)
            .expect_err("the guard rule is reached only by the imported window");
        first_match_rows_open(&rows, &rules, None, 1, None)
            .expect("ss03's own rows still get their outcomes");
    }

    /// `default`'s and `ss03`'s products for [`a_window_another_configuration_keeps_live_splits_a_block`].
    fn split_block_products(bench: &Bench) -> Vec<FixpointProduct> {
        let mut default_rows = bench.boundary_block("qsPea", "a", "qsPea.n");
        default_rows.push(bench.row(
            ["qsPea", "qsMay.x", "a", "b", "#NA", "#NA", "qsPea.x"],
            0,
            false,
        ));
        default_rows.push(bench.row(
            ["qsPea", "qsTea.y", "a", "b", "#NA", "#NA", "qsPea.x"],
            0,
            false,
        ));
        let mut ss03_rows = bench.boundary_block("qsPea", "a", "qsPea.n");
        ss03_rows.push(bench.row(
            ["qsPea", "qsMay.x", "a", "b", "#NA", "#NA", "qsPea.x"],
            0,
            false,
        ));
        ss03_rows.push(bench.row(
            ["qsPea", "qsMay.x", "a", "c", "#NA", "#NA", "qsPea.y"],
            0,
            false,
        ));
        let mut ss03 = bench.product(ss03_rows, Vec::new());
        ss03.config = "ss03".to_owned();
        vec![bench.product(default_rows, Vec::new()), ss03]
    }

    /// Two lefts one configuration keeps in one block, because its rows for both are the same, split once another configuration's window shows they differ there; the other configuration's window under the left whose rows it has the most of is not sent, because its own rule for it ships first. `default` ranks first in the emitter's fold, so its committed rule ships ahead of `ss03`'s in the same bucket.
    #[test]
    fn a_window_another_configuration_keeps_live_splits_a_block() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let products = split_block_products(&bench);
        let window = ["qsPea", "qsMay.x", "a", "c", "#NA", "#NA"];
        let alone = fold_product(&bench.index, products[0].clone()).expect("default folds alone");
        let by_input = rules_by_input(&alone.decision.rules);
        let fired =
            &alone.decision.rules[first_match(&by_input, window).expect("the block matches")];
        assert_eq!(&*fired.outcome, "qsPea.x");
        assert_eq!(
            fired.backtrack.as_ref().map(Vec::len),
            Some(2),
            "both lefts share the block"
        );

        let held = exchange(&bench.index, &spellings, products).expect("the exchange ends");
        assert!(held[1].imports.is_empty(), "ss03 imports nothing");
        let imported: Vec<[&str; 6]> = held[0]
            .imports
            .rows()
            .iter()
            .map(ImportedRow::key_text)
            .collect();
        assert_eq!(imported, [window]);
        let rules = held[0].rules();
        assert_overlaps_keep_their_order(&rules);
        let by_input = rules_by_input(&rules);
        assert_eq!(
            &*rules[first_match(&by_input, window).expect("answered")].outcome,
            "qsPea.y"
        );
        let tea = &rules[first_match(&by_input, ["qsPea", "qsTea.y", "a", "b", "#NA", "#NA"])
            .expect("answered")];
        assert_eq!(
            tea.backtrack.as_deref(),
            Some(&[Rc::from("qsTea.y")][..]),
            "the block split"
        );
    }

    /// A window after a namer dot crosses to another configuration where neither has one like it after the edge of the text or a space, since there `qsPea` reads no further than `a`.
    #[test]
    fn a_window_after_one_kind_of_boundary_crosses_alone() {
        let bench = Bench::telling_boundaries_apart();
        let spellings = default_and_ss03(&bench.index);
        let rows = |dot: &[(&str, &str)]| {
            let mut rows = after_a_boundary(&bench, "#EDGE", "qsPea.n", &[]);
            rows.extend(after_a_boundary(&bench, "space", "qsPea.n", &[]));
            rows.extend(after_a_boundary(&bench, "periodcentered", "", dot));
            bench.product(rows, Vec::new())
        };
        let mut ss03 = rows(&[("b", "qsPea.x"), ("c", "qsPea.y")]);
        ss03.config = "ss03".to_owned();
        let held = exchange(
            &bench.index,
            &spellings,
            vec![rows(&[("b", "qsPea.x")]), ss03],
        )
        .unwrap_or_else(|error| panic!("{error}"));
        let window = ["qsPea", "periodcentered", "a", "c", "#NA", "#NA"];
        let imported: Vec<[&str; 6]> = held[0]
            .imports
            .rows()
            .iter()
            .map(ImportedRow::key_text)
            .collect();
        assert_eq!(imported, [window]);
        let rules = held[0].rules();
        assert_overlaps_keep_their_order(&rules);
        let fired = first_match(&rules_by_input(&rules), window).expect("answered");
        assert_eq!(&*rules[fired].outcome, "qsPea.y");
    }

    /// `default`'s and `ss03`'s products for [`a_rule_folded_from_imported_windows_takes_another_configuration_s_key_only_with_its_outcome`], every left a boundary. `default` settles `qsPea` after `b qsMay` by the slot after it, to `qsPea.n` before `x` and to `qsPea.m` before `y` or the run edge, and to `qsPea.m` after `b c`. `ss03`, where `qsMay` is its own marker copy, settles `qsPea` to `qsPea.m` after `b` or its copy, whatever follows.
    fn colliding_key_products(bench: &Bench) -> Vec<FixpointProduct> {
        let mut default_rows = bench.boundary_block("qsPea", "z", "qsPea.z");
        let mut ss03_rows = bench.boundary_block("qsPea", "z", "qsPea.z");
        for left in ["#EDGE", "space", "periodcentered", "uni200C"] {
            for (right3, outcome) in [("x", "qsPea.n"), ("y", "qsPea.m")] {
                default_rows.push(bench.row(
                    ["qsPea", left, "b", "qsMay", right3, "#NA", outcome],
                    0,
                    false,
                ));
            }
            let edge = ["qsPea", left, "b", "qsMay", "#EDGE", "#NA", "qsPea.m"];
            default_rows.push(bench.row(edge, 0, false));
            default_rows.extend(bench.edge_kin(edge));
            default_rows.push(bench.row(
                ["qsPea", left, "b", "c", "#NA", "#NA", "qsPea.m"],
                0,
                false,
            ));
            for (right1, right2) in [
                ("b", "qsMay"),
                ("b", "c"),
                ("qsMay", "qsMay"),
                ("qsMay", "c"),
            ] {
                ss03_rows.push(bench.row(
                    ["qsPea", left, right1, right2, "#NA", "#NA", "qsPea.m"],
                    0,
                    false,
                ));
            }
        }
        let mut ss03 = bench.product(ss03_rows, Vec::new());
        ss03.config = "ss03".to_owned();
        vec![bench.product(default_rows, Vec::new()), ss03]
    }

    /// A rule's five slots as label lists.
    fn rule_shape(rule: &Rule) -> [Option<Vec<&str>>; 5] {
        rule.slots().map(|slot| {
            slot.as_ref()
                .map(|members| members.iter().map(|member| &**member).collect())
        })
    }

    /// The live fault's shape (·Awe·No·It under `ss04`). `ss03` folds `b` and its own `qsMay` copy into one class, whose rule names a marker copy and so ships ahead of `default`'s, and answers `default`'s windows before `b qsMay x` wrongly. Taking in only those windows, `ss03` would fold one rule over `b qsMay@` whose key is `default`'s fallback's there, with another outcome, and the emitter keeps one rule per key. So `default` also sends the windows its fallback answers, and `ss03` splits `b qsMay@` as `default` splits `b qsMay`.
    #[test]
    fn a_rule_folded_from_imported_windows_takes_another_configuration_s_key_only_with_its_outcome()
    {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let products = colliding_key_products(&bench);

        let ss03_alone = fold_product(&bench.index, products[1].clone()).expect("ss03 folds alone");
        let rules = &ss03_alone.decision.rules;
        let early = rules
            .iter()
            .position(|rule| {
                rule_shape(rule) == [None, Some(vec!["b", "qsMay"]), None, None, None]
                    && &*rule.outcome == "qsPea.m"
            })
            .expect("ss03 folds b with its own qsMay");
        assert_eq!(
            crate::crossconfig::rule_buckets(&spellings, 1, rules)[early],
            2
        );
        let default_alone =
            fold_product(&bench.index, products[0].clone()).expect("default folds alone");
        let at = |outcome: &str, shape: [Option<Vec<&str>>; 5]| {
            default_alone
                .decision
                .rules
                .iter()
                .position(|rule| rule_shape(rule) == shape && &*rule.outcome == outcome)
        };
        let split = at(
            "qsPea.n",
            [
                None,
                Some(vec!["b"]),
                Some(vec!["qsMay"]),
                Some(vec!["x"]),
                None,
            ],
        )
        .expect("default splits b qsMay before x");
        let fallback = at(
            "qsPea.m",
            [None, Some(vec!["b"]), Some(vec!["qsMay"]), None, None],
        )
        .expect("default falls back after b qsMay");
        assert!(split < fallback);

        let held = exchange(&bench.index, &spellings, products).expect("the exchange ends");
        assert!(held[0].imports.is_empty(), "default imports nothing");
        let mut imported: Vec<([&str; 6], &str)> = held[1]
            .imports
            .rows()
            .iter()
            .map(|row| (row.key_text(), &*row.outcome))
            .collect();
        imported.sort_unstable();
        let mut sent: Vec<([&str; 6], &str)> = Vec::new();
        for left in ["#EDGE", "space", "periodcentered", "uni200C"] {
            for (right3, outcome) in [
                ("x", "qsPea.n"),
                ("y", "qsPea.m"),
                ("#EDGE", "qsPea.m"),
                ("space", "qsPea.m"),
                ("uni200C", "qsPea.m"),
                ("periodcentered", "qsPea.m"),
            ] {
                sent.push((["qsPea", left, "b", "qsMay@", right3, "#NA"], outcome));
            }
        }
        sent.sort_unstable();
        assert_eq!(imported, sent);

        let published: Vec<SharedRules> = held
            .iter()
            .enumerate()
            .map(|(at, config)| SharedRules::of(&spellings, at, &config.rules()))
            .collect();
        let everyone: Vec<&SharedRules> = published.iter().collect();
        for config in 0..2 {
            assert_eq!(one_outcome_per_key(&spellings, config, &everyone), Ok(()));
        }
        let configs: Vec<(LabelRows<'_>, Vec<Rule>)> = held
            .iter()
            .map(|config| (config.prepared.rows(), config.rules()))
            .collect();
        assert_eq!(shipped_misses(&spellings, &configs), Vec::<String>::new());
        let under_prefix = |rules: &SharedRules| -> Vec<(String, String)> {
            rules.by_input["qsPea"]
                .iter()
                .filter(|rule| {
                    let class = |slot: usize| -> Option<Vec<&str>> {
                        rule.slots[slot]
                            .as_deref()
                            .map(|members| members.iter().map(|member| &**member).collect())
                    };
                    class(1) == Some(vec!["b"]) && class(2) == Some(vec!["qsMay@"])
                })
                .map(|rule| (rule.key.to_string(), rule.outcome.to_string()))
                .collect()
        };
        let in_default = under_prefix(&published[0]);
        assert_eq!(in_default.len(), 3, "{in_default:?}");
        assert_eq!(under_prefix(&published[1]), in_default);
    }

    /// Two configurations that settle one shipped window differently, or a window of one that overlaps a window of the other through an open slot with a different outcome, cannot share one lookup, and the receiver's error names both.
    #[test]
    fn windows_two_configurations_settle_differently_are_refused() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let products = |ss03_tail: Vec<TransitionRow>| {
            let mut default_rows = bench.boundary_block("qsPea", "a", "qsPea.n");
            default_rows.push(bench.row(
                ["qsPea", "qsMay.x", "a", "b", "z", "#NA", "qsPea.x"],
                0,
                false,
            ));
            default_rows.push(bench.row(
                ["qsPea", "qsMay.x", "a", "b", "w", "#NA", "qsPea.y"],
                0,
                false,
            ));
            let mut ss03_rows = bench.boundary_block("qsPea", "a", "qsPea.n");
            ss03_rows.extend(ss03_tail);
            let mut ss03 = bench.product(ss03_rows, Vec::new());
            ss03.config = "ss03".to_owned();
            vec![bench.product(default_rows, Vec::new()), ss03]
        };
        let same = products(vec![bench.row(
            ["qsPea", "qsMay.x", "a", "b", "z", "#NA", "qsPea.q"],
            0,
            false,
        )]);
        let error = exchange(&bench.index, &spellings, same)
            .err()
            .expect("one window, two outcomes");
        assert!(
            error.contains("one shipped lookup cannot give both"),
            "{error}"
        );
        assert!(
            error.contains("ss03") && error.contains("default"),
            "{error}"
        );
        let shallow = products(vec![bench.row(
            ["qsPea", "qsMay.x", "a", "b", "#NA", "#NA", "qsPea.y"],
            0,
            false,
        )]);
        let error = exchange(&bench.index, &spellings, shallow)
            .err()
            .expect("the open slot overlaps a window with another outcome");
        assert!(error.contains("the two overlap"), "{error}");
        assert!(error.contains("'z'"), "{error}");
    }

    /// `ss03` leaves a slot open that `default` carries, after a left that is a committed block in `ss03`, whose rules ship first, and in `default`'s default block. The windows there that `default` settles otherwise all carry its own glyph for `qsMay`, which `ss03` never spells, at the open slot or one past it, and the slot left open is the second or the third. One lookup serves both: `ss03` takes each window in and answers it with a rule that names the glyph, whatever letter comes before it, and its fallback answers its own row, with no rule for the boundaries, which that row stands for.
    #[test]
    fn an_open_slot_and_a_glyph_its_configuration_never_spells_share_one_lookup() {
        for (carried, before) in [
            (&["a", "b"][..], &[][..]),
            (&["a", "b"], &["a"]),
            (&["a"], &["a"]),
        ] {
            let deep = |left: &'static str, past: &[&'static str], outcome: &'static str| {
                let rights = [carried, past].concat();
                let slot = |at: usize| rights.get(at).copied().unwrap_or("#NA");
                ["qsPea", left, slot(0), slot(1), slot(2), slot(3), outcome]
            };
            let bench = Bench::new();
            let spellings = default_and_ss03(&bench.index);
            let mut default_rows = bench.boundary_block("qsPea", "c", "qsPea.n");
            for left in ["#EDGE", "space", "periodcentered", "uni200C", "qsTea.y"] {
                let mut add = |past: &[&'static str], outcome: &'static str| {
                    let labels = deep(left, past, outcome);
                    if past.last() == Some(&"#EDGE") {
                        default_rows.extend(bench.edge_kin(labels));
                    }
                    default_rows.push(bench.row(labels, 0, false));
                };
                add(&["#EDGE"], "qsPea.y");
                if before.is_empty() {
                    add(&["a"], "qsPea.y");
                } else {
                    add(&["qsMay"], "qsPea.y");
                    add(&["a", "a"], "qsPea.y");
                    add(&["a", "#EDGE"], "qsPea.y");
                }
                add(&[before, &["qsMay"]].concat(), "qsPea.x");
            }
            let end = ["qsPea", "qsTea.y", "#EDGE", "#NA", "#NA", "#NA", "qsPea"];
            default_rows.push(bench.row(
                ["qsPea", "qsTea.y", "c", "#NA", "#NA", "#NA", "qsPea.n"],
                0,
                false,
            ));
            default_rows.push(bench.row(end, 0, false));
            default_rows.extend(bench.edge_kin(end));
            let mut ss03_rows = bench.boundary_block("qsPea", "c", "qsPea.n");
            ss03_rows.push(bench.row(deep("qsTea.y", &[], "qsPea.y"), 0, false));
            let mut ss03 = bench.product(ss03_rows, Vec::new());
            ss03.config = "ss03".to_owned();
            let products = vec![bench.product(default_rows, Vec::new()), ss03];

            let held = exchange(&bench.index, &spellings, products).expect("the exchange ends");
            assert!(!held[1].imports.is_empty(), "ss03 takes a window in");
            let configs: Vec<(LabelRows<'_>, Vec<Rule>)> = held
                .iter()
                .map(|config| (config.prepared.rows(), config.rules()))
                .collect();
            assert_eq!(shipped_misses(&spellings, &configs), Vec::<String>::new());
            let committed: Vec<_> = configs[1]
                .1
                .iter()
                .filter(|rule| rule.backtrack.is_some())
                .map(|rule| (rule_shape(rule), &*rule.outcome))
                .collect();
            let shape = |past: &[&'static str]| {
                let rights = [carried, past].concat();
                let slot = |at: usize| rights.get(at).map(|label| vec![*label]);
                [Some(vec!["qsTea.y"]), slot(0), slot(1), slot(2), slot(3)]
            };
            assert_eq!(
                committed,
                [
                    (shape(&[before, &["qsMay@"]].concat()), "qsPea.x"),
                    (shape(&[]), "qsPea.y"),
                ]
            );
            first_match_rows_open(&configs[1].0, &configs[1].1, None, 1, None)
                .expect("ss03's own rows get their outcomes");
        }
    }

    /// A guard rule's certificate is the chain of the imported row in the configuration it is live in, completed, and kept when the window at the row's position, spelled in the receiver's labels, first-matches the rule there.
    #[test]
    fn a_guard_rule_s_certificate_comes_from_the_configuration_the_window_is_live_in() {
        let (index, product, _folded) = built();
        let spellings = default_and_ss03(&index);
        let prepared = Prepared::new(product, None).expect("the fixture prepares");
        let rows = prepared.rows();
        let row = (0..rows.len())
            .find(|&row| {
                certificate::Chains::length(prepared.chains(), row) > 0
                    && rows.key(row)[1].contains('.')
            })
            .expect("the fixture has a row a chain of letters reaches");
        let key = rows.key(row);
        let local: [Rc<str>; 6] = std::array::from_fn(|slot| {
            Rc::from(if slot == 1 {
                key[1].to_owned()
            } else {
                spellings.translate(0, 1, key[slot])
            })
        });
        let imported = ImportedRow {
            key: local.clone(),
            outcome: Rc::from("guarded"),
            source: 0,
            live: 1,
            provenance: Vec::new(),
            joint: false,
            chain: certificate::fixed_tokens(&index, prepared.chains(), &rows, row)
                .expect("the fixture spells its rows"),
        };
        let guard = Rule {
            input_glyph: Rc::clone(&local[0]),
            backtrack: Some(vec![Rc::clone(&local[1])]),
            look1: None,
            look2: None,
            look3: None,
            look4: None,
            outcome: Rc::from("guarded"),
            provenance: Vec::new(),
            joint: false,
        };
        let rules = vec![guard];
        let by_input = rules_by_input(&rules);
        let mut options = WindowOptions::new(&index).expect("the fixture has valid options");
        let found = certificate::guard_certificate(
            &index,
            &mut options,
            &spellings,
            1,
            &by_input,
            0,
            &imported,
        )
        .expect("the guard is evaluated")
        .expect("and certified");
        assert_eq!(found[0], certificate::GUARD_MARKER);
        assert_eq!(found[1], "default");
        assert!(found.len() > 2);
        let no_chain = ImportedRow {
            chain: None,
            ..imported
        };
        assert!(
            certificate::guard_certificate(
                &index,
                &mut options,
                &spellings,
                1,
                &by_input,
                0,
                &no_chain
            )
            .expect("evaluated")
            .is_none()
        );
    }

    /// Asserts the fact the shipped order rests on, over one table's rules: when an earlier rule and a later rule of one input both match some window, the emitter's sort (`shipped_order` in engine/build-rs/src/emit_gsub.rs, [`crate::crossconfig::bucket`]) never moves the later one ahead. A backtrack-free rule never precedes a backtrack rule it overlaps, and between two rules of one status every lookahead slot the later one constrains, the earlier one constrains with the same class. So whatever labels count as marker copies, the later rule's bucket is never earlier.
    fn assert_overlaps_keep_their_order(rules: &[Rule]) -> usize {
        let overlap = |one: &Rule, other: &Rule| {
            one.slots()
                .iter()
                .zip(other.slots())
                .all(|(left, right)| match (left, right) {
                    (Some(left), Some(right)) => left.iter().any(|member| right.contains(member)),
                    _ => true,
                })
        };
        let mut pairs = 0;
        for (_input, indexed) in rules_by_input(rules) {
            for (at, (_, earlier)) in indexed.iter().enumerate() {
                for (_, later) in &indexed[at + 1..] {
                    if !overlap(earlier, later) {
                        continue;
                    }
                    pairs += 1;
                    assert!(
                        earlier.backtrack.is_some() || later.backtrack.is_none(),
                        "{} precedes the backtrack rule {} it overlaps",
                        rule_repr(earlier),
                        rule_repr(later)
                    );
                    if earlier.backtrack.is_some() == later.backtrack.is_some() {
                        for (held, wider) in earlier.slots()[1..].iter().zip(&later.slots()[1..]) {
                            assert!(
                                wider.is_none() || held == wider,
                                "{} constrains a slot {} leaves open or holds otherwise",
                                rule_repr(later),
                                rule_repr(earlier)
                            );
                        }
                    }
                    assert!(
                        crate::crossconfig::bucket(earlier.slots().map(|slot| slot.as_deref()))
                            <= crate::crossconfig::bucket(
                                later.slots().map(|slot| slot.as_deref())
                            )
                    );
                }
            }
        }
        pairs
    }

    /// The fixture's tables under two configurations and a hand-built table with a ZWNJ left beside a committed one keep every overlapping pair in an order the emitter's sort cannot invert.
    #[test]
    fn the_emitter_s_sort_never_moves_an_overlapping_rule_ahead() {
        let (index, product, folded) = built();
        let mut pairs = assert_overlaps_keep_their_order(&folded.decision.rules);
        let ss03 = enumerate_transitions(&index, &[fixtures::sym(&index, "ss03")], DEFAULT_MODES)
            .expect("the fixture enumerates under ss03");
        pairs += assert_overlaps_keep_their_order(
            &fold_product(&index, ss03)
                .expect("and folds")
                .decision
                .rules,
        );
        drop(product);
        let bench = Bench::new();
        pairs += assert_overlaps_keep_their_order(
            &fold_product(&bench.index, zwnj_lock(&bench, "qsIt"))
                .expect("the hand-built product folds")
                .decision
                .rules,
        );
        assert!(
            pairs > 0,
            "the fixture stopped overlapping rules, so this checks nothing"
        );
    }

    /// A committed block with no fallback leaves the rows its rules do not answer to the default block's rules, which is right for its own rows (they settle to the input, or the replay would fail) but not for an imported row the default rules would answer otherwise. The block then ends with an identity catch-all over its backtrack, which answers that row and every other row falling through the block, and takes its provenance from the imported row.
    #[test]
    fn an_imported_row_falling_through_a_block_without_a_fallback_gets_an_identity_catch_all() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let mut rows = bench.boundary_block("qsPea", "b", "qsPea.n");
        rows.push(bench.row(
            ["qsPea", "qsMay.x", "a", "#NA", "#NA", "#NA", "qsPea.x"],
            0,
            false,
        ));
        let prepared = Prepared::new(bench.product(rows, Vec::new()), None).expect("prepares");
        let mut imports = Imports::default();
        let foreign = ForeignRow {
            key: ["qsPea", "qsMay.x", "b", "#NA", "#NA", "#NA"].map(str::to_owned),
            outcome: "qsPea".to_owned(),
            source: 1,
            provenance: vec!["qsMay.yaml".to_owned()],
            joint: false,
            chain: None,
        };
        let gained = imports
            .absorb(
                &spellings,
                0,
                &prepared.rows(),
                vec![Vec::new(), vec![foreign]],
            )
            .expect("nothing overlaps it");
        assert_eq!(gained, [Rc::from("qsPea")]);
        let mut folds = prepared.unfolded();
        prepared
            .fold_inputs(&bench.index, &imports, None, &mut folds)
            .expect("folds");
        let rules = Prepared::rules(&folds);
        let by_input = rules_by_input(&rules);
        let caught = &rules[first_match(&by_input, imports.rows()[0].key_text()).expect("caught")];
        assert_eq!(&*caught.outcome, "qsPea");
        assert_eq!(
            caught.backtrack.as_deref(),
            Some(&[Rc::from("qsMay.x")][..])
        );
        assert!(caught.slots()[1..].iter().all(|slot| slot.is_none()));
        assert_eq!(
            caught.provenance,
            ["qsMay.yaml", "window live in ss03", "identity catch-all"]
        );
        first_match_rows_open(&prepared.rows(), &rules, None, 1, None)
            .expect("the own rows keep their outcomes");
        let alone = fold_product(&bench.index, {
            let mut rows = bench.boundary_block("qsPea", "b", "qsPea.n");
            rows.push(bench.row(
                ["qsPea", "qsMay.x", "a", "#NA", "#NA", "#NA", "qsPea.x"],
                0,
                false,
            ));
            bench.product(rows, Vec::new())
        })
        .expect("folds alone");
        assert_eq!(
            alone.decision.rules.len() + 1,
            rules.len(),
            "the catch-all is the only new rule"
        );
    }

    /// The rows of each configuration that the settlement lookup of a font of the configurations' tables alone answers otherwise than the configuration's table: every configuration's rules in canonical labels ([`SharedRules`]), kept at their first occurrence in [`Spellings::rank`] order and table order and stably sorted by [`crate::crossconfig::bucket`], as the emission ships them (`fold` and `shipped_order` in engine/build-rs/src/emit_gsub.rs), then first-matched against every own row of every configuration in canonical labels. A key two configurations ship with two outcomes, which the emission refuses, is a miss too.
    fn shipped_misses(
        spellings: &Spellings,
        configs: &[(LabelRows<'_>, Vec<Rule>)],
    ) -> Vec<String> {
        let published: Vec<SharedRules> = configs
            .iter()
            .enumerate()
            .map(|(at, (_rows, rules))| SharedRules::of(spellings, at, rules))
            .collect();
        let mut order: Vec<usize> = (0..configs.len()).collect();
        order.sort_by_key(|config| spellings.rank(*config));
        let mut shipped: HashMap<&str, Vec<&crate::crossconfig::SharedRule>> = HashMap::default();
        let mut seen: HashMap<&str, (&str, usize)> = HashMap::default();
        let mut misses: Vec<String> = Vec::new();
        for config in order {
            for (input, rules) in &published[config].by_input {
                for rule in rules {
                    match seen.get(&*rule.key) {
                        None => {
                            seen.insert(&rule.key, (&rule.outcome, config));
                            shipped.entry(input).or_default().push(rule);
                        }
                        Some((outcome, first)) if *outcome != &*rule.outcome => {
                            misses.push(format!(
                                "({}) ships as {outcome} under {} and as {} under {}",
                                rule.key.replace('\t', ", "),
                                spellings.tokens()[*first],
                                rule.outcome,
                                spellings.tokens()[config]
                            ));
                        }
                        Some(_) => {}
                    }
                }
            }
        }
        for rules in shipped.values_mut() {
            rules.sort_by_key(|rule| rule.bucket);
        }
        for (config, (rows, _rules)) in configs.iter().enumerate() {
            for row in 0..rows.len() {
                let key = rows.key(row);
                let canonical: [String; 6] =
                    key.map(|label| spellings.canonical(config, label).into_owned());
                let outcome = rows.outcome(row);
                let wanted = if **outcome == *key[0] {
                    spellings.canonical(config, outcome).into_owned()
                } else {
                    outcome.to_string()
                };
                let fired = shipped
                    .get(canonical[0].as_str())
                    .and_then(|rules| {
                        rules.iter().find(|rule| {
                            rule.slots.iter().zip(&canonical[1..]).all(|(slot, label)| {
                                slot.as_ref().is_none_or(|members| {
                                    members.iter().any(|member| **member == **label)
                                })
                            })
                        })
                    })
                    .map_or_else(|| canonical[0].clone(), |rule| rule.outcome.to_string());
                if fired != wanted {
                    misses.push(format!(
                        "{}: {} ships as {fired}, not {wanted}",
                        spellings.tokens()[config],
                        key_repr(key)
                    ));
                }
            }
        }
        misses
    }

    /// Each configuration's own rows and its rules folded from them alone, with nothing imported.
    fn folded_alone(products: Vec<FixpointProduct>) -> Vec<Prepared> {
        products
            .into_iter()
            .map(|product| Prepared::new(product, None).expect("the product prepares"))
            .collect()
    }

    /// A fixture's products, one per configuration in list order.
    type Products = fn(&Bench) -> Vec<FixpointProduct>;

    /// The property the exchange exists for: in the order a font of the configurations' tables alone ships their rules, every own row of every configuration first-matches its own outcome. Each fixture breaks it when each configuration folds alone, and the exchange restores it.
    #[test]
    fn the_shipped_order_answers_every_configuration_s_rows_once_they_exchange() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let fixtures: [(&str, Products); 4] = [
            ("tea_left_products", tea_left_products),
            ("split_block_products", split_block_products),
            ("two_left_products", |bench| {
                two_left_products(bench, &["qsTea.y"])
            }),
            ("colliding_key_products", colliding_key_products),
        ];
        for (name, products) in fixtures {
            let alone = folded_alone(products(&bench));
            let configs: Vec<(LabelRows<'_>, Vec<Rule>)> = alone
                .iter()
                .map(|prepared| {
                    let mut folds = prepared.unfolded();
                    prepared
                        .fold_inputs(&bench.index, &Imports::default(), None, &mut folds)
                        .expect("each configuration folds alone");
                    (prepared.rows(), Prepared::rules(&folds))
                })
                .collect();
            assert!(
                !shipped_misses(&spellings, &configs).is_empty(),
                "{name}: folded alone, the shipped order already answers every row"
            );
            let held = exchange(&bench.index, &spellings, products(&bench))
                .unwrap_or_else(|error| panic!("{name}: {error}"));
            let configs: Vec<(LabelRows<'_>, Vec<Rule>)> = held
                .iter()
                .map(|config| (config.prepared.rows(), config.rules()))
                .collect();
            assert_eq!(
                shipped_misses(&spellings, &configs),
                Vec::<String>::new(),
                "{name}"
            );
        }
    }

    /// Two lefts `default` folds apart until a window `ss03` keeps live arrives for one of them, after which both share one block. The window's key has an own row under the other left, so that row, not the imported one, decides the rule's provenance, and the replay reduction keeps that left, so an own row reaches the rule and its certificate is an ordinary one rather than a guard's.
    #[test]
    fn a_block_an_import_merges_reads_its_rule_from_another_left_s_own_row() {
        let bench = Bench::new();
        let spellings = default_and_ss03(&bench.index);
        let held = exchange(
            &bench.index,
            &spellings,
            two_left_products(&bench, &["qsTea.y"]),
        )
        .expect("the exchange ends");
        let window = ["qsPea", "qsMay.x", "a", "c", "#NA", "#NA"];
        let imported: Vec<[&str; 6]> = held[0]
            .imports
            .rows()
            .iter()
            .map(ImportedRow::key_text)
            .collect();
        assert_eq!(imported, [window]);
        let rules = held[0].rules();
        let by_input = rules_by_input(&rules);
        let at = first_match(&by_input, window).expect("answered");
        let rule = &rules[at];
        assert_eq!(&*rule.outcome, "qsPea.y");
        assert_eq!(
            rule.backtrack.as_deref(),
            Some(&[Rc::from("qsMay.x"), Rc::from("qsTea.y")][..]),
            "the import merged the two lefts"
        );
        assert!(
            !rule
                .provenance
                .iter()
                .any(|pointer| pointer.starts_with("window live in")),
            "{:?}",
            rule.provenance
        );
        let mut lefts: ReplayLefts = HashMap::default();
        for fold in held[0].folds.iter().flatten() {
            lefts
                .entry(Rc::from("qsPea"))
                .or_default()
                .extend(fold.replay_lefts.iter().cloned());
        }
        assert!(
            lefts["qsPea"].contains("qsTea.y"),
            "the lending left is replayed"
        );
        let rows = held[0].prepared.rows();
        let first_rows = first_match_rows_open(&rows, &rules, Some(&lefts), 1, None)
            .expect("the own rows keep their outcomes");
        assert!(
            !first_rows[at].is_empty(),
            "an own row reaches the rule, so its certificate is not a guard's"
        );
    }

    /// One committed left, `qsMay.x`, whose group fallback settles to `qsPea.f`, and whose rows past `a` settle to the bare input before a boundary at slot `depth` (2, 3 or 4) and to `qsPea.x` before a letter there. `group_outcome` replaces `qsPea.f` before a boundary right after the left. The default block's near letter is `z`, so its rules never answer the left's rows.
    fn identity_boundary_rows(
        bench: &Bench,
        depth: usize,
        group_outcome: &str,
    ) -> Vec<TransitionRow> {
        let mut rows = bench.boundary_block("qsPea", "z", "qsPea.n");
        let edge = [
            "qsPea",
            "qsMay.x",
            "#EDGE",
            "#NA",
            "#NA",
            "#NA",
            group_outcome,
        ];
        rows.push(bench.row(edge, 0, false));
        rows.extend(bench.edge_kin(edge));
        let letters = ["a", "b", "c", "d"];
        let mut boundary = ["qsPea", "qsMay.x", "#NA", "#NA", "#NA", "#NA", "qsPea"];
        let mut letter = ["qsPea", "qsMay.x", "#NA", "#NA", "#NA", "#NA", "qsPea.x"];
        boundary[2..=depth].copy_from_slice(&letters[..depth - 1]);
        letter[2..=depth].copy_from_slice(&letters[..depth - 1]);
        boundary[depth + 1] = "#EDGE";
        letter[depth + 1] = letters[depth - 1];
        rows.push(bench.row(boundary, 0, false));
        rows.extend(bench.edge_kin(boundary));
        rows.push(bench.row(letter, 0, false));
        rows
    }

    /// An identity outcome before a boundary at a deeper slot is kept as an identity guard, beside the slot's identity fallback, when the nearest enclosing fallback has another outcome, so that fallback does not answer the boundary rows; with the enclosing fallback an identity too, both are left out and the rows fall through to the bare input. The replay over every row checks either way that every row gets its outcome.
    #[test]
    fn an_identity_boundary_slot_is_guarded_only_under_a_fallback_with_another_outcome() {
        let bench = Bench::new();
        for depth in 2..=4 {
            let guarded = fold_product(
                &bench.index,
                bench.product(identity_boundary_rows(&bench, depth, "qsPea.f"), Vec::new()),
            )
            .unwrap_or_else(|error| panic!("slot {depth}: {error}"));
            let open = fold_product(
                &bench.index,
                bench.product(identity_boundary_rows(&bench, depth, "qsPea"), Vec::new()),
            )
            .unwrap_or_else(|error| panic!("slot {depth} without a fallback: {error}"));
            let boundary_slot = |rule: &&Rule| {
                rule.backtrack.as_deref() == Some(&[Rc::from("qsMay.x")][..])
                    && rule.slots()[depth].as_ref().is_some_and(|members| {
                        members
                            .iter()
                            .map(|member| &**member)
                            .eq(BOUNDARY_LOOKAHEAD_CLASS)
                    })
            };
            let kept: Vec<&Rule> = guarded
                .decision
                .rules
                .iter()
                .filter(boundary_slot)
                .collect();
            assert_eq!(kept.len(), 1, "slot {depth}");
            assert_eq!(&*kept[0].outcome, "qsPea", "slot {depth}");
            assert!(
                !open.decision.rules.iter().any(|rule| boundary_slot(&rule)),
                "slot {depth}: with no fallback to guard against, the identity rule is left out"
            );
            assert_eq!(
                guarded.decision.identity_guard_rules,
                open.decision.identity_guard_rules + 2,
                "slot {depth}: the boundary rule and the slot's fallback are the guards"
            );
        }
    }
}
