//! The combinations of the stylistic sets with no settlement table of their own, and what the review reads of the table for all of them ([`crate::sweep_targeted::EVERY_SET`]). The font's rules are that table's, so an edit can change what a text settles to under a combination while every settled configuration's table stays as it was. This module is the specification of how the corpus build ([`crate::review_units::Finder::add_combined`]) and the accept's sweep ([`crate::accept_sweep`]) look for such a change.
//!
//! **The combinations** ([`Combination::all`]) are the subsets of the sets that both give some letter a copy and are on in some settled configuration that no settled configuration names, the fewest sets first and those of one size in name order (`conform.combined_configs`). Each knows the name each side's table gives each letter the sets rename under it (`qsTea@ss03` for ·Tea with ss03 on and ss05 off, [`ams_kernel::every_set`]), and its groups of letters: for each of its sets the letters that set renames on either side, a group two sets share once, and a group that holds every letter of another left out, since a text with a letter of the smaller has one of the larger.
//!
//! **The two sides' names.** An edit that gives a letter a set, or takes one from it, moves the letter's names, so that a label one table holds is in the other under another name or not at all. The build's names come from its spec ([`markers_of_spec`]) and the snapshot's from the rules of its own table ([`markers_of_table`]). A combination takes a row of either table by either side's name for a letter, which can only ask for a letter too many, and the accept's window diff compares the two tables under each combination with the names set aside ([`Combination::projected`], [`crate::window_diff`]). [`Compared`] says why where nothing is compared: a side lacks the table, or the snapshot's rules do not name a letter under every choice of its sets.
//!
//! **Its texts.** A text that lacks a letter of some group shapes and settles as it does with that group's sets off, so it is a smaller combination's text, or a settled configuration's.
//!
//! **What only a combination shows.** The configurations beneath a combination ([`Combination::beneath`]) are the settled ones and the smaller combinations whose sets are some of its sets, `default` among them. A change a text shows under a combination is the combination's own where none of them shows the same change at the same place in the same text; otherwise the smaller set is enough to see it. That another text shows the change under a configuration beneath, or that one shows it elsewhere in the same text, does not count. The corpus build and the accept's sweep hold every text to this rule, in the candidate scan ([`crate::review_scan`]).
//!
//! **What a row of the table says.** Its input and its lookaheads name letters with the sets they are under, and its backtrack and its outcome cells without. So a row belongs to a combination when the combination picks its input and a member of each of its lookaheads ([`Combination::holds_row`]). The row says only where to look: no unit and no find comes from one, but from the two fonts' runs of a text under the combination.
//!
//! **The letters** ([`letters_under`]) that the candidate scan is asked for under a combination are the ones with a changed row that belongs to it, rows that differ in the records they credit or in the names of letters alone left aside ([`Combination::changed_rules`]), in the order the table diff first names them, each with its spelling and those of its rules' certificate texts, in either table, that hold a letter of each of the combination's groups. The scan puts them beside its own texts, which hold a letter of each group too ([`crate::review_scan`]).

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;

use ams_kernel::every_set;
use ams_kernel::index::SpecIndex;
use ams_kernel::model::Spec;

use crate::review_units::{
    Bucket, ConfigDiff, SETTLED_CONFIGS, SettlementEntry, SettlementKey, SpecView, Text,
    base_label, text_order,
};
use crate::sweep_targeted::EVERY_SET;

/// One combination of the stylistic sets with no settlement table of its own.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Combination {
    /// Its sets' names in order, joined by `+`, as a configuration is named.
    pub config: String,
    /// The code points of each of its groups of letters.
    pub groups: Vec<Vec<u32>>,
    /// The settled configurations and the combinations whose sets are some of its sets and not all, the fewest sets first: what a change under it is held against.
    pub beneath: Vec<String>,
    /// Each letter some set renames in either table, with the name the snapshot's table and the build's give it under this combination.
    names: HashMap<String, [String; 2]>,
    /// Which groups each letter of a group is in, a bit a group.
    reads: HashMap<String, u32>,
    /// The snapshot's settlement table, where the two tables name some letter differently under some combination, and nothing otherwise.
    table: Arc<str>,
    /// The build's markers.
    markers: Markers,
}

/// The sets a configuration's name says are on.
fn sets_of(config: &str) -> BTreeSet<&str> {
    config.split('+').filter(|set| *set != "default").collect()
}

/// Each letter some set gives a copy, with those sets in name order.
pub type Markers = BTreeMap<String, Vec<String>>;

/// The markers of a spec ([`every_set::marker_features`]).
pub fn markers_of_spec(spec: Spec) -> Markers {
    let index = SpecIndex::new(spec);
    every_set::marker_features(&index)
        .into_iter()
        .map(|(rune, own)| {
            let own = own.iter().map(|set| index.resolve(*set).to_owned());
            (index.resolve(rune).to_owned(), own.collect())
        })
        .collect()
}

/// The markers of the build a table for every combination is of, read from the inputs of its rules: a letter some set gives a copy has rules for each of its names (`qsTea`, `qsTea@ss03`, `qsTea@ss05`, `qsTea@ss03_ss05`), and the sets its names hold are the ones that give it a copy. A letter that lacks the name of some of its sets on without the others is an error naming it, since its rows then do not say what it is under every combination.
pub fn markers_of_table(inputs: &[String]) -> Result<Markers, String> {
    let mut named: BTreeMap<&str, BTreeSet<Vec<&str>>> = BTreeMap::new();
    for label in inputs {
        let name = label.split('.').next().unwrap_or(label);
        let Some((rune, sets)) = name.split_once('@') else {
            continue;
        };
        named
            .entry(rune)
            .or_default()
            .insert(sets.split('_').collect());
    }
    let mut markers = Markers::new();
    for (rune, copies) in named {
        let own: BTreeSet<&str> = copies.iter().flatten().copied().collect();
        if copies.len() + 1 != 1 << own.len() {
            return Err(format!(
                "its rules name {rune} under {}, which are not all the ways to turn {} on",
                counted(copies.len(), "choice of sets", "choices of sets"),
                own.into_iter().collect::<Vec<_>>().join(", ")
            ));
        }
        markers.insert(
            rune.to_owned(),
            own.into_iter().map(str::to_owned).collect(),
        );
    }
    Ok(markers)
}

fn counted(count: usize, one: &str, many: &str) -> String {
    format!("{count} {}", if count == 1 { one } else { many })
}

/// The name a table gives `rune`, which the sets `own` give a copy, under the sets `on`.
fn name_under(rune: &str, own: &[String], on: &BTreeSet<&str>) -> String {
    let on: Vec<&str> = own
        .iter()
        .map(String::as_str)
        .filter(|set| on.contains(set))
        .collect();
    every_set::copy_label(rune, &on)
}

/// Every subset of two or more of `sets`, the smaller first and those of one size in name order. No set alone and no subset without a set is a combination, whether or not a settled configuration names it.
fn combined_sets<'s>(sets: &[&'s str]) -> Vec<Vec<&'s str>> {
    let mut found: Vec<Vec<&str>> = (0..1usize << sets.len())
        .map(|bits| {
            sets.iter()
                .enumerate()
                .filter(|(at, _)| bits & 1 << at != 0)
                .map(|(_, set)| *set)
                .collect()
        })
        .filter(|on: &Vec<&str>| on.len() > 1)
        .collect();
    found.sort_by(|left, right| left.len().cmp(&right.len()).then_with(|| left.cmp(right)));
    found
}

impl Combination {
    /// Every combination of the sets that give some letter a copy in the snapshot, whose markers are `before`, or in the build, whose are `after`, as the module doc says, the letters spelled by `view`.
    pub fn all(before: &Markers, after: &Markers, view: &SpecView) -> Result<Vec<Self>, String> {
        let settled: BTreeSet<&str> = SETTLED_CONFIGS
            .iter()
            .flat_map(|config| sets_of(config))
            .collect();
        let sets: BTreeSet<&str> = before
            .values()
            .chain(after.values())
            .flatten()
            .map(String::as_str)
            .filter(|set| settled.contains(set))
            .collect();
        let sets: Vec<&str> = sets.into_iter().collect();
        let runes: BTreeSet<&String> = before.keys().chain(after.keys()).collect();
        let mut found: Vec<Self> = Vec::new();
        for on in combined_sets(&sets) {
            let config = on.join("+");
            if SETTLED_CONFIGS.contains(&config.as_str()) {
                continue;
            }
            let mut renaming: Vec<Vec<&str>> = Vec::new();
            for set in &on {
                let group: Vec<&str> = runes
                    .iter()
                    .filter(|rune| {
                        [before, after].iter().any(|side| {
                            side.get(**rune)
                                .is_some_and(|own| own.iter().any(|known| known == set))
                        })
                    })
                    .map(|rune| rune.as_str())
                    .collect();
                if !renaming.contains(&group) {
                    renaming.push(group);
                }
            }
            let implied = |group: &Vec<&str>| {
                renaming.iter().any(|other| {
                    other.len() < group.len() && other.iter().all(|rune| group.contains(rune))
                })
            };
            let renaming: Vec<&Vec<&str>> =
                renaming.iter().filter(|group| !implied(group)).collect();
            let mut groups = Vec::new();
            let mut reads: HashMap<String, u32> = HashMap::new();
            for (at, group) in renaming.iter().enumerate() {
                let mut points: BTreeSet<u32> = BTreeSet::new();
                for rune in *group {
                    points.extend(view.spelled(rune)?.unwrap_or_default());
                    *reads.entry((*rune).to_owned()).or_default() |= 1 << at;
                }
                groups.push(points.into_iter().collect());
            }
            let on: BTreeSet<&str> = on.into_iter().collect();
            let names = runes
                .iter()
                .map(|rune| {
                    let name = |side: &Markers| {
                        side.get(*rune)
                            .map_or_else(|| (*rune).clone(), |own| name_under(rune, own, &on))
                    };
                    ((*rune).clone(), [name(before), name(after)])
                })
                .collect();
            found.push(Self {
                config,
                groups,
                beneath: Vec::new(),
                names,
                reads,
                markers: after.clone(),
                table: Arc::from(""),
            });
        }
        let shaped: Vec<String> = SETTLED_CONFIGS
            .iter()
            .map(|config| (*config).to_owned())
            .chain(found.iter().map(|known| known.config.clone()))
            .collect();
        for combination in &mut found {
            let own = sets_of(&combination.config);
            combination.beneath = shaped
                .iter()
                .filter(|config| {
                    let sets = sets_of(config);
                    sets.len() < own.len() && sets.is_subset(&own)
                })
                .cloned()
                .collect();
            combination
                .beneath
                .sort_by_key(|config| sets_of(config).len());
        }
        Ok(found)
    }

    /// Those of `combinations` that `wanted` holds of, and every one beneath one of them, in their order, so that the scan can give a smaller combination what a larger one's texts show of its own.
    pub fn with_smaller(combinations: &[Self], wanted: impl Fn(&Self) -> bool) -> Vec<&Self> {
        let kept: Vec<&Self> = combinations.iter().filter(|known| wanted(known)).collect();
        combinations
            .iter()
            .filter(|known| {
                kept.iter().any(|above| {
                    above.config == known.config || above.beneath.contains(&known.config)
                })
            })
            .collect()
    }

    /// Whether a text under the combination can hold the letter a label of either side's table names after its backtrack: a label of a letter no set renames, or of a boundary, always, and otherwise the one name the snapshot's table or the build's gives the letter under the combination.
    pub fn picks(&self, label: &str) -> bool {
        self.names.get(base_label(label)).is_none_or(|names| {
            let name = label.split('.').next().unwrap_or(label);
            names.iter().any(|known| known == name)
        })
    }

    /// Whether the snapshot's table and the build's name every letter alike under the combination, so that their labels compare as they stand.
    pub fn named_alike(&self) -> bool {
        self.names.values().all(|[before, after]| before == after)
    }

    /// A label of the snapshot's table (`side` 0) or the build's (1) with its letter named by its rune alone, or none where that table names the letter otherwise under the combination.
    pub fn projected(&self, side: usize, label: &str) -> Option<String> {
        let rune = base_label(label);
        let Some(names) = self.names.get(rune) else {
            return Some(label.to_owned());
        };
        let (name, rest) = label.find('.').map_or((label, ""), |at| label.split_at(at));
        (names[side] == name).then(|| format!("{rune}{rest}"))
    }

    /// The changed rows of the table's diff that belong to the combination, less the ones that differ in the records they credit alone. Where the two tables name a letter differently under some combination, which splits their rows for the others too, a row counts only when it stands for a rule that one side has under the combination and no rule of the other covers ([`covers`]), once each side's letters are named by their runes alone; the rows both tables hold are among each side's rules, since a row that names a letter in the new way can say what an old one beside it says.
    pub fn changed_rules<'d>(
        &self,
        diff: &'d ConfigDiff,
    ) -> Result<Vec<&'d SettlementEntry>, String> {
        let held = diff
            .settlement
            .iter()
            .map(|entry| &**entry)
            .filter(|entry| entry.bucket != Bucket::ProvenanceOnly && self.holds_row(entry));
        if self.table.is_empty() {
            return Ok(held.collect());
        }
        let mut numbers = Numbers::default();
        let mut replaced: HashSet<Rule> = HashSet::new();
        let mut known: [HashSet<Rule>; 2] = Default::default();
        for entry in &diff.settlement {
            if entry.bucket == Bucket::ProvenanceOnly {
                continue;
            }
            for (side, rule) in rules_of(entry) {
                if side == 0 {
                    replaced.insert(
                        rule.numbered(&mut numbers, |label| Some(label.to_owned()))
                            .expect("every label is kept"),
                    );
                }
                known[side].extend(self.projected_rule(side, &rule, &mut numbers));
            }
        }
        for line in crate::snapshot::table_rows(&self.table) {
            let rule = RuleText::of_line(line)?;
            let whole = rule.numbered(&mut numbers, |label| Some(label.to_owned()));
            if whole.is_some_and(|whole| !replaced.contains(&whole)) {
                for (side, rules) in known.iter_mut().enumerate() {
                    rules.extend(self.projected_rule(side, &rule, &mut numbers));
                }
            }
        }
        let by_outcome = known.each_ref().map(|rules| {
            let mut by: HashMap<&[u32], Vec<&Rule>> = HashMap::new();
            for rule in rules {
                by.entry(&rule[..3]).or_default().push(rule);
            }
            by
        });
        Ok(held
            .filter(|entry| {
                rules_of(entry).any(|(side, rule)| {
                    self.projected_rule(side, &rule, &mut numbers)
                        .is_some_and(|rule| {
                            !known[1 - side].contains(&rule)
                                && !by_outcome[1 - side].get(&rule[..3]).is_some_and(|rules| {
                                    rules.iter().any(|other| covers(other, &rule))
                                })
                        })
                })
            })
            .collect())
    }

    /// What a rule of one side's table says under the combination, each letter named by its rune alone, or none where the combination does not pick its input or picks nothing of one of its lookaheads.
    fn projected_rule(
        &self,
        side: usize,
        rule: &RuleText<'_>,
        numbers: &mut Numbers,
    ) -> Option<Rule> {
        rule.numbered(numbers, |label| self.projected(side, label))
    }

    /// A label of the build's table as `config` names its letter: the same label for a letter no set renames.
    pub fn renamed(&self, label: &str, config: &str) -> String {
        let rune = base_label(label);
        let Some(own) = self.markers.get(rune) else {
            return label.to_owned();
        };
        let rest = label.find('.').map_or("", |at| &label[at..]);
        format!("{}{rest}", name_under(rune, own, &sets_of(config)))
    }

    /// Which of the groups the letter a label names is in, a bit a group.
    pub fn reads(&self, label: &str) -> u32 {
        self.reads.get(base_label(label)).copied().unwrap_or(0)
    }

    /// A bit for each group.
    pub fn every(&self) -> u32 {
        (0..self.groups.len()).fold(0, |bits, at| bits | 1 << at)
    }

    /// Whether a text holds a letter of each group.
    pub fn holds(&self, text: &[u32]) -> bool {
        self.groups
            .iter()
            .all(|group| text.iter().any(|point| group.contains(point)))
    }

    fn holds_key(&self, key: &SettlementKey) -> bool {
        self.picks(&key.input)
            && key.slots[1..].iter().all(|slot| {
                slot.as_ref()
                    .is_none_or(|members| members.iter().any(|member| self.picks(member)))
            })
    }

    /// Whether a changed row belongs to the combination, one regrouped entry when any of its members does.
    pub fn holds_row(&self, entry: &SettlementEntry) -> bool {
        if entry.paired.is_empty() {
            self.holds_key(&entry.key)
        } else {
            entry
                .paired
                .iter()
                .any(|member| self.holds_key(&member.key))
        }
    }
}

/// How the line [`unchecked`] gives opens, which the readiness table's `review diff` row reads ([`crate::review_status`]).
pub const NOT_CHECKED: &str = "NOT CHECKED: ";

/// The commands that mend it: the accept, which takes a snapshot with the table, and the build, which makes it.
const ACCEPT: &str = "make review-accept ARGS=--apply";
const BUILD: &str = "uv run python -m engine.pipeline.run_build";

/// What the review says where a side holds no table for every combination, given whether the snapshot and the build do, and nothing where both do. The line ends with the one command that mends it in backquotes ([`remedy`]).
pub fn unchecked([snapshot, build]: [bool; 2]) -> Option<String> {
    let why = match (snapshot, build) {
        (true, true) => return None,
        (false, true) => format!(
            "the accepted snapshot has no every-set table; the accept takes one that has it, with `{ACCEPT}`"
        ),
        (true, false) => format!(
            "the build has no every-set table and the accepted snapshot does; make it with `{BUILD}`"
        ),
        (false, false) => format!(
            "neither the accepted snapshot nor the build has an every-set table; make the build's with `{BUILD}`"
        ),
    };
    Some(not_checked(&why))
}

/// What the review says where both sides hold the table and the snapshot's does not say how it names each letter under each combination ([`markers_of_table`]).
fn unprojected(why: &str) -> String {
    not_checked(&format!(
        "the accepted snapshot's every-set table does not read as one ({why}); the accept takes another, with `{ACCEPT}`"
    ))
}

fn not_checked(why: &str) -> String {
    format!(
        "{NOT_CHECKED}what changes only with two or more stylistic sets on together that have no table of their own, such as ss03+ss04, because {why}"
    )
}

/// The command that mends what a [`NOT_CHECKED`] line says: the last of it in backquotes.
pub fn remedy(line: &str) -> Option<&str> {
    line.rsplit('`').nth(1)
}

/// A rule as numbers: its input, its outcome, whether the outcome is of the join, then each slot's labels in order after a [`SLOT`].
type Rule = Vec<u32>;

/// A label's number, in the order they are met.
type Numbers = HashMap<String, u32>;

const SLOT: u32 = u32::MAX;
const NO_SLOT: u32 = u32::MAX - 1;

/// Whether `rule` says nothing `other`, a rule of the same input and outcome, does not: each of its slots holds only labels that `other`'s holds. A row that names a letter by another combination's name beside other letters stands for the others alone, a part of the rule the other table has for them all.
fn covers<'r>(other: &'r Rule, rule: &'r Rule) -> bool {
    let slots = |rule: &'r Rule| rule[3..].split(|number| *number == SLOT);
    slots(rule)
        .zip(slots(other))
        .all(|(held, wider)| held.iter().all(|label| wider.binary_search(label).is_ok()))
}

/// One rule of a table: its input, its backtrack and lookaheads, its outcome and whether that is of the join.
struct RuleText<'r> {
    input: &'r str,
    slots: [Option<Vec<&'r str>>; 5],
    outcome: &'r str,
    joint: bool,
}

impl<'r> RuleText<'r> {
    /// The rule of one row of a settlement table, less the records it credits.
    fn of_line(line: &'r str) -> Result<Self, String> {
        let fields: Vec<&str> = line.trim_end_matches('\n').split('\t').collect();
        let [input, slots @ .., outcome, joint, _] = &fields[..] else {
            return Err(format!("a settlement row has too few fields: {line:?}"));
        };
        let slots: [&str; 5] = slots
            .try_into()
            .map_err(|_| format!("a settlement row does not have five slots: {line:?}"))?;
        Ok(Self {
            input,
            slots: slots.map(|slot| (slot != "-").then(|| slot.split(' ').collect())),
            outcome,
            joint: *joint == "joint",
        })
    }

    /// The rule as numbers, its input and lookaheads named by `named`, or none where that names no input or nothing of a lookahead. The backtrack and the outcome hold no set names and stay as they are.
    fn numbered(
        &self,
        numbers: &mut Numbers,
        named: impl Fn(&str) -> Option<String>,
    ) -> Option<Rule> {
        let mut number = |label: String| {
            let next = u32::try_from(numbers.len()).expect("fewer labels than u32 holds");
            *numbers.entry(label).or_insert(next)
        };
        let mut rule = vec![
            number(named(self.input)?),
            number(self.outcome.to_owned()),
            u32::from(self.joint),
        ];
        for (at, slot) in self.slots.iter().enumerate() {
            rule.push(SLOT);
            let Some(labels) = slot else {
                rule.push(NO_SLOT);
                continue;
            };
            let mut held: Vec<u32> = labels
                .iter()
                .filter_map(|label| {
                    if at == 0 {
                        Some((*label).to_owned())
                    } else {
                        named(label)
                    }
                })
                .map(&mut number)
                .collect();
            if held.is_empty() {
                return None;
            }
            held.sort_unstable();
            held.dedup();
            rule.extend(held);
        }
        Some(rule)
    }
}

/// The rules a changed row stands for, each with its side: the snapshot's (0) or the build's (1).
fn rules_of(entry: &SettlementEntry) -> impl Iterator<Item = (usize, RuleText<'_>)> {
    let members = if entry.paired.is_empty() {
        std::slice::from_ref(entry)
    } else {
        &entry.paired[..]
    };
    members.iter().flat_map(|member| {
        [&member.old, &member.new]
            .into_iter()
            .enumerate()
            .filter_map(|(side, value)| {
                let value = value.as_ref()?;
                Some((
                    side,
                    RuleText {
                        input: &member.key.input,
                        slots: member.key.slots.each_ref().map(|slot| {
                            slot.as_ref()
                                .map(|labels| labels.iter().map(String::as_str).collect())
                        }),
                        outcome: &value.outcome,
                        joint: value.joint,
                    },
                ))
            })
    })
}

/// The combinations the review compares between a snapshot and a build, or why it compares none.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Compared {
    Combinations(Vec<Combination>),
    Not(String),
}

impl Compared {
    /// The combinations of the snapshot in `snapshot`, which holds the configurations `held`, and the build in `new`, whose spec is `spec`: each side's letters named as its own table names them.
    pub fn between(
        snapshot: &Path,
        held: &[String],
        new: &Path,
        spec: Spec,
        view: &SpecView,
    ) -> Result<Self, String> {
        if let Some(line) = unchecked(crate::table_diff::hold_combined(held, new)) {
            return Ok(Self::Not(line));
        }
        let table = crate::snapshot::table_text(snapshot, EVERY_SET)?;
        Ok(
            match markers_of_table(&crate::snapshot::inputs_of(&table)) {
                Ok(before) => {
                    let mut found = Combination::all(&before, &markers_of_spec(spec), view)?;
                    if !found.iter().all(Combination::named_alike) {
                        let table: Arc<str> = table.into();
                        for combination in &mut found {
                            combination.table = Arc::clone(&table);
                        }
                    }
                    Self::Combinations(found)
                }
                Err(why) => Self::Not(unprojected(&why)),
            },
        )
    }

    /// The combinations, none where none is compared.
    pub fn combinations(&self) -> &[Combination] {
        match self {
            Self::Combinations(combinations) => combinations,
            Self::Not(_) => &[],
        }
    }

    /// Why no combination is compared, or none where they are.
    pub fn unchecked(&self) -> Option<&str> {
        match self {
            Self::Combinations(_) => None,
            Self::Not(line) => Some(line),
        }
    }
}

/// A letter the candidate scan is asked for: its rune, its spelling or none, and its rules' certificate texts, shortest first.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Letter {
    pub rune: String,
    pub word: Option<Text>,
    pub certificates: Vec<Text>,
}

/// The letters `combination` is scanned for, given the table's diff, as the module doc's **The letters** paragraph says.
pub fn letters_under(
    view: &SpecView,
    diff: &ConfigDiff,
    combination: &Combination,
    rules: &[&SettlementEntry],
) -> Result<Vec<Letter>, String> {
    let mut runes: Vec<&str> = Vec::new();
    for entry in rules {
        let rune = base_label(&entry.key.input);
        if !runes.contains(&rune) {
            runes.push(rune);
        }
    }
    let mut certificates: HashMap<&str, BTreeSet<&Text>> = HashMap::new();
    for (label, text) in diff.old_certificates.iter().chain(&diff.new_certificates) {
        if let Some(text) = text.as_ref().filter(|text| combination.holds(text)) {
            certificates
                .entry(base_label(label))
                .or_default()
                .insert(text);
        }
    }
    runes
        .into_iter()
        .map(|rune| {
            let mut texts: Vec<Text> = certificates
                .remove(rune)
                .unwrap_or_default()
                .into_iter()
                .cloned()
                .collect();
            texts.sort_by(|left, right| text_order(left, right));
            Ok(Letter {
                rune: rune.to_owned(),
                word: view.spelled(rune)?,
                certificates: texts,
            })
        })
        .collect()
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// The combinations of the mini spec the units' fixtures are of, with its view, both sides of that spec.
    pub(crate) fn mini() -> (SpecView, Vec<Combination>) {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/review-units/spec.json");
        let text = std::fs::read_to_string(path).expect("a fixture of make_review_units.py");
        let spec = ams_kernel::parse::parse_spec(&text).expect("the dump parses");
        let view = SpecView::of(&spec);
        let combinations = {
            let markers = markers_of_spec(spec);
            Combination::all(&markers, &markers, &view)
        }
        .unwrap_or_else(|error| panic!("{error}"));
        (view, combinations)
    }

    fn entry(bucket: Bucket, input: &str, right: &[&str]) -> SettlementEntry {
        SettlementEntry {
            bucket,
            key: SettlementKey {
                input: input.to_owned(),
                slots: [
                    None,
                    Some(right.iter().map(|member| (*member).to_owned()).collect()),
                    None,
                    None,
                    None,
                ],
            },
            old: None,
            new: None,
            paired: Vec::new(),
        }
    }

    /// The mini spec's sets are ss02, ss03 and ss05 on ·Tea and ss04 on ·It, and no settled configuration has ss02 on, so its combinations are the three with ss04, each picking one copy of ·Tea and ·It's own, each of whose texts holds both letters.
    #[test]
    fn the_combinations_are_the_subsets_no_settled_configuration_names() {
        let (_, combinations) = mini();
        let names: Vec<&str> = combinations
            .iter()
            .map(|combination| combination.config.as_str())
            .collect();
        assert_eq!(names, ["ss03+ss04", "ss04+ss05", "ss03+ss04+ss05"]);
        for (combination, tea) in
            combinations
                .iter()
                .zip(["qsTea@ss03", "qsTea@ss05", "qsTea@ss03_ss05"])
        {
            let picked: Vec<&str> = [
                "qsTea",
                "qsTea@ss03",
                "qsTea@ss05",
                "qsTea@ss03_ss05.noentry",
                "qsIt",
                "qsIt@ss04.noentry",
                "qsOy",
                "#EDGE",
                "space",
            ]
            .into_iter()
            .filter(|label| combination.picks(label))
            .collect();
            assert_eq!(picked.len(), 5, "{picked:?}");
            assert!(picked[0].starts_with(tea) && picked[1] == "qsIt@ss04.noentry");
            assert_eq!(combination.groups.len(), 2, "ss03 and ss05 are one group");
            assert_eq!(combination.every(), 3);
            assert_eq!(
                combination.reads("qsTea") | combination.reads("qsIt@ss04"),
                3
            );
            assert_eq!(combination.reads("qsOy") | combination.reads("#EDGE"), 0);
            assert!(combination.holds(&[0xE670, 0xE679, 0xE652]));
            assert!(!combination.holds(&[0xE670, 0xE679]));
        }
    }

    /// A side alone without the table is said with what mends it.
    #[test]
    fn what_is_not_checked_is_said() {
        assert_eq!(unchecked([true, true]), None);
        for (holds, mends) in [
            ([false, true], ACCEPT),
            ([true, false], BUILD),
            ([false, false], BUILD),
        ] {
            let line = unchecked(holds).expect("a line");
            assert!(line.starts_with(NOT_CHECKED), "{line}");
            assert_eq!(remedy(&line), Some(mends), "{line}");
        }
        assert_eq!(remedy(&unprojected("why")), Some(ACCEPT));
    }

    fn markers(markers: &[(&str, &[&str])]) -> Markers {
        markers
            .iter()
            .map(|(rune, sets)| {
                let sets = sets.iter().map(|set| (*set).to_owned()).collect();
                ((*rune).to_owned(), sets)
            })
            .collect()
    }

    /// A table's rules name a letter under every choice of the sets that give it a copy, so its inputs say which sets those are; one that lacks a choice says less than every combination and is refused.
    #[test]
    fn a_tables_rules_say_which_sets_rename_its_letters() {
        let inputs = |labels: &[&str]| -> Vec<String> {
            labels.iter().map(|label| (*label).to_owned()).collect()
        };
        let whole = [
            "qsTea",
            "qsTea@ss03",
            "qsTea@ss03.noentry",
            "qsTea@ss03_ss05",
            "qsTea@ss05",
            "qsIt@ss04.noentry",
            "qsTea_qsOy",
            "#EDGE",
        ];
        assert_eq!(
            markers_of_table(&inputs(&whole)),
            Ok(markers(&[
                ("qsIt", &["ss04"]),
                ("qsTea", &["ss03", "ss05"])
            ]))
        );
        let error = markers_of_table(&inputs(&["qsTea@ss03", "qsTea@ss03_ss05"]))
            .expect_err("no name with ss05 alone");
        assert!(
            error.contains("qsTea") && error.contains("ss03, ss05"),
            "{error}"
        );
    }

    /// Where a letter gains a set, each side's label for it under a combination is its own: the combination picks either, sets both aside for the letter's rune, and has the letter in the group of the set it gained; and a set that only one side has still makes combinations.
    #[test]
    fn a_letter_that_gains_a_set_is_picked_by_each_sides_name() {
        let (view, _) = mini();
        let before = markers(&[("qsIt", &["ss04"]), ("qsTea", &["ss03"])]);
        let after = markers(&[("qsIt", &["ss04"]), ("qsTea", &["ss03", "ss04", "ss05"])]);
        let combinations = Combination::all(&before, &after, &view).expect("letters that spell");
        let [first, second, _] = &combinations[..] else {
            panic!("{combinations:?}")
        };
        assert_eq!(
            (first.config.as_str(), second.config.as_str()),
            ("ss03+ss04", "ss04+ss05")
        );
        assert!(!first.named_alike());
        let sides = |combination: &Combination, label: &str| {
            [0, 1].map(|side| combination.projected(side, label))
        };
        let rune = |text: &str| Some(text.to_owned());
        assert_eq!(
            sides(first, "qsTea@ss03.noentry"),
            [rune("qsTea.noentry"), None]
        );
        assert_eq!(sides(first, "qsTea@ss03_ss04"), [None, rune("qsTea")]);
        assert_eq!(sides(second, "qsTea"), [rune("qsTea"), None]);
        assert_eq!(
            sides(first, "qsOy.noentry"),
            [rune("qsOy.noentry"), rune("qsOy.noentry")]
        );
        assert!(first.picks("qsTea@ss03") && first.picks("qsTea@ss03_ss04"));
        assert!(!first.picks("qsTea@ss05"));
        assert_eq!(
            (
                first.groups.len(),
                first.reads("qsTea"),
                first.reads("qsIt")
            ),
            (1, 1, 0),
            "ss04's letters are ·It and ss03's one letter, so ·Tea alone holds both sets"
        );
        let same = Combination::all(&after, &after, &view).expect("letters that spell");
        assert!(same.iter().all(Combination::named_alike));
    }

    /// Where ·Tea gains ss04, a row the build adds for its new name says what a row both tables hold says for its old one, so it is no change under ss03 and ss04; one with another outcome is, and so is the loss of a row that names no letter a set renames.
    #[test]
    fn a_row_that_only_names_a_letter_in_the_new_way_is_no_change() {
        let (view, _) = mini();
        let before = markers(&[("qsIt", &["ss04"]), ("qsTea", &["ss03"])]);
        let after = markers(&[("qsIt", &["ss04"]), ("qsTea", &["ss03", "ss04"])]);
        let mut combinations =
            Combination::all(&before, &after, &view).expect("letters that spell");
        combinations[0].table = Arc::from(
            "# settlement table\ninput\tbacktrack\nqsMay\t-\tqsTea@ss03\t-\t-\t-\tqsMay.sole\t-\tr\nqsOy\t-\tqsMay\t-\t-\t-\tqsOy.sole\t-\tr\n",
        );
        let value = |outcome: &str| {
            Some(crate::review_units::SettlementValue {
                outcome: outcome.to_owned(),
                joint: false,
                provenance: String::new(),
            })
        };
        let changed = |rows: Vec<SettlementEntry>| {
            let diff = ConfigDiff {
                config: EVERY_SET.to_owned(),
                settlement: rows.into_iter().map(Arc::new).collect(),
                joins: Vec::new(),
                old_certificates: Vec::new(),
                new_certificates: Vec::new(),
                new_outcomes: Vec::new(),
            };
            combinations[0]
                .changed_rules(&diff)
                .expect("rows that read")
                .len()
        };
        let added = |outcome: &str| SettlementEntry {
            new: value(outcome),
            ..entry(Bucket::Added, "qsMay", &["qsTea@ss03_ss04"])
        };
        assert_eq!(changed(vec![added("qsMay.sole")]), 0);
        assert_eq!(changed(vec![added("qsMay.sole.ex-y0")]), 1);
        let beside = SettlementEntry {
            new: value("qsMay.sole"),
            ..entry(Bucket::Added, "qsMay", &["qsTea@ss03_ss04", "qsOy"])
        };
        assert_eq!(changed(vec![beside.clone()]), 1, "·Oy is new there");
        let part = SettlementEntry {
            old: value("qsMay.sole"),
            ..entry(Bucket::Removed, "qsMay", &["qsTea@ss03"])
        };
        assert_eq!(
            changed(vec![beside, part]),
            1,
            "the wider row covers the one it replaces, and not the other way around"
        );
        let removed = SettlementEntry {
            old: value("qsOy.sole"),
            ..entry(Bucket::Removed, "qsOy", &["qsMay"])
        };
        assert_eq!(changed(vec![removed]), 1);
    }

    /// The letters a combination is scanned for are the ones with a changed row it picks, less the rows that differ in their records alone, each with the certificates that hold both of its letters, shortest first.
    #[test]
    fn a_combination_is_scanned_for_the_letters_of_its_own_rows() {
        let (view, combinations) = mini();
        let certificate = |label: &str, text: &[u32]| (label.to_owned(), Some(text.to_vec()));
        let diff = ConfigDiff {
            config: crate::sweep_targeted::EVERY_SET.to_owned(),
            settlement: [
                entry(Bucket::ProvenanceOnly, "qsOy", &["qsIt@ss04"]),
                entry(Bucket::Changed, "qsMay", &["qsTea@ss05", "qsIt"]),
                entry(Bucket::Added, "qsIt@ss04", &["qsTea@ss03", "qsTea@ss05"]),
                entry(Bucket::Removed, "qsTea@ss03.noentry", &["qsOy"]),
            ]
            .into_iter()
            .map(Arc::new)
            .collect(),
            joins: Vec::new(),
            old_certificates: vec![
                certificate("qsIt@ss04", &[0xE670, 0xE679, 0xE652]),
                certificate("qsIt", &[0xE670, 0xE652]),
            ],
            new_certificates: vec![
                certificate("qsIt@ss04", &[0xE670]),
                ("qsTea@ss03".to_owned(), None),
            ],
            new_outcomes: Vec::new(),
        };
        let found: Vec<Vec<(String, usize)>> = combinations
            .iter()
            .map(|combination| {
                letters_under(
                    &view,
                    &diff,
                    combination,
                    &combination.changed_rules(&diff).expect("no table to read"),
                )
                .unwrap_or_else(|error| panic!("{error}"))
                .into_iter()
                .map(|letter| (letter.rune, letter.certificates.len()))
                .collect()
            })
            .collect();
        let owned = |letters: &[(&str, usize)]| -> Vec<(String, usize)> {
            letters
                .iter()
                .map(|(rune, count)| ((*rune).to_owned(), *count))
                .collect()
        };
        assert_eq!(found[0], owned(&[("qsIt", 2), ("qsTea", 0)]));
        assert_eq!(found[1], owned(&[("qsMay", 0), ("qsIt", 2)]));
        assert_eq!(found[2], owned(&[]));
        let letters = letters_under(
            &view,
            &diff,
            &combinations[0],
            &combinations[0]
                .changed_rules(&diff)
                .expect("no table to read"),
        )
        .expect("letters that spell");
        assert_eq!(
            letters[0].certificates,
            [vec![0xE670, 0xE652], vec![0xE670, 0xE679, 0xE652]]
        );
        assert_eq!(letters[0].word, Some(vec![0xE670]));
    }
}
