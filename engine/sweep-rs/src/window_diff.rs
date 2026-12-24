//! The accept's window diff: every settlement window a build settles differently from the accepted snapshot, and witness texts for each cell change those windows make. The accept's sweep runs it ([`crate::accept_sweep`]), one configuration after another in its own process ([`diff_config`]).
//!
//! **Why it finds every change.** A configuration's windows rows (`engine/pipeline/table.py`) key each reachable settlement window, (input, left, right1 … right4), to the cell it settles to, where the left is the cell settled before the input and the right slots are raw tokens. In a text the two builds settle differently, the first position that differs follows a prefix both settle alike, so it has the same left cell in both, and its right slots are the text's own, so it is one window that both tables hold with two outcomes. Every visible settlement change therefore has a window in both tables whose outcome differs, and diffing the rows finds each one whatever the length of the text that shows it. A window only one table holds, behind a left cell only one build reaches, follows a first difference, so it is not compared.
//!
//! **What a witness is.** While it streams the build's rows, the diff keeps a graph of states ([`Witnesses`]), a state being a settled cell and the raw token after it: a row with input Y, left L' and right1 X that settles to L joins (L', Y) to (L, X), at the code points Y spells. A text starts at the run edge or after a boundary, so (#EDGE, Y) costs nothing and (boundary, Y) one code point. The cheapest path to (L, X) gives a prefix after which X follows a position settled to L. The path matches each position's next token and not the ones after it, so a witness can miss its window; the accept's sweep shapes every witness in both fonts and keeps only the changes they show, so the diff offers up to [`WITNESS_WINDOWS`] windows of each cell change, the cheapest first. A witness is the path's inputs, then the changed window's input and its right slots up to the first that is `#EDGE`, `#NA` or `*`, all as labels; [`crate::spelling::Spelling::witness`] turns it into a text.
//!
//! **The streams.** Both configuration's windows outputs, the snapshot's `windows` directory's and the build's, are read as [`crate::windows::Output::rows`] reads them, and their deep classes from their head lines, the build's taking the snapshot's place where both define one. The rows are read a group at a time, a group being the rows of one (input, left, right1, right2), each held as its prefix, `input\tleft\tright1\tright2\t`, and its rows' remainders, `right3\tright4\toutcome\n`. Prefixes compare as bytes, which is the key order, since a tab sorts below every byte a label holds.
//!
//! **The diff.** The two streams are walked together by prefix: a group only the build holds is taken into the witness graph, one only the snapshot holds is counted one-sided, and one both hold is counted, taken into the graph, and, where its remainders differ, refined to concrete tokens ([`compare_group`]) and each concrete window both sides cover and settle differently gathered under its cell change, (input, old cell, new cell).
//!
//! **The witness graph.** Consecutive groups of one (input, left, right1) make one edge set, flushed when the next such key starts and at the end: unless right1 is the edge or a boundary, each distinct outcome its rows settle to, in the order the rows first name it, joins the state (left, input) to (outcome, right1). Labels take ids in the order they are first met: at a flush the left, the input, the right1, then each outcome in the order the rows first name it; at a changed group the input, left, right1 and right2, then for each changed window its old and new cells and its right3 and right4. The ids only break ties between witnesses of equal cost. [`Witnesses::solve`] runs Dijkstra from the start states, (edge, input) at no cost and (boundary, input) at one, popping the least (cost, state), a state being `cell << 16 | token`, and each relaxation that strictly lowers a state's cost sets its parent.
//!
//! **The cells**, in (input, old, new) order of their labels' bytes: each changed window's witness is the cheapest prefix to its (left, input) state, then the input and its right slots up to the first that is the edge, `#NA` or `*`, with its cost in code points ([`Tokens::letters`]); the windows are ranked by (cost, witness labels, window labels), the first [`WITNESS_WINDOWS`] distinct witnesses kept, and the cheapest window, or the least window where none has a witness, is the cell's example.
//!
//! **The table for every combination** ([`diff_combined`]). The table [`crate::sweep_targeted::EVERY_SET`] is streamed and compared as a configuration's is. A window of the table names each letter with the sets it is under, and one path through its graph may name a letter with a set on and another with it off, which no text does. So each combination that picks every label of some changed window has a graph search of its own ([`Witnesses::solve_under`]): only over the tokens it picks, a state being a cell, a token and which of the combination's groups of letters the path's inputs are in, and only a path that together with its window has a letter of each group makes a witness. A window that no such path reaches needs a text without a letter of some group, which is a smaller combination's or a settled configuration's, or no text makes it. So a cell change that no combination has a witness for is one no text shows, and the diff leaves it out. Every cell change is looked for under every combination, those of a settled configuration's diff among them, since a combination's own text for one is a find where the settled configuration's is another text ([`crate::combined`]). The table's diff lists only the cell changes no settled configuration's has.
//!
//! A combination's witnesses for a cell change are the cheapest [`WITNESS_WINDOWS`] of the windows it alone changes, and beside them the cheapest [`WITNESS_WINDOWS`] of the rest. A window is one the combination alone changes when, for no configuration beneath it, the same window with each letter named as that configuration names it makes the same cell change ([`Compared::alone`]). That reads the window by itself, at one left cell, so it is a choice of what to shape and not an answer: a smaller set can settle the letters before the window differently, and which of the texts is the combination's own is told by shaping them. So this diff can miss a change that is the combination's own: where a smaller set makes the same cell change in another text, after the same settled left glyph and before the same letters to the right, the window looks like the smaller set's, and the text that is the combination's own is shaped only when it is among the cheapest [`WITNESS_WINDOWS`] of the rest. [`crate::accept_sweep`] says what that leaves to the corpus.
//!
//! **Two tables that name a letter differently.** A letter that gains or loses a set between the snapshot and the build has other names in the two tables (`qsTea@ss03` against `qsTea@ss03_ss04`), and a window that names it is in one table alone. Where some combination has such a letter ([`Combination::named_alike`]), the table is streamed and compared once for each combination: each side's rows that name a letter otherwise than that side names it under the combination are left out, the names left become the letter's rune, the deep classes keep the members the combination picks, and the two streams are then compared as a configuration's are ([`Projection`]). The graph search asks as above for a letter of each group. The names a cell change is written with are the build's, and its witnesses are the cheapest windows alone, up to the same count, with no choice by what the configurations beneath change, since each combination's stream is let go before the next. So such an edit costs one reading of the table for each combination.
//!
//! **What this refuses.** A head line whose `deep_classes` is not a list of `[id, [members]]` string pairs or holds a key twice, a changed group's row that is not seven fields, and what [`crate::windows`] refuses. The writers write none of these.

use std::cmp::Reverse;
use std::collections::{BTreeSet, BinaryHeap};
use std::path::Path;
use std::time::Instant;

use ams_kernel::hash::{HashMap, HashSet};

use crate::combined::Combination;
use crate::sweep_targeted::EVERY_SET;
use crate::windows;

/// How many changed windows of one cell change, cheapest witness first, the diff makes a witness for.
pub const WITNESS_WINDOWS: usize = 4;

/// `table.EDGE_LABEL`, `table.NA_LABEL`, the stand-in for any token neither side names, and `table.DEEP_CLASS_PREFIX`.
const EDGE: &[u8] = b"#EDGE";
const NA: &[u8] = b"#NA";
const ANY: &[u8] = b"*";
const CLASS_PREFIX: &[u8] = b"#C";

/// The boundary labels but the edge.
const BOUNDARIES: [&[u8]; 3] = [b"space", b"uni200C", b"periodcentered"];

/// Label ids are packed four to an edge in 16 bits each.
const ID_BITS: u32 = 16;
const ID_MASK: u64 = (1 << ID_BITS) - 1;

fn is_boundary(label: &[u8]) -> bool {
    BOUNDARIES.contains(&label)
}

/// One cell change the diff found under one configuration: its input, its old and new cells, how many changed windows make it, its example window, and the witnesses of its cheapest windows.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CellFind {
    pub input: String,
    pub old: String,
    pub new: String,
    pub windows: usize,
    pub example: Vec<String>,
    pub witnesses: Vec<Vec<String>>,
}

/// What [`diff_config`] found under one configuration: the groups both sides hold, those whose rows differ, those only the snapshot holds, the changed windows, the cell changes, and the diff's time.
#[derive(Clone, Debug, PartialEq)]
pub struct ConfigDiff {
    pub config: String,
    pub groups: usize,
    pub differing: usize,
    pub one_sided: usize,
    pub windows: usize,
    pub cells: Vec<CellFind>,
    pub seconds: f64,
}

/// Each deep class's members, by its name.
type Classes = HashMap<Vec<u8>, HashSet<Vec<u8>>>;

/// Class membership and code-point counts over both outputs' deep classes.
pub struct Tokens {
    classes: Classes,
    letters: HashMap<Vec<u8>, u64>,
}

impl Tokens {
    pub fn new(classes: Classes) -> Self {
        Self {
            classes,
            letters: HashMap::default(),
        }
    }

    /// Whether a slot value, a token or a class, names the concrete token `token`.
    fn names(&self, value: &[u8], token: &[u8]) -> bool {
        value == token
            || self
                .classes
                .get(value)
                .is_some_and(|members| members.contains(token))
    }

    /// The concrete tokens a slot value names, into `into`: a class's members, a token itself, none for `#NA`. A class neither head defines is refused.
    fn concrete(&self, value: &[u8], into: &mut BTreeSet<Vec<u8>>) -> Result<(), String> {
        if value == NA {
            return Ok(());
        }
        if value.starts_with(CLASS_PREFIX) {
            let members = self.classes.get(value).ok_or_else(|| {
                format!(
                    "the windows rows name the deep class {}, which neither head defines",
                    String::from_utf8_lossy(value)
                )
            })?;
            into.extend(members.iter().cloned());
            return Ok(());
        }
        into.insert(value.to_vec());
        Ok(())
    }

    /// How many code points a label spells at least: none for the edge, `#NA` or `*`, one for a boundary, a ligature's components (its base's underscores and one), the fewest of a class's members, one for a class with none.
    pub fn letters(&mut self, label: &[u8]) -> u64 {
        if let Some(count) = self.letters.get(label) {
            return *count;
        }
        let count = if label == EDGE || label == NA || label == ANY {
            0
        } else if label.starts_with(CLASS_PREFIX) {
            let members: Vec<Vec<u8>> = self
                .classes
                .get(label)
                .map(|members| members.iter().cloned().collect())
                .unwrap_or_default();
            if members.is_empty() {
                1
            } else {
                members
                    .iter()
                    .map(|member| self.letters(member))
                    .min()
                    .unwrap_or(1)
            }
        } else if is_boundary(label) {
            1
        } else {
            let base = label
                .split(|byte| b".@".contains(byte))
                .next()
                .unwrap_or(label);
            base.iter().filter(|byte| **byte == b'_').count() as u64 + 1
        };
        self.letters.insert(label.to_vec(), count);
        count
    }
}

/// One row of a group: its (right3, right4) and its outcome.
type Row<'r> = ((&'r [u8], &'r [u8]), &'r [u8]);

/// One concrete window the two sides settle differently: its right3 and right4, and the old and new outcomes.
type Changed<'r> = (Vec<u8>, Vec<u8>, &'r [u8], &'r [u8]);

/// A group's rows as (right3, right4) and outcome, in row order; a row that is not three fields past its prefix is refused.
fn slots(remainders: &[u8]) -> Result<Vec<Row<'_>>, String> {
    let mut rows = Vec::new();
    for line in remainders.split_inclusive(|byte| *byte == b'\n') {
        let mut end = line.len();
        while end > 0 && line[end - 1] == b'\n' {
            end -= 1;
        }
        let fields: Vec<&[u8]> = line[..end].split(|byte| *byte == b'\t').collect();
        let [right3, right4, outcome] = fields[..] else {
            return Err(format!(
                "a windows row is not seven fields: {:?}",
                String::from_utf8_lossy(line)
            ));
        };
        rows.push(((right3, right4), outcome));
    }
    Ok(rows)
}

/// The outcome a group's rows give the concrete `right3` and `right4`.
fn lookup<'r>(rows: &[Row<'r>], tokens: &Tokens, right3: &[u8], right4: &[u8]) -> Option<&'r [u8]> {
    let mut level: Vec<&Row<'r>> = rows
        .iter()
        .filter(|((third, _), _)| *third != NA && tokens.names(third, right3))
        .collect();
    if level.is_empty() {
        level = rows.iter().filter(|((third, _), _)| *third == NA).collect();
    }
    for ((_, fourth), outcome) in &level {
        if *fourth != NA && tokens.names(fourth, right4) {
            return Some(outcome);
        }
    }
    for ((_, fourth), outcome) in &level {
        if *fourth == NA {
            return Some(outcome);
        }
    }
    None
}

/// Each concrete (right3, right4) both sides' rows of one group cover and settle differently, with the two outcomes, in token order.
pub fn compare_group<'r>(
    old: &[Row<'r>],
    new: &[Row<'r>],
    tokens: &Tokens,
) -> Result<Vec<Changed<'r>>, String> {
    let mut thirds: BTreeSet<Vec<u8>> = BTreeSet::from([ANY.to_vec()]);
    for ((third, _), _) in old.iter().chain(new) {
        tokens.concrete(third, &mut thirds)?;
    }
    let mut fourths: BTreeSet<Vec<u8>> = BTreeSet::from([ANY.to_vec()]);
    for ((_, fourth), _) in old.iter().chain(new) {
        tokens.concrete(fourth, &mut fourths)?;
    }
    let any = [ANY.to_vec()];
    let mut found = Vec::new();
    for right3 in &thirds {
        let refined: Vec<&Vec<u8>> = if right3 == EDGE || right3 == ANY {
            any.iter().collect()
        } else {
            fourths.iter().collect()
        };
        for right4 in refined {
            let before = lookup(old, tokens, right3, right4);
            let after = lookup(new, tokens, right3, right4);
            if let (Some(before), Some(after)) = (before, after)
                && before != after
            {
                found.push((right3.clone(), right4.clone(), before, after));
            }
        }
    }
    Ok(found)
}

/// The state graph the witnesses are paths through: label ids, and each (left, input, right1, outcome) the build's rows hold, packed into one integer.
#[derive(Default)]
pub struct Witnesses {
    ids: HashMap<Vec<u8>, u32>,
    labels: Vec<Vec<u8>>,
    edges: Vec<u64>,
    distance: HashMap<u32, u64>,
    parent: HashMap<u32, (u32, u32)>,
    starts: HashMap<u32, u64>,
}

impl Witnesses {
    /// The id of `label`, given in the order labels are first met; past `2^16` labels the output is refused.
    pub fn id(&mut self, label: &[u8]) -> Result<u32, String> {
        if let Some(found) = self.ids.get(label) {
            return Ok(*found);
        }
        let found = u32::try_from(self.labels.len()).expect("fewer than 2^32 labels");
        self.ids.insert(label.to_vec(), found);
        self.labels.push(label.to_vec());
        if u64::from(found) > ID_MASK {
            return Err(format!(
                "more than {} labels in one windows output",
                ID_MASK + 1
            ));
        }
        Ok(found)
    }

    /// Records that (left, input) is followed, once the input settles to one of `outcomes`, by `right1`; a right1 that is the edge or a boundary records nothing.
    pub fn add(
        &mut self,
        left: &[u8],
        input: &[u8],
        right1: &[u8],
        outcomes: &[Vec<u8>],
    ) -> Result<(), String> {
        if right1 == EDGE || is_boundary(right1) {
            return Ok(());
        }
        let head = ((u64::from(self.id(left)?) << ID_BITS | u64::from(self.id(input)?)) << ID_BITS
            | u64::from(self.id(right1)?))
            << ID_BITS;
        for outcome in outcomes {
            let id = u64::from(self.id(outcome)?);
            self.edges.push(head | id);
        }
        Ok(())
    }

    fn state(cell: u32, token: u32) -> u32 {
        cell << ID_BITS | token
    }

    /// Finds the cheapest path to every state from the start states, then lets the edges go (`Witnesses.solve`).
    pub fn solve(&mut self, tokens: &mut Tokens) {
        let edges = std::mem::take(&mut self.edges);
        let edge_id = self.ids.get(EDGE).copied();
        let boundary_ids: HashSet<u32> = BOUNDARIES
            .iter()
            .filter_map(|label| self.ids.get(*label).copied())
            .collect();
        let mut graph: HashMap<u32, Vec<(u32, u32)>> = HashMap::default();
        let mut starts: HashMap<u32, u64> = HashMap::default();
        for packed in edges {
            let outcome = (packed & ID_MASK) as u32;
            let right1 = ((packed >> ID_BITS) & ID_MASK) as u32;
            let input = ((packed >> (2 * ID_BITS)) & ID_MASK) as u32;
            let left = (packed >> (3 * ID_BITS)) as u32;
            let source = Self::state(left, input);
            graph
                .entry(source)
                .or_default()
                .push((Self::state(outcome, right1), input));
            if Some(left) == edge_id {
                starts.insert(source, 0);
            } else if boundary_ids.contains(&left) {
                starts.insert(source, 1);
            }
        }
        let weights: Vec<u64> = self
            .labels
            .iter()
            .map(|label| tokens.letters(label))
            .collect();
        let mut distance: HashMap<u32, u64> = starts.clone();
        let mut queue: BinaryHeap<Reverse<(u64, u32)>> = starts
            .iter()
            .map(|(state, cost)| Reverse((*cost, *state)))
            .collect();
        while let Some(Reverse((cost, state))) = queue.pop() {
            if cost > distance[&state] {
                continue;
            }
            let Some(targets) = graph.get(&state) else {
                continue;
            };
            for &(target, input) in targets {
                let reached = cost + weights[input as usize];
                if distance.get(&target).is_none_or(|known| reached < *known) {
                    distance.insert(target, reached);
                    self.parent.insert(target, (state, input));
                    queue.push(Reverse((reached, target)));
                }
            }
        }
        self.distance = distance;
        self.starts = starts;
    }

    /// The edges in the order of their source states, each once, for [`Witnesses::solve_under`]; the graph lets them go.
    fn sorted_edges(&mut self) -> Vec<u64> {
        let mut edges = std::mem::take(&mut self.edges);
        edges.sort_unstable();
        edges.dedup();
        edges
    }

    /// Whether a combination picks each label, by its id.
    fn picked(&self, combination: &Combination) -> Vec<bool> {
        self.labels
            .iter()
            .map(|label| combination.picks(&String::from_utf8_lossy(label)))
            .collect()
    }

    /// Finds the cheapest path to every state under one combination of the stylistic sets, over the tokens `picked` says it picks and `edges` in [`Witnesses::sorted_edges`]' order, as the module docstring's **The table for every combination** paragraph says.
    fn solve_under<'g>(
        &'g self,
        edges: &[u64],
        tokens: &mut Tokens,
        combination: &Combination,
        picked: Vec<bool>,
    ) -> Under<'g> {
        let reads: Vec<u32> = self
            .labels
            .iter()
            .map(|label| combination.reads(&String::from_utf8_lossy(label)))
            .collect();
        let weights: Vec<u64> = self
            .labels
            .iter()
            .map(|label| tokens.letters(label))
            .collect();
        let part = |packed: u64, at: u32| ((packed >> (at * ID_BITS)) & ID_MASK) as u32;
        let source = |packed: u64| (packed >> (2 * ID_BITS)) as u32;
        let mut best: HashMap<(u32, u32), u64> = HashMap::default();
        let mut parent: HashMap<(u32, u32), ((u32, u32), u32)> = HashMap::default();
        let mut queue: BinaryHeap<Reverse<(u64, (u32, u32))>> = BinaryHeap::new();
        for group in edges.chunk_by(|left, right| source(*left) == source(*right)) {
            let left = self.labels[part(group[0], 3) as usize].as_slice();
            let cost = u64::from(left != EDGE);
            if (left == EDGE || is_boundary(left)) && picked[part(group[0], 2) as usize] {
                let state = (source(group[0]), 0);
                best.insert(state, cost);
                queue.push(Reverse((cost, state)));
            }
        }
        while let Some(Reverse((cost, state))) = queue.pop() {
            if cost > best[&state] {
                continue;
            }
            let from = edges.partition_point(|packed| source(*packed) < state.0);
            for packed in edges[from..]
                .iter()
                .take_while(|packed| source(**packed) == state.0)
            {
                let (input, right1) = (part(*packed, 2), part(*packed, 1));
                if !picked[right1 as usize] {
                    continue;
                }
                let target = (
                    Self::state(part(*packed, 0), right1),
                    state.1 | reads[input as usize],
                );
                let reached = cost + weights[input as usize];
                if best.get(&target).is_none_or(|known| reached < *known) {
                    best.insert(target, reached);
                    parent.insert(target, (state, input));
                    queue.push(Reverse((reached, target)));
                }
            }
        }
        Under {
            witnesses: self,
            every: combination.every(),
            picked,
            reads,
            weights,
            best,
            parent,
            goals: HashMap::default(),
        }
    }

    /// The cheapest prefix after which `input` follows a position settled to `left`, with its code points: none after the edge, the boundary itself after one, else the inputs of the path to (left, input); none where no path reaches it (`Witnesses.prefix`).
    fn prefix(&self, left: &[u8], input: &[u8]) -> Option<(u64, Vec<Vec<u8>>)> {
        if left == EDGE {
            return Some((0, Vec::new()));
        }
        if is_boundary(left) {
            return Some((1, vec![left.to_vec()]));
        }
        let mut state = Self::state(*self.ids.get(left)?, *self.ids.get(input)?);
        let cost = *self.distance.get(&state)?;
        let mut inputs: Vec<Vec<u8>> = Vec::new();
        while !self.starts.contains_key(&state) {
            let (previous, input) = self.parent[&state];
            inputs.push(self.labels[input as usize].clone());
            state = previous;
        }
        let start_left = &self.labels[(state >> ID_BITS) as usize];
        if is_boundary(start_left) {
            inputs.push(start_left.clone());
        }
        inputs.reverse();
        Some((cost, inputs))
    }
}

/// A state of the search under a combination: a cell and a token, and the groups read.
type UnderState = (u32, u32);

/// The cheapest paths through a witness graph under one combination ([`Witnesses::solve_under`]): to each state and groups read, its cost, and the state before it with the input between. `goals` keeps the cheapest path found for each cell and token that reads what a window lacks.
struct Under<'g> {
    witnesses: &'g Witnesses,
    every: u32,
    picked: Vec<bool>,
    reads: Vec<u32>,
    weights: Vec<u64>,
    best: HashMap<UnderState, u64>,
    parent: HashMap<UnderState, (UnderState, u32)>,
    goals: HashMap<UnderState, Option<(u64, UnderState)>>,
}

impl Under<'_> {
    fn label(&self, id: u32) -> &[u8] {
        &self.witnesses.labels[id as usize]
    }

    /// Whether the combination picks every label of a window after its left cell.
    fn picks(picked: &[bool], window: &Ids) -> bool {
        window
            .iter()
            .enumerate()
            .all(|(at, id)| at == 1 || picked[*id as usize])
    }

    /// A window's own inputs: its input, then its right slots up to the first that is the edge, `#NA` or `*`.
    fn own(&self, window: &Ids) -> impl Iterator<Item = u32> {
        let [input, _, rights @ ..] = *window;
        std::iter::once(input).chain(
            rights
                .into_iter()
                .take_while(|id| ![EDGE, NA, ANY].contains(&self.label(*id))),
        )
    }

    /// The cost of the cheapest witness of a window the combination picks that has a letter of each of the combination's groups, and the state its path ends in, or none for a window at the edge or after a boundary.
    fn cost(&mut self, window: &Ids) -> Option<(u64, Option<UnderState>)> {
        let (mut own, mut read) = (0, 0);
        for id in self.own(window) {
            own += self.weights[id as usize];
            read |= self.reads[id as usize];
        }
        let needed = self.every & !read;
        let left = self.label(window[1]);
        if left == EDGE || is_boundary(left) {
            return (needed == 0).then_some((own + u64::from(left != EDGE), None));
        }
        let goal = Witnesses::state(window[1], window[0]);
        let (every, best) = (self.every, &self.best);
        let (cost, state) = (*self.goals.entry((goal, needed)).or_insert_with(|| {
            (0..=every)
                .filter(|held| held & needed == needed)
                .filter_map(|held| Some((*best.get(&(goal, held))?, (goal, held))))
                .min()
        }))?;
        Some((cost + own, Some(state)))
    }

    /// The labels of the witness [`Under::cost`] gives the cost of.
    fn witness(&self, window: &Ids, state: Option<UnderState>) -> Result<Vec<String>, String> {
        let mut inputs: Vec<u32> = Vec::new();
        match state {
            None => {
                if self.label(window[1]) != EDGE {
                    inputs.push(window[1]);
                }
            }
            Some(mut state) => {
                while let Some((previous, input)) = self.parent.get(&state) {
                    inputs.push(*input);
                    state = *previous;
                }
                let start = state.0 >> ID_BITS;
                if is_boundary(self.label(start)) {
                    inputs.push(start);
                }
                inputs.reverse();
            }
        }
        inputs
            .into_iter()
            .chain(self.own(window))
            .map(|id| utf8(self.label(id)))
            .collect()
    }
}

/// The cheapest distinct witnesses offered, at most `most`, each with its cost and window, by (cost, labels).
struct Cheapest {
    most: usize,
    held: Vec<(u64, Vec<String>, Ids)>,
}

impl Cheapest {
    /// Whether a witness of this cost can be among them.
    fn takes(&self, cost: u64) -> bool {
        self.held.len() < self.most || self.held.last().is_some_and(|(most, _, _)| cost <= *most)
    }

    fn offer(&mut self, cost: u64, labels: Vec<String>, window: Ids) {
        if self.held.iter().any(|(_, known, _)| *known == labels) {
            return;
        }
        let at = self
            .held
            .partition_point(|(known, other, _)| (known, other) < (&cost, &labels));
        self.held.insert(at, (cost, labels, window));
        self.held.truncate(self.most);
    }
}

/// The cheapest witness of one changed window, its labels, with the code points it spells at least, or none when no path reaches its left cell.
fn witness(
    witnesses: &Witnesses,
    tokens: &mut Tokens,
    window: &Window,
) -> Option<(u64, Vec<Vec<u8>>)> {
    let [input, left, rights @ ..] = window;
    let (mut cost, mut labels) = witnesses.prefix(left, input)?;
    labels.push(input.clone());
    cost += tokens.letters(input);
    for value in rights {
        if value == EDGE || value == NA || value == ANY {
            break;
        }
        labels.push(value.clone());
        cost += tokens.letters(value);
    }
    Some((cost, labels))
}

/// The deep classes a head line defines, by id, read as the line streams.
fn class_map(line: &[u8]) -> Result<Classes, String> {
    let payload = &line[windows::WINDOWS_MARKER.len()..];
    let mut reader = serde_json::Deserializer::from_slice(payload);
    let classes = serde::Deserializer::deserialize_map(&mut reader, classes::LineVisitor)
        .and_then(|classes| reader.end().map(|()| classes))
        .map_err(|error| format!("the head line does not read: {error}"))?;
    Ok(classes
        .into_iter()
        .map(|(id, members)| {
            (
                id.into_bytes(),
                members.into_iter().map(String::into_bytes).collect(),
            )
        })
        .collect())
}

/// The head line read for its `deep_classes` alone.
mod classes {
    use std::fmt;

    use serde::de::{self, IgnoredAny, MapAccess, Visitor};

    pub struct LineVisitor;

    impl<'de> Visitor<'de> for LineVisitor {
        type Value = Vec<(String, Vec<String>)>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let mut keys: Vec<String> = Vec::new();
            let mut classes = Vec::new();
            while let Some(key) = map.next_key::<String>()? {
                if keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                if key == "deep_classes" {
                    classes = map
                        .next_value::<Option<Vec<(String, Vec<String>)>>>()?
                        .unwrap_or_default();
                } else {
                    map.next_value::<IgnoredAny>()?;
                }
                keys.push(key);
            }
            Ok(classes)
        }
    }
}

/// One group of rows: its prefix and its rows' remainders, back to back.
struct Group {
    prefix: Vec<u8>,
    remainders: Vec<u8>,
}

/// An output's rows read a group at a time, the row after a group held in the line buffer the merge writes into.
struct Groups {
    rows: windows::Rows,
    line: Vec<u8>,
    held: bool,
    under: Option<Projection>,
}

impl Groups {
    fn new(rows: windows::Rows, under: Option<Projection>) -> Self {
        Self {
            rows,
            line: Vec::new(),
            held: false,
            under,
        }
    }

    /// The next group, or under a combination the next one it leaves a row of.
    fn next(&mut self) -> Result<Option<Group>, String> {
        while let Some(group) = self.read()? {
            let Some(under) = &mut self.under else {
                return Ok(Some(group));
            };
            if let Some(projected) = under.group(&group)? {
                return Ok(Some(projected));
            }
        }
        Ok(None)
    }

    fn read(&mut self) -> Result<Option<Group>, String> {
        if !self.held && !self.rows.next_into(&mut self.line)? {
            return Ok(None);
        }
        let cut = self
            .line
            .iter()
            .enumerate()
            .filter(|(_, byte)| **byte == b'\t')
            .nth(3)
            .map(|(at, _)| at)
            .ok_or_else(|| {
                format!(
                    "a windows row has fewer than five fields: {:?}",
                    String::from_utf8_lossy(&self.line)
                )
            })?;
        let mut group = Group {
            prefix: self.line[..=cut].to_vec(),
            remainders: self.line[cut + 1..].to_vec(),
        };
        self.held = false;
        while self.rows.next_into(&mut self.line)? {
            if self.line.starts_with(&group.prefix) {
                group
                    .remainders
                    .extend_from_slice(&self.line[group.prefix.len()..]);
            } else {
                self.held = true;
                break;
            }
        }
        Ok(Some(group))
    }
}

/// One side's table read under one combination, as the module docstring's **Two tables that name a letter differently** paragraph says: each label with its letter named by its rune alone, or none for a label the combination does not pick, and each deep class's name over the members it picks.
struct Projection {
    side: usize,
    combination: Combination,
    names: HashMap<Vec<u8>, Option<Vec<u8>>>,
    last: Vec<u8>,
}

impl Projection {
    /// Both sides' projections onto a combination and the deep classes their rows then name, from each side's own. Two classes with the same members left take one name, so that rows that say the same read the same.
    fn both(combination: &Combination, classes: [Classes; 2]) -> ([Self; 2], Classes) {
        let mut sides = [0, 1].map(|side| Self {
            side,
            combination: combination.clone(),
            names: HashMap::default(),
            last: Vec::new(),
        });
        let mut known: std::collections::BTreeMap<Vec<Vec<u8>>, Vec<u8>> =
            std::collections::BTreeMap::new();
        for (side, classes) in sides.iter_mut().zip(classes) {
            for (id, members) in classes {
                let mut left: Vec<Vec<u8>> = members
                    .iter()
                    .filter_map(|member| side.label(member).cloned())
                    .collect();
                left.sort_unstable();
                let name = (!left.is_empty()).then(|| {
                    let next = known.len();
                    known
                        .entry(left)
                        .or_insert_with(|| {
                            let mut name = CLASS_PREFIX.to_vec();
                            name.extend_from_slice(next.to_string().as_bytes());
                            name
                        })
                        .clone()
                });
                side.names.insert(id, name);
            }
        }
        let classes = known
            .into_iter()
            .map(|(members, name)| (name, members.into_iter().collect()))
            .collect();
        (sides, classes)
    }

    fn label(&mut self, label: &[u8]) -> Option<&Vec<u8>> {
        if !self.names.contains_key(label) {
            let projected = self
                .combination
                .projected(self.side, &String::from_utf8_lossy(label))
                .map(String::into_bytes);
            self.names.insert(label.to_vec(), projected);
        }
        self.names[label].as_ref()
    }

    /// A group under the combination, its left cell and its outcomes as they are, or none where the combination leaves none of its rows. The groups left are in key order, since a name's sets come after `@`, which sorts above the `.` and the tab that follow a bare letter and below every letter and `_`; groups in another order are refused, because the walk of the two streams would miss a pair.
    fn group(&mut self, group: &Group) -> Result<Option<Group>, String> {
        let mut prefix = Vec::with_capacity(group.prefix.len());
        for (at, field) in group
            .prefix
            .split(|byte| *byte == b'\t')
            .take(4)
            .enumerate()
        {
            if at == 1 {
                prefix.extend_from_slice(field);
            } else {
                let Some(label) = self.label(field) else {
                    return Ok(None);
                };
                prefix.extend_from_slice(label);
            }
            prefix.push(b'\t');
        }
        let mut remainders = Vec::with_capacity(group.remainders.len());
        for ((right3, right4), outcome) in slots(&group.remainders)? {
            let Some(right3) = self.label(right3).cloned() else {
                continue;
            };
            let Some(right4) = self.label(right4) else {
                continue;
            };
            remainders.extend_from_slice(&right3);
            remainders.push(b'\t');
            remainders.extend_from_slice(right4);
            remainders.push(b'\t');
            remainders.extend_from_slice(outcome);
            remainders.push(b'\n');
        }
        if remainders.is_empty() {
            return Ok(None);
        }
        if prefix <= self.last {
            return Err(format!(
                "the rows under {} are out of order at {:?}",
                self.combination.config,
                String::from_utf8_lossy(&prefix)
            ));
        }
        self.last.clone_from(&prefix);
        Ok(Some(Group { prefix, remainders }))
    }
}

/// How many groups one batch a side's thread hands over holds, and how many batches it holds ready.
const GROUP_BATCH: usize = 4096;
const BATCHES_AHEAD: usize = 4;

/// One output's groups read on a thread of its own ([`Groups`]), so each side's merge runs beside the other's and beside the diff; a failure reaches the reader once the groups before it are read.
struct GroupStream {
    batches: std::sync::mpsc::Receiver<Result<Vec<Group>, String>>,
    batch: std::vec::IntoIter<Group>,
    done: bool,
}

impl GroupStream {
    /// `under`, where it is given, projects each group onto its combination.
    fn spawn(output: windows::Output, under: Option<Projection>) -> Self {
        let (send, batches) = std::sync::mpsc::sync_channel(BATCHES_AHEAD);
        std::thread::spawn(move || {
            let mut groups = match output.rows() {
                Ok(rows) => Groups::new(rows, under),
                Err(error) => {
                    let _ = send.send(Err(error));
                    return;
                }
            };
            let mut batch = Vec::with_capacity(GROUP_BATCH);
            loop {
                match groups.next() {
                    Ok(Some(group)) => {
                        batch.push(group);
                        if batch.len() == GROUP_BATCH {
                            let full =
                                std::mem::replace(&mut batch, Vec::with_capacity(GROUP_BATCH));
                            if send.send(Ok(full)).is_err() {
                                return;
                            }
                        }
                    }
                    Ok(None) => {
                        if !batch.is_empty() && send.send(Ok(batch)).is_err() {
                            return;
                        }
                        let _ = send.send(Ok(Vec::new()));
                        return;
                    }
                    Err(error) => {
                        if !batch.is_empty() && send.send(Ok(batch)).is_err() {
                            return;
                        }
                        let _ = send.send(Err(error));
                        return;
                    }
                }
            }
        });
        Self {
            batches,
            batch: Vec::new().into_iter(),
            done: false,
        }
    }

    fn next(&mut self) -> Result<Option<Group>, String> {
        loop {
            if let Some(group) = self.batch.next() {
                return Ok(Some(group));
            }
            if self.done {
                return Ok(None);
            }
            match self.batches.recv() {
                Ok(Ok(batch)) => {
                    if batch.is_empty() {
                        self.done = true;
                    }
                    self.batch = batch.into_iter();
                }
                Ok(Err(error)) => {
                    self.done = true;
                    return Err(error);
                }
                Err(_) => {
                    self.done = true;
                    return Err("a windows output's reading thread ended early".to_owned());
                }
            }
        }
    }
}

fn utf8(label: &[u8]) -> Result<String, String> {
    String::from_utf8(label.to_vec()).map_err(|error| format!("a label is not UTF-8: {error}"))
}

/// One (input, left, right1)'s edge set, gathered across its groups until the next key starts.
struct EdgeSet {
    key: Vec<u8>,
    left: Vec<u8>,
    input: Vec<u8>,
    right1: Vec<u8>,
    outcomes: Vec<Vec<u8>>,
}

/// Takes a group the build holds into the witness graph (`diff_config`'s `take_new`).
fn take_new(
    group: &Group,
    edge: &mut Option<EdgeSet>,
    witnesses: &mut Witnesses,
) -> Result<(), String> {
    if edge
        .as_ref()
        .is_none_or(|edge| !group.prefix.starts_with(&edge.key))
    {
        if let Some(done) = edge.take() {
            witnesses.add(&done.left, &done.input, &done.right1, &done.outcomes)?;
        }
        let mut fields = group.prefix.split(|byte| *byte == b'\t');
        let input = fields.next().unwrap_or_default().to_vec();
        let left = fields.next().unwrap_or_default().to_vec();
        let right1 = fields.next().unwrap_or_default().to_vec();
        let mut key = Vec::with_capacity(input.len() + left.len() + right1.len() + 3);
        for field in [&input, &left, &right1] {
            key.extend_from_slice(field);
            key.push(b'\t');
        }
        *edge = Some(EdgeSet {
            key,
            left,
            input,
            right1,
            outcomes: Vec::new(),
        });
    }
    let edge = edge.as_mut().expect("an edge set is open");
    for line in group.remainders.split_inclusive(|byte| *byte == b'\n') {
        let tab = line
            .iter()
            .rposition(|byte| *byte == b'\t')
            .ok_or_else(|| "a windows row has no outcome".to_owned())?;
        let outcome = &line[tab + 1..line.len() - 1];
        if !edge.outcomes.iter().any(|known| known == outcome) {
            edge.outcomes.push(outcome.to_vec());
        }
    }
    Ok(())
}

/// A changed window ranked by its witness: the witness's cost, its labels and the window's labels.
type Ranked<'w> = (u64, Vec<String>, &'w Window);

/// A changed window's labels: its input, its left and its four right slots.
type Window = [Vec<u8>; 6];

/// A changed window as its labels' ids, in [`Window`]'s order.
type Ids = [u32; 6];

/// A cell change's key: the ids of its input's label and its old and new cells'.
type CellKey = (u32, u32, u32);

/// The witnesses of one cell change's windows, the cheapest distinct [`WITNESS_WINDOWS`], given what makes one window's, and the cell change's example, as the module docstring's **The cells** paragraph says.
fn ranked(
    windows: &[Window],
    mut witness: impl FnMut(&Window) -> Option<(u64, Vec<Vec<u8>>)>,
) -> Result<(Vec<Vec<String>>, &Window), String> {
    let mut ranked: Vec<Ranked<'_>> = Vec::new();
    for window in windows {
        if let Some((cost, spelled)) = witness(window) {
            let spelled = spelled
                .iter()
                .map(|label| utf8(label))
                .collect::<Result<Vec<String>, String>>()?;
            ranked.push((cost, spelled, window));
        }
    }
    ranked.sort();
    let mut chosen: Vec<Vec<String>> = Vec::new();
    for (_, spelled, _) in &ranked {
        if chosen.len() == WITNESS_WINDOWS {
            break;
        }
        if !chosen.contains(spelled) {
            chosen.push(spelled.clone());
        }
    }
    let example = match ranked.first() {
        Some((_, _, window)) => *window,
        None => windows.iter().min().expect("a cell change has a window"),
    };
    Ok((chosen, example))
}

/// Two windows outputs compared: their classes, the build's witness graph, each changed window by its cell change, and the groups counted as [`ConfigDiff`] counts them.
struct Compared {
    tokens: Tokens,
    witnesses: Witnesses,
    changed: HashMap<CellKey, Vec<Ids>>,
    groups: usize,
    differing: usize,
    one_sided: usize,
}

impl Compared {
    fn label(&self, id: u32) -> &[u8] {
        self.witnesses.labels[id as usize].as_slice()
    }

    /// The cell changes, in (input, old, new) order of their labels' bytes.
    fn keys(&self) -> Vec<CellKey> {
        let mut keys: Vec<CellKey> = self.changed.keys().copied().collect();
        keys.sort_by(|left, right| {
            (self.label(left.0), self.label(left.1), self.label(left.2)).cmp(&(
                self.label(right.0),
                self.label(right.1),
                self.label(right.2),
            ))
        });
        keys
    }

    /// A cell change's windows as labels.
    fn windows(&self, key: CellKey) -> Vec<Window> {
        self.changed[&key]
            .iter()
            .map(|window| window.map(|id| self.label(id).to_vec()))
            .collect()
    }

    fn find(
        &self,
        key: CellKey,
        windows: usize,
        example: &Window,
        witnesses: Vec<Vec<String>>,
    ) -> Result<CellFind, String> {
        Ok(CellFind {
            input: utf8(self.label(key.0))?,
            old: utf8(self.label(key.1))?,
            new: utf8(self.label(key.2))?,
            windows,
            example: example
                .iter()
                .map(|label| utf8(label))
                .collect::<Result<_, _>>()?,
            witnesses,
        })
    }
}

/// Diffs one configuration's windows output in `old_dir`, a snapshot's `windows` directory, against the one in `new_dir`, a build directory, and makes the witnesses of each cell change, as the module docstring says.
pub fn diff_config(old_dir: &Path, new_dir: &Path, config: &str) -> Result<ConfigDiff, String> {
    let started = Instant::now();
    let mut compared = compare_outputs(old_dir, new_dir, config, None)?;
    compared.witnesses.solve(&mut compared.tokens);
    let keys = compared.keys();
    let mut cells = Vec::with_capacity(keys.len());
    let mut total = 0;
    for key in keys {
        let windows = compared.windows(key);
        total += windows.len();
        let Compared {
            witnesses, tokens, ..
        } = &mut compared;
        let (chosen, example) = ranked(&windows, |window| witness(witnesses, tokens, window))?;
        cells.push(compared.find(key, windows.len(), example, chosen)?);
    }
    Ok(ConfigDiff {
        config: config.to_owned(),
        groups: compared.groups,
        differing: compared.differing,
        one_sided: compared.one_sided,
        windows: total,
        cells,
        seconds: started.elapsed().as_secs_f64(),
    })
}

/// What [`diff_combined`] found: the table's diff, its cells those no settled configuration's diff has and some combination has a witness for, each with that combination's window and no witness, and under each combination, in the combinations' order, every cell change of the table the combination has a witness for, with its witnesses.
#[derive(Clone, Debug, PartialEq)]
pub struct CombinedDiff {
    pub table: ConfigDiff,
    pub under: Vec<(String, Vec<CellFind>)>,
}

impl Compared {
    /// For each configuration beneath a combination, the id of each label as the configuration names its letter, or none for a name neither output holds.
    fn renamed(&self, combination: &Combination) -> Vec<Vec<Option<u32>>> {
        combination
            .beneath
            .iter()
            .map(|config| {
                self.witnesses
                    .labels
                    .iter()
                    .map(|label| {
                        let name = combination.renamed(&String::from_utf8_lossy(label), config);
                        self.witnesses.ids.get(name.as_bytes()).copied()
                    })
                    .collect()
            })
            .collect()
    }

    /// Whether a changed window's text settles otherwise under every configuration beneath the combination, as far as the window alone tells: no configuration's own window at the same left cell, its letters under the configuration's names, makes the same cell change. A name the configuration's rows do not single out stands under `*`. The changed windows are in order.
    fn alone(&self, key: CellKey, window: &Ids, renamed: &[Vec<Option<u32>>]) -> bool {
        let any = self.witnesses.ids.get(ANY).copied();
        !renamed.iter().any(|names| {
            let name = |id: u32| names[id as usize];
            let (Some(input), Some(right1), Some(right2)) =
                (name(window[0]), name(window[2]), name(window[3]))
            else {
                return false;
            };
            let Some(changed) = self.changed.get(&(input, key.1, key.2)) else {
                return false;
            };
            let deep = |id: u32| {
                let own = name(id);
                [own, any.filter(|any| own != Some(*any))]
                    .into_iter()
                    .flatten()
            };
            deep(window[4]).any(|right3| {
                deep(window[5]).any(|right4| {
                    changed
                        .binary_search(&[input, window[1], right1, right2, right3, right4])
                        .is_ok()
                })
            })
        })
    }
}

impl Compared {
    /// The cell changes a combination has a witness for, each with its witnesses, as the module docstring's **The table for every combination** paragraph says, or as the one after it says where the rows are `projected` onto the combination.
    fn under(
        &mut self,
        keys: &[CellKey],
        edges: &[u64],
        combination: &Combination,
        projected: bool,
    ) -> Result<Vec<CellFind>, String> {
        let picked = if projected {
            vec![true; self.witnesses.labels.len()]
        } else {
            self.witnesses.picked(combination)
        };
        if !self
            .changed
            .values()
            .flatten()
            .any(|window| Under::picks(&picked, window))
        {
            return Ok(Vec::new());
        }
        let renamed = if projected {
            Vec::new()
        } else {
            self.renamed(combination)
        };
        let mut tokens = std::mem::replace(&mut self.tokens, Tokens::new(HashMap::default()));
        let mut paths = self
            .witnesses
            .solve_under(edges, &mut tokens, combination, picked);
        let named = |label: String| {
            if projected {
                combination.renamed(&label, &combination.config)
            } else {
                label
            }
        };
        let mut cells = Vec::new();
        for key in keys {
            let mut alone = Cheapest {
                most: if projected { 0 } else { WITNESS_WINDOWS },
                held: Vec::new(),
            };
            let mut rest = Cheapest {
                most: 2 * WITNESS_WINDOWS - alone.most,
                held: Vec::new(),
            };
            let mut windows = 0;
            for window in &self.changed[key] {
                if !Under::picks(&paths.picked, window) {
                    continue;
                }
                windows += 1;
                let Some((cost, state)) = paths.cost(window) else {
                    continue;
                };
                if !alone.takes(cost) && !rest.takes(cost) {
                    continue;
                }
                let kept = if alone.takes(cost) && self.alone(*key, window, &renamed) {
                    &mut alone
                } else if rest.takes(cost) {
                    &mut rest
                } else {
                    continue;
                };
                kept.offer(cost, paths.witness(window, state)?, *window);
            }
            let chosen: Vec<_> = alone.held.into_iter().chain(rest.held).collect();
            let Some((_, _, example)) = chosen.iter().min() else {
                continue;
            };
            let example = example.map(|id| self.label(id).to_vec());
            let mut witnesses: Vec<Vec<String>> = Vec::with_capacity(chosen.len());
            for (_, labels, _) in chosen {
                if !witnesses.contains(&labels) {
                    witnesses.push(labels);
                }
            }
            let found = self.find(*key, windows, &example, Vec::new())?;
            cells.push(CellFind {
                input: named(found.input),
                example: found
                    .example
                    .into_iter()
                    .enumerate()
                    .map(|(at, label)| if at == 1 { label } else { named(label) })
                    .collect(),
                witnesses: witnesses
                    .into_iter()
                    .map(|labels| labels.into_iter().map(named).collect())
                    .collect(),
                ..found
            });
        }
        drop(paths);
        self.tokens = tokens;
        Ok(cells)
    }

    /// How many windows make a cell change, given by its labels.
    fn windows_of(&self, cell: &CellFind) -> usize {
        let id = |label: &str| self.witnesses.ids.get(label.as_bytes()).copied();
        let (Some(input), Some(old), Some(new)) = (id(&cell.input), id(&cell.old), id(&cell.new))
        else {
            return 0;
        };
        self.changed.get(&(input, old, new)).map_or(0, Vec::len)
    }
}

/// Diffs the table for every combination of the stylistic sets as [`diff_config`] diffs a configuration's, as the module docstring's two paragraphs on it say. `settled` holds each settled configuration's cell changes, a letter named by its rune ([`crate::review_units::base_label`]) with its old and new cells.
pub fn diff_combined(
    old_dir: &Path,
    new_dir: &Path,
    combinations: &[Combination],
    settled: &HashSet<(String, String, String)>,
) -> Result<CombinedDiff, String> {
    let started = Instant::now();
    let mut table = ConfigDiff {
        config: EVERY_SET.to_owned(),
        groups: 0,
        differing: 0,
        one_sided: 0,
        windows: 0,
        cells: Vec::new(),
        seconds: 0.0,
    };
    let mut under: Vec<(String, Vec<CellFind>)> = Vec::new();
    let alike = combinations.iter().all(Combination::named_alike);
    let shared: Vec<Option<&Combination>> = if alike {
        vec![None]
    } else {
        combinations.iter().map(Some).collect()
    };
    for projected in shared {
        let mut compared = compare_outputs(old_dir, new_dir, EVERY_SET, projected)?;
        for windows in compared.changed.values_mut() {
            windows.sort_unstable();
        }
        let keys = compared.keys();
        let edges = if keys.is_empty() {
            Vec::new()
        } else {
            compared.witnesses.sorted_edges()
        };
        for combination in combinations {
            if projected.is_some_and(|known| known.config != combination.config) {
                continue;
            }
            let cells = compared.under(&keys, &edges, combination, projected.is_some())?;
            for cell in &cells {
                let known = table.cells.iter().any(|known| {
                    (&known.input, &known.old, &known.new) == (&cell.input, &cell.old, &cell.new)
                });
                let rune = crate::review_units::base_label(&cell.input).to_owned();
                if !known && !settled.contains(&(rune, cell.old.clone(), cell.new.clone())) {
                    table.cells.push(CellFind {
                        windows: if projected.is_some() {
                            cell.windows
                        } else {
                            compared.windows_of(cell)
                        },
                        witnesses: Vec::new(),
                        ..cell.clone()
                    });
                }
            }
            if !cells.is_empty() {
                under.push((combination.config.clone(), cells));
            }
        }
        table.groups += compared.groups;
        table.differing += compared.differing;
        table.one_sided += compared.one_sided;
        table.windows += compared.changed.values().map(Vec::len).sum::<usize>();
    }
    table.cells.sort_by(|left, right| {
        (&left.input, &left.old, &left.new).cmp(&(&right.input, &right.old, &right.new))
    });
    table.seconds = started.elapsed().as_secs_f64();
    Ok(CombinedDiff { table, under })
}

/// Walks two windows outputs together, as the module docstring's **The diff** paragraph says, under `under` each side's rows projected onto that combination first.
fn compare_outputs(
    old_dir: &Path,
    new_dir: &Path,
    config: &str,
    under: Option<&Combination>,
) -> Result<Compared, String> {
    let old = windows::Output::open(old_dir, config)?;
    let new = windows::Output::open(new_dir, config)?;
    let mut classes = class_map(&old.head_line()?)?;
    let built = class_map(&new.head_line()?)?;
    let (sides, classes) = match under {
        None => {
            classes.extend(built);
            ([None, None], classes)
        }
        Some(combination) => {
            let (sides, classes) = Projection::both(combination, [classes, built]);
            (sides.map(Some), classes)
        }
    };
    let tokens = Tokens::new(classes);
    let [old_side, new_side] = sides;
    let mut old_groups = GroupStream::spawn(old, old_side);
    let mut new_groups = GroupStream::spawn(new, new_side);
    let mut witnesses = Witnesses::default();
    let mut changed: HashMap<CellKey, Vec<[u32; 6]>> = HashMap::default();
    let (mut groups, mut differing, mut one_sided) = (0usize, 0usize, 0usize);
    let mut edge: Option<EdgeSet> = None;
    let mut old_group = old_groups.next()?;
    let mut new_group = new_groups.next()?;
    loop {
        let (old, new) = match (old_group.take(), new_group.take()) {
            (None, None) => break,
            (old, Some(new)) if old.as_ref().is_none_or(|old| new.prefix < old.prefix) => {
                take_new(&new, &mut edge, &mut witnesses)?;
                old_group = old;
                new_group = new_groups.next()?;
                continue;
            }
            (Some(old), new) if new.as_ref().is_none_or(|new| old.prefix < new.prefix) => {
                one_sided += 1;
                new_group = new;
                old_group = old_groups.next()?;
                continue;
            }
            (Some(old), Some(new)) => (old, new),
            _ => unreachable!("every pair of groups is ordered"),
        };
        groups += 1;
        take_new(&new, &mut edge, &mut witnesses)?;
        if old.remainders != new.remainders {
            differing += 1;
            let fields: Vec<&[u8]> = new.prefix.split(|byte| *byte == b'\t').collect();
            let mut slot_ids = [0u32; 4];
            for (at, field) in fields.iter().take(4).enumerate() {
                slot_ids[at] = witnesses.id(field)?;
            }
            let old_rows = slots(&old.remainders)?;
            let new_rows = slots(&new.remainders)?;
            for (right3, right4, before, after) in compare_group(&old_rows, &new_rows, &tokens)? {
                let key = (slot_ids[0], witnesses.id(before)?, witnesses.id(after)?);
                let window = [
                    slot_ids[0],
                    slot_ids[1],
                    slot_ids[2],
                    slot_ids[3],
                    witnesses.id(&right3)?,
                    witnesses.id(&right4)?,
                ];
                changed.entry(key).or_default().push(window);
            }
        }
        old_group = old_groups.next()?;
        new_group = new_groups.next()?;
    }
    if let Some(done) = edge.take() {
        witnesses.add(&done.left, &done.input, &done.right1, &done.outcomes)?;
    }
    Ok(Compared {
        tokens,
        witnesses,
        changed,
        groups,
        differing,
        one_sided,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pyform::Json;

    /// A diff as one JSON line, its fields in [`ConfigDiff`]'s order but the time: the form of the golden diffs under `tests/fixtures/snapshot/golden/`.
    fn json(found: &ConfigDiff) -> Json {
        Json::Map(vec![
            ("config".into(), Json::str(&found.config)),
            ("groups".into(), Json::int(found.groups)),
            ("differing".into(), Json::int(found.differing)),
            ("one_sided".into(), Json::int(found.one_sided)),
            ("windows".into(), Json::int(found.windows)),
            (
                "cells".into(),
                Json::List(
                    found
                        .cells
                        .iter()
                        .map(|cell| {
                            Json::Map(vec![
                                ("input".into(), Json::str(&cell.input)),
                                ("old".into(), Json::str(&cell.old)),
                                ("new".into(), Json::str(&cell.new)),
                                ("windows".into(), Json::int(cell.windows)),
                                ("example".into(), Json::strs(&cell.example)),
                                (
                                    "witnesses".into(),
                                    Json::List(
                                        cell.witnesses
                                            .iter()
                                            .map(|labels| Json::strs(labels))
                                            .collect(),
                                    ),
                                ),
                            ])
                        })
                        .collect(),
                ),
            ),
        ])
    }

    fn fixtures() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/snapshot")
    }

    /// Each configuration's diff of `golden/python-snapshot/`, the snapshot of `before/` that Python took, against `after/`'s base and segment is its golden diff, written as one line; with `after/`'s ss07 segment gone, the diff of ss07 is refused, naming the missing part.
    #[test]
    fn each_configuration_diffs_to_its_golden_diff() {
        let old = fixtures().join("golden/python-snapshot/windows");
        let new = fixtures().join("after");
        for config in crate::review_units::SETTLED_CONFIGS {
            let found = diff_config(&old, &new, config).expect("a diff");
            let golden = std::fs::read_to_string(
                fixtures().join(format!("golden/window-diff-{config}.json")),
            )
            .expect("a golden diff");
            assert_eq!(format!("{}\n", json(&found).compact()), golden, "{config}");
        }
        let cut = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-scratch/window-diff-cut");
        let _ = std::fs::remove_dir_all(&cut);
        std::fs::create_dir_all(&cut).expect("a scratch directory");
        for entry in std::fs::read_dir(&new).expect("the fixture") {
            let entry = entry.expect("an entry");
            if entry.file_name() != "windows-ss07.tsv.gz.1.1.delta" {
                std::fs::copy(entry.path(), cut.join(entry.file_name())).expect("a copy");
            }
        }
        let error = diff_config(&old, &cut, "ss07").expect_err("a missing segment");
        assert!(
            error.contains("windows-ss07.tsv.gz.1.1.delta is missing"),
            "{error}"
        );
    }

    /// Under a combination a witness is a path over the names it picks alone, and it has a letter of each of the combination's groups: the cheapest path to ·May before ·Tea with ss03 on has no ·It, so the witness takes the longer one through ·It with ss04 on, and never the one of the same length through ·It with ss04 off; a window that has both letters of its own takes the cheapest path; and a window naming ·Tea with another set's name is no window of the combination.
    #[test]
    fn a_combinations_witness_reads_all_of_its_sets() {
        let (_, combinations) = crate::combined::tests::mini();
        let combination = &combinations[0];
        assert_eq!(combination.config, "ss03+ss04");
        let mut graph = Witnesses::default();
        let label = |text: &str| text.as_bytes().to_vec();
        for (left, input, right1, outcome) in [
            ("#EDGE", "qsPea", "qsTea@ss03", "qsPea.a"),
            ("#EDGE", "qsOy", "qsIt", "qsOy.b"),
            ("qsOy.b", "qsIt", "qsTea@ss03", "qsPea.a"),
            ("#EDGE", "qsOy", "qsIt@ss04", "qsOy.a"),
            ("qsOy.a", "qsIt@ss04", "qsPea", "qsIt.a"),
            ("qsIt.a", "qsPea", "qsTea@ss03", "qsPea.a"),
        ] {
            graph
                .add(
                    left.as_bytes(),
                    input.as_bytes(),
                    right1.as_bytes(),
                    &[label(outcome)],
                )
                .expect("few labels");
        }
        for name in ["qsMay", "qsTea@ss05", "*"] {
            graph.id(name.as_bytes()).expect("few labels");
        }
        let edges = graph.sorted_edges();
        let mut tokens = tokens(&[]);
        let picked = graph.picked(combination);
        let mut under = graph.solve_under(&edges, &mut tokens, combination, picked);
        let mut spelled = |input: &str, right1: &str| {
            let window = [input, "qsPea.a", right1, "#EDGE", "*", "*"]
                .map(|text| graph.ids[text.as_bytes()]);
            if !Under::picks(&under.picked, &window) {
                return None;
            }
            let (cost, state) = under.cost(&window)?;
            let labels = under.witness(&window, state).expect("UTF-8 labels");
            Some((cost, labels.join(" ")))
        };
        assert_eq!(
            spelled("qsTea@ss03", "qsMay"),
            Some((5, "qsOy qsIt@ss04 qsPea qsTea@ss03 qsMay".to_owned()))
        );
        assert_eq!(
            spelled("qsTea@ss03", "qsIt@ss04"),
            Some((3, "qsPea qsTea@ss03 qsIt@ss04".to_owned()))
        );
        assert_eq!(spelled("qsTea@ss05", "qsIt@ss04"), None);
        assert_eq!(spelled("qsTea@ss03", "qsIt"), None);
    }

    /// Nine windows of one cell change are changed with ss04 alone too, and a tenth, a letter longer than each of them, only with ss03 on beside it: the tenth is a witness beside the cheapest four of the nine, where the cheapest of the ten together would leave it out.
    #[test]
    fn a_window_the_combination_alone_changes_is_a_witness_beside_cheaper_ones() {
        let (_, combinations) = crate::combined::tests::mini();
        let combination = &combinations[0];
        assert_eq!(combination.config, "ss03+ss04");
        let mut witnesses = Witnesses::default();
        witnesses
            .add(b"#EDGE", b"qsPea", b"qsIt@ss04", &[b"qsPea.a".to_vec()])
            .expect("few labels");
        let mut id = |text: &str| witnesses.id(text.as_bytes()).expect("few labels");
        let key = (id("qsIt@ss04"), id("qsIt.old"), id("qsIt.new"));
        let mut window = |tea: &str, right2: &str, right3: &str| {
            ["qsIt@ss04", "qsPea.a", tea, right2, right3, "*"].map(&mut id)
        };
        let shared = [
            "qsPea", "qsDay", "qsSee", "qsMay", "qsLow", "qsOy", "qsUtter", "qsAh", "qsEt",
        ];
        let mut changed: Vec<Ids> = Vec::new();
        for right2 in shared {
            changed.push(window("qsTea@ss03", right2, "#EDGE"));
            changed.push(window("qsTea", right2, "#EDGE"));
        }
        changed.push(window("qsTea@ss03", "qsVie", "qsVie"));
        changed.sort_unstable();
        let mut compared = Compared {
            tokens: tokens(&[]),
            witnesses,
            changed: HashMap::from_iter([(key, changed)]),
            groups: 0,
            differing: 0,
            one_sided: 0,
        };
        let edges = compared.witnesses.sorted_edges();
        let cells = compared
            .under(&[key], &edges, combination, false)
            .expect("labels that read");
        let [cell] = &cells[..] else {
            panic!("{cells:?}")
        };
        assert_eq!(cell.windows, 10, "the ones the combination picks");
        let spelled: Vec<String> = cell
            .witnesses
            .iter()
            .map(|labels| labels.join(" "))
            .collect();
        assert_eq!(spelled.len(), 1 + WITNESS_WINDOWS, "{spelled:?}");
        assert_eq!(spelled[0], "qsPea qsIt@ss04 qsTea@ss03 qsVie qsVie");
    }

    fn rows(text: &str) -> Vec<u8> {
        text.replace('|', "\t").into_bytes()
    }

    fn tokens(classes: &[(&str, &[&str])]) -> Tokens {
        Tokens::new(
            classes
                .iter()
                .map(|(id, members)| {
                    (
                        id.as_bytes().to_vec(),
                        members
                            .iter()
                            .map(|member| member.as_bytes().to_vec())
                            .collect(),
                    )
                })
                .collect(),
        )
    }

    fn found(changes: &[Changed<'_>]) -> Vec<(String, String, String, String)> {
        changes
            .iter()
            .map(|(right3, right4, before, after)| {
                [right3.as_slice(), right4, before, after]
                    .map(|bytes| String::from_utf8_lossy(bytes).into_owned())
                    .into()
            })
            .collect()
    }

    /// A group one side leaves unsplit and the other splits by a class and a token compares at each concrete token either side names and at a token neither names (`*`): the class member `a` and the token `c` moved, `b` did not.
    #[test]
    fn a_group_is_compared_at_the_tokens_either_side_splits_by() {
        let tokens = tokens(&[("#Cab", &["a", "b"])]);
        let old_text = rows("#NA|#NA|x\n");
        let new_text = rows("#Cab|#NA|y\nc|#NA|z\n#NA|#NA|x\n");
        let old = slots(&old_text).expect("three fields a row");
        let new = slots(&new_text).expect("three fields a row");
        let expected: Vec<(String, String, String, String)> = vec![
            ("a".into(), "*".into(), "x".into(), "y".into()),
            ("b".into(), "*".into(), "x".into(), "y".into()),
            ("c".into(), "*".into(), "x".into(), "z".into()),
        ];
        assert_eq!(
            found(&compare_group(&old, &new, &tokens).expect("defined classes")),
            expected
        );
        let split_text = rows("a|#EDGE|x\na|#NA|w\n#NA|#NA|v\n");
        let unsplit_text = rows("a|#NA|w\n#NA|#NA|v\n");
        let split = slots(&split_text).expect("three fields a row");
        let unsplit = slots(&unsplit_text).expect("three fields a row");
        assert_eq!(
            found(&compare_group(&unsplit, &split, &tokens).expect("defined classes")),
            vec![(
                "a".to_owned(),
                "#EDGE".to_owned(),
                "w".to_owned(),
                "x".to_owned()
            )]
        );
        assert!(
            compare_group(&split, &split, &tokens)
                .expect("defined classes")
                .is_empty()
        );
        let gone_text = rows("#Cgone|#NA|x\n");
        let gone = slots(&gone_text).expect("three fields a row");
        let error = compare_group(&gone, &old, &tokens).expect_err("an undefined class");
        assert!(error.contains("neither head defines"), "{error}");
        assert!(slots(&rows("a|b\n")).is_err());
        assert!(slots(&rows("a|b|c|d\n")).is_err());
    }

    /// (left, input, right1) edges make the states: `B` settles to `B.x` before `C` only after `A`, which a boundary may precede, so a `C` window after `B.x` has the witness `A B C` and its rights; one after the edge or a boundary is the window alone.
    #[test]
    fn a_witness_is_the_cheapest_path_to_its_window_s_left_cell_and_next_token() {
        let mut witnesses = Witnesses::default();
        let add =
            |witnesses: &mut Witnesses, left: &str, input: &str, right1: &str, outcome: &str| {
                witnesses
                    .add(
                        left.as_bytes(),
                        input.as_bytes(),
                        right1.as_bytes(),
                        &[outcome.as_bytes().to_vec()],
                    )
                    .expect("few labels");
            };
        add(&mut witnesses, "#EDGE", "A", "B", "A.x");
        add(&mut witnesses, "space", "A", "B", "A.x");
        add(&mut witnesses, "A.x", "B", "C", "B.x");
        add(&mut witnesses, "#EDGE", "B", "C", "B.y");
        add(&mut witnesses, "A.x", "B", "space", "B.z");
        let mut tokens = tokens(&[]);
        witnesses.solve(&mut tokens);
        let labels = |found: Option<(u64, Vec<Vec<u8>>)>| {
            found.map(|(cost, labels)| {
                (
                    cost,
                    labels
                        .into_iter()
                        .map(|label| String::from_utf8(label).expect("ASCII"))
                        .collect::<Vec<_>>(),
                )
            })
        };
        assert_eq!(
            labels(witnesses.prefix(b"B.x", b"C")),
            Some((2, vec!["A".to_owned(), "B".to_owned()]))
        );
        assert_eq!(
            labels(witnesses.prefix(b"B.y", b"C")),
            Some((1, vec!["B".to_owned()]))
        );
        assert_eq!(labels(witnesses.prefix(b"B.x", b"D")), None);
        assert_eq!(labels(witnesses.prefix(b"B.z", b"space")), None);
        assert_eq!(
            labels(witnesses.prefix(b"space", b"C")),
            Some((1, vec!["space".to_owned()]))
        );
        let window = ["C", "B.x", "D", "#EDGE", "*", "*"].map(|label| label.as_bytes().to_vec());
        assert_eq!(
            labels(witness(&witnesses, &mut tokens, &window)),
            Some((
                4,
                vec![
                    "A".to_owned(),
                    "B".to_owned(),
                    "C".to_owned(),
                    "D".to_owned()
                ]
            ))
        );
    }

    /// The first relaxation that reaches a state at its least cost sets its parent, in the order the states pop, the least (cost, state) first: `S_T`, popped at no cost, reaches (`Q.x`, `Z`) at two before `P` and `R`'s paths, popped at one, tie it; of `P` and `R`, whose cells took the lower id first, `P` wins (`Q.y`); and a path that reaches a state at a lower cost after another reached it takes its place (`Q.w`).
    #[test]
    fn a_tie_goes_to_the_state_that_pops_first_and_a_cheaper_path_wins() {
        let mut witnesses = Witnesses::default();
        for (left, input, right1, outcome) in [
            ("#EDGE", "P", "Q", "P.a"),
            ("#EDGE", "R", "Q", "R.a"),
            ("R.a", "Q", "Z", "Q.x"),
            ("P.a", "Q", "Z", "Q.x"),
            ("#EDGE", "S_T", "Z", "Q.x"),
            ("R.a", "Q", "Y", "Q.y"),
            ("P.a", "Q", "Y", "Q.y"),
            ("#EDGE", "U_V_W", "X", "Q.w"),
            ("P.a", "Q", "X", "Q.w"),
        ] {
            witnesses
                .add(
                    left.as_bytes(),
                    input.as_bytes(),
                    right1.as_bytes(),
                    &[outcome.as_bytes().to_vec()],
                )
                .expect("few labels");
        }
        let mut tokens = tokens(&[]);
        witnesses.solve(&mut tokens);
        for (left, input, cost, path) in [
            ("Q.x", "Z", 2, vec!["S_T"]),
            ("Q.y", "Y", 2, vec!["P", "Q"]),
            ("Q.w", "X", 2, vec!["P", "Q"]),
        ] {
            let (found, labels) = witnesses
                .prefix(left.as_bytes(), input.as_bytes())
                .expect("a path");
            let labels: Vec<String> = labels
                .into_iter()
                .map(|label| String::from_utf8(label).expect("ASCII"))
                .collect();
            assert_eq!(
                (found, labels),
                (cost, path.into_iter().map(str::to_owned).collect()),
                "{left}"
            );
        }
    }

    /// A label's letters: none for the edge, `#NA` and `*`, one for a boundary and for a class with no members, a ligature's components, and a class's fewest.
    #[test]
    fn a_label_spells_its_letters() {
        let mut tokens = tokens(&[("#Cab", &["qsDay_qsUtter.full", "qsTea"]), ("#Cnone", &[])]);
        for (label, letters) in [
            ("#EDGE", 0),
            ("#NA", 0),
            ("*", 0),
            ("space", 1),
            ("uni200C", 1),
            ("qsTea.half.en-y5", 1),
            ("qsDay_qsUtter.full.ex-y5", 2),
            ("qsA_qsB_qsC", 3),
            ("#Cab", 1),
            ("#Cnone", 1),
            ("#Cundefined", 1),
        ] {
            assert_eq!(tokens.letters(label.as_bytes()), letters, "{label}");
        }
    }

    /// A head line's deep classes are read for themselves alone, and a line without them has none; one that names a key twice is refused.
    #[test]
    fn a_head_line_gives_its_deep_classes() {
        let line = b"# ams-windows/3\t{\"config\":\"default\",\"cells\":[[1,2]],\"deep_classes\":[[\"#Cab\",[\"a\",\"b\"]]]}\n";
        let classes = class_map(line).expect("a head line");
        assert_eq!(classes.len(), 1);
        assert!(classes[b"#Cab".as_slice()].contains(b"b".as_slice()));
        assert!(
            class_map(b"# ams-windows/3\t{\"config\":\"x\",\"deep_classes\":null}\n")
                .expect("no classes")
                .is_empty()
        );
        assert!(class_map(b"# ams-windows/3\t{\"config\":\"x\",\"config\":\"y\"}\n").is_err());
        assert!(class_map(b"# ams-windows/3\t{\"deep_classes\":{\"#C\":[]}}\n").is_err());
    }
}
