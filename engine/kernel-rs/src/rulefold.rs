//! One input's ordered rules. This order is the order of the shipped GSUB rules, so an ordering mistake changes no count and shows only in `settlement-<config>.tsv` and `Senior.fea`. No other code states the ordering, so this module is its specification, including which sample row gives a rule its provenance and which error is reported first.
//!
//! Within one (input, backtrack) group, the boundary-outcome rule comes first. Its lookahead class names `uni200C` beside the other boundary glyphs, so a shaper that skips a ZWNJ a class does not name, as HarfBuzz does, matches the ZWNJ there as the boundary it is. No rule matches across a ZWNJ whatever the order: the ZWNJ lock leaves no rune raw after one, and no class names a lock output. The letter rules follow, and the group's fallback comes last. The fallback has no lookahead, so it catches the run edge, which no positive lookahead class can match. Inside a first-slot block whose outcome depends on later slots, the same order repeats one slot further on: the second-slot boundary rule, then the third- and fourth-slot bundles (which repeat it again), then the two-slot rules, then the block's fallback. So within a block, every deeper rule precedes every shallower one, and a rule constrains a slot only when it also constrains every slot before it, with the boundary class only in its last constrained slot. A slot that an own row leaves open and an imported row carries has no boundary rule: the block's fallback answers the open row, and with it every boundary there. A letter rule under such a slot names every slot its imported rows carry, unless its outcome is the open row's. An identity outcome becomes an identity guard when the nearest fallback that encloses its rows and ignores its slot has another outcome; with none, the rule is left out and its rows fall through. Across groups, the committed blocks come first, then the default block.
//!
//! A record that names one kind of boundary (`is: namer-dot`, or a `word:`, since a namer dot breaks no word) settles the boundaries apart. No class can name the edge of the text, so the rules without a class at the slot, the default block's at the left and the fallbacks at a lookahead slot, are the edge's. In a lookahead slot the boundary rule becomes one rule for each run of boundary glyphs with one outcome ([`Emission::boundary_rules`]), and at the left the boundary glyphs that settle apart from the edge make committed blocks. Where no record of the letter tells the boundaries on its left apart, their rows can part only by the loss of one, and the fold refuses them. Each of those classes names `uni200C` too, so a shaper that skips a ZWNJ a class does not name reads the ZWNJ there. A slot no row brings to the edge, as the slot after an exit that is taken only before a namer dot, has no fallback.
//!
//! A committed group's rows that fall through every rule of the group reach the default block's rules. A group without a fallback that has such a row the default rules would answer wrongly ends with an identity catch-all over its backtrack. Every row that falls through such a group settles to the input itself, because every other outcome has a rule within the group, so the catch-all answers all of them. A configuration's own rows never need it, since the fold's replay would fail on the wrong answer; the rows a configuration imports ([`crate::crossconfig`]) can.
//!
//! The rows are the configuration's own ([`crate::fold::LabelRows`]) or its own merged with the rows it imports ([`crate::fold::MergedRows`]). An imported row never decides a rule's provenance or joint flag while an own row of any left in its block, under the same prefix, can. A block's rules are read from its representative left, its first left with an own row; where the representative has only an imported row for a key, the first other left of the block with an own row for that key lends it; and each sample row is the first own row of its span. The replay reduction keeps the representative and every left that lent a row, so an own row reaches every rule one can. On a configuration that imports nothing, every one of these choices is the first in key order.
//!
//! Two facts make this cheaper than a direct implementation without changing any result. The rows arrive in `table.Window.key` order, so each left's rows are contiguous and already in `(r1, r2, r3, r4)` order, and a prefix range is a binary search. A signature is a sorted, deduplicated vector, which compares like a set and can also be hashed and ordered.

use std::cmp::Ordering;
use std::hash::Hash;
use std::rc::Rc;

use crate::fixpoint::EDGE_LABEL;
use crate::fold::{BOUNDARY_LOOKAHEAD_CLASS, NA_LABEL, RowSource, Rule, ZWNJ_LABEL, boundaryish};
use crate::hash::{HashMap, HashSet};
use crate::stream::{python_repr, python_tuple};

/// What one input's fold produced: its ordered rules, how many of them are identity guards, and the lefts a first-match replay must try to reach every rule (each committed block's representative and every left that lent it a row, and every left of the default block).
pub struct RuleFold {
    pub rules: Vec<Rule>,
    pub identity_guards: i64,
    pub replay_lefts: HashSet<Rc<str>>,
}

/// A list of blocks, each a sorted list of labels that share a signature.
type Blocks = Vec<Vec<Rc<str>>>;

/// A signature: for each present row, the other slots' labels and the outcome they settle to. The left grouping uses five coordinates (the four right slots and the outcome), and every deeper grouping uses four (the three other right slots and the outcome).
type Signature<const N: usize> = Vec<[Rc<str>; N]>;

/// Sorts and deduplicates a signature, so two signatures with the same members are equal.
fn canonical<const N: usize>(mut members: Signature<N>) -> Signature<N> {
    members.sort();
    members.dedup();
    members
}

/// Groups the values by signature, sorts each group's members, and sorts the groups. Callers build signatures from present rows only, not from the full product of the other slots' labels. Every value in one grouping has the same product, so equal sparse signatures mean equal sets of missing keys, and grouping by the sparse signature gives the same partition as grouping by the full product with missing entries as `None`. The sparse form costs O(rows) instead of O(label product). Deep-class tokens are valid signature coordinates because class ids are content-addressed by member set, so equal tokens mean equal member sets.
fn signature_blocks<K: Eq + Hash>(
    values: &[Rc<str>],
    mut signature_of: impl FnMut(&Rc<str>) -> K,
) -> Blocks {
    let mut groups: HashMap<K, Vec<Rc<str>>> = HashMap::default();
    for value in values {
        groups
            .entry(signature_of(value))
            .or_default()
            .push(Rc::clone(value));
    }
    let mut blocks: Blocks = groups
        .into_values()
        .map(|mut members| {
            members.sort();
            members
        })
        .collect();
    blocks.sort();
    blocks
}

/// Compares a key's leading labels with `prefix`. Every lookup and range search in a group uses this comparison.
fn compare(held: &[Rc<str>; 4], prefix: &[&Rc<str>]) -> Ordering {
    for (position, wanted) in prefix.iter().enumerate() {
        let order = Ord::cmp(&held[position], *wanted);
        if order != Ordering::Equal {
            return order;
        }
    }
    Ordering::Equal
}

/// One block's rows as the group logic reads them: for each of its representative left's rows, its four right labels and the index in the input's slice of the row that stands for it, sorted by the labels.
struct GroupRows<R: RowSource> {
    rows: R,
    keys: Vec<([Rc<str>; 4], usize)>,
}

/// The four right labels of row `row`.
fn right_labels<R: RowSource>(rows: &R, row: usize) -> [Rc<str>; 4] {
    [
        Rc::clone(rows.right1(row)),
        Rc::clone(rows.right2(row)),
        Rc::clone(rows.right3(row)),
        Rc::clone(rows.right4(row)),
    ]
}

/// The row of `span`, one left's rows in `(r1, r2, r3, r4)` order, whose right labels are `key`.
fn find_in<R: RowSource>(rows: &R, span: (usize, usize), key: &[Rc<str>; 4]) -> Option<usize> {
    let wanted: Vec<&Rc<str>> = key.iter().collect();
    let (mut low, mut high) = span;
    while low < high {
        let mid = low + (high - low) / 2;
        match compare(&right_labels(rows, mid), &wanted) {
            Ordering::Less => low = mid + 1,
            Ordering::Greater => high = mid,
            Ordering::Equal => return Some(mid),
        }
    }
    None
}

impl<R: RowSource> GroupRows<R> {
    /// The rows of one block of lefts, read from its representative's rows `span`, which the key order leaves contiguous and in `(r1, r2, r3, r4)` order. Every left of a block has the same keys, so where the representative has only an imported row for a key, the first other left (`others`, in block order) with an own row for that key lends it instead.
    fn of(rows: R, span: (usize, usize), others: &[(usize, usize)]) -> Self {
        let keys = (span.0..span.1)
            .map(|row| {
                let key = right_labels(&rows, row);
                let standing = if rows.own(row) {
                    row
                } else {
                    others
                        .iter()
                        .find_map(|other| find_in(&rows, *other, &key).filter(|at| rows.own(*at)))
                        .unwrap_or(row)
                };
                (key, standing)
            })
            .collect();
        Self { rows, keys }
    }

    /// The lefts other than the representative (`span`) that lend one of their own rows.
    fn lenders(&self, span: (usize, usize)) -> impl Iterator<Item = Rc<str>> + '_ {
        self.keys
            .iter()
            .filter(move |(_, row)| !(span.0..span.1).contains(row))
            .map(|(_, row)| Rc::clone(self.rows.left(*row)))
    }

    /// The row with these four right labels, if there is one.
    fn at(&self, key: [&Rc<str>; 4]) -> Option<usize> {
        self.keys
            .binary_search_by(|(held, _)| compare(held, &key))
            .ok()
            .map(|position| self.keys[position].1)
    }

    /// The half-open range of rows whose first labels are `prefix`, which the sort leaves contiguous.
    fn under(&self, prefix: &[&Rc<str>]) -> (usize, usize) {
        let start = self
            .keys
            .partition_point(|(held, _)| compare(held, prefix) == Ordering::Less);
        let end = start
            + self.keys[start..]
                .partition_point(|(held, _)| compare(held, prefix) == Ordering::Equal);
        (start, end)
    }

    /// The row a rule over the keys in `span` takes its provenance and joint flag from: the first own row, or the first row when every row in the span is imported.
    fn sample(&self, span: (usize, usize)) -> usize {
        self.keys[span.0..span.1]
            .iter()
            .map(|(_, row)| *row)
            .find(|row| self.rows.own(*row))
            .unwrap_or(self.keys[span.0].1)
    }

    /// The distinct labels one slot takes over a prefix range, sorted.
    fn slot_values(&self, span: (usize, usize), slot: usize) -> Vec<Rc<str>> {
        let mut values: Vec<Rc<str>> = self.keys[span.0..span.1]
            .iter()
            .map(|(held, _)| Rc::clone(&held[slot]))
            .collect();
        values.sort();
        values.dedup();
        values
    }

    /// The one outcome the rows under `prefix` settle to, or `None` when they settle to several or there are none.
    fn uniform(&self, prefix: &[&Rc<str>]) -> Option<Rc<str>> {
        let span = self.under(prefix);
        let mut outcomes = self.keys[span.0..span.1]
            .iter()
            .map(|(_, row)| self.rows.outcome(*row));
        let first = outcomes.next()?;
        outcomes
            .all(|outcome| outcome == first)
            .then(|| Rc::clone(first))
    }

    /// Whether the rows under `prefix`, which settle alike, need a rule that names a later slot too. They do when a row that leaves open a slot `prefix` carries settles to another outcome: that row stands for every continuation its configuration spells, so a rule over `prefix` alone would answer windows that are the open row's. They do not when one of them leaves the next slot open, since it stands for every continuation of `prefix`.
    fn needs_a_later_slot(&self, prefix: &[&Rc<str>]) -> bool {
        let na: Rc<str> = Rc::from(NA_LABEL);
        let open_after = |carried: usize| {
            let mut key = [&na; 4];
            key[..carried].copy_from_slice(&prefix[..carried]);
            self.at(key)
        };
        if open_after(prefix.len()).is_some() {
            return false;
        }
        let first = self.keys[self.under(prefix).0].1;
        (1..prefix.len())
            .rev()
            .find_map(open_after)
            .is_some_and(|open| self.rows.outcome(open) != self.rows.outcome(first))
    }
}

/// Whether `rule`'s five slots admit a window's left and four right labels.
fn admits(rule: &Rule, labels: [&str; 5]) -> bool {
    [
        &rule.backtrack,
        &rule.look1,
        &rule.look2,
        &rule.look3,
        &rule.look4,
    ]
    .iter()
    .zip(labels)
    .all(|(slot, label)| {
        slot.as_ref()
            .is_none_or(|members| members.iter().any(|member| &**member == label))
    })
}

/// The outcome of the first of `rules` that admits row `row` of `rows`, or `None` when none does.
fn first_outcome<'r, R: RowSource>(rules: &'r [Rule], rows: &R, row: usize) -> Option<&'r Rc<str>> {
    let labels = [
        &**rows.left(row),
        &**rows.right1(row),
        &**rows.right2(row),
        &**rows.right3(row),
        &**rows.right4(row),
    ];
    rules
        .iter()
        .find(|rule| admits(rule, labels))
        .map(|rule| &rule.outcome)
}

/// Folds one input's rows into its ordered rules. `rows` is the input's slice of the label-grain stream, the configuration's own rows or those merged with the rows it imports. `told_apart` says whether the spec lets the input settle one way after one kind of boundary and another way after another ([`crate::index::SpecIndex::tells_left_boundaries_apart`]), and is asked only where the rows do.
pub fn rules_for_input<R: RowSource>(
    input_glyph: &Rc<str>,
    rows: &R,
    told_apart: impl FnOnce() -> bool,
) -> Result<RuleFold, String> {
    let boundary_class: Vec<Rc<str>> = BOUNDARY_LOOKAHEAD_CLASS
        .iter()
        .map(|label| Rc::from(*label))
        .collect();

    // The rows of one input are in key order, so each left's rows are one contiguous run and the runs arrive sorted by left.
    let mut spans: Vec<(Rc<str>, (usize, usize))> = Vec::new();
    let mut start = 0;
    while start < rows.len() {
        let mut end = start + 1;
        while end < rows.len() && rows.left(end) == rows.left(start) {
            end += 1;
        }
        spans.push((Rc::clone(rows.left(start)), (start, end)));
        start = end;
    }
    let by_left: HashMap<Rc<str>, (usize, usize)> = spans.iter().cloned().collect();
    let lefts: Vec<Rc<str>> = spans.iter().map(|(left, _)| Rc::clone(left)).collect();

    let mut left_signatures: HashMap<Rc<str>, Signature<5>> = HashMap::default();
    for (left, span) in &spans {
        left_signatures.insert(
            Rc::clone(left),
            canonical(
                (span.0..span.1)
                    .map(|row| {
                        [
                            Rc::clone(rows.right1(row)),
                            Rc::clone(rows.right2(row)),
                            Rc::clone(rows.right3(row)),
                            Rc::clone(rows.right4(row)),
                            Rc::clone(rows.outcome(row)),
                        ]
                    })
                    .collect(),
            ),
        );
    }
    let left_blocks = signature_blocks(&lefts, |left| {
        left_signatures
            .remove(left)
            .expect("every left of this input has a signature")
    });
    let (mut default_blocks, mut committed_blocks): (Blocks, Blocks) = left_blocks
        .into_iter()
        .partition(|block| block.iter().any(|left| boundaryish(left)));
    // The rules without a backtrack answer the edge of the text, which no class can name, so the default block is the one that holds it. The other boundary lefts that settle apart from it are committed blocks.
    if default_blocks.len() > 1 {
        let cause = if by_left.contains_key(ZWNJ_LABEL) {
            Some("a letter after a ZWNJ has a label of its own")
        } else if !told_apart() {
            Some("no record of the letter tells one kind of boundary on its left from another")
        } else {
            None
        };
        if let Some(cause) = cause {
            return Err(format!(
                "{input_glyph}: boundary left contexts split across outcome blocks: {} — {cause}, so the fault is in the crate's listing of the rows, not in the rune files",
                block_list(&default_blocks)
            ));
        }
        let (edge, apart) = default_blocks
            .into_iter()
            .partition(|block| block.iter().any(|left| **left == *EDGE_LABEL));
        default_blocks = edge;
        committed_blocks.extend(apart);
    }
    let block_rows = |block: &[Rc<str>]| -> (Rc<str>, GroupRows<R>) {
        let owned = block.iter().find(|left| {
            let (start, end) = by_left[*left];
            (start..end).any(|row| rows.own(row))
        });
        let left = Rc::clone(owned.unwrap_or(&block[0]));
        let others: Vec<(usize, usize)> = block
            .iter()
            .filter(|member| **member != left)
            .map(|member| by_left[member])
            .collect();
        let group = GroupRows::of(*rows, by_left[&left], &others);
        (left, group)
    };

    let mut state = Emission {
        input_glyph: Rc::clone(input_glyph),
        boundary_class,
        identity_guards: 0,
    };
    let mut replay_lefts: HashSet<Rc<str>> = HashSet::default();
    let mut groups: Vec<(Vec<Rule>, Vec<usize>)> = Vec::new();
    let backtracks: Vec<Vec<Rc<str>>> = committed_blocks
        .iter()
        .map(|block| backtrack_of(block))
        .collect();
    for (block, backtrack) in committed_blocks.iter().zip(&backtracks) {
        let (left, group) = block_rows(block);
        let (start, end) = by_left[&left];
        replay_lefts.extend(group.lenders((start, end)));
        replay_lefts.insert(left);
        let mut rules: Vec<Rule> = Vec::new();
        let has_fallback = state.emit_group(&group, Some(backtrack), &mut rules)?;
        let open: Vec<usize> = if !has_fallback && (start..end).any(|row| !rows.own(row)) {
            group.keys.iter().map(|(_, row)| *row).collect()
        } else {
            Vec::new()
        };
        groups.push((rules, open));
    }
    let mut default_rules: Vec<Rule> = Vec::new();
    for block in &default_blocks {
        let (_left, group) = block_rows(block);
        state.emit_group(&group, None, &mut default_rules)?;
        replay_lefts.extend(block.iter().cloned());
    }

    let mut committed_rules: Vec<Rule> = Vec::new();
    for (backtrack, (mut rules, open)) in backtracks.into_iter().zip(groups) {
        let stranded = open.into_iter().find(|&row| {
            first_outcome(&rules, rows, row).is_none()
                && first_outcome(&default_rules, rows, row).unwrap_or(input_glyph)
                    != rows.outcome(row)
        });
        if let Some(row) = stranded {
            let mut provenance = rows.provenance(row).to_vec();
            provenance.push("identity catch-all".to_owned());
            state.identity_guards += 1;
            rules.push(Rule {
                input_glyph: Rc::clone(input_glyph),
                backtrack: Some(backtrack),
                look1: None,
                look2: None,
                look3: None,
                look4: None,
                outcome: Rc::clone(input_glyph),
                provenance,
                joint: false,
            });
        }
        committed_rules.append(&mut rules);
    }

    // No rule here guards a ZWNJ before the input. The ZWNJ lock replaces every rune after a ZWNJ with its lock output, whose rows are enumerated under the output's own input label with the ZWNJ as their only left, so a raw input's rules never meet a ZWNJ before it and a lock output's rules are the default block alone, with no backtrack class.
    committed_rules.extend(default_rules);
    Ok(RuleFold {
        rules: committed_rules,
        identity_guards: state.identity_guards,
        replay_lefts,
    })
}

/// The per-input state `emit_group` mutates: the input every rule names, the boundary class every boundary rule carries, and the running identity-guard count.
struct Emission {
    input_glyph: Rc<str>,
    boundary_class: Vec<Rc<str>>,
    identity_guards: i64,
}

impl Emission {
    fn rule<R: RowSource>(
        &self,
        backtrack: Option<&Vec<Rc<str>>>,
        looks: [Option<&Vec<Rc<str>>>; 4],
        outcome: &Rc<str>,
        rows: &R,
        sample: usize,
        joint: bool,
    ) -> Rule {
        Rule {
            input_glyph: Rc::clone(&self.input_glyph),
            backtrack: backtrack.cloned(),
            look1: looks[0].cloned(),
            look2: looks[1].cloned(),
            look3: looks[2].cloned(),
            look4: looks[3].cloned(),
            outcome: Rc::clone(outcome),
            provenance: rows.provenance(sample).to_vec(),
            joint,
        }
    }

    /// Whether a fallback with this outcome encloses rows that a dropped identity rule would leave to it, so the identity rule has to stay as a guard.
    fn guarded_by(&self, nearest: Option<&Rc<str>>) -> bool {
        nearest.is_some_and(|outcome| *outcome != self.input_glyph)
    }

    /// The outcome of the fallback a boundary block at some slot emits, which encloses every deeper rule of its prefix: its own outcome when that is not the input, the input when an enclosing fallback with another outcome makes the block keep identity rules, and otherwise the enclosing fallback's outcome. `boundary` is the block's uniform outcome, `None` when the prefix has no uniform boundary block.
    fn nearest_after(
        &self,
        boundary: Option<Rc<str>>,
        enclosing: Option<&Rc<str>>,
    ) -> Option<Rc<str>> {
        match boundary {
            Some(outcome) if outcome != self.input_glyph => Some(outcome),
            Some(outcome) if self.guarded_by(enclosing) => Some(outcome),
            _ => enclosing.cloned(),
        }
    }

    /// The rules that answer the boundary glyphs at one slot, written ahead of every letter rule there. `before` holds the letter classes of the slots in front of it and `prefix` the first label of each. Every glyph of `apart` has the outcome of its own row, and the other boundary glyphs that `sample` stands for, the row of the block that holds the edge, have that row's. `guarded` says whether a fallback that gives another outcome than the input answers what no rule here does. `joint` is the rules' joint flag, or `None` to take each rule's from its row.
    ///
    /// The glyphs are taken in the order of the boundary class, and each run of them with one outcome is one rule, whose class also names every glyph before the run. The rules of those come first, so the class answers the run alone, and it always names `uni200C`: HarfBuzz would skip a ZWNJ at a slot whose class does not name it. A glyph no row carries in this slot has no outcome and joins the run beside it. Where the boundaries settle alike, that is one rule over the whole class.
    #[allow(clippy::too_many_arguments)]
    fn boundary_rules<R: RowSource>(
        &mut self,
        group: &GroupRows<R>,
        backtrack: Option<&Vec<Rc<str>>>,
        prefix: &[&Rc<str>],
        before: &[&Vec<Rc<str>>],
        sample: Option<usize>,
        apart: &[Rc<str>],
        guarded: bool,
        joint: Option<bool>,
    ) -> Vec<Rule> {
        let rows = &group.rows;
        let na: Rc<str> = Rc::from(NA_LABEL);
        let mut runs: Vec<(usize, usize)> = Vec::new();
        for (position, glyph) in self.boundary_class.iter().enumerate() {
            let mut key = [&na; 4];
            key[..prefix.len()].copy_from_slice(prefix);
            key[prefix.len()] = glyph;
            let row = match group.at(key) {
                Some(row) if apart.contains(glyph) => Some(row),
                Some(_) => sample,
                None => None,
            };
            let Some(row) = row else {
                if let Some((end, _)) = runs.last_mut() {
                    *end = position + 1;
                }
                continue;
            };
            match runs.last_mut() {
                Some((end, held)) if rows.outcome(*held) == rows.outcome(row) => {
                    *end = position + 1
                }
                _ => runs.push((position + 1, row)),
            }
        }
        if !guarded {
            while runs
                .last()
                .is_some_and(|(_, row)| *rows.outcome(*row) == self.input_glyph)
            {
                runs.pop();
            }
        }
        runs.into_iter()
            .map(|(end, row)| {
                let outcome = Rc::clone(rows.outcome(row));
                if outcome == self.input_glyph {
                    self.identity_guards += 1;
                }
                let class = self.boundary_class[..end].to_vec();
                let mut looks: [Option<&Vec<Rc<str>>>; 4] = [None; 4];
                for (look, letters) in looks.iter_mut().zip(before) {
                    *look = Some(letters);
                }
                looks[before.len()] = Some(&class);
                let joint = joint.unwrap_or_else(|| rows.joint(row));
                self.rule(backtrack, looks, &outcome, rows, row, joint)
            })
            .collect()
    }

    /// One left block's rules, appended in emission order, and whether the block emitted a group fallback. `backtrack` is the block itself for a committed block and `None` for the default one.
    fn emit_group<R: RowSource>(
        &mut self,
        group: &GroupRows<R>,
        backtrack: Option<&Vec<Rc<str>>>,
        out: &mut Vec<Rule>,
    ) -> Result<bool, String> {
        let rows = &group.rows;
        let whole = (0usize, group.keys.len());
        let group_r1s = group.slot_values(whole, 0);

        let mut r1_signatures: HashMap<Rc<str>, Signature<4>> = HashMap::default();
        for (key, row) in &group.keys {
            r1_signatures.entry(Rc::clone(&key[0])).or_default().push([
                Rc::clone(&key[1]),
                Rc::clone(&key[2]),
                Rc::clone(&key[3]),
                Rc::clone(rows.outcome(*row)),
            ]);
        }
        let r1_blocks = signature_blocks(&group_r1s, |r1| {
            canonical(r1_signatures.remove(r1).unwrap_or_default())
        });
        let (r1_blocks, r1_apart) = boundaries_together(r1_blocks);

        let boundary_block = r1_blocks
            .iter()
            .find(|block| block.iter().any(|label| boundaryish(label)));
        let mut fallback_outcome = Rc::clone(&self.input_glyph);
        let mut boundary_row: Option<usize> = None;
        let mut fallback_rules: Vec<Rule> = Vec::new();
        if let Some(block) = boundary_block {
            let na: Rc<str> = Rc::from(NA_LABEL);
            let sampled: Vec<usize> = block
                .iter()
                .filter_map(|r1| group.at([r1, &na, &na, &na]))
                .collect();
            let mut outcomes: Vec<&str> = sampled.iter().map(|row| &**rows.outcome(*row)).collect();
            outcomes.sort_unstable();
            outcomes.dedup();
            if outcomes.len() != 1 {
                return Err(format!(
                    "{}: boundary lookaheads disagree: {}",
                    self.input_glyph,
                    python_set(&outcomes)
                ));
            }
            let sample = sampled
                .iter()
                .copied()
                .find(|row| rows.own(*row))
                .unwrap_or(sampled[0]);
            fallback_outcome = Rc::clone(rows.outcome(sample));
            boundary_row = Some(sample);
            if fallback_outcome != self.input_glyph {
                let joint = rows.joint(sample);
                fallback_rules.push(self.rule(
                    backtrack,
                    [None, None, None, None],
                    &fallback_outcome,
                    rows,
                    sample,
                    joint,
                ));
            }
        }
        let boundary_rules = self.boundary_rules(
            group,
            backtrack,
            &[],
            &[],
            boundary_row,
            &r1_apart,
            !fallback_rules.is_empty(),
            None,
        );
        let group_nearest: Option<Rc<str>> =
            (!fallback_rules.is_empty()).then(|| Rc::clone(&fallback_outcome));

        let mut letter_rules: Vec<Rule> = Vec::new();
        for r1_block in &r1_blocks {
            if Some(r1_block) == boundary_block {
                continue;
            }
            let letters = letters_of(r1_block);
            if letters.len() != r1_block.len() {
                return Err(format!(
                    "{}: mixed letter/boundary lookahead block {}",
                    self.input_glyph,
                    label_tuple(r1_block)
                ));
            }
            let r1_span = group.under(&[&r1_block[0]]);
            let block_r2s = group.slot_values(r1_span, 1);
            let r1_members: HashSet<&Rc<str>> = r1_block.iter().collect();

            let mut r2_signatures: HashMap<Rc<str>, Signature<4>> = HashMap::default();
            let mut distinct_outcomes: Vec<&str> = Vec::new();
            let mut own_joint = false;
            let mut any_own = false;
            let mut imported_joint = false;
            for (key, row) in &group.keys {
                if !r1_members.contains(&key[0]) {
                    continue;
                }
                r2_signatures.entry(Rc::clone(&key[1])).or_default().push([
                    Rc::clone(&key[0]),
                    Rc::clone(&key[2]),
                    Rc::clone(&key[3]),
                    Rc::clone(rows.outcome(*row)),
                ]);
                distinct_outcomes.push(rows.outcome(*row));
                if rows.own(*row) {
                    any_own = true;
                    own_joint |= rows.joint(*row);
                } else {
                    imported_joint |= rows.joint(*row);
                }
            }
            let block_joint = if any_own { own_joint } else { imported_joint };
            distinct_outcomes.sort_unstable();
            distinct_outcomes.dedup();
            let r2_blocks = signature_blocks(&block_r2s, |r2| {
                canonical(r2_signatures.remove(r2).unwrap_or_default())
            });
            let (r2_blocks, r2_apart) = boundaries_together(r2_blocks);

            if distinct_outcomes.len() == 1 {
                let sample = group.sample(r1_span);
                let out_label = Rc::clone(rows.outcome(sample));
                if out_label == fallback_outcome {
                    continue;
                }
                if out_label == self.input_glyph {
                    if fallback_outcome != self.input_glyph {
                        self.identity_guards += 1;
                        letter_rules.push(self.rule(
                            backtrack,
                            [Some(&letters), None, None, None],
                            &out_label,
                            rows,
                            sample,
                            block_joint,
                        ));
                    }
                    continue;
                }
                letter_rules.push(self.rule(
                    backtrack,
                    [Some(&letters), None, None, None],
                    &out_label,
                    rows,
                    sample,
                    block_joint,
                ));
                continue;
            }

            // The outcome depends on a later lookahead slot. The module doc gives the order the split repeats at each depth.
            let r2_boundary = r2_blocks
                .iter()
                .find(|block| block.iter().any(|label| boundaryish(label)))
                .and_then(|block| group.uniform(&[&r1_block[0], &block[0]]));
            let slot_nearest = self.nearest_after(r2_boundary, group_nearest.as_ref());
            let mut slot_fallback: Option<Rule> = None;
            let mut boundary_slot_row: Option<usize> = None;
            let mut deep_rules: Vec<Rule> = Vec::new();
            let mut two_slot_rules: Vec<Rule> = Vec::new();
            for r2_block in &r2_blocks {
                let r2_letters = letters_of(r2_block);
                let r2_span = group.under(&[&r1_block[0], &r2_block[0]]);
                let block_r3s = group.slot_values(r2_span, 2);
                let mut block_outcomes: Vec<&str> = group.keys[r2_span.0..r2_span.1]
                    .iter()
                    .map(|(_, row)| &**rows.outcome(*row))
                    .collect();
                block_outcomes.sort_unstable();
                block_outcomes.dedup();
                if block_outcomes.len() == 1
                    && !group.needs_a_later_slot(&[&r1_block[0], &r2_block[0]])
                {
                    let sample = group.sample(r2_span);
                    let out_label = Rc::clone(rows.outcome(sample));
                    if r2_block.iter().any(|label| boundaryish(label)) {
                        if r2_letters.len() + count_boundaryish(r2_block) != r2_block.len() {
                            return Err(format!(
                                "{}: unexpected labels in r2 block {}",
                                self.input_glyph,
                                label_tuple(r2_block)
                            ));
                        }
                        if names_a_boundary(r2_block) {
                            boundary_slot_row = Some(sample);
                        }
                        if out_label != self.input_glyph || self.guarded_by(group_nearest.as_ref())
                        {
                            if out_label == self.input_glyph {
                                self.identity_guards += 1;
                            }
                            slot_fallback = Some(self.rule(
                                backtrack,
                                [Some(&letters), None, None, None],
                                &out_label,
                                rows,
                                sample,
                                block_joint,
                            ));
                        }
                        continue;
                    }
                    two_slot_rules.push(self.rule(
                        backtrack,
                        [Some(&letters), Some(&r2_letters), None, None],
                        &out_label,
                        rows,
                        sample,
                        block_joint,
                    ));
                    continue;
                }
                if r2_block.iter().any(|label| boundaryish(label)) {
                    return Err(format!(
                        "{}: boundary second-slot block {} splits by the third slot",
                        self.input_glyph,
                        label_tuple(r2_block)
                    ));
                }
                let r2_members: HashSet<&Rc<str>> = r2_block.iter().collect();
                let mut r3_signatures: HashMap<Rc<str>, Signature<4>> = HashMap::default();
                for (key, row) in &group.keys {
                    if !r1_members.contains(&key[0]) || !r2_members.contains(&key[1]) {
                        continue;
                    }
                    r3_signatures.entry(Rc::clone(&key[2])).or_default().push([
                        Rc::clone(&key[0]),
                        Rc::clone(&key[1]),
                        Rc::clone(&key[3]),
                        Rc::clone(rows.outcome(*row)),
                    ]);
                }
                let r3_blocks = signature_blocks(&block_r3s, |r3| {
                    canonical(r3_signatures.remove(r3).unwrap_or_default())
                });
                let (r3_blocks, r3_apart) = boundaries_together(r3_blocks);
                let r3_boundary = r3_blocks
                    .iter()
                    .find(|block| block.iter().any(|label| boundaryish(label)))
                    .and_then(|block| group.uniform(&[&r1_block[0], &r2_block[0], &block[0]]));
                let slot3_nearest = self.nearest_after(r3_boundary, slot_nearest.as_ref());
                let mut slot3_fallback: Option<Rule> = None;
                let mut boundary_slot3_row: Option<usize> = None;
                let mut three_slot_rules: Vec<Rule> = Vec::new();
                for r3_block in &r3_blocks {
                    let r3_letters = letters_of(r3_block);
                    let r3_span = group.under(&[&r1_block[0], &r2_block[0], &r3_block[0]]);
                    let block_r4s = group.slot_values(r3_span, 3);
                    let mut block4_outcomes: Vec<&str> = block_r4s
                        .iter()
                        .map(|r4| {
                            let row = group
                                .at([&r1_block[0], &r2_block[0], &r3_block[0], r4])
                                .expect("a fourth label taken from this prefix names a row");
                            &**rows.outcome(row)
                        })
                        .collect();
                    block4_outcomes.sort_unstable();
                    block4_outcomes.dedup();
                    if block4_outcomes.len() == 1
                        && !group.needs_a_later_slot(&[&r1_block[0], &r2_block[0], &r3_block[0]])
                    {
                        let sample = group.sample(r3_span);
                        let out_label = Rc::clone(rows.outcome(sample));
                        if r3_block.iter().any(|label| boundaryish(label)) {
                            if r3_letters.len() + count_boundaryish(r3_block) != r3_block.len() {
                                return Err(format!(
                                    "{}: unexpected labels in r3 block {}",
                                    self.input_glyph,
                                    label_tuple(r3_block)
                                ));
                            }
                            if names_a_boundary(r3_block) {
                                boundary_slot3_row = Some(sample);
                            }
                            if out_label != self.input_glyph
                                || self.guarded_by(slot_nearest.as_ref())
                            {
                                if out_label == self.input_glyph {
                                    self.identity_guards += 1;
                                }
                                slot3_fallback = Some(self.rule(
                                    backtrack,
                                    [Some(&letters), Some(&r2_letters), None, None],
                                    &out_label,
                                    rows,
                                    sample,
                                    block_joint,
                                ));
                            }
                            continue;
                        }
                        three_slot_rules.push(self.rule(
                            backtrack,
                            [Some(&letters), Some(&r2_letters), Some(&r3_letters), None],
                            &out_label,
                            rows,
                            sample,
                            block_joint,
                        ));
                        continue;
                    }
                    if r3_block.iter().any(|label| boundaryish(label)) {
                        return Err(format!(
                            "{}: boundary third-slot block {} splits by the fourth slot",
                            self.input_glyph,
                            label_tuple(r3_block)
                        ));
                    }
                    let r3_members: HashSet<&Rc<str>> = r3_block.iter().collect();
                    let mut r4_signatures: HashMap<Rc<str>, Signature<4>> = HashMap::default();
                    for (key, row) in &group.keys {
                        if !r1_members.contains(&key[0])
                            || !r2_members.contains(&key[1])
                            || !r3_members.contains(&key[2])
                        {
                            continue;
                        }
                        r4_signatures.entry(Rc::clone(&key[3])).or_default().push([
                            Rc::clone(&key[0]),
                            Rc::clone(&key[1]),
                            Rc::clone(&key[2]),
                            Rc::clone(rows.outcome(*row)),
                        ]);
                    }
                    let r4_blocks = signature_blocks(&block_r4s, |r4| {
                        canonical(r4_signatures.remove(r4).unwrap_or_default())
                    });
                    let (r4_blocks, r4_apart) = boundaries_together(r4_blocks);
                    let r4_boundary = r4_blocks
                        .iter()
                        .find(|block| block.iter().any(|label| boundaryish(label)))
                        .and_then(|block| {
                            group.uniform(&[&r1_block[0], &r2_block[0], &r3_block[0], &block[0]])
                        });
                    let slot4_nearest = self.nearest_after(r4_boundary, slot3_nearest.as_ref());
                    let mut slot4_fallback: Option<Rule> = None;
                    let mut boundary_slot4_row: Option<usize> = None;
                    let mut four_slot_rules: Vec<Rule> = Vec::new();
                    for r4_block in &r4_blocks {
                        let sample = group
                            .at([&r1_block[0], &r2_block[0], &r3_block[0], &r4_block[0]])
                            .expect("a fourth block's first label names a row of this prefix");
                        let out_label = Rc::clone(rows.outcome(sample));
                        let r4_letters = letters_of(r4_block);
                        if r4_block.iter().any(|label| boundaryish(label)) {
                            if r4_letters.len() + count_boundaryish(r4_block) != r4_block.len() {
                                return Err(format!(
                                    "{}: unexpected labels in r4 block {}",
                                    self.input_glyph,
                                    label_tuple(r4_block)
                                ));
                            }
                            if names_a_boundary(r4_block) {
                                boundary_slot4_row = Some(sample);
                            }
                            if out_label != self.input_glyph
                                || self.guarded_by(slot3_nearest.as_ref())
                            {
                                if out_label == self.input_glyph {
                                    self.identity_guards += 1;
                                }
                                slot4_fallback = Some(self.rule(
                                    backtrack,
                                    [Some(&letters), Some(&r2_letters), Some(&r3_letters), None],
                                    &out_label,
                                    rows,
                                    sample,
                                    block_joint,
                                ));
                            }
                            continue;
                        }
                        four_slot_rules.push(self.rule(
                            backtrack,
                            [
                                Some(&letters),
                                Some(&r2_letters),
                                Some(&r3_letters),
                                Some(&r4_letters),
                            ],
                            &out_label,
                            rows,
                            sample,
                            block_joint,
                        ));
                    }
                    let guarded =
                        slot4_fallback.is_some() || self.guarded_by(slot3_nearest.as_ref());
                    deep_rules.extend(self.boundary_rules(
                        group,
                        backtrack,
                        &[&r1_block[0], &r2_block[0], &r3_block[0]],
                        &[&letters, &r2_letters, &r3_letters],
                        boundary_slot4_row,
                        &r4_apart,
                        guarded,
                        Some(block_joint),
                    ));
                    self.screen(
                        four_slot_rules,
                        slot4_fallback.as_ref(),
                        slot4_nearest.as_ref(),
                        &mut deep_rules,
                    );
                    deep_rules.extend(slot4_fallback);
                }
                let guarded = slot3_fallback.is_some() || self.guarded_by(slot_nearest.as_ref());
                deep_rules.extend(self.boundary_rules(
                    group,
                    backtrack,
                    &[&r1_block[0], &r2_block[0]],
                    &[&letters, &r2_letters],
                    boundary_slot3_row,
                    &r3_apart,
                    guarded,
                    Some(block_joint),
                ));
                self.screen(
                    three_slot_rules,
                    slot3_fallback.as_ref(),
                    slot3_nearest.as_ref(),
                    &mut deep_rules,
                );
                deep_rules.extend(slot3_fallback);
            }
            let guarded = slot_fallback.is_some() || self.guarded_by(group_nearest.as_ref());
            letter_rules.extend(self.boundary_rules(
                group,
                backtrack,
                &[&r1_block[0]],
                &[&letters],
                boundary_slot_row,
                &r2_apart,
                guarded,
                Some(block_joint),
            ));
            letter_rules.append(&mut deep_rules);
            self.screen(
                two_slot_rules,
                slot_fallback.as_ref(),
                slot_nearest.as_ref(),
                &mut letter_rules,
            );
            letter_rules.extend(slot_fallback);
        }

        let has_fallback = !fallback_rules.is_empty();
        out.extend(boundary_rules);
        out.extend(letter_rules);
        out.extend(fallback_rules);
        Ok(has_fallback)
    }

    /// Filters one bundle's rules before emission. A rule with an identity outcome is kept, and counted as an identity guard, only when the nearest fallback enclosing its rows (`nearest`, the bundle's own `fallback` when it has one) has another outcome, so that fallback does not match its window; otherwise it is dropped and its rows fall through. A rule with the bundle's own fallback's outcome is dropped as redundant.
    fn screen(
        &mut self,
        rules: Vec<Rule>,
        fallback: Option<&Rule>,
        nearest: Option<&Rc<str>>,
        out: &mut Vec<Rule>,
    ) {
        for rule in rules {
            if rule.outcome == self.input_glyph {
                if !self.guarded_by(nearest) {
                    continue;
                }
                self.identity_guards += 1;
            } else if fallback.is_some_and(|fallback| fallback.outcome == rule.outcome) {
                continue;
            }
            out.push(rule);
        }
    }
}

/// The backtrack class of a committed block. A block of boundary glyphs that settle apart from the edge of the text also names `uni200C`, as every class that names a boundary glyph does: HarfBuzz would skip a ZWNJ at a slot whose class does not name it. No window of such a block has a ZWNJ there, since the ZWNJ lock leaves no rune raw after one.
fn backtrack_of(block: &[Rc<str>]) -> Vec<Rc<str>> {
    let mut class = block.to_vec();
    if class.iter().any(|label| boundaryish(label)) {
        class.push(Rc::from(ZWNJ_LABEL));
        class.sort();
    }
    class
}

/// One slot's blocks with its boundary labels in one block at most, and the boundary labels taken out of the others. The block that keeps its boundaries is the one the slot's fallback answers: the one that holds the edge of the text, which no class can name, or the one that holds `#NA` where no row carries an edge there. With neither, every boundary label is taken out and the slot has no fallback, since no row would reach it. A record that names one kind of boundary, `is: namer-dot` or a `word:`, is what settles two of them apart or leaves the edge out.
fn boundaries_together(mut blocks: Blocks) -> (Blocks, Vec<Rc<str>>) {
    let holds = |label: &'static str| {
        move |block: &Vec<Rc<str>>| block.iter().any(|member| **member == *label)
    };
    let kept = blocks
        .iter()
        .position(holds(EDGE_LABEL))
        .or_else(|| blocks.iter().position(holds(NA_LABEL)));
    let mut apart: Vec<Rc<str>> = Vec::new();
    for (position, block) in blocks.iter_mut().enumerate() {
        if Some(position) != kept {
            block.retain(|label| {
                let letter = !boundaryish(label);
                if !letter {
                    apart.push(Rc::clone(label));
                }
                letter
            });
        }
    }
    blocks.retain(|block| !block.is_empty());
    (blocks, apart)
}

/// The non-boundary members of one block, in the block's own order.
fn letters_of(block: &[Rc<str>]) -> Vec<Rc<str>> {
    block
        .iter()
        .filter(|label| !boundaryish(label))
        .cloned()
        .collect()
}

/// Whether a block of lookahead labels holds a boundary glyph or the edge, and not only `#NA`. A slot an own row leaves open is split when an imported row carries it, and the open row then stands for the boundaries there too: the fallback answers them, as no letter rule names one, and a boundary rule before it would match no row.
fn names_a_boundary(block: &[Rc<str>]) -> bool {
    block
        .iter()
        .any(|label| boundaryish(label) && **label != *NA_LABEL)
}

fn count_boundaryish(block: &[Rc<str>]) -> usize {
    block.iter().filter(|label| boundaryish(label)).count()
}

/// Formats one block as Python's tuple repr, for error messages.
fn label_tuple(block: &[Rc<str>]) -> String {
    let members: Vec<String> = block.iter().map(|label| python_repr(label)).collect();
    python_tuple(&members)
}

/// A list of blocks as Python's list-of-tuples repr.
fn block_list(blocks: &Blocks) -> String {
    let listed: Vec<String> = blocks.iter().map(|block| label_tuple(block)).collect();
    format!("[{}]", listed.join(", "))
}

/// Formats labels as Python's set repr, in the order given; callers pass them sorted so the message is stable. An empty set is `set()`, as in Python, where `{}` is an empty dict.
fn python_set(values: &[&str]) -> String {
    if values.is_empty() {
        return "set()".to_owned();
    }
    let quoted: Vec<String> = values.iter().map(|value| python_repr(value)).collect();
    format!("{{{}}}", quoted.join(", "))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// [`signature_blocks`] partitions the values, and each block holds exactly the values with one signature. This is a property of the grouping, not of any input, so no replay of built tables can check it.
    #[test]
    fn the_blocks_are_a_disjoint_cover_grouped_by_signature() {
        let signatures: Vec<(&str, u32)> =
            vec![("a", 1), ("b", 1), ("c", 2), ("d", 0), ("e", 2), ("f", 3)];
        let values: Vec<Rc<str>> = signatures.iter().map(|(name, _)| Rc::from(*name)).collect();
        let blocks = signature_blocks(&values, |value| {
            signatures
                .iter()
                .find(|(name, _)| *name == &**value)
                .expect("every value has a signature")
                .1
        });
        let mut sorted = blocks.clone();
        sorted.sort();
        assert_eq!(blocks, sorted, "the blocks come back sorted");
        let distinct: HashSet<u32> = signatures.iter().map(|(_, signature)| *signature).collect();
        assert_eq!(blocks.len(), distinct.len());
        let mut members: Vec<&str> = Vec::new();
        for block in &blocks {
            let mut own = block.clone();
            own.sort();
            assert_eq!(block, &own, "a block's members come back sorted");
            let held: HashSet<u32> = block
                .iter()
                .map(|value| {
                    signatures
                        .iter()
                        .find(|(name, _)| *name == &**value)
                        .expect("every member has a signature")
                        .1
                })
                .collect();
            assert_eq!(held.len(), 1, "a block holds one signature's preimage");
            members.extend(block.iter().map(|value| &**value));
        }
        members.sort_unstable();
        let mut all: Vec<&str> = signatures.iter().map(|(name, _)| *name).collect();
        all.sort_unstable();
        assert_eq!(members, all, "every value lands in exactly one block");
    }
}
