//! Builds one certificate per settlement rule: a token stream whose settlement should make the rule fire. The stream is read off the rows the fixpoint recorded, not searched for over the finished table.
//!
//! A rule can fire when some string reaches a window the rule first-matches, and the rows already record such a string for every window they hold. A row's successor is a row whose input is the row's right1, whose left is the row's outcome, and whose right1, right2, and right3 are the row's right2, right3, and right4, as far as both rows carry them. A start row is a row whose left is a boundary, reached by the text of that one boundary. A chain of successors from a start row to a row, a row chain, gives the inputs that put the row's left state in place, and the row's own slots give the right context settlement read. [`RowChains`] finds the shortest such chain for every row with one breadth-first pass over the rows in their key order.
//!
//! The text a chain fixes ([`fixed_text`]) runs up to the last right slot any of its rows carries, which can be a slot of an earlier row that reaches past the last slot the row itself carries. Only the tail after it is open. An unformed formation pair at the end of the stream still needs the late-formation guard's follower and second slot, and a formed ligature at the end still needs a next token before which it forms. This module completes that tail, checks that the completed window still first-matches the rule under the fold's first-match-wins, and returns one token stream per rule. The build writes them into the windows head, and `run_build`'s witness stage settles each one through the crate and checks that its rule first-matches at some position. That check verifies the worklist's slot restrictions: a chain the worklist restricted wrongly would settle its certificate to a different rule. When no chain reaches any of a rule's rows, [`certify`] fails the build, naming the rule, the first such row, and why no chain reaches it: no producing window settled to the row's left before its input, or none carried one of its right slots (the worklist admitted a left state beside a right1 that no producing window had), or producers exist for all of them but none lies on a row chain itself.
//!
//! That pass compares only consecutive rows, so a chain can contradict itself two rows apart: a row's fourth slot stands where the row two after it has its second, and the row between them can leave that place at `#NA`. [`fixed_text`] takes the later row's label there when the earlier row settles alike with it, and otherwise the chain gives no text. When no chain of a rule's rows gives a certificate and one of them contradicts itself, [`other_text`] looks for longer chains to those rows, from the window back, holding beside each row the letters the later rows read. It is run only then, because its states are many more than the rows. If it finds none either, [`certify`] fails the build, and the error says that the fault may lie in this search and not in the rule.
//!
//! The chain is the shortest one, not the worklist's own, because the worklist is a stack. An item's first visitor is whatever the depth-first order reached it through, so those chains are thousands of letters long, and the witness stage would have to settle every letter. A breadth-first chain is as short as any text that reaches the row.
//!
//! Tail completion is a bounded search, because a token appended to satisfy one constraint can raise another: a follower that keeps a pair unformed can itself begin an unformed pair, and a ligature at the new end needs its own follower. Each step appends one token the first open constraint asks for and re-reads the whole stream. It tries boundaries first, because a boundary raises no new constraint, then letters in name order, up to `COMPLETION_DEPTH` appends. Several completions are kept per row and several rows per rule, because a concrete tail can make an earlier rule first-match the window, when that rule's deep class admits the tail's token where the row's `#NA` did not. The certificate is the first completion, of the first row in shortest-chain order, whose window the rule wins.
//!
//! A guard rule, which only windows imported from another configuration first-match ([`crate::crossconfig`]), gets its certificate the same way from one of those windows: the exporting configuration sends the tokens the window's row chain fixes there, and [`guard_certificate`] completes them and checks the rule against the window spelled in the receiving configuration's labels. Its token list starts with [`GUARD_MARKER`] and that configuration's token, and the witness stage settles it under that configuration.
//!
//! A certificate does not show that HarfBuzz applies the rule; `gate:conform` checks that over the compiled font. A certificate shows that the rule is reachable under the kernel's own settlement. The fold's unreachable-rule check cannot show this, because it replays only the table's own rows, and a row is reachable only if its left state is.

use std::cell::Cell;
use std::collections::VecDeque;
use std::ops::Range;

use crate::crossconfig::{ImportedRow, Spellings};
use crate::every_set::{COPY_SEPARATOR, LetterCombinations};
use crate::fixpoint::right_token_label;
use crate::fold::{KeyedRows, LabelRows, Rule, boundaryish, first_match, rules_by_input};
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::options::WindowOptions;
use crate::stream::Label;
use crate::types::{EDGE, NAMER_DOT, RightToken, SPACE, TokenKind, ZWNJ};

/// How many of a rule's first-matched rows, shortest chains first, the fold keeps for [`certify`] to try. The cap limits only the candidates: if a rule's only certifiable row is past the cap, the build fails.
pub const ROW_CAP: usize = 32;

/// How many tokens tail completion may append before giving a row up. Every constraint reads at most two tokens past the pair or ligature that raises it, so a completion that needs more than a few appends is following a chain of pairs that no reachable row carries.
const COMPLETION_DEPTH: usize = 6;

/// How many completed streams the search keeps per row before moving to the next row.
const COMPLETION_CAP: usize = 8;

/// How many rows, each with the letters known after it, [`other_text`] looks at for one window before it gives up. A search over a small alphabet ends well below it.
const SEARCH_CAP: usize = 4096;

/// How many texts [`other_text`] offers for one window before it gives up.
const TEXT_CAP: usize = 64;

/// The label of a slot the window does not carry, `table.NA_LABEL`.
const NA_LABEL: &str = "#NA";

/// The label the run edge carries, `table.EDGE_LABEL`.
const EDGE_LABEL: &str = "#EDGE";

/// The chain length of a row no start row reaches through the successor relation.
pub const UNREACHED: u32 = u32::MAX;

/// Every row's shortest row chain as [`certify`] and the exchange read it, a row at a time. The build holds the chains as stretches ([`ParkedChains`]); the tests also hold them a row at a time.
pub trait Chains {
    /// How many rows row `row`'s chain holds before it, or [`UNREACHED`] for a row no start row reaches.
    fn length(&self, row: usize) -> u32;

    /// The row that row `row` is reached from, which means something only for a reached row that is no start row.
    fn parent(&self, row: usize) -> u32;

    /// The rows of `row`'s chain, the start row first and `row` itself last, or `None` for an unreached row.
    fn chain(&self, row: usize) -> Option<Vec<usize>> {
        walked_chain(self, row)
    }

    /// Every chain held for `row`, as [`Chains::chain`] gives one: none for an unreached row, and one for each combination of the sets that reaches it over the table `every-set` ([`ParkedChains::over_each`]), the shortest first.
    fn every_chain(&self, row: usize) -> Vec<Vec<usize>> {
        self.chain(row).into_iter().collect()
    }
}

/// [`Chains::chain`] from the lengths and the parents.
fn walked_chain(chains: &(impl Chains + ?Sized), row: usize) -> Option<Vec<usize>> {
    let length = chains.length(row);
    if length == UNREACHED {
        return None;
    }
    let mut chain: Vec<usize> = Vec::with_capacity(length as usize + 1);
    let mut at = row;
    loop {
        chain.push(at);
        if chains.length(at) == 0 {
            break;
        }
        at = chains.parent(at) as usize;
    }
    chain.reverse();
    Some(chain)
}

/// Every row's shortest row chain a row at a time: the row it is reached from, and how many rows the chain holds before it (zero for a start row), [`UNREACHED`] for a row no start row reaches. Only the tests hold chains this way, eight bytes a row: the reference search fills it ([`RowChains::over_reference`]), and the search the build runs ([`ParkedChains::over`]) is checked against it.
#[cfg(test)]
pub struct RowChains {
    dist: Vec<u32>,
    parent: Vec<u32>,
}

/// One successor query, cut at the producer's first deep slot that is `#NA`, as label ids of the rows' pool. Every query holds the successor's input (the producer's right1), its left (the producer's outcome), and its right1 (the producer's right2). A query also holds the producer's right3 and right4 while they are carried. Labels past the cut are not stored, so they cannot make two otherwise equal queries differ.
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
enum SuccessorQuery {
    ThroughRight1([Label; 3]),
    ThroughRight2([Label; 4]),
    ThroughRight3([Label; 5]),
}

impl SuccessorQuery {
    fn from_prefix(prefix: [Label; 5], fixed: usize) -> Self {
        match fixed {
            3 => Self::ThroughRight1(prefix[..3].try_into().expect("three fixed labels")),
            4 => Self::ThroughRight2(prefix[..4].try_into().expect("four fixed labels")),
            5 => Self::ThroughRight3(prefix),
            _ => unreachable!("a successor query carries three to five labels"),
        }
    }
}

/// One run of rows a search reached together: rows `start..end`, each `dist` rows from a start row, through `parent`.
#[derive(Clone, Copy)]
struct Reached {
    start: u32,
    end: u32,
    dist: u8,
    parent: u32,
}

impl Reached {
    /// Takes `row` into the open run that ends before it, or opens one with it.
    #[inline]
    fn extend(open: &mut Option<Self>, row: u32, dist: u8, parent: u32) {
        match open {
            Some(run) => run.end = row + 1,
            None => {
                *open = Some(Self {
                    start: row,
                    end: row + 1,
                    dist,
                    parent,
                });
            }
        }
    }
}

#[cfg(test)]
impl RowChains {
    /// The chains the build's search finds ([`ParkedChains::over`]), a row at a time, for comparing with the reference search's.
    pub(crate) fn over(rows: &LabelRows<'_>) -> RowChains {
        let parked = ParkedChains::over(rows).expect("every chain length fits a stretch's byte");
        RowChains {
            dist: (0..rows.len()).map(|row| parked.length(row)).collect(),
            parent: (0..rows.len())
                .map(|row| Chains::parent(&parked, row))
                .collect(),
        }
    }

    /// The search a row at a time over the rows' texts, with no query skipped: every producer's runs are found again, and only a run already scanned is skipped.
    pub(crate) fn over_reference(rows: &LabelRows<'_>) -> RowChains {
        Self::over_reference_among(rows, |_| true)
    }

    /// [`RowChains::over_reference`] among the rows `stands` admits.
    fn over_reference_among(rows: &LabelRows<'_>, stands: impl Fn(usize) -> bool) -> RowChains {
        let count = rows.len();
        let mut dist = vec![UNREACHED; count];
        let mut parent = vec![UNREACHED; count];
        let mut queue: VecDeque<u32> = VecDeque::new();
        let mut scanned: HashSet<(u32, u32)> = HashSet::default();
        for (row, length) in dist.iter_mut().enumerate() {
            if boundaryish(rows.left(row)) && stands(row) {
                *length = 0;
                queue.push_back(row as u32);
            }
        }
        while let Some(row) = queue.pop_front() {
            let at = row as usize;
            let key = rows.key(at);
            if boundaryish(key[2]) {
                continue;
            }
            let outcome: &str = rows.outcome(at);
            let prefix: [&str; 5] = [key[2], outcome, key[3], key[4], key[5]];
            let fixed = prefix[3..]
                .iter()
                .position(|label| *label == NA_LABEL)
                .map_or(5, |open| 3 + open);
            // A successor carries the producer's fixed labels only as far as its own window enumerated slots, and every slot after that is `#NA`. So besides the run that matches the whole fixed prefix, each shorter prefix followed by `#NA` is also a run of successors: for example, the rows whose non-deep input leaves the third and fourth slots at `#NA`.
            let mut runs: Vec<(usize, usize)> = Vec::new();
            for carried in 3..=fixed {
                let mut wanted: Vec<&str> = prefix[..carried].to_vec();
                if carried < fixed {
                    wanted.push(NA_LABEL);
                }
                let width = wanted.len();
                let start = partition(rows, |key| key[..width] < wanted[..]);
                let end = partition(rows, |key| key[..width] <= wanted[..]);
                if start < end {
                    runs.push((start, end));
                }
            }
            for (start, end) in runs {
                if !scanned.insert((start as u32, end as u32)) {
                    continue;
                }
                for next in start..end {
                    if dist[next] == UNREACHED && stands(next) {
                        dist[next] = dist[at] + 1;
                        parent[next] = row;
                        queue.push_back(next as u32);
                    }
                }
            }
        }
        RowChains { dist, parent }
    }

    /// Every row's chain length, [`UNREACHED`] for a row no start row reaches.
    pub fn dist(&self) -> &[u32] {
        &self.dist
    }

    /// The chains parked ([`ParkedChains`]). A chain length past what a stretch's byte holds is refused, naming the field.
    pub fn park(self) -> Result<ParkedChains, String> {
        let Self { dist, parent } = self;
        let opens =
            |row: usize| row == 0 || dist[row] != dist[row - 1] || parent[row] != parent[row - 1];
        let count = (0..dist.len()).filter(|&row| opens(row)).count();
        let mut parked = ParkedChains {
            starts: Vec::with_capacity(count),
            dists: Vec::with_capacity(count),
            parents: Vec::with_capacity(count),
            last: Cell::new(0),
            under: Vec::new(),
            later: Vec::new(),
        };
        for row in (0..dist.len()).filter(|&row| opens(row)) {
            let length = match dist[row] {
                UNREACHED => PARKED_UNREACHED,
                length => u8::try_from(length)
                    .ok()
                    .filter(|byte| *byte != PARKED_UNREACHED)
                    .ok_or_else(|| {
                        format!(
                            "a parked row chain's dist {length} is past the {} a stretch's byte holds",
                            PARKED_UNREACHED - 1
                        )
                    })?,
            };
            parked.starts.push(u32::try_from(row).map_err(|_| {
                format!("a parked stretch's start row {row} is past what four bytes hold")
            })?);
            parked.dists.push(length);
            parked.parents.push(parent[row]);
        }
        Ok(parked)
    }
}

/// The byte a parked stretch holds for [`UNREACHED`]; every finite chain length it holds is below it.
const PARKED_UNREACHED: u8 = u8::MAX;

#[cfg(test)]
impl Chains for RowChains {
    fn length(&self, row: usize) -> u32 {
        self.dist[row]
    }

    fn parent(&self, row: usize) -> u32 {
        self.parent[row]
    }
}

/// Every row's shortest row chain as the build holds it, from the search that finds the chains ([`ParkedChains::over`]) through the parked product ([`crate::fold::Parked`]): the stretches of consecutive rows that share a parent and a chain length, each its first row, its length in a byte and its parent. The three fields are three arrays, because as one struct padding would take a stretch from nine bytes to twelve. A successor query gives its parent and length to contiguous runs of rows in key order, so a stretch usually spans several rows.
///
/// A row's stretch is the last one that starts at or before it. `last` is the stretch the last row asked about lay in: a reader that asks in row order, as the fold's replay does, finds the next row in that stretch or the one after it, and any other row by binary search.
pub struct ParkedChains {
    starts: Vec<u32>,
    dists: Vec<u8>,
    parents: Vec<u32>,
    last: Cell<usize>,
    /// Over the table `every-set`, the combinations of the sets each stretch's chain stands under, a bit a combination ([`LetterCombinations`]), and none for a stretch no text reaches. Every row of the chain holds those bits too. Empty for a configuration.
    under: Vec<u32>,
    /// Over the table `every-set`, the chains of the rows that some combinations reach later than others: the second of each row, the third, and so on, each with the combinations the ones before it lack. This one holds the first of each row, which is its shortest.
    later: Vec<ParkedChains>,
}

impl ParkedChains {
    /// Finds every row's shortest row chain, as stretches. Because the rows are in key order, a row's successors are a few contiguous runs found by binary search, one for each slot at which a successor's window may stop carrying slots, and a run gives every row it newly reaches the same parent and length, so the search records one [`Reached`] a run where a table by row would take eight bytes a row. The rows are searched breadth first from the start rows, and the runs, in the order they were reached, list the rows in the order the search visits them, so they are its queue, and a visited row's length is its run's. Each distinct successor query is searched only for the first producer in queue order that asks it: an equal query yields the same runs, whose rows the first producer has already reached. Distinct queries are still searched even when their runs overlap, and a run is scanned at most once. A query and a search key are label ids and their ranks ([`LabelPool::ranks`]), which order as the texts do. A row the search never reaches reads [`UNREACHED`], which the fold ranks as the longest chain. A chain length past what a stretch's byte holds is refused.
    pub fn over(rows: &LabelRows<'_>) -> Result<ParkedChains, String> {
        let search = Successors::over(rows)?;
        let count = rows.len();
        let mut reached = vec![0u64; count.div_ceil(64)];
        let mut runs: Vec<Reached> = Vec::new();
        let mut signatures: HashSet<SuccessorQuery> = HashSet::default();
        let mut scanned: HashSet<(u32, u32)> = HashSet::default();
        let mut open: Option<Reached> = None;
        for row in 0..count {
            if !search.starts(row) {
                runs.extend(open.take());
                continue;
            }
            reached[row / 64] |= 1 << (row % 64);
            Reached::extend(&mut open, row as u32, 0, UNREACHED);
        }
        runs.extend(open.take());
        let mut visited = 0;
        while visited < runs.len() {
            let Reached {
                start, end, dist, ..
            } = runs[visited];
            visited += 1;
            for row in start..end {
                let Some((prefix, fixed)) = search.query(row as usize) else {
                    continue;
                };
                if !signatures.insert(SuccessorQuery::from_prefix(prefix, fixed)) {
                    continue;
                }
                for (first, last) in search.runs(prefix, fixed) {
                    if !scanned.insert((first as u32, last as u32)) {
                        continue;
                    }
                    let mut open: Option<Reached> = None;
                    for next in first..last {
                        if reached[next / 64] & (1 << (next % 64)) != 0 {
                            runs.extend(open.take());
                            continue;
                        }
                        reached[next / 64] |= 1 << (next % 64);
                        Reached::extend(&mut open, next as u32, longer(dist)?, row);
                    }
                    runs.extend(open.take());
                }
            }
        }
        drop((reached, signatures, scanned));
        runs.sort_unstable_by_key(|run| run.start);
        let mut stretches = StretchWriter::default();
        stretches.fill(count, runs.iter().map(|run| (*run, 0)));
        Ok(stretches.finish(false))
    }

    /// [`ParkedChains::over`] for the table `every-set`: every row's shortest chain under each combination of the sets, whose rows all stand under it. `own` gives the combinations a row's labels stand under. One search carries them all: a run holds the combinations that reach its rows for the first time there, and passes on only those, so a row is visited again only for a combination that had not reached it. Between visits a row holds two bytes, the index of the combinations that have reached it and how many visits brought them.
    pub fn over_each(
        rows: &LabelRows<'_>,
        own: impl Fn(&[Label; 6]) -> u32,
    ) -> Result<ParkedChains, String> {
        struct Under {
            run: Reached,
            under: u32,
            visit: u32,
        }
        let search = Successors::over(rows)?;
        let count = rows.len();
        // What has reached a row: the combinations, and in how many visits.
        let mut states: Vec<(u32, u32)> = vec![(0, 0)];
        let mut state_ids: HashMap<(u32, u32), u16> = HashMap::default();
        let mut reached: Vec<u16> = vec![0; count];
        let mut runs: Vec<Under> = Vec::new();
        let mut asked: HashMap<SuccessorQuery, u32> = HashMap::default();
        let mut scanned: HashMap<(u32, u32), u32> = HashMap::default();
        let mut offer = |rows: Range<usize>,
                         under: u32,
                         dist: u8,
                         parent: u32,
                         runs: &mut Vec<Under>|
         -> Result<(), String> {
            let mut open: Option<Under> = None;
            for row in rows {
                let (held, visits) = states[usize::from(reached[row])];
                let fresh = match under & !held {
                    0 => 0,
                    fresh => fresh & own(&search.rows.ids(row)),
                };
                if fresh == 0 {
                    runs.extend(open.take());
                    continue;
                }
                let state = (held | fresh, visits + 1);
                reached[row] = match state_ids.get(&state) {
                    Some(id) => *id,
                    None => {
                        let id = u16::try_from(states.len())
                            .map_err(|_| "the combinations of the sets reach the rows in more ways than two bytes tell apart".to_owned())?;
                        states.push(state);
                        state_ids.insert(state, id);
                        id
                    }
                };
                if open
                    .as_ref()
                    .is_some_and(|run| (run.under, run.visit) != (fresh, visits))
                {
                    runs.extend(open.take());
                }
                match open.as_mut() {
                    Some(run) => run.run.end = row as u32 + 1,
                    None => {
                        open = Some(Under {
                            run: Reached {
                                start: row as u32,
                                end: row as u32 + 1,
                                dist,
                                parent,
                            },
                            under: fresh,
                            visit: visits,
                        });
                    }
                }
            }
            runs.extend(open.take());
            Ok(())
        };
        let mut start = 0;
        while start < count {
            let mut end = start;
            while end < count && search.starts(end) {
                end += 1;
            }
            offer(start..end, u32::MAX, 0, UNREACHED, &mut runs)?;
            start = end + 1;
        }
        let mut visited = 0;
        while visited < runs.len() {
            let Under {
                run: Reached {
                    start, end, dist, ..
                },
                under,
                ..
            } = runs[visited];
            visited += 1;
            for row in start..end {
                let Some((prefix, fixed)) = search.query(row as usize) else {
                    continue;
                };
                let asked = asked
                    .entry(SuccessorQuery::from_prefix(prefix, fixed))
                    .or_default();
                let under = under & !*asked;
                *asked |= under;
                if under == 0 {
                    continue;
                }
                for (first, last) in search.runs(prefix, fixed) {
                    let scanned = scanned.entry((first as u32, last as u32)).or_default();
                    let under = under & !*scanned;
                    *scanned |= under;
                    if under != 0 {
                        offer(first..last, under, longer(dist)?, row, &mut runs)?;
                    }
                }
            }
        }
        drop((reached, asked, scanned));
        runs.sort_unstable_by_key(|run| (run.visit, run.run.start));
        let mut layers = runs
            .chunk_by(|left, right| left.visit == right.visit)
            .map(|layer| {
                let mut stretches = StretchWriter::default();
                stretches.fill(count, layer.iter().map(|run| (run.run, run.under)));
                stretches.finish(true)
            });
        let mut first = layers.next().unwrap_or_else(|| {
            let mut none = StretchWriter::default();
            none.fill(count, std::iter::empty());
            none.finish(true)
        });
        first.later = layers.collect();
        Ok(first)
    }

    /// The stretches of consecutive rows that a start row reaches.
    pub fn reached(&self, count: usize) -> impl Iterator<Item = Range<usize>> {
        let ends = self.starts.iter().skip(1).map(|&start| start as usize);
        let ranges = self.starts.iter().map(|&start| start as usize);
        ranges
            .zip(ends.chain([count]))
            .zip(&self.dists)
            .filter(|(_, dist)| **dist != PARKED_UNREACHED)
            .map(|((start, end), _)| start..end)
    }

    /// The chains of [`ParkedChains::over_each`] over the rows `place` keeps: it gives how many of the rows before a row are kept, and every reached row is.
    pub fn renumbered(self, place: &impl Fn(usize) -> u32) -> ParkedChains {
        let mut kept = StretchWriter::default();
        for at in 0..self.starts.len() {
            let parent = match self.parents[at] {
                UNREACHED => UNREACHED,
                parent => place(parent as usize),
            };
            let start = place(self.starts[at] as usize);
            kept.push(start, self.dists[at], parent, self.under[at]);
        }
        let mut kept = kept.finish(true);
        let later = self.later.into_iter();
        kept.later = later.map(|chains| chains.renumbered(place)).collect();
        kept
    }

    /// The chain of a row that stands under combination `combination`, the start row first.
    fn chain_under(&self, row: usize, combination: u32) -> Vec<usize> {
        let mut chain = vec![row];
        loop {
            let at = chain[chain.len() - 1];
            let (layer, stretch) = std::iter::once(self)
                .chain(&self.later)
                .map(|layer| (layer, layer.stretch(at)))
                .find(|(layer, stretch)| layer.under[*stretch] >> combination & 1 == 1)
                .expect("a chain stands under a combination whole");
            if layer.dists[stretch] == 0 {
                break;
            }
            chain.push(layer.parents[stretch] as usize);
        }
        chain.reverse();
        chain
    }

    /// The combinations of the sets under which a text reaches the row, over the table `every-set`; every bit for a configuration.
    pub fn reached_under(&self, row: usize) -> u32 {
        if self.under.is_empty() {
            return u32::MAX;
        }
        std::iter::once(self)
            .chain(&self.later)
            .fold(0, |bits, layer| bits | layer.under[layer.stretch(row)])
    }

    /// The stretch row `row` lies in.
    fn stretch(&self, row: usize) -> usize {
        let at = stretch_of(&self.starts, self.last.get(), row);
        self.last.set(at);
        at
    }

    /// The chain lengths alone, for a reader that keeps its own place, as each thread of the fold's replay does.
    pub fn lengths(&self) -> ChainLengths<'_> {
        ChainLengths {
            starts: &self.starts,
            dists: &self.dists,
            last: 0,
        }
    }

    /// How many stretches the rows' chains take.
    pub fn len(&self) -> usize {
        self.starts.len()
    }

    pub fn is_empty(&self) -> bool {
        self.starts.is_empty()
    }

    /// The bytes the three arrays hold.
    pub fn bytes(&self) -> usize {
        self.starts.capacity() * size_of::<u32>()
            + self.dists.capacity()
            + self.parents.capacity() * size_of::<u32>()
            + self.under.capacity() * size_of::<u32>()
            + self.later.iter().map(ParkedChains::bytes).sum::<usize>()
    }
}

/// The length of a chain one row longer than `dist`.
fn longer(dist: u8) -> Result<u8, String> {
    dist.checked_add(1)
        .filter(|byte| *byte != PARKED_UNREACHED)
        .ok_or_else(|| {
            format!(
                "a parked row chain's dist {} is past the {} a stretch's byte holds",
                u32::from(dist) + 1,
                PARKED_UNREACHED - 1
            )
        })
}

/// What both chain searches read the rows through: which rows start a chain, and which rows succeed one.
struct Successors<'r, 'p> {
    rows: &'r LabelRows<'p>,
    ranks: Vec<u32>,
    boundary: Vec<bool>,
    na: Option<Label>,
}

impl<'r, 'p> Successors<'r, 'p> {
    fn over(rows: &'r LabelRows<'p>) -> Result<Self, String> {
        let count = rows.len();
        u32::try_from(count).map_err(|_| {
            format!("{count} label-grain rows are past what a row's four bytes hold")
        })?;
        let pool = rows.pool();
        Ok(Self {
            rows,
            ranks: pool.ranks(),
            boundary: (0..pool.len())
                .map(|id| boundaryish(pool.text(Label(id as u16))))
                .collect(),
            na: pool.find(NA_LABEL),
        })
    }

    #[inline]
    fn starts(&self, row: usize) -> bool {
        self.boundary[self.rows.base(row).left.0 as usize]
    }

    /// The labels a successor of row `row` starts with, and how many of them the row carries; none for a row whose text ends or meets a boundary next.
    #[inline]
    fn query(&self, row: usize) -> Option<([Label; 5], usize)> {
        let ids = self.rows.ids(row);
        if self.boundary[ids[2].0 as usize] {
            return None;
        }
        let prefix: [Label; 5] = [ids[2], self.rows.outcome_id(row), ids[3], ids[4], ids[5]];
        let fixed = prefix[3..]
            .iter()
            .position(|label| Some(*label) == self.na)
            .map_or(5, |open| 3 + open);
        Some((prefix, fixed))
    }

    /// The runs of rows that succeed a row with this query, each its first row and the one past its last.
    fn runs(&self, prefix: [Label; 5], fixed: usize) -> impl Iterator<Item = (usize, usize)> {
        let rank = |label: Label| self.ranks[label.0 as usize];
        (3..=fixed).filter_map(move |carried| {
            let mut wanted = [0u32; 6];
            for (slot, label) in prefix[..carried].iter().enumerate() {
                wanted[slot] = rank(*label);
            }
            let mut width = carried;
            if carried < fixed {
                // A successor carries the producer's fixed labels only as far as its own window enumerated slots, and every slot after that is `#NA`, so each shorter prefix followed by `#NA` is a run of successors too. No row carries a label the pool lacks.
                wanted[carried] = rank(self.na?);
                width += 1;
            }
            let wanted = &wanted[..width];
            let count = self.rows.len();
            let key = |at: usize| self.rows.ids(at).map(rank);
            let first = crate::fold::search(0, count, |at| key(at)[..width] < *wanted);
            let last = crate::fold::search(first, count, |at| key(at)[..width] <= *wanted);
            (first < last).then_some((first, last))
        })
    }
}

/// Stretches written in row order: one that starts where the last one does replaces it, and one with the last one's length, parent and combinations joins it.
#[derive(Default)]
struct StretchWriter {
    starts: Vec<u32>,
    dists: Vec<u8>,
    parents: Vec<u32>,
    under: Vec<u32>,
}

impl StretchWriter {
    fn push(&mut self, start: u32, dist: u8, parent: u32, under: u32) {
        if self.starts.last() == Some(&start) {
            self.starts.pop();
            self.dists.pop();
            self.parents.pop();
            self.under.pop();
        }
        if self.dists.last() != Some(&dist)
            || self.parents.last() != Some(&parent)
            || self.under.last() != Some(&under)
        {
            self.starts.push(start);
            self.dists.push(dist);
            self.parents.push(parent);
            self.under.push(under);
        }
    }

    /// Writes `runs`, disjoint and in row order, each with its combinations, and the unreached rows between them and up to `count`.
    fn fill(&mut self, count: usize, runs: impl Iterator<Item = (Reached, u32)>) {
        let mut next: u32 = 0;
        for (run, under) in runs {
            if next < run.start {
                self.push(next, PARKED_UNREACHED, UNREACHED, 0);
            }
            self.push(run.start, run.dist, run.parent, under);
            next = run.end;
        }
        if (next as usize) < count {
            self.push(next, PARKED_UNREACHED, UNREACHED, 0);
        }
    }

    /// The stretches, with their combinations when `sets` asks for them.
    fn finish(mut self, sets: bool) -> ParkedChains {
        if !sets {
            self.under = Vec::new();
        }
        self.starts.shrink_to_fit();
        self.dists.shrink_to_fit();
        self.parents.shrink_to_fit();
        self.under.shrink_to_fit();
        ParkedChains {
            starts: self.starts,
            dists: self.dists,
            parents: self.parents,
            last: Cell::new(0),
            under: self.under,
            later: Vec::new(),
        }
    }
}

/// The stretch of `starts` that row `row` lies in, tried first at `last`, where the last row asked about lay, and at the one after it.
fn stretch_of(starts: &[u32], last: usize, row: usize) -> usize {
    let past = |at: usize| starts.get(at).is_none_or(|&start| start as usize > row);
    if starts[last] as usize <= row && past(last + 1) {
        last
    } else if !past(last + 1) && past(last + 2) {
        last + 1
    } else {
        starts.partition_point(|&start| start as usize <= row) - 1
    }
}

/// The chain length a stretch's byte holds.
fn length_of(dist: u8) -> u32 {
    match dist {
        PARKED_UNREACHED => UNREACHED,
        length => u32::from(length),
    }
}

/// [`ParkedChains`]' lengths with a place of the reader's own ([`ParkedChains::lengths`]).
#[derive(Clone)]
pub struct ChainLengths<'a> {
    starts: &'a [u32],
    dists: &'a [u8],
    last: usize,
}

impl ChainLengths<'_> {
    /// [`Chains::length`].
    pub fn length(&mut self, row: usize) -> u32 {
        self.last = stretch_of(self.starts, self.last, row);
        length_of(self.dists[self.last])
    }
}

impl Chains for ParkedChains {
    fn length(&self, row: usize) -> u32 {
        length_of(self.dists[self.stretch(row)])
    }

    fn parent(&self, row: usize) -> u32 {
        self.parents[self.stretch(row)]
    }

    fn chain(&self, row: usize) -> Option<Vec<usize>> {
        if self.under.is_empty() {
            return walked_chain(self, row);
        }
        match self.under[self.stretch(row)] {
            0 => None,
            under => Some(self.chain_under(row, under.trailing_zeros())),
        }
    }

    fn every_chain(&self, row: usize) -> Vec<Vec<usize>> {
        if self.under.is_empty() {
            return self.chain(row).into_iter().collect();
        }
        let mut chains: Vec<Vec<usize>> = Vec::new();
        for layer in std::iter::once(self).chain(&self.later) {
            let under = layer.under[layer.stretch(row)];
            for combination in (0..u32::BITS).filter(|bit| under >> bit & 1 == 1) {
                let chain = self.chain_under(row, combination);
                if !chains.contains(&chain) {
                    chains.push(chain);
                }
            }
        }
        chains
    }
}

/// Asserts that two row-chain searches found the same parent and distance for every row.
#[cfg(test)]
pub(crate) fn assert_same_chains(expected: &RowChains, actual: &RowChains) {
    assert_eq!(actual.dist, expected.dist, "row-chain distances differ");
    assert_eq!(actual.parent, expected.parent, "row-chain parents differ");
}

/// The first row index for which `before` is false, over rows in their key order.
#[cfg(test)]
fn partition(rows: &LabelRows<'_>, before: impl Fn(&[&str; 6]) -> bool) -> usize {
    let mut low = 0usize;
    let mut high = rows.len();
    while low < high {
        let mid = low + (high - low) / 2;
        if before(&rows.key(mid)) {
            low = mid + 1;
        } else {
            high = mid;
        }
    }
    low
}

/// One certificate per rule, in rule order. Each is a token stream in the windows vocabulary: rune names for letters, and the three boundary glyph labels for boundaries. `first_rows` is the result of [`crate::fold::first_match_rows`]: the rows each rule first-matched under the replay, shortest chain first.
///
/// The fold has already shown that a replayed row first-matches every rule, so a rule for which no row completes into a certificate means that the worklist got a slot restriction wrong or that this module's search fell short, and this returns an error naming the rule. There are three kinds of error, one for each way a row can fail. If a chain of the rule contradicts itself and [`other_text`] finds no other that serves, `contradicted_error` says that this module's search may be at fault, whatever the other rows did. If no row chain reaches any of the rule's rows, `unreached_rows_error` names the first row and why no chain reaches it: its left before its input, or one of its right slots, that no producer supports, or producers for all of them that lie on no row chain themselves. If a chain reaches a row but no completion of its tail gives a window the rule wins, `untypable_error` names the rule's record and gives the first such row as an example.
///
/// A rule no own row first-matches is a guard rule, reached only by rows the configuration imported ([`crate::crossconfig`]), and `guard` gives its certificate ([`guard_certificate`]).
///
/// A hand-built test product can get an empty list instead of an error, in two cases: one of a rule's rows has a label the spec models no rune for, or an unreached row's left is no row's outcome. A build's product can do neither, because every label of an enumeration is a modeled rune or a boundary and every letter left is some window's outcome. `run_build`'s witness stage fails a table whose certificate count differs from its rule count, so an empty list cannot reach a font; the errors here are the check meant to catch a build's wrong slot restriction.
pub fn certify<'a>(
    index: &SpecIndex,
    options: &mut WindowOptions<'_>,
    chains: &impl Chains,
    rows: &impl KeyedRows<'a>,
    rules: &[Rule],
    first_rows: &[Vec<usize>],
    guard: &mut GuardHook<'_>,
) -> Result<Vec<Vec<String>>, String> {
    let by_input = rules_by_input(rules);
    let combinations = LetterCombinations::new(index);
    let mut certificates: Vec<Vec<String>> = Vec::with_capacity(rules.len());
    for (rule_index, rule) in rules.iter().enumerate() {
        if first_rows[rule_index].is_empty() {
            certificates.push(guard(options, rule_index)?);
            continue;
        }
        let mut found: Option<Vec<RightToken>> = None;
        let mut spelled_any = false;
        let mut unspellable_any = false;
        let mut unreached: Option<usize> = None;
        let mut contradicted: Option<usize> = None;
        'rows: for &row in &first_rows[rule_index] {
            let Some(shortest) = chains.chain(row) else {
                unreached.get_or_insert(row);
                continue;
            };
            let others = std::iter::once_with(|| chains.every_chain(row))
                .flatten()
                .skip(1);
            for chain in std::iter::once(shortest).chain(others) {
                let (tokens, position) = match fixed_text(index, rows, &chain) {
                    Ok(Some(fixed)) => fixed,
                    Ok(None) => {
                        contradicted.get_or_insert(row);
                        continue;
                    }
                    Err(_) => {
                        unspellable_any = true;
                        continue 'rows;
                    }
                };
                spelled_any = true;
                found = certifying(
                    index,
                    options,
                    &combinations,
                    rows,
                    &by_input,
                    rule_index,
                    row,
                    tokens,
                    position,
                )?;
                if found.is_some() {
                    break 'rows;
                }
            }
        }
        if found.is_none() && contradicted.is_some() && !unspellable_any {
            for &row in &first_rows[rule_index] {
                other_text(index, &combinations, rows, row, |tokens, position| {
                    found = certifying(
                        index,
                        options,
                        &combinations,
                        rows,
                        &by_input,
                        rule_index,
                        row,
                        tokens,
                        position,
                    )?;
                    Ok(found.is_some())
                })?;
                if found.is_some() {
                    break;
                }
            }
        }
        match found {
            Some(tokens) => certificates.push(
                tokens
                    .into_iter()
                    .map(|token| right_token_label(index, token))
                    .collect(),
            ),
            None if unspellable_any => return Ok(Vec::new()),
            None if let Some(row) = contradicted => {
                return Err(contradicted_error(rule_index, rule, &rows.key(row)));
            }
            None if !spelled_any => {
                let row = unreached.expect("a rule the replay handed rows to has at least one");
                match unreached_rows_error(
                    rows,
                    rule_index,
                    rule,
                    row,
                    first_rows[rule_index].len(),
                ) {
                    Some(error) => return Err(error),
                    None => return Ok(Vec::new()),
                }
            }
            None => {
                let windows = &first_rows[rule_index];
                return Err(untypable_error(
                    rule_index,
                    rule,
                    windows.len(),
                    &rows.key(windows[0]),
                ));
            }
        }
    }
    Ok(certificates)
}

/// The first completion of `tokens`, the text a chain fixes for `row` with the row's input at `position`, whose window there first-matches the rule, or `None`.
#[allow(clippy::too_many_arguments)]
fn certifying<'a>(
    index: &SpecIndex,
    options: &mut WindowOptions<'_>,
    combinations: &LetterCombinations,
    rows: &impl KeyedRows<'a>,
    by_input: &HashMap<&str, Vec<(usize, &Rule)>>,
    rule_index: usize,
    row: usize,
    tokens: Vec<RightToken>,
    position: usize,
) -> Result<Option<Vec<RightToken>>, String> {
    let mut completed: Vec<Vec<RightToken>> = Vec::new();
    let depth = COMPLETION_DEPTH;
    completions(index, options, combinations, tokens, depth, &mut completed)?;
    Ok(completed.into_iter().find(|candidate| {
        let key = window_at(
            index,
            candidate,
            position,
            rows.input_glyph(row),
            rows.left(row),
        );
        first_match(by_input, key.each_ref().map(String::as_str)) == Some(rule_index)
    }))
}

/// One window as an error message writes it, in the order a text reads: the input, the settled letter or boundary before it, and what follows it up to the end of the window's reach.
pub(crate) fn window_text(key: &[&str; 6]) -> String {
    let [input, left, rights @ ..] = key;
    let rights: Vec<&str> = rights
        .iter()
        .map(|label| match *label {
            EDGE_LABEL => "the end of the text",
            label => label,
        })
        .take_while(|label| *label != NA_LABEL)
        .collect();
    let left = match *left {
        EDGE_LABEL => "the start of the text",
        left => left,
    };
    if rights.is_empty() {
        format!("{input} after {left}")
    } else {
        format!("{input} after {left}, before {}", rights.join(" "))
    }
}

/// The error of a rule that answers windows of the table while no text holds any of them. It starts with the record the rule comes from, because that is what an author can edit, and gives the first window as an example.
fn untypable_error(rule_index: usize, rule: &Rule, windows: usize, example: &[&str; 6]) -> String {
    format!(
        "{}: the rule {} -> {} answers {windows} window(s) of the table, and no text holds any of them, for example {}. Ligatures leave no such letters standing together, so the table was built over windows that do not exist: this is a fault of the kernel's window options (rule {rule_index})",
        record_of(rule),
        rule.input_glyph,
        rule.outcome,
        window_text(example)
    )
}

/// The error of a rule whose certificate this module could not build, because the row chain it has for a window of the rule contradicts itself and [`other_text`] found no other that serves. A window past [`ROW_CAP`], or a text past that search's caps, may still serve, so the message puts the fault in the certificate and not in the rule.
fn contradicted_error(rule_index: usize, rule: &Rule, example: &[&str; 6]) -> String {
    format!(
        "{}: the build could not write a text that shows the rule {} -> {} firing. The letters it found to lead up to a window of the rule, for example {}, need two different letters in one place. The rule and its record may be right: this is a limit of the search for a certificate (rule {rule_index})",
        record_of(rule),
        rule.input_glyph,
        rule.outcome,
        window_text(example)
    )
}

/// The error of a guard rule none of whose windows has a chain that gives a text. Like [`contradicted_error`], it puts the fault in the search. `config` is the configuration the example is live in.
pub(crate) fn unchained_guard_error(
    rule_index: usize,
    rule: &Rule,
    example: &[&str; 6],
    config: &str,
) -> String {
    format!(
        "{}: the build could not write a text that shows the rule {} -> {} firing under {config}, where it found no letters to lead up to a window of the rule, for example {}. The rule and its record may be right: this is a limit of the search for a certificate (guard rule {rule_index})",
        record_of(rule),
        rule.input_glyph,
        rule.outcome,
        window_text(example)
    )
}

/// The same error as [`untypable_error`] for a guard rule, whose windows are other configurations' own: `config` is the one the example is live in.
pub(crate) fn untypable_guard_error(
    rule_index: usize,
    rule: &Rule,
    windows: usize,
    example: &[&str; 6],
    config: &str,
) -> String {
    format!(
        "{}: the rule {} -> {} is in the table for {windows} window(s) of other configurations, and no text holds any of them there, for example {} under {config} (guard rule {rule_index})",
        record_of(rule),
        rule.input_glyph,
        rule.outcome,
        window_text(example)
    )
}

/// The record a rule's first provenance line points at.
fn record_of(rule: &Rule) -> &str {
    rule.provenance
        .first()
        .map_or("a rule with no record", String::as_str)
}

/// What [`certify`] calls for a rule no own row first-matches: given the window options and the rule's index, its certificate or the error that fails the build.
pub type GuardHook<'g> =
    dyn FnMut(&mut WindowOptions<'_>, usize) -> Result<Vec<String>, String> + 'g;

/// The guard hook for a table that imports nothing: every rule has own rows, so a rule without any is an error.
pub fn no_guards(_options: &mut WindowOptions<'_>, rule: usize) -> Result<Vec<String>, String> {
    Err(format!(
        "rule {rule} has no replayed row, and the table imports none"
    ))
}

/// The first token of a guard rule's certificate. The second names the configuration the certificate settles under, and the rest are its token stream.
pub const GUARD_MARKER: &str = "#guard";

/// A guard rule's certificate from one row the configuration `receiver` imported: the row's chain in the configuration it is live in, completed over the formation guard's open tail as [`certify`] completes an own row's, and kept when the window at the row's position, spelled in the receiver's labels, first-matches the rule in `by_input`. It is `[GUARD_MARKER, <source configuration>, tokens…]`, and `run_build`'s witness stage settles the tokens under the source configuration and first-matches the receiver's rules at each position. Returns `None` when the row has no chain or no completion works. The formation guard is the same under every configuration, so the receiver's `options` complete the tail.
pub fn guard_certificate(
    index: &SpecIndex,
    options: &mut WindowOptions<'_>,
    spellings: &Spellings,
    receiver: usize,
    by_input: &HashMap<&str, Vec<(usize, &Rule)>>,
    rule_index: usize,
    imported: &ImportedRow,
) -> Result<Option<Vec<String>>, String> {
    let Some((tokens, position)) = imported.chain.clone() else {
        return Ok(None);
    };
    let source = imported.source;
    let input = spellings.translate(receiver, source, &imported.key[0]);
    let left = spellings.translate(receiver, source, &imported.key[1]);
    let mut completed: Vec<Vec<RightToken>> = Vec::new();
    let combinations = LetterCombinations::new(index);
    let depth = COMPLETION_DEPTH;
    completions(index, options, &combinations, tokens, depth, &mut completed)?;
    for candidate in completed {
        let window = window_at(index, &candidate, position, &input, &left);
        let spelled: [String; 6] =
            std::array::from_fn(|slot| spellings.translate(source, receiver, &window[slot]));
        if first_match(by_input, spelled.each_ref().map(String::as_str)) == Some(rule_index) {
            let mut certificate = vec![GUARD_MARKER.to_owned(), spellings.tokens()[source].clone()];
            certificate.extend(
                candidate
                    .into_iter()
                    .map(|token| right_token_label(index, token)),
            );
            return Ok(Some(certificate));
        }
    }
    Ok(None)
}

/// The error message for a rule none of whose replayed rows lies on a row chain. It names the rule, the first such row, and why no chain reaches that row. A producer of the row would be a row whose outcome is the row's left, whose right1 is the row's input, and whose right2, right3, and right4 equal the row's right1, right2, and right3 up to the first `#NA`. This filters the rows by those conditions in that order, and the first condition no row meets is what the worklist admitted without a window to produce it: the left before the input, or an unsupported right slot. When every condition has rows that meet it, no slot is unsupported, and the message says instead that none of those producers lies on a row chain. Returns `None` when no row settles to the row's left at all. The worklist only admits a left it settled in some window, so that happens only in a hand-built product, which gets the empty certificate list.
fn unreached_rows_error<'a>(
    rows: &impl KeyedRows<'a>,
    rule_index: usize,
    rule: &Rule,
    row: usize,
    count: usize,
) -> Option<String> {
    let key = rows.key(row);
    let [input, left, right1, right2, right3, _right4] = key;
    let mut producers: Vec<usize> = (0..rows.len())
        .filter(|&other| rows.outcome(other).as_ref() == left)
        .collect();
    if producers.is_empty() {
        return None;
    }
    producers.retain(|&other| rows.key(other)[2] == input);
    let finding = if producers.is_empty() {
        format!(
            "has a left no row produces before its input: rows settle to {left}, but none of them before {input}, so that left before this input was never produced"
        )
    } else {
        let slots: [(&str, &str, &str); 3] = [
            (right1, "right1", "second"),
            (right2, "right2", "third"),
            (right3, "right3", "fourth"),
        ];
        let mut unsupported: Option<String> = None;
        for (slot, (label, name, ordinal)) in slots.into_iter().enumerate() {
            if label == NA_LABEL {
                break;
            }
            producers.retain(|&other| rows.key(other)[3 + slot] == label);
            if producers.is_empty() {
                unsupported = Some(format!(
                    "has an unsupported right slot: rows settle to {left} before {input}, but none of them carries {label} at its {ordinal} slot, so {name} {label} beside that left was never produced"
                ));
                break;
            }
        }
        unsupported.unwrap_or_else(|| {
            "has producers for its left before its input and for every right slot it carries, but none of those producers lies on a row chain from a start row itself".to_owned()
        })
    };
    Some(format!(
        "rule {rule_index} ({} -> {}) first-matches {count} replayed row(s) and none of them lies on a row chain from a start row; the first, ({}, {}, {}, {}, {}, {}), {finding}",
        rule.input_glyph, rule.outcome, key[0], key[1], key[2], key[3], key[4], key[5]
    ))
}

/// The text one chain of a replayed row fixes, and the position of the row's input in it: the start row's boundary (left out when it is the run edge), the family of each chain row's input in turn, and every right slot any chain row carries, each at its own place. An earlier row's slots can reach past the last ones the row itself carries, and they are part of the text, because the letter before the row settled as it did only before them. Tail completion chooses only what follows.
///
/// Consecutive rows of a chain agree on every slot both carry, but a row's fourth slot stands where the row two after it has its second, and the row between them can leave that place at `#NA`. Where the two differ, the later row's label is the text's, and the chain still holds when the earlier row settles alike with that label in its fourth slot ([`settles_alike`]); otherwise no text holds the chain, which is `None`. An error is a label the spec does not model.
fn fixed_text<'a>(
    index: &SpecIndex,
    rows: &impl KeyedRows<'a>,
    chain: &[usize],
) -> Result<Option<(Vec<RightToken>, usize)>, String> {
    let mut tokens: Vec<RightToken> = Vec::with_capacity(chain.len() + 5);
    if let Some(boundary) = slot_token(index, rows.left(chain[0]))? {
        tokens.push(boundary);
    }
    let first = tokens.len();
    for &held in chain {
        tokens.push(input_token(index, rows.input_glyph(held))?);
    }
    let position = tokens.len() - 1;
    let mut ended = false;
    for (at, &held) in chain.iter().enumerate().rev() {
        for (slot, label) in rows.key(held)[2..].iter().enumerate() {
            if *label == NA_LABEL {
                break;
            }
            let place = first + at + 1 + slot;
            let read = slot_token(index, label)?;
            if place == tokens.len() && !ended {
                match read {
                    Some(token) => tokens.push(token),
                    None => ended = true,
                }
            } else {
                let stands = tokens.get(place).copied();
                if stands != read && !(slot == 3 && settles_alike(index, rows, held, stands)) {
                    return Ok(None);
                }
            }
        }
    }
    Ok(Some((tokens, position)))
}

/// Whether the rows hold `row`'s window with `fourth` in its fourth slot, `None` being the end of the text, and settle it as they settle `row`.
fn settles_alike<'a>(
    index: &SpecIndex,
    rows: &impl KeyedRows<'a>,
    row: usize,
    fourth: Option<RightToken>,
) -> bool {
    let label = fourth.map_or_else(
        || EDGE_LABEL.to_owned(),
        |token| right_token_label(index, token),
    );
    let mut key = rows.key(row);
    key[5] = &label;
    let at = rows.lower_bound(0, rows.len(), &key);
    at < rows.len() && rows.key(at) == key && rows.outcome(at) == rows.outcome(row)
}

/// The tokens [`fixed_text`] reads for `row` and the position of the row's input among them, or the first text of [`other_text`] where the row's own chain contradicts itself; `None` for a row no start row reaches, or that search finds no text for.
pub(crate) fn fixed_tokens<'a>(
    index: &SpecIndex,
    chains: &impl Chains,
    rows: &impl KeyedRows<'a>,
    row: usize,
) -> Result<Option<(Vec<RightToken>, usize)>, String> {
    let Some(chain) = chains.chain(row) else {
        return Ok(None);
    };
    if let Some(fixed) = fixed_text(index, rows, &chain)? {
        return Ok(Some(fixed));
    }
    let mut found = None;
    let combinations = LetterCombinations::new(index);
    other_text(index, &combinations, rows, row, |tokens, position| {
        found = Some((tokens, position));
        Ok(true)
    })?;
    Ok(found)
}

/// A row [`other_text`] reached, with the labels of the text after the row's input as far as the rows from it to the window read them, how many rows lie between it and the window, and combinations of the sets that all of those letters stand under ([`LetterCombinations`]).
struct Behind<'a> {
    row: usize,
    after: Vec<&'a str>,
    steps: usize,
    under: u32,
}

/// Offers `accept` texts that reach `row`'s window, shortest first, until it takes one, and returns whether it did. Where a chain holds only its rows, this search holds beside each row the letters every later row reads, so no two rows of a text it offers disagree on a place, and each letter before the window settles as its row says. It walks from the window back to a start row, one producer at a time, and looks at a row again only when the three labels a row before it can read past its input are others, or under a combination of the sets it had not been reached under, so the letters of a text it offers agree on the sets too.
///
/// Every reached window of the table lies at the end of such a walk or is in no text, so when the search ends without a text and below its caps ([`SEARCH_CAP`], [`TEXT_CAP`]), no text holds the window.
fn other_text<'a>(
    index: &SpecIndex,
    combinations: &LetterCombinations,
    rows: &impl KeyedRows<'a>,
    row: usize,
    mut accept: impl FnMut(Vec<RightToken>, usize) -> Result<bool, String>,
) -> Result<bool, String> {
    let stands = |input: &str, slots: &[&str]| -> Result<u32, String> {
        let mut under = combinations.of(input_token(index, input)?);
        for label in slots {
            if let Some(token) = slot_token(index, label)? {
                under &= combinations.of(token);
            }
        }
        Ok(under)
    };
    let mut after: Vec<&str> = Vec::new();
    read_past(&mut after, &rows.key(row)[2..]);
    let under = stands(rows.input_glyph(row), &after)?;
    let mut seen: HashMap<(usize, Vec<&str>), u32> = HashMap::default();
    seen.insert((row, after[..after.len().min(3)].to_vec()), under);
    let mut queue: VecDeque<Behind<'_>> = VecDeque::from([Behind {
        row,
        after,
        steps: 0,
        under,
    }]);
    let mut offered = 0usize;
    while let Some(Behind {
        row,
        after,
        steps,
        under,
    }) = queue.pop_front()
    {
        let left = rows.left(row);
        if boundaryish(left) {
            let mut tokens: Vec<RightToken> = slot_token(index, left)?.into_iter().collect();
            let position = tokens.len() + steps;
            tokens.push(input_token(index, rows.input_glyph(row))?);
            for label in &after {
                tokens.extend(slot_token(index, label)?);
            }
            if accept(tokens, position)? {
                return Ok(true);
            }
            offered += 1;
            if offered == TEXT_CAP {
                return Ok(false);
            }
            continue;
        }
        let mut known: Vec<&str> = vec![rows.input_glyph(row)];
        known.extend(&after);
        for producer in producers(rows, left, &known) {
            if seen.len() == SEARCH_CAP {
                break;
            }
            let mut after = known.clone();
            read_past(&mut after, &rows.key(producer)[2..]);
            let under = under & stands(rows.input_glyph(producer), &after[known.len()..])?;
            if under == 0 {
                continue;
            }
            let held = seen
                .entry((producer, after[..after.len().min(3)].to_vec()))
                .or_default();
            let fresh = under & !*held;
            *held |= fresh;
            if fresh != 0 {
                queue.push_back(Behind {
                    row: producer,
                    after,
                    steps: steps + 1,
                    under: fresh,
                });
            }
        }
    }
    Ok(false)
}

/// Adds to `after`, the labels known from a row's first right slot on, those the row carries past them.
fn read_past<'a>(after: &mut Vec<&'a str>, slots: &[&'a str]) {
    let carried = slots
        .iter()
        .position(|label| *label == NA_LABEL)
        .unwrap_or(slots.len());
    if after.len() < carried {
        after.extend(&slots[after.len()..carried]);
    }
}

/// The rows that settle to `outcome` with `known`, one label or more, in their right slots, as far as each row carries them. A settled label names its letter alone, whichever copy settled to it in the table `every-set`, so the rows of every copy are read; they lie together in key order.
fn producers<'a>(rows: &impl KeyedRows<'a>, outcome: &str, known: &[&'a str]) -> Vec<usize> {
    let letter = |label: &'a str| label.split(['.', COPY_SEPARATOR]).next();
    let family = outcome.split('.').next().unwrap_or(outcome);
    let mut found: Vec<usize> = Vec::new();
    let mut at = rows.lower_bound(0, rows.len(), &[family]);
    while at < rows.len() {
        let key = rows.key(at);
        if letter(key[0]) != Some(family) {
            break;
        }
        let end = rows.upper_bound(at, rows.len(), &key[..2]);
        let mut wanted: Vec<&str> = key[..2].to_vec();
        let mut span = (at, end);
        for (slot, label) in known.iter().take(4).enumerate() {
            if slot > 0 {
                wanted.push(NA_LABEL);
                found.extend(
                    rows.lower_bound(span.0, span.1, &wanted)
                        ..rows.upper_bound(span.0, span.1, &wanted),
                );
                wanted.pop();
            }
            wanted.push(label);
            span = (
                rows.lower_bound(span.0, span.1, &wanted),
                rows.upper_bound(span.0, span.1, &wanted),
            );
        }
        found.extend(span.0..span.1);
        at = end;
    }
    found.retain(|&producer| **rows.outcome(producer) == *outcome);
    found
}

/// The letter token for a row's input label: the family before any stance or lock suffix.
fn input_token(index: &SpecIndex, input_glyph: &str) -> Result<RightToken, String> {
    letter_of(index, input_glyph.split('.').next().unwrap_or(input_glyph))
}

/// The letter token for a rune name, or an error when the spec models no rune by that name. A class id would be such a name, but the fold expands class ids before rows reach this module.
fn letter_of(index: &SpecIndex, name: &str) -> Result<RightToken, String> {
    index
        .sym_of(name)
        .filter(|rune| index.is_modeled(*rune))
        .and_then(|rune| index.letter(rune))
        .ok_or_else(|| format!("certificate: {name} names no rune the spec models"))
}

/// The token for one right-slot label: `None` for `#EDGE` and `#NA`, since both mean the text stops there.
fn slot_token(index: &SpecIndex, label: &str) -> Result<Option<RightToken>, String> {
    match label {
        EDGE_LABEL | NA_LABEL => Ok(None),
        "space" => Ok(Some(SPACE)),
        "uni200C" => Ok(Some(ZWNJ)),
        "periodcentered" => Ok(Some(NAMER_DOT)),
        name => letter_of(index, name).map(Some),
    }
}

/// The six labels of the window at `position` in a completed stream: the row's own input and left labels, then the four right slots read off the tokens. A slot past the end of the stream is `#EDGE`, and every slot after the first boundary or `#EDGE` is `#NA`, since no record reads past a boundary.
fn window_at(
    index: &SpecIndex,
    tokens: &[RightToken],
    position: usize,
    input_label: &str,
    left_label: &str,
) -> [String; 6] {
    let mut rights: [String; 4] = [
        NA_LABEL.to_owned(),
        NA_LABEL.to_owned(),
        NA_LABEL.to_owned(),
        NA_LABEL.to_owned(),
    ];
    let mut open = true;
    for (slot, right) in rights.iter_mut().enumerate() {
        if !open {
            break;
        }
        let at = position + 1 + slot;
        *right = match tokens.get(at) {
            Some(token) => right_token_label(index, *token),
            None => EDGE_LABEL.to_owned(),
        };
        open = !boundaryish(right);
    }
    let [right1, right2, right3, right4] = rights;
    [
        input_label.to_owned(),
        left_label.to_owned(),
        right1,
        right2,
        right3,
        right4,
    ]
}

/// What the first open constraint of a stream asks for.
enum Verdict {
    /// Every formation constraint the stream raises is satisfied within it.
    Complete,
    /// A constraint is violated by tokens already in the stream, so no appended token can satisfy it.
    Dead,
    /// A constraint reads one slot past the end, and these are the tokens that would satisfy it there, in the order to try them.
    Needs(Vec<RightToken>),
}

/// Checks the formation constraints a post-formation token stream must satisfy for the raw replay to return the same stream, left to right, and reports the first one the stream does not satisfy. An unformed formation pair needs the late-formation guard to fire, which takes a follower the pair's unformed map names and a second slot that follower's allowed set admits. A formed ligature needs its own guard not to fire over the two raw tokens after it. A pair before a boundary always forms, so a boundary follower makes the stream [`Verdict::Dead`], as do labels that a three-letter ligature forms over ([`WindowOptions::forms_longer`]).
fn open_constraint(
    index: &SpecIndex,
    options: &mut WindowOptions<'_>,
    tokens: &[RightToken],
) -> Result<Verdict, String> {
    let count = tokens.len();
    for (at, token) in tokens.iter().enumerate() {
        if token.kind() != TokenKind::Letter {
            continue;
        }
        let lead = token.letter();
        if options.forms_longer(&tokens[at..]) {
            return Ok(Verdict::Dead);
        }
        if at + 1 < count
            && tokens[at + 1].kind() == TokenKind::Letter
            && options
                .formation_pairs
                .contains(&(lead, tokens[at + 1].letter()))
        {
            let Some(map) = options
                .unformed
                .get(&(lead, tokens[at + 1].letter()))
                .cloned()
            else {
                return Ok(Verdict::Dead);
            };
            if at + 2 >= count {
                let mut followers: Vec<RightToken> = map
                    .keys()
                    .map(|rune| {
                        index
                            .letter(*rune)
                            .expect("a follower map keys modeled runes")
                    })
                    .collect();
                followers.sort_by(|left, right| {
                    index
                        .resolve(left.letter())
                        .cmp(index.resolve(right.letter()))
                });
                return Ok(Verdict::Needs(followers));
            }
            let follower = tokens[at + 2];
            if follower.kind() != TokenKind::Letter {
                return Ok(Verdict::Dead);
            }
            match map.get(&follower.letter()) {
                None => return Ok(Verdict::Dead),
                Some(None) => {}
                Some(Some(allowed)) => {
                    let second = tokens.get(at + 3).copied().unwrap_or(EDGE);
                    if !allowed.contains(&second) {
                        if at + 3 < count {
                            return Ok(Verdict::Dead);
                        }
                        return Ok(Verdict::Needs(ordered(
                            index,
                            allowed.iter().copied().filter(|token| *token != EDGE),
                        )));
                    }
                }
            }
        }
        if options.liga_sequences.contains_key(&lead) {
            let next1 = tokens.get(at + 1).copied().unwrap_or(EDGE);
            if next1.kind() != TokenKind::Letter {
                continue;
            }
            let next2 = tokens.get(at + 2).copied().unwrap_or(EDGE);
            if !options
                .liga_formed_before(lead, next1, Some(next2))
                .map_err(|error| error.to_string())?
            {
                if at + 2 < count {
                    return Ok(Verdict::Dead);
                }
                let mut candidates: Vec<RightToken> = Vec::new();
                for option in options.right_boundaries.clone() {
                    if option != EDGE
                        && options
                            .liga_formed_before(lead, next1, Some(option))
                            .map_err(|error| error.to_string())?
                    {
                        candidates.push(option);
                    }
                }
                for option in options.right_letters.clone() {
                    if options
                        .liga_formed_before(lead, next1, Some(option))
                        .map_err(|error| error.to_string())?
                    {
                        candidates.push(option);
                    }
                }
                return Ok(Verdict::Needs(candidates));
            }
        }
    }
    Ok(Verdict::Complete)
}

/// Candidates in the order the search tries them: the boundaries in [`crate::options::RIGHT_BOUNDARIES`] order, then the letters by name.
fn ordered(index: &SpecIndex, candidates: impl Iterator<Item = RightToken>) -> Vec<RightToken> {
    let mut boundaries: Vec<RightToken> = Vec::new();
    let mut letters: Vec<RightToken> = Vec::new();
    for candidate in candidates {
        if candidate.kind() == TokenKind::Letter {
            letters.push(candidate);
        } else {
            boundaries.push(candidate);
        }
    }
    boundaries.sort();
    letters.sort_by(|left, right| {
        index
            .resolve(left.letter())
            .cmp(index.resolve(right.letter()))
    });
    boundaries.extend(letters);
    boundaries
}

/// Appends to `out` every completion of `tokens` the bounded search reaches, up to [`COMPLETION_CAP`] in all: the stream itself when nothing is open, or else each candidate the first open constraint asks for, appended and completed in turn. A candidate that would form a pair with the stream's last token that no unformed window admits is skipped before it is appended, since the re-read would find the stream dead.
fn completions(
    index: &SpecIndex,
    options: &mut WindowOptions<'_>,
    combinations: &LetterCombinations,
    tokens: Vec<RightToken>,
    depth: usize,
    out: &mut Vec<Vec<RightToken>>,
) -> Result<(), String> {
    if out.len() >= COMPLETION_CAP {
        return Ok(());
    }
    match open_constraint(index, options, &tokens)? {
        Verdict::Complete => out.push(tokens),
        Verdict::Dead => {}
        Verdict::Needs(candidates) => {
            if depth == 0 {
                return Ok(());
            }
            for candidate in candidates {
                if let Some(last) = tokens.last()
                    && last.kind() == TokenKind::Letter
                    && options.formation_impossible(last.letter(), candidate)
                {
                    continue;
                }
                let mut extended = tokens.clone();
                extended.push(candidate);
                if combinations.of_all(extended.iter().copied()) == 0 {
                    continue;
                }
                completions(index, options, combinations, extended, depth - 1, out)?;
                if out.len() >= COMPLETION_CAP {
                    break;
                }
            }
        }
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::fixpoint::{EnumerationModes, enumerate_transitions};
    use crate::fold::{FoldRow, expand, first_match_rows, fold_product};
    use crate::index::fixtures;
    use crate::stream::{FixpointProduct, Label, LabelPool, TransitionRow};
    use crate::types::{NotesId, SettledId};
    use std::rc::Rc;

    const DEFAULT_MODES: EnumerationModes = EnumerationModes {
        simulated_prospect: true,
        follower_prefer_slots: true,
        deep_classes: true,
    };

    fn checked_chains(rows: &LabelRows<'_>) -> RowChains {
        let reference = RowChains::over_reference(rows);
        let production = RowChains::over(rows);
        assert_same_chains(&reference, &production);
        let stretches = ParkedChains::over(rows).expect("every length fits a stretch's byte");
        let parked = RowChains::over_reference(rows)
            .park()
            .expect("every length fits a stretch's byte");
        assert_eq!(
            (&stretches.starts, &stretches.dists, &stretches.parents),
            (&parked.starts, &parked.dists, &parked.parents),
            "the search's stretches are the ones the chains park to"
        );
        production
    }

    /// A compact hand-built label-row stream. Each row gets its own outcome id; the row-chain searches read no settled record or cell, so those product tables stay empty.
    fn chain_fixture(records: &[[&str; 7]]) -> (FixpointProduct, Vec<FoldRow>) {
        let mut labels = LabelPool::default();
        let mut outcomes = Vec::with_capacity(records.len());
        let mut transitions = Vec::with_capacity(records.len());
        for record in records {
            let [input_glyph, left, right1, right2, right3, right4, outcome] =
                (*record).map(|text| labels.intern(text));
            let settled = SettledId::at(outcomes.len());
            outcomes.push(outcome);
            transitions.push(TransitionRow {
                input_glyph,
                left,
                right1,
                right2,
                right3,
                right4,
                settled,
                left_settled: None,
                provenance: NotesId::at(0),
                prospect: 0,
                joint: false,
            });
        }
        transitions.sort_by(|left, right| left.key(&labels).cmp(&right.key(&labels)));
        let product = FixpointProduct {
            config: "chain-fixture".to_owned(),
            transitions,
            labels,
            outcomes,
            deep_classes: Vec::new(),
            cited_provenance: Vec::new(),
            cells: Vec::new(),
            settled_records: Vec::new(),
            notes: vec![Vec::new()],
            passed_over: Vec::new(),
        };
        let fold = product
            .transitions
            .iter()
            .enumerate()
            .map(|(class_row, row)| FoldRow::new(class_row, row.right3, row.right4, false))
            .collect();
        (product, fold)
    }

    fn query_at(rows: &LabelRows<'_>, row: usize) -> (SuccessorQuery, usize) {
        let ids = rows.ids(row);
        let na = rows.pool().find(NA_LABEL);
        let prefix = [ids[2], rows.outcome_id(row), ids[3], ids[4], ids[5]];
        let fixed = prefix[3..]
            .iter()
            .position(|label| Some(*label) == na)
            .map_or(5, |open| 3 + open);
        (SuccessorQuery::from_prefix(prefix, fixed), fixed)
    }

    fn ranges_at(rows: &LabelRows<'_>, row: usize) -> Vec<(usize, usize)> {
        let key = rows.key(row);
        let prefix = [key[2], rows.outcome(row).as_ref(), key[3], key[4], key[5]];
        let (_, fixed) = query_at(rows, row);
        let mut ranges = Vec::new();
        for carried in 3..=fixed {
            let mut wanted = prefix[..carried].to_vec();
            if carried < fixed {
                wanted.push(NA_LABEL);
            }
            let width = wanted.len();
            let start = partition(rows, |candidate| candidate[..width] < wanted[..]);
            let end = partition(rows, |candidate| candidate[..width] <= wanted[..]);
            if start < end {
                ranges.push((start, end));
            }
        }
        ranges
    }

    /// Parked chains give every row's length and parent, an unreached row and the longest length a stretch's byte holds among them, from one stretch for each run of rows that share both, whether the rows are asked in order, in reverse or each after every other. A chain one row longer is refused, naming the field.
    #[test]
    fn parked_chains_read_back_every_length_a_byte_holds_and_refuse_a_longer_one() {
        let dist = vec![0, 0, 254, 254, 254, UNREACHED, UNREACHED, 1];
        let parent = vec![UNREACHED, UNREACHED, 0, 0, 1, UNREACHED, UNREACHED, 0];
        let chains = RowChains {
            dist: dist.clone(),
            parent: parent.clone(),
        };
        let parked = chains.park().expect("every length fits a stretch's byte");
        assert_eq!(parked.len(), 5);
        let rows = 0..dist.len();
        let pairs = rows
            .clone()
            .flat_map(|first| rows.clone().map(move |second| [first, second]))
            .flatten();
        for row in rows.clone().chain(rows.clone().rev()).chain(pairs) {
            assert_eq!(parked.length(row), dist[row], "row {row}");
            assert_eq!(Chains::parent(&parked, row), parent[row], "row {row}");
        }
        let longer = RowChains {
            dist: vec![0, 255],
            parent: vec![UNREACHED, 0],
        };
        let Err(refused) = longer.park() else {
            panic!("a length of 255 is refused");
        };
        assert!(refused.contains("dist 255"), "{refused}");
    }

    /// The signature is the exact query through its last carried slot: text behind the first deep `#NA` cannot split it, while a carried label can.
    #[test]
    fn successor_query_signatures_stop_at_the_carried_slot_cutoff() {
        let mut labels = LabelPool::default();
        let mut query = |prefix: [&str; 5], fixed| {
            SuccessorQuery::from_prefix(prefix.map(|text| labels.intern(text)), fixed)
        };
        let shallow_a = query(["next", "outcome", "right1", NA_LABEL, "behind-a"], 3);
        let shallow_b = query(["next", "outcome", "right1", NA_LABEL, "behind-b"], 3);
        let carried = query(["next", "outcome", "right1", "right2", NA_LABEL], 4);
        let mut signatures: HashSet<SuccessorQuery> = HashSet::default();
        assert!(signatures.insert(shallow_a));
        assert!(!signatures.insert(shallow_b));
        assert!(signatures.insert(carried));
    }

    /// Two start rows at the same distance and a row they reach all ask the same successor query, while three queries cut at three, four, and five labels have nested nonempty runs. The production search keeps every parent and distance the reference search finds, including the first parent in queue order of every row in a nested run.
    #[test]
    fn row_chains_preserve_fifo_parents_across_the_successor_shapes() {
        let (product, fold_rows) = chain_fixture(&[
            ["S3", EDGE_LABEL, "A", "A", NA_LABEL, NA_LABEL, "O"],
            ["S3", "uni200C", "A", "A", NA_LABEL, NA_LABEL, "O"],
            ["S4", EDGE_LABEL, "A", "A", "C", NA_LABEL, "O"],
            ["S5", EDGE_LABEL, "A", "A", "C", "D", "O"],
            ["A", "O", "A", NA_LABEL, NA_LABEL, NA_LABEL, "X0"],
            ["A", "O", "A", "A", NA_LABEL, NA_LABEL, "O"],
            ["A", "O", "A", "C", NA_LABEL, NA_LABEL, "X1"],
            ["A", "O", "A", "C", "D", NA_LABEL, "X2"],
            [
                "U",
                "never",
                "edge",
                NA_LABEL,
                NA_LABEL,
                NA_LABEL,
                "unreached",
            ],
        ]);
        let rows = LabelRows::new(&product, &fold_rows);
        let reference = RowChains::over_reference(&rows);
        let production = RowChains::over(&rows);
        assert_same_chains(&reference, &production);
        let find = |input: &str, left: &str| {
            (0..rows.len())
                .find(|&row| {
                    rows.input_glyph(row).as_ref() == input && rows.left(row).as_ref() == left
                })
                .expect("the fixture row exists")
        };
        let shallow = find("S3", EDGE_LABEL);
        let tied = find("S3", "uni200C");
        let middle = find("S4", EDGE_LABEL);
        let deep = find("S5", EDGE_LABEL);
        let repeated_later = (0..rows.len())
            .find(|&row| {
                rows.input_glyph(row).as_ref() == "A"
                    && rows.left(row).as_ref() == "O"
                    && rows.outcome(row).as_ref() == "O"
            })
            .expect("the later repeated signature exists");
        let unreachable = find("U", "never");
        assert_eq!(production.dist[shallow], 0);
        assert_eq!(production.dist[tied], 0);
        assert_eq!(production.dist[repeated_later], 1);
        assert_eq!(production.parent[repeated_later], shallow as u32);
        assert_eq!(production.dist[unreachable], UNREACHED);
        let (shallow_query, shallow_cutoff) = query_at(&rows, shallow);
        let (tied_query, tied_cutoff) = query_at(&rows, tied);
        let (later_query, later_cutoff) = query_at(&rows, repeated_later);
        assert_eq!(shallow_query, tied_query);
        assert_eq!(shallow_query, later_query);
        assert_eq!([shallow_cutoff, tied_cutoff, later_cutoff], [3, 3, 3]);
        assert_eq!(query_at(&rows, middle).1, 4);
        assert_eq!(query_at(&rows, deep).1, 5);

        let shallow_ranges = ranges_at(&rows, shallow);
        let middle_ranges = ranges_at(&rows, middle);
        let deep_ranges = ranges_at(&rows, deep);
        assert_eq!(shallow_ranges.len(), 1);
        assert_eq!(middle_ranges.len(), 2);
        assert_eq!(deep_ranges.len(), 3);
        let outer = shallow_ranges[0];
        let nested: Vec<(usize, usize)> = middle_ranges
            .iter()
            .chain(&deep_ranges)
            .copied()
            .filter(|range| *range != outer)
            .collect();
        assert!(!nested.is_empty());
        assert!(
            nested
                .iter()
                .all(|&(start, end)| outer.0 <= start && end <= outer.1),
            "the distinct deeper signatures do not search nested ranges"
        );
    }

    /// The production search matches the reference search with deep classes on and off and with each simulated-prospect and follower-prefer-slot setting.
    #[test]
    fn row_chains_match_the_reference_in_every_mode_set() {
        let index = fixtures::mini();
        for modes in [
            DEFAULT_MODES,
            EnumerationModes {
                simulated_prospect: true,
                follower_prefer_slots: true,
                deep_classes: false,
            },
            EnumerationModes {
                simulated_prospect: true,
                follower_prefer_slots: false,
                deep_classes: true,
            },
            EnumerationModes {
                simulated_prospect: false,
                follower_prefer_slots: true,
                deep_classes: true,
            },
            EnumerationModes {
                simulated_prospect: false,
                follower_prefer_slots: false,
                deep_classes: true,
            },
        ] {
            let mut product =
                enumerate_transitions(&index, &[], modes).expect("the fixpoint closes");
            let fold_rows = expand(&mut product);
            let rows = LabelRows::new(&product, &fold_rows);
            let reference = RowChains::over_reference(&rows);
            let production = RowChains::over(&rows);
            assert_same_chains(&reference, &production);
        }
    }

    /// Every row of the fixture's product lies on a short row chain from a start row, and each link is a successor: the next row's input is this row's right1, its left is this row's outcome, and its right slots are this row's right2, right3, and right4 wherever both carry them.
    #[test]
    fn every_row_of_the_fixture_is_reached_by_a_short_chain_the_rows_fix() {
        let index = fixtures::mini();
        let mut product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let chains = checked_chains(&rows);
        assert!(!rows.is_empty());
        let longest = chains.dist().iter().copied().max().expect("rows");
        assert!(longest != UNREACHED, "a row no start row reaches");
        assert!(longest <= 8, "a chain {longest} rows long on the fixture");
        for row in 0..rows.len() {
            let chain = chains.chain(row).expect("reached");
            assert!(boundaryish(rows.left(chain[0])));
            for pair in chain.windows(2) {
                let (from, to) = (rows.key(pair[0]), rows.key(pair[1]));
                assert_eq!(rows.outcome(pair[0]).as_ref(), to[1]);
                assert_eq!(from[2], to[0]);
                assert_eq!(from[3], to[2]);
                for (fixed, next) in [(from[4], to[3]), (from[5], to[4])] {
                    if fixed == NA_LABEL || next == NA_LABEL {
                        break;
                    }
                    assert_eq!(fixed, next);
                }
            }
        }
    }

    /// Every rule of the fixture's fold has a certificate. Each certificate extends the fixed tokens of one of the rule's replayed rows, and the window at that row's position (the row's own input and left, with right slots read off the certificate) first-matches the rule.
    #[test]
    fn every_rule_of_the_fixture_carries_a_certificate_it_first_matches() {
        let index = fixtures::mini();
        let mut product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let folded = fold_product(&index, product.clone()).expect("and folds");
        let decision = &folded.decision;
        assert_eq!(decision.certificates.len(), decision.rules.len());
        assert!(!decision.rules.is_empty());
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let chains = checked_chains(&rows);
        let first_rows = first_match_rows(
            &rows,
            &decision.rules,
            Some(&folded.replay_lefts),
            ROW_CAP,
            Some(chains.dist()),
        )
        .expect("the replay the build ran");
        let by_input = rules_by_input(&decision.rules);
        for (rule_index, certificate) in decision.certificates.iter().enumerate() {
            assert!(certificate.len() <= 16, "{certificate:?}");
            let tokens: Vec<RightToken> = certificate
                .iter()
                .map(|label| {
                    slot_token(&index, label)
                        .expect("a certificate spells known labels")
                        .expect("and never the edge or #NA")
                })
                .collect();
            let (row, position) = first_rows[rule_index]
                .iter()
                .find_map(|&row| {
                    let (fixed, position) = fixed_tokens(&index, &chains, &rows, row)
                        .expect("fixed")
                        .expect("reached");
                    tokens.starts_with(&fixed).then_some((row, position))
                })
                .expect("the certificate extends one of the rule's replayed rows");
            let key = window_at(
                &index,
                &tokens,
                position,
                rows.input_glyph(row),
                rows.left(row),
            );
            let spelled: [&str; 6] = [&key[0], &key[1], &key[2], &key[3], &key[4], &key[5]];
            assert_eq!(
                first_match(&by_input, spelled),
                Some(rule_index),
                "{certificate:?}"
            );
        }
    }

    /// A letter with one record list, for a small spec: each stance is its name, the heights it enters at, the heights it exits at, and the pairs it never has.
    pub(crate) fn small_letter(
        name: &str,
        stances: &[(&str, &[&str], &[&str], &str)],
        prefer: &str,
    ) -> String {
        let rows = |heights: &[&str]| {
            let rows: Vec<String> = heights
                .iter()
                .map(|height| fixtures::row(height, &[("unjoined", "\"safe\"")]))
                .collect();
            let entries: Vec<(&str, &str)> = heights
                .iter()
                .copied()
                .zip(rows.iter().map(String::as_str))
                .collect();
            fixtures::map(&entries)
        };
        let stances: Vec<(&str, String)> = stances
            .iter()
            .map(|(stance, entries, exits, never)| {
                let surface = fixtures::surface(&[
                    ("entries", &rows(entries)),
                    ("exits", &rows(exits)),
                    ("pairings", &format!(r#"{{"never":[{never}],"only":null}}"#)),
                ]);
                (*stance, fixtures::stance(stance, &[("surface", &surface)]))
            })
            .collect();
        let stances: Vec<(&str, &str)> = stances
            .iter()
            .map(|(stance, text)| (*stance, text.as_str()))
            .collect();
        fixtures::rune(
            name,
            &[
                ("stances", &fixtures::map(&stances)),
                ("policy", &fixtures::policy(&[("prefer", prefer)])),
            ],
        )
    }

    /// A right condition that names one letter a slot.
    pub(crate) fn letters_after(letters: &[&str]) -> String {
        let family = fixtures::names(&letters[..1]);
        match &letters[1..] {
            [] => fixtures::condition(&[("family", &family)]),
            rest => fixtures::condition(&[("family", &family), ("then", &letters_after(rest))]),
        }
    }

    /// Settles every certificate as the witness stage does, and checks that each rule fires in its own.
    fn assert_witnessed(
        index: &SpecIndex,
        features: &[crate::model::Sym],
        decision: &crate::fold::DecisionTable,
    ) {
        let configs = [(&*decision.config, features)];
        let report = crate::witness::check(
            index,
            &configs,
            &Spellings::new(index, configs),
            0,
            crate::engine::EngineModes::default(),
            &decision.rules,
            &decision.certificates,
        );
        assert_eq!(report.failures, Vec::<String>::new());
        assert_eq!(report.witnessed, decision.rules.len());
    }

    /// ·Pea exits at the baseline unless ·Tea, ·Pea, ·Tea, ·Tea follow, so a ·Tea after a ·Pea that exits at the x-height stands in a text of five letters, though its own window carries only the ·Pea after it. The letters past that ·Pea are in the certificate because the row before carries them. The chain of another rule, for a ·Pea two letters on, names one letter for a fourth slot and another for that place, and the row with the fourth slot settles alike with either ([`settles_alike`]), so that rule has a certificate too.
    #[test]
    fn a_certificate_holds_the_letters_an_earlier_row_reads_past_the_rule_s_window() {
        let except = fixtures::condition(&[(
            "except_",
            &fixtures::seq(&[&letters_after(&["qsTea", "qsPea", "qsTea", "qsTea"])]),
        )]);
        let prefer = fixtures::seq(&[&fixtures::record(&[
            ("kind", "\"prefer\""),
            ("when", &fixtures::when(&[("right", &except)])),
            ("cell", r#"{"exit":"baseline"}"#),
            ("over", r#"{"exit":"x-height"}"#),
        ])]);
        let pea = small_letter(
            "qsPea",
            &[
                ("high", &[], &["x-height"], ""),
                ("low", &[], &["baseline"], ""),
            ],
            &prefer,
        );
        let tea = small_letter(
            "qsTea",
            &[("base", &["baseline", "x-height"], &[], "")],
            "[]",
        );
        let index = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsPea", &pea), ("qsTea", &tea)]),
            &fixtures::four_family_registry(),
        ));
        let product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let decision = fold_product(&index, product).expect("and folds").decision;
        let rule = decision
            .rules
            .iter()
            .position(|rule| {
                &*rule.input_glyph == "qsTea"
                    && rule.look2.is_none()
                    && rule
                        .look1
                        .as_ref()
                        .is_some_and(|look| look.iter().any(|label| &**label == "qsPea"))
                    && &*rule.outcome == "qsTea.base.en-y5"
            })
            .expect("a rule for the ·Tea after the ·Pea that exits at the x-height");
        assert_eq!(
            decision.certificates[rule],
            ["qsPea", "qsTea", "qsPea", "qsTea", "qsTea"]
        );
        assert_witnessed(&index, &[], &decision);
    }

    /// ·Pea exits at the x-height before ·Tea, ·Tea, ·Pea, ·Pea. The shortest chain to each window tried for the rule of a ·Tea two letters on names one letter for the ·Pea's fourth slot and another for the ·Tea's second, so the certificate comes from a longer chain ([`other_text`]).
    #[test]
    fn a_rule_whose_shortest_chains_contradict_themselves_is_certified_by_a_longer_one() {
        let prefer = fixtures::seq(&[&fixtures::record(&[
            ("kind", "\"prefer\""),
            (
                "when",
                &fixtures::when(&[(
                    "right",
                    &letters_after(&["qsTea", "qsTea", "qsPea", "qsPea"]),
                )]),
            ),
            ("cell", r#"{"exit":"x-height"}"#),
            ("over", r#"{"exit":"baseline"}"#),
            ("mode", "\"absolute\""),
        ])]);
        let pea = small_letter(
            "qsPea",
            &[(
                "base",
                &["x-height"],
                &["baseline", "x-height"],
                r#"{"entry":"baseline","exit":"baseline"},{"entry":"x-height","exit":"x-height"}"#,
            )],
            &prefer,
        );
        let tea = small_letter(
            "qsTea",
            &[("base", &["baseline", "x-height"], &["x-height"], "")],
            "[]",
        );
        let index = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsPea", &pea), ("qsTea", &tea)]),
            &fixtures::four_family_registry(),
        ));
        let product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let decision = fold_product(&index, product).expect("and folds").decision;
        assert_witnessed(&index, &[], &decision);
    }

    /// Under ss04 ·Pea enters at the baseline before a letter, and ·It does not exit before ·It, any letter, ·Pea and then anything but ·It or ·Pea. The shortest chain to a ·May that enters at the x-height before a ·Pea has one letter after the ·Pea where the first ·It reads and another where the ·May does, so the rule needs [`other_text`].
    #[test]
    fn a_chain_is_found_past_the_letters_the_shortest_one_disagrees_on() {
        let family = |letters: &[&str]| fixtures::names(letters);
        let except = fixtures::condition(&[("family", &family(&["qsIt", "qsPea"]))]);
        let past = fixtures::condition(&[("except_", &fixtures::seq(&[&except]))]);
        let third = fixtures::condition(&[("family", &family(&["qsPea"])), ("then", &past)]);
        let second = fixtures::condition(&[
            ("family", &family(&["qsIt", "qsMay", "qsPea"])),
            ("then", &third),
        ]);
        let first = fixtures::condition(&[("family", &family(&["qsIt"])), ("then", &second)]);
        let prefer = fixtures::seq(&[&fixtures::record(&[
            ("kind", "\"prefer\""),
            ("when", &fixtures::when(&[("right", &first)])),
            ("cell", r#"{"exit":"none"}"#),
            ("mode", "\"absolute\""),
        ])]);
        let it = small_letter("qsIt", &[("t", &["x-height"], &["x-height"], "")], &prefer);
        let may = small_letter("qsMay", &[("t", &["x-height"], &["baseline"], "")], "[]");
        let letters = fixtures::condition(&[("family", &family(&["qsIt", "qsMay", "qsPea"]))]);
        let unlock = format!(
            r#""unlocks":[{{"feature":"ss04","entry":"baseline","exit":null,"pairing":null,"when":{},"why":null,"provenance":["runes.yaml","unlocks"]}}]"#,
            fixtures::when(&[("right", &letters)])
        );
        let pea = small_letter("qsPea", &[("s", &[], &["x-height"], "")], "[]");
        assert!(pea.contains(r#""unlocks":[]"#), "{pea}");
        let pea = pea.replace(r#""unlocks":[]"#, &unlock);
        let index = fixtures::index_of(&fixtures::dump(
            &fixtures::map(&[("qsIt", &it), ("qsMay", &may), ("qsPea", &pea)]),
            &fixtures::four_family_registry(),
        ));
        let ss04 = index.sym_of("ss04").expect("the unlock names the set");
        let product =
            enumerate_transitions(&index, &[ss04], DEFAULT_MODES).expect("the fixpoint closes");
        let decision = fold_product(&index, product).expect("and folds").decision;
        assert_witnessed(&index, &[ss04], &decision);
    }

    /// Options that say every ·Tea before a ·Pea forms a ligature, over a table that has rows for the two standing apart, leave the rules of those rows with no text, and the error starts with a record and gives a window in reading order.
    #[test]
    fn a_rule_whose_windows_no_text_holds_names_its_record_and_a_window() {
        let index = fixtures::mini();
        let mut product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let folded = fold_product(&index, product.clone()).expect("and folds");
        let mut rules = folded.decision.rules.clone();
        for rule in &mut rules {
            rule.provenance = vec!["qsTea.yaml:policy.refuse[0]".to_owned()];
        }
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let chains = checked_chains(&rows);
        let first_rows = first_match_rows(&rows, &rules, None, ROW_CAP, Some(chains.dist()))
            .expect("the replay the build ran");
        let mut options = WindowOptions::new(&index).expect("the fixture has valid options");
        for (lead, _) in index.runes() {
            for (trail, _) in index.runes() {
                options.formation_pairs.insert((*lead, *trail));
            }
        }
        let error = certify(
            &index,
            &mut options,
            &chains,
            &rows,
            &rules,
            &first_rows,
            &mut no_guards,
        )
        .expect_err("no two letters stand together under these options");
        assert!(
            error.starts_with("qsTea.yaml:policy.refuse[0]: the rule qs"),
            "{error}"
        );
        assert!(
            error.contains(", and no text holds any of them, for example qs"),
            "{error}"
        );
        assert!(error.contains(" after "), "{error}");
    }

    #[test]
    fn a_window_reads_in_the_order_of_a_text_and_stops_at_its_reach() {
        assert_eq!(
            window_text(&["qsTea", "qsPea.half", "qsMay", "#EDGE", "#NA", "#NA"]),
            "qsTea after qsPea.half, before qsMay the end of the text"
        );
        assert_eq!(
            window_text(&[
                "qsTea.noentry",
                "uni200C",
                "qsMay",
                "qsIt",
                "qsPea",
                "qsPea"
            ]),
            "qsTea.noentry after uni200C, before qsMay qsIt qsPea qsPea"
        );
        let rule = Rule {
            input_glyph: "qsTea".into(),
            backtrack: None,
            look1: None,
            look2: None,
            look3: None,
            look4: None,
            outcome: "qsTea.full".into(),
            provenance: Vec::new(),
            joint: false,
        };
        assert_eq!(
            untypable_guard_error(
                3,
                &rule,
                2,
                &["qsTea", "#EDGE", "space", "#NA", "#NA", "#NA"],
                "ss03"
            ),
            "a rule with no record: the rule qsTea -> qsTea.full is in the table for 2 window(s) of other configurations, and no text holds any of them there, for example qsTea after the start of the text, before space under ss03 (guard rule 3)"
        );
    }

    /// A rule that no row first-matches fails in the fold's replay with the unreachable-rule message, before certification.
    #[test]
    fn a_rule_no_row_first_matches_is_refused_before_certification() {
        let index = fixtures::mini();
        let mut product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let folded = fold_product(&index, product.clone()).expect("and folds");
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let mut rules = folded.decision.rules.clone();
        rules.push(Rule {
            input_glyph: rules[0].input_glyph.clone(),
            backtrack: Some(vec!["qsNever.loop".into()]),
            look1: None,
            look2: None,
            look3: None,
            look4: None,
            outcome: rules[0].input_glyph.clone(),
            provenance: Vec::new(),
            joint: false,
        });
        let error = first_match_rows(&rows, &rules, None, ROW_CAP, None)
            .expect_err("the dead rule is refused");
        assert!(error.contains("no replayed row first-matches"), "{error}");
    }

    /// A row no row chain reaches (here a real row re-keyed to a left or right slot label that no earlier window carries) fails certification, and the error names the rule, the row, and the left or right slot no producer supports. A product with a label the spec does not model gets the empty list instead.
    #[test]
    fn a_row_no_chain_reaches_names_its_unproduced_slot_and_an_unspellable_one_fails_nothing() {
        let index = fixtures::mini();
        let product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let mut rules = fold_product(&index, product.clone())
            .expect("and folds")
            .decision
            .rules;
        let mut letters: Vec<Label> = Vec::new();
        let mut lefts: Vec<Label> = Vec::new();
        for row in &product.transitions {
            if !boundaryish(product.labels.text(row.right1)) && !letters.contains(&row.right1) {
                letters.push(row.right1);
            }
            if !boundaryish(product.labels.text(row.left)) && !lefts.contains(&row.left) {
                lefts.push(row.left);
            }
        }
        let carried = |row: &TransitionRow, slot: usize, label: &Label| {
            product.transitions.iter().any(|other| {
                other.input_glyph == row.input_glyph
                    && match slot {
                        0 => other.left == *label,
                        1 => other.left == row.left && other.right1 == *label,
                        _ => {
                            other.left == row.left
                                && other.right1 == row.right1
                                && other.right2 == *label
                        }
                    }
            })
        };
        let (real, slot, label) = product
            .transitions
            .iter()
            .filter(|row| {
                !boundaryish(product.labels.text(row.left))
                    && !boundaryish(product.labels.text(row.right1))
            })
            .find_map(|row| {
                [0usize, 1, 2].into_iter().find_map(|slot| {
                    let pool = if slot == 0 { &lefts } else { &letters };
                    pool.iter()
                        .find(|label| !carried(row, slot, label))
                        .map(|label| (row, slot, *label))
                })
            })
            .expect("a letter-left row and a slot label no window before it carries");
        let mut phantom = *real;
        match slot {
            0 => phantom.left = label,
            1 => phantom.right1 = label,
            _ => phantom.right2 = label,
        }
        let mut phantom_product = product.clone();
        let settled = phantom_product.settled(&phantom).clone();
        phantom.settled = SettledId::at(phantom_product.settled_records.len());
        phantom_product.settled_records.push(settled);
        let outcome = phantom_product.labels.intern("qsPhantom.unsupported");
        phantom_product.outcomes.push(outcome);
        phantom_product.transitions.push(phantom);
        phantom_product.transitions.sort_by(|left, right| {
            left.key(&phantom_product.labels)
                .cmp(&right.key(&phantom_product.labels))
        });
        rules.insert(
            0,
            Rule {
                input_glyph: Rc::clone(phantom_product.labels.text(phantom.input_glyph)),
                backtrack: Some(vec![Rc::clone(phantom_product.labels.text(phantom.left))]),
                look1: Some(vec![Rc::clone(phantom_product.labels.text(phantom.right1))]),
                look2: Some(vec![Rc::clone(phantom_product.labels.text(phantom.right2))]),
                look3: None,
                look4: None,
                outcome: Rc::from("qsPhantom.unsupported"),
                provenance: Vec::new(),
                joint: false,
            },
        );
        let fold_rows = expand(&mut phantom_product);
        let rows = LabelRows::new(&phantom_product, &fold_rows);
        let chains = checked_chains(&rows);
        let phantom_row = (0..rows.len())
            .find(|&row| rows.outcome(row).as_ref() == "qsPhantom.unsupported")
            .expect("the phantom remains in the expansion");
        assert_eq!(chains.dist[phantom_row], UNREACHED);
        let first_rows = first_match_rows(&rows, &rules, None, ROW_CAP, Some(chains.dist()))
            .expect("the phantom's rule wins it");
        let mut options = WindowOptions::new(&index).expect("the fixture's options build");
        let error = certify(
            &index,
            &mut options,
            &chains,
            &rows,
            &rules,
            &first_rows,
            &mut no_guards,
        )
        .expect_err("no row chain reaches the phantom row");
        assert!(error.starts_with("rule 0 ("), "{error}");
        assert!(
            error.contains(&format!(
                "({}, {}, {}, {}",
                phantom_product.labels.text(phantom.input_glyph),
                phantom_product.labels.text(phantom.left),
                phantom_product.labels.text(phantom.right1),
                phantom_product.labels.text(phantom.right2)
            )),
            "{error}"
        );
        assert!(error.contains("never produced"), "{error}");
        let label = product.labels.text(label);
        let finding = if slot == 0 {
            format!(
                "has a left no row produces before its input: rows settle to {label}, but none of them before"
            )
        } else {
            "has an unsupported right slot: rows settle to".to_owned()
        };
        assert!(error.contains(&finding), "{error}");
        if slot != 0 {
            assert!(
                error.contains(&format!("carries {label} at its")),
                "{error}"
            );
        }

        let mut bench_row = *product
            .transitions
            .iter()
            .find(|row| {
                boundaryish(product.labels.text(row.left))
                    && !boundaryish(product.labels.text(row.right1))
            })
            .expect("a start row with a letter at right1");
        let mut bench = product.clone();
        bench_row.right2 = bench.labels.intern("qsNever");
        let settled = bench.settled(&bench_row).clone();
        bench_row.settled = SettledId::at(bench.settled_records.len());
        bench.settled_records.push(settled);
        let outcome = bench.labels.intern("qsPhantom.unsupported");
        bench.outcomes.push(outcome);
        bench.transitions.push(bench_row);
        bench
            .transitions
            .sort_by(|left, right| left.key(&bench.labels).cmp(&right.key(&bench.labels)));
        let fold_rows = expand(&mut bench);
        let rows = LabelRows::new(&bench, &fold_rows);
        let chains = checked_chains(&rows);
        rules[0] = Rule {
            input_glyph: Rc::clone(bench.labels.text(bench_row.input_glyph)),
            backtrack: None,
            look1: Some(vec![Rc::clone(bench.labels.text(bench_row.right1))]),
            look2: Some(vec![Rc::from("qsNever")]),
            look3: None,
            look4: None,
            outcome: Rc::from("qsPhantom.unsupported"),
            provenance: Vec::new(),
            joint: false,
        };
        let first_rows = first_match_rows(&rows, &rules, None, ROW_CAP, Some(chains.dist()))
            .expect("the rule wins its row");
        let answer = certify(
            &index,
            &mut options,
            &chains,
            &rows,
            &rules,
            &first_rows,
            &mut no_guards,
        )
        .expect("a hand-built product certifies nothing rather than failing");
        assert!(answer.is_empty());
    }

    /// A row whose only producer is itself (here a phantom row that settles to its own left and carries its own input in every right slot) has producers for its left and every right slot, yet no row chain reaches it, so the error says that and claims no unsupported slot.
    #[test]
    fn a_row_whose_producers_lie_on_no_chain_claims_no_unsupported_slot() {
        let index = fixtures::mini();
        let product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let mut rules = fold_product(&index, product.clone())
            .expect("and folds")
            .decision
            .rules;
        let mut looped = *product
            .transitions
            .iter()
            .find(|row| {
                !boundaryish(product.labels.text(row.left))
                    && !boundaryish(product.labels.text(row.right1))
            })
            .expect("a letter-left row");
        let mut looped_product = product.clone();
        let left = looped_product.labels.intern("qsPhantom.looped");
        looped.left = left;
        looped.right1 = looped.input_glyph;
        looped.right2 = looped.input_glyph;
        looped.right3 = looped.input_glyph;
        looped.right4 = looped.input_glyph;
        let settled = looped_product.settled(&looped).clone();
        looped.settled = SettledId::at(looped_product.settled_records.len());
        looped_product.settled_records.push(settled);
        looped_product.outcomes.push(left);
        looped_product.transitions.push(looped);
        looped_product.transitions.sort_by(|a, b| {
            a.key(&looped_product.labels)
                .cmp(&b.key(&looped_product.labels))
        });
        rules.insert(
            0,
            Rule {
                input_glyph: Rc::clone(looped_product.labels.text(looped.input_glyph)),
                backtrack: Some(vec![Rc::from("qsPhantom.looped")]),
                look1: None,
                look2: None,
                look3: None,
                look4: None,
                outcome: Rc::from("qsPhantom.looped"),
                provenance: Vec::new(),
                joint: false,
            },
        );
        let fold_rows = expand(&mut looped_product);
        let rows = LabelRows::new(&looped_product, &fold_rows);
        let chains = checked_chains(&rows);
        let first_rows = first_match_rows(&rows, &rules, None, ROW_CAP, Some(chains.dist()))
            .expect("the looped row's rule wins it");
        let mut options = WindowOptions::new(&index).expect("the fixture's options build");
        let error = certify(
            &index,
            &mut options,
            &chains,
            &rows,
            &rules,
            &first_rows,
            &mut no_guards,
        )
        .expect_err("no row chain reaches the looped row");
        assert!(error.starts_with("rule 0 ("), "{error}");
        assert!(
            error.contains("has producers for its left before its input and for every right slot it carries, but none of those producers lies on a row chain from a start row itself"),
            "{error}"
        );
        assert!(!error.contains("unsupported"), "{error}");
    }

    /// On the mini fixture, every stream tail completion returns for a row's fixed tokens reads back as complete under the same constraint check.
    #[test]
    fn a_completed_stream_raises_no_open_constraint() {
        let index = fixtures::mini();
        let mut options = WindowOptions::new(&index).expect("the fixture's options build");
        let mut product =
            enumerate_transitions(&index, &[], DEFAULT_MODES).expect("the fixpoint closes");
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let chains = checked_chains(&rows);
        let mut completed_any = false;
        for row in 0..rows.len() {
            let (tokens, _position) = fixed_tokens(&index, &chains, &rows, row)
                .expect("fixed")
                .expect("reached");
            let mut completed = Vec::new();
            completions(
                &index,
                &mut options,
                &LetterCombinations::new(&index),
                tokens,
                COMPLETION_DEPTH,
                &mut completed,
            )
            .expect("the completion runs");
            for stream in completed {
                completed_any = true;
                assert!(matches!(
                    open_constraint(&index, &mut options, &stream).expect("re-read"),
                    Verdict::Complete
                ));
            }
        }
        assert!(completed_any);
    }

    /// Over the table `every-set`, the letters of each text [`other_text`] offers agree on the sets, and it offers one for every row a text reaches.
    #[test]
    fn a_longer_text_holds_letters_that_agree_on_the_sets() {
        use crate::every_set::{fixture, sets_of};
        let every = fixture::index_of(&fixture::busy_letters())
            .every_set()
            .expect("the spec derives");
        let product = enumerate_transitions(&every, &sets_of(&every), DEFAULT_MODES)
            .expect("the fixpoint closes");
        let held = crate::fold::Prepared::new(product, None)
            .and_then(|prepared| prepared.held(&every))
            .expect("the product folds");
        let rows = held.rows();
        let combinations = LetterCombinations::new(&every);
        let mut offered = 0;
        for row in (0..rows.len()).step_by(29) {
            assert!(held.chains().chain(row).is_some(), "row {row}");
            let mut texts = 0;
            other_text(&every, &combinations, &rows, row, |tokens, position| {
                assert_ne!(combinations.of_all(tokens.iter().copied()), 0, "row {row}");
                assert_eq!(
                    tokens[position],
                    input_token(&every, rows.input_glyph(row))?
                );
                texts += 1;
                Ok(texts == 4)
            })
            .expect("every label is a letter of the spec");
            assert!(texts > 0, "row {row}: {:?}", rows.key(row));
            offered += texts;
        }
        assert!(offered > rows.len() / 29, "some row has a longer text");
    }

    /// The one search over the table `every-set` gives each row, under each combination of the sets, a chain as short as the reference search finds among the rows that stand under it alone, and none where that search reaches no row. Every row of a chain stands under the combination and succeeds the one before it, and [`Chains::chain`] gives the shortest over the combinations.
    #[test]
    fn one_search_finds_the_chains_under_each_combination() {
        use crate::every_set::{fixture, sets_of};
        let index = fixture::index_of(&fixture::busy_letters());
        let every = index.every_set().expect("the spec derives");
        let mut product = enumerate_transitions(&every, &sets_of(&every), DEFAULT_MODES)
            .expect("the fixpoint closes");
        let fold_rows = expand(&mut product);
        let rows = LabelRows::new(&product, &fold_rows);
        let combinations = LetterCombinations::new(&every);
        let stands = combinations.of_labels(&every, &product.labels);
        let own = |ids: &[Label; 6]| {
            let raw = [ids[0], ids[2], ids[3], ids[4], ids[5]];
            let bits = raw.map(|label| stands[label.0 as usize]);
            bits.iter()
                .fold(combinations.every(), |all, bits| all & bits)
        };
        let chains = ParkedChains::over_each(&rows, own).expect("every length fits its byte");
        assert!(
            !chains.later.is_empty(),
            "some combination reaches a row late"
        );
        let layers: Vec<&ParkedChains> = std::iter::once(&chains).chain(&chains.later).collect();
        let mut shortest = vec![UNREACHED; rows.len()];
        let (mut found, mut missed) = (0, 0);
        for combination in 0..combinations.every().count_ones() {
            let held = |row: usize| own(&rows.ids(row)) >> combination & 1 == 1;
            let alone = RowChains::over_reference_among(&rows, held);
            for (row, shortest) in shortest.iter_mut().enumerate() {
                let reached = layers
                    .iter()
                    .filter(|layer| layer.under[layer.stretch(row)] >> combination & 1 == 1)
                    .count();
                let length = alone.dist[row];
                assert_eq!(reached, usize::from(length != UNREACHED), "row {row}");
                *shortest = length.min(*shortest);
                if length == UNREACHED {
                    missed += 1;
                    continue;
                }
                found += 1;
                let chain = chains.chain_under(row, combination);
                assert_eq!(chain.len(), length as usize + 1, "row {row}");
                assert!(chain.iter().all(|&at| held(at)), "row {row}");
                assert!(boundaryish(rows.left(chain[0])));
                for pair in chain.windows(2) {
                    let (before, after) = (rows.key(pair[0]), rows.key(pair[1]));
                    assert_eq!((after[0], after[2]), (before[2], before[3]));
                    assert_eq!(after[1], &**rows.outcome(pair[0]));
                }
            }
        }
        assert!(found > 0 && missed > 0);
        for (row, length) in shortest.into_iter().enumerate() {
            assert_eq!(chains.length(row), length, "row {row}");
            let chain = chains.chain(row).map(|chain| chain.len() as u32 - 1);
            assert_eq!(chain.unwrap_or(UNREACHED), length, "row {row}");
        }
    }

    /// The letters added to a stream so that no ligature takes its last ones agree on the sets with the ones it holds.
    #[test]
    fn the_letters_a_completion_adds_agree_with_the_stream() {
        use crate::every_set::fixture;
        let every = fixture::index_of(&fixture::busy_letters())
            .every_set()
            .expect("the spec derives");
        let combinations = LetterCombinations::new(&every);
        let mut options = WindowOptions::new(&every).expect("the ligatures are supported");
        let letters: Vec<RightToken> = (every.runes().iter())
            .filter_map(|(name, _)| every.letter(*name))
            .collect();
        let mut added = 0;
        for first in &letters {
            for second in &letters {
                let stream = vec![*first, *second];
                if combinations.of_all(stream.iter().copied()) == 0 {
                    continue;
                }
                let mut completed = Vec::new();
                let depth = COMPLETION_DEPTH;
                completions(
                    &every,
                    &mut options,
                    &combinations,
                    stream,
                    depth,
                    &mut completed,
                )
                .expect("the guard answers");
                for text in completed {
                    assert_ne!(combinations.of_all(text.iter().copied()), 0, "{text:?}");
                    added += usize::from(text.len() > 2);
                }
            }
        }
        assert!(added > 0, "some stream needs letters added");
    }
}
